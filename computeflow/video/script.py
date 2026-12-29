"""Prompts for the script and the scene plan, and strict reading of what a model answers.

The scene plan is built around numbered lines that OpenFlow cuts itself. The model chooses
pictures and may add scenes, so a small local model cannot lose or change the owner's words.
"""

import hashlib
import json
import re
from dataclasses import dataclass

from computeflow.video import direct, symbols
from computeflow.video.projects import MAX_SCENES, Asset, Brief, Graphic, Item, Project, Scene

# Spoken English runs at about 150 words a minute.
WORDS_PER_SECOND = 2.5
WORDS_PER_SCENE = 20
MAX_ADDED = 3
SCENE_CHARACTERS = 600
# What a model may call each kind of picture.
GRAPHICS = {
    "title": "title", "object": "object", "list": "points", "points": "points", "steps": "steps",
    "number": "number", "bars": "bars", "chart": "bars", "compare": "compare", "quote": "quote",
    "closing": "closing", "card": "title",
}
_SENTENCE = re.compile(r"(?<=[.!?…。！？।])\s+|\n+")
_CLAUSE = re.compile(r"(?<=[,;:—、，])\s+")
# Chinese, Japanese and Thai are written without spaces. Two characters take about one word's time.
_DENSE = re.compile(r"[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff]")


class UnreadableAnswer(ValueError):
    """The model did not answer in the requested shape."""


