"""Everything that draws or cuts: ffmpeg calls, text layers, and moving pictures.

The bundled ffmpeg is used instead of one on PATH, because its filters are then always the same.
Text is drawn with Pillow, so captions do not depend on how ffmpeg was built.
"""

import colorsys
import math
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps

from computeflow.video.engine import Cancelled
from computeflow.video.voice import Word

FPS = 30
SIZES = {"portrait": (1080, 1920), "landscape": (1920, 1080), "square": (1080, 1080)}
MAX_PIXELS = 100_000_000
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")
FONT = Path(__file__).parent / "fonts/Poppins-Bold.ttf"
# Fonts of the system for scripts that Poppins does not cover.
SYSTEM_FONTS = (
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/KohinoorBangla.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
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


# --- text ---------------------------------------------------------------------------------


@lru_cache(maxsize=64)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


@lru_cache(maxsize=256)
def _covers(path: str, characters: frozenset[str]) -> bool:
    try:
        font = _font(path, 24)
    except OSError:
        return False
    missing = bytes(font.getmask("\U0010fffe"))
    return all(bytes(font.getmask(c)) != missing for c in characters)


def font_for(text: str, size: int) -> ImageFont.FreeTypeFont:
    characters = frozenset(c for c in text if c.isalnum())
    for path in (str(FONT), *SYSTEM_FONTS):
        if _covers(path, characters):
            return _font(path, size)
    return _font(str(FONT), size)


def rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


def _mix(a, b, share: float) -> tuple[int, int, int]:
    return tuple(round(x * (1 - share) + y * share) for x, y in zip(a, b, strict=True))


def _light(color) -> float:
    return (0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]) / 255


def readable(accent) -> tuple[int, int, int]:
    """The accent, made light enough for words on dark film."""
    hue, light, full = colorsys.rgb_to_hls(*(c / 255 for c in accent))
    while _light(accent) < 0.45 and light < 0.95:
        light += 0.05
        accent = tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, light, full))
    return accent


