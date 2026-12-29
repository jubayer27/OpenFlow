"""Videos (CF-184): guided setup of the AI clips, moving pictures, and the brand kit."""

import hashlib
import io
import sys
import time

import httpx
import pytest
from PIL import Image

from computeflow.api import get_videos
from computeflow.video import engine, setup
from computeflow.video.engine import Cancelled, EngineError
from computeflow.video.projects import BRAND_ID
from computeflow.video.studio import VideoService
from tests.test_cf183_videos import (  # noqa: F401
    FakeComfy,
    chrome,
    client,
    clip,
    comfy,
    finished,
    new_video,
    picture,
    plan,
    render,
    save,
    upload,
    with_clips,
)

NVIDIA = {"kind": "nvidia", "name": "NVIDIA GeForce RTX 3090", "graphics_gb": 24.0, "memory_gb": 62.6}
APPLE = {"kind": "apple", "name": "Apple M3", "graphics_gb": 36.0, "memory_gb": 36.0}
NOTHING = {"kind": "other", "name": "", "graphics_gb": 0.0, "memory_gb": 16.0}


def never():
    return False


# --- what fits ------------------------------------------------------------------------------


@pytest.mark.parametrize(("computer", "choice"), [
    (NVIDIA, "high"),
    ({**NVIDIA, "memory_gb": 31.2}, "standard"),
    ({**NVIDIA, "graphics_gb": 8.0, "memory_gb": 15.6}, "pictures"),
    ({**NVIDIA, "graphics_gb": 4.0}, None),
    (APPLE, "pictures"),
    ({**APPLE, "graphics_gb": 16.0, "memory_gb": 16.0}, None),
    (NOTHING, None),
])
def test_recommendation_fits_the_computer(computer, choice):
    assert setup.recommended(computer) == choice


def test_every_file_has_a_size_a_hash_and_an_address():
    files = {item for apple in (False, True) for items in engine.needs(apple).values() for item in items}
    assert {name for _, name in files} == set(setup.WEIGHTS)
    for item in files:
        size, digest = setup.WEIGHTS[item[1]]
        assert size > 1e8 and len(digest) == 64 and int(digest, 16)
        assert engine.download_url(item).endswith(item[1])


def test_macs_get_no_fp8_files():
    names = [name for items in engine.needs(True).values() for _, name in items]
    assert names and not any("fp8" in name for name in names)
    graph = engine.for_apple(engine.standard_graph("A bee, fp8", (480, 832), 81, 1, "bee.png"))
    assert graph["clip"]["inputs"]["clip_name"] == "umt5_xxl_fp16.safetensors"
    assert "fp8" not in str(graph).replace("A bee, fp8", "")


