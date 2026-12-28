"""Runs a video project from its scenes to one checked file."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import numpy as np

from computeflow.video import engine as engines
from computeflow.video import media, script, voice
from computeflow.video.engine import Cancelled, Engine, EngineError
from computeflow.video.media import FPS, MediaError
from computeflow.video.projects import (
    Asset,
    Project,
    ProjectNotFound,
    ProjectStore,
    Role,
    Scene,
    now,
)

# Raise this when the drawing changes, so that saved scenes are made again.
LOOK = 1
LEAD, TAIL = 0.25, 0.45
SHORTEST, SILENT_SCENE = 2.0, 3.0
LONGEST_CLIP_SOUND = 90.0
MAX_PARTS = 4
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


def digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def plan_key(project: Project) -> str:
    """Changes when a new render would look or sound different."""
    return digest(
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
    clip_key: str = ""
    how: str = ""
    start: float = 0.0
    file: Path | None = None
    key: str = ""

    @property
    def frames(self) -> int:
        return round(self.seconds * FPS)


class VideoService:
    def __init__(self, store: ProjectStore | None = None):
        self.store = store or ProjectStore()
        self.voice_folder = self.store.root / "voice"
        self.narrator = voice.Narrator(self.voice_folder)
        self.voice_job: dict | None = None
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
            "quality": quality if quality in ("standard", "high") else "standard",
        }

    def save_settings(self, engine_url: str, quality: str) -> dict:
        values = {"engine_url": engines.clean_engine_url(engine_url), "quality": quality}
        self.store.save_settings(values)
        return values

    def engine(self) -> Engine:
        return Engine(self.settings()["engine_url"])

    def tools(self) -> dict:
        settings = self.settings()
        return {
            **settings,
            "engine": self.engine().status(),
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

    def start(self, project_id: str) -> Project:
        self._not_running()
        project = self.store.get(project_id)
        if not project.scenes:
            raise ValueError("Plan the scenes first")
        self._running = project_id
        self._stop.clear()
        self._report(project_id, 0, "Starting")
        self._task = asyncio.create_task(self._work(project))
        return self.store.get(project_id)

    async def _work(self, project: Project) -> None:
        try:
            await asyncio.to_thread(self._render, project)
        except Cancelled:
            message = "Stopped. Finished scenes are kept."
            if self._closing.is_set():
                message = "OpenFlow was closed during this render. Start it again; finished scenes are kept."
            self._finish(project.id, "cancelled", message)
        except (EngineError, MediaError, voice.VoiceError) as error:
            self._finish(project.id, "failed", str(error))
        except OSError as error:
            full = error.errno == 28
            self._finish(
                project.id, "failed",
                "The disk is full. Free some space and try again." if full
                else "A file of this video could not be read or written.",
            )
        except Exception:
            self._finish(project.id, "failed", "Something went wrong while making the video.")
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
    def busy(self) -> bool:
        return self._running is not None

    async def shutdown(self) -> None:
        self._closing.set()
        self._stop.set()
        for task in (self._task, self._voice_task):
            if task and not task.done():
                with suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(task), 15)

    # --- making the video -----------------------------------------------------------------

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise Cancelled

    def _render(self, project: Project) -> None:
        work = self.store.folder(project.id) / "work"
        for name in ("clips", "scenes", "joined"):
            (work / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        size = media.SIZES[project.brief.format]
        steps = len(project.scenes)
        assets = {asset.id: asset for asset in project.assets}

        takes: list[Take] = []
        for index, scene in enumerate(project.scenes):
            self._check_stop()
            self._report(project.id, 0.10 * index / steps, f"Voice {index + 1} of {steps}")
            takes.append(self._prepare(project, scene, assets.get(scene.asset_id), index))
        at = 0.0
        for take in takes:
            take.start = at
            at += take.frames / FPS

        needs_engine = any(
            t.scene.visual in ("generate", "presenter") or t.scene.animate for t in takes
        )
        status = self.engine().status() if needs_engine else {"connected": False, "abilities": {}}
        quality = self._quality(status)
        for take in takes:
            self._check_stop()
            n = take.index + 1
            self._report(project.id, 0.10 + 0.65 * take.index / steps, f"Picture {n} of {steps}")
            try:
                self._film(project, take, status, quality, work / "clips")
            except EngineError as error:
                raise EngineError(f"Scene {n}: {error}") from error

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
        video = self._review(project, takes, output, size)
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
        for name in (wanted, "standard", "high"):
            if status["abilities"].get(name, {}).get("ready"):
                return name
        return None

    def _film(self, project: Project, take: Take, status: dict, quality: str | None, folder: Path):
        scene, asset = take.scene, take.asset
        photo = self.asset_path(project.id, asset) if asset and asset.kind == "image" else None
        speaks = scene.visual == "presenter" and photo is not None and take.audio is not None
        if speaks and status["abilities"].get("speech", {}).get("ready"):
            self._speech_clip(project, take, photo, folder)
        elif photo and quality and (speaks or scene.animate):
            prompt = scene.prompt
            if speaks:
                prompt += " The person looks at the camera with a calm smile, lips closed."
            self._model_clip(project, take, prompt, photo, quality, folder)
            take.how = "photo_moved"
        elif asset and asset.kind != "audio":
            take.how = "photo" if scene.visual == "presenter" and photo else "file"
        elif scene.visual == "generate" and quality:
            self._model_clip(project, take, scene.prompt or scene.narration, None, quality, folder)
            take.how = "generated"
        else:
            take.how = "card" if scene.visual == "card" else "card_instead"

    def _speech_clip(self, project: Project, take: Take, photo: Path, folder: Path) -> None:
        size = engines.SIZES["speech"][project.brief.format]
        prompt = f"{take.scene.prompt} The person speaks to the camera. {project.style.look}"
        heard = hashlib.sha256(take.audio.tobytes()).hexdigest()
        take.clip_key = digest("speech", prompt, size, heard, photo.name, take.scene.take)
        take.clip, take.how = folder / f"{take.clip_key}.mp4", "speaks"
        if take.clip.exists():
            return
        sound, part = folder / f"{take.clip_key}.wav", folder / f"{take.clip_key}.part.mp4"
        quiet = np.zeros(max(0, round(take.seconds * voice.RATE) - len(take.audio)), np.float32)
        voice.write_wav(sound, np.concatenate([take.audio, quiet]), voice.RATE)
        try:
            self.engine().run(
                lambda names: engines.speech_graph(
                    prompt, size, take.seconds, _seed(take.clip_key), names["image"], names["audio"]
                ),
                {"image": photo, "audio": sound},
                part,
                self._stop.is_set,
            )
            os.replace(part, take.clip)
        finally:
            sound.unlink(missing_ok=True)
            part.unlink(missing_ok=True)

    def _model_clip(
        self, project: Project, take: Take, prompt: str, photo: Path | None, quality: str,
        folder: Path,
    ) -> None:
        """Make a clip as long as the scene. A long scene continues from the last frame."""
        size = engines.SIZES[quality][project.brief.format]
        fps, most = engines.CLIP[quality]
        prompt = f"{prompt} Style: {project.style.look}"
        seconds = take.seconds + TRANSITION_FRAMES[project.style.transition] / FPS
        parts = min(MAX_PARTS, max(1, -(-round(seconds * fps) // most)))
        build = engines.high_graph if quality == "high" else engines.standard_graph
        files: list[Path] = []
        start = photo
        key = digest("film", quality, prompt, size, photo and photo.name, take.scene.take)
        for n in range(parts):
            left = seconds - n * most / fps
            frames = engines.clip_frames(quality, left)
            key = digest(key, n, frames)
            target = folder / f"{key}.mp4"
            if not target.exists():
                part = folder / f"{key}.part.mp4"
                try:
                    self.engine().run(
                        lambda names, frames=frames, key=key: build(
                            prompt, size, frames, _seed(key), names.get("image")
                        ),
                        {"image": start} if start else {},
                        part,
                        self._stop.is_set,
                    )
                    os.replace(part, target)
                finally:
                    part.unlink(missing_ok=True)
            files.append(target)
            if n + 1 < parts:
                start = folder / f"{key}.last.png"
                if not start.exists():
                    media.last_frame(target, start)
        take.clip, take.clip_key = files[-1], key
        if len(files) > 1:
            take.clip = folder / f"{key}.whole.mp4"
            if not take.clip.exists():
                whole = folder / f"{key}.whole.part.mp4"
                listing = folder / f"{key}.txt"
                listing.write_text("".join(f"file '{path.name}'\n" for path in files))
                media.ffmpeg(
                    ["-f", "concat", "-safe", "0", "-i", listing, "-an", *media.WORKING,
                     "-pix_fmt", "yuv420p", whole],
                    cancelled=self._stop.is_set,
                )
                os.replace(whole, take.clip)

    def _compose(
        self, project: Project, take: Take, size, tail: int, folder: Path, *, last: bool
    ) -> None:
        """Put picture, heading, logo and captions of one scene into one silent clip."""
        scene, asset, style = take.scene, take.asset, project.style
        logo = next((a for a in project.assets if a.role == "logo" and a.kind == "image"), None)
        if not style.show_logo or (asset and logo and asset.id == logo.id):
            logo = None
        card = take.how in ("card", "card_instead")
        heading, words = scene.heading, take.words if style.captions else []
        if card and not heading:
            # The spoken line itself is the picture, so captions would only repeat it.
            heading, words = scene.narration, []
        take.key = digest(
            LOOK, size, take.frames, tail, words, take.how, take.clip_key, take.index % 12, last,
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
                picture = media.canvas(
                    self.asset_path(project.id, asset), size, accent, take.index,
                    whole=asset.role in ("logo", "product"),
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
            key = digest(LOOK, before and before.key, take.key, kind)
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
            music = next((a for a in project.assets if a.role == "music"), None)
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

    def _review(self, project: Project, takes: list[Take], output: Path, size) -> dict:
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
            ("photo", "shows the photo without lip-sync, because the speaking model is not ready"),
            ("photo_moved", ""),
        ):
            if text and (which := scenes(how)):
                checks.append({"ok": False, "text": f"{which}: {text}"})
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
                 "how": t.how}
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
