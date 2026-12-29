"""Everything that reads or cuts pictures, film and sound with ffmpeg and Pillow.

The bundled ffmpeg is used instead of one on PATH, because its filters are then always the same.
"""

import math
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageCms, ImageOps

from computeflow.video.engine import Cancelled
from computeflow.video.voice import Word

FPS = 30
SIZES = {"portrait": (1080, 1920), "landscape": (1920, 1080), "square": (1080, 1080)}
MAX_PIXELS = 100_000_000
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")
# Working files keep nearly all detail; only the finished video is compressed for sharing.
WORKING = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12"]
FINAL = ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-profile:v", "high"]
COLOR = [
    "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
    "-color_trc", "bt709", "-color_range", "tv",
]
TO_YUV = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"


class MediaError(RuntimeError):
    """A file could not be read or made. The message is safe to show."""


@dataclass(frozen=True)
class Info:
    seconds: float
    width: int
    height: int
    has_video: bool
    has_sound: bool
    hdr: bool
    color_known: bool


def ffmpeg(
    args: list,
    *,
    frames: Iterable[bytes] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> str:
    """Run ffmpeg and return its log. Only local files may be opened."""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostats", "-y",
        *([] if frames is not None else ["-nostdin"]), *map(str, args),
    ]
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE if frames is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
        try:
            if frames is not None:
                try:
                    for frame in frames:
                        if cancelled():
                            raise Cancelled
                        process.stdin.write(frame)
                    process.stdin.close()
                except BrokenPipeError:
                    pass  # the exit status below tells why ffmpeg stopped
            while process.poll() is None:
                if cancelled():
                    raise Cancelled
                time.sleep(0.02)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        log.seek(0)
        text = log.read().decode("utf-8", "replace")
    if process.returncode:
        last = [line for line in text.splitlines() if line.strip()][-1:]
        raise MediaError(f"The video tool stopped: {last[0][:300] if last else 'no reason given'}")
    return text


def source(path: Path) -> list:
    """Input options that keep a playlist disguised as a video from opening other addresses."""
    return ["-protocol_whitelist", "file", "-i", path]


def probe(path: Path) -> Info:
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *source(path)]
    text = subprocess.run(
        [str(part) for part in command], capture_output=True, timeout=60, check=False
    ).stderr.decode("utf-8", "replace")
    length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    streams = [line for line in text.splitlines() if re.search(r"Stream #\d+:\d+", line)]
    # Cover art inside a sound file is not a video.
    video = next((s for s in streams if " Video: " in s and "attached pic" not in s), "")
    size = re.search(r"[ ,](\d{2,5})x(\d{2,5})[ ,]", video)
    width, height = (int(size[1]), int(size[2])) if size else (0, 0)
    turned = re.search(r"rotation of (-?\d+)", text)
    if turned and abs(int(turned[1])) % 180 == 90:
        width, height = height, width
    return Info(
        seconds=int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]) if length else 0.0,
        width=width,
        height=height,
        has_video=bool(video and size),
        has_sound=any(" Audio: " in s for s in streams),
        hdr="arib-std-b67" in video or "smpte2084" in video,
        color_known=bool(re.search(r"bt709|smpte170m|bt470bg|bt2020", video)),
    )


def still(path: Path, target: Path, at: float = 0.0, width: int | None = None) -> None:
    scale = ["-vf", f"scale={width}:-2"] if width else []
    ffmpeg(["-ss", f"{at:.3f}", *source(path), "-frames:v", "1", *scale, "-update", "1", target])
    # ffmpeg reports success even when there was no frame at this time.
    if not target.is_file():
        raise MediaError("This file has no readable picture")


def thumbnail(path: Path, target: Path, size: int = 480) -> None:
    """A small copy of a picture, on white where it is transparent."""
    with Image.open(path) as opened:
        opened.thumbnail((size, size))
        picture = opened.convert("RGBA")
    base = Image.new("RGBA", picture.size, "white")
    Image.alpha_composite(base, picture).convert("RGB").save(target, quality=88)


def strip(path: Path, target: Path) -> None:
    """Four moments of a clip side by side, so that one look shows how it moves."""
    seconds = max(0.2, probe(path).seconds)
    ffmpeg([*source(path), "-vf", f"fps={4 / seconds:.5f},scale=-2:480,tile=4x1", "-frames:v", "1",
            "-update", "1", target])
    if not target.is_file():
        raise MediaError("This clip has no readable picture")


def last_frame(path: Path, target: Path) -> None:
    ffmpeg(["-sseof", "-0.5", *source(path), "-update", "1", target])


