"""Install the video engine as the Videos page does, start it, read its status, and stop it.

Downloads ComfyUI, its Python packages and the smallest model file of the picture model (336 MB).
Uses a temporary folder and makes no picture.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from computeflow.video.engine import PICTURE_VAE, Engine, EngineError
from computeflow.video.setup import OwnEngine, fetch_weight, this_computer


def main() -> int:
    print("Computer:", this_computer())
    with tempfile.TemporaryDirectory() as home:
        own = OwnEngine(Path(home) / "engine")
        try:
            begun = time.monotonic()
            own.install(lambda: False)
            print(f"Installed in {time.monotonic() - begun:.0f} s")
            folder = own.models / PICTURE_VAE[0]
            folder.mkdir(parents=True)
            begun = time.monotonic()
            fetch_weight(PICTURE_VAE, folder, lambda _count: None, lambda: False)
            print(f"Downloaded and checked {PICTURE_VAE[1]} in {time.monotonic() - begun:.0f} s")
            begun = time.monotonic()
            url = own.start(lambda: False)
            status = Engine(url).status()
            print(f"Started in {time.monotonic() - begun:.0f} s:", {
                key: value for key, value in status.items() if key != "abilities"
            })
            if not status["connected"] or "picture" not in status["abilities"]:
                raise EngineError("The engine gave no usable status")
            missing = {item["file"] for item in status["abilities"]["picture"]["missing"]}
            if PICTURE_VAE[1] in missing:
                raise EngineError("The engine does not see the downloaded model file")
        except EngineError as error:
            for log in (own.root / "install.log", own.log):
                if log.is_file():
                    print(f"--- {log.name}\n{log.read_text()[-6000:]}")
            print(f"Failed: {error}")
            return 1
        finally:
            own.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
