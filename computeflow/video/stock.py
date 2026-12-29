"""Free photos and films that fit a line, with the credit that each licence asks for.

Openverse needs no account and finds pictures under open licences; only public domain, CC0 and
CC BY are used, because those allow cropping and commercial use. With the owner's own free key,
Pexels comes first and also has films. Only the search words leave this computer.
"""

import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from computeflow.video import media, symbols
from computeflow.video.engine import Cancelled
from computeflow.video.script import fingerprint

OPENVERSE = "https://api.openverse.org/v1/images/"
PEXELS = "https://api.pexels.com/v1/"
# Openverse asks automated clients to say what they are.
AGENT = "OpenFlow-Videos/1.0"
LICENSES = {"cc0": "CC0", "pdm": "Public domain", "by": "CC BY"}
MOST_BYTES = 120_000_000
SHAPES = {"portrait": "tall", "landscape": "wide", "square": "square"}


class StockError(RuntimeError):
    """A library did not answer. The message is safe to show."""


@dataclass(frozen=True)
class Found:
    kind: str  # "image" or "video"
    url: str
    page: str  # where people can see it and its licence
    title: str
    author: str
    license: str
    library: str
    seconds: float = 0.0

    @property
    def credit(self) -> str:
        """One line for the description of the video."""
        by = f" by {self.author}" if self.author else ""
        return f"{self.title or 'Photo'}{by}, {self.license}, {self.page}"

    @property
    def on_picture(self) -> str:
        """CC BY asks for the name wherever the picture is seen."""
        return f"{self.author or self.title} / {self.license}" if self.license.startswith("CC BY") else ""