def normal_image(path: Path, target_base: Path) -> tuple[Path, int, int]:
    """Save an uploaded picture upright, in sRGB, without its camera and location data."""
    try:
        with Image.open(path, formats=IMAGE_FORMATS) as opened:
            if opened.width * opened.height > MAX_PIXELS:
                raise MediaError("This picture is too large. Use one below 100 megapixels.")
            profile = opened.info.get("icc_profile")
            picture = ImageOps.exif_transpose(opened)
            clear = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
            picture = picture.convert("RGBA" if clear else "RGB")
    except MediaError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise MediaError("This picture cannot be read") from error
    if profile:
        try:
            picture = ImageCms.profileToProfile(
                picture,
                ImageCms.ImageCmsProfile(BytesIO(profile)),
                ImageCms.createProfile("sRGB"),
                outputMode=picture.mode,
            )
        except (ImageCms.PyCMSError, OSError):
            pass  # an unusual profile only shifts the colors slightly
    picture.info.clear()
    picture.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
    target = target_base.with_suffix(".png" if clear else ".jpg")
    picture.save(target, **({} if clear else {"quality": 95, "subsampling": 0}))
    return target, *picture.size


def rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


def caption_groups(words: list[Word], size: tuple[int, int]) -> list[list[Word]]:
    """A few words at a time: a new group after a sentence, or when the line is full."""
    most, letters = (4, 22) if size[0] < size[1] else (7, 42) if size[0] > size[1] else (5, 28)
    groups: list[list[Word]] = []
    for word in words:
        last = groups[-1] if groups else None
        if (
            last is None
            or len(last) >= most
            or sum(len(w[0]) + 1 for w in last) + len(word[0]) > letters
            or last[-1][0][-1] in ".!?…。！？।"
        ):
            groups.append([word])
        else:
            last.append(word)
    return groups


def captions(words: list[Word], seconds: float, size: tuple[int, int]) -> list[dict]:
    """Groups of words, each with the time in which it is on screen."""
    groups = caption_groups(words, size)
    shown = []
    for n, group in enumerate(groups):
        following = groups[n + 1][0][1] if n + 1 < len(groups) else seconds
        ends = group[-1][2]
        until = following if following - ends <= 0.6 else ends + 0.35
        shown.append({"from": group[0][1], "until": until, "words": [[w, a] for w, a, _ in group]})
    return shown


def shown_picture(path: Path, target: Path, size: tuple[int, int]) -> tuple[bool, float]:
    """A copy as large as the video needs. Returns whether it is cut out, and width / height."""
    with Image.open(path) as opened:
        clear = opened.mode in ("RGBA", "LA")
        picture = opened.convert("RGBA" if clear else "RGB")
    if clear and (box := picture.getchannel("A").getbbox()):
        clear = box != (0, 0, *picture.size) or picture.getchannel("A").getextrema()[0] < 200
        picture = picture.crop(box)
    shape = picture.width / picture.height
    # Room for the camera move, and no more: Chrome would shrink a larger picture for every frame.
    scale = min(1.0, 1.2 * max(size[0] / picture.width, size[1] / picture.height))
    if scale < 1:
        picture = picture.resize(
            (max(1, round(picture.width * scale)), max(1, round(picture.height * scale))),
            Image.Resampling.LANCZOS,
        )
    picture.save(target, compress_level=1)
    return clear, shape


def dark(path: Path) -> bool:
    """A dark, cut-out logo that would disappear on a dark background."""
    with Image.open(path) as opened:
        small = opened.convert("RGBA")
    small.thumbnail((48, 48))
    pixels = [p for p in small.get_flattened_data() if p[3] > 128]
    if not pixels or len(pixels) >= small.width * small.height * 0.97:
        return False
    light = sum(0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2] for p in pixels) / len(pixels) / 255
    return light < 0.42


def film_filter(info: Info, size, *, crop: bool = False) -> str:
    """Fit a clip into the frame: fill it, or show it whole over its own blurred copy."""
    width, height = size
    if info.hdr:
        read = (
            "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=mobius:desat=0,zscale=t=bt709,format=gbrp,"
        )
    else:
        matrix = "" if info.color_known else ":in_color_matrix=bt709"
        read = f"scale=flags=lanczos{matrix},format=gbrp,"
    shape, frame = info.width / max(1, info.height), width / height
    if crop or 1 - min(shape / frame, frame / shape) < 0.4:
        return (
            f"{read}scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height},setsar=1"
        )
    return (
        f"{read}split[a][b];[a]scale={width // 8 * 2}:{height // 8 * 2}:"
        "force_original_aspect_ratio=increase,"
        f"crop={width // 8 * 2}:{height // 8 * 2},gblur=sigma=12,eq=brightness=-0.12,format=gbrp,"
        f"scale={width}:{height}[back];"
        f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos[front];"
        "[back][front]overlay=(W-w)/2:(H-h)/2:format=gbrp,setsar=1"
    )


def seconds_text(value: float) -> str:
    minutes, rest = divmod(math.floor(value + 0.5), 60)
    return f"{minutes}:{rest:02d}"
