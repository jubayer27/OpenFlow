"""Install the video engine as the Videos page does, start it, read its status, and stop it.

Downloads ComfyUI and its Python packages, but no model. Uses a temporary folder.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from computeflow.video.engine import Engine, EngineError
from computeflow.video.setup import OwnEngine, this_computer


def main() -> int:
    print("Computer:", this_computer())
    with tempfile.TemporaryDirectory() as folder:
        own = OwnEngine(Path(folder) / "engine")
        try:
            begun = time.monotonic()
            own.install(lambda: False)
            print(f"Installed in {time.monotonic() - begun:.0f} s")
            begun = time.monotonic()
            url = own.start(lambda: False)
            status = Engine(url).status()
            print(f"Started in {time.monotonic() - begun:.0f} s:", {
                key: value for key, value in status.items() if key != "abilities"
            })
            if not status["connected"] or "picture" not in status["abilities"]:
                raise EngineError("The engine gave no usable status")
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
