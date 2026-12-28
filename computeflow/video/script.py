"""Prompts for the script and the scene plan, and strict reading of what a model answers.

The scene plan is built around numbered lines that OpenFlow cuts itself. The model chooses
pictures and may add scenes, so a small local model cannot lose or change the owner's words.
"""

import hashlib
import json
import re

from computeflow.video.projects import MAX_SCENES, Asset, Brief, Project, Scene

# Spoken English runs at about 150 words a minute.
WORDS_PER_SECOND = 2.5
WORDS_PER_SCENE = 20
MAX_ADDED = 3
SCENE_CHARACTERS = 600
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


def scenes_prompt(project: Project, lines: list[str], notes: str, improve: bool) -> str:
    labels = _labels(project.assets)
    files = [
        f"- {label}: {asset.kind}, {asset.role}, file name {asset.name}"
        + (f", owner's note: {asset.note}" if asset.note else "")
        for label, asset in labels.items()
    ] or ["- none"]
    rules = [
        "You are the video editor. Review the script and plan one picture for every numbered line.",
        (f"Topic: {project.brief.topic}. Audience: {project.brief.audience or 'general viewers'}. "
        f"Language of headings: {project.brief.language}. Format: {project.brief.format}."),
        "For each line choose a visual:",
        '- "asset": show one of the owner\'s files. Give its label in "asset".',
        '- "presenter": the owner speaks to the camera. Give the label of a person file.',
        ('- "generate": a new film clip made by a video model. When the owner\'s product or person must '
        'be in it, give that picture\'s label in "asset".'),
        '- "card": a full-screen text card. Use it for a key number, a question or the closing.',
        "Use every file from the owner at least once, where it fits the words.",
        ('For "generate", "asset" and "presenter" write "prompt" in English, 25 to 60 words: subject, '
        "one clear action, place, light, and one slow camera move. Describe only what is visible. "
        "Never ask for text, letters, logos, brands or named real people in the picture."),
        ('"heading" is a caption of at most 6 words, or "" when the line needs none. Every card '
        "needs one."),
        (f'"extra" may add up to {MAX_ADDED} scenes that make the video better, such as a visual hook '
        "before the first line (after 0), a transition shot, or a closing card. Their narration may "
        "be empty or one short sentence, and must not add new facts."),
        ('"review" lists up to 5 short, concrete remarks about the script: a weak opening, a claim '
        "to check, a missing step, or what you added and why."),
    ]
    if improve:
        rules.append(
            'You may improve the wording of a line: put the new text in "narration". Keep its meaning '
            "and facts. Leave it out when the line is already good."
        )
    if notes.strip():
        rules.append(f"The owner asks for this change: {notes.strip()}")
    rules.append(
        'Answer only with JSON: {"review": ["..."], "scenes": [{"n": 1, "visual": "generate", '
        '"asset": "", "heading": "", "prompt": "..."}], "extra": [{"after": 0, "narration": "", '
        '"visual": "generate", "asset": "", "heading": "", "prompt": "..."}]}'
    )
    return "\n".join(
        [*rules, "", "Owner's files:", *files, "", "Script lines:"]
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


def _scene(item: dict, narration: str, labels: dict[str, Asset], *, added: bool = False) -> Scene:
    visual = item.get("visual")
    label = item.get("asset")
    asset = labels.get(label.strip().upper()) if isinstance(label, str) else None
    if visual not in ("generate", "asset", "presenter", "card"):
        visual = "asset" if asset else "generate"
    if visual in ("asset", "presenter") and asset is None:
        visual = "generate"
    if visual == "presenter" and (asset.kind != "image" or asset.role != "person"):
        visual = "asset"
    heading = _text(item.get("heading"), 90)
    prompt = _text(item.get("prompt"), 1200)
    # A new clip can be told to look like one of the owner's pictures.
    like = visual == "generate" and asset is not None and asset.kind == "image"
    if like and asset.role == "logo":
        like = False  # models garble letters, so a logo is only ever placed on top
    if visual == "card" and not heading:
        heading = short(narration)
    return Scene(
        narration=narration,
        heading=heading,
        visual=visual,
        asset_id=asset.id if asset and (like or visual in ("asset", "presenter")) else None,
        prompt=prompt or narration,
        added=added,
    )


def short(text: str, limit: int = 7) -> str:
    parts = text.split()
    return (" ".join(parts[:limit]).rstrip(",;:.") + ("…" if len(parts) > limit else ""))[:90]


def _use_all_files(scenes: list[Scene], assets: list[Asset]) -> None:
    """Every picture and clip the owner added must appear, whatever the model chose."""
    used = {scene.asset_id for scene in scenes if scene.visual != "generate"}
    waiting = [
        a for a in assets if a.kind != "audio" and a.role != "logo" and a.id not in used
    ]
    # The owner's face opens the video; other files replace generated scenes from the front.
    waiting.sort(key=lambda a: a.role != "person")
    free = [s for s in scenes if s.visual == "generate"]
    free.sort(key=lambda s: s.asset_id is not None)
    free += [s for s in scenes if s.asset_id is None and s.visual == "card" and s.narration]
    for asset in waiting[: len(free)]:
        person = asset.role == "person" and asset.kind == "image"
        # A person needs a line to say.
        scene = next((s for s in free if s.narration), free[0]) if person else free[0]
        free.remove(scene)
        scene.asset_id = asset.id
        speaks = person and bool(scene.narration)
        scene.visual = "presenter" if speaks else "asset"


def read_scenes(answer: str, project: Project, lines: list[str], improve: bool):
    """Turn the model's plan into scenes. Lines it skipped get a generated picture."""
    plan = read_json(answer)
    labels = _labels(project.assets)
    chosen: dict[int, dict] = {}
    for item in plan.get("scenes") or []:
        if isinstance(item, dict) and str(item.get("n", "")).isdigit():
            chosen.setdefault(int(item["n"]), item)
    if not any(n in chosen for n in range(1, len(lines) + 1)):
        raise UnreadableAnswer("The model planned no scenes")
    extra: dict[int, list[Scene]] = {}
    added = [item for item in plan.get("extra") or [] if isinstance(item, dict)][:MAX_ADDED]
    for item in added:
        after = item.get("after")
        after = after if isinstance(after, int) and 0 <= after <= len(lines) else len(lines)
        narration = _text(item.get("narration"), SCENE_CHARACTERS)
        if not narration and not _text(item.get("prompt"), 1200) and not item.get("heading"):
            continue
        extra.setdefault(after, []).append(_scene(item, narration, labels, added=True))
    scenes = list(extra.get(0, []))
    for n, line in enumerate(lines, 1):
        item = chosen.get(n, {})
        better = _text(item.get("narration"), SCENE_CHARACTERS) if improve else ""
        scenes.append(_scene(item, better or line, labels))
        scenes += extra.get(n, [])
    _use_all_files(scenes, project.assets)
    review = [_text(r, 300) for r in plan.get("review") or [] if isinstance(r, str) and r.strip()]
    return scenes, review[:5]


def simple_scenes(project: Project, lines: list[str]) -> list[Scene]:
    """A plan without a language model: the owner's files first, generated pictures for the rest."""
    scenes = [Scene(narration=line, prompt=line) for line in lines]
    _use_all_files(scenes, project.assets)
    if any(asset.role == "logo" for asset in project.assets):
        scenes.append(
            Scene(heading=short(project.brief.topic, 8), visual="card", added=True, prompt="")
        )
    return scenes
