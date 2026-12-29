"""Chooses a graphic for a line, and turns a scene into the data that the page draws.

Rules do this without a language model. A model may choose instead, and its choice is checked
here: a chart or a big number only shows figures that are spoken in the script.
"""

import colorsys
import re

from computeflow.video import symbols
from computeflow.video.projects import Graphic, Item, Kind, Scene
from computeflow.video.voice import Word

MOODS = ("upbeat", "calm", "inspiring", "serious", "energetic")
# First words that belong to a sentence but not to a heading.
_OPENERS = re.compile(
    r"^(?:and|but|so|then|now|because|also|next|first|second|third|finally|however|that means|"
    r"in fact|remember|just)\b[,:]?\s+", re.IGNORECASE)
_UNFINISHED = re.compile(
    r"an?|the|of|to|in|on|for|and|or|with|your|his|her|its|their|our|my|is|are|at|by|from|as|that|within|about|than|only|instead|"
    r"every|per|more|into|this|these|no|not|can|will", re.IGNORECASE)
_JOINT = re.compile(r"to|with|for|in|of|over|from|at|by|on|into|within", re.IGNORECASE)
_NUMBERS = {
    word: str(n) for n, word in enumerate(
        re.findall(r"\w+", "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
         "fifteen sixteen seventeen eighteen nineteen twenty"))
} | {word: str(n * 10) for n, word in enumerate(
    re.findall(r"\w+", "thirty forty fifty sixty seventy eighty ninety"), 3)} | {"hundred": "100", "half": "50"}
_FIGURE = re.compile(
    r"(?P<before>[$€£¥₹৳]\s?)?(?P<number>\d[\d,]*(?:\.\d+)?)"
    r"(?P<after>\s?(?:%|percent\b|per cent\b|million\b|billion\b|trillion\b|thousand\b|times\b|"
    r"x\b|k\b|kg\b|km\b|mg\b|g\b|ml\b|hours?\b|minutes?\b|seconds?\b|days?\b|weeks?\b|months?\b|"
    r"years?\b|degrees?\b|°C|°F|dollars?\b|euros?\b))?", re.IGNORECASE)
_ORDER = re.compile(r"\b(first|then|next|after that|finally|lastly)\b", re.IGNORECASE)
_LEAD = re.compile(r"^(?:and|or|then|next|finally|lastly|first|after that)\b[,:]?\s+", re.IGNORECASE)


# --- figures ------------------------------------------------------------------------------


def figure(text: str) -> tuple[str, str, str] | None:
    """"$1,250" -> ("$", "1,250", ""), and "64 percent" -> ("", "64", "%")."""
    found = _FIGURE.search(text)
    if not found:
        return None
    after = (found["after"] or "").strip()
    if after.lower() in ("percent", "per cent"):
        after = "%"
    before = (found["before"] or "").strip()
    if after.lower() in ("dollar", "dollars") and not before:
        before, after = "$", ""
    if after.lower() in ("euro", "euros") and not before:
        before, after = "€", ""
    glued = after in ("%", "x", "k", "°C", "°F") or not after
    return before, found["number"].rstrip(","), after if glued else f" {after}"


