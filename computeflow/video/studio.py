"""Runs a video project from its scenes to one checked file."""

import asyncio
import hashlib
import os
import re
import shutil
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import numpy as np
from fastapi import HTTPException

from computeflow.video import engine as engines
from computeflow.video import media, script, setup, voice
from computeflow.video.check import Checker, Verdict
from computeflow.video.engine import Cancelled, Engine, EngineError
from computeflow.video.media import FPS, MediaError
from computeflow.video.projects import (
    BRAND_ID,
    Asset,
    Brief,
    Project,
    ProjectNotFound,
    ProjectStore,
    Role,
    Scene,
    Style,
    now,
)
from computeflow.video.script import fingerprint

# Raise this when the drawing changes, so that saved scenes are made again.
LOOK = 1
LEAD, TAIL = 0.25, 0.45
SHORTEST, SILENT_SCENE = 2.0, 3.0
LONGEST_CLIP_SOUND = 90.0
MAX_PARTS = 4
# Clips take minutes and pictures take seconds, so faults should be found in the picture.
PICTURE_TRIES, CLIP_TRIES = 4, 2
TRANSITION_FRAMES = {"fade": 10, "slide": 12, "cut": 0}
MAX_UPLOAD_BYTES = 1_000_000_000
MEDIA_SUFFIXES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/mp4", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav",
    ".aac": "audio/aac", ".ogg": "audio/ogg", ".flac": "audio/flac", ".png": "image/png",
    ".jpg": "image/jpeg",
}


class Busy(RuntimeError):
    pass


def plan_key(project: Project) -> str:
    """Changes when a new render would look or sound different."""
    return fingerprint(
        LOOK,
        project.brief.format,
        project.style.model_dump(),
        [scene.model_dump(exclude={"added"}) for scene in project.scenes],
        [(a.id, a.role) for a in project.assets if a.role in ("logo", "music")],
    )


@dataclass
class Take:
    """One scene while it is being made."""

    scene: Scene
    asset: Asset | None
    index: int
    seconds: float
    audio: np.ndarray | None = None
    words: list[voice.Word] = field(default_factory=list)
    clip: Path | None = None
    how: str = ""
    first: Path | None = None  # the picture a new clip starts from
    checks: list["Shot"] = field(default_factory=list)
    start: float = 0.0
    file: Path | None = None
    key: str = ""

    @property
    def frames(self) -> int:
        return round(self.seconds * FPS)


@dataclass
class Shot:
    """One attempt at a picture or a clip."""

    file: Path
    verdict: Verdict | None
    tries: int