def fingerprint(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def words(text: str) -> int:
    dense = len(_DENSE.findall(text))
    return -(-dense // 2) + len(_DENSE.sub(" ", text).split() if dense else text.split())


def topics_prompt(niche: str) -> str:
    return (
        "Suggest 6 specific topics for a short online video about the subject below. Each topic is "
        "one line of at most 14 words, names one concrete angle, and promises nothing untrue. "
        'Answer only with JSON: {"topics": ["...", "..."]}\n\n'
        f"Subject: {niche}"
    )


def script_prompt(brief: Brief, assets: list[Asset], current: str = "", notes: str = "") -> str:
    target = round(brief.seconds * WORDS_PER_SECOND)
    lines = [
        f"Write the spoken script for a {brief.seconds}-second video in {brief.language}.",
        f"Topic: {brief.topic}",
        f"Audience: {brief.audience or 'general viewers'}",
        f"Tone: {brief.tone}",
        f"Length: about {target} words, and never more than {round(target * 1.15)}.",
        ("Open with one short sentence that makes the viewer want to know more. Give the useful "
        "points in a logical order, one idea per sentence, with short sentences that are easy to "
        "say aloud. End with a clear closing line."),
        ("Do not invent statistics, quotes, studies, prices or names. Leave a fact out when you are "
        "not sure of it."),
        ("Answer only with the words to be spoken: no title, scene directions, speaker names, "
        "emojis, lists or markdown."),
    ]
    if any(asset.role == "person" for asset in assets):
        lines.append("The owner speaks to the camera, so write in the first person.")
    if current.strip() and notes.strip():
        lines += [
            "Revise the script below. Change only what the request asks for.",
            f"Request: {notes.strip()}",
            f"Script:\n{current.strip()}",
        ]
    elif notes.strip():
        lines.append(f"Also follow this request: {notes.strip()}")
    return "\n".join(lines)


def clean_script(answer: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL)
    text = re.sub(r"^```\w*|```$", "", text.strip(), flags=re.MULTILINE)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:#+|[-*•]|\d+[.)])\s+", "", line)
        line = re.sub(r"\*\*|__", "", line).strip()
        # Stage directions on their own line, such as [Music] or (Scene 2).
        if re.fullmatch(r"[\[(].*[\])]", line):
            continue
        line = re.sub(r"^(?:narrator|voice ?over|host|speaker)\s*:\s*", "", line, flags=re.IGNORECASE)
        lines.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip().strip('"“”').strip()
    if not text:
        raise UnreadableAnswer("The model returned no script")
    return text[:12_000]


def _fit(sentence: str, limit: int) -> list[str]:
    """Cut a sentence that is too long for one scene at its commas, then between words."""
    if words(sentence) <= limit and len(sentence) <= SCENE_CHARACTERS:
        return [sentence]
    parts: list[str] = []
    for clause in _CLAUSE.split(sentence):
        if parts and words(parts[-1]) + words(clause) <= limit:
            parts[-1] += " " + clause
            continue
        pieces = clause.split() or [clause]
        parts += [" ".join(pieces[i : i + limit]) for i in range(0, len(pieces), limit)]
    # Languages written without spaces have no words to cut between.
    cut = []
    for part in parts:
        size = min(limit * 2, SCENE_CHARACTERS) if words(part) > limit else SCENE_CHARACTERS
        cut += [part[i : i + size] for i in range(0, len(part), size)]
    return cut


def split_script(script: str) -> list[str]:
    """Cut a script into lines of one scene each, keeping every word in order."""
    limit = WORDS_PER_SCENE
    while True:
        lines: list[str] = []
        for paragraph in re.split(r"\n\s*\n", script):
            fresh = True
            for sentence in _SENTENCE.split(paragraph.strip()):
                for part in _fit(" ".join(sentence.split()), limit):
                    if not part:
                        continue
                    room = len(lines[-1]) + len(part) < SCENE_CHARACTERS if lines else False
                    if not fresh and room and words(lines[-1]) + words(part) <= limit * 0.8:
                        lines[-1] += " " + part
                    else:
                        lines.append(part)
                    fresh = False
        # Room for the scenes that a review may add.
        if len(lines) <= MAX_SCENES - MAX_ADDED:
            return lines
        limit += 10


def _labels(assets: list[Asset]) -> dict[str, Asset]:
    return {f"A{i}": a for i, a in enumerate((a for a in assets if a.kind != "audio"), 1)}


@dataclass(frozen=True)
class Means:
    """What this installation can show besides its own graphics and the owner's files."""

    clips: bool = False  # a picture or video model is ready
    stock: bool = False  # free photo libraries may be asked


NOTHING_ELSE = Means()


def scenes_prompt(
    project: Project, lines: list[str], notes: str, improve: bool, means: Means = NOTHING_ELSE
) -> str:
    labels = _labels(project.assets)
    files = [
        f"- {label}: {asset.kind}, {asset.role}, file name {asset.name}"
        + (f", owner's note: {asset.note}" if asset.note else "")
        for label, asset in labels.items()
    ]
    rules = [
        ("You direct a professional short video with motion graphics. Choose what the viewer sees "
         "for every numbered line of the script."),
        (f"Topic: {project.brief.topic}. Audience: {project.brief.audience or 'general viewers'}. "
        f"Language of all text on screen: {project.brief.language}. Format: {project.brief.format}."),
        'For each line choose "show":',
        '- "title": a large animated heading. For the first line, or for a question.',
        '- "object": one large illustrated object with a short heading.',
        '- "list": 2 to 4 short points in "items".',
        '- "steps": 2 to 4 actions in their order in "items".',
        '- "number": one figure that this line says, in "value", such as "64%" or "$1,250".',
        '- "bars": 2 to 5 amounts to compare in "items", each with a "value" from the script.',
        '- "compare": exactly 2 sides in "items". "better" is 0 or 1 when one side is the good one.',
        '- "quote": the spoken words themselves, for one strong sentence.',
        '- "closing": only for the last line.',
    ]
    if means.stock:
        rules.append(
            '- "photo": a real photo or film from a free library. "search" is 1 to 3 plain English '
            'words for something that can be photographed, such as "coffee beans". Use it for about '
            "every third line."
        )
    if means.clips:
        rules.append(
            '- "generate": a new picture made by an AI model. When the owner\'s product or person must '
            'be in it, give that picture\'s label in "asset".'
        )
    if files:
        rules += [
            '- "asset": one of the owner\'s files, with its label in "asset".',
            '- "presenter": the owner speaks to the camera, with the label of a person file.',
            "Use every file from the owner at least once, where it fits the words.",
        ]
    rules += [
        "Never use the same kind for more than two lines in a row, and use at least four kinds.",
        '"heading" has 2 to 6 words that add to the line and do not repeat it word for word.',
        ('"icon" is one plain English noun for something you can see, such as "rocket", "coffee" or '
        '"lock". Every item has its own icon and at most 5 words of text.'),
        "Never show a number that the script does not say.",
    ]
    if means.clips or files:
        rules.append(
            'For "generate", "asset" and "presenter" write "prompt" in English, 25 to 60 words: '
            "subject, one clear action, place, light, and one slow camera move. Never ask for text, "
            "letters, logos, brands or named real people in the picture."
        )
    rules += [
        (f'"extra" may add up to {MAX_ADDED} scenes that make the video better, such as a hook before '
        "the first line (after 0) or a closing scene. Their narration may be empty or one short "
        "sentence, and must not add new facts. It may stay empty."),
        ('"review" lists up to 3 short, concrete remarks about the script: a weak opening, a claim '
        "to check, or a missing step."),
        f'"mood" is the music: {", ".join(direct.MOODS)}.',
    ]
    if improve:
        rules.append(
            'You may improve the wording of a line: put the new text in "narration". Keep its meaning '
            "and facts. Leave it out when the line is already good."
        )
    if notes.strip():
        rules.append(f"The owner asks for this change: {notes.strip()}")
    rules.append(
        'Answer only with JSON, without fields that a line does not need: {"mood": "upbeat", '
        '"scenes": [{"n": 1, "show": "title", "heading": "Why bees dance", "icon": "bee"}, {"n": 2, '
        '"show": "list", "heading": "What a bee tells", "items": [{"text": "Distance", "icon": '
        '"ruler"}, {"text": "Direction", "icon": "compass"}]}], "extra": [], "review": ["..."]}'
    )
    return "\n".join(
        [*rules, *(["", "Owner's files:", *files] if files else []), "", "Script lines:"]
        + [f"{n}. {line}" for n, line in enumerate(lines, 1)]
    )


def read_json(answer: str) -> dict:
    """The first JSON object in an answer, whatever the model wrote around it."""
    text = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL)
    decoder = json.JSONDecoder()
    for start in (match.start() for match in re.finditer(r"\{", text)):
        try:
            value, _ = decoder.raw_decode(text[start:])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise UnreadableAnswer("The model's answer was not in the requested format")


def read_topics(answer: str) -> list[str]:
    topics = read_json(answer).get("topics")
    found = [" ".join(t.split())[:300] for t in topics or [] if isinstance(t, str) and t.strip()]
    if not found:
        raise UnreadableAnswer("The model suggested no topics")
    return found[:6]


def _text(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _graphic(item: dict, kind: str) -> Graphic:
    items = []
    for row in item.get("items") or []:
        row = {"text": row} if isinstance(row, str) else row
        if isinstance(row, dict):
            value = row.get("value")
            items.append(Item(
                text=_text(row.get("text"), 80), icon=_text(row.get("icon"), 60),
                value=str(value) if isinstance(value, int | float) else _text(value, 20),
            ))
    value, better = item.get("value"), item.get("better")
    return Graphic(
        kind=kind, icon=_text(item.get("icon"), 60), items=items[:5],
        value=str(value)[:20] if isinstance(value, int | float) else _text(value, 20),
        better=better if better in (0, 1) and not isinstance(better, bool) else None,
    )


def _scene(
    item: dict, narration: str, labels: dict[str, Asset], means: Means, script: str, *,
    added: bool = False,
) -> Scene | None:
    """One planned scene, or None when the model chose nothing that can be shown."""
    show = _text(item.get("show") or item.get("visual"), 20).lower()
    label = item.get("asset")
    asset = labels.get(label.strip().upper()) if isinstance(label, str) else None
    heading, prompt = _text(item.get("heading"), 90), _text(item.get("prompt"), 1200)
    search = _text(item.get("search"), 100)
    if direct.unsaid(heading, f"{script} {narration}", len(item.get("items") or [])):
        heading = direct.headline(narration)
    base = {"narration": narration, "heading": heading, "prompt": prompt or narration, "added": added,
            "search": search}
    if show in ("asset", "presenter") and asset is not None:
        person = asset.kind == "image" and asset.role == "person"
        return Scene(**base, visual="presenter" if show == "presenter" and person else "asset",
                     asset_id=asset.id)
    if show in ("photo", "stock", "video", "film") and means.stock and (search or narration):
        return Scene(**base, visual="stock")
    if show in ("generate", "clip") and means.clips:
        # A new clip can be told to look like one of the owner's pictures. Models garble letters,
        # so a logo is only ever placed on top.
        like = asset is not None and asset.kind == "image" and asset.role != "logo"
        return Scene(**base, visual="generate", asset_id=asset.id if like else None)
    if show in GRAPHICS:
        graphic = direct.checked(_graphic(item, GRAPHICS[show]), heading or narration, script, narration)
        if graphic:
            return Scene(**base, visual="graphic", graphic=graphic)
    return None


def short(text: str, limit: int = 7) -> str:
    parts = text.split()
    return (" ".join(parts[:limit]).rstrip(",;:.") + ("…" if len(parts) > limit else ""))[:90]


def _use_all_files(scenes: list[Scene], assets: list[Asset]) -> None:
    """Every picture and clip the owner added must appear, whatever the model chose."""
    used = {scene.asset_id for scene in scenes if scene.visual != "generate"}
    waiting = [
        a for a in assets if a.kind != "audio" and a.role != "logo" and a.id not in used
    ]
    # The owner's face opens the video; other files replace the plainest scenes from the front.
    waiting.sort(key=lambda a: a.role != "person")

    def worth(scene: Scene) -> int:
        if scene.visual == "generate":
            return 1 if scene.asset_id else 0
        if scene.visual == "stock":
            return 2
        return 3 if scene.graphic is None or scene.graphic.kind in ("object", "quote", "title") else 4

    free = sorted((s for s in scenes if s.visual not in ("asset", "presenter")), key=worth)
    for asset in waiting[: len(free)]:
        person = asset.role == "person" and asset.kind == "image"
        # A person needs a line to say, and says the first one that is left.
        scene = next((s for s in scenes if s in free and s.narration), free[0]) if person else free[0]
        free.remove(scene)
        scene.asset_id = asset.id
        scene.graphic = None
        speaks = person and bool(scene.narration)
        scene.visual = "presenter" if speaks else "asset"


def _own_choice(line: str, place: int, count: int, before: list[Scene], means: Means, topic: str) -> Scene:
    """OpenFlow's own picture for a line that no model planned."""
    kinds = [s.graphic.kind if s.graphic else "" for s in before]
    heading, graphic = direct.graphic_for(line, place, count, kinds)
    scene = Scene(narration=line, heading=heading, prompt=line, visual="graphic", graphic=graphic)
    plain = graphic.kind in ("object", "quote") and all(s.visual == "graphic" for s in before[-2:])
    if means.clips and graphic.kind in ("object", "quote"):
        scene.visual = "generate"
    elif means.stock and plain and place:
        scene.visual, scene.search = "stock", stock_words(line, topic)
    return scene


def stock_words(line: str, topic: str) -> str:
    """Search words when nobody chose any: things in the line that can be seen, or else the topic."""
    found = [word for word in symbols.content(line) if symbols.named(word)]
    return " ".join(found[:2] if len(found) >= 2 else [*found, *symbols.content(topic)][:2])


def read_scenes(
    answer: str, project: Project, lines: list[str], improve: bool, means: Means = NOTHING_ELSE
) -> tuple[list[Scene], list[str], str]:
    """Turn the model's plan into scenes, remarks and a mood. OpenFlow plans the lines it skipped."""
    plan = read_json(answer)
    labels = _labels(project.assets)
    chosen: dict[int, dict] = {}
    for item in plan.get("scenes") or []:
        if isinstance(item, dict) and str(item.get("n", "")).isdigit():
            chosen.setdefault(int(item["n"]), item)
    if not any(n in chosen for n in range(1, len(lines) + 1)):
        raise UnreadableAnswer("The model planned no scenes")
    script = "\n".join(lines)
    extra: dict[int, list[Scene]] = {}
    added = [item for item in plan.get("extra") or [] if isinstance(item, dict)][:MAX_ADDED]
    for item in added:
        after = item.get("after")
        after = after if isinstance(after, int) and 0 <= after <= len(lines) else len(lines)
        narration = _text(item.get("narration"), SCENE_CHARACTERS)
        # An added line may not bring a figure that the script does not have.
        if direct.spoken(narration) - direct.spoken(script):
            continue
        if not narration and not _text(item.get("heading"), 90):
            continue
        # A silent scene behind the last words only makes sense as the closing scene.
        if not narration and after == len(lines) and lines and _text(item.get("show"), 20) != "closing":
            continue
        scene = _scene(item, narration, labels, means, script, added=True)
        if scene:
            extra.setdefault(after, []).append(scene)
    scenes = list(extra.get(0, []))
    for n, line in enumerate(lines, 1):
        item = chosen.get(n, {})
        better = _text(item.get("narration"), SCENE_CHARACTERS) if improve else ""
        scene = _scene(item, better or line, labels, means, script)
        # The same kind three times in a row looks like a slide show.
        same = scene and scene.graphic and len(scenes) > 1 and all(
            s.graphic and s.graphic.kind == scene.graphic.kind for s in scenes[-2:])
        if scene is None or same:
            scene = _own_choice(better or line, n - 1, len(lines), scenes, means, project.brief.topic)
        scenes.append(scene)
        scenes += extra.get(n, [])
    _use_all_files(scenes, project.assets)
    review = [_text(r, 300) for r in plan.get("review") or [] if isinstance(r, str) and r.strip()]
    mood = _text(plan.get("mood"), 20).lower()
    return scenes, review[:5], mood if mood in direct.MOODS else ""


def simple_scenes(project: Project, lines: list[str], means: Means = NOTHING_ELSE) -> list[Scene]:
    """A plan without a language model: graphics that fit each line, and the owner's files."""
    scenes: list[Scene] = []
    for place, line in enumerate(lines):
        scenes.append(_own_choice(line, place, len(lines), scenes, means, project.brief.topic))
    _use_all_files(scenes, project.assets)
    if any(asset.role == "logo" for asset in project.assets):
        scenes.append(Scene(
            heading=short(project.brief.topic, 8), visual="graphic", graphic=Graphic(kind="closing"),
            added=True,
        ))
    return scenes
