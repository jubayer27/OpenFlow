"""Music and sound effects that belong to OpenFlow, placed to the hundredth of a second.

scripts/build_video_sounds.py wrote them, so a published video has nothing to clear.
"""

import subprocess
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
import numpy as np

FOLDER = Path(__file__).parent / "sounds"
RATE = 48_000


def music(mood: str) -> Path:
    return FOLDER / f"music-{mood}.opus"


@lru_cache(maxsize=32)
def effect(name: str) -> np.ndarray:
    raw = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(FOLDER / f"{name}.opus"),
         "-f", "f32le", "-ac", "2", "-ar", str(RATE), "-"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    return np.frombuffer(raw, "<f4").reshape(-1, 2)


def track(events: list[tuple[str, float, float]], seconds: float) -> np.ndarray:
    """One stereo track with every effect at its time. Two at the same moment do not clip."""
    out = np.zeros((round(seconds * RATE), 2), np.float32)
    for name, at, strength in events:
        sound, begin = effect(name), round(at * RATE)
        if begin < 0:
            sound, begin = sound[-begin:], 0
        part = sound[: max(0, len(out) - begin)]
        out[begin : begin + len(part)] += part * strength
    return np.tanh(out)
