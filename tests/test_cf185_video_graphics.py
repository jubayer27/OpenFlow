"""Motion graphics, free photos, music and effects for videos (CF-185)."""

import hashlib
import io
import json
import re
import zipfile

import httpx
import numpy as np
import pytest
from PIL import Image

from computeflow.api import get_videos
from computeflow.video import browser, direct, media, script, sound, stock, symbols
from computeflow.video.projects import Graphic, Item, Scene
from computeflow.video.studio import TRANSITIONS
from tests.test_cf183_videos import (  # noqa: F401
    chrome,
    client,
    clip,
    comfy,
    finished,
    make_asset,
    make_project,
    new_video,
    picture,
    plan,
    render,
    save,
    speech,
    upload,
)


def NEVER():
    return False


# --- choosing a graphic ---------------------------------------------------------------------


@pytest.mark.parametrize(("line", "kind"), [
    ("Coffee loses about 60 percent of its aroma within 15 minutes.", "number"),
    ("You need fresh beans, clean water, and a good grinder.", "points"),
    ("First grind the beans, then heat the water, and finally pour it slowly.", "steps"),
    ("Most people blame the beans, but the real problem is time.", "compare"),
    ("Store the beans in a dark, closed jar.", "object"),
    ("That is something nobody ever told you before.", "quote"),
])
def test_rules_pick_a_graphic_that_fits_the_line(line, kind):
    _, graphic = direct.graphic_for(line, 1, 5)
    assert graphic.kind == kind
    assert direct.checked(graphic, "Heading", line) is not None


def test_first_and_last_line_open_and_close_the_video():
    assert direct.graphic_for("Bees dance.", 0, 3)[1].kind == "title"
    assert direct.graphic_for("Watch the next bee.", 2, 3)[1].kind == "closing"


def test_figures_are_read_with_their_units():
    assert direct.figure("it costs $1,250 a year") == ("$", "1,250", "")
    assert direct.figure("64 percent of people") == ("", "64", "%")
    assert direct.figure("wait 15 minutes") == ("", "15", " minutes")
    assert direct.figure("no number") is None


def test_a_number_on_screen_must_be_in_the_script():
    line = "Two in three people drink coffee, and 64 percent drink it daily."
    good = Graphic(kind="number", value="64%")
    assert direct.checked(good, "Every day", line)
    assert direct.checked(Graphic(kind="number", value="87%"), "Every day", line) is None
    bars = Graphic(kind="bars", items=[Item(text="Daily", value="64%"), Item(text="Never", value="12%")])
    assert direct.checked(bars, "Coffee", line) is None
    points = Graphic(kind="points", items=[
        Item(text="Daily habit"), Item(text="Saves 500 dollars"), Item(text="Two in three")])
    assert [i.text for i in direct.checked(points, "", line).items] == ["Daily habit", "Two in three"]
    assert direct.unsaid("Up 300 percent", line) and not direct.unsaid("3 ideas", line, rows=3)


def test_rows_appear_when_their_words_are_spoken():
    words = [("Grind", 0.3, 0.6), ("fresh,", 0.6, 1.0), ("use", 1.2, 1.3), ("hot", 1.3, 1.6),
             ("water,", 1.6, 2.0), ("and", 2.4, 2.5), ("wait.", 2.5, 3.0)]
    at = direct.cues(["Grind fresh", "Hot water", "Wait"], words, 4.0)
    assert at == pytest.approx([0.3, 1.18, 2.38], abs=0.1)
    assert at == sorted(at)
    # Rows that are not spoken come one after the other, and in time to be read.
    even = direct.cues(["Alpha", "Beta", "Gamma"], words, 4.0)
    assert even == sorted(even) and even[-1] < 3.1


def test_scenes_do_not_repeat_the_same_picture():
    seen: set[str] = set()
    for line in ("Bees sleep too.", "You sleep in a bed."):
        direct.draw(Scene(narration=line), direct.graphic_for(line, 1, 5)[1], [], 3, seen)
    assert len(seen) == 2


def test_music_follows_the_subject():
    assert direct.mood_for("warm and friendly", "Tea") == "calm"
    assert direct.mood_for("clear and friendly", "How a scam works") == "serious"
    assert direct.mood_for("clear and friendly", "Air plants") == "upbeat"


