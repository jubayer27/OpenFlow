"""Rebuild the music and sound effects of the Videos page.

    apt-get install fluidsynth fluid-soundfont-gm     (FluidR3 GM by Frank Wen, MIT licence)
    uv run python scripts/build_video_sounds.py

The five tracks are written here note by note and played with the samples of FluidR3 GM. The
effects are made from noise and sine waves, or from the same samples. No recording of anyone else
is used, so a video with them has nothing to clear.
"""

import struct
import subprocess
import tempfile
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np

RATE = 48_000
FONT = "/usr/share/sounds/sf2/FluidR3_GM.sf2"
TARGET = Path(__file__).parents[1] / "computeflow/video/sounds"
BEAT = 480  # MIDI ticks
rng = np.random.default_rng(20261229)

# General MIDI programs
PIANO, EPIANO, GLOCK, VIBES, MARIMBA, GUITAR, MUTED = 0, 4, 9, 11, 12, 25, 28
BASS, SYNTH_BASS, CELLO, PIZZICATO, STRINGS, SLOW_STRINGS, CHOIR, PAD, WARM = (
    33, 38, 42, 45, 48, 49, 52, 88, 89)
KICK, SNARE, CLAP, HAT, OPEN_HAT, SHAKER, RIM, CRASH, TOM = 36, 38, 39, 42, 46, 70, 37, 49, 41
DRUMS = 9


# --- a small MIDI writer ------------------------------------------------------------------


class Song:
    def __init__(self, tempo: float):
        self.tempo, self.events, self.channels = tempo, [], {}

    def channel(self, program: int, volume: int = 100, pan: int = 64, echo: int = 40) -> int:
        number = [n for n in range(16) if n != DRUMS][len(self.channels)]
        self.channels[number] = (program, volume, pan, echo)
        return number

    def note(self, channel: int, pitch: int, at: float, long: float, loud: float) -> None:
        """`at` and `long` in beats. Small differences keep it from sounding like a machine."""
        begin = max(0, round((at + rng.normal(0, 0.008)) * BEAT))
        hit = int(np.clip(loud * rng.uniform(0.9, 1.08), 1, 127))
        self.events.append((begin, 1, bytes((0x90 | channel, pitch, hit))))
        self.events.append((begin + max(20, round(long * BEAT)), 0, bytes((0x80 | channel, pitch, 0))))

    def save(self, path: Path) -> None:
        setup = [(0, 0, b"\xff\x51\x03" + struct.pack(">I", round(6e7 / self.tempo))[1:])]
        for number, (program, volume, pan, echo) in self.channels.items():
            setup.append((0, 0, bytes((0xC0 | number, program))))
            for control, value in ((7, volume), (10, pan), (91, echo)):
                setup.append((0, 0, bytes((0xB0 | number, control, value))))
        setup += [(0, 0, bytes((0xB0 | DRUMS, 7, 92))), (0, 0, bytes((0xB0 | DRUMS, 91, 25)))]
        track, before = b"", 0
        for at, _, data in setup + sorted(self.events, key=lambda e: e[:2]):
            wait, before = at - before, at
            size = [wait & 0x7F]
            while wait := wait >> 7:
                size.append(wait & 0x7F | 0x80)
            track += bytes(reversed(size)) + data
        track += b"\x00\xff\x2f\x00"
        path.write_bytes(
            b"MThd" + struct.pack(">IHHH", 6, 0, 1, BEAT) + b"MTrk" + struct.pack(">I", len(track)) + track
        )


def play(song: Song) -> np.ndarray:
    with tempfile.TemporaryDirectory() as folder:
        midi, sound = Path(folder) / "a.mid", Path(folder) / "a.wav"
        song.save(midi)
        subprocess.run(
            ["fluidsynth", "-ni", "-g", "0.5", "-r", str(RATE), "-R", "1", "-C", "0",
             "-o", "synth.reverb.room-size=0.62", "-o", "synth.reverb.level=0.55",
             "-F", str(sound), FONT, str(midi)],
            check=True, capture_output=True,
        )
        with wave.open(str(sound)) as file:
            data = np.frombuffer(file.readframes(file.getnframes()), "<i2").reshape(-1, 2)
    return data.astype(np.float64) / 32768


