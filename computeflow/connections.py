"""Local single-user provider configuration; credentials never enter public records."""

import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from computeflow.contracts import ModelDescriptor
from computeflow.storage import ProviderConnectionRow, Store

PRESETS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
LOCAL_PRESETS = {
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
}
LOCAL_KINDS = frozenset({"ollama", "lmstudio", "local_openai"})
_RESERVED_LOCAL_PORTS = frozenset({3000, 3001, 8000})
# A deleted connection keeps its names and prices so earlier charges stay explained.
DELETED = "deleted"
# OpenAI and Vertex charge more for every token of a request longer than this, and a model here
# has one price, so paid cloud models are not sent longer prompts.
LONG_PROMPT_TOKENS = 200_000
# Claude Haiku 5.5 is the exception: its higher price starts at half that length.
_SHORT_PRICE_STEP = re.compile(r"haiku-5[-.]5(?!\d)", re.IGNORECASE)
# Their price lists have no cache-write charge, so the price is not asked for.
NO_CACHE_WRITE_CHARGE = frozenset({"gemini", "groq"})
_vault_lock = RLock()


def long_prompt_tokens(model_id: str) -> int:
    """Longest prompt that this model still bills at its normal price."""
    # One less than 100,000, because Vertex AI already charges more at that length.
    return 99_999 if _SHORT_PRICE_STEP.search(model_id) else LONG_PROMPT_TOKENS


def clean_api_key(value: str) -> str:
    """Keys contain no white space; a pasted one can bring spaces and line breaks along."""
    return "".join(value.split())


def cache_write_price_missing(kind: str, model: dict) -> bool:
    """A paid cloud model that may bill cache writes at a price nobody entered."""
    return (
        kind not in LOCAL_KINDS | NO_CACHE_WRITE_CHARGE
        and bool(model["input_micro_usd_per_1k"] or model["output_micro_usd_per_1k"])
        and model.get("cache_write_micro_usd_per_1k") is None
    )


def validate_endpoint(value: str, *, kind: str = "compatible") -> str:
    parsed = urlsplit(value)
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "%" in parsed.path
        or ".." in parsed.path
        or "\\" in value
    ):
        raise ValueError("Provider endpoint contains forbidden URL components")
    if kind in LOCAL_KINDS:
        raw_ports = os.getenv("COMPUTEFLOW_LOCAL_LLM_PORTS", "11434,1234,8080,8001")
        allowed_ports = {
            int(p.strip())
            for p in raw_ports.split(",")
            if p.strip().isdigit()
        } - _RESERVED_LOCAL_PORTS
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port not in allowed_ports
        ):
            raise ValueError(
                "Local LLM endpoint must use http://127.0.0.1:<port> on an allowed local inference port"
            )
        return value.rstrip("/")
    hosts = {
        h.strip()
        for h in os.getenv(
            "COMPUTEFLOW_PROVIDER_HOSTS",
            "api.openai.com,openrouter.ai,api.groq.com,integrate.api.nvidia.com,"
            "api.anthropic.com,generativelanguage.googleapis.com",
        ).split(",")
        if h.strip()
    }
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Provider endpoint must use HTTPS and an administrator-approved host")
    return value.rstrip("/")


class ConnectionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,49}$")
    provider_model_id: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_./:@-]+$")
    tier: str = Field(pattern=r"^(small|medium|large)$")
    context_limit: int = Field(ge=1, le=10_000_000)
    output_limit: int = Field(ge=1, le=1_000_000)
    input_micro_usd_per_1k: int = Field(ge=0, le=1_000_000_000)
    output_micro_usd_per_1k: int = Field(ge=0, le=1_000_000_000)
    cached_input_micro_usd_per_1k: int | None = Field(default=None, ge=0, le=1_000_000_000)
    cache_write_micro_usd_per_1k: int | None = Field(default=None, ge=0, le=1_000_000_000)
    extended_cache_write_micro_usd_per_1k: int | None = Field(
        default=None, ge=0, le=1_000_000_000
    )
    # The owner confirms that a cloud model priced at zero really costs nothing on this account.
    free_quota_confirmed: bool = False
    price_source: str = Field(min_length=1, max_length=300, pattern=r"^https://[^\s]+$")
    price_checked_on: date
    token_parameter: str = Field(
        default="max_tokens", pattern=r"^(max_tokens|max_completion_tokens)$"
    )
    input_token_overhead: int = Field(default=256, ge=0, le=100_000)
    supports_tools: bool = False
    supports_vision: bool = False
    # Most input tokens the provider bills for one image. Images stay off without it when paid.
    max_tokens_per_image: int | None = Field(default=None, ge=1, le=1_000_000)

    @model_validator(mode="after")
    def valid_limits(self):
        if self.output_limit > self.context_limit:
            raise ValueError("Output limit must not exceed context limit")
        if self.price_checked_on > datetime.now(UTC).date():
            raise ValueError("Price snapshot date cannot be in the future")
        return self


