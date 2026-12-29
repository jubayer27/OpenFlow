"""Finds a picture for a word: 847 illustrated objects and 1,434 line icons.

Objects are Microsoft's Fluent Emoji and icons are Phosphor, both under the MIT licence. They are
part of OpenFlow, so nothing is downloaded. scripts/build_video_graphics.py makes the files.
"""

import gzip
import json
import math
import re
from functools import lru_cache
from pathlib import Path

STAGE = Path(__file__).parent / "stage"
# Words that say nothing about a picture, or that mean something else in most sentences.
_EMPTY = frozenset(re.findall(r"\w+", """
a about above actually after again all almost alone along already also always am among an and another
any anything are around as ask at away back be became because become been before began begin behind
being below best better between big both bring but by call came can case change choose close come could
day days did different do does doing done down each easy either else end enough even ever every
everything fact far feel few find first follow for form from full gave get gets getting give goes going
good got great had half hand hard has have he help her here high him his hold how however i idea if
important in into is it its itself just keep kind know last late later learn least leave left less let
like line little live long look lot made main make makes making many matter may me mean means might
mind minute more most much must my name near need needs never new next no not nothing now number of off
often old on once one only open or order other our out over own part people place plain point possible
problem put quite reason really right run said same save say second see seem sees set several shall she
should show side simple simply since small so some something soon start state step still stop such sure
take takes tell than that the their them then there these they thing things think this those though
three through thumb time times to today together too try turn two under until up upon us use used using
usually very want was watch way ways we well went were what when where whether which while who whole
why will with within without wonder word work would wrong year years yes yet you your zero three four
five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty seventy eighty ninety
check stick choice brand strict board function properly expensive generic
fresh clean closed wait bad real true false full empty new cheap taste own quick fast
hundred thousand million billion percent
"""))
# Everyday words of scripts that the two libraries do not use themselves.
_ALSO = {
    "ai": "robot", "algorithm": "gear", "anger": "angry", "app": "phone", "audience": "megaphone",
    "bean": "beans", "bee": "honeybee", "bill": "receipt", "blood": "drop", "body": "heart", "boss": "briefcase",
    "budget": "money", "business": "briefcase", "caffeine": "coffee", "cash": "money",
    "child": "teddy", "city": "cityscape", "climate": "thermometer", "code": "laptop",
    "company": "office", "computer": "laptop", "cost": "money", "country": "globe", "customer": "cart",
    "danger": "warning", "deadline": "calendar", "debt": "receipt", "dollar": "money",
    "dancing": "mirror ball", "earth": "globe", "email": "envelope", "energy": "voltage", "exercise": "running",
    "expensive": "money", "family": "house", "fast": "rocket", "fear": "scream", "finance": "money",
    "focus": "bullseye", "goal": "bullseye", "grow": "seedling", "growth": "seedling",
    "habit": "calendar", "health": "stethoscope", "history": "scroll", "home": "house",
    "idea": "bulb", "income": "money", "internet": "globe", "invest": "increasing", "job": "briefcase",
    "kid": "teddy", "launch": "rocket", "law": "scale", "luck": "clover", "market": "chart",
    "marketing": "megaphone", "meal": "plate", "medicine": "pill", "meeting": "calendar",
    "memory": "brain", "message": "speech", "morning": "sunrise", "mountains": "mountain",
    "night": "moon", "ocean": "wave", "online": "laptop", "paper": "page", "party": "confetti",
    "password": "key", "photo": "camera", "planet": "globe", "poison": "skull", "power": "voltage",
    "price": "label", "profit": "money", "question": "thinking", "rain": "umbrella", "rich": "money",
    "risk": "warning", "road": "motorway", "safe": "shield", "safety": "shield", "sale": "label",
    "savings": "money", "school": "backpack", "science": "microscope", "sea": "wave",
    "secret": "locked", "security": "shield", "sleep": "sleeping", "smart": "bulb", "light": "bulb",
    "snow": "snowflake", "social": "phone", "software": "laptop", "speed": "rocket",
    "sport": "medal", "store": "shopping", "stress": "tired", "strong": "biceps", "student": "backpack",
    "study": "books", "success": "trophy", "summer": "sun", "team": "handshake", "tired": "sleeping",
    "travel": "airplane", "trust": "handshake", "university": "graduation", "video": "clapper",
    "war": "bomb", "water": "droplet", "wealth": "money", "website": "laptop", "weight": "scale",
    "time": "stopwatch", "hour": "stopwatch", "minute": "stopwatch", "rate": "percent", "score": "gauge",
    "screen": "desktop", "bedroom": "bed", "pillow": "bed", "hive": "honeybee", "nectar": "honey",
    "pollen": "blossom", "vitamin": "pill", "loan": "bank", "interest": "percent", "car": "automobile",
    "phone": "mobile", "alarm": "alarm clock", "temperature": "thermometer", "food": "hamburger",
    "glass": "tumbler", "friend": "handshake", "doctor": "stethoscope", "muscle": "biceps",
    "coffee": "beverage", "lock": "locked", "money": "money bag", "heart": "red heart",
    "garden": "potted plant", "grocery": "shopping cart", "groceries": "shopping cart", "fridge": "ice", "plant": "potted plant", "seed": "seedling", "sprout": "seedling", "wildflower": "blossom",
    "tree": "deciduous tree", "clock": "alarm clock", "dark": "moon", "ship": "rocket", "electricity": "voltage", "sugar": "candy",
    "win": "trophy", "winner": "trophy", "winter": "snowflake", "world": "globe", "write": "memo",
}
FALLBACK = "sparkles"