# --- the tracks: 32 bars of four beats that begin gently, grow, and lead back to the start --


def chord(song, channel, pitches, at, long, loud, strum=0.0) -> None:
    for n, pitch in enumerate(pitches):
        song.note(channel, pitch, at + n * strum, long - n * strum, loud)


def drums(song, at, pattern: dict[int, str], loud: dict[int, int]) -> None:
    """One bar written as sixteen steps: x is a hit, o a soft one."""
    for pitch, steps in pattern.items():
        for n, step in enumerate(steps):
            if step != ".":
                song.note(DRUMS, pitch, at + n / 4, 0.2, loud[pitch] * (1 if step == "x" else 0.55))


def upbeat() -> tuple[Song, int]:
    song = Song(108)
    chords = [(50, (62, 66, 69)), (45, (61, 64, 69)), (47, (62, 66, 71)), (43, (62, 67, 71))]
    pluck, piano, bass = song.channel(MUTED, 88, 44), song.channel(PIANO, 74, 78), song.channel(BASS, 92)
    bells, pad = song.channel(GLOCK, 60, 84, 70), song.channel(WARM, 52)
    tune = [(0, 81), (1.5, 78), (2.5, 76), (4, 76), (5.5, 73), (6.5, 74), (8, 78), (9.5, 74),
            (10.5, 76), (12, 74), (13, 71), (14, 69)]
    for bar in range(32):
        at, (root, notes), part = bar * 4, chords[bar % 4], bar // 8
        for n, step in enumerate((0, 1, 2, 1, 0, 2, 1, 2)):
            song.note(pluck, notes[step] - 12 * (n in (0, 4)), at + n / 2, 0.3, 74 if n % 4 == 0 else 58)
        chord(song, pad, notes, at, 4, 48)
        if part >= 1:
            for beat in (0, 1.5, 2.5):
                chord(song, piano, notes, at + beat, 0.6, 62)
            for beat, long in ((0, 1.2), (1.5, 0.8), (2.5, 1.2)):
                song.note(bass, root - 12, at + beat, long, 84)
            drums(song, at, {KICK: "x.....x.x.......", CLAP: "....x.......x...",
                             SHAKER: "o.x.o.x.o.x.o.x."}, {KICK: 92, CLAP: 62, SHAKER: 44})
        else:
            drums(song, at, {SHAKER: "..o...o...o...o."}, {SHAKER: 40})
        if part == 2 and bar % 4 == 0:
            for beat, pitch in tune:
                song.note(bells, pitch, at + beat, 1.2, 62)
        if bar in (7, 23):
            song.note(DRUMS, CRASH, at + 4, 2, 46)
    return song, 128


def calm() -> tuple[Song, int]:
    song = Song(76)
    chords = [(41, (57, 60, 64, 67)), (40, (55, 59, 62, 66)), (38, (53, 57, 60, 64)), (36, (52, 55, 59, 62))]
    keys, bass, pad = song.channel(EPIANO, 96, 58, 60), song.channel(BASS, 84), song.channel(WARM, 56, 64, 80)
    vibes = song.channel(VIBES, 66, 82, 80)
    tune = [(0.5, 76), (1.5, 79), (3, 74), (5, 71), (6.5, 74), (8.5, 72), (10, 69), (12.5, 71), (14, 67)]
    for bar in range(32):
        at, (root, notes), part = bar * 4, chords[bar % 4], bar // 8
        chord(song, keys, notes, at, 1.8, 58, 0.025)
        chord(song, keys, notes[1:], at + 2.5, 1.2, 44, 0.02)
        chord(song, pad, notes[:3], at, 4, 44)
        if part >= 1:
            song.note(bass, root, at, 1.7, 76)
            song.note(bass, root + 7 if bar % 2 else root, at + 2.5, 1.2, 64)
            drums(song, at, {KICK: "x.........x.....", RIM: "....x.......x...",
                             HAT: "o.x.o.x.o.xoo.x."}, {KICK: 74, RIM: 50, HAT: 34})
        if part in (2, 3) and bar % 4 == 0:
            for beat, pitch in tune:
                song.note(vibes, pitch, at + beat, 1.6, 54 if part == 2 else 44)
    return song, 128


