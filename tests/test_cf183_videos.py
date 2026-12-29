"""Videos (CF-183): scripts, files, scene plans, the ComfyUI client, and real small renders."""

import hashlib
import json
import re
import tempfile
import threading
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from computeflow.api import app, get_experiments, get_service, get_store, get_videos
from computeflow.contracts import Usage, message_text
from computeflow.provider import ProviderObservation
from computeflow.video import browser, engine, media, script, voice
from computeflow.video.projects import Asset, Brief, Project, Scene
from computeflow.video.studio import VideoService
from tests.test_connections import connection_config

SCRIPT = "Bees can read a map.\n\nThe dance points to the food.\n\nWatch the next bee you meet."


@pytest.fixture(scope="session")
def chrome():
    """The real graphics engine, downloaded once and kept for the next run."""
    folder = Path(tempfile.gettempdir()) / "openflow-test-browser"
    browser.install(folder, lambda _count: None, lambda: False)
    return folder


@pytest.fixture
def client(tmp_path, monkeypatch, chrome):
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'video.db'}")
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    monkeypatch.delenv("COMPUTEFLOW_PROVIDER_HOSTS", raising=False)
    # Small pictures keep real renders quick.
    monkeypatch.setitem(media.SIZES, "portrait", (270, 480))
    monkeypatch.setattr(engine, "POLL_SECONDS", 0.01)
    # Never talk to a ComfyUI that happens to run on this computer.
    offline = httpx.MockTransport(lambda _request: httpx.Response(503))
    monkeypatch.setattr(
        VideoService, "engine", lambda self: engine.Engine(self.settings()["engine_url"], offline)
    )
    getters = (get_store, get_service, get_experiments, get_videos)
    for getter in getters:
        getter.cache_clear()
    (tmp_path / "Videos").mkdir()
    (tmp_path / "Videos" / "browser").symlink_to(chrome)
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        # No test may search the internet.
        get_videos().save_settings(stock=False)
        yield test_client
    for getter in getters:
        getter.cache_clear()


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "me.jpg"
    exif = Image.Exif()
    exif[0x010E] = "SECRET-LOCATION"
    Image.new("RGB", (400, 300), (180, 120, 60)).save(path, exif=exif)
    return path


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.mp4"
    media.ffmpeg(
        ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=1.5", "-f", "lavfi", "-i",
         "sine=440:d=1.5", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", path]
    )
    return path


@pytest.fixture
def speech(monkeypatch):
    """A tone in place of the voice, which needs a 350 MB download."""

    def speak(_self, text, _voice):
        written = text.split()
        seconds = 0.12 * len(written)
        audio = 0.3 * np.sin(np.arange(round(seconds * voice.RATE)) * 0.06).astype(np.float32)
        return audio, voice.spread(written, 0, seconds)

    monkeypatch.setattr(voice.Narrator, "speak", speak)


def new_video(client, text=SCRIPT, **brief):
    video = client.post("/v1/videos", json={"topic": "Why bees dance", **brief}).json()
    return save(client, video, script=text)


def save(client, video, **changes):
    reply = client.patch(
        f"/v1/videos/{video['id']}", json={"revision": video["revision"], **changes}
    )
    assert reply.status_code == 200, reply.text
    return reply.json()


def upload(client, video, path, role="other", name=None):
    return client.post(
        f"/v1/videos/{video['id']}/assets",
        params={"name": name or path.name, "role": role},
        content=path.read_bytes(),
    )


def plan(client, video, **options):
    return client.post(f"/v1/videos/{video['id']}/scenes", json=options)


def with_clips(client, video):
    """Ask for a new AI clip in every scene that shows no file."""
    scenes = [
        s if s["asset_id"] else {**s, "visual": "generate", "graphic": None} for s in video["scenes"]
    ]
    return save(client, video, scenes=scenes)


def render(client, video):
    reply = client.post(f"/v1/videos/{video['id']}/render")
    assert reply.status_code == 202, reply.text
    return finished(client, video)


def finished(client, video):
    for _ in range(600):
        video = client.get(f"/v1/videos/{video['id']}").json()
        if video["job"]["status"] != "running":
            return video
        time.sleep(0.1)
    raise AssertionError("the render did not finish")


