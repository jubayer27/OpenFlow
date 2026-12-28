# Videos

The **Videos** page (`/videos`, CF-183) turns a topic into a finished video in four steps.

1. **Script.** Pick a topic, or let a connected model suggest some. Paste a script or have the model write one, then ask for changes.
2. **Your files.** Add a face, a logo, product pictures, video clips or music, and say how each should be used.
3. **Scenes.** The model reviews the script, picks a picture for every line and may add up to three scenes. Your words change only when you allow it. Every scene can be edited, moved, added or removed. **Plan without AI** does the same without a model.
4. **Video.** OpenFlow speaks the script, makes the clips, and adds captions, headings, your logo, transitions and music. It then checks the file for length, black gaps and silence, and lists every scene that differs from the plan. **New take** makes one AI clip again. Unchanged scenes are kept.

## Tools

Checked on 2026-12-28 at the official pages.

| Job | Tool | License |
| --- | --- | --- |
| Video clips | [Wan 2.2](https://github.com/Wan-Video/Wan2.2) 5B, or 14B with 4-step LoRAs | Apache 2.0 |
| Speaking photo | Wan 2.2 S2V 14B | Apache 2.0 |
| Running the models | [ComfyUI](https://github.com/Comfy-Org/ComfyUI), tried with 0.50.0, a separate program | GPL-3.0 |
| Voice | [Kokoro 82M](https://huggingface.co/hexgrad/Kokoro-82M) with `kokoro-onnx` 0.7.0 | Apache 2.0 weights, MIT code. Its `phonemizer` and `espeak-ng` parts are GPL-3.0 |
| Editing | ffmpeg from `imageio-ffmpeg`, a separate program, and Pillow | GPL build of ffmpeg, MIT-CMU |
| Caption font | Poppins Bold | OFL 1.1 |

Because of the GPL parts, check the license terms before you publish OpenFlow as a closed product.

Wan 2.2 was chosen because its license allows commercial use everywhere, it covers clips, moving pictures and lip-sync, and ComfyUI runs it without extra nodes. LTX-2.5, MiniMax H3 and HunyuanVideo 1.5 restrict companies or regions. Kandinsky 6.0 (MIT, October 2026) makes sound together with the picture and is the best candidate for a second engine once ComfyUI supports it.

## Setting up AI clips

Without this, a video still works from your files and text cards.

1. Install [ComfyUI](https://www.comfy.org/download) on a computer with a strong graphics card, and start it. OpenFlow looks for it at `http://127.0.0.1:8188`.
2. On step 4, open **Video model**. It lists each missing model file, its download link and its folder.
3. Choose a quality. **Standard** (5B) is for cards from 8 GB with offloading; 24 GB is what the Wan authors name. **High** (14B) and the speaking photo need more memory.

A home network address may use `http`. A rented server needs `https`, and it receives the pictures, voice and descriptions of the AI clips. ComfyUI has no login of its own, so never open its port to the internet; put a protected address in front of it.

## Voice

The first use downloads 354 MB once and checks it against a fixed SHA-256. It then runs on the processor. Languages: English, Spanish, French, Hindi, Italian and Portuguese. Other languages use captions without a voice. The voice does not run on Macs with an Intel processor.

## Files and privacy

- Projects are in the `Videos` folder beside the vault key. **They are not part of a backup.**
- Pictures are saved again without location and camera data. Uploads are limited to 1 GB each.
- Topic, script, file names and notes go to the writing model you choose. The files themselves do not.
- Writing uses the same reservations and monthly limit as Chat. A paid model needs a limit for each step.
- The video file says in its metadata that it contains AI-generated content.

## Not tested yet

The Wan model weights have not been run with OpenFlow, because no graphics card was available. A real ComfyUI 0.50.0 accepted all five job types and returned a clip from a job that needs no model. Speed and picture quality on real hardware are therefore unmeasured.