def stem(word: str) -> str:
    for end, put in (("ies", "y"), ("ches", "ch"), ("shes", "sh"), ("sses", "ss"), ("xes", "x"), ("s", "")):
        if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
            return word[: -len(end)] + put
    return word


def content(text: str) -> list[str]:
    """The words of a text that say what it is about."""
    return [w for w in tokens(text) if len(w) > 1 and w not in _EMPTY]


def tokens(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("’", "").replace("'", ""))]


@lru_cache(maxsize=1)
def _icons() -> dict:
    return json.loads(gzip.decompress((STAGE / "icons.json.gz").read_bytes()))


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, list[tuple[str, float]]], dict[str, frozenset[str]]]:
    """Token -> symbols that carry it, with a weight; and the name of every symbol as tokens."""
    objects = json.loads((STAGE / "objects.json").read_text())
    names = {f"object:{slug}": tokens(about["name"]) for slug, about in objects.items()}
    tags = {f"object:{slug}": about["tags"] for slug, about in objects.items()}
    icons = _icons()
    names |= {f"icon:{name}": tokens(name.replace("-", " ")) for name in icons}
    tags |= {f"icon:{name}": about["tags"] for name, about in icons.items()}
    found: dict[str, dict[str, float]] = {}
    for symbol, name in names.items():
        for token in name:
            # "bee" says more about "honeybee" than "face" about "cat face".
            found.setdefault(token, {})[symbol] = 3.0 / math.sqrt(len(name))
        for tag in tags[symbol]:
            parts = tokens(tag)
            for token in parts:
                weight = 1.7 / len(parts)
                known = found.setdefault(token, {})
                known[symbol] = max(known.get(symbol, 0), weight)
    return (
        {token: list(weights.items()) for token, weights in found.items()},
        {symbol: frozenset(name) for symbol, name in names.items()},
    )


def find(text: str, *, exact: bool = False, used: frozenset[str] | set[str] = frozenset()) -> str | None:
    """The best symbol for a few words, or None when nothing fits well.

    `exact` is for a word that was chosen as a picture, where every word counts. In a sentence,
    common words are skipped, because "back" rarely means an arrow.
    """
    index, names = _index()
    words = tokens(text)
    wanted = [w for w in words if len(w) > 1] if exact else content(text)
    scores: dict[str, float] = {}
    for place, word in enumerate(wanted):
        # In "electric car" the last word is the thing. In a sentence, the first words matter more.
        early = 0.6 + 0.4 * (place + 1) / len(wanted) if exact or len(words) <= 4 else 1 - 0.25 * place / len(wanted)
        meant = _ALSO.get(word)
        for token, share in [(word, 0.8 if meant else 1.0)] + [(t, 1.1) for t in (meant or "").split()]:
            known = index.get(token, ())
            rare = 1.0 / (1.0 + math.log1p(len(known)) * 0.18)
            for symbol, weight in known:
                scores[symbol] = scores.get(symbol, 0) + weight * share * rare * early
    if not scores:
        return None
    asked = set(wanted)

    def rank(symbol: str) -> tuple:
        score = scores[symbol] * (1.6 if symbol.startswith("object:") else 1.0)
        # Words of the name that nobody asked for make it a different thing: "hot dog" for "dog".
        score -= 0.35 * len(names[symbol] - asked)
        return (score - (2.0 if symbol in used else 0.0), symbol)

    best = max(scores, key=rank)
    return best if rank(best)[0] >= (0.35 if exact else 0.75) else None


def named(word: str) -> str | None:
    """A symbol that is called exactly like this word, such as "beans"."""
    return next((f"{kind}:{name}" for name in (word, word + "s") for kind in ("object", "icon")
                 if f"{kind}:{name}" in _index()[1]), None)


def exists(symbol: str) -> bool:
    return symbol in _index()[1]


def drawing(symbol: str) -> dict:
    """What the page needs to show a symbol."""
    kind, _, name = symbol.partition(":")
    if kind == "object":
        return {"object": (STAGE / "objects" / f"{name}.webp").as_uri()}
    return {"shapes": [[shape[0], len(shape) > 1] for shape in _icons()[name]["shapes"]]}