class FakeComfy:
    """The parts of the ComfyUI API that OpenFlow calls. Every job returns the same clip."""

    def __init__(self, clip, *, missing=(), history=None):
        self.clip, self.missing, self.history = clip, missing, history
        self.graphs, self.uploads, self.calls = [], [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/api/system_stats":
            return httpx.Response(200, json={"system": {"comfyui_version": "0.50.0"}, "devices": [
                {"name": "Test GPU", "vram_total": 24 * 2**30}]})
        if path.startswith("/api/models/"):
            folder = path.rsplit("/", 1)[1]
            files = {f for items in engine.NEEDS.values() for d, f in items if d == folder}
            return httpx.Response(200, json=sorted(files - set(self.missing)))
        if path == "/api/free":
            return httpx.Response(200)
        if path == "/api/upload/image":
            name = re.search(rb'filename="([^"]+)"', request.read())[1].decode()
            self.uploads.append(name)
            return httpx.Response(200, json={"name": name})
        if path == "/api/prompt":
            self.graphs.append(json.loads(request.read())["prompt"])
            return httpx.Response(200, json={"prompt_id": "job"})
        if path == "/api/history/job":
            drawn = self.graphs[-1].get("save", {}).get("class_type") == "SaveImage"
            name = "picture.png" if drawn else "clip.mp4"
            record = self.history or {"status": {"status_str": "success"}, "outputs": {
                "save": {"images": [{"filename": name, "type": "output"}]}}}
            return httpx.Response(200, json={} if record == "waiting" else {"job": record})
        if path == "/api/view":
            if request.url.params["filename"] == "picture.png":
                data = BytesIO()
                Image.new("RGB", (270, 480), (40, 90, 140)).save(data, "PNG")
                return httpx.Response(200, content=data.getvalue())
            return httpx.Response(200, content=self.clip.read_bytes())

        return httpx.Response(200, json={})

    def made(self, kind):
        """The graphs that made pictures or clips."""
        node = {"pictures": "SaveImage", "clips": "SaveVideo"}[kind]
        return [g for g in self.graphs if g["save"]["class_type"] == node]


@pytest.fixture
def comfy(clip, monkeypatch):
    def connect(**options):
        server = FakeComfy(clip, **options)
        monkeypatch.setattr(
            VideoService, "engine",
            lambda _self: engine.Engine(engine.DEFAULT_URL, httpx.MockTransport(server)),
        )
        return server

    return connect


# --- script and plan ------------------------------------------------------------------------


def test_script_lines_keep_every_word():
    long = "This one sentence, which has many parts, goes on and on, " * 6
    text = f"{SCRIPT}\n\nPrice: $3.50 a jar. {long}"
    lines = script.split_script(text)
    assert " ".join(lines).split() == text.split()
    assert all(script.words(line) <= script.WORDS_PER_SCENE for line in lines)
    # A language without spaces is cut by characters and loses nothing either.
    dense = script.split_script("蜂" * 1500)
    assert "".join(dense) == "蜂" * 1500 and max(map(len, dense)) <= 60


def test_very_long_script_stays_within_the_scene_limit():
    text = "Another short sentence about bees goes here now. " * 240
    lines = script.split_script(text)
    assert len(lines) + script.MAX_ADDED <= 60
    assert " ".join(lines).split() == text.split()


def test_script_answer_is_reduced_to_spoken_words():
    answer = "<think>plan</think>\n**Title**\n[Music]\nNarrator: Bees dance.\n1. They point."
    assert script.clean_script(answer) == "Title\nBees dance.\nThey point."
    with pytest.raises(script.UnreadableAnswer):
        script.clean_script("<think>only thoughts</think>")


def make_project(*assets):
    return Project(
        id="vid-" + "0" * 32, created_at="", updated_at="", brief=Brief(topic="Bees"),
        script=SCRIPT, assets=list(assets),
    )


def make_asset(number, kind="image", role="other"):
    key = f"a{number:012x}"
    return Asset(id=key, name=f"file {number}", kind=kind, role=role, file=f"{key}.png")


def test_plan_keeps_the_owners_words_and_uses_every_file():
    person, product = make_asset(1, role="person"), make_asset(2, role="product")
    lines = script.split_script(SCRIPT)
    answer = "Here you go: " + json.dumps({
        "review": ["Strong opening", 7],
        "scenes": [
            {"n": 1, "visual": "generate", "prompt": "a hive", "narration": "Changed words"},
            {"n": 9, "visual": "asset", "asset": "A9"},
        ],
        "extra": [{"after": 0, "show": "title", "heading": "Meet the bees"}, {"after": 0}, "junk"],
    })
    means = script.Means(clips=True)
    scenes, review, _ = script.read_scenes(answer, make_project(person, product), lines, False, means)
    assert review == ["Strong opening"]
    assert [s.narration for s in scenes if not s.added] == lines
    assert [s.added for s in scenes] == [True] + [False] * len(lines)
    assert {s.asset_id for s in scenes} >= {person.id, product.id}
    assert next(s for s in scenes if s.asset_id == person.id).visual == "presenter"
    improved, _, _ = script.read_scenes(answer, make_project(), lines, True, means)
    assert improved[1].narration == "Changed words"


def test_unusable_plan_is_refused():
    for answer in ("no json", "[1, 2]", '{"scenes": []}', '{"scenes": [{"n": 99}]}'):
        with pytest.raises(script.UnreadableAnswer):
            script.read_scenes(answer, make_project(), ["One line."], improve=False)


# --- projects and files ---------------------------------------------------------------------


def test_project_is_saved_and_old_windows_cannot_overwrite_it(client):
    video = new_video(client)
    assert video["script_source"] == "user"
    stale = client.patch(f"/v1/videos/{video['id']}", json={"revision": 0, "script": "Old"})
    assert stale.status_code == 409
    assert client.get(f"/v1/videos/{video['id']}").json()["script"] == SCRIPT
    assert client.get("/v1/videos").json()["videos"][0]["topic"] == "Why bees dance"
    for bad in ("vid-x", "..%2f..%2fkey", "vid-" + "f" * 32):
        assert client.get(f"/v1/videos/{bad}").status_code == 404
    assert client.post(f"/v1/videos/{video['id']}/delete", json={}).status_code == 200
    assert client.get("/v1/videos").json() == {"videos": []}


def test_upload_checks_content_and_removes_picture_metadata(client, picture, clip, tmp_path):
    video = new_video(client)
    video = upload(client, video, picture, "person", "../../My face.jpg").json()
    asset = video["assets"][0]
    assert (asset["kind"], asset["role"], asset["width"]) == ("image", "person", 400)
    assert "/" not in asset["name"] and "file" not in asset
    file = client.get(f"/v1/videos/{video['id']}/assets/{asset['id']}/file")
    assert file.headers["content-type"].startswith("image/")
    assert b"SECRET-LOCATION" in picture.read_bytes()
    assert b"SECRET-LOCATION" not in file.content
    video = upload(client, video, clip, "footage").json()
    for item in video["assets"]:
        small = client.get(f"/v1/videos/{video['id']}/assets/{item['id']}/file?small=true")
        assert small.content[:2] == b"\xff\xd8"
    assert video["assets"][1]["has_sound"] and video["assets"][1]["seconds"] > 1.4
    fake = tmp_path / "fake.mp4"
    fake.write_text("#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n")
    assert upload(client, video, fake).status_code == 422
    fake.write_text("")
    assert upload(client, video, fake).status_code == 422
    assert not [p for p in get_videos().store.folder(video["id"]).rglob("upload-*")]


def test_upload_above_the_limit_is_refused_and_removed(client, picture, monkeypatch):
    video = new_video(client)
    monkeypatch.setattr("computeflow.video.routes.MAX_UPLOAD_BYTES", 100)
    assert upload(client, video, picture).status_code == 413
    folder = get_videos().store.folder(video["id"])
    assert not list((folder / "assets").iterdir()) and not list((folder / "work").iterdir())


def test_removing_a_file_releases_its_scene(client, picture):
    video = new_video(client)
    video = upload(client, video, picture, "product").json()
    video = plan(client, video).json()
    asset = video["assets"][0]["id"]
    assert video["scenes"][0]["asset_id"] == asset
    video = client.post(f"/v1/videos/{video['id']}/assets/{asset}/delete", json={}).json()
    assert video["assets"] == [] and video["scenes"][0]["visual"] == "graphic"
    scenes = [{**video["scenes"][0], "asset_id": asset}]
    refused = client.patch(
        f"/v1/videos/{video['id']}", json={"revision": video["revision"], "scenes": scenes}
    )
    assert refused.status_code == 422


# --- writing with a model -------------------------------------------------------------------


def connect_model(client, monkeypatch, answers, kind="ollama", price=0, *, vision=False):
    config = connection_config(kind)
    config["models"][0].update(
        input_micro_usd_per_1k=price, output_micro_usd_per_1k=price,
        cache_write_micro_usd_per_1k=price, output_limit=8192, context_limit=32768,
        supports_vision=vision, **({"max_tokens_per_image": 500} if vision else {}),
    )
    assert client.post("/v1/providers", json=config).status_code == 201
    prompts = []

    async def generate(_store, _model, prompt, _cap, **kwargs):
        prompts.append("\n".join(message_text(m) for m in kwargs["messages"]) or prompt)
        answer = answers(prompts[-1]) if callable(answers) else answers[len(prompts) - 1]
        return ProviderObservation(
            answer, Usage(input_tokens=20, output_tokens=5), "stop"
        )

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    models = client.get("/v1/models").json()["models"]
    return next(m["id"] for m in models if not m["synthetic"]), prompts


def test_model_writes_topics_script_and_plan(client, monkeypatch, comfy):
    comfy()
    lines = script.split_script(SCRIPT)
    model, prompts = connect_model(client, monkeypatch, [
        '{"topics": ["How bees vote"]}', f"Narrator: {SCRIPT}",
        json.dumps({"review": ["Good"], "scenes": [
            {"n": n, "visual": "generate", "prompt": f"shot {n}"} for n in range(1, len(lines) + 1)
        ]}),
        "not a plan",
    ])
    topics = client.post("/v1/video-tools/topics", json={"model": model, "subject": "bees"})
    assert topics.json() == {"topics": ["How bees vote"]}
    video = new_video(client, "")
    video = client.post(f"/v1/videos/{video['id']}/script", json={"model": model}).json()
    assert (video["script"], video["script_source"]) == (SCRIPT, "ai")
    video = plan(client, video, model=model).json()
    assert [s["prompt"] for s in video["scenes"]] == [f"shot {n + 1}" for n in range(len(lines))]
    assert "Why bees dance" in prompts[1] and SCRIPT.split(".")[0] in prompts[2]
    # A failed review keeps the plan that was there.
    assert plan(client, video, model=model).status_code == 502
    assert client.get(f"/v1/videos/{video['id']}").json()["scenes"] == video["scenes"]


def test_paid_model_needs_a_limit(client, monkeypatch):
    model, prompts = connect_model(client, monkeypatch, [SCRIPT], kind="openai", price=100)
    video = new_video(client, "")
    route = f"/v1/videos/{video['id']}/script"
    assert client.post(route, json={"model": model}).status_code == 422
    refused = client.post(route, json={"model": model, "usd_cap": "0.000001"})
    assert refused.status_code == 502 and "Raise the limit" in refused.json()["detail"]
    assert prompts == []
    assert client.post(route, json={"model": model, "usd_cap": "1"}).status_code == 200
    assert client.post(route, json={"model": "nothing"}).status_code == 422


# --- video engine ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "ftp://127.0.0.1", "http://example.com:8188", "http://user:pw@127.0.0.1", "http://169.254.169.254",
    "http://127.0.0.1/?x=1", "http://8.8.8.8", "127.0.0.1:8188",
])
def test_unsafe_engine_addresses_are_refused(client, url):
    assert client.put("/v1/video-tools", json={"engine_url": url}).status_code == 422


