"""Draws the motion graphics: a page of our own in a headless Chrome, one picture per frame.

Chrome (BSD licence) is asked for frame n, shows exactly that moment, and hands back the picture.
The same scene therefore always gives the same film, however slow the computer is. Chrome is
driven over two pipes, opens only local files, and cannot reach the network.
"""

import base64
import json
import os
import platform
import select
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Self

import httpx

from computeflow.video.engine import Cancelled
from computeflow.video.fetch import Refused, fetch
from computeflow.video.media import MediaError

# "Chrome for Testing", stable channel on 2026-12-29.
VERSION = "159.0.8154.112"
_BASE = f"https://storage.googleapis.com/chrome-for-testing-public/{VERSION}"
BUILDS = {
    "linux-arm64": (
        130_065_932, "c9133d3f2ab193c266b6b5611e65d30813c8168896e15d00440df4030757bd00"),
    "linux64": (131_970_436, "698e182d4e1144476a76e1453057a7cd8b4a5532270ff8813942df620b02a802"),
    "mac-arm64": (105_866_992, "8f64b835cbc04ab0a6f6cf014fcf5b1acd97bc386045e96d5e3d8fddc9714a54"),
    "mac-x64": (112_225_692, "07deeee4d25bd2e561f7c5c215dd777e0d691f2088956f73d473323a8d3075a8"),
}
PAGE = Path(__file__).parent / "stage" / "stage.html"
ANSWER_SECONDS = 60
# Chrome reads from descriptor 3 and writes to 4. They are set after the fork, away from threads.
_LAUNCH = (
    "import fcntl,os,sys;"
    "a,b=(fcntl.fcntl(int(n),fcntl.F_DUPFD,50) for n in sys.argv[1:3]);"
    "os.dup2(a,3);os.dup2(b,4);os.execv(sys.argv[3],sys.argv[3:])"
)


def build() -> str:
    arm = platform.machine() in ("arm64", "aarch64")
    if sys.platform == "darwin":
        return "mac-arm64" if arm else "mac-x64"
    return "linux-arm64" if arm else "linux64"


def program(folder: Path) -> Path:
    return folder / VERSION / f"chrome-headless-shell-{build()}" / "chrome-headless-shell"


def installed(folder: Path) -> bool:
    return program(folder).is_file()


def download_bytes() -> int:
    return BUILDS[build()][0]


def install(
    folder: Path,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
    transport: httpx.BaseTransport | None = None,
) -> None:
    if installed(folder):
        return
    name = build()
    size, digest = BUILDS[name]
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = folder / f"{name}.zip"
    fresh = Path(tempfile.mkdtemp(prefix="new-", dir=folder))
    try:
        fetch(f"{_BASE}/{name}/chrome-headless-shell-{name}.zip", archive, size, digest,
              progress, cancelled, transport)
        with zipfile.ZipFile(archive) as packed:
            for item in packed.infolist():
                path = Path(packed.extract(item, fresh))
                if mode := item.external_attr >> 16 & 0o777:
                    path.chmod(mode)
        # Older versions are not needed any more.
        for old in folder.iterdir():
            if old.is_dir() and old != fresh:
                shutil.rmtree(old, ignore_errors=True)
        os.replace(fresh, folder / VERSION)
    except Refused as error:
        raise MediaError(f"The graphics engine could not be downloaded. {error}") from error
    except (OSError, zipfile.BadZipFile) as error:
        raise MediaError("The graphics engine could not be installed. Check the free space.") from error
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(fresh, ignore_errors=True)