def spoken(text: str) -> set[str]:
    """Every number of a text, in digits."""
    found = {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    return found | {_NUMBERS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in _NUMBERS}


def _true(value: str, known: set[str]) -> bool:
    parts = figure(value)
    return parts is not None and parts[1].replace(",", "") in known


# --- choosing without a model ---------------------------------------------------------------


def headline(text: str, limit: int = 7) -> str:
    """The start of a sentence as a heading, cut where a thought ends."""
    text = text.strip().strip("\"“”")
    text = _OPENERS.sub("", text)
    first = re.split(r"(?<=[.!?…।。！？])\s+", text)[0]
    parts = first.split()
    if len(parts) > limit:
        parts = parts[:limit]
        for cut in (r",?\s(?:because|which|that|when|while|so|but|if|until|before|after)\s", r"[,;:—–]\s"):
            if 2 <= len(head := re.split(cut, first)[0].split()) <= limit:
                parts = head
                break
        else:
            # "These small habits add up to real" ends better before its last "to".
            joints = [n for n, word in enumerate(parts) if n >= 3 and _JOINT.fullmatch(word)]
            parts = parts[: joints[-1]] if joints else parts
        while len(parts) > 2 and _UNFINISHED.fullmatch(parts[-1].strip(",")):
            parts.pop()
    title = " ".join(parts).rstrip(",;:.。।—–- ")
    return (title[:1].upper() + title[1:])[:90]


def _rows(line: str) -> list[str]:
    """The parts of "fresh beans, clean water and the right grind", or nothing."""
    first = re.split(r"(?<=[.!?])\s+", line.strip())[0].rstrip(".!?")
    if ":" in first:
        first = first.split(":", 1)[1]
    parts = [p for p in re.split(r",\s*(?:and|or)?\s+|\s+(?:and|or)\s+|;\s*", first) if p.strip()]
    if len(parts) < 3 or first.count(",") < 1 and ";" not in first:
        return []
    # "You need fresh beans" names the first thing after its verb.
    parts[0] = re.sub(r"^(?:you|we|they|it|i|there)\s+(?:can |will |should |just )?\w+\s+", "", parts[0],
                      flags=re.IGNORECASE)
    parts = [_LEAD.sub("", p.strip()) for p in parts]
    return parts if 3 <= len(parts) <= 5 and all(1 <= len(p.split()) <= 7 for p in parts) else []


def _sides(line: str) -> tuple[list[str], int | None]:
    sentence = line.strip().rstrip(".!?")
    for pattern, better in (
        (r"^(?P<b>.+?)\s+instead of\s+(?P<a>.+)$", 1), (r"^not\s+(?P<a>.+?),?\s+but\s+(?P<b>.+)$", 1),
        (r"^(?P<a>.+?),\s+but\s+(?P<b>.+)$", None), (r"^(?P<a>.+?)\s+(?:versus|vs\.?)\s+(?P<b>.+)$", None),
        (r"^(?P<a>.+?),\s+while\s+(?P<b>.+)$", None),
    ):
        if found := re.match(pattern, sentence, re.IGNORECASE):
            sides = [found["a"].strip(), found["b"].strip()]
            if all(1 <= len(side.split()) <= 8 and len(side) < 60 for side in sides):
                return [side[:1].upper() + side[1:] for side in sides], better
    return [], None


def graphic_for(line: str, place: int, count: int, before: list[Kind] | None = None) -> tuple[str, Graphic]:
    """A heading and a graphic for one line. `before` keeps neighbours from looking alike."""
    before = before or []
    title = headline(line)
    icon = symbols.find(line) or ""
    if place == 0:
        return (title if len(line.split()) > 9 else line.strip().rstrip(".")[:90]), Graphic(
            kind="title", icon=icon)
    if place == count - 1:
        return title, Graphic(kind="closing", icon=icon)
    if rows := _rows(line):
        kind = "steps" if len(_ORDER.findall(line)) >= 2 else "points"
        lead = line.split(":", 1)[0] if ":" in line else ""
        items = [Item(text=(row[:1].upper() + row[1:])[:80]) for row in rows]
        return headline(lead) if lead else "", Graphic(kind=kind, items=items)
    parts = figure(line)
    if parts and (parts[0] or parts[2] or len(parts[1].replace(",", "")) not in (1, 4)):
        found = _FIGURE.search(line)
        rest = line[found.end():]
        # "64 percent of adults drink coffee" already has its label behind the number.
        behind = len(line[: found.start()].split()) <= 2 and len(rest.split()) >= 3
        return headline(rest if behind else line, 14), Graphic(kind="number", value="".join(parts)[:20], icon=icon)
    sides, better = _sides(line)
    if sides:
        items = [Item(text=side[:80]) for side in sides]
        return "", Graphic(kind="compare", items=items, better=better)
    if line.strip().endswith("?") and len(line.split()) <= 12:
        return line.strip()[:90], Graphic(kind="title", icon=icon)
    if icon and before[-2:] != ["object", "object"]:
        # A short sentence stands there in full, and then needs no captions.
        whole = len(line.split()) <= 12 and len(line) <= 90
        return line.strip().rstrip(".") if whole else title, Graphic(kind="object", icon=icon)
    if len(line.split()) <= 26 and before[-1:] != ["quote"]:
        return "", Graphic(kind="quote")
    return title, Graphic(kind="object" if icon else "title", icon=icon)


def unsaid(text: str, script: str, rows: int = 0) -> bool:
    """Whether a text shows a number that the script does not say. "3 tips" may count the rows."""
    return bool(spoken(text) - spoken(script) - {str(rows), "1"})


def checked(graphic: Graphic, heading: str, script: str, line: str = "") -> Graphic | None:
    """A model's choice, repaired where possible, or None when it cannot be shown."""
    known = spoken(script)
    items = [item for item in graphic.items if item.text.strip() and not unsaid(item.text, script)]
    kind = graphic.kind
    if kind == "number":
        return graphic.model_copy(update={"items": []}) if _true(graphic.value, spoken(line) if line else known) else None
    if kind == "bars":
        items = [item for item in items if _true(item.value, known)]
        if len(items) < 2:
            return None
    elif kind in ("points", "steps"):
        if len(items) < 2:
            return None
    elif kind == "compare":
        if len(items) < 2:
            return None
        items = items[:2]
    elif kind in ("title", "object", "closing") and not heading:
        return None
    else:
        items = []
    return graphic.model_copy(update={"items": items, "value": ""})


# --- what the page draws --------------------------------------------------------------------


def colors(accent: tuple[int, int, int]) -> dict[str, str]:
    hue, light, full = colorsys.rgb_to_hls(*(c / 255 for c in accent))

    def shade(lightness: float, move: float = 0.0, strength: float = full):
        return colorsys.hls_to_rgb((hue + move) % 1, min(1, max(0, lightness)), strength)

    def glow(color) -> float:
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in color]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    def text(color) -> str:
        return "#" + "".join(f"{round(c * 255):02x}" for c in color)

    # Contrast as WCAG counts it: at least 5 on the dark background, and 3.4 on the light one.
    lighter, darker = light, light
    while (glow(shade(lighter)) + 0.05) / 0.055 < 5 and lighter < 0.95:
        lighter += 0.02
    while 0.95 / (glow(shade(darker)) + 0.05) < 3.4 and darker > 0.05:
        darker -= 0.02
    warm = hue < 0.2 or hue > 0.95
    return {
        "accent": text(shade(light)), "bright": text(shade(lighter)), "deep": text(shade(darker)),
        "on": "#14161d" if 1.05 / (glow(shade(light)) + 0.05) < 3 else "#ffffff",
        # A neighbouring hue for gradients.
        "turn": text(shade(min(0.62, max(0.45, light)), -0.08 if warm else 0.1, max(full, 0.5 if full > 0.1 else 0))),
    }