def test_engine_address_is_saved(client):
    saved = client.put(
        "/v1/video-tools", json={"engine_url": "http://192.168.1.20:8188/", "quality": "high"}
    ).json()
    assert (saved["engine_url"], saved["quality"]) == ("http://192.168.1.20:8188", "high")
    assert saved["engine"]["connected"] is False and saved["engine"]["this_computer"] is False


def test_engine_reports_missing_models(clip):
    server = FakeComfy(clip, missing=[engine.MODEL_5B[1]])
    status = engine.Engine(engine.DEFAULT_URL, httpx.MockTransport(server)).status()
    assert status["memory_gb"] == 24 and status["abilities"]["high"]["ready"]
    missing = status["abilities"]["standard"]["missing"]
    assert [m["file"] for m in missing] == [engine.MODEL_5B[1]]
    assert missing[0]["url"].startswith("https://huggingface.co/Comfy-Org/")


def test_every_graph_only_links_to_its_own_nodes():
    size = (704, 1280)
    graphs = [
        engine.standard_graph("p", size, 49, 1), engine.standard_graph("p", size, 49, 1, "a.png"),
        engine.high_graph("p", size, 49, 1), engine.high_graph("p", size, 49, 1, "a.png"),
        engine.picture_graph("p", size, 1, []), engine.picture_graph("p", size, 1, ["a.png"]),
        engine.speech_graph("p", (480, 832), 3, 1, "a.png", "a.wav"),
        engine.speech_graph("p", (480, 832), 14, 1, "a.png", "a.wav"),
    ]
    for graph in graphs:
        links = [v for node in graph.values() for v in node["inputs"].values() if isinstance(v, list)]
        assert links and all(link[0] in graph for link in links)
        assert sum(node["class_type"] in ("SaveVideo", "SaveImage") for node in graph.values()) == 1
    assert all((engine.clip_frames(q, s) - 1) % 4 == 0 for q in engine.CLIP for s in (0.5, 3, 60))