def inspiring() -> tuple[Song, int]:
    song = Song(90)
    chords = [(45, (57, 60, 64)), (41, (57, 60, 65)), (48, (55, 60, 64)), (43, (55, 59, 62))]
    piano, strings = song.channel(PIANO, 98, 60, 60), song.channel(STRINGS, 62, 70, 80)
    pizz, cello = song.channel(PIZZICATO, 74, 46, 60), song.channel(CELLO, 72, 58, 60)
    high = song.channel(SLOW_STRINGS, 52, 76, 90)
    line = [76, 77, 79, 74]
    for bar in range(32):
        at, (root, notes), part = bar * 4, chords[bar % 4], bar // 8
        a, b, c = notes
        for n, pitch in enumerate((a, c, b + 12, c, a + 12, c, b + 12, c)):
            song.note(piano, pitch, at + n / 2, 0.9, 70 if n % 4 == 0 else 54)
        song.note(piano, root, at, 3.8, 66)
        if part >= 1:
            chord(song, strings, notes, at, 4, 58 + part * 4)
            song.note(cello, root, at, 4, 64)
            for n in range(8):
                song.note(pizz, notes[n % 3], at + n / 2, 0.3, 58)
        if part >= 2:
            song.note(high, line[bar % 4], at, 4, 60)
            drums(song, at, {KICK: "x.......x.x.....", TOM: "x.....x.....x.x.",
                             SHAKER: "o.o.x.o.o.o.x.o."}, {KICK: 78, TOM: 46, SHAKER: 38})
        if bar in (15, 23):
            song.note(DRUMS, CRASH, at + 4, 3, 40)
    return song, 128


def serious() -> tuple[Song, int]:
    song = Song(82)
    chords = [(38, (62, 65, 69)), (34, (62, 65, 70)), (41, (60, 65, 69)), (36, (60, 64, 67))]
    piano, low = song.channel(PIANO, 84, 70, 90), song.channel(CELLO, 80, 56, 60)
    strings, pulse = song.channel(SLOW_STRINGS, 58, 72, 90), song.channel(PIZZICATO, 78, 48, 50)
    choir = song.channel(CHOIR, 34, 64, 100)
    for bar in range(32):
        at, (root, notes), part = bar * 4, chords[bar % 4], bar // 8
        for n in range(8):
            song.note(pulse, root + 12 if n % 4 else root + 24, at + n / 2, 0.25, 62 if n % 2 == 0 else 46)
        song.note(low, root, at, 4, 62)
        for beat, step in ((0, 0), (1.5, 1), (2, 2)) if bar % 2 == 0 else ((0, 2), (2.5, 1)):
            song.note(piano, notes[step] + 12, at + beat, 1.8, 56)
        if part >= 1:
            chord(song, strings, notes, at, 4, 50 + part * 4)
            drums(song, at, {HAT: "o...o...o...o.o."}, {HAT: 32})
        if part >= 2:
            chord(song, choir, notes[:2], at, 4, 50)
            drums(song, at, {KICK: "x.......x.......", TOM: "......o.......x."}, {KICK: 74, TOM: 50})
    return song, 128


def energetic() -> tuple[Song, int]:
    song = Song(122)
    chords = [(45, (57, 60, 64)), (43, (55, 59, 62)), (41, (57, 60, 65)), (43, (55, 59, 64))]
    pluck, bass = song.channel(MARIMBA, 86, 48, 50), song.channel(SYNTH_BASS, 80)
    guitar, pad = song.channel(MUTED, 76, 82, 30), song.channel(PAD, 44, 64, 80)
    for bar in range(32):
        at, (root, notes), part = bar * 4, chords[bar % 4], bar // 8
        for n, step in enumerate((0, 2, 1, 2, 0, 2, 1, 0)):
            song.note(pluck, notes[step] + 12, at + n / 2, 0.3, 70 if n % 2 == 0 else 54)
        chord(song, pad, notes, at, 4, 46)
        if part != 3 or bar % 8 >= 4:
            drums(song, at, {KICK: "x...x...x...x...", HAT: "..x...x...x...x."}, {KICK: 90, HAT: 46})
            for n in range(8):
                song.note(bass, root - 12 + 12 * (n % 2), at + n / 2, 0.32, 78 if n % 2 == 0 else 60)
        if part >= 1:
            drums(song, at, {CLAP: "....x.......x..o", SHAKER: "oxooxxooxooxxoox"}, {CLAP: 66, SHAKER: 34})
            for beat in (0.5, 1.25, 2.5, 3.25):
                chord(song, guitar, notes, at + beat, 0.18, 56)
        if bar % 8 == 7:
            drums(song, at, {SNARE: "........o.o.oxxx"}, {SNARE: 60})
            song.note(DRUMS, CRASH, at + 4, 2, 42)
    return song, 128


