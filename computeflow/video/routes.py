"""HTTP routes of the Videos page."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field

from computeflow.video import script
from computeflow.video.media import MediaError
from computeflow.video.projects import (
    Brief,
    Project,
    ProjectNotFound,
    ProjectUpdate,
    Role,
    StaleProject,
    Strict,
    Style,
)
from computeflow.video.script import UnreadableAnswer
from computeflow.video.studio import MAX_UPLOAD_BYTES, MEDIA_SUFFIXES, Busy, VideoService, plan_key
from computeflow.video.voice import VoiceError, voice_for

# (prompt, output tokens, model, USD cap) -> the model's answer
Ask = Callable[[str, int, str, Decimal], Awaitable[str]]
# Room for models that think before they answer.
THINKING_TOKENS = 2000


class Writer(Strict):
    model: str = Field(min_length=1, max_length=200)
    usd_cap: Decimal = Field(default=Decimal(0), ge=0, le=100)


class TopicsInput(Writer):
    subject: str = Field(min_length=2, max_length=300)


class ScriptInput(Writer):
    notes: str = Field(default="", max_length=1000)


class ScenesInput(Strict):
    # No model: OpenFlow splits the script and places the files by itself.
    model: str | None = Field(default=None, min_length=1, max_length=200)
    usd_cap: Decimal = Field(default=Decimal(0), ge=0, le=100)
    notes: str = Field(default="", max_length=1000)
    improve: bool = False


class SettingsInput(Strict):
    engine_url: str = Field(min_length=8, max_length=300)
    quality: Literal["standard", "high"] = "standard"


class AssetInput(Strict):
    role: Role | None = None
    note: str | None = Field(default=None, max_length=300)


class refusals:
    """Turn known problems into answers that the page can show."""

    CODES = (
        (ProjectNotFound, 404),
        ((StaleProject, Busy), 409),
        ((UnreadableAnswer,), 502),
        ((MediaError, VoiceError, ValueError), 422),
    )

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind, error, _trace) -> None:
        for kinds, code in self.CODES:
            if isinstance(error, kinds):
                raise HTTPException(code, str(error)) from error


def view(project: Project) -> dict:
    data = project.model_dump()
    for asset in data["assets"]:
        del asset["file"]
    if data["video"]:
        data["video"]["current"] = data["video"].pop("key") == plan_key(project)
    return data


def build_router(service: Callable[[], VideoService], ask: Ask) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.get("/video-tools")
    def tools() -> dict:
        return service().tools()

    @router.put("/video-tools")
    def save_tools(settings: SettingsInput) -> dict:
        with refusals():
            service().save_settings(settings.engine_url, settings.quality)
        return service().tools()

    @router.post("/video-tools/voice", status_code=202)
    async def install_voice() -> dict:
        with refusals():
            service().install_voice()
        return {"started": True}

    @router.post("/video-tools/topics")
    async def topics(body: TopicsInput) -> dict:
        with refusals():
            answer = await ask(
                script.topics_prompt(body.subject), 400 + THINKING_TOKENS, body.model, body.usd_cap
            )
            return {"topics": script.read_topics(answer)}

    @router.get("/videos")
    def listing() -> dict:
        return {"videos": service().store.listing()}

    @router.post("/videos", status_code=201)
    def create(brief: Brief) -> dict:
        return view(service().store.create(brief, Style(voice=voice_for(brief.language))))

    @router.get("/videos/{project_id}")
    def read(project_id: str) -> dict:
        with refusals():
            return view(service().store.get(project_id))

    @router.patch("/videos/{project_id}")
    def update(project_id: str, body: ProjectUpdate) -> dict:
        with refusals():
            return view(service().store.update(project_id, body))

    @router.post("/videos/{project_id}/delete")
    def delete(project_id: str) -> dict:
        with refusals():
            service().delete(project_id)
        return {"deleted": True}

    @router.post("/videos/{project_id}/script")
    async def write_script(project_id: str, body: ScriptInput) -> dict:
        with refusals():
            project = service().store.get(project_id)
            tokens = round(project.brief.seconds * script.WORDS_PER_SECOND * 3) + 200
            prompt = script.script_prompt(project.brief, project.assets, project.script, body.notes)
            answer = await ask(prompt, tokens + THINKING_TOKENS, body.model, body.usd_cap)
            text = script.clean_script(answer)

            def edit(current: Project) -> None:
                current.script, current.script_source = text, "ai"

            return view(service().store.change(project_id, edit, revision=project.revision))

    @router.post("/videos/{project_id}/scenes")
    async def plan_scenes(project_id: str, body: ScenesInput) -> dict:
        with refusals():
            project = service().store.get(project_id)
            lines = script.split_script(project.script)
            if not lines:
                raise ValueError("Write or paste a script first")
            review: list[str] = []
            if body.model is None:
                scenes = script.simple_scenes(project, lines)
            else:
                prompt = script.scenes_prompt(project, lines, body.notes, body.improve)
                tokens = 160 * (len(lines) + script.MAX_ADDED) + 400 + THINKING_TOKENS
                answer = await ask(prompt, tokens, body.model, body.usd_cap)
                scenes, review = script.read_scenes(answer, project, lines, body.improve)

            def edit(current: Project) -> None:
                current.scenes, current.review = scenes, review

            return view(service().store.change(project_id, edit, revision=project.revision))

    @router.post("/videos/{project_id}/assets", status_code=201)
    async def upload(
        project_id: str,
        request: Request,
        name: str = Query(min_length=1, max_length=300),
        role: Role = "other",
    ) -> dict:
        with refusals():
            folder = service().store.folder(project_id) / "work"
            service().store.get(project_id)
            part = folder / f"upload-{uuid4().hex}{Path(name).suffix[:6]}"
            try:
                size = 0
                with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(413, "Use files below 1 GB")
                        out.write(chunk)
                if not size:
                    raise ValueError("The file is empty")
                return view(
                    await asyncio.to_thread(service().add_asset, project_id, part, name, role)
                )
            finally:
                part.unlink(missing_ok=True)

    @router.patch("/videos/{project_id}/assets/{asset_id}")
    def edit_asset(project_id: str, asset_id: str, body: AssetInput) -> dict:
        with refusals():
            return view(service().edit_asset(project_id, asset_id, body.role, body.note))

    @router.post("/videos/{project_id}/assets/{asset_id}/delete")
    def remove_asset(project_id: str, asset_id: str) -> dict:
        with refusals():
            return view(service().remove_asset(project_id, asset_id))

    @router.get("/videos/{project_id}/assets/{asset_id}/file")
    def asset_file(project_id: str, asset_id: str, small: bool = False) -> FileResponse:
        with refusals():
            project = service().store.get(project_id)
            asset = next((a for a in project.assets if a.id == asset_id), None)
            if asset is None:
                raise ProjectNotFound("File not found")
            path = service().asset_path(project_id, asset, small=small)
            return _file(path, MEDIA_SUFFIXES[path.suffix])

    @router.post("/videos/{project_id}/render", status_code=202)
    async def render(project_id: str) -> dict:
        with refusals():
            return view(service().start(project_id))

    @router.post("/videos/{project_id}/render/cancel")
    def cancel(project_id: str) -> dict:
        with refusals():
            service().store.get(project_id)
        service().cancel(project_id)
        return {"stopping": True}

    @router.get("/videos/{project_id}/file")
    def video_file(project_id: str) -> FileResponse:
        with refusals():
            return _file(service().store.folder(project_id) / "video.mp4", "video/mp4")

    @router.get("/videos/{project_id}/poster")
    def poster(project_id: str) -> FileResponse:
        with refusals():
            return _file(service().store.folder(project_id) / "poster.jpg", "image/jpeg")

    return router


def _file(path: Path, kind: str) -> FileResponse:
    if not path.is_file():
        raise ProjectNotFound("File not found")
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, no-cache"})
