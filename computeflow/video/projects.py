"""Video projects as private folders: one JSON file, the owner's files, and the rendered clips."""

import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PROJECT_ID = re.compile(r"vid-[a-f0-9]{32}")
# The brand kit is a project without scenes: files and a style that new videos start with.
BRAND_ID = "vid-" + "0" * 32
MAX_SCENES = 60
MAX_SCRIPT = 12_000

Format = Literal["portrait", "landscape", "square"]
Role = Literal["person", "logo", "product", "footage", "music", "other"]
# "graphic" is drawn by OpenFlow, and "stock" is a free photo or film from the internet.
Visual = Literal["generate", "asset", "presenter", "graphic", "stock"]
Kind = Literal[
    "title", "object", "points", "steps", "number", "bars", "compare", "quote", "closing"
]
Music = Literal["auto", "none", "upbeat", "calm", "inspiring", "serious", "energetic"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Brief(Strict):
    topic: str = Field(min_length=1, max_length=300)
    audience: str = Field(default="", max_length=200)
    tone: str = Field(default="clear and friendly", max_length=100)
    seconds: int = Field(default=45, ge=10, le=600)
    format: Format = "portrait"
    language: str = Field(default="English", min_length=1, max_length=40)


class Style(Strict):
    accent: str = Field(default="#F2B705", pattern=r"^#[0-9A-Fa-f]{6}$")
    look: str = Field(
        default="cinematic, natural light, realistic, shallow depth of field", max_length=300
    )
    voice: str = Field(default="af_heart", max_length=40)
    captions: bool = True
    show_logo: bool = True
    theme: Literal["midnight", "clean", "vivid"] = "midnight"
    transition: Literal["auto", "fade", "slide", "cut"] = "auto"
    # The owner's own music file wins over these tracks.
    music: Music = "auto"
    music_volume: int = Field(default=22, ge=0, le=100)
    effects_volume: int = Field(default=45, ge=0, le=100)


class Asset(Strict):
    id: str = Field(pattern=r"^a[a-f0-9]{12}$")
    name: str = Field(max_length=160)
    kind: Literal["image", "video", "audio"]
    role: Role = "other"
    note: str = Field(default="", max_length=300)
    file: str = Field(pattern=r"^a[a-f0-9]{12}\.[a-z0-9]{2,5}$")
    width: int = 0
    height: int = 0
    seconds: float = 0
    has_sound: bool = False


class Item(Strict):
    """One row of a list, one step, one side of a comparison, or one bar."""

    text: str = Field(default="", max_length=80)
    icon: str = Field(default="", max_length=60)
    value: str = Field(default="", max_length=20)


class Graphic(Strict):
    """What a drawn scene shows. Its title is the heading of the scene."""

    kind: Kind = "title"
    icon: str = Field(default="", max_length=60)
    value: str = Field(default="", max_length=20)
    items: list[Item] = Field(default_factory=list, max_length=5)
    # In a comparison: the side that wins, if one does.
    better: Literal[0, 1] | None = None


class Scene(Strict):
    id: str = Field(default_factory=lambda: "s" + uuid4().hex[:12], pattern=r"^s[a-f0-9]{12}$")
    narration: str = Field(default="", max_length=600)
    heading: str = Field(default="", max_length=90)
    visual: Visual = "generate"
    graphic: Graphic | None = None
    # English words to look for in the free photo libraries.
    search: str = Field(default="", max_length=100)
    asset_id: str | None = Field(default=None, pattern=r"^a[a-f0-9]{12}$")
    prompt: str = Field(default="", max_length=1200)
    clip_start: float = Field(default=0, ge=0, le=36_000)
    # Play the owner's clip with its own sound instead of a spoken line.
    clip_sound: bool = False
    # Let the video model move the owner's picture. Off, the picture itself is never altered.
    animate: bool = False
    added: bool = False
    take: int = Field(default=1, ge=1, le=10_000)

    @model_validator(mode="before")
    @classmethod
    def from_card(cls, data):
        """Text cards of older videos are title graphics now."""
        if isinstance(data, dict) and data.get("visual") == "card":
            return {**data, "visual": "graphic", "graphic": {"kind": "title"}}
        return data

    @field_validator("narration", "heading", "prompt", "search")
    @classmethod
    def one_line(cls, value: str) -> str:
        return " ".join(value.split())


class Project(Strict):
    id: str
    revision: int = 0
    created_at: str
    updated_at: str
    brief: Brief
    script: str = Field(default="", max_length=MAX_SCRIPT)
    script_source: Literal["none", "ai", "user"] = "none"
    review: list[str] = Field(default_factory=list)
    assets: list[Asset] = Field(default_factory=list, max_length=40)
    scenes: list[Scene] = Field(default_factory=list, max_length=MAX_SCENES)
    style: Style = Field(default_factory=Style)
    # The music that fits, chosen with the scenes.
    mood: str = Field(default="", max_length=20)
    job: dict | None = None
    video: dict | None = None


class ProjectUpdate(Strict):
    """Fields the owner edits. Everything else is written by OpenFlow."""

    revision: int = Field(ge=0)
    brief: Brief | None = None
    script: str | None = Field(default=None, max_length=MAX_SCRIPT)
    scenes: list[Scene] | None = Field(default=None, max_length=MAX_SCENES)
    style: Style | None = None


class ProjectNotFound(LookupError):
    pass


class StaleProject(ValueError):
    pass


def videos_root() -> Path:
    vault = Path(os.getenv("COMPUTEFLOW_VAULT_PATH", ".computeflow/provider.key"))
    return vault.resolve().parent / "Videos"


def now() -> str:
    return datetime.now(UTC).isoformat()


def write_private(path: Path, data: bytes) -> None:
    """Replace a file in one step, so that a crash never leaves half of it."""
    part = path.with_name(f".{path.name}.{uuid4().hex[:8]}")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class ProjectStore:
    def __init__(self, root: Path | None = None):
        self.root = root or videos_root()
        self._lock = RLock()

    def folder(self, project_id: str) -> Path:
        if not PROJECT_ID.fullmatch(project_id):
            raise ProjectNotFound("Video not found")
        return self.root / project_id

    def create(self, brief: Brief, style: Style | None = None, project_id: str = "") -> Project:
        stamp = now()
        project = Project(
            id=project_id or "vid-" + uuid4().hex, brief=brief, style=style or Style(), created_at=stamp,
            updated_at=stamp,
        )
        for name in ("assets", "work"):
            (self.folder(project.id) / name).mkdir(mode=0o700, parents=True)
        self._save(project)
        return project

    def brand(self) -> Project:
        with self._lock:
            try:
                return self.get(BRAND_ID)
            except ProjectNotFound:
                return self.create(Brief(topic="Brand kit"), project_id=BRAND_ID)

    def _save(self, project: Project) -> None:
        data = project.model_dump_json(indent=1).encode()
        write_private(self.folder(project.id) / "project.json", data)

    def get(self, project_id: str) -> Project:
        try:
            raw = (self.folder(project_id) / "project.json").read_bytes()
        except FileNotFoundError as error:
            raise ProjectNotFound("Video not found") from error
        return Project.model_validate_json(raw)

    def listing(self) -> list[dict]:
        found = []
        for path in self.root.iterdir() if self.root.is_dir() else ():
            if not PROJECT_ID.fullmatch(path.name) or path.name == BRAND_ID:
                continue
            try:
                project = self.get(path.name)
            except (ProjectNotFound, ValueError):
                continue  # one unreadable project must not hide the others
            found.append(
                {
                    "id": project.id,
                    "topic": project.brief.topic,
                    "updated_at": project.updated_at,
                    "scenes": len(project.scenes),
                    "ready": project.video is not None,
                    "running": bool(project.job and project.job["status"] == "running"),
                }
            )
        return sorted(found, key=lambda item: item["updated_at"], reverse=True)

    def change(self, project_id: str, edit, *, revision: int | None = None) -> Project:
        """Apply `edit(project)` under a lock. A given revision must still be current."""
        with self._lock:
            project = self.get(project_id)
            if revision is not None and revision != project.revision:
                raise StaleProject("This video was changed in another window. Reload it first.")
            edit(project)
            project = Project.model_validate(project.model_dump())
            project.revision += 1
            project.updated_at = now()
            self._save(project)
            return project

    def set_job(self, project_id: str, job: dict | None, **fields) -> None:
        """Progress is not an edit, so it leaves the revision alone."""
        with self._lock:
            project = self.get(project_id)
            project.job = job
            for name, value in fields.items():
                setattr(project, name, value)
            self._save(project)

    def update(self, project_id: str, update: ProjectUpdate) -> Project:
        def edit(project: Project) -> None:
            if update.brief is not None:
                project.brief = update.brief
            if update.script is not None and update.script != project.script:
                project.script = update.script
                project.script_source = "user"
            if update.style is not None:
                project.style = update.style
            if update.scenes is not None:
                known = {asset.id for asset in project.assets}
                if len({scene.id for scene in update.scenes}) != len(update.scenes):
                    raise ValueError("Two scenes have the same ID")
                if any(scene.asset_id not in known | {None} for scene in update.scenes):
                    raise ValueError("A scene uses a file that is no longer in this video")
                project.scenes = update.scenes

        return self.change(project_id, edit, revision=update.revision)

    def delete(self, project_id: str) -> None:
        with self._lock:
            folder = self.folder(project_id)
            if not folder.is_dir():
                raise ProjectNotFound("Video not found")
            shutil.rmtree(folder)

    def delete_all(self) -> int:
        with self._lock:
            projects = [
                path
                for path in (self.root.iterdir() if self.root.is_dir() else ())
                if PROJECT_ID.fullmatch(path.name) and path.is_dir() and not path.is_symlink()
            ]
            for path in projects:
                shutil.rmtree(path)
            return sum(path.name != BRAND_ID for path in projects)

    def recover(self) -> None:
        """A render cannot outlive the process that ran it."""
        for item in self.listing():
            if item["running"]:
                job = self.get(item["id"]).job or {}
                self.set_job(
                    item["id"],
                    {
                        **job,
                        "status": "failed",
                        "message": "OpenFlow was closed during this render. Start it again; "
                        "finished scenes are kept.",
                    },
                )

    def settings(self) -> dict:
        try:
            return json.loads((self.root / "settings.json").read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def save_settings(self, values: dict) -> None:
        with self._lock:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private(self.root / "settings.json", json.dumps(values).encode())