def loop(song: Song, beats: int) -> np.ndarray:
    """Play it twice and keep the second time, so that the echo of the end is in the beginning."""
    events, step = list(song.events), beats * BEAT
    song.events += [(at + step, order, data) for at, order, data in events]
    sound, long = play(song), round(beats * 60 / song.tempo * RATE)
    return sound[long : long * 2]


# --- effects ------------------------------------------------------------------------------


def seconds(long: float) -> np.ndarray:
    return np.arange(round(long * RATE)) / RATE


def noise(long: float, low, high) -> np.ndarray:
    """Noise between two frequencies that may move, made in short overlapping pieces."""
    size, hop = 2048, 512
    total = round(long * RATE)
    out = np.zeros(total + size)
    window, bands = np.hanning(size), np.fft.rfftfreq(size, 1 / RATE)
    for start in range(0, total, hop):
        t = start / total
        a, b = (f(t) if callable(f) else f for f in (low, high))
        shape = 1 / (1 + (a / np.maximum(bands, 1)) ** 4) / (1 + (bands / b) ** 4)
        out[start : start + size] += np.fft.irfft(np.fft.rfft(rng.normal(size=size)) * shape) * window
    return out[:total]


def stereo(left, right=None) -> np.ndarray:
    return np.stack([left, left if right is None else right], 1)


def room(sound: np.ndarray, long: float, share: float) -> np.ndarray:
    """A short echo from decaying noise, different on both sides."""
    t = seconds(long)
    tail = np.zeros((round(long * RATE), 2))
    size = len(sound) + len(t)
    both = np.zeros((size, 2))
    both[: len(sound)] = sound
    for side in (0, 1):
        tail[:, side] = rng.normal(size=len(t)) * np.exp(-6.5 * t / long)
        wet = np.fft.irfft(np.fft.rfft(both[:, side], 2 * size) * np.fft.rfft(tail[:, side], 2 * size))
        both[:, side] += share * wet[:size] / np.sqrt(np.sum(tail[:, side] ** 2))
    return both


def whoosh(long: float, top: float, turn: int) -> np.ndarray:
    t = seconds(long) / long
    rise = np.where(t < 0.55, (t / 0.55) ** 2.4, (1 - (t - 0.55) / 0.45) ** 1.8)
    body = noise(long, lambda x: 180 + top * 0.16 * np.sin(np.pi * x), lambda x: 500 + top * np.sin(np.pi * x) ** 1.5)
    side = 0.5 + 0.42 * turn * (2 * t - 1)
    return room(stereo(body * rise * np.sqrt(1 - side), body * rise * np.sqrt(side)), 0.25, 0.12)


def pop(high: float) -> np.ndarray:
    t = seconds(0.12)
    pitch = high * (0.42 + 0.58 * np.exp(-t * 55))
    tone = np.sin(2 * np.pi * np.cumsum(pitch) / RATE) * np.exp(-t * 38) * np.minimum(1, t * 900)
    return room(stereo(tone + 0.05 * noise(0.12, 1500, 7000) * np.exp(-t * 200)), 0.12, 0.08)


def tick() -> np.ndarray:
    t = seconds(0.04)
    return stereo(np.sin(2 * np.pi * 2100 * t) * np.exp(-t * 260) + 0.3 * noise(0.04, 2500, 9000) * np.exp(-t * 320))


