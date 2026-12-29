"""One-button setup of the AI clips: check this computer, install ComfyUI, download the models.

ComfyUI (GPL-3.0) stays a separate program in its own folder and Python environment. OpenFlow
starts it for a render and stops it afterwards. Sources checked 2026-12-29.
"""

import gzip
import hashlib
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from computeflow.video import engine
from computeflow.video.engine import Cancelled, Engine, EngineError

COMFY_VERSION = "0.50.0"
_COMFY_URL = "https://codeload.github.com/Comfy-Org/ComfyUI/tar.gz/refs/tags/v" + COMFY_VERSION
# Of the unpacked archive, because GitHub may compress the same files differently one day.
_COMFY_SHA256 = "516cc719d321098bc2f1880f6ff622472b8d83730efdcaae0a971a677318b176"
# Python packages published after this day are not used, so that an install stays repeatable.
_PACKAGES_UNTIL = "2026-12-29T00:00:00Z"
_PYTHON = "3.12"
START_SECONDS = 300
SPARE_BYTES = 5_000_000_000
RETRIES = 6

# Exact size and SHA-256 of every model file, from the file lists on huggingface.co.
WEIGHTS = {
    "wan2.2_ti2v_5B_fp16.safetensors": (
        9_999_658_848, "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e"),
    "wan2.2_vae.safetensors": (
        1_409_400_960, "e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156"),
    "wan_2.1_vae.safetensors": (
        253_815_318, "2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b"),
    "umt5_xxl_fp8_e4m3fn_scaled.safetensors": (
        6_735_906_897, "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68"),
    "umt5_xxl_fp16.safetensors": (
        11_366_399_385, "7b8850f1961e1cf8a77cca4c964a358d303f490833c6c087d0cff4b2f99db2af"),
    "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors": (
        14_293_923_632, "cad711ae211c8b23455ec68cd6a190a33a3d874234a77eb57266d73f8f0e6c9f"),
    "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors": (
        14_293_923_632, "e71b96d7c82e638694c5e7fb98fac4bfb0e4ddc5fbbb4b1df40da8f0f1278a97"),
    "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors": (
        14_294_742_832, "6122e79d55e0f235698d11d657f3b196c5273c830da00b2b013c5a048d5e6a42"),
    "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors": (
        14_294_742_832, "5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e"),
    "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors": (
        1_226_977_424, "698321cb86bd30c4af06c9b84e656a1048c8cb54e06d50694536fb5de37fde41"),
    "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors": (
        1_226_977_424, "ec95216e614b3c132c11bfb387b11feedf62163150ccc9068bca8a189771e75a"),
    "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors": (
        1_226_977_424, "d176c808d6fc461999b68e321efcb7501b20b8c3797523ed0df14f7d1deff11e"),
    "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors": (
        1_226_977_424, "024f21de095bc8fad9809ded3e9e49a2e170dcf27075da8145ba7d60d8aab7f9"),
    "wan2.2_s2v_14B_fp8_scaled.safetensors": (
        16_394_832_474, "140e75af5534ac3d91e710d9df756f7032addd64b341ba2c1c70e3e6da9aa216"),
    "wav2vec2_large_english_fp16.safetensors": (
        630_997_322, "f0017a43ea57ef6b3d4866be607844bbd8cada6d30966f7d70044ed0d63d3f9e"),
    "flux-2-klein-4b-fp8.safetensors": (
        4_070_624_520, "97ed34fe0567e436200f2faee3939b88f2b5d99f8af2a4dc16532c4245c0ccb6"),
    "flux-2-klein-4b.safetensors": (
        7_751_105_712, "ec3d4e733a771f61c052fb4856c48b336c55eaf2c65487c2a1faeb9bbda7a343"),
    "qwen_3_4b.safetensors": (
        8_044_982_048, "6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a"),
    "flux2-vae.safetensors": (
        336_213_556, "d64f3a68e1cc4f9f4e29b6e0da38a0204fe9a49f2d4053f0ec1fa1ca02f9c4b5"),
}

# What each choice on the page installs.
CHOICES = {
    "pictures": ("picture",),
    "standard": ("picture", "standard"),
    "high": ("picture", "high"),
}

