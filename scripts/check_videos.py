"""Make one short real video as the Videos page does, with the real voice and real free photos.

Downloads the graphics engine and the voice, about 450 MB, into a temporary folder. The photo
libraries on the internet can be away, so a video without photos is reported and not a failure.

    uv run python scripts/check_videos.py result.mp4
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from computeflow.video import browser, voice
from computeflow.video.projects import Brief, Graphic, Item, ProjectStore, Scene
from computeflow.video.studio import VideoService

SCENES = [
    Scene(narration="Why are the bees disappearing?", heading="Where did the bees go?", visual="graphic",
          graphic=Graphic(kind="title", icon="bee")),
    Scene(narration="Every spring, honey bees visit millions of flowers.", heading="A busy spring",
          visual="stock", search="honey bee flower"),
    Scene(narration="Today they face fewer flowers, strong pesticides, and new diseases.",
          heading="Three dangers", visual="graphic", graphic=Graphic(kind="points", items=[
              Item(text="Fewer flowers", icon="flower"), Item(text="Strong pesticides", icon="spray"),
              Item(text="New diseases", icon="microbe")])),
    Scene(narration="You can help with a small wild garden.", heading="Let it grow", visual="stock",
          search="wildflower meadow"),
    Scene(narration="Plant native seeds, skip the sprays, and leave some water.", heading="Do this today",
          visual="graphic", graphic=Graphic(kind="steps", items=[
              Item(text="Plant native seeds", icon="seed"), Item(text="Skip the sprays", icon="spray"),
              Item(text="Leave some water", icon="water")])),
    Scene(narration="Small gardens bring them back.", heading="Bring them back", visual="graphic",
          graphic=Graphic(kind="closing", icon="bee")),
]


async def make(target: Path) -> int:
    with tempfile.TemporaryDirectory() as home:
        service = VideoService(ProjectStore(Path(home) / "Videos"))
        begun = time.monotonic()
        service.browser_folder.mkdir(parents=True)
        browser.install(service.browser_folder, lambda _count: None, lambda: False)
        voice.download(service.voice_folder, lambda _count: None, lambda: False)
        print(f"Downloaded and checked in {time.monotonic() - begun:.0f} s, {browser.build()}")
        project = service.create(Brief(topic="Why bees are disappearing", format="portrait"), False)

        def plan(current) -> None:
            current.scenes, current.mood = SCENES, "inspiring"

        service.store.change(project.id, plan)
        begun = time.monotonic()
        service.start(project.id)
        await service._task
        spent = time.monotonic() - begun
        done = service.store.get(project.id)
        await service.shutdown()
        print("Job:", done.job)
        if done.job["status"] != "done":
            return 1
        made = done.video
        print(f"{made['seconds']} s of video in {spent:.0f} s on {os.cpu_count()} processors")
        for scene in made["scenes"]:
            print(f"  {scene['start']:6.2f}  {scene['how']}")
        for check in made["checks"]:
            print("  ok  " if check["ok"] else "  note", check["text"])
        for credit in made["credits"]:
            print("  credit:", credit)
        shutil.copyfile(service.store.folder(project.id) / "video.mp4", target)
        # Only the photos depend on somebody else.
        bad = [c for c in made["checks"] if not c["ok"] and "drawn as graphics" not in c["text"]]
        return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(make(Path(sys.argv[1] if len(sys.argv) > 1 else "video.mp4"))))
