"""Automatic checks of new pictures and clips by a model that can see.

A check never stops a video. When the model gives no usable answer, the result counts as unchecked.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from computeflow.video import media, script
from computeflow.video.projects import write_private

PASS = 7
# After this many failed answers in a row, the rest of the video is made without checks.
GIVE_UP = 2


class CheckUnavailable(RuntimeError):
    """The checking model did not answer. The message is safe to show."""


@dataclass
class Verdict:
    score: int
    problems: list[str] = field(default_factory=list)
    fix: str = ""

    @property
    def passed(self) -> bool:
        return self.score >= PASS


def check_prompt(order: str, line: str, *, clip: bool, reference: str) -> str:
    kind = "clip" if clip else "picture"
    lines = [
        f"You check the work of an AI artist for a video. Compare the {kind} with the order.",
        f"Order: {order}",
    ]
    if line:
        lines.append(f"Words spoken over it: {line}")
    if reference:
        lines.append(
            f"The first image is the owner's own {reference}. The new {kind} must show the same "
            f"{reference}, with the same shape, colors and features."
        )
    if clip:
        lines.append(
            "The last image shows four moments of the clip from left to right. Look for things that "
            "change shape, appear from nowhere, melt or jump."
        )
    lines += [
        ("Give a score from 0 to 10. 9 or 10: everything ordered is there and looks real. 7 or 8: only "
        "small flaws that a viewer would not notice. 6 or less: something ordered is missing or "
        "wrong, a body, hand, face or object is deformed, or there is unwanted text."),
        ('Answer only with JSON: {"score": 8, "problems": ["..."], "fix": "..."}. "problems" lists at '
        'most 3 short faults. "fix" is one sentence that describes what must be visible instead, or ""'
        "."),
    ]
    return "\n".join(lines)


def read_verdict(answer: str) -> Verdict:
    data = script.read_json(answer)
    try:
        score = float(data["score"])
    except (KeyError, TypeError, ValueError) as error:
        raise script.UnreadableAnswer("The checking model gave no score") from error
    if not 0 <= score <= 10:
        raise script.UnreadableAnswer("The checking model gave no usable score")
    listed = data.get("problems")
    problems = [" ".join(p.split())[:200] for p in listed if isinstance(p, str) and p.strip()] if (
        isinstance(listed, list)
    ) else []
    fix = data.get("fix")
    return Verdict(int(score), problems[:3], " ".join(fix.split())[:300] if isinstance(fix, str) else "")


class Checker:
    """Asks one model about one picture or clip at a time, and remembers its answers."""

    def __init__(self, look: Callable[[str, list[Path]], str], name: str, *, local: bool = False):
        self._look, self.name, self.local = look, name, local
        self.failure = ""
        self._failed = 0

    @property
    def active(self) -> bool:
        return self._failed < GIVE_UP

    def judge(
        self, made: Path, order: str, line: str, reference: Path | None, kind: str, notes: Path
    ) -> Verdict | None:
        """The verdict on one file, or None when it could not be checked."""
        clip = made.suffix == ".mp4"
        prompt = check_prompt(order, line, clip=clip, reference=kind if reference else "")
        saved = notes / f"{made.stem}.{script.fingerprint(self.name, prompt)}.json"
        try:
            return Verdict(**json.loads(saved.read_text()))
        except (OSError, ValueError, TypeError):
            pass
        if not self.active:
            return None
        images = []
        try:
            if reference:
                images.append(notes / f"{made.stem}.reference.jpg")
                media.thumbnail(reference, images[0], 768)
            images.append(notes / f"{made.stem}.look.jpg")
            if clip:
                media.strip(made, images[-1])
            else:
                media.thumbnail(made, images[-1], 1024)
            verdict = read_verdict(self._look(prompt, images))
        except (CheckUnavailable, script.UnreadableAnswer, media.MediaError) as error:
            self._failed += 1
            self.failure = str(error)
            return None
        finally:
            for path in images:
                path.unlink(missing_ok=True)
        self._failed = 0
        write_private(saved, json.dumps(vars(verdict)).encode())
        return verdict
