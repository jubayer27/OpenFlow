"""HTTP routes of the Videos page."""

import asyncio
import concurrent.futures
import os
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from typing import Literal, NamedTuple
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field, SecretStr

from computeflow.video import script
from computeflow.video.check import Checker, CheckUnavailable
from computeflow.video.engine import Cancelled, EngineError
from computeflow.video.media import MediaError
from computeflow.video.projects import (
    BRAND_ID,
    Brief,
    Project,
    ProjectNotFound,
    ProjectUpdate,
    Role,
    StaleProject,
    Strict,
)
from computeflow.video.script import UnreadableAnswer
from computeflow.video.studio import MAX_UPLOAD_BYTES, MEDIA_SUFFIXES, Busy, VideoService, plan_key
from computeflow.video.voice import VoiceError


class Answer(NamedTuple):
    text: str
    cost_usd: Decimal | None  # None when the provider did not report enough to know


# (prompt, output tokens, model, USD cap, pictures) -> the model's answer
Ask = Callable[..., Awaitable[Answer]]
# model -> whether it runs on this computer; refuses a model that cannot see pictures
Sees = Callable[[str], bool]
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


class CheckInput(Writer):
    """The model that looks at every new picture and clip. The cap covers all checks together."""


class RenderInput(Strict):
    check: CheckInput | None = None


class AutoInput(ScenesInput):
    """Everything from the script to the finished video, without a question in between."""

    check: CheckInput | None = None


class SettingsInput(Strict):
    # Giving an address means the owner's own ComfyUI is used from now on.
    engine_url: str | None = Field(default=None, min_length=8, max_length=300)
    quality: Literal["pictures", "standard", "high"] | None = None
    # Whether free photo libraries may be asked, and the owner's own key for one of them.
    stock: bool | None = None
    pexels_key: SecretStr | None = Field(default=None, max_length=100)


class SetupInput(Strict):
    choice: Literal["pictures", "standard", "high"]
    speech: bool = False


class AssetInput(Strict):
    role: Role | None = None
    note: str | None = Field(default=None, max_length=300)