Progress = Callable[[int], None]


# --- this computer ------------------------------------------------------------------------


def _output(*command: str) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def this_computer() -> dict:
    """The graphics card and memory. Macs share one memory between processor and graphics."""
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    if sys.platform == "darwin":
        name = _output("sysctl", "-n", "machdep.cpu.brand_string") or "Mac"
        kind = "apple" if platform.machine() == "arm64" else "other"
        return {"kind": kind, "name": name, "graphics_gb": round(memory, 1), "memory_gb": round(memory, 1)}
    card = _output("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits")
    try:
        name, size = card.splitlines()[0].rsplit(",", 1)
        return {"kind": "nvidia", "name": name.strip(), "graphics_gb": round(int(size) / 1024, 1),
                "memory_gb": round(memory, 1)}
    except (IndexError, ValueError):
        return {"kind": "other", "name": "", "graphics_gb": 0.0, "memory_gb": round(memory, 1)}


def fitting(computer: dict) -> dict[str, bool]:
    """Which choices fit. Measured memory needs are listed in docs/VIDEO_STUDIO.md."""
    card, memory = computer["graphics_gb"], computer["memory_gb"]
    if computer["kind"] == "apple":
        # FP8 files do not run on Apple graphics, and the 14B model takes hours there.
        return {"pictures": memory >= 17, "standard": memory >= 31, "high": False, "speech": False}
    if computer["kind"] == "nvidia":
        return {
            "pictures": card >= 7.5, "standard": card >= 7.5 and memory >= 23,
            "high": card >= 22 and memory >= 46, "speech": card >= 15 and memory >= 30,
        }
    return {"pictures": False, "standard": False, "high": False, "speech": False}


def recommended(computer: dict) -> str | None:
    fits = fitting(computer)
    if computer["kind"] == "apple":
        return "pictures" if fits["pictures"] else None
    return next((name for name in ("high", "standard", "pictures") if fits[name]), None)


def files_for(choice: str, speech: bool, apple: bool) -> list[tuple[str, str]]:
    needs = engine.needs(apple)
    wanted = [*CHOICES[choice], *(["speech"] if speech else [])]
    return list(dict.fromkeys(item for name in wanted for item in needs.get(name, ())))


# --- downloads ----------------------------------------------------------------------------


def program_bytes(computer: dict) -> int:
    """About what ComfyUI and its Python packages download. The NVIDIA libraries are large."""
    return 1_000_000_000 if computer["kind"] == "apple" else 3_500_000_000


def complete(path: Path) -> bool:
    return path.is_file() and path.stat().st_size == WEIGHTS[path.name][0]


def begun(path: Path) -> int:
    part = path.with_name(path.name + ".part")
    return part.stat().st_size if part.is_file() else 0