def test_colors_stay_readable():
    def glow(text):
        parts = [int(text[n : n + 2], 16) / 255 for n in (1, 3, 5)]
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    for accent in ("#F2B705", "#0A0A0A", "#FFFFFF", "#001BFF", "#7A1010"):
        tones = direct.colors(media.rgb(accent))
        assert (glow(tones["bright"]) + 0.05) / 0.055 > 4.5
        assert 1.05 / (glow(tones["deep"]) + 0.05) > 3


# --- symbols --------------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "wanted"), [
    ("Every bee has a job", "bee"), ("seed", "seedling"), ("rockets", "rocket"), ("our garden", "plant"),
])
def test_words_find_their_picture(text, wanted):
    assert wanted in symbols.find(text)


def test_empty_words_find_nothing_and_every_symbol_can_be_drawn():
    assert symbols.find("this is about what you should do") is None
    assert not symbols.exists("object:../../secret")
    objects = json.loads((symbols.STAGE / "objects.json").read_text())
    assert len(objects) > 800
    assert all((symbols.STAGE / "objects" / f"{name}.webp").is_file() for name in objects)
    assert symbols.drawing("icon:rocket")["shapes"]


def test_libraries_come_with_their_licences():
    texts = " ".join(p.read_text() for p in symbols.STAGE.parent.rglob("*LICENSE*"))
    assert "Phosphor" in texts and "Microsoft" in texts and "Permission is hereby granted" in texts
    assert "Frank Wen" in texts


# --- the plan of a model --------------------------------------------------------------------


def test_a_model_plan_is_used_and_repaired():
    lines = ["Why do bees dance?", "They found 3 fields.", "It is a map.", "Watch one today."]
    answer = json.dumps({"mood": "Calm", "review": [], "scenes": [
        {"n": 1, "show": "title", "heading": "The bee dance", "icon": "bee"},
        {"n": 2, "show": "number", "heading": "Fields", "value": "300"},
        {"n": 3, "show": "photo", "heading": "A map", "search": "honey bee"},
        {"n": 4, "show": "closing", "heading": "Watch 9 bees"},
    ], "extra": [{"after": 1, "show": "quote", "narration": "Bees fly 40 miles a day."}]})
    means = script.Means(stock=True)
    scenes, _, mood = script.read_scenes(answer, make_project(), lines, False, means)
    assert mood == "calm" and [s.narration for s in scenes] == lines
    assert scenes[0].graphic.kind == "title" and scenes[0].heading == "The bee dance"
    # The invented 300, the invented 9 and the added claim are gone.
    assert scenes[1].graphic is None or scenes[1].graphic.value != "300"
    assert "9" not in scenes[3].heading
    assert (scenes[2].visual, scenes[2].search) == ("stock", "honey bee")
    # Without the free libraries the same line gets a graphic.
    offline, _, _ = script.read_scenes(answer, make_project(), lines, False)
    assert offline[2].visual == "graphic"


def test_a_plan_does_not_drift_from_the_line():
    lines = ["You think you need eight hours.", "Your brain can wake up.", "So sleep well."]
    answer = json.dumps({"scenes": [
        {"n": 2, "show": "number", "value": "8 hours"}, {"n": 3, "show": "closing", "heading": "Sleep well"},
    ], "extra": [{"after": 3, "show": "title", "heading": "Smart tips"}]})
    scenes, _, _ = script.read_scenes(answer, make_project(), lines, False)
    # The figure belongs to the first line, and nothing silent follows the last one.
    assert len(scenes) == 3 and scenes[1].graphic.kind != "number"


@pytest.mark.parametrize(("line", "title"), [
    ("These small habits add up to real savings over time so try them today.", "These small habits add up"),
    ("Always buy generic brands instead of the expensive labels you see.", "Always buy generic brands"),
    ("You can help by planting wildflowers in your garden.", "You can help by planting wildflowers"),
    ("Bees dance.", "Bees dance"),
])
def test_headings_end_where_a_thought_ends(line, title):
    assert direct.headline(line) == title


def test_the_prompt_only_offers_what_can_be_made():
    lines = ["One line."]
    plain = script.scenes_prompt(make_project(), lines, "", False)
    assert '"photo"' not in plain and '"generate"' not in plain and '"asset"' not in plain
    full = script.scenes_prompt(
        make_project(make_asset(1, role="person")), lines, "", False, script.Means(clips=True, stock=True))
    assert all(f'- "{name}"' in full for name in ("photo", "generate", "asset", "presenter"))