class refusals:
    """Turn known problems into answers that the page can show."""

    CODES = (
        (ProjectNotFound, 404),
        ((StaleProject, Busy), 409),
        ((UnreadableAnswer,), 502),
        ((MediaError, VoiceError, EngineError, ValueError), 422),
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


def build_router(service: Callable[[], VideoService], ask: Ask, sees: Sees) -> APIRouter:
    router = APIRouter(prefix="/v1")

    async def new_script(project: Project, writer: Writer, notes: str) -> Project:
        tokens = round(project.brief.seconds * script.WORDS_PER_SECOND * 3) + 200
        prompt = script.script_prompt(project.brief, project.assets, project.script, notes)
        answer = await ask(prompt, tokens + THINKING_TOKENS, writer.model, writer.usd_cap)
        text = script.clean_script(answer.text)

        def edit(current: Project) -> None:
            current.script, current.script_source = text, "ai"

        return service().store.change(project.id, edit, revision=project.revision)

    async def new_plan(project: Project, body: ScenesInput) -> Project:
        lines = script.split_script(project.script)
        if not lines:
            raise ValueError("Write or paste a script first")
        review: list[str] = []
        mood = ""
        means = await asyncio.to_thread(service().means)
        if body.model is None:
            scenes = script.simple_scenes(project, lines, means)
        else:
            prompt = script.scenes_prompt(project, lines, body.notes, body.improve, means)
            tokens = 160 * (len(lines) + script.MAX_ADDED) + 400 + THINKING_TOKENS
            answer = await ask(prompt, tokens, body.model, body.usd_cap)
            scenes, review, mood = script.read_scenes(
                answer.text, project, lines, body.improve, means)

        def edit(current: Project) -> None:
            current.scenes, current.review, current.mood = scenes, review, mood

        return service().store.change(project.id, edit, revision=project.revision)

    def build_checker(check: CheckInput | None) -> Checker | None:
        if check is None:
            return None
        local = sees(check.model)
        loop = asyncio.get_running_loop()
        left = check.usd_cap

        def look(prompt: str, pictures: list[Path]) -> str:
            """Runs in the render thread, so it hands the question to the server's own loop."""
            nonlocal left
            if check.usd_cap and left <= 0:
                raise CheckUnavailable("The spending limit for checks is used up.")
            waiting = asyncio.run_coroutine_threadsafe(
                ask(prompt, 400 + THINKING_TOKENS, check.model, left, pictures), loop
            )
            while True:
                try:
                    answer = waiting.result(0.5)
                    break
                except concurrent.futures.TimeoutError:
                    if service().stopping:
                        waiting.cancel()
                        raise Cancelled from None
                except HTTPException as error:
                    raise CheckUnavailable(str(error.detail)) from error
            # An unknown cost could be the whole limit.
            left -= left if answer.cost_usd is None else answer.cost_usd
            return answer.text

        return Checker(look, check.model, local=local)

    @router.get("/video-tools")
    def tools() -> dict:
        return service().tools()

    @router.put("/video-tools")
    def save_tools(settings: SettingsInput) -> dict:
        with refusals():
            changes = settings.model_dump(exclude_none=True, exclude={"pexels_key"})
            if settings.pexels_key is not None:
                service().save_pexels_key(settings.pexels_key.get_secret_value().strip())
            if settings.engine_url:
                changes["managed"] = False
            service().save_settings(**changes)
        return service().tools()

    @router.post("/video-tools/setup", status_code=202)
    async def set_up(body: SetupInput) -> dict:
        with refusals():
            await service().start_setup(body.choice, body.speech)
        return {"started": True}

    @router.post("/video-tools/setup/cancel")
    def cancel_setup() -> dict:
        service().cancel_setup()
        return {"stopping": True}

    @router.post("/video-tools/setup/remove")
    def remove_setup() -> dict:
        with refusals():
            service().remove_engine()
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
            return {"topics": script.read_topics(answer.text)}

    @router.get("/videos")
    def listing() -> dict:
        return {"videos": service().store.listing()}

    @router.post("/videos", status_code=201)
    def create(brief: Brief, brand: bool = False) -> dict:
        with refusals():
            return view(service().create(brief, brand))

    @router.get("/video-brand")
    def brand() -> dict:
        """The files and the style that new videos start with."""
        return view(service().store.brand())

    @router.post("/videos/{project_id}/keep")
    def keep(project_id: str) -> dict:
        with refusals():
            return view(service().keep_for_brand(project_id))

    @router.get("/videos/{project_id}")
    def read(project_id: str) -> dict:
        if project_id == BRAND_ID:
            return brand()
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
            return view(await new_script(project, body, body.notes))

    @router.post("/videos/{project_id}/scenes")
    async def plan_scenes(project_id: str, body: ScenesInput) -> dict:
        with refusals():
            return view(await new_plan(service().store.get(project_id), body))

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
    async def render(project_id: str, body: RenderInput | None = None) -> dict:
        with refusals():
            return view(service().start(project_id, build_checker(body.check if body else None)))

    @router.post("/videos/{project_id}/auto", status_code=202)
    async def auto(project_id: str, body: AutoInput) -> dict:
        """Script, scene plan, voice, pictures, clips, checks and the finished file in one go."""

        async def prepare(report) -> None:
            project = service().store.get(project_id)
            if not project.script.strip():
                report(0, "Writing the script")
                project = await twice(lambda: new_script(project, body, body.notes))
            report(0, "Reviewing the script and planning the scenes")
            try:
                await twice(lambda: new_plan(service().store.get(project_id), body))
            except UnreadableAnswer:
                # A weak model must not end the run: OpenFlow plans the scenes itself.
                await new_plan(service().store.get(project_id), ScenesInput())
                note = "The model gave no usable plan, so OpenFlow planned the scenes by itself."
                service().store.change(project_id, lambda p: p.review.append(note))
            await service().get_voice(project_id, report)

        with refusals():
            project = service().store.get(project_id)
            if body.model is None and not project.script.strip():
                raise ValueError("Paste a script, or choose a model that writes one")
            return view(service().start(project_id, build_checker(body.check), prepare))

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


async def twice(step: Callable[[], Awaitable[Project]]) -> Project:
    """Small models sometimes miss the requested format, and a second try often works."""
    try:
        return await step()
    except UnreadableAnswer:
        return await step()


def _file(path: Path, kind: str) -> FileResponse:
    if not path.is_file():
        raise ProjectNotFound("File not found")
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, no-cache"})