def test_engine_failures_are_explained(clip, tmp_path):
    memory = {"status": {"status_str": "error", "messages": [
        ["execution_error", {"exception_message": "CUDA out of memory", "node_type": "KSampler"}]]}}
    server = FakeComfy(clip, history=memory)
    with pytest.raises(engine.EngineError, match="ran out of memory"):
        engine.Engine(engine.DEFAULT_URL, httpx.MockTransport(server)).run(
            lambda _names: {}, {}, tmp_path / "x.mp4", lambda: False)

    def refuse(request):
        return httpx.Response(400, json={"node_errors": {"1": {"errors": [
            {"message": "Value not in list", "details": "unet_name"}]}}})

    with pytest.raises(engine.EngineError, match="Value not in list: unet_name"):
        engine.Engine(engine.DEFAULT_URL, httpx.MockTransport(refuse)).run(
            lambda _names: {}, {}, tmp_path / "x.mp4", lambda: False)


# --- voice ----------------------------------------------------------------------------------


def test_voice_download_must_match_its_checksum(tmp_path, monkeypatch):
    good = b"voice file"
    monkeypatch.setattr(voice, "FILES", {"v.bin": (len(good), hashlib.sha256(good).hexdigest())})
    monkeypatch.setattr(voice, "supported", lambda: True)

    def serve(data):
        return httpx.MockTransport(lambda _request: httpx.Response(200, content=data))

    for bad in (b"voice fil!", good + b"more", b""):
        with pytest.raises(voice.VoiceError):
            voice.download(tmp_path, lambda _n: None, lambda: False, serve(bad))
        assert list(tmp_path.iterdir()) == []
    voice.download(tmp_path, lambda _n: None, lambda: False, serve(good))
    assert voice.installed(tmp_path)


