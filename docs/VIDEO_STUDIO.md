# Videos

The **Videos** page (`/videos`, CF-183) turns a topic into a finished video.

**Make my video** does everything in one run: it takes the topic, optional files and your brand kit (the script, length, shape, language and models are under **More options**), then writes, plans, records, draws, films, checks and edits without asking anything. **Go step by step** opens the same work in four steps, and **Make the whole video** in step 2 hands the rest back to OpenFlow. Every scene can still be changed afterwards.

1. **Script.** Pick a topic, or let a connected model suggest some. Paste a script or have the model write one, then ask for changes.
2. **Your files.** Add a face, a logo, product pictures, video clips or music, and say how each should be used.
3. **Scenes.** The model reviews the script, picks a graphic, a free photo or one of your files for every line and may add up to three scenes. Your words change only when you allow it. Every scene can be edited, moved, added or removed. **Plan without AI** does the same without a model.
4. **Video.** OpenFlow speaks the script, draws the graphics, finds photos, makes the clips, and adds captions, headings, your logo, transitions, music and sound effects. It then checks the file for length, black gaps and silence, and lists every scene that differs from the plan. **New take** makes one AI clip again, and **Another picture** takes the next free photo. Unchanged scenes are kept.

## Graphics, photos and sound

Every scene moves, on any supported computer and without an AI video model (CF-185).

**Animated graphics.** Nine designs: large heading, illustrated object, list, numbered steps, big number, bar chart, comparison, a sentence that lights up word by word, and a closing scene. Rows appear when their words are spoken. Without a model, rules choose the design from the words of the line. With a model, its choice is checked: a number that the script does not say is never shown. There are three styles (Midnight, Clean, Vivid), and they use your highlight color.

OpenFlow draws them itself: `computeflow/video/stage` is a web page that shows any moment of a scene, and a headless Chrome turns each moment into one frame. The first video downloads that Chrome once (106 MB on a Mac with an Apple chip) and checks it against a fixed SHA-256. It opens only local files.