def _clean(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _fits(query: str, *texts: str) -> bool:
    """The thing itself has to be in the title or the tags: the last word, and half of all words."""
    wanted = symbols.content(query) or symbols.tokens(query)
    known = {token for text in texts for token in symbols.tokens(text)}
    hits = [word for word in wanted if word in known]
    return bool(wanted) and wanted[-1] in known and len(hits) * 2 >= len(wanted)


class Library:
    def __init__(self, pexels_key: str = "", transport: httpx.BaseTransport | None = None):
        self.key, self.transport = pexels_key, transport
        self.failure = ""

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(30, connect=10), transport=self.transport,
            headers={"User-Agent": AGENT}, follow_redirects=True,
        )

    def _json(self, client: httpx.Client, url: str, name: str, **options) -> dict:
        try:
            reply = client.get(url, **options)
            if reply.status_code in (401, 403) and name == "Pexels":
                raise StockError("Pexels did not accept the key.")
            if reply.status_code == 429:
                raise StockError(f"{name} has no more free searches at the moment.")
            reply.raise_for_status()
            found = reply.json()
            return found if isinstance(found, dict) else {}
        except (httpx.HTTPError, ValueError) as error:
            raise StockError(f"{name} did not answer.") from error

    def _pexels(self, client: httpx.Client, query: str, shape: str, seconds: float) -> list[Found]:
        options = {
            "params": {"query": query, "orientation": shape, "per_page": 15},
            "headers": {"Authorization": self.key},
        }
        films, photos = [], []
        for item in self._json(client, PEXELS + "videos/search", "Pexels", **options).get("videos", []):
            files = [
                f for f in item.get("video_files", [])
                if f.get("file_type") == "video/mp4" and 700 <= min(f.get("width") or 0, f.get("height") or 0) <= 1500
            ]
            slug = str(item.get("url", "")).rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
            title = re.sub(r"\s*\d+$", "", slug)
            if files and _fits(query, title):
                best = min(files, key=lambda f: abs(min(f["width"], f["height"]) - 1080))
                films.append(Found(
                    "video", str(best["link"]), _clean(item["url"], 300), _clean(title, 120).capitalize(),
                    _clean((item.get("user") or {}).get("name"), 80), "Pexels License", "Pexels",
                    float(item.get("duration") or 0),
                ))
        # A film that ends early would repeat in the middle of a sentence.
        films.sort(key=lambda f: f.seconds < seconds)
        for item in self._json(client, PEXELS + "search", "Pexels", **options).get("photos", []):
            source, title = item.get("src") or {}, _clean(item.get("alt"), 120)
            if source.get("large2x") and _fits(query, title):
                photos.append(Found(
                    "image", str(source.get("original") or source["large2x"]) + "?auto=compress&w=2160",
                    _clean(item.get("url"), 300), title, _clean(item.get("photographer"), 80),
                    "Pexels License", "Pexels",
                ))
        return films[:4] + photos[:4]

    def _openverse(self, client: httpx.Client, query: str, shape: str) -> list[Found]:
        answer = self._json(client, OPENVERSE, "Openverse", params={
            "q": query, "license": "cc0,pdm,by", "category": "photograph", "size": "large",
            "aspect_ratio": SHAPES[shape], "page_size": 20, "mature": "false",
        })
        if not answer.get("results") and shape != "square":
            # A picture of another shape can be cropped, or shown in a frame.
            answer = self._json(client, OPENVERSE, "Openverse", params={
                "q": query, "license": "cc0,pdm,by", "size": "large", "page_size": 20, "mature": "false",
            })
        found = []
        for item in answer.get("results") or []:
            tags = " ".join(str(t.get("name", "")) for t in item.get("tags") or [] if isinstance(t, dict))
            name = LICENSES.get(str(item.get("license")))
            short = min(item.get("width") or 0, item.get("height") or 0)
            if name is None or short and short < 700 or not _fits(query, str(item.get("title")), tags):
                continue
            version = _clean(item.get("license_version"), 5) if name == "CC BY" else ""
            found.append(Found(
                "image", str(item["url"]), _clean(item.get("foreign_landing_url") or item["url"], 300),
                _clean(item.get("title"), 120), _clean(item.get("creator"), 80),
                f"{name} {version}".strip(), "Openverse",
            ))
        # The words in the title say more than the words in the tags.
        found.sort(key=lambda f: not _fits(query, f.title))
        return found[:8]

    def search(self, query: str, shape: str, seconds: float, folder: Path) -> list[Found]:
        """The best finds first. Answers are kept, so a second render asks nobody."""
        query = _clean(query, 100)
        if not query:
            return []
        saved = folder / f"{fingerprint('stock', query.lower(), shape, bool(self.key))}.json"
        try:
            return [Found(**item) for item in json.loads(saved.read_text())]
        except (OSError, ValueError, TypeError):
            pass
        found: list[Found] = []
        with self._client() as client:
            for ask in ([lambda: self._pexels(client, query, shape, seconds)] if self.key else []) + [
                lambda: self._openverse(client, query, shape)
            ]:
                try:
                    found = ask()
                except StockError as error:
                    self.failure = str(error)
                except (KeyError, TypeError, AttributeError):
                    self.failure = "A photo library answered in an unknown form."
                else:
                    if found:
                        break
        if found:
            saved.write_text(json.dumps([asdict(item) for item in found]))
        return found

    def fetch(self, item: Found, folder: Path, cancelled: Callable[[], bool]) -> Path | None:
        """Download one find and save it again in our own form. None when it cannot be used."""
        base = folder / fingerprint("file", item.url)
        for known in (base.with_suffix(".jpg"), base.with_suffix(".png"), base.with_suffix(".mp4")):
            if known.is_file():
                return known
        part = base.with_suffix(".part")
        try:
            if not item.url.startswith("https://"):
                return None
            with self._client() as client, client.stream("GET", item.url) as reply, part.open("wb") as out:
                reply.raise_for_status()
                count = 0
                for chunk in reply.iter_bytes(1 << 18):
                    if cancelled():
                        raise Cancelled
                    count += len(chunk)
                    if count > MOST_BYTES:
                        return None
                    out.write(chunk)
            if item.kind == "image":
                target, width, height = media.normal_image(part, base)
                if min(width, height) < 700:
                    target.unlink()
                    return None
                return target
            info = media.probe(part)
            if not info.has_video or info.seconds < 1:
                return None
            os.replace(part, base.with_suffix(".mp4"))
            return base.with_suffix(".mp4")
        except (httpx.HTTPError, media.MediaError, OSError):
            return None
        finally:
            part.unlink(missing_ok=True)