def impact() -> np.ndarray:
    t = seconds(0.9)
    pitch = 46 + 74 * np.exp(-t * 16)
    boom = np.sin(2 * np.pi * np.cumsum(pitch) / RATE) * np.exp(-t * 4.6)
    knock = noise(0.9, 60, 900) * np.exp(-t * 34) * 0.8
    return room(stereo(np.tanh(1.5 * boom) + knock), 1.1, 0.16)


def riser() -> np.ndarray:
    t = seconds(1.3) / 1.3
    air = noise(1.3, lambda x: 300 + 1700 * x**2, lambda x: 900 + 7000 * x**2) * t**2.2
    pitch = 220 * 2 ** (1.6 * t)
    tone = np.sin(2 * np.pi * np.cumsum(pitch) / RATE) * t**2 * 0.14
    end = np.minimum(1, (1 - t) * 26)
    return room(stereo((air + tone) * end), 0.35, 0.14)


def bells(program: int, notes: list[tuple[float, int, int]]) -> np.ndarray:
    song = Song(120)
    channel = song.channel(program, 110, 64, 70)
    for at, pitch, loud in notes:
        song.note(channel, pitch, at * 2, 2.4, loud)
    sound = play(song)[: round(1.8 * RATE)]
    sound[-RATE // 3 :] *= np.linspace(1, 0, RATE // 3)[:, None]
    return sound


# --- saving -------------------------------------------------------------------------------


def save(name: str, sound: np.ndarray, *, music: bool) -> None:
    sound = sound / np.max(np.abs(sound)) * 0.7
    filters = ["highpass=f=38"] if music else []
    if music:
        # Room for the voice, soft highs, and the same loudness for every track.
        filters += ["equalizer=f=2600:t=q:w=0.9:g=-3.5", "lowpass=f=13500",
                    "acompressor=threshold=0.16:ratio=2.2:attack=25:release=220"]
    TARGET.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / "a.wav"
        with wave.open(str(raw), "wb") as file:
            file.setnchannels(2)
            file.setsampwidth(2)
            file.setframerate(RATE)
            file.writeframes((sound * 32767).astype("<i2").tobytes())
        tool = imageio_ffmpeg.get_ffmpeg_exe()
        gain = 0.0
        if music:
            log = subprocess.run(
                [tool, "-hide_banner", "-i", raw, "-af", ",".join([*filters, "ebur128"]), "-f", "null", "-"],
                capture_output=True, text=True, check=True,
            ).stderr
            gain = -18.0 - float(log.rsplit("I:", 1)[1].split("LUFS")[0])
            filters.append(f"volume={gain:.2f}dB")
        subprocess.run(
            [tool, "-y", "-v", "error", "-i", raw, *(["-af", ",".join(filters)] if filters else []),
             "-c:a", "libopus", "-b:a", "112k" if music else "96k", "-map_metadata", "-1", "-bitexact",
             TARGET / f"{name}.opus"],
            check=True,
        )
    print(f"{name}: {len(sound) / RATE:.1f} s, gain {gain:+.1f} dB")


def main() -> None:
    for name, write in (("music-upbeat", upbeat), ("music-calm", calm), ("music-inspiring", inspiring),
                        ("music-serious", serious), ("music-energetic", energetic)):
        save(name, loop(*write()), music=True)
    for name, sound in {
        "whoosh-1": whoosh(0.55, 5200, 1), "whoosh-2": whoosh(0.5, 7000, -1),
        "whoosh-3": whoosh(0.7, 3600, 1), "swipe": whoosh(0.28, 9000, 1),
        "pop-1": pop(560), "pop-2": pop(720), "pop-3": pop(860), "tick": tick(),
        "impact": impact(), "riser": riser(),
        "ding": bells(GLOCK, [(0, 84, 100), (0.07, 91, 86)]),
        "sparkle": bells(GLOCK, [(0, 79, 76), (0.08, 84, 82), (0.16, 88, 88), (0.24, 91, 92), (0.34, 96, 84)]),
        "low": bells(MARIMBA, [(0, 57, 100), (0.12, 53, 96)]),
    }.items():
        save(name, sound, music=False)


if __name__ == "__main__":
    main()