**Free photos and films.** About every third scene shows a real photo. OpenFlow sends a few search words to [Openverse](https://openverse.org), which needs no account, and uses only photos in the public domain or under CC0 or CC BY. A CC BY photo carries the name of its author in the corner, and **Photo credits** on the result page lists the lines for the description of your video. With your own free [Pexels key](https://www.pexels.com/api/), Pexels is asked first and also gives films. The title or tags must name the thing that was searched. When a model that can see is connected, it also checks each photo. A scene without a fitting photo is drawn as a graphic. **Use free photos and films from the internet** under **More options** switches all of this off.

**Music and effects.** Five tracks (upbeat, calm, inspiring, serious, energetic) follow the subject and the tone, and step back while the voice speaks. Thirteen effects belong to movements on the screen. All of them were written for OpenFlow by `scripts/build_video_sounds.py`, so a published video has nothing to clear. Your own music file replaces the track. The volumes are under **Look and sound**.

## Automatic checks

No scene waits for approval. When a connected model can see pictures, it is the judge:

1. FLUX.2 Klein draws a still for each new AI scene. A product or person file can be set as **Must look like**, and the still copies it.
2. The judge compares the still with the scene and with that file, and scores it from 0 to 10. Below 7, the still is drawn again with the judge's correction, at most 4 times in all.
3. Wan animates the still. The judge looks at four moments of the clip. Below 7, the clip is made again once.
4. The best attempt is used. If it still has a fault, the result page names the scene and the fault.

A judge that fails twice in a row is skipped, and the page says how many clips were not checked. A paid judge has one spending limit for the whole video. A local judge gets the graphics memory first, because the picture and clip models are unloaded before each round. The judge can be wrong, so watch the video before you publish it.

If the writing model gives no usable plan after a second try, OpenFlow plans the scenes itself and says so.

## Tools

Checked on 2026-12-28 at the official pages, and the graphics, photo and sound rows on 2026-12-29. OpenFlow is not endorsed by Openverse, Pexels, Microsoft or Google.

[HyperFrames](https://github.com/heygen-com/hyperframes) (Apache 2.0) also draws videos from web pages with Chrome. It needs Node on the computer, so OpenFlow has its own small version of the idea. Remotion was not used, because its license is not open source.

| Job | Tool | License |
| --- | --- | --- |
| Video clips | [Wan 2.2](https://github.com/Wan-Video/Wan2.2) 5B, or 14B with 4-step LoRAs | Apache 2.0 |
| First picture of a clip | [FLUX.2 Klein 4B](https://github.com/black-forest-labs/flux2), distilled. The 9B version is not free for commercial use | Apache 2.0 |
| Checking | Any connected model that accepts pictures, for example `qwen3-vl:8b` in Ollama | Depends on the model |
| Speaking photo | Wan 2.2 S2V 14B | Apache 2.0 |
| Running the models | [ComfyUI](https://github.com/Comfy-Org/ComfyUI), tried with 0.50.0, a separate program | GPL-3.0 |
| Voice | [Kokoro 82M](https://huggingface.co/hexgrad/Kokoro-82M) with `kokoro-onnx` 0.7.0 | Apache 2.0 weights, MIT code. Its `phonemizer` and `espeak-ng` parts are GPL-3.0 |
| Editing | ffmpeg from `imageio-ffmpeg`, a separate program, and Pillow | GPL build of ffmpeg, MIT-CMU |
| Drawing the graphics | [Chrome for Testing](https://googlechromelabs.github.io/chrome-for-testing/) headless shell 159.0.8154.112, a separate program | BSD-3-Clause and the licenses of its parts |
| Illustrated objects | [Fluent Emoji](https://github.com/microsoft/fluentui-emoji) 3D, 847 of them, commit `1ffb34c` | MIT |
| Icons | [Phosphor](https://github.com/phosphor-icons/core) 2.1.1, 1,434 icons | MIT |
| Fonts | Bricolage Grotesque and Plus Jakarta Sans | OFL 1.1 |
| Sounds of the music | FluidR3 GM by Frank Wen, played with FluidSynth when the tracks were made | MIT |
| Photos | [Openverse](https://docs.openverse.org/terms_of_service.html), and Pexels with your own key | The license of each photo, or the [Pexels License](https://www.pexels.com/license/) |

Because of the GPL parts, check the license terms before you publish OpenFlow as a closed product.

Wan 2.2 was chosen because its license allows commercial use everywhere, it covers clips, moving pictures and lip-sync, and ComfyUI runs it without extra nodes. LTX-2.5, MiniMax H3 and HunyuanVideo 1.5 restrict companies or regions. Kandinsky 6.0 (MIT, October 2026) makes sound together with the picture and is the best candidate for a second engine once ComfyUI supports it.

## Setting up AI clips

This is optional. Without it, a video is made of animated graphics, free photos and your files.

Open **AI clips** on the Videos page. OpenFlow reads the graphics card and memory, marks what fits, and **Set up AI clips** does the rest: it installs its own ComfyUI 0.50.0 in the `Videos/engine` folder, downloads the model files, and checks each one against a fixed SHA-256. A stopped download goes on where it was. ComfyUI runs only while a video is being made, on a random port that only this computer can reach, and its copies of your pictures are deleted afterwards. **Remove AI clips from this computer** deletes all of it.

| Choice | Makes | Download, with the engine | Marked as fitting |
| --- | --- | --- | --- |
| Moving pictures | FLUX.2 Klein stills with a slow camera move | 16 GB, Mac 17 GB | NVIDIA from 8 GB, Mac from 18 GB |
| Video clips | The stills, moved by Wan 2.2 5B | 34 GB, Mac 40 GB | NVIDIA from 8 GB with 24 GB of memory, Mac from 32 GB |
| Best video clips | The stills, moved by Wan 2.2 14B | 85 GB | NVIDIA from 24 GB with 48 GB of memory |
| Speaking photo, extra | Wan 2.2 S2V | up to 25 GB more | NVIDIA from 16 GB with 32 GB of memory |

The limits come from published measurements, not from runs of OpenFlow: Wan 5B used 23.0 GB of system memory and took 15.7 minutes for 5 seconds on an RTX 3060 and 5.6 minutes on an RTX 3090 ([InsiderLLM](https://insiderllm.com/guides/local-ai-video-rtx-3060-vs-3090/)).

**Macs.** Apple graphics cannot calculate with FP8 files ([ComfyUI issue 8988](https://github.com/Comfy-Org/ComfyUI/issues/8988)), so OpenFlow downloads FP16 and BF16 files there and makes clips at 480 × 832. Moving pictures are recommended, because clips are slow: a 2-second clip of the 14B model took 82 minutes on an M1 Max ([test](https://lilting.ch/en/articles/ltx2-wan22-mac-local-video-gen)). There is no published time for the 5B model.

**Your own or a rented ComfyUI.** Enter its address under **Use your own ComfyUI or a rented one**. When it runs on this computer, the button downloads the files into its own model folders. For another computer, the page lists each missing file, its address and its folder. A home network address may use `http`. A rented server needs `https`, and it receives the pictures, voice and descriptions of the AI clips. ComfyUI has no login of its own, so never open its port to the internet; put a protected address in front of it.

The automatic setup supports Macs with an Apple chip and Linux with an NVIDIA card. It needs `uv`, which OpenFlow already uses.

## Brand kit

**Set up a brand kit** on the Videos page keeps a face, a logo, product pictures and music, with a voice, a color and the look of the clips. New videos start with it while **Use my brand kit** is on. **Save my face, logo and music in the brand kit** does the same from a new video; a new logo or music replaces the old one. A logo or music added to one video wins over the kit in that video. When the kit's voice does not speak the language of a video, the first voice of that language is used. "Delete all" in Settings deletes the kit too.

## Voice

The first use downloads 354 MB once and checks it against a fixed SHA-256. It then runs on the processor. Languages: English, Spanish, French, Hindi, Italian and Portuguese. Other languages use captions without a voice. The voice does not run on Macs with an Intel processor.

## Files and privacy

- Projects are in the `Videos` folder beside the vault key. **They are not part of a backup.**
- Pictures are saved again without location and camera data. Uploads are limited to 1 GB each.
- The free photo libraries receive the search words of a scene, never the script or your files. A Pexels key is stored in `Videos/pexels.key`, readable only by your account.
- Topic, script, file names and notes go to the writing model you choose. The files themselves do not.
- The checking model receives the new pictures, moments from the clips, and the file a scene must look like. With a local model they stay on your computer.
- Writing uses the same reservations and monthly limit as Chat. A paid model needs a limit for each step.
- The video file says in its metadata that it contains AI-generated content.

## Tested, and not tested yet

Graphics, music, effects, the voice and free photos were tried as a whole on 2026-12-29: a GitHub test computer with an Apple M1 downloaded Chrome and the voice, found two CC0 photos on Openverse, and made a 20-second upright Full HD video in 134 seconds on 3 processors (197 in an earlier run) (`scripts/check_videos.py`, which CI runs on Linux and macOS). `qwen3.5:4b` planned three videos with these graphics on Linux. Pexels has only been tried with simulated answers, because that needs a key. The music was judged by measurement (loudness, peaks, loops), not by listening.

Small local models state wrong facts with confidence. Read the script before you publish a video.

The automatic setup installed and started the real ComfyUI on Linux and on an Apple M1 test computer, where it also downloaded and checked one real model file (336 MB). The Wan and FLUX.2 Klein weights, and a real judge, have not been run with OpenFlow, because no graphics card was available. A real ComfyUI 0.50.0 accepted all five clip job types and the picture job and returned a clip from a job that needs no model. Speed and picture quality on real hardware are therefore unmeasured.