def _symbol(wanted: str, text: str, used: set[str], seen: set[str] | None = None) -> str:
    """The symbol that a scene names, by its ID or by a word, or the best one for its text."""
    found = wanted if symbols.exists(wanted) else None
    if found is None and wanted:
        found = symbols.find(wanted, exact=True, used=used)
    elif found and seen and found in seen:
        # OpenFlow chose this one itself for an earlier scene too, so another one may fit.
        found = symbols.find(text, used=used | seen) or found
    found = found or symbols.find(text, used=used | (seen or set())) or symbols.find(text, used=used) or ""
    used.add(found)
    if seen is not None:
        seen.add(found)
    return found


def cues(items: list[str], words: list[Word], seconds: float) -> list[float]:
    """When each row appears: as its words are spoken, or evenly when they are not."""
    count = len(items)
    last = max(0.6, seconds - 1.0)
    even = [0.45 + n * min(0.9, (last - 0.45) / max(1, count)) for n in range(count)]
    if not words:
        return even
    said = [(symbols.tokens(w), start) for w, start, _ in words]
    times: list[float | None] = []
    begin = 0
    for text in items:
        wanted = set(symbols.content(text)) or set(symbols.tokens(text))
        place = next(
            (n for n in range(begin, len(said)) if wanted & set(said[n][0])), None
        )
        times.append(None if place is None else said[place][1])
        begin = begin if place is None else place + 1
    if sum(t is not None for t in times) * 2 < count:
        return even
    # Fill the gaps, keep the order, and leave time to read the last one.
    result: list[float] = []
    for n, time in enumerate(times):
        least = result[-1] + 0.35 if result else 0.3
        result.append(min(max(least, (time - 0.12) if time is not None else least + 0.3),
                          max(least, last)) if n or time is not None else 0.4)
    return result