class Stage:
    """One Chrome with one page of the size of the video."""

    def __init__(self, folder: Path, size: tuple[int, int], cancelled: Callable[[], bool]):
        self.cancelled = cancelled
        self._profile = Path(tempfile.mkdtemp(prefix="openflow-stage-"))
        self._buffer = b""
        self._count = 0
        self._session: str | None = None
        read_there, self._out = os.pipe()
        self._in, write_there = os.pipe()
        command = [
            str(program(folder)), "--remote-debugging-pipe", f"--user-data-dir={self._profile}",
            f"--window-size={size[0]},{size[1]}", "--hide-scrollbars", "--mute-audio",
            "--force-color-profile=srgb", "--force-device-scale-factor=1", "--no-first-run",
            "--disable-background-networking", "--disable-component-update", "--disable-sync",
            "--host-resolver-rules=MAP * ~NOTFOUND", "--disable-gpu-vsync",
            "--disable-frame-rate-limit", "--use-mock-keychain", "--password-store=basic",
            "--disable-lcd-text", "--allow-file-access-from-files",
            # Chrome's own sandbox needs rights that containers and some Linux systems withhold.
            # The page is OpenFlow's, and pictures were decoded and saved again before.
            *(["--no-sandbox"] if sys.platform != "darwin" else []),
            "about:blank",
        ]
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", _LAUNCH, str(read_there), str(write_there),
                 *command],
                pass_fds=(read_there, write_there), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            os.close(self._out)
            os.close(self._in)
            shutil.rmtree(self._profile, ignore_errors=True)
            raise MediaError("The graphics engine could not start") from error
        finally:
            os.close(read_there)
            os.close(write_there)
        try:
            page = next(
                t for t in self._ask("Target.getTargets")["targetInfos"] if t["type"] == "page"
            )
            self._session = self._ask(
                "Target.attachToTarget", targetId=page["targetId"], flatten=True
            )["sessionId"]
            self._ask("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1],
                      deviceScaleFactor=1, mobile=False)
            self._ask("Page.enable")
            self._ask("Page.navigate", url=PAGE.as_uri())
            self._run("new Promise(done=>{const look=()=>window.stage?done(1):setTimeout(look,10);look()})")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_error) -> None:
        self.close()

    def close(self) -> None:
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        for pipe in (self._in, self._out):
            os.close(pipe)
        shutil.rmtree(self._profile, ignore_errors=True)

    def _send(self, method: str, **params) -> int:
        self._count += 1
        message = {"id": self._count, "method": method, "params": params}
        if self._session:
            message["sessionId"] = self._session
        data = json.dumps(message).encode() + b"\0"
        try:
            while data:
                data = data[os.write(self._out, data):]
        except OSError as error:
            raise MediaError("The graphics engine stopped. Make the video again.") from error
        return self._count

    def _answer(self, number: int) -> dict:
        end = time.monotonic() + ANSWER_SECONDS
        while True:
            while (cut := self._buffer.find(b"\0")) >= 0:
                message = json.loads(self._buffer[:cut])
                self._buffer = self._buffer[cut + 1 :]
                if message.get("id") == number:
                    if "error" in message:
                        raise MediaError(f"The graphics engine failed: {message['error']['message']}")
                    return message["result"]
            if self.cancelled():
                raise Cancelled
            if time.monotonic() > end:
                raise MediaError("The graphics engine did not answer. Make the video again.")
            if select.select([self._in], [], [], 0.5)[0]:
                chunk = os.read(self._in, 1 << 20)
                if not chunk:
                    raise MediaError("The graphics engine stopped. Make the video again.")
                self._buffer += chunk

    def _ask(self, method: str, **params) -> dict:
        return self._answer(self._send(method, **params))

    def _run(self, code: str):
        return self._value(self._ask(
            "Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True
        ))

    @staticmethod
    def _value(result: dict):
        if problem := result.get("exceptionDetails"):
            text = problem.get("exception", {}).get("description") or problem.get("text", "")
            raise MediaError(f"A scene could not be drawn: {text.splitlines()[0][:300]}")
        return result["result"].get("value")

    def show(self, scene: dict) -> None:
        """Build a scene. Everything in it is data; the page never reads it as markup."""
        self._run(f"stage.show({json.dumps(scene)})")

    def picture(self, frame: int) -> bytes:
        """One frame as JPEG with hardly any loss."""
        ready = self._send(
            "Runtime.evaluate", expression=f"stage.seek({frame})", awaitPromise=True,
            returnByValue=True,
        )
        self._value(self._answer(ready))
        return base64.b64decode(self._ask(
            "Page.captureScreenshot", format="jpeg", quality=96, optimizeForSpeed=True
        )["data"])

    def film(self, frames: int) -> Iterator[bytes]:
        for frame in range(frames):
            yield self.picture(frame)