def test_text_cards_of_older_videos_become_graphics(client):  # noqa: F811
    video = new_video(client)
    video = save(client, video, scenes=[{"visual": "card", "heading": "The end"}])
    scene = video["scenes"][0]
    assert (scene["visual"], scene["graphic"]["kind"]) == ("graphic", "title")


# --- free photos ----------------------------------------------------------------------------


def jpeg(width=1200, height=1600, color=(90, 140, 60)):
    data = io.BytesIO()
    Image.new("RGB", (width, height), color).save(data, "JPEG")
    return data.getvalue()


OPEN = {"results": [
    {"title": "A dog", "url": "https://img.test/dog.jpg", "license": "by", "tags": [], "width": 2000, "height": 3000},
    {"title": "Honey bee on a flower", "url": "https://img.test/bee.jpg", "license": "by", "license_version": "2.0",
     "creator": "Ann", "foreign_landing_url": "https://img.test/page", "tags": [{"name": "insect"}],
     "width": 2000, "height": 3000},
    {"title": "Bee", "url": "https://img.test/nc.jpg", "license": "by-nc", "tags": [], "width": 2000, "height": 3000},
    {"title": "Small bee", "url": "https://img.test/small.jpg", "license": "cc0", "tags": [], "width": 200, "height": 300},
]}


def test_only_fitting_photos_with_open_licences_are_used(tmp_path):
    asked = []

    def serve(request):
        asked.append(request)
        if request.url.host == "api.openverse.org":
            return httpx.Response(200, json=OPEN)
        return httpx.Response(200, content=jpeg())

    library = stock.Library(transport=httpx.MockTransport(serve))
    found = library.search("honey bee", "portrait", 3, tmp_path)
    assert [f.url for f in found] == ["https://img.test/bee.jpg"]
    assert found[0].on_picture == "Ann / CC BY 2.0"
    assert found[0].credit == "Honey bee on a flower by Ann, CC BY 2.0, https://img.test/page"
    file = library.fetch(found[0], tmp_path, NEVER)
    assert Image.open(file).size == (1200, 1600)
    # Asking again neither searches nor downloads.
    assert library.search("Honey bee", "portrait", 3, tmp_path) == found
    assert library.fetch(found[0], tmp_path, NEVER) == file
    assert len(asked) == 2
    assert asked[0].url.params["license"] == "cc0,pdm,by"
    assert "authorization" not in asked[0].headers


def test_pexels_comes_first_and_openverse_helps_out(tmp_path):
    hosts = []

    def serve(request):
        hosts.append(request.url.host)
        if request.url.host == "api.pexels.com":
            assert request.headers["authorization"] == "k" * 30
            if "videos" in request.url.path:
                return httpx.Response(200, json={"videos": [{
                    "url": "https://www.pexels.com/video/a-bee-on-a-flower-123/", "duration": 9,
                    "user": {"name": "Bo"}, "video_files": [
                        {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "https://v.test/hd.mp4"},
                        {"file_type": "video/mp4", "width": 240, "height": 426, "link": "https://v.test/sd.mp4"}]}]})
            return httpx.Response(200, json={"photos": []})
        return httpx.Response(200, json=OPEN)

    library = stock.Library("k" * 30, httpx.MockTransport(serve))
    film = library.search("bee", "portrait", 3, tmp_path)[0]
    assert (film.kind, film.url, film.license) == ("video", "https://v.test/hd.mp4", "Pexels License")
    assert film.on_picture == "" and set(hosts) == {"api.pexels.com"}
    broken = stock.Library("bad", httpx.MockTransport(
        lambda r: httpx.Response(401) if "pexels" in r.url.host else httpx.Response(200, json=OPEN)))
    (tmp_path / "other").mkdir()
    assert broken.search("bee", "portrait", 3, tmp_path / "other")[0].library == "Openverse"
    assert "key" in broken.failure