class VideoService:
    def __init__(self, store: ProjectStore | None = None):
        self.store = store or ProjectStore()
        self.voice_folder = self.store.root / "voice"
        self.narrator = voice.Narrator(self.voice_folder)
        self.voice_job: dict | None = None
        self.own_engine = setup.OwnEngine(self.store.root / "engine")
        self.setup_job: dict | None = None
        self._computer: dict | None = None
        self._apple = False
        self._setup_task: asyncio.Task | None = None
        self._setup_stop = threading.Event()
        self._task: asyncio.Task | None = None
        self._voice_task: asyncio.Task | None = None
        self._running: str | None = None
        self._stop = threading.Event()
        self._closing = threading.Event()

    # --- tools ----------------------------------------------------------------------------

    def settings(self) -> dict:
        saved = self.store.settings()
        quality = saved.get("quality")
        return {
            "engine_url": str(saved.get("engine_url") or engines.DEFAULT_URL),
            "quality": quality if quality in ("pictures", "standard", "high") else "standard",
            # OpenFlow's own ComfyUI, or one that the owner runs at `engine_url`.
            "managed": bool(saved.get("managed")) and self.own_engine.installed,
        }

    def save_settings(self, **changes) -> dict:
        if "engine_url" in changes:
            changes["engine_url"] = engines.clean_engine_url(changes["engine_url"])
        values = self.settings() | changes
        self.store.save_settings(values)
        return values

    def engine(self) -> Engine:
        if self.settings()["managed"] and self.own_engine.url:
            return Engine(self.own_engine.url)
        return Engine(self.settings()["engine_url"])

    def computer(self) -> dict:
        if self._computer is None:
            self._computer = setup.this_computer()
        return self._computer

    def engine_status(self) -> dict:
        if self.settings()["managed"]:
            return self.own_engine.status(self.computer())
        return self.engine().status()

    def tools(self) -> dict:
        # Read first: when the job has ended, everything below already shows its result.
        job = self.setup_job
        settings = self.settings()
        return {
            **settings,
            "engine": (status := self.engine_status()),
            "setup": {**self.setup_options(status), "job": job},
            "voice": {
                "supported": voice.supported(),
                "installed": voice.installed(self.voice_folder),
                "download_mb": round(voice.DOWNLOAD_BYTES / 1e6),
                "job": self.voice_job,
            },
            "voices": [
                {"id": key, "name": name, "language": language}
                for key, (name, language, _) in voice.VOICES.items()
            ],
        }

    def install_voice(self) -> None:
        if not voice.supported():
            raise voice.VoiceError("The voice does not run on Macs with an Intel processor")
        if self._voice_task and not self._voice_task.done():
            return
        self.voice_job = {"status": "running", "percent": 0, "message": ""}

        async def work() -> None:
            def progress(count: int) -> None:
                self.voice_job = {
                    "status": "running",
                    "percent": round(100 * count / voice.DOWNLOAD_BYTES),
                    "message": "",
                }

            try:
                await asyncio.to_thread(
                    voice.download, self.voice_folder, progress, self._closing.is_set
                )
                self.voice_job = None
            except (voice.VoiceError, OSError) as error:
                self.voice_job = {"status": "failed", "percent": 0, "message": str(error)}

        self._voice_task = asyncio.create_task(work())

    # --- setting up the AI clips ----------------------------------------------------------

    def setup_options(self, status: dict) -> dict:
        """What this computer can run, what that would download, and what is recommended."""
        own_server = status["connected"] and not self.settings()["managed"]
        computer = self.computer()
        if own_server:
            computer = {
                "kind": "apple" if status["apple"] else "nvidia" if status["graphics"] else "other",
                "name": status["device"], "graphics_gb": status["memory_gb"],
                "memory_gb": status["computer_gb"],
            }
        fits = setup.fitting(computer)
        have = {
            file for ability in engines.needs(computer["kind"] == "apple").values()
            for folder, file in ability
        } - {
            item["file"] for ability in status["abilities"].values() for item in ability["missing"]
        } if status["connected"] else set()

        def bytes_left(choice: str, speech: bool = False) -> int:
            files = setup.files_for(choice, speech, computer["kind"] == "apple")
            return sum(setup.WEIGHTS[file][0] for _, file in files if file not in have)

        first = 0 if status["connected"] or self.own_engine.installed else setup.program_bytes(computer)
        root = self.store.root if self.store.root.exists() else self.store.root.parent
        return {
            "computer": computer,
            # A rented or other computer has to download its own files.
            "possible": computer["kind"] != "other" and (not own_server or status["this_computer"]),
            "installs_engine": bool(first),
            "disk_free_gb": round(shutil.disk_usage(root).free / 1e9),
            "recommended": setup.recommended(computer),
            "choices": [
                {
                    "id": name, "fits": fits[name],
                    "ready": not first and not bytes_left(name),
                    "download_gb": round((bytes_left(name) + first) / 1e9, 1),
                }
                for name in setup.CHOICES
                if name != "high" or computer["kind"] != "apple"
            ],
            "speech": {
                "fits": fits["speech"],
                "download_gb": round((bytes_left("pictures", True) - bytes_left("pictures")) / 1e9, 1),
            },
        }

    async def start_setup(self, choice: str, speech: bool) -> None:
        status = await asyncio.to_thread(self.engine_status)
        if self._setup_task and not self._setup_task.done():
            raise Busy("The setup is already running")
        options = self.setup_options(status)
        if not options["possible"]:
            raise ValueError(
                "OpenFlow can set up AI clips only on a Mac with an Apple chip or a Linux computer "
                "with an NVIDIA card"
            )
        apple = options["computer"]["kind"] == "apple"
        manage = self.settings()["managed"] or not status["connected"]
        files = setup.files_for(choice, speech and not apple, apple)
        if manage:
            folders = {folder: self.own_engine.models / folder for folder, _ in files}
        else:
            known = self.engine().model_folders()
            folders = {folder: known.get(folder) for folder, _ in files}
            lost = [name for name, path in folders.items() if path is None or not path.is_dir()]
            if lost:
                raise ValueError(f"ComfyUI keeps its {lost[0]} in a folder that cannot be found here")
        self._setup_stop.clear()
        self.setup_job = {"status": "running", "percent": 0, "message": "Checking the files"}
        self._setup_task = asyncio.create_task(self._set_up(choice, files, folders, manage))

    async def _set_up(self, choice: str, files: list, folders: dict[str, Path], manage: bool) -> None:
        stop = self._setup_stop.is_set

        def work() -> None:
            first = manage and not self.own_engine.installed
            program = setup.program_bytes(self.computer()) if first else 0
            todo = [
                item for item in files
                if not setup.complete(folders[item[0]] / item[1])
            ]
            total = program + sum(setup.WEIGHTS[file][0] for _, file in todo)
            for path in {self.store.root, *folders.values()}:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            begun = sum(setup.begun(folders[folder] / file) for folder, file in todo)
            room = shutil.disk_usage(next(iter(folders.values()))).free
            need = total - begun + program + setup.SPARE_BYTES
            if room < need:
                raise EngineError(
                    f"This needs {need / 1e9:.0f} GB of free space, and {room / 1e9:.0f} GB is free. "
                    "Free some space, or choose a smaller option."
                )
            if first:
                self._say_setup(0, "Installing the video engine, which takes a few minutes")
                self.own_engine.install(stop)
            if manage:
                self.save_settings(managed=True)
            done = program
            for number, (folder, file) in enumerate(todo, 1):
                message = f"Downloading model file {number} of {len(todo)}"
                setup.fetch_weight(
                    (folder, file), folders[folder],
                    lambda count, message=message, done=done: self._say_setup(
                        100 * (done + count) / total, f"{message}, {(done + count) / 1e9:.1f} of "
                        f"{total / 1e9:.1f} GB"
                    ),
                    stop,
                )
                done += setup.WEIGHTS[file][0]
            self.save_settings(quality=choice)

        try:
            await asyncio.to_thread(work)
            self.setup_job = None
        except Cancelled:
            self.setup_job = {
                "status": "cancelled", "percent": 0,
                "message": "Stopped. Press the button again to go on where it was.",
            }
        except EngineError as error:
            self.setup_job = {"status": "failed", "percent": 0, "message": str(error)}
        except OSError as error:
            text = "The disk is full" if error.errno == 28 else "A file could not be written"
            self.setup_job = {"status": "failed", "percent": 0, "message": f"{text}. Then try again."}

    def _say_setup(self, percent: float, message: str) -> None:
        self.setup_job = {"status": "running", "percent": int(percent), "message": message}

    def cancel_setup(self) -> None:
        self._setup_stop.set()

    def remove_engine(self) -> None:
        """Delete OpenFlow's own ComfyUI and its models."""
        self._not_running()
        if self._setup_task and not self._setup_task.done():
            raise Busy("Stop the setup first")
        self.save_settings(managed=False)
        self.own_engine.remove()
        self.setup_job = None

    # --- files ----------------------------------------------------------------------------

    def asset_path(self, project_id: str, asset: Asset, *, small: bool = False) -> Path:
        folder = self.store.folder(project_id) / "assets"
        return folder / (f"{asset.id}.thumb.jpg" if small else asset.file)

    def add_asset(self, project_id: str, upload: Path, name: str, role: Role) -> Project:
        """Check an uploaded file and keep it. Pictures lose their location data."""
        self.store.get(project_id)
        asset_id = "a" + uuid4().hex[:12]
        folder = self.store.folder(project_id) / "assets"
        name = " ".join(re.sub(r"[\x00-\x1f/\\]", " ", name).split())[:160] or "File"
        suffix = Path(name).suffix.lower()
        kept: Path | None = None
        thumb = folder / f"{asset_id}.thumb.jpg"
        try:
            if suffix in (".heic", ".heif", ".svg", ".avif"):
                raise MediaError(
                    f"{suffix[1:].upper()} pictures cannot be used. Export it as JPG or PNG first."
                )
            try:
                kept, width, height = media.normal_image(upload, folder / asset_id)
                asset = Asset(
                    id=asset_id, name=name, kind="image", role=role, file=kept.name,
                    width=width, height=height,
                )
            except MediaError as error:
                info = media.probe(upload)
                if not info.seconds or not (info.has_video or info.has_sound):
                    if "megapixels" in str(error):
                        raise
                    raise MediaError(
                        "This file cannot be used. Add a JPG, PNG or WebP picture, an MP4 or MOV "
                        "video, or an MP3, M4A or WAV sound."
                    ) from error
                kind = "video" if info.has_video else "audio"
                if suffix not in MEDIA_SUFFIXES or suffix in (".png", ".jpg"):
                    suffix = ".mp4" if kind == "video" else ".m4a"
                kept = folder / f"{asset_id}{suffix}"
                shutil.move(upload, kept)
                os.chmod(kept, 0o600)
                asset = Asset(
                    id=asset_id, name=name, kind=kind, role="music" if kind == "audio" else role,
                    file=kept.name, width=info.width, height=info.height, seconds=info.seconds,
                    has_sound=info.has_sound,
                )
            if asset.kind != "video" and asset.role == "footage":
                asset.role = "other"
            if asset.kind == "video" and asset.role in ("logo", "music"):
                asset.role = "footage"
            if asset.kind == "image" and asset.role == "music":
                asset.role = "other"
            if asset.kind == "image":
                media.thumbnail(kept, thumb)
            elif asset.kind == "video":
                media.still(kept, thumb, min(1.0, asset.seconds / 2), 480)
            return self.store.change(project_id, lambda p: p.assets.append(asset))
        except BaseException:
            for path in (kept, thumb):
                if path is not None:
                    path.unlink(missing_ok=True)
            raise

    def _copy_files(self, source: Project, target_id: str, assets: list[Asset]) -> list[Asset]:
        """Files never change after the upload, so two projects can share one copy on the disk."""
        copies = []
        for asset in assets:
            fresh = "a" + uuid4().hex[:12]
            copy = asset.model_copy(update={"id": fresh, "file": fresh + Path(asset.file).suffix})
            for small in (False, True):
                old = self.asset_path(source.id, asset, small=small)
                new = self.asset_path(target_id, copy, small=small)
                if old.is_file():
                    try:
                        os.link(old, new)
                    except OSError:
                        shutil.copy2(old, new)
            copies.append(copy)
        return copies

    def create(self, brief: Brief, brand: bool) -> Project:
        style = Style(voice=voice.voice_for(brief.language))
        if not brand:
            return self.store.create(brief, style)
        kit = self.store.brand()
        chosen = kit.style.voice
        if chosen != voice.NO_VOICE and not voice.speaks(chosen, brief.language):
            chosen = style.voice
        project = self.store.create(brief, kit.style.model_copy(update={"voice": chosen}))
        copies = self._copy_files(kit, project.id, kit.assets)
        return self.store.change(project.id, lambda p: p.assets.extend(copies))

    def keep_for_brand(self, project_id: str) -> Project:
        """Remember this video's face, logo and music. A new logo or music replaces the old one."""
        project, kit = self.store.get(project_id), self.store.brand()

        def content(owner: Project, asset: Asset) -> str:
            with self.asset_path(owner.id, asset).open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()

        known = {content(kit, asset) for asset in kit.assets}
        fresh = [
            asset for asset in project.assets
            if asset.role in ("person", "logo", "music") and content(project, asset) not in known
        ]
        single = {asset.role for asset in fresh} & {"logo", "music"}
        for asset in kit.assets:
            if asset.role in single:
                self.remove_asset(kit.id, asset.id)
        copies = self._copy_files(project, kit.id, fresh)
        return self.store.change(kit.id, lambda p: p.assets.extend(copies))

    def edit_asset(self, project_id: str, asset_id: str, role: Role | None, note: str | None):
        def edit(project: Project) -> None:
            asset = _asset(project, asset_id)
            if role is not None:
                asset.role = role
            if note is not None:
                asset.note = " ".join(note.split())

        return self.store.change(project_id, edit)

    def remove_asset(self, project_id: str, asset_id: str) -> Project:
        self._not_running(project_id)
        asset = _asset(self.store.get(project_id), asset_id)

        def edit(project: Project) -> None:
            project.assets = [a for a in project.assets if a.id != asset_id]
            for scene in project.scenes:
                if scene.asset_id == asset_id:
                    scene.asset_id, scene.visual = None, "generate"
                    scene.clip_sound = scene.animate = False
                    scene.prompt = scene.prompt or scene.narration

        project = self.store.change(project_id, edit)
        for small in (False, True):
            self.asset_path(project_id, asset, small=small).unlink(missing_ok=True)
        return project

    # --- jobs -----------------------------------------------------------------------------

    def _not_running(self, project_id: str | None = None) -> None:
        if self._running and project_id in (None, self._running):
            raise Busy("A video is being made. Wait for it to finish, or stop it first.")

    def start(
        self,
        project_id: str,
        checker: Checker | None = None,
        prepare: Callable[[Callable[[float, str], None]], Awaitable[None]] | None = None,
    ) -> Project:
        """Render in the background. `prepare` can first write the script and plan the scenes."""
        self._not_running()
        project = self.store.get(project_id)
        if project_id == BRAND_ID:
            raise ValueError("The brand kit is not a video")
        if not project.scenes and prepare is None:
            raise ValueError("Plan the scenes first")
        self._running = project_id
        self._stop.clear()
        self._report(project_id, 0, "Starting")
        self._task = asyncio.create_task(self._work(project_id, checker, prepare))
        return self.store.get(project_id)

    async def _prepare_all(self, project_id: str, prepare) -> None:
        """Run the steps before the render, and drop them as soon as the owner stops."""
        steps = asyncio.ensure_future(
            prepare(lambda share, message: self._report(project_id, share, message))
        )
        try:
            while not steps.done():
                if self._stop.is_set():
                    raise Cancelled
                await asyncio.wait({steps}, timeout=0.3)
            await steps
        finally:
            steps.cancel()

    async def get_voice(self, project_id: str, report: Callable[[float, str], None]) -> None:
        """Fetch the voice when a video needs it, or fall back to captions where it cannot run."""
        style = self.store.get(project_id).style
        if style.voice == voice.NO_VOICE or voice.installed(self.voice_folder):
            return
        if not voice.supported():
            quiet = style.model_copy(update={"voice": voice.NO_VOICE})
            self.store.change(project_id, lambda p: setattr(p, "style", quiet))
            return
        self.install_voice()
        while self.voice_job and self.voice_job["status"] == "running":
            report(0, f"Getting the voice, {self.voice_job['percent']}%")
            await asyncio.sleep(0.5)
        if self.voice_job:
            raise voice.VoiceError(self.voice_job["message"])

    async def _work(self, project_id: str, checker: Checker | None, prepare) -> None:
        try:
            if prepare:
                await self._prepare_all(project_id, prepare)
            await asyncio.to_thread(self._render, self.store.get(project_id), checker)
        except Cancelled:
            message = "Stopped. Finished scenes are kept."
            if self._closing.is_set():
                message = "OpenFlow was closed during this render. Start it again; finished scenes are kept."
            self._finish(project_id, "cancelled", message)
        except (EngineError, MediaError, voice.VoiceError, ValueError) as error:
            self._finish(project_id, "failed", str(error))
        except OSError as error:
            full = error.errno == 28
            self._finish(
                project_id, "failed",
                "The disk is full. Free some space and try again." if full
                else "A file of this video could not be read or written.",
            )
        except HTTPException as error:  # the writing model refused or failed
            self._finish(project_id, "failed", str(error.detail))
        except Exception:
            self._finish(project_id, "failed", "Something went wrong while making the video.")
            raise
        finally:
            self._running = None

    def _finish(self, project_id: str, status: str, message: str, **fields) -> None:
        with suppress(ProjectNotFound):
            self.store.set_job(
                project_id,
                {"status": status, "percent": 100 if status == "done" else 0, "message": message,
                 "finished_at": now()},
                **fields,
            )

    def _report(self, project_id: str, share: float, message: str) -> None:
        self.store.set_job(
            project_id, {"status": "running", "percent": round(share * 100), "message": message}
        )

    def cancel(self, project_id: str) -> None:
        if self._running == project_id:
            self._stop.set()

    def delete(self, project_id: str) -> None:
        self._not_running(project_id)
        self.store.delete(project_id)

    def delete_all(self) -> int:
        self._not_running()
        return self.store.delete_all()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    @property
    def busy(self) -> bool:
        return self._running is not None

    async def shutdown(self) -> None:
        self._closing.set()
        self._stop.set()
        self._setup_stop.set()
        for task in (self._task, self._voice_task, self._setup_task):
            if task and not task.done():
                with suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(task), 15)
        await asyncio.to_thread(self.own_engine.stop)

    # --- making the video -----------------------------------------------------------------

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise Cancelled

    def _render(self, project: Project, checker: Checker | None = None) -> None:
        work = self.store.folder(project.id) / "work"
        for name in ("clips", "scenes", "joined", "notes"):
            (work / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        size = media.SIZES[project.brief.format]
        steps = len(project.scenes)
        assets = {asset.id: asset for asset in project.assets}

        takes: list[Take] = []
        for index, scene in enumerate(project.scenes):
            self._check_stop()
            self._report(project.id, 0.10 * index / steps, f"Recording the voice, {index + 1} of {steps}")
            takes.append(self._prepare(project, scene, assets.get(scene.asset_id), index))
        at = 0.0
        for take in takes:
            take.start = at
            at += take.frames / FPS

        needs_engine = any(
            t.scene.visual in ("generate", "presenter") or t.scene.animate for t in takes
        )
        status = self.engine_status() if needs_engine else {"connected": False, "abilities": {}}
        managed = status["connected"] and self.settings()["managed"]
        try:
            self._film_all(project, takes, status, checker, work)
        finally:
            if managed:
                self.own_engine.stop()

        tail = TRANSITION_FRAMES[project.style.transition]
        for take in takes:
            self._check_stop()
            n = take.index + 1
            self._report(project.id, 0.75 + 0.12 * take.index / steps, f"Editing {n} of {steps}")
            self._compose(project, take, size, tail, work / "scenes", last=n == steps)

        self._report(project.id, 0.88, "Joining the scenes")
        joined = self._join(project, takes, tail, work / "joined")
        self._report(project.id, 0.92, "Mixing sound and saving")
        output = work / "new.mp4"
        self._master(project, takes, joined, output, work)
        self._report(project.id, 0.98, "Checking the result")
        video = self._review(project, takes, output, size, checker)
        folder = self.store.folder(project.id)
        media.still(output, folder / "poster.jpg", min(1.0, video["seconds"] / 2), 640)
        os.replace(output, folder / "video.mp4")
        self._clean(work, takes, joined)
        self._finish(project.id, "done", "", video=video)

    def _prepare(self, project: Project, scene: Scene, asset: Asset | None, index: int) -> Take:
        """Speak a scene's line, which decides how long the scene lasts."""
        take = Take(scene, asset, index, SILENT_SCENE)
        if scene.clip_sound and asset and asset.kind == "video" and asset.has_sound:
            left = max(1.0, asset.seconds - scene.clip_start)
            take.seconds = min(left, LONGEST_CLIP_SOUND)
        elif scene.narration:
            if project.style.voice == voice.NO_VOICE:
                spoken = max(1.2, script.words(scene.narration) / script.WORDS_PER_SECOND)
                words = voice.spread(scene.narration.split(), 0.0, spoken)
            else:
                audio, words = self.narrator.speak(scene.narration, project.style.voice)
                spoken = len(audio) / voice.RATE
                take.audio = np.concatenate(
                    [np.zeros(round(LEAD * voice.RATE), np.float32), audio]
                )
            take.words = [(w, a + LEAD, b + LEAD) for w, a, b in words]
            take.seconds = max(SHORTEST, LEAD + spoken + TAIL)
        take.seconds = max(1, round(take.seconds * FPS)) / FPS
        return take

    def _quality(self, status: dict) -> str | None:
        """The chosen quality, or the other one when only its models are installed."""
        wanted = self.settings()["quality"]
        if wanted == "pictures" and status["abilities"].get("picture", {}).get("ready"):
            return None
        for name in (wanted, "standard", "high"):
            if status["abilities"].get(name, {}).get("ready"):
                return name
        return None

    def _size(self, quality: str | None, shape: str) -> tuple[int, int]:
        if quality is None:
            return engines.SIZES["pictures"][shape]
        return engines.SIZES["light" if self._apple else quality][shape]

    def _run(self, build, files: dict[str, Path], target: Path, kinds=engines.VIDEO_FILES) -> None:
        if self.settings()["managed"]:
            self.own_engine.start(self._stop.is_set)
        apple = self._apple
        self.engine().run(
            lambda names: engines.for_apple(build(names)) if apple else build(names),
            files, target, self._stop.is_set, kinds,
        )

    def _film_all(
        self, project: Project, takes: list[Take], status: dict, checker: Checker | None, work: Path
    ) -> None:
        """Decide how each scene is shown, then make and check what a model has to make.

        All pictures come first, then all clips, so that the graphics card rarely changes models.
        """
        quality = self._quality(status)
        self._apple = bool(status.get("apple"))
        ready = {name for name, ability in status["abilities"].items() if ability["ready"]}
        for take in takes:
            take.how = self._how(take, quality, ready)
        if checker and checker.local and status.get("this_computer"):

            def make_room() -> None:
                if self.own_engine.url or not self.settings()["managed"]:
                    self.engine().free()

        else:
            make_room = None

        new = [take for take in takes if take.how in ("generated", "drawn")]
        if "picture" in ready:

            def draw(take: Take, attempt: int, fix: str) -> Path:
                return self._picture(project, take, quality, attempt, fix, work / "clips")

            shots = self._until_good(
                project, new, draw, checker, PICTURE_TRIES, (0.10, 0.28), "picture", work, make_room
            )
            for take, shot in shots:
                take.first = shot.file
                take.checks.append(shot)

        def film(take: Take, attempt: int, _fix: str) -> Path:
            if take.how == "speaks":
                return self._speech_clip(project, take, attempt, work / "clips")
            return self._model_clip(project, take, quality, attempt, work / "clips")

        moving = [take for take in takes if take.how in ("speaks", "photo_moved", "generated")]
        shots = self._until_good(
            project, moving, film, checker, CLIP_TRIES, (0.28, 0.75), "clip", work, make_room
        )
        for take, shot in shots:
            take.clip = shot.file
            take.checks.append(shot)

    @staticmethod
    def _how(take: Take, quality: str | None, ready: set[str]) -> str:
        scene, asset = take.scene, take.asset
        photo = asset is not None and asset.kind == "image"
        speaks = scene.visual == "presenter" and photo and take.audio is not None
        if speaks and "speech" in ready:
            return "speaks"
        if scene.visual == "generate":
            if quality:
                # Without a picture model, a clip can still start from the owner's own picture.
                return "photo_moved" if photo and "picture" not in ready else "generated"
            if "picture" in ready:
                return "drawn"
            return "file_instead" if photo else "card_instead"
        if photo and quality and (speaks or scene.animate):
            return "photo_moved"
        if asset and asset.kind != "audio":
            return "photo" if scene.visual == "presenter" and photo else "file"
        return "card" if scene.visual == "card" else "card_instead"

    def _until_good(
        self, project: Project, takes: list[Take], make, checker: Checker | None, tries: int,
        span: tuple[float, float], noun: str, work: Path, make_room,
    ) -> list[tuple[Take, Shot]]:
        """Make every item, check it, and make the failed ones again. The best attempt is kept."""
        best: dict[int, Shot] = {}
        fixes: dict[int, str] = {}
        waiting = takes
        begin, end = span
        for attempt in range(tries):
            made: list[tuple[Take, Path]] = []
            for done, take in enumerate(waiting):
                self._check_stop()
                # The first round is most of the work, and the bar must never go back.
                share = done / len(waiting) * 0.7 if attempt == 0 else 0.7 + 0.3 * attempt / tries
                verb = "Making" if attempt == 0 else "Improving"
                self._report(
                    project.id, begin + (end - begin) * share,
                    f"{verb} {noun} {done + 1} of {len(waiting)}",
                )
                try:
                    made.append((take, make(take, attempt, fixes.get(take.index, ""))))
                except EngineError as error:
                    if take.index not in best:
                        raise EngineError(f"Scene {take.index + 1}: {error}") from error
            waiting = []
            if checker and made and make_room:
                make_room()
            for done, (take, file) in enumerate(made):
                self._check_stop()
                verdict = None
                if checker:
                    share = 0.7 + 0.3 * (attempt + 0.5) / tries
                    self._report(
                        project.id, begin + (end - begin) * share,
                        f"Checking {noun} {done + 1} of {len(made)}",
                    )
                    verdict = self._judge(project, take, file, checker, work / "notes")
                shot = Shot(file, verdict, attempt + 1)
                known = best.get(take.index)
                if known is None or (
                    verdict and known.verdict and verdict.score > known.verdict.score
                ):
                    best[take.index] = shot
                else:
                    known.tries = attempt + 1
                if verdict and not verdict.passed:
                    fixes[take.index] = verdict.fix
                    waiting.append(take)
            if not waiting:
                break
        return [(take, best[take.index]) for take in takes]

    def _judge(
        self, project: Project, take: Take, file: Path, checker: Checker, notes: Path
    ) -> Verdict | None:
        asset = take.asset if take.asset and take.asset.kind == "image" else None
        reference = self.asset_path(project.id, asset) if asset else None
        kind = asset.role if asset and asset.role in ("person", "product") else "picture"
        order = take.scene.prompt or take.scene.narration
        return checker.judge(file, order, take.scene.narration, reference, kind, notes)

    def _picture(
        self, project: Project, take: Take, quality: str | None, attempt: int, fix: str, folder: Path
    ) -> Path:
        """The first frame of a new clip, like the owner's own picture when the scene has one."""
        size = self._size(quality, project.brief.format)
        asset = take.asset if take.asset and take.asset.kind == "image" else None
        prompt = f"{take.scene.prompt or take.scene.narration} {fix}".strip()
        if asset:
            kind = asset.role if asset.role in ("person", "product") else "subject"
            prompt += f" Show exactly the {kind} from the reference picture, unchanged."
        prompt += f" Style: {project.style.look}. A single film frame without any text."
        key = fingerprint(
            "picture", prompt, size, asset and asset.id, take.scene.take, attempt
        )
        target = folder / f"{key}.png"
        if not target.exists():
            part = folder / f"{key}.part.png"
            files = {"like": self.asset_path(project.id, asset)} if asset else {}
            try:
                self._run(
                    lambda names: engines.picture_graph(
                        prompt, size, _seed(key), list(names.values())
                    ),
                    files, part, engines.PICTURE_FILES,
                )
                os.replace(part, target)
            finally:
                part.unlink(missing_ok=True)
        return target

    def _speech_clip(self, project: Project, take: Take, attempt: int, folder: Path) -> Path:
        photo = self.asset_path(project.id, take.asset)
        size = engines.SIZES["speech"][project.brief.format]
        prompt = f"{take.scene.prompt} The person speaks to the camera. {project.style.look}"
        heard = hashlib.sha256(take.audio.tobytes()).hexdigest()
        key = fingerprint("speech", prompt, size, heard, photo.name, take.scene.take, attempt)
        clip = folder / f"{key}.mp4"
        if clip.exists():
            return clip
        sound, part = folder / f"{key}.wav", folder / f"{key}.part.mp4"
        quiet = np.zeros(max(0, round(take.seconds * voice.RATE) - len(take.audio)), np.float32)
        voice.write_wav(sound, np.concatenate([take.audio, quiet]), voice.RATE)
        try:
            self._run(
                lambda names: engines.speech_graph(
                    prompt, size, take.seconds, _seed(key), names["image"], names["audio"]
                ),
                {"image": photo, "audio": sound},
                part,
            )
            os.replace(part, clip)
            return clip
        finally:
            sound.unlink(missing_ok=True)
            part.unlink(missing_ok=True)

    def _model_clip(
        self, project: Project, take: Take, quality: str, attempt: int, folder: Path
    ) -> Path:
        """Make a clip as long as the scene. A long scene continues from the last frame."""
        photo = take.first
        prompt = take.scene.prompt or take.scene.narration
        if take.how == "photo_moved":
            photo = self.asset_path(project.id, take.asset)
            if take.scene.visual == "presenter":
                prompt += " The person looks at the camera with a calm smile, lips closed."
        size = self._size(quality, project.brief.format)
        fps, most = engines.CLIP[quality]
        prompt = f"{prompt} Style: {project.style.look}"
        seconds = take.seconds + TRANSITION_FRAMES[project.style.transition] / FPS
        parts = min(MAX_PARTS, max(1, -(-round(seconds * fps) // most)))
        build = engines.high_graph if quality == "high" else engines.standard_graph
        files: list[Path] = []
        start = photo
        key = fingerprint("film", quality, prompt, size, photo and photo.name, take.scene.take, attempt)
        for n in range(parts):
            left = seconds - n * most / fps
            frames = engines.clip_frames(quality, left)
            key = fingerprint(key, n, frames)
            target = folder / f"{key}.mp4"
            if not target.exists():
                part = folder / f"{key}.part.mp4"
                try:
                    self._run(
                        lambda names, frames=frames, key=key: build(
                            prompt, size, frames, _seed(key), names.get("image")
                        ),
                        {"image": start} if start else {},
                        part,
                    )
                    os.replace(part, target)
                finally:
                    part.unlink(missing_ok=True)
            files.append(target)
            if n + 1 < parts:
                start = folder / f"{key}.last.png"
                if not start.exists():
                    media.last_frame(target, start)
        clip = files[-1]
        if len(files) > 1:
            clip = folder / f"{key}.whole.mp4"
            if not clip.exists():
                whole = folder / f"{key}.whole.part.mp4"
                listing = folder / f"{key}.txt"
                listing.write_text("".join(f"file '{path.name}'\n" for path in files))
                media.ffmpeg(
                    ["-f", "concat", "-safe", "0", "-i", listing, "-an", *media.WORKING,
                     "-pix_fmt", "yuv420p", whole],
                    cancelled=self._stop.is_set,
                )
                os.replace(whole, clip)
        return clip

    def _compose(
        self, project: Project, take: Take, size, tail: int, folder: Path, *, last: bool
    ) -> None:
        """Put picture, heading, logo and captions of one scene into one silent clip."""
        scene, asset, style = take.scene, take.asset, project.style
        # The newest one, because a file added to this video wins over the one from the brand kit.
        logo = next(
            (a for a in reversed(project.assets) if a.role == "logo" and a.kind == "image"), None
        )
        if not style.show_logo or (asset and logo and asset.id == logo.id):
            logo = None
        card = take.how in ("card", "card_instead")
        heading, words = scene.heading, take.words if style.captions else []
        if card and not heading:
            # The spoken line itself is the picture, so captions would only repeat it.
            heading, words = scene.narration, []
        take.key = fingerprint(
            LOOK, size, take.frames, tail, words, take.how, take.clip and take.clip.name, take.index % 12, last,
            *([take.first.name] if take.how == "drawn" else []),
            heading, scene.clip_start,
            asset and asset.file, asset and asset.role, logo and logo.file, style.accent,
        )
        take.file = folder / f"{take.key}.mp4"
        if take.file.exists():
            return
        frames, width, height = take.frames + tail, *size
        accent = media.rgb(style.accent)
        inputs: list = []
        stills = None
        loop = asset and asset.kind == "video" and take.clip is None
        film = take.clip or (self.asset_path(project.id, asset) if loop else None)
        if film:
            info = media.probe(film)
            inputs = [
                *(["-stream_loop", "-1", "-ss", f"{_start(scene, asset):.3f}"] if loop else []),
                *media.source(film),
            ]
            first = media.film_filter(info, size, crop=take.clip is not None)
        else:
            if card:
                room = (round(width * 1.12), round(height * 1.12))
                picture = media.backdrop(room, accent, take.index)
            else:
                drawn = take.how == "drawn"
                picture = media.canvas(
                    take.first if drawn else self.asset_path(project.id, asset),
                    size, accent, take.index,
                    whole=not drawn and asset.role in ("logo", "product"),
                )
            move = 0 if card or take.how == "photo" else take.index
            stills = media.camera(picture, size, frames, move)
            inputs = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
                      "-r", FPS, "-i", "pipe:0"]
            first = "format=gbrp"
        chain = [
            (f"[0:v]{first},fps={FPS},tpad=stop_mode=clone:stop_duration=30,"
            f"trim=end_frame={frames},setpts=PTS-STARTPTS[v0]")
        ]
        layers = 0

        with _scratch(folder) as scratch:
            def add(picture, x: int, y: int, *, enters: bool) -> None:
                nonlocal layers
                layers += 1
                path = scratch / f"layer{layers}.png"
                picture.save(path, compress_level=1)
                inputs.extend(["-loop", "1", "-framerate", FPS, "-i", path])
                fade = ",fade=t=in:st=0.05:d=0.3:alpha=1" if enters else ""
                drop = f"+{height // 40}*pow(1-min(1\\,t/0.45)\\,3)" if enters else ""
                chain.append(f"[{layers}:v]format=rgba{fade}[l{layers}]")
                chain.append(
                    f"[v{layers - 1}][l{layers}]overlay=x={x}:y='{y}{drop}':format=gbrp:"
                    f"shortest=0:eof_action=repeat[v{layers}]"
                )

            closing = card and last and logo is not None
            below = 0
            if logo:
                layer = media.logo_layer(
                    self.asset_path(project.id, logo), size, large=closing
                )
                add(*layer, enters=closing)
                if closing:
                    below = layer[2] + layer[0].height + height // 24
            if heading:
                add(*media.heading_layer(heading, size, accent, card=card, below=below), enters=True)
            if words:
                listing = media.captions(words, frames / FPS, size, accent, scratch)
                layers += 1
                inputs.extend(["-f", "concat", "-safe", "0", "-i", listing])
                y = round(height * (0.70 if height > width else 0.76))
                chain.append(f"[{layers}:v]fps={FPS},format=rgba[l{layers}]")
                chain.append(
                    f"[v{layers - 1}][l{layers}]overlay=x=0:y={y}:format=gbrp:"
                    f"eof_action=repeat[v{layers}]"
                )
            chain.append(f"[v{layers}]trim=end_frame={frames},{media.TO_YUV}[out]")
            part = scratch / "scene.mp4"
            media.ffmpeg(
                [*inputs, "-filter_complex", ";".join(chain), "-map", "[out]", "-an",
                 "-frames:v", frames, *media.WORKING, *media.COLOR, part],
                frames=stills,
                cancelled=self._stop.is_set,
            )
            os.replace(part, take.file)

    def _join(self, project: Project, takes: list[Take], tail: int, folder: Path) -> list[Path]:
        """Blend the end of each scene into the next one. Every joined piece keeps its length."""
        kind = {"fade": "fade", "slide": "smoothleft", "cut": ""}[project.style.transition]
        pieces: list[Path] = []
        for before, take in zip([None, *takes[:-1]], takes, strict=True):
            self._check_stop()
            key = fingerprint(LOOK, before and before.key, take.key, kind)
            target = folder / f"{key}.mp4"
            pieces.append(target)
            if target.exists():
                continue
            blend = min(tail, take.frames - 1)
            cut = f"trim=end_frame={take.frames},setpts=PTS-STARTPTS,settb=1/{FPS},fps={FPS}"
            if before is None or not blend:
                inputs, chain = ["-i", take.file], f"[0:v]{cut}[out]"
            else:
                inputs = ["-i", before.file, "-i", take.file]
                chain = (
                    f"[0:v]trim=start_frame={before.frames}:end_frame={before.frames + tail},"
                    f"setpts=PTS-STARTPTS,settb=1/{FPS},fps={FPS}[a];[1:v]{cut}[b];"
                    f"[a][b]xfade=transition={kind}:duration={blend / FPS:.6f}:offset=0[out]"
                )
            part = folder / f"{key}.part.mp4"
            media.ffmpeg(
                [*inputs, "-filter_complex", chain, "-map", "[out]", "-an",
                 "-frames:v", take.frames, *media.WORKING, *media.COLOR, part],
                cancelled=self._stop.is_set,
            )
            os.replace(part, target)
        return pieces

    def _master(
        self, project: Project, takes: list[Take], pieces: list[Path], output: Path, work: Path
    ) -> None:
        """One final encode with voice, the owner's clips, and music that steps back for speech."""
        total = sum(take.frames for take in takes) / FPS
        with _scratch(work) as scratch:
            listing = scratch / "scenes.txt"
            listing.write_text("".join(f"file '{path}'\n" for path in pieces))
            inputs: list = ["-f", "concat", "-safe", "0", "-i", listing]
            chain = []
            talk = []
            if any(take.audio is not None for take in takes):
                track = np.zeros(round(total * voice.RATE) + voice.RATE, np.float32)
                for take in takes:
                    if take.audio is not None:
                        begin = round(take.start * voice.RATE)
                        track[begin : begin + len(take.audio)] += take.audio
                voice.write_wav(scratch / "voice.wav", track, voice.RATE)
                inputs += ["-i", scratch / "voice.wav"]
                chain.append("[1:a]aresample=48000,aformat=channel_layouts=stereo[t0]")
                talk.append("[t0]")
            for take in takes:
                if not (take.scene.clip_sound and take.asset and take.asset.has_sound):
                    continue
                n = sum(1 for item in inputs if item == "-i")
                inputs += [
                    "-ss", f"{_start(take.scene, take.asset):.3f}", "-t", f"{take.seconds:.3f}",
                    *media.source(self.asset_path(project.id, take.asset)),
                ]
                delay = round(take.start * 1000)
                fade = max(0.0, take.seconds - 0.15)
                chain.append(
                    f"[{n}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                    f"afade=t=in:d=0.05,afade=t=out:st={fade:.3f}:d=0.15,"
                    f"adelay={delay}:all=1[t{len(talk)}]"
                )
                talk.append(f"[t{len(talk)}]")
            chain.append(
                "".join(talk) + f"amix=inputs={len(talk)}:normalize=0:duration=longest,"
                f"apad=whole_dur={total:.3f},atrim=end={total:.3f}[talk]"
                if talk
                else f"anullsrc=r=48000:cl=stereo,atrim=end={total:.3f}[talk]"
            )
            music = next((a for a in reversed(project.assets) if a.role == "music"), None)
            loud = bool(talk)
            if music and project.style.music_volume:
                n = sum(1 for item in inputs if item == "-i")
                inputs += ["-stream_loop", "-1", *media.source(self.asset_path(project.id, music))]
                chain += [
                    (f"[{n}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                    f"atrim=end={total:.3f},loudnorm=I=-16:TP=-2,aresample=48000,"
                    f"volume={project.style.music_volume / 100:.2f},afade=t=in:d=0.8,"
                    f"afade=t=out:st={max(0.0, total - 1.8):.3f}:d=1.8[music]"),
                    "[talk]asplit[talk1][talk2]",
                    ("[music][talk1]sidechaincompress=threshold=0.03:ratio=5:attack=40:release=450"
                    "[bed]"),
                    "[talk2][bed]amix=inputs=2:normalize=0:duration=first[mix]",
                ]
                loud = True
            else:
                chain.append("[talk]anull[mix]")
            level = "loudnorm=I=-14:TP=-1.5:LRA=11," if loud else ""
            chain.append(f"[mix]{level}aresample=48000[sound]")
            media.ffmpeg(
                [*inputs, "-filter_complex", ";".join(chain), "-map", "0:v", "-map", "[sound]",
                 "-r", FPS, *media.FINAL, *media.COLOR, "-c:a", "aac", "-b:a", "192k",
                 "-t", f"{total:.3f}", "-movflags", "+faststart", "-map_metadata", "-1",
                 "-metadata", "comment=Made with OpenFlow. Contains AI-generated content.", output],
                cancelled=self._stop.is_set,
            )

    def _review(
        self, project: Project, takes: list[Take], output: Path, size,
        checker: Checker | None = None,
    ) -> dict:
        """Check the finished file itself, and say where a scene differs from its plan."""
        total = sum(take.frames for take in takes) / FPS
        info = media.probe(output)
        log = media.ffmpeg(
            ["-i", output, "-vf", "scale=320:-2,blackdetect=d=1:pix_th=0.06:pic_th=0.995",
             "-af", "volumedetect", "-f", "null", "-"],
            cancelled=self._stop.is_set,
        )
        checks: list[dict] = []

        def check(ok: bool, good: str, bad: str) -> None:
            checks.append({"ok": ok, "text": good if ok else bad})

        check(
            abs(info.seconds - total) < 0.3 and (info.width, info.height) == size,
            f"Length {media.seconds_text(total)}, {size[0]} × {size[1]}",
            "The saved file has an unexpected length or size. Make the video again.",
        )
        black = [float(m) for m in re.findall(r"black_start:([\d.]+)", log)]
        check(
            not black, "No black gaps",
            "The picture is black at " + ", ".join(media.seconds_text(b) for b in black[:5]),
        )
        level = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", log)
        quiet = level is None or level[1] == "-inf" or float(level[1]) < -45
        expected = any(t.audio is not None or t.scene.clip_sound for t in takes)
        if expected:
            check(not quiet, "The voice can be heard", "The sound is almost silent")

        def scenes(how: str) -> str:
            found = [str(t.index + 1) for t in takes if t.how == how]
            return ("Scene " if len(found) == 1 else "Scenes ") + ", ".join(found) if found else ""

        for how, text in (
            ("card_instead", "shown as text cards, because no video model is ready"),
            ("file_instead", "shows your picture, because no video model is ready"),
            ("photo", "shows the photo without lip-sync, because the speaking model is not ready"),
            ("photo_moved", ""),
        ):
            if text and (which := scenes(how)):
                checks.append({"ok": False, "text": f"{which}: {text}"})
        seen = [t for t in takes if t.checks]
        what = "pictures" if all(t.how == "drawn" for t in seen) else "clips"
        judged = [t for t in seen if t.checks[-1].verdict]
        good = [t for t in judged if all(c.verdict and c.verdict.passed for c in t.checks)]
        if good:
            checks.append({"ok": True, "text": f"{len(good)} of {len(seen)} AI {what} match their scene"})
        for take in judged:
            if take not in good:
                last = next(
                    (c for c in reversed(take.checks) if c.verdict and not c.verdict.passed), None
                )
                why = "; ".join(last.verdict.problems) if last else ""
                checks.append({"ok": False, "text": (
                    f"Scene {take.index + 1}: the best attempt still has a fault. {why}").strip()})
        if checker and len(judged) < len(seen):
            count = len(seen) - len(judged)
            checks.append({"ok": False, "text": (
                f"{count} AI {what} could not be checked. {checker.failure}").strip()})
        short = [
            str(t.index + 1) for t in takes
            if t.how == "file" and t.asset.kind == "video" and not t.scene.clip_sound
            and t.asset.seconds - _start(t.scene, t.asset) < t.seconds - 0.1
        ]
        if short:
            checks.append(
                {"ok": False, "text": f"Your clip is shorter than scene {', '.join(short)}, so it repeats"}
            )
        used = {t.scene.asset_id for t in takes}
        unused = [
            a.name for a in project.assets
            if a.id not in used and a.kind != "audio" and a.role != "logo"
        ]
        if unused:
            checks.append({"ok": False, "text": "Not used in any scene: " + ", ".join(unused)[:300]})
        return {
            "id": uuid4().hex[:12],
            "key": plan_key(project),
            "created_at": now(),
            "seconds": round(total, 2),
            "width": size[0],
            "height": size[1],
            "bytes": output.stat().st_size,
            "checks": checks,
            "scenes": [
                {"id": t.scene.id, "start": round(t.start, 2), "seconds": round(t.seconds, 2),
                 "how": t.how, "tries": sum(c.tries for c in t.checks)}
                for t in takes
            ],
        }

    @staticmethod
    def _clean(work: Path, takes: list[Take], joined: list[Path]) -> None:
        """Keep this render's scenes and all model clips, which take longest to make."""
        keep = {take.file for take in takes} | set(joined)
        for name in ("scenes", "joined"):
            for path in (work / name).iterdir():
                if path not in keep:
                    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)


class _scratch:
    """A private folder for one step, removed whatever happens."""

    def __init__(self, parent: Path):
        self.path = parent / f"tmp-{uuid4().hex[:10]}"

    def __enter__(self) -> Path:
        self.path.mkdir(mode=0o700, parents=True)
        return self.path

    def __exit__(self, *_error) -> None:
        for _ in range(3):
            shutil.rmtree(self.path, ignore_errors=True)
            if not self.path.exists():
                return
            time.sleep(0.1)


def _asset(project: Project, asset_id: str) -> Asset:
    found = next((a for a in project.assets if a.id == asset_id), None)
    if found is None:
        raise ProjectNotFound("File not found")
    return found


def _start(scene: Scene, asset: Asset) -> float:
    """Never start behind the end of a clip."""
    return min(scene.clip_start, max(0.0, asset.seconds - 1))


def _seed(key: str) -> int:
    return int(key[:12], 16)
