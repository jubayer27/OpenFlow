"""Rebuild the icons, objects and fonts of the Videos page from their official sources.

    npm pack @phosphor-icons/core@2.1.1                       (MIT)
    git clone https://github.com/microsoft/fluentui-emoji     (MIT), commit in SOURCES below
    uv run python scripts/build_video_graphics.py PHOSPHOR_FOLDER FLUENT_FOLDER

The result is part of the repository, so nobody needs this to make a video.
"""

import gzip
import json
import re
import sys
from pathlib import Path

from PIL import Image

SOURCES = {
    "phosphor": "@phosphor-icons/core 2.1.1",
    "fluent": "microsoft/fluentui-emoji 1ffb34c752ecf5d402f04cfb4b392c77f57c54bc",
}
STAGE = Path(__file__).parents[1] / "computeflow/video/stage"
GROUPS = {"Objects", "Travel & Places", "Activities", "Animals & Nature", "Food & Drink"}
SYMBOLS = {
    "check mark button", "cross mark", "warning", "recycling symbol", "atom symbol",
    "antenna bars", "medical symbol", "prohibited", "red question mark", "hundred points",
    "radioactive", "biohazard", "play button", "no entry", "speech balloon", "thought balloon",
    "red heart", "broken heart", "mending heart", "robot", "thinking face", "star-struck",
    "exploding head", "sleeping face", "smiling face with sunglasses", "money-mouth face", "bomb",
    "partying face", "loudly crying face", "grinning face", "tired face", "anxious face with sweat",
    "angry face", "face with thermometer", "ghost", "skull", "alien", "nerd face", "zzz",
    "collision", "love letter", "hot face", "cold face", "worried face", "heart on fire",
}
SKIP = re.compile(r"clock$|-thirty|moon face|Japanese|suit$|swimsuit|bikini|briefs|love hotel|"
                  r"cigarette|with yen|toilet|crossed swords|dagger|water pistol|nazar|hamsa")


def main(phosphor: Path, fluent: Path) -> None:
    listing = (phosphor / "dist/index.mjs").read_text()
    tags = {
        name: re.findall(r'"([^"]+)"', found)
        for name, found in re.findall(r'name: "([^"]+)",.*?tags: \[(.*?)\]', listing, re.DOTALL)
    }
    icons = {}
    for path in sorted((phosphor / "assets/duotone").glob("*.svg")):
        name = path.stem.removesuffix("-duotone")
        shapes = [
            [d, 0.2] if "opacity" in rest else [d]
            for d, rest in re.findall(r'<path d="([^"]+)"([^>]*)', path.read_text())
        ]
        if name.endswith("-logo") or not shapes:
            continue
        words = [t for t in tags.get(name, []) if not t.startswith("*")]
        icons[name] = {"tags": words, "shapes": shapes}
    data = json.dumps(icons, separators=(",", ":")).encode()
    (STAGE / "icons.json.gz").write_bytes(gzip.compress(data, 9, mtime=0))

    folder = STAGE / "objects"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.webp"):
        old.unlink()
    objects = {}
    for meta in sorted(fluent.glob("assets/*/metadata.json")):
        about = json.loads(meta.read_text())
        name = about["cldr"]
        picture = next(iter(meta.parent.glob("3D/*.png")), None)
        wanted = about["group"] in GROUPS and not SKIP.search(name)
        if picture is None or not (wanted or name in SYMBOLS):
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower().replace("’", "")).strip("-")
        with Image.open(picture) as opened:
            opened.convert("RGBA").save(folder / f"{slug}.webp", quality=84, method=4)
        objects[slug] = {"name": name, "tags": about["keywords"]}
    (STAGE / "objects.json").write_text(json.dumps(objects, separators=(",", ":")))
    print(f"{len(icons)} icons, {len(objects)} objects")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