@pytest.mark.parametrize("content", [b"not a picture", jpeg(300, 300)])
def test_a_bad_download_is_dropped(tmp_path, content):
    library = stock.Library(transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=content)))
    item = stock.Found("image", "https://img.test/x.jpg", "", "", "", "CC0", "Openverse")
    assert library.fetch(item, tmp_path, NEVER) is None
    assert list(tmp_path.iterdir()) == []


def test_the_pexels_key_is_private(client):  # noqa: F811
    key = "Q" * 40
    tools = client.put("/v1/video-tools", json={"pexels_key": key})
    assert tools.json()["pexels"] is True and key not in tools.text
    path = get_videos().store.root / "pexels.key"
    assert path.stat().st_mode & 0o777 == 0o600
    bad = client.put("/v1/video-tools", json={"pexels_key": "has spaces\n and more text"})
    assert bad.status_code == 422 and "has spaces" not in bad.text
    assert client.put("/v1/video-tools", json={"pexels_key": ""}).json()["pexels"] is False
    assert not path.exists()


# --- sound ----------------------------------------------------------------------------------


def test_every_sound_that_a_scene_can_ask_for_exists():
    kinds = {
        "title": {"index": 0}, "object": {"extras": [1, 2, 3]}, "points": {"items": [{"at": 1.0}] * 5},
        "bars": {"items": [{"at": 1.0}]}, "number": {"items": [{"at": 0.1}]}, "closing": {}, "quote": {},
        "media": {"title": "x"},
    }
    names = {e[0] for kind, data in kinds.items() for e in direct.events({"index": 1, "kind": kind} | data)}
    for name in names | {"whoosh-1", "whoosh-2", "whoosh-3"}:
        heard = sound.effect(name)
        assert len(heard) > 1000 and 0.05 < np.abs(heard).max() <= 1.05, name
    for mood in direct.MOODS:
        assert 60 < media.probe(sound.music(mood)).seconds < 110


def test_effects_never_clip_or_leave_the_video():
    track = sound.track([("impact", -0.1, 1), ("impact", 0.5, 1), ("riser", 0.5, 1), ("impact", 1.9, 1)], 2)
    assert track.shape == (2 * sound.RATE, 2) and np.abs(track).max() < 1


# --- the graphics engine --------------------------------------------------------------------


def test_the_browser_must_match_its_checksum(tmp_path, monkeypatch):
    data = io.BytesIO()
    name = browser.build()
    with zipfile.ZipFile(data, "w") as packed:
        item = zipfile.ZipInfo(f"chrome-headless-shell-{name}/chrome-headless-shell")
        item.external_attr = 0o755 << 16
        packed.writestr(item, "program")
    good = data.getvalue()
    monkeypatch.setitem(browser.BUILDS, name, (len(good), hashlib.sha256(good).hexdigest()))

    def serve(content):
        return httpx.MockTransport(lambda _request: httpx.Response(200, content=content))

    with pytest.raises(media.MediaError, match="could not be downloaded"):
        browser.install(tmp_path, lambda _n: None, NEVER, serve(good[:-1] + b"x"))
    assert not browser.installed(tmp_path) and list(tmp_path.iterdir()) == []
    browser.install(tmp_path, lambda _n: None, NEVER, serve(good))
    assert browser.program(tmp_path).stat().st_mode & 0o100


def test_a_frame_shows_its_moment_in_any_order(chrome):  # noqa: F811
    scene = Scene(narration="Bees dance.", heading="<img src=x> Bees & maps")
    data = direct.draw(scene, Graphic(kind="object", icon="bee"), [], 2.0) | {
        "fps": 30, "frames": 60, "offset": 0, "index": 0, "last": False, "theme": "midnight",
        "colors": direct.colors((242, 183, 5)), "words": [], "captions": []}
    with browser.Stage(chrome, (270, 480), NEVER) as stage:
        stage.show(data)
        first, middle, again = (stage.picture(n) for n in (0, 40, 40))
        stage.picture(0)
        back = stage.picture(40)
    shots = [np.asarray(Image.open(io.BytesIO(shot)).convert("L"), float) for shot in (first, middle, back)]
    assert middle == again and shots[0].shape == (480, 270)
    # The edges of letters may differ by a hair, and nothing else.
    assert np.abs(shots[1] - shots[2]).mean() < 0.2 < np.abs(shots[0] - shots[1]).mean()


# --- whole videos ---------------------------------------------------------------------------