def test_page_shows_choices_and_the_download_size(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(setup, "this_computer", lambda: APPLE)
    found = client.get("/v1/video-tools").json()["setup"]
    assert found["possible"] and found["installs_engine"] and found["recommended"] == "pictures"
    assert [c["id"] for c in found["choices"]] == ["pictures", "standard"]
    small, large = (c["download_gb"] for c in found["choices"])
    assert 16 < small < 18 and 39 < large < 41
    assert found["speech"]["fits"] is False


def test_setup_needs_a_graphics_card(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(setup, "this_computer", lambda: NOTHING)
    reply = client.post("/v1/video-tools/setup", json={"choice": "pictures"})
    assert reply.status_code == 422 and "NVIDIA" in reply.json()["detail"]


# --- downloads ------------------------------------------------------------------------------


MB = 1 << 20
ITEM = ("vae", "flux2-vae.safetensors")


@pytest.fixture
def weight(monkeypatch):
    data = bytes(range(256)) * 20_000
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setitem(setup.WEIGHTS, ITEM[1], (len(data), digest))
    monkeypatch.setattr(setup.time, "sleep", lambda _s: None)
    return data


class Shelf:
    """A download server that can break off, ignore ranges, or name another hash."""

    def __init__(self, data, breaks=(), ranges=True, etag=None):
        self.data, self.breaks, self.ranges, self.etag = data, list(breaks), ranges, etag
        self.asked = []

    def __call__(self, request):
        wanted = request.headers.get("range")
        self.asked.append(wanted)
        begin = int(wanted[6:-1]) if wanted and self.ranges else 0
        body = self.data[begin:]
        headers = {"x-linked-etag": f'"{self.etag}"'} if self.etag else {}

        def stream():
            if self.breaks:
                yield body[: self.breaks.pop(0)]
                raise httpx.ReadError("lost")
            yield body

        return httpx.Response(206 if begin else 200, headers=headers, content=stream())


def test_a_broken_download_goes_on_where_it_was(tmp_path, weight):
    shelf, seen = Shelf(weight, breaks=[MB, 2 * MB]), []
    setup.fetch_weight(ITEM, tmp_path, seen.append, never, httpx.MockTransport(shelf))
    assert (tmp_path / ITEM[1]).read_bytes() == weight
    assert shelf.asked == [None, f"bytes={MB}-", f"bytes={3 * MB}-"]
    assert seen == sorted(seen) and not (tmp_path / f"{ITEM[1]}.part").exists()


def test_a_stopped_download_is_resumed_later(tmp_path, weight):
    first = Shelf(weight, breaks=[MB])
    stop = {"now": False}

    def progress(_count):
        stop["now"] = True

    with pytest.raises(Cancelled):
        setup.fetch_weight(ITEM, tmp_path, progress, lambda: stop["now"], httpx.MockTransport(first))
    assert setup.begun(tmp_path / ITEM[1]) == MB
    again = Shelf(weight)
    setup.fetch_weight(ITEM, tmp_path, lambda _c: None, never, httpx.MockTransport(again))
    assert again.asked == [f"bytes={MB}-"] and (tmp_path / ITEM[1]).read_bytes() == weight


def test_a_server_without_ranges_starts_over(tmp_path, weight):
    shelf = Shelf(weight, breaks=[MB], ranges=False)
    setup.fetch_weight(ITEM, tmp_path, lambda _c: None, never, httpx.MockTransport(shelf))
    assert (tmp_path / ITEM[1]).read_bytes() == weight


def test_a_wrong_or_changed_file_is_never_kept(tmp_path, weight):
    wrong = httpx.MockTransport(Shelf(weight[:-1] + b"x"))
    with pytest.raises(EngineError, match="does not match"):
        setup.fetch_weight(ITEM, tmp_path, lambda _c: None, never, wrong)
    assert list(tmp_path.iterdir()) == []
    changed = Shelf(weight, etag="0" * 64)
    with pytest.raises(EngineError, match="changed by its publisher"):
        setup.fetch_weight(ITEM, tmp_path, lambda _c: None, never, httpx.MockTransport(changed))
    assert len(changed.asked) == 1 and list(tmp_path.iterdir()) == []


def test_giving_up_keeps_the_part(tmp_path, weight):
    offline = httpx.MockTransport(lambda _r: httpx.Response(503))
    with pytest.raises(EngineError, match="goes on where it was"):
        setup.fetch_weight(ITEM, tmp_path, lambda _c: None, never, offline)


# --- the setup button -----------------------------------------------------------------------


def wait_for_setup(client):  # noqa: F811
    for _ in range(200):
        tools = client.get("/v1/video-tools").json()
        job = tools["setup"]["job"]
        if job is None or job["status"] != "running":
            return tools
        time.sleep(0.02)
    raise AssertionError(job)


@pytest.fixture
def small_files(monkeypatch):
    """Every model file becomes its own name, so that a whole setup takes no time."""
    for _, name in {i for a in (False, True) for v in engine.needs(a).values() for i in v}:
        data = name.encode()
        monkeypatch.setitem(setup.WEIGHTS, name, (len(data), hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(setup, "SPARE_BYTES", 0)
    fetched = []
    real = setup.fetch_weight

    def fetch(item, folder, progress, cancelled):
        fetched.append(item[1])
        real(item, folder, progress, cancelled, httpx.MockTransport(
            lambda request: httpx.Response(200, content=request.url.path.rsplit("/", 1)[1].encode())))

    monkeypatch.setattr(setup, "fetch_weight", fetch)
    return fetched


SERVER = '''
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(sys.argv).encode())
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
'''


@pytest.fixture
def program(monkeypatch):
    """A small web server in place of ComfyUI and its Python environment."""

    def install(self, _cancelled, _transport=None):
        self.program.mkdir(parents=True)
        (self.program / "main.py").write_text(SERVER)
        (self.venv / "bin").mkdir(parents=True)
        (self.venv / "bin/python").symlink_to(sys.executable)
        (self.venv / "ready").touch()

    monkeypatch.setattr(setup.OwnEngine, "install", install)
    monkeypatch.setattr(setup, "program_bytes", lambda _computer: 0)


def test_one_button_installs_the_engine_and_the_models(client, monkeypatch, small_files, program):  # noqa: F811
    monkeypatch.setattr(setup, "this_computer", lambda: APPLE)
    assert client.post("/v1/video-tools/setup", json={"choice": "pictures"}).status_code == 202
    tools = wait_for_setup(client)
    assert tools["setup"]["job"] is None, tools["setup"]["job"]
    assert tools["managed"] and tools["quality"] == "pictures"
    assert tools["engine"]["abilities"]["picture"]["ready"]
    assert not tools["engine"]["abilities"]["standard"]["ready"]
    assert set(small_files) == {"flux-2-klein-4b.safetensors", "qwen_3_4b.safetensors", "flux2-vae.safetensors"}
    # A larger choice only fetches what is new.
    small_files.clear()
    client.post("/v1/video-tools/setup", json={"choice": "standard"})
    tools = wait_for_setup(client)
    assert tools["quality"] == "standard" and len(small_files) == 3
    removed = client.post("/v1/video-tools/setup/remove").json()
    assert not removed["managed"] and not get_videos().own_engine.root.exists()


def test_a_full_disk_is_named_before_the_download(client, monkeypatch, small_files, program):  # noqa: F811
    monkeypatch.setattr(setup, "this_computer", lambda: APPLE)
    monkeypatch.setattr(setup, "SPARE_BYTES", 10**18)
    client.post("/v1/video-tools/setup", json={"choice": "pictures"})
    job = wait_for_setup(client)["setup"]["job"]
    assert job["status"] == "failed" and "free space" in job["message"] and small_files == []


def test_the_owners_comfyui_gets_the_files_in_its_own_folders(client, monkeypatch, tmp_path, small_files):  # noqa: F811
    folders = {name: tmp_path / "theirs" / name for name in ("diffusion_models", "text_encoders", "vae")}
    for folder in folders.values():
        folder.mkdir(parents=True)

    def server(request):
        path = request.url.path
        if path == "/api/system_stats":
            return httpx.Response(200, json={"system": {"ram_total": 64 * 2**30}, "devices": [
                {"name": "cuda:0 RTX", "type": "cuda", "vram_total": 12 * 2**30}]})
        if path == "/api/experiment/models":
            return httpx.Response(200, json=[{"name": n, "folders": [str(f)]} for n, f in folders.items()])
        name = path.rsplit("/", 1)[1]
        there = folders[name].iterdir() if name in folders else ()
        return httpx.Response(200, json=[f.name for f in there])

    monkeypatch.setattr(
        VideoService, "engine", lambda _s: engine.Engine(engine.DEFAULT_URL, httpx.MockTransport(server)))
    found = client.get("/v1/video-tools").json()["setup"]
    assert found["recommended"] == "standard" and not found["installs_engine"]
    client.post("/v1/video-tools/setup", json={"choice": "pictures"})
    tools = wait_for_setup(client)
    assert tools["setup"]["job"] is None and not tools["managed"]
    assert (folders["vae"] / "flux2-vae.safetensors").exists()
    assert not get_videos().own_engine.root.exists()


def test_own_engine_starts_privately_and_leaves_nothing(tmp_path, program, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_API_KEY", "secret")
    own = setup.OwnEngine(tmp_path / "engine")
    own.install(never)
    assert "COMPUTEFLOW_API_KEY" not in setup._environment()
    url = own.start(never)
    arguments = httpx.get(f"{url}/api/system_stats", trust_env=False).json()
    assert arguments[arguments.index("--listen") + 1] == "127.0.0.1" and "--offline" in arguments
    assert own.start(never) == url
    process = own._process
    (own.root / "data/input").mkdir()
    own.stop()
    assert process.poll() is not None and not (own.root / "data").exists() and own.url is None


def test_an_engine_that_stops_is_reported(tmp_path, program):
    own = setup.OwnEngine(tmp_path / "engine")
    own.install(never)
    (own.program / "main.py").write_text("raise SystemExit(1)")
    with pytest.raises(EngineError, match="did not start"):
        own.start(never)


# --- moving pictures ------------------------------------------------------------------------


def test_pictures_quality_makes_pictures_and_no_clips(client, comfy):  # noqa: F811
    server = comfy()
    assert client.put("/v1/video-tools", json={"quality": "pictures"}).json()["quality"] == "pictures"
    video = new_video(client, "One line here.")
    video = with_clips(client, plan(client, video).json())
    video = save(client, video, style={**video["style"], "voice": "none"})
    render(client, video)
    video = finished(client, video)
    assert video["job"]["status"] == "done", video["job"]
    assert video["video"]["scenes"][0]["how"] == "drawn"
    assert server.made("pictures") and not server.made("clips")
    drawn = server.made("pictures")[0]
    assert (drawn["latent"]["inputs"]["width"], drawn["latent"]["inputs"]["height"]) == (864, 1536)
    assert not any("text cards" in check["text"] for check in video["video"]["checks"])


def test_missing_clip_model_still_gives_ai_pictures(client, comfy):  # noqa: F811
    missing = {name for ability in ("standard", "high") for _, name in engine.NEEDS[ability]}
    server = comfy(missing=missing)
    video = new_video(client, "One line here.")
    video = with_clips(client, plan(client, video).json())
    video = save(client, video, style={**video["style"], "voice": "none"})
    render(client, video)
    assert finished(client, video)["video"]["scenes"][0]["how"] == "drawn"
    assert not server.made("clips")


# --- brand kit ------------------------------------------------------------------------------


def logo(color):
    data = io.BytesIO()
    Image.new("RGB", (200, 100), color).save(data, "PNG")
    return data.getvalue()


def send(client, video_id, data, name, role):  # noqa: F811
    reply = client.post(f"/v1/videos/{video_id}/assets", params={"name": name, "role": role}, content=data)
    assert reply.status_code == 201, reply.text
    return reply.json()


def test_new_videos_start_with_the_brand_kit(client):  # noqa: F811
    kit = client.get(f"/v1/videos/{BRAND_ID}").json()
    assert kit["id"] == BRAND_ID and kit["revision"] == 0
    kit = send(client, BRAND_ID, logo("red"), "logo.png", "logo")
    save(client, kit, style={**kit["style"], "accent": "#112233", "voice": "bm_george"})
    video = client.post("/v1/videos?brand=true", json={"topic": "Bees"}).json()
    assert [a["role"] for a in video["assets"]] == ["logo"]
    assert video["style"]["accent"] == "#112233" and video["style"]["voice"] == "bm_george"
    # A voice of another language would misread the script.
    spanish = client.post("/v1/videos?brand=true", json={"topic": "Bees", "language": "Spanish"}).json()
    assert spanish["style"]["voice"] == "ef_dora"
    assert client.post("/v1/videos", json={"topic": "Bees"}).json()["assets"] == []
    # The kit is no video, and removing its file leaves the videos alone.
    assert BRAND_ID not in {v["id"] for v in client.get("/v1/videos").json()["videos"]}
    kit = client.get("/v1/video-brand").json()
    client.post(f"/v1/videos/{BRAND_ID}/assets/{kit['assets'][0]['id']}/delete", json={})
    file = client.get(f"/v1/videos/{video['id']}/assets/{video['assets'][0]['id']}/file")
    assert file.status_code == 200 and len(file.content) > 100
    assert client.post(f"/v1/videos/{BRAND_ID}/render").status_code == 422


def test_a_video_can_teach_the_brand_kit(client):  # noqa: F811
    video = new_video(client)
    send(client, video["id"], logo("red"), "logo.png", "logo")
    send(client, video["id"], logo("green"), "me.png", "person")
    send(client, video["id"], logo("blue"), "shoe.png", "product")
    route = f"/v1/videos/{video['id']}/keep"
    assert sorted(a["name"] for a in client.post(route).json()["assets"]) == ["logo.png", "me.png"]
    assert len(client.post(route).json()["assets"]) == 2
    other = new_video(client)
    send(client, other["id"], logo("black"), "new.png", "logo")
    kit = client.post(f"/v1/videos/{other['id']}/keep").json()
    assert sorted(a["name"] for a in kit["assets"]) == ["me.png", "new.png"]


def test_delete_all_also_forgets_the_brand_kit(client):  # noqa: F811
    send(client, client.get("/v1/video-brand").json()["id"], logo("red"), "logo.png", "logo")
    new_video(client)
    wipe = client.post("/v1/saved-data/delete", json={"confirm": "delete all saved content"})
    assert wipe.json()["videos"] == 1
    assert client.get("/v1/video-brand").json()["assets"] == []
