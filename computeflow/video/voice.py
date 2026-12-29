"""Narration with Kokoro 82M (Apache 2.0 weights) on this computer's processor.

kokoro-onnx is MIT licensed. It turns text into sounds with espeak-ng, which is GPL-3.0.
"""

import hashlib
import importlib.util
import os
import wave
from collections.abc import Callable
from pathlib import Path
from threading import Lock

import httpx
import numpy as np

_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
# Checked 2026-12-28 against the release files.
FILES = {
    "kokoro-v1.0.onnx": (
        325_505_369, "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"
    ),
    "voices-v1.0.bin": (
        28_214_398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
    ),
}
DOWNLOAD_BYTES = sum(size for size, _ in FILES.values())
RATE = 24_000
NO_VOICE = "none"
# Voice, name, language, espeak language.
VOICES = {
    "af_heart": ("Heart", "English (US)", "en-us"),
    "af_bella": ("Bella", "English (US)", "en-us"),
    "af_nicole": ("Nicole, whispered", "English (US)", "en-us"),
    "am_michael": ("Michael", "English (US)", "en-us"),
    "am_fenrir": ("Fenrir", "English (US)", "en-us"),
    "am_puck": ("Puck", "English (US)", "en-us"),
    "bf_emma": ("Emma", "English (UK)", "en-gb"),
    "bm_george": ("George", "English (UK)", "en-gb"),
    "ef_dora": ("Dora", "Spanish", "es"),
    "em_alex": ("Alex", "Spanish", "es"),
    "ff_siwis": ("Siwis", "French", "fr-fr"),
    "hf_alpha": ("Alpha", "Hindi", "hi"),
    "hm_omega": ("Omega", "Hindi", "hi"),
    "if_sara": ("Sara", "Italian", "it"),
    "im_nicola": ("Nicola", "Italian", "it"),
    "pf_dora": ("Dora", "Portuguese (Brazil)", "pt-br"),
    "pm_alex": ("Alex", "Portuguese (Brazil)", "pt-br"),
}

Word = tuple[str, float, float]


class VoiceError(RuntimeError):
    pass


def supported() -> bool:
    """False on Intel Macs, for which onnxruntime is no longer published."""
    return importlib.util.find_spec("kokoro_onnx") is not None


def installed(folder: Path) -> bool:
    return supported() and all(
        (folder / name).is_file() and (folder / name).stat().st_size == size
        for name, (size, _) in FILES.items()
    )


def download(
    folder: Path,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
    transport: httpx.BaseTransport | None = None,
) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    done = 0
    with httpx.Client(
        follow_redirects=True, timeout=httpx.Timeout(60, connect=15), transport=transport
    ) as client:
        for name, (size, digest) in FILES.items():
            part = folder / f"{name}.part"
            seen, count = hashlib.sha256(), 0
            try:
                with client.stream("GET", _RELEASE + name) as reply, part.open("wb") as out:
                    reply.raise_for_status()
                    for chunk in reply.iter_bytes(1 << 20):
                        if cancelled():
                            raise VoiceError("The download was stopped")
                        count += len(chunk)
                        if count > size:
                            break
                        seen.update(chunk)
                        out.write(chunk)
                        progress(done + count)
                if count != size or seen.hexdigest() != digest:
                    raise VoiceError(
                        "The downloaded voice does not match the expected file, so it was removed"
                    )
                os.replace(part, folder / name)
            except httpx.HTTPError as error:
                raise VoiceError(
                    "The voice could not be downloaded. Check that you are online and try again."
                ) from error
            finally:
                part.unlink(missing_ok=True)
            done += size


def spread(words: list[str], start: float, end: float) -> list[Word]:
    """Share a stretch of time between words by their length."""
    weights = [len(word) + 1.5 for word in words]
    total, at, timed = sum(weights), start, []
    for word, weight in zip(words, weights, strict=True):
        until = at + (end - start) * weight / total
        timed.append((word, at, until))
        at = until
    return timed


class Narrator:
    def __init__(self, folder: Path):
        self.folder = folder
        self._model = None
        self._lock = Lock()

    def speak(self, text: str, voice: str) -> tuple[np.ndarray, list[Word]]:
        """Spoken audio as 24 kHz floats, and when each written word is heard."""
        if voice not in VOICES:
            raise VoiceError("Choose a voice from the list")
        if not installed(self.folder):
            raise VoiceError("Install the voice first, or choose captions without a voice")
        with self._lock:
            if self._model is None:
                from kokoro_onnx import Kokoro

                self._model = Kokoro(
                    str(self.folder / "kokoro-v1.0.onnx"), str(self.folder / "voices-v1.0.bin")
                )
            try:
                audio, _, sounds = self._model.create_timed(text, voice, 1.0, VOICES[voice][2])
            except (ValueError, RuntimeError) as error:
                raise VoiceError(f"The voice cannot read this line: {text[:80]}") from error
        return audio.astype(np.float32), match_words(text.split(), sounds, len(audio) / RATE)


def speaks(voice: str, language: str) -> bool:
    return voice in VOICES and VOICES[voice][1].lower().startswith(language.strip().lower())


def voice_for(language: str) -> str:
    """The first voice of a language, or no voice when the language has none."""
    wanted = language.strip().lower()
    return next(
        (key for key, (_, spoken, _) in VOICES.items() if spoken.lower().startswith(wanted)),
        NO_VOICE,
    )


def match_words(written: list[str], sounds: list, seconds: float) -> list[Word]:
    """Group timed sounds into words. Numbers can sound as several words, so counts may differ."""
    groups: list[list[float]] = []
    fresh = True
    for sound in sounds:
        if sound.phoneme == " ":
            fresh = True
        elif fresh:
            groups.append([sound.start, sound.end])
            fresh = False
        else:
            groups[-1][1] = sound.end
    if len(groups) == len(written):
        return [(w, *g) for w, g in zip(written, groups, strict=True)]
    if not written:
        return []
    begin = groups[0][0] if groups else 0.0
    return spread(written, begin, groups[-1][1] if groups else seconds)


def write_wav(path: Path, audio: np.ndarray, rate: int) -> None:
    """Mono floats, or stereo floats with two columns, as 16-bit PCM."""
    data = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1 if data.ndim == 1 else data.shape[1])
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data.tobytes())


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as source:
        data = np.frombuffer(source.readframes(source.getnframes()), "<i2")
        audio = data.reshape(-1, source.getnchannels()).astype(np.float32) / 32767
        return audio, source.getframerate()