def wrap(text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        # A single word wider than the picture is cut, as in languages without spaces.
        while font.getlength(word) > width and len(word) > 1:
            cut = max(1, int(len(word) * width / font.getlength(word)))
            lines.append(word[:cut])
            word = word[cut:]
        if lines and font.getlength(f"{lines[-1]} {word}") <= width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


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


def _caption(group: list[str], active: int, size, strip: int, accent) -> Image.Image:
    layer = Image.new("RGBA", (size[0], strip))
    draw = ImageDraw.Draw(layer)
    points = round(min(size) * (0.066 if size[0] < size[1] else 0.056))
    text = " ".join(group)
    limit = round(size[0] * 0.86)
    font = font_for(text, points)
    if font.getlength(text) > limit * 1.9:
        font = font_for(text, max(24, round(points * limit * 1.9 / font.getlength(text))))
    space, rows, row, used = font.getlength(" "), [], [], 0.0
    for index, word in enumerate(group):
        wide = font.getlength(word)
        if row and used + space + wide > limit:
            rows.append((row, used))
            row, used = [], 0.0
        used += (space if row else 0) + wide
        row.append((index, word, wide))
    rows.append((row, used))
    step = round(font.size * 1.22)
    y = (strip - step * len(rows)) / 2
    for row, used in rows:
        x = (size[0] - used) / 2
        for index, word, wide in row:
            draw.text(
                (x, y), word, font=font, fill=accent if index == active else (255, 255, 255),
                stroke_width=max(3, round(font.size * 0.09)), stroke_fill=(8, 10, 14),
            )
            x += wide + space
        y += step
    return layer


def captions(words: list[Word], seconds: float, size, accent, folder: Path) -> Path:
    """Draw every caption state and list them with their lengths for ffmpeg."""
    strip = round(min(size) * 0.24)
    accent = readable(accent)
    blank = folder / "blank.png"
    Image.new("RGBA", (size[0], strip)).save(blank, compress_level=1)
    states: list[tuple[int, Path]] = [(0, blank)]  # first frame, picture
    groups = caption_groups(words, size)
    for g, group in enumerate(groups):
        for i, (_, start, _) in enumerate(group):
            path = folder / f"c{g}_{i}.png"
            _caption([w[0] for w in group], i, size, strip, accent).save(path, compress_level=1)
            states.append((round(start * FPS), path))
        ends = group[-1][2]
        following = groups[g + 1][0][1] if g + 1 < len(groups) else seconds
        if following - ends > 0.6:
            states.append((round((ends + 0.35) * FPS), blank))
    total = round(seconds * FPS)
    lines = ["ffconcat version 1.0"]
    for (start, path), after in zip(states, [s[0] for s in states[1:]] + [total], strict=True):
        if after > start:
            lines += [f"file '{path.name}'", f"duration {(after - start) / FPS:.6f}"]
    lines.append(f"file '{states[-1][1].name}'")
    listing = folder / "captions.txt"
    listing.write_text("\n".join(lines))
    return listing


def heading_layer(text: str, size, accent, *, card: bool, below: int = 0) -> tuple[Image.Image, int, int]:
    """A heading and its position: large on a card, or a small label over film."""
    width, height = size
    if not card:
        points = round(min(size) * 0.046)
        font = font_for(text, points)
        lines = wrap(text, font, round(width * 0.62))[:3]
        pad, step = round(points * 0.42), round(points * 1.62)
        wide = max(font.getlength(line) for line in lines)
        layer = Image.new("RGBA", (round(wide) + pad * 2 + 2, step * len(lines)))
        draw = ImageDraw.Draw(layer)
        ink = (16, 18, 22) if _light(accent) > 0.36 else (255, 255, 255)
        for n, line in enumerate(lines):
            draw.rectangle(
                (0, n * step, font.getlength(line) + pad * 2, (n + 1) * step - 1),
                fill=(*accent, 255),
            )
            middle = n * step + step / 2
            draw.text((pad, middle), line, font=font, fill=ink, anchor="lm")
        return layer, round(width * 0.06), round(height * (0.09 if height > width else 0.08))
    points = round(min(size) * 0.105)
    limit = round(width * 0.84)
    while True:
        font = font_for(text, points)
        lines = wrap(text, font, limit)
        if len(lines) <= (5 if height > width else 3) or points < 40:
            break
        points = round(points * 0.9)
    step = round(points * 1.16)
    bar = round(points * 0.12)
    layer = Image.new("RGBA", (limit + 8, bar * 5 + step * len(lines) + round(points * 0.3)))
    draw = ImageDraw.Draw(layer)
    draw.rectangle((0, 0, round(points * 1.1), bar), fill=(*readable(accent), 255))
    for n, line in enumerate(lines):
        draw.text((0, bar * 4 + n * step), line, font=font, fill=(255, 255, 255))
    y = below or round(height * 0.43 - layer.height / 2)
    return layer, round(width * 0.08), y


def logo_layer(logo: Path, size, *, large: bool) -> tuple[Image.Image, int, int]:
    """The owner's logo in the corner, or large on the closing card."""
    with Image.open(logo) as opened:
        picture = opened.convert("RGBA")
    box = picture.getchannel("A").getbbox()
    if box:
        picture = picture.crop(box)
    short = min(size)
    limit = (0.5, 0.26) if large else (0.17, 0.085)
    ratio = min(short * limit[0] / picture.width, short * limit[1] / picture.height)
    picture = picture.resize(
        (max(1, round(picture.width * ratio)), max(1, round(picture.height * ratio))),
        Image.Resampling.LANCZOS,
    )
    small = picture.copy()
    small.thumbnail((48, 48))
    pixels = [p for p in small.get_flattened_data() if p[3] > 128]
    see_through = len(pixels) < small.width * small.height * 0.97
    if see_through and pixels and sum(_light(p) for p in pixels) / len(pixels) < 0.42:
        # A dark logo would disappear on dark film.
        pad = round(max(picture.size) * 0.09)
        plate = Image.new("RGBA", (picture.width + pad * 2, picture.height + pad * 2))
        ImageDraw.Draw(plate).rounded_rectangle(
            (0, 0, plate.width - 1, plate.height - 1), pad, fill=(255, 255, 255, 240)
        )
        plate.alpha_composite(picture, (pad, pad))
        picture = plate
    width, height = size
    if large:
        return picture, round(width * 0.08), round(height * 0.24)
    margin = round(width * 0.06)
    return picture, width - margin - picture.width, round(
        height * (0.09 if height > width else 0.08)
    )


# --- pictures -----------------------------------------------------------------------------


def backdrop(size, accent, variant: int) -> Image.Image:
    """A dark background in the owner's color, with a different shape for neighbouring scenes."""
    width, height = size
    base = _mix((13, 15, 20), accent, 0.10)
    small = (max(2, width // 4), max(2, height // 4))
    picture = Image.new("RGB", small, base)
    glow = Image.new("L", small)
    draw = ImageDraw.Draw(glow)
    reach = max(small) * 0.42
    x = small[0] * (0.95, 0.1, 0.8)[variant % 3]
    y = small[1] * (0.12, 0.85, 0.95)[variant % 3]
    draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=120)
    glow = glow.filter(ImageFilter.GaussianBlur(reach * 0.55))
    picture.paste(Image.new("RGB", small, _mix(base, accent, 0.62)), mask=glow)
    picture = picture.resize(size, Image.Resampling.BICUBIC)
    lines = Image.new("RGBA", size)
    draw = ImageDraw.Draw(lines)
    ink, thick = (*accent, 46), max(2, min(size) // 360)
    if variant % 3 == 0:
        for n in range(1, 5):
            r = min(size) * 0.19 * n
            draw.ellipse(
                (width * 0.96 - r, height * 0.1 - r, width * 0.96 + r, height * 0.1 + r),
                outline=ink, width=thick,
            )
    elif variant % 3 == 1:
        gap = min(size) // 9
        for n in range(-2, 5):
            draw.line(
                (-gap, height - gap * (n + 3), gap * (n + 4), height + gap), fill=ink, width=thick
            )
    else:
        gap = min(size) // 16
        for row in range(6):
            for column in range(6):
                cx, cy = width - gap * (column + 1.2), height - gap * (row + 1.2)
                draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=ink)
    picture.paste(lines, mask=lines.getchannel("A"))
    return picture


def canvas(path: Path, size, accent, variant: int, *, whole: bool = False) -> Image.Image:
    """The picture slightly larger than the video, so that the camera has room to move."""
    room = 1.16
    big = (round(size[0] * room / 2) * 2, round(size[1] * room / 2) * 2)
    with Image.open(path) as opened:
        clear = opened.mode == "RGBA"
        picture = opened.convert("RGBA" if clear else "RGB")
    lost = 1 - min(
        picture.width / picture.height / (big[0] / big[1]),
        big[0] / big[1] / (picture.width / picture.height),
    )
    if not clear and not whole and lost < 0.45:
        # People and products sit above the middle more often than below it.
        return ImageOps.fit(picture, big, Image.Resampling.LANCZOS, centering=(0.5, 0.38))
    if clear:
        back = backdrop(big, accent, variant)
        inner = (round(size[0] * 0.8), round(size[1] * 0.62))
    else:
        back = ImageOps.fit(picture, (big[0] // 8, big[1] // 8), Image.Resampling.BILINEAR)
        back = back.filter(ImageFilter.GaussianBlur(9)).point(lambda v: round(v * 0.5))
        back = back.resize(big, Image.Resampling.BICUBIC)
        inner = (round(size[0] * 0.98), round(size[1] * 0.86))
    front = ImageOps.contain(picture, inner, Image.Resampling.LANCZOS)
    place = ((big[0] - front.width) // 2, (big[1] - front.height) // 2)
    back.paste(front, place, front if clear else None)
    return back


def camera(picture: Image.Image, size, frames: int, move: int) -> Iterator[bytes]:
    """A slow zoom or pan, positioned between pixels so that it does not shake."""
    width, height = picture.size
    spare_x, spare_y = width - size[0], height - size[1]
    for n in range(frames):
        t = n / max(1, frames - 1)
        t = t * t * (3 - 2 * t) * 0.5 + t * 0.5
        if move % 4 in (0, 1):
            t = t if move % 4 == 0 else 1 - t
            w, h = width - spare_x * t, height - spare_y * t
            x, y = (width - w) / 2, (height - h) * 0.42
        else:
            t = t if move % 4 == 2 else 1 - t
            w, h = size[0] + spare_x * 0.25, size[1] + spare_y * 0.25
            x, y = (width - w) * t, (height - h) * 0.4
        frame = picture.resize(size, Image.Resampling.BICUBIC, box=(x, y, x + w, y + h))
        yield frame.tobytes()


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