class ConnectionConfigError(ValueError):
    """Invalid public connection configuration; safe to report without credentials."""


def is_ollama_cloud_model(model_id: str) -> bool:
    """Recognize Ollama's cloud tags under a loopback Ollama connection."""
    tag = model_id.lower().rsplit(":", 1)[-1]
    return tag == "cloud" or tag.endswith("-cloud")


_EMBEDDING_NAME = re.compile(
    r"embed|(?:^|[/_-])(?:bge|gte|e5|mxbai|paraphrase|all-minilm|all-mpnet)(?:[-_:.]|$)"
    r"|(?:^|[/_-])re-?rank",
    re.IGNORECASE,
)


def is_embedding_model(model_id: str) -> bool:
    """Embedding and reranking models return vectors or scores, so they cannot answer a message."""
    return bool(_EMBEDDING_NAME.search(model_id))


def validate_models(kind: str, base_url: str, models: list[ConnectionModel]) -> None:
    if len({m.alias for m in models}) != len(models):
        raise ConnectionConfigError("Model aliases must be unique; choose another alias")
    for model in models:
        ident = model.provider_model_id
        if kind == "ollama" and is_ollama_cloud_model(ident):
            raise ConnectionConfigError("Ollama cloud model IDs cannot be saved as local models")
        if urlsplit(base_url).hostname == "integrate.api.nvidia.com" and "/" not in ident:
            raise ConnectionConfigError(
                "NVIDIA needs the complete model ID, including its namespace (for example nvidia/model-name). Use Check metadata access to find available IDs."
            )
        if kind == "openrouter" and (ident.startswith("openrouter/") or ":" in ident):
            raise ConnectionConfigError(
                "Gateway auto-routing and dynamic model variants are not supported"
            )
        if kind == "groq" and (
            ident.startswith("groq/compound") or ident in {"compound", "compound-beta"}
        ):
            raise ConnectionConfigError("Compound models with implicit tools are not supported")


def require_known_costs(
    kind: str, models: list[ConnectionModel], saved: list[dict] | None = None
) -> None:
    """Refuse a new cloud model whose cost the spending limits could not see.

    Models that were saved before and keep their prices are left alone.
    """
    if kind in LOCAL_KINDS:
        return
    fields = (
        "alias",
        "input_micro_usd_per_1k",
        "output_micro_usd_per_1k",
        "cache_write_micro_usd_per_1k",
        "supports_vision",
    )
    known = {tuple(item.get(f) for f in fields) for item in saved or []}
    for model in models:
        if tuple(getattr(model, f) for f in fields) in known:
            continue
        paid = model.input_micro_usd_per_1k or model.output_micro_usd_per_1k
        if not paid and not model.free_quota_confirmed:
            raise ConnectionConfigError(
                f"{model.provider_model_id} has a price of 0, so spending limits would not see it. "
                "Enter its price, or confirm that your account uses it for free."
            )
        if cache_write_price_missing(kind, model.model_dump()):
            raise ConnectionConfigError(
                f"Enter the cache-write price of {model.provider_model_id}. Some providers charge "
                "more for input that they store for reuse. If the price page lists no such price, "
                "enter the input price."
            )
        if paid and model.supports_vision and model.max_tokens_per_image is None:
            raise ConnectionConfigError(
                f"Enter the most tokens {model.provider_model_id} bills for one image, "
                "or turn image support off for it."
            )


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9 _.-]+$")
    kind: str = Field(
        pattern=r"^(openai|openrouter|groq|nvidia|anthropic|gemini|compatible|ollama|lmstudio|local_openai)$"
    )
    base_url: str | None = Field(default=None, max_length=300)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=4096)
    models: list[ConnectionModel] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def valid_config(self):
        raw_key = clean_api_key(self.api_key.get_secret_value())
        if not raw_key.isascii() or not raw_key.isprintable():
            raise ValueError("The API key contains characters that no key has. Copy it again.")
        self.api_key = SecretStr(raw_key)
        if not raw_key:
            if self.kind not in LOCAL_KINDS:
                raise ValueError("Cloud provider connections require a non-empty API key")
            self.api_key = SecretStr("local-llm-no-key")
        self.base_url = validate_endpoint(
            PRESETS.get(self.kind) or LOCAL_PRESETS.get(self.kind) or self.base_url or "",
            kind=self.kind,
        )
        if raw_key and raw_key in self.model_dump_json(exclude={"api_key"}):
            raise ValueError("Keep the API key only in the credential field")
        validate_models(self.kind, self.base_url, self.models)
        return self


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    add_models: list[ConnectionModel] | None = Field(default=None, min_length=1, max_length=30)
    models: list[ConnectionModel] | None = Field(default=None, min_length=1, max_length=30)

    @model_validator(mode="after")
    def one_model_operation(self):
        if self.models is not None and self.add_models is not None:
            raise ValueError("Use either models or add_models, not both")
        return self