def draw(
    scene: Scene, graphic: Graphic, words: list[Word], seconds: float, seen: set[str] | None = None
) -> dict:
    """The part of the page's data that depends on the kind of graphic.

    `seen` collects the main symbols of a video, so that its scenes do not repeat one.
    """
    text = f"{scene.heading} {scene.narration}".strip()
    used: set[str] = set()
    kind, title = graphic.kind, scene.heading
    data: dict = {"kind": kind, "title": title}
    if kind == "quote":
        return {**data, "title": scene.narration or title}
    if kind in ("title", "object", "closing"):
        data["title"] = title or headline(scene.narration)
    # The heading names the subject of an illustrated object. Elsewhere the whole line does.
    icon = _symbol(graphic.icon, text if kind == "object" else scene.narration or title, used, seen)
    if icon:
        data["icon"] = symbols.drawing(icon)
    elif kind in ("object", "closing"):
        data["icon"] = symbols.drawing("object:" + symbols.FALLBACK)
    if kind == "object":
        extras = []
        for word in symbols.content(text):
            if len(extras) == 3:
                break
            found = symbols.named(word)
            if found and found not in used:
                used.add(found)
                extras.append(symbols.drawing(found))
        data["extras"] = extras
    if kind == "number":
        before, number, after = figure(graphic.value) or ("", "0", "")
        at = next((a for w, a, _ in words if number.split(".")[0] in w), None)
        data |= {"value": number, "prefix": before, "suffix": after,
                 "items": [{"at": round(min(0.5 if at is None else max(0.3, at - 0.1), 1.0, seconds * 0.5), 3)}]}
        amount = float(number.replace(",", ""))
        if after == "%" and 0 < amount <= 100:
            data["share"] = amount / 100
    if kind in ("points", "steps", "bars", "compare"):
        at = cues([item.text for item in graphic.items], words, seconds)
        rows = []
        for n, (item, time) in enumerate(zip(graphic.items, at, strict=True)):
            row: dict = {"text": item.text, "at": round(time, 3)}
            if kind == "bars":
                before, number, after = figure(item.value) or ("", "0", "")
                row |= {"value": float(number.replace(",", "")), "shown": number, "prefix": before,
                        "suffix": after}
            else:
                plain = "icon:check-circle" if kind != "compare" or graphic.better == n else "icon:x-circle"
                if kind == "compare" and graphic.better is None:
                    plain = ""  # nobody wins, so there is nothing to tick
                if found := _symbol(item.icon, item.text, used) or plain:
                    row["icon"] = symbols.drawing(found)
            rows.append(row)
        data["items"] = rows
        if graphic.better is not None:
            data["better"] = graphic.better
    return data


def events(data: dict) -> list[tuple[str, float, float]]:
    """Sounds that belong to a scene: (effect, seconds into the scene, strength)."""
    kind, items = data["kind"], data.get("items", [])
    if kind == "title":
        return [("impact" if data["index"] == 0 else "swipe", 0.08, 0.8 if data["index"] == 0 else 0.5)]
    if kind in ("points", "steps", "compare"):
        return [(f"pop-{n % 3 + 1}", item["at"] + 0.03, 0.8) for n, item in enumerate(items)]
    if kind == "bars":
        return [(f"pop-{n % 3 + 1}", item["at"], 0.6) for n, item in enumerate(items)] + [
            ("ding", items[-1]["at"] + 0.8, 0.35)]
    if kind == "number":
        at = items[0]["at"]
        return [("riser", max(0.0, at - 0.35), 0.35), ("ding", at + 1.05, 0.5)]
    if kind == "object":
        return [("pop-1", 0.1, 0.8)] + [
            ("tick", 0.42 + n * 0.14, 0.4) for n in range(len(data.get("extras", [])))]
    if kind == "closing":
        return [("sparkle", 0.25, 0.6)]
    if kind == "media" and data.get("title"):
        return [("swipe", 0.2, 0.4)]
    return []


def mood_for(tone: str, topic: str) -> str:
    text = f"{tone} {topic}".lower()
    for mood, words in (
        ("serious", "serious dramatic dark warning crime war danger mystery scam death crisis history"),
        ("calm", "calm relax sleep gentle soft meditat slow peace warm cozy"),
        ("inspiring", "inspir motivat hope emotional success dream uplift proud story"),
        ("energetic", "energetic fast exciting bold sport tech startup ai launch gaming"),
    ):
        # Short words count only as whole words: "war" is not the start of "warm".
        if any(re.search(rf"\b{word}" + r"\b" * (len(word) < 5), text) for word in words.split()):
            return mood
    return "upbeat"