def fetch_weight(
    item: tuple[str, str],
    folder: Path,
    progress: Progress,
    cancelled: Callable[[], bool],
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Download one model file. A stopped download goes on where it was."""
    name = item[1]
    size, digest = WEIGHTS[name]
    target, part = folder / name, folder / f"{name}.part"
    if complete(target):
        progress(size)
        return
    seen, count = hashlib.sha256(), 0
    if part.exists():
        if part.stat().st_size > size:
            part.unlink()
        else:
            with part.open("rb") as begun:
                while chunk := begun.read(1 << 24):
                    if cancelled():
                        raise Cancelled
                    seen.update(chunk)
                    count += len(chunk)
                    progress(count)
    failures = 0
    with httpx.Client(
        follow_redirects=True, timeout=httpx.Timeout(60, connect=20), transport=transport
    ) as client:
        while count < size:
            before = count
            try:
                headers = {"Range": f"bytes={count}-"} if count else {}
                with client.stream("GET", engine.download_url(item), headers=headers) as reply:
                    if reply.status_code in (401, 403, 404):
                        raise EngineError(f"{name} is not offered at its official address any more")
                    reply.raise_for_status()
                    _same_file(reply, name, digest)
                    if count and reply.status_code != 206:
                        seen, count, before = hashlib.sha256(), 0, 0
                    with part.open("ab" if count else "wb") as out:
                        for chunk in reply.iter_bytes(1 << 20):
                            if cancelled():
                                raise Cancelled
                            count += len(chunk)
                            if count > size:
                                break
                            out.write(chunk)
                            seen.update(chunk)
                            progress(count)
                if count == before:
                    raise httpx.ReadError("no data")
                if count > size:
                    break
            except httpx.HTTPError as error:
                failures = 1 if count > before else failures + 1
                if failures >= RETRIES:
                    raise EngineError(
                        "The download stopped. Check that you are online and press the button "
                        "again; it goes on where it was."
                    ) from error
                for _ in range(2 ** min(failures, 4) * 2):
                    if cancelled():
                        raise Cancelled from None
                    time.sleep(0.5)
    if count != size or seen.hexdigest() != digest:
        part.unlink(missing_ok=True)
        raise EngineError(f"{name} does not match the published file, so it was removed. Try again.")
    os.replace(part, target)


def _same_file(reply: httpx.Response, name: str, digest: str) -> None:
    """Hugging Face names the SHA-256 before the download. A changed file is not worth 14 GB."""
    for step in (*reply.history, reply):
        offered = step.headers.get("x-linked-etag", "").strip('"')
        if re.fullmatch(r"[0-9a-f]{64}", offered) and offered != digest:
            raise EngineError(f"{name} was changed by its publisher. Update OpenFlow first.")


# --- ComfyUI ------------------------------------------------------------------------------


def find_uv() -> str | None:
    known = [Path.home() / ".local/bin/uv", Path.home() / ".cargo/bin/uv",
             Path("/opt/homebrew/bin/uv"), Path("/usr/local/bin/uv")]
    return shutil.which("uv") or next((str(path) for path in known if path.is_file()), None)


def _environment() -> dict[str, str]:
    """ComfyUI needs no OpenFlow setting and no key of the owner."""
    kept = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "LD_LIBRARY_PATH", "SSL_CERT_FILE",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
    env = {key: value for key, value in os.environ.items()
           if key in kept or key.startswith(("CUDA_", "NVIDIA_", "UV_", "LC_"))}
    # A few operations have no Apple graphics version yet.
    return {**env, "PYTORCH_ENABLE_MPS_FALLBACK": "1"}


class OwnEngine:
    """The ComfyUI that OpenFlow installs, starts and stops."""

    def __init__(self, root: Path):
        self.root = root
        self.program = root / f"ComfyUI-{COMFY_VERSION}"
        self.venv = root / f"python-{COMFY_VERSION}"
        self.models = root / "models"
        self.log = root / "comfyui.log"
        self._pid = root / "running.pid"
        self._process: subprocess.Popen | None = None
        self.url: str | None = None

    @property
    def installed(self) -> bool:
        return (self.venv / "ready").is_file() and (self.program / "main.py").is_file()

    def files(self) -> dict[str, set[str]]:
        """Complete model files by folder."""
        return {
            folder.name: {f.name for f in folder.iterdir() if f.name in WEIGHTS and complete(f)}
            for folder in (self.models.iterdir() if self.models.is_dir() else ()) if folder.is_dir()
        }

    def status(self, computer: dict) -> dict:
        """What it can do, read from the disk. It only runs during a render."""
        return {
            "url": self.url or "", "this_computer": True, "connected": True,
            "version": COMFY_VERSION, "device": computer["name"],
            "memory_gb": computer["graphics_gb"], "apple": computer["kind"] == "apple", "graphics": computer["kind"] != "other",
            "abilities": engine.abilities(self.files(), computer["kind"] == "apple"),
        }

    def install(self, cancelled: Callable[[], bool], transport: httpx.BaseTransport | None = None) -> None:
        if self.installed:
            return
        uv = find_uv()
        if uv is None:
            raise EngineError("Install uv first (https://docs.astral.sh/uv/), then try again.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not (self.program / "main.py").is_file():
            self._unpack(transport)
        shutil.rmtree(self.venv, ignore_errors=True)
        self._command([uv, "venv", "--quiet", "--python", _PYTHON, self.venv], cancelled)
        self._command(
            [uv, "pip", "install", "--quiet", "--python", self.venv / "bin/python",
             "--exclude-newer", _PACKAGES_UNTIL, "-r", self.program / "requirements.txt"],
            cancelled,
        )
        (self.venv / "ready").touch()

    def _unpack(self, transport: httpx.BaseTransport | None) -> None:
        packed, plain = self.root / "comfyui.tar.gz", self.root / "comfyui.tar"
        fresh = self.root / "unpacking"
        try:
            with (
                httpx.Client(timeout=60, follow_redirects=True, transport=transport) as client,
                client.stream("GET", _COMFY_URL) as reply,
                packed.open("wb") as out,
            ):
                reply.raise_for_status()
                for chunk in reply.iter_bytes():
                    out.write(chunk)
            seen = hashlib.sha256()
            with gzip.open(packed) as source, plain.open("wb") as out:
                while chunk := source.read(1 << 20):
                    seen.update(chunk)
                    out.write(chunk)
            if seen.hexdigest() != _COMFY_SHA256:
                raise EngineError("The ComfyUI download does not match the published version")
            shutil.rmtree(fresh, ignore_errors=True)
            with tarfile.open(plain) as archive:
                archive.extractall(fresh, filter="data")
            shutil.rmtree(self.program, ignore_errors=True)
            os.replace(fresh / f"ComfyUI-{COMFY_VERSION}", self.program)
        except (httpx.HTTPError, gzip.BadGzipFile, EOFError, tarfile.TarError) as error:
            raise EngineError(
                "ComfyUI could not be downloaded. Check that you are online and try again."
            ) from error
        finally:
            for path in (packed, plain):
                path.unlink(missing_ok=True)
            shutil.rmtree(fresh, ignore_errors=True)

    def _command(self, command: list, cancelled: Callable[[], bool]) -> None:
        with (self.root / "install.log").open("w") as log:
            process = subprocess.Popen(
                [str(part) for part in command], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                env=_environment(), cwd=self.root,
            )
            while process.poll() is None:
                if cancelled():
                    process.terminate()
                    process.wait()
                    raise Cancelled
                time.sleep(0.3)
        if process.returncode:
            raise EngineError(
                "ComfyUI could not be installed. Check that you are online and that the disk has "
                f"space. Details are in {self.root / 'install.log'}"
            )

    def start(self, cancelled: Callable[[], bool]) -> str:
        """Run it on a free port that only this computer can reach, and return its address."""
        if self._process and self._process.poll() is None and self.url:
            return self.url
        self._end_leftover()
        data = self.root / "data"
        self.models.mkdir(mode=0o700, exist_ok=True)
        data.mkdir(mode=0o700, exist_ok=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with self.log.open("w") as log:
            self._process = subprocess.Popen(
                [str(self.venv / "bin/python"), str(self.program / "main.py"),
                 "--listen", "127.0.0.1", "--port", str(port), "--disable-auto-launch",
                 "--offline", "--disable-all-custom-nodes", "--disable-metadata",
                 "--base-directory", str(data), "--models-directory", str(self.models)],
                stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=_environment(), cwd=self.program,
            )
        self._pid.write_text(str(self._process.pid))
        url = f"http://127.0.0.1:{port}"
        end = time.monotonic() + START_SECONDS
        while time.monotonic() < end:
            if cancelled():
                self.stop()
                raise Cancelled
            if self._process.poll() is not None:
                break
            if Engine(url).answers():
                self.url = url
                return url
            time.sleep(0.5)
        self.stop()
        raise EngineError(f"The video engine did not start. Details are in {self.log}")

    def stop(self) -> None:
        process, self._process, self.url = self._process, None, None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        self._pid.unlink(missing_ok=True)
        # It keeps copies of the owner's pictures and of every clip.
        shutil.rmtree(self.root / "data", ignore_errors=True)

    def _end_leftover(self) -> None:
        """After a crash, the engine of the last run could still hold the graphics memory."""
        try:
            pid = int(self._pid.read_text())
        except (OSError, ValueError):
            return
        if str(self.program / "main.py") in _output("ps", "-ww", "-o", "command=", "-p", str(pid)):
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
        self._pid.unlink(missing_ok=True)

    def remove(self) -> None:
        self.stop()
        if self.root.is_dir():
            shutil.rmtree(self.root)