def vault() -> Fernet:
    with _vault_lock:
        return _load_vault()


def _load_vault() -> Fernet:
    supplied = os.getenv("COMPUTEFLOW_VAULT_KEY")
    if supplied:
        return Fernet(supplied.encode())
    path = Path(os.getenv("COMPUTEFLOW_VAULT_PATH", ".computeflow/provider.key"))
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as output:
            output.write(Fernet.generate_key())
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Provider vault key must be owned by this user with mode 0600")
        return Fernet(source.read())


def public_connection(row: ProviderConnectionRow) -> dict:
    config = json.loads(row.config_json)
    is_local = config.get("kind") in LOCAL_KINDS
    return {
        "id": row.id,
        "name": config["name"],
        "kind": config["kind"],
        "base_url": config["base_url"],
        "enabled": bool(row.enabled),
        "health": row.health,
        "credential_status": "not_required" if is_local else "stored_encrypted",
        "local": is_local,
        "synthetic": False,
        "models": [f"{row.id}:{m['alias']}" for m in config["models"]],
        "model_config": config["models"],
        "created_at": row.created_at,
        "price_status": "local_free_unverified" if is_local else "user_supplied_unverified",
        # CF-161: cloud prices change; flag user-supplied prices that have not been re-checked.
        "stale_price_models": [] if is_local else stale_price_aliases(config["models"]),
        "missing_cache_write_price_models": [
            m["alias"] for m in config["models"] if cache_write_price_missing(config["kind"], m)
        ],
    }


PRICE_STALE_AFTER_DAYS = int(os.getenv("COMPUTEFLOW_PRICE_STALE_DAYS", "90"))


def stale_price_aliases(models: list[dict], today: date | None = None) -> list[str]:
    """Aliases whose recorded price check is older than the staleness window."""
    today = today or datetime.now(UTC).date()
    stale = []
    for model in models:
        try:
            checked = date.fromisoformat(str(model.get("price_checked_on")))
        except ValueError:
            stale.append(model.get("alias", "?"))
            continue
        if (today - checked).days > PRICE_STALE_AFTER_DAYS:
            stale.append(model.get("alias", "?"))
    return stale


def list_connections(store: Store, *, include_deleted: bool = False) -> list[dict]:
    with Session(store.engine) as session:
        return [
            public_connection(row)
            for row in session.scalars(select(ProviderConnectionRow))
            if include_deleted or row.health != DELETED
        ]


def create_connection(store: Store, config: ConnectionCreate) -> dict:
    encrypted = vault().encrypt(config.api_key.get_secret_value().encode()).decode()
    with Session(store.engine) as session:
        row = ProviderConnectionRow(
            id=str(uuid4()),
            config_json=config.model_dump_json(exclude={"api_key"}),
            encrypted_key=encrypted,
            enabled=1,
            health="not_checked",
            created_at=datetime.now(UTC).isoformat(),
        )
        session.add(row)
        session.commit()
        return public_connection(row)


