"""Local single-user provider configuration; credentials never enter public records."""

import json
import os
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
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
}
_vault_lock = RLock()


def validate_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    hosts = {
        h.strip()
        for h in os.getenv(
            "COMPUTEFLOW_PROVIDER_HOSTS", "openrouter.ai,api.groq.com,integrate.api.nvidia.com"
        ).split(",")
        if h.strip()
    }
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or "%" in parsed.path
        or ".." in parsed.path
        or "\\" in value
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
    price_source: str = Field(min_length=1, max_length=300, pattern=r"^https://[^\s]+$")
    price_checked_on: date
    token_parameter: str = Field(
        default="max_tokens", pattern=r"^(max_tokens|max_completion_tokens)$"
    )
    input_token_overhead: int = Field(default=256, ge=0, le=100_000)

    @model_validator(mode="after")
    def valid_limits(self):
        if self.output_limit > self.context_limit:
            raise ValueError("Output limit must not exceed context limit")
        if self.price_checked_on > datetime.now(UTC).date():
            raise ValueError("Price snapshot date cannot be in the future")
        return self


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9 _-]+$")
    kind: str = Field(pattern=r"^(openrouter|groq|compatible)$")
    base_url: str | None = Field(default=None, max_length=300)
    api_key: SecretStr = Field(min_length=1, max_length=4096)
    models: list[ConnectionModel] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def valid_config(self):
        self.base_url = validate_endpoint(PRESETS.get(self.kind) or self.base_url or "")
        if self.api_key.get_secret_value() in self.model_dump_json(exclude={"api_key"}):
            raise ValueError("Keep the API key only in the credential field")
        if len({m.alias for m in self.models}) != len(self.models):
            raise ValueError("Model aliases must be unique")
        for model in self.models:
            model_id = model.provider_model_id
            if self.kind == "openrouter" and (model_id.startswith("openrouter/") or ":" in model_id):
                raise ValueError("Gateway auto-routing and dynamic model variants are not supported")
            if self.kind == "groq" and (
                model_id.startswith("groq/compound") or model_id in {"compound", "compound-beta"}
            ):
                raise ValueError("Compound models with implicit tools are not supported")
        return self


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)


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
    return {
        "id": row.id,
        "name": config["name"],
        "kind": config["kind"],
        "base_url": config["base_url"],
        "enabled": bool(row.enabled),
        "health": row.health,
        "credential_status": "stored_encrypted",
        "synthetic": False,
        "models": [f"{row.id}:{m['alias']}" for m in config["models"]],
        "model_config": config["models"],
        "created_at": row.created_at,
        "price_status": "user_supplied_unverified",
    }


def list_connections(store: Store) -> list[dict]:
    with Session(store.engine) as session:
        return [public_connection(row) for row in session.scalars(select(ProviderConnectionRow))]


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
        if row is None:
            raise ValueError("Provider connection not found")
        if update.api_key is not None:
            if update.api_key.get_secret_value() in row.config_json:
                raise ValueError("Keep the API key only in the credential field")
            row.encrypted_key = vault().encrypt(update.api_key.get_secret_value().encode()).decode()
            row.health = "not_checked"
        if update.enabled is not None:
            row.enabled = int(update.enabled)
        session.commit()
        return public_connection(row)


def load_connection(store: Store, connection_id: str) -> tuple[dict, str]:
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        if row is None or not row.enabled:
            raise ValueError("Provider connection is unavailable")
        config = json.loads(row.config_json)
        validate_endpoint(config["base_url"])  # Re-check administrator allowlist on every dispatch.
        try:
            key = vault().decrypt(row.encrypted_key.encode()).decode()
        except InvalidToken as error:
            raise ValueError("Provider credential cannot be decrypted with this vault") from error
        return config, key


def configured_models(store: Store) -> tuple[ModelDescriptor, ...]:
    return tuple(
        ModelDescriptor(
            id=f"{connection['id']}:{model['alias']}",
            provider=connection["id"],
            provider_model_id=model["provider_model_id"],
            tier=model["tier"],
            context_limit=model["context_limit"],
            output_limit=model["output_limit"],
            input_micro_usd_per_1k=model["input_micro_usd_per_1k"],
            output_micro_usd_per_1k=model["output_micro_usd_per_1k"],
            price_snapshot_id=f"user:{model['price_checked_on']}:{model['price_source']}",
            enabled=connection["enabled"],
            synthetic=False,
            token_parameter=model["token_parameter"],
            input_token_overhead=model.get("input_token_overhead", 256),
        )
        for connection in list_connections(store)
        for model in connection["model_config"]
    )