def test_words_are_timed_even_when_numbers_sound_longer():
    def sound(phoneme, start, end):
        return SimpleNamespace(phoneme=phoneme, start=start, end=end)

    sounds = [sound("a", 0.1, 0.3), sound(" ", 0.3, 0.4), sound("b", 0.4, 0.9)]
    assert voice.match_words(["Hi", "bee"], sounds, 1) == [("Hi", 0.1, 0.3), ("bee", 0.4, 0.9)]
    timed = voice.match_words(["In", "1999", "bees"], sounds, 1)
    assert [w for w, *_ in timed] == ["In", "1999", "bees"]
    assert timed[0][1] == 0.1 and timed[-1][2] == pytest.approx(0.9)


# --- renders --------------------------------------------------------------------------------


def test_render_without_a_video_engine_uses_files_and_graphics(client, speech, picture, clip):
    video = new_video(client)
    video = upload(client, video, picture, "person").json()
    video = upload(client, video, clip, "footage").json()
    video = upload(client, video, picture, "logo", "logo.jpg").json()
    video = plan(client, video).json()
    video["scenes"][2].update(visual="generate", graphic=None)
    video = save(client, video, scenes=video["scenes"])
    video = render(client, video)
    assert video["job"]["status"] == "done", video["job"]
    made = video["video"]
    assert (made["width"], made["height"], made["current"]) == (270, 480, True)
    assert [s["how"] for s in made["scenes"]] == ["photo", "file", "graphic_instead", "graphic"]
    notes = {c["text"] for c in made["checks"] if not c["ok"]}
    assert any("no video model is ready" in n for n in notes)
    assert any("without lip-sync" in n for n in notes)
    assert {"No black gaps", "The voice can be heard"} <= {
        c["text"] for c in made["checks"] if c["ok"]}
    part = client.get(f"/v1/videos/{video['id']}/file", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100 and part.content[4:8] == b"ftyp"
    assert client.get(f"/v1/videos/{video['id']}/poster").content[:2] == b"\xff\xd8"

    # Only the changed scene and its two joins are made again.
    folder = get_videos().store.folder(video["id"]) / "work" / "scenes"
    before = {p.name for p in folder.iterdir()}
    video["scenes"][1]["heading"] = "The dance"
    video = save(client, video, scenes=video["scenes"])
    assert video["video"]["current"] is False
    video = render(client, video)
    assert video["job"]["status"] == "done"
    assert len({p.name for p in folder.iterdir()} & before) == 3


def test_render_with_the_engine_makes_clips_once(client, speech, picture, comfy):
    server = comfy(missing=[engine.PICTURE_MODEL[1]])
    video = new_video(client)
    video = upload(client, video, picture, "person").json()
    video = with_clips(client, plan(client, video).json())
    video = render(client, video)
    assert video["job"]["status"] == "done", video["job"]
    assert [s["how"] for s in video["video"]["scenes"]] == ["speaks", "generated", "generated"]
    assert len(server.graphs) == 3
    assert [name.rsplit(".")[-1] for name in server.uploads] == ["jpg", "wav"]
    # Captions off changes no model clip; a new take changes exactly one.
    video = save(client, video, style={**video["style"], "captions": False})
    assert render(client, video)["job"]["status"] == "done"
    assert len(server.graphs) == 3
    video = client.get(f"/v1/videos/{video['id']}").json()
    video["scenes"][1]["take"] = 2
    video = save(client, video, scenes=video["scenes"])
    assert render(client, video)["job"]["status"] == "done"
    assert len(server.graphs) == 4


def test_long_scene_continues_from_the_last_frame(client, comfy, monkeypatch):
    server = comfy(missing=[engine.SPEECH_MODEL[1], engine.PICTURE_MODEL[1]])
    monkeypatch.setitem(engine.CLIP, "standard", (24, 33))
    video = new_video(client, "One two three four five six seven eight nine ten.")
    video = with_clips(client, plan(client, video).json())
    video = save(client, video, style={**video["style"], "voice": "none"})
    video = render(client, video)
    assert video["job"]["status"] == "done", video["job"]
    assert len(server.graphs) == engine_parts(video) > 1
    starts = ["start_image" in graph["latent"]["inputs"] for graph in server.graphs]
    assert starts == [False] + [True] * (len(starts) - 1)


def engine_parts(video):
    frames = round((video["video"]["scenes"][0]["seconds"] + 13 / media.FPS) * 24)
    return min(4, -(-frames // 33))


@pytest.mark.parametrize("transition", ["slide", "cut"])
def test_own_clip_with_its_sound_and_music(client, clip, transition):
    video = new_video(client, "A silent line.")
    video = upload(client, video, clip, "footage").json()
    video = upload(client, video, clip, "music", "song.mp4").json()  # a film cannot be music
    assert video["assets"][1]["role"] == "footage"
    scenes = [
        {"visual": "asset", "asset_id": video["assets"][0]["id"], "clip_sound": True},
        {"visual": "card", "heading": "The end"},
    ]
    style = {**video["style"], "voice": "none", "transition": transition}
    video = save(client, video, scenes=scenes, style=style)
    video = render(client, video)
    assert video["job"]["status"] == "done", video["job"]
    assert video["video"]["scenes"][0]["seconds"] == pytest.approx(1.5, abs=0.1)
    assert video["video"]["seconds"] == pytest.approx(4.5, abs=0.2)


def test_render_can_be_stopped_and_nothing_else_changes_meanwhile(client, comfy, monkeypatch):
    server = comfy(history="waiting")
    waiting = threading.Event()
    status = engine.Engine._wait

    def wait(self, *args):
        waiting.set()
        return status(self, *args)

    monkeypatch.setattr(engine.Engine, "_wait", wait)
    video = new_video(client)
    video = with_clips(client, plan(client, video).json())
    video = save(client, video, style={**video["style"], "voice": "none"})
    route = f"/v1/videos/{video['id']}"
    assert client.post(f"{route}/render").status_code == 202
    assert client.post(f"{route}/render").status_code == 409
    assert client.post(f"{route}/delete", json={}).status_code == 409
    wipe = client.post("/v1/saved-data/delete", json={"confirm": "delete all saved content"})
    assert wipe.status_code == 409
    assert waiting.wait(20)
    assert client.post(f"{route}/render/cancel", json={}).status_code == 200
    job = finished(client, video)["job"]
    assert job["status"] == "cancelled", job
    assert "/api/interrupt" in server.calls
    wipe = client.post("/v1/saved-data/delete", json={"confirm": "delete all saved content"})
    assert wipe.json()["videos"] == 1
    assert client.get("/v1/videos").json() == {"videos": []}


def test_interrupted_render_is_reported_after_a_restart(client):
    video = new_video(client)
    store = get_videos().store
    store.set_job(video["id"], {"status": "running", "percent": 40, "message": "Voice"})
    store.recover()
    job = client.get(f"/v1/videos/{video['id']}").json()["job"]
    assert job["status"] == "failed" and "closed during this render" in job["message"]


def test_render_needs_scenes_and_a_voice(client):
    video = new_video(client)
    assert client.post(f"/v1/videos/{video['id']}/render").status_code == 422
    video = plan(client, video).json()
    video = render(client, video)
    assert video["job"]["status"] == "failed" and "Install the voice" in video["job"]["message"]


def test_api_key_protects_videos(client, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_API_KEY", "test-key")
    for path in ("/v1/videos", "/v1/video-tools"):
        assert client.get(path).status_code == 401
    upload_path = "/v1/videos/vid-" + "0" * 32 + "/assets?name=a.jpg"
    assert client.post(upload_path, content=b"x").status_code == 401


def test_scene_text_becomes_one_line():
    assert Scene(narration=" a\n b ").narration == "a b"


# --- automatic checks -----------------------------------------------------------------------


def verdict(score, problem="", fix=""):
    return json.dumps({"score": score, "problems": [problem] if problem else [], "fix": fix})


def make_all(client, video, **body):
    reply = client.post(f"/v1/videos/{video['id']}/auto", json=body)
    assert reply.status_code == 202, reply.text
    return finished(client, video)


def test_one_request_goes_from_topic_to_a_checked_video(client, speech, picture, comfy, monkeypatch):
    server = comfy()
    looks = []

    def answer(prompt):
        if "spoken script" in prompt:
            return SCRIPT
        if "You direct" in prompt:
            return json.dumps({"review": ["Good"], "scenes": [
                {"n": 1, "visual": "presenter", "asset": "A1"},
                {"n": 2, "visual": "generate", "asset": "A1", "prompt": "a hive"},
                {"n": 3, "visual": "generate", "prompt": "a meadow"}]})
        looks.append(prompt)
        # The first picture of the hive is wrong; everything after it is right.
        if "a hive" in prompt and "four moments" not in prompt and len(looks) == 1:
            return verdict(3, "no hive visible", "A wooden hive stands in the center.")
        return verdict(9)

    model, _ = connect_model(client, monkeypatch, answer, vision=True)
    monkeypatch.setattr(voice, "installed", lambda _folder: True)
    video = new_video(client, "")
    video = upload(client, video, picture, "person").json()
    video = make_all(client, video, model=model, check={"model": model})
    assert video["job"]["status"] == "done", video["job"]
    assert (video["script"], video["script_source"], video["review"]) == (SCRIPT, "ai", ["Good"])
    pictures = server.made("pictures")
    assert len(pictures) == 3 and len(server.made("clips")) == 3
    prompts = [g["positive"]["inputs"]["text"] for g in pictures]
    assert "A wooden hive stands in the center." in prompts[2]
    # The scene with the owner in it was drawn from their picture, and the meadow was not.
    assert ["image0" in g for g in pictures] == [True, False, True]
    assert all("start_image" in g["latent"]["inputs"] for g in server.made("clips")
               if "latent" in g)
    texts = [c["text"] for c in video["video"]["checks"] if c["ok"]]
    assert "3 of 3 AI clips match their scene" in texts
    assert [s["tries"] for s in video["video"]["scenes"]] == [1, 3, 2]
    # A second render repeats neither pictures, clips nor checks.
    before = len(looks), len(server.graphs)
    client.post(f"/v1/videos/{video['id']}/render", json={"check": {"model": model}})
    assert finished(client, video)["job"]["status"] == "done"
    assert (len(looks), len(server.graphs)) == before


def silent_plan(client, text="One short line."):
    video = new_video(client, text)
    video = with_clips(client, plan(client, video).json())
    return save(client, video, style={**video["style"], "voice": "none"})


def checked_render(client, video, model, **check):
    reply = client.post(
        f"/v1/videos/{video['id']}/render", json={"check": {"model": model, **check}}
    )
    assert reply.status_code == 202, reply.text
    return finished(client, video)


def test_retries_end_and_the_best_attempt_is_kept(client, comfy, monkeypatch):
    server = comfy()
    scores = iter([2, 5, 4, 3, 6, 1])
    model, _ = connect_model(
        client, monkeypatch, lambda _p: verdict(next(scores), "wrong bee"), vision=True)
    video = checked_render(client, silent_plan(client), model)
    assert video["job"]["status"] == "done", video["job"]
    assert (len(server.made("pictures")), len(server.made("clips"))) == (4, 2)
    fault = next(c for c in video["video"]["checks"] if "still has a fault" in c["text"])
    assert not fault["ok"] and "wrong bee" in fault["text"]
    # The clip starts from the picture with the highest score, the second one.
    kept = sorted(
        (json.loads(p.read_text())["score"], p.name.split(".")[0])
        for p in (get_videos().store.folder(video["id"]) / "work" / "notes").glob("*.json")
    )
    assert [score for score, _ in kept] == [1, 2, 3, 4, 5, 6]


def test_a_failing_checker_never_stops_the_video(client, comfy, monkeypatch):
    server = comfy()
    model, prompts = connect_model(client, monkeypatch, lambda _p: "looks nice!", vision=True)
    text = "One line here.\n\nSecond line here.\n\nThird line here."
    video = checked_render(client, silent_plan(client, text), model)
    assert video["job"]["status"] == "done", video["job"]
    assert len(prompts) == 2 and len(server.graphs) == 6
    assert any("3 AI clips could not be checked" in c["text"] for c in video["video"]["checks"])


def test_checks_share_one_spending_limit(client, comfy, monkeypatch):
    comfy()
    model, prompts = connect_model(
        client, monkeypatch, lambda _p: verdict(9), kind="openai", price=100, vision=True)
    video = silent_plan(client, "One line here.\n\nSecond line here.")
    route = f"/v1/videos/{video['id']}/render"
    video = checked_render(client, video, model, usd_cap="0.000001")
    assert video["job"]["status"] == "done" and prompts == []
    assert any("could not be checked" in c["text"] for c in video["video"]["checks"])
    blind, _ = connect_model(client, monkeypatch, [], kind="ollama")
    models = client.get("/v1/models").json()["models"]
    blind = next(m["id"] for m in models if m.get("local") and not m["synthetic"])
    assert client.post(route, json={"check": {"model": blind}}).status_code == 422


def test_auto_plans_by_itself_when_the_model_cannot(client, monkeypatch):
    model, prompts = connect_model(client, monkeypatch, lambda _p: "no plan")
    video = new_video(client, "One line here.")
    video = save(client, video, style={**video["style"], "voice": "none"})
    video = make_all(client, video, model=model)
    assert video["job"]["status"] == "done", video["job"]
    assert len(prompts) == 2 and "planned the scenes by itself" in video["review"][0]
    empty = new_video(client, "")
    assert client.post(f"/v1/videos/{empty['id']}/auto", json={}).status_code == 422


def test_auto_reports_a_writing_failure(client, monkeypatch):
    model, _ = connect_model(client, monkeypatch, lambda _p: "<think>hm</think>")
    video = make_all(client, new_video(client, ""), model=model)
    assert video["job"]["status"] == "failed" and "no script" in video["job"]["message"]