def update_connection(store: Store, connection_id: str, update: ConnectionUpdate) -> dict:
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        if row is None or row.health == DELETED:
            raise ValueError("Provider connection not found")
        config = json.loads(row.config_json)
        require_known_costs(
            config["kind"], update.models or update.add_models or [], config["models"]
        )
        if update.models is not None:
            config["models"] = [m.model_dump(mode="json") for m in update.models]
        if update.add_models is not None:
            existing = {m["alias"] for m in config["models"]}
            for model in update.add_models:
                if model.alias in existing:
                    raise ConnectionConfigError(
                        "Model alias already exists on this provider; choose a different alias or edit the existing model"
                    )
                existing.add(model.alias)
                config["models"].append(model.model_dump(mode="json"))
        if update.models is not None or update.add_models is not None or update.api_key is not None:
            try:
                credential = (
                    update.api_key.get_secret_value()
                    if update.api_key is not None
                    else vault().decrypt(row.encrypted_key.encode()).decode()
                )
            except InvalidToken as exc:
                raise ValueError("Provider credential cannot be decrypted with this vault") from exc
            # Validate the whole proposed state before changing any persisted fields.
            validated = ConnectionCreate(**config, api_key=SecretStr(credential))
            row.config_json = validated.model_dump_json(exclude={"api_key"})
            if update.api_key is not None:
                row.encrypted_key = vault().encrypt(
                    validated.api_key.get_secret_value().encode()
                ).decode()
                row.health = "not_checked"
        if update.enabled is not None:
            row.enabled = int(update.enabled)
        session.commit()
        return public_connection(row)


def delete_connection(store: Store, connection_id: str) -> dict:
    """Remove a connection and its stored key for good; keep the prices behind past charges."""
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        if row is None or row.health == DELETED:
            raise ValueError("Provider connection not found")
        row.enabled = 0
        row.health = DELETED
        # Still decryptable, because backups check that every row matches its vault.
        row.encrypted_key = vault().encrypt(DELETED.encode()).decode()
        session.commit()
    return {"deleted": True, "accounting_retained": True}


def load_connection(store: Store, connection_id: str) -> tuple[dict, str]:
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        if row is None or not row.enabled:
            raise ValueError("Provider connection is unavailable")
        config = json.loads(row.config_json)
        validate_endpoint(
            config["base_url"], kind=config.get("kind", "compatible")
        )  # Re-check administrator allowlist on every dispatch.
        try:
            key = vault().decrypt(row.encrypted_key.encode()).decode()
        except InvalidToken as error:
            raise ValueError("Provider credential cannot be decrypted with this vault") from error
        return config, clean_api_key(key)


def configured_models(
    store: Store, *, include_deleted: bool = False
) -> tuple[ModelDescriptor, ...]:
    def paid(connection: dict, model: dict) -> bool:
        return not connection["local"] and bool(
            model["input_micro_usd_per_1k"] or model["output_micro_usd_per_1k"]
        )

    return tuple(
        ModelDescriptor(
            id=f"{connection['id']}:{model['alias']}",
            provider=connection["id"],
            provider_model_id=model["provider_model_id"],
            tier=model["tier"],
            context_limit=min(
                model["context_limit"], long_prompt_tokens(model["provider_model_id"])
            )
            if paid(connection, model)
            else model["context_limit"],
            output_limit=model["output_limit"],
            input_micro_usd_per_1k=model["input_micro_usd_per_1k"],
            output_micro_usd_per_1k=model["output_micro_usd_per_1k"],
            cached_input_micro_usd_per_1k=model.get("cached_input_micro_usd_per_1k"),
            cache_write_micro_usd_per_1k=model.get("cache_write_micro_usd_per_1k"),
            extended_cache_write_micro_usd_per_1k=model.get(
                "extended_cache_write_micro_usd_per_1k"
            ),
            cache_write_price_missing=cache_write_price_missing(connection["kind"], model),
            price_snapshot_id=f"user:{model['price_checked_on']}:{model['price_source']}",
            enabled=connection["enabled"]
            and not is_embedding_model(model["provider_model_id"])
            and not (
                connection["kind"] == "ollama"
                and is_ollama_cloud_model(model["provider_model_id"])
            ),
            synthetic=False,
            token_parameter=model["token_parameter"],
            input_token_overhead=model.get("input_token_overhead", 256),
            supports_tools=bool(model.get("supports_tools", False)),
            supports_vision=bool(model.get("supports_vision", False))
            and (not paid(connection, model) or model.get("max_tokens_per_image") is not None),
            max_tokens_per_image=model.get("max_tokens_per_image") or 512,
        )
        for connection in list_connections(store, include_deleted=include_deleted)
        for model in connection["model_config"]
    )