GRAPHICS = [
    {"narration": "Why do bees dance?", "heading": "The bee dance", "graphic": {"kind": "title", "icon": "bee"}},
    {"narration": "They bring pollen, nectar and water.", "graphic": {"kind": "points", "items": [
        {"text": "Pollen"}, {"text": "Nectar"}, {"text": "Water"}]}},
    {"narration": "One hive holds 50 thousand bees.", "graphic": {"kind": "number", "value": "50 thousand"}},
    {"narration": "Clover 5, lime 9.", "graphic": {"kind": "bars", "items": [
        {"text": "Clover", "value": "5"}, {"text": "Lime", "value": "9"}]}},
    {"narration": "Turning means near, waggling means far.", "graphic": {"kind": "compare", "better": 0, "items": [
        {"text": "Turning"}, {"text": "Waggling"}]}},
    {"narration": "That is a language.", "graphic": {"kind": "quote"}},
    {"narration": "Watch the next one.", "graphic": None},
]


def test_every_graphic_renders_with_music_and_effects(client, speech):  # noqa: F811
    video = new_video(client)
    scenes = [{"visual": "graphic", **scene} for scene in GRAPHICS]
    video = render(client, save(client, video, scenes=scenes))
    assert video["job"]["status"] == "done", video["job"]
    assert {s["how"] for s in video["video"]["scenes"]} == {"graphic"}
    assert all(c["ok"] for c in video["video"]["checks"]), video["video"]["checks"]
    folder = get_videos().store.folder(video["id"])
    level = media.ffmpeg(["-i", folder / "video.mp4", "-af", "ebur128=peak=true", "-f", "null", "-"])
    loud = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", level)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", level)[-1])
    assert -17 < loud < -12 and peak < 0


def test_a_silent_video_still_has_music_and_can_do_without(client):  # noqa: F811
    video = new_video(client)
    scenes = [{"visual": "graphic", "heading": "Bees", "graphic": {"kind": "title"}}]

    def level(video):
        folder = get_videos().store.folder(video["id"])
        log = media.ffmpeg(["-i", folder / "video.mp4", "-af", "volumedetect", "-f", "null", "-"])
        found = re.search(r"mean_volume: (-?[\d.]+|-inf)", log)
        return -100.0 if found is None or found[1] == "-inf" else float(found[1])

    style = {**video["style"], "voice": "none"}
    video = render(client, save(client, video, scenes=scenes, style=style))
    assert video["job"]["status"] == "done", video["job"]
    assert level(video) > -40
    quiet = {**style, "music": "none", "effects_volume": 0}
    video = render(client, save(client, video, style=quiet))
    assert video["job"]["status"] == "done", video["job"]
    assert level(video) < -80


def test_free_photos_are_shown_and_credited(client, speech, monkeypatch):  # noqa: F811
    def serve(request):
        if request.url.host == "api.openverse.org":
            return httpx.Response(200, json=OPEN if "bee" in request.url.params["q"] else {"results": []})
        return httpx.Response(200, content=jpeg())

    get_videos().library = stock.Library(transport=httpx.MockTransport(serve))
    client.put("/v1/video-tools", json={"stock": True})
    video = new_video(client)
    scenes = [
        {"visual": "stock", "narration": "Meet the bee.", "search": "honey bee"},
        {"visual": "stock", "narration": "A strong idea nobody knows.", "search": "idea"},
        {"visual": "stock", "narration": "The same bee again.", "search": "honey bee"},
    ]
    video = render(client, save(client, video, scenes=scenes))
    assert video["job"]["status"] == "done", video["job"]
    made = video["video"]
    # One photo is not shown twice, and a scene without one is still drawn.
    assert [s["how"] for s in made["scenes"]] == ["stock", "graphic", "graphic"]
    assert made["credits"] == ["Honey bee on a flower by Ann, CC BY 2.0, https://img.test/page"]
    assert any("Scenes 2, 3" in c["text"] and "No free photo" in c["text"] for c in made["checks"])


def test_transitions_vary_by_themselves(client):  # noqa: F811
    video = new_video(client)
    assert video["style"]["transition"] == "auto"
    project = get_videos().store.get(video["id"])
    kinds = [get_videos()._transition(project, n) for n in range(1, len(TRANSITIONS) + 1)]
    assert kinds == list(TRANSITIONS)
