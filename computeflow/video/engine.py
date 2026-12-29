"""Open video models through the owner's own ComfyUI server.

The graphs follow the official ComfyUI templates for Wan 2.2 (Apache 2.0), checked 2026-12-28:
https://github.com/Comfy-Org/workflow_templates (video_wan2_2_5B_ti2v, video_wan2_2_14B_t2v,
video_wan2_2_14B_i2v, video_wan2_2_14B_s2v) and for FLUX.2 Klein 4B (Apache 2.0,
image_flux2_klein_image_edit_4b_distilled).
"""

import ipaddress
import math
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

DEFAULT_URL = "http://127.0.0.1:8188"
MAX_CLIP_BYTES = 500_000_000
VIDEO_FILES = (".mp4", ".webm", ".mkv", ".mov")
PICTURE_FILES = (".png", ".jpg", ".webp")
POLL_SECONDS = 2.0
CLIP_TIMEOUT_SECONDS = 3 * 3600

_REPACKED_22 = (
    "https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/"
)
_REPACKED_21 = (
    "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/"
)
TEXT_ENCODER = ("text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors")
VAE_21 = ("vae", "wan_2.1_vae.safetensors")
VAE_22 = ("vae", "wan2.2_vae.safetensors")
MODEL_5B = ("diffusion_models", "wan2.2_ti2v_5B_fp16.safetensors")
SPEECH_MODEL = ("diffusion_models", "wan2.2_s2v_14B_fp8_scaled.safetensors")
SPEECH_ENCODER = ("audio_encoders", "wav2vec2_large_english_fp16.safetensors")
SPEECH_LORA = ("loras", "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors")
T2V_HIGH = ("diffusion_models", "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors")
T2V_LOW = ("diffusion_models", "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors")
T2V_LORA_HIGH = SPEECH_LORA
T2V_LORA_LOW = ("loras", "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors")
I2V_HIGH = ("diffusion_models", "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors")
I2V_LOW = ("diffusion_models", "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors")
I2V_LORA_HIGH = ("loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors")
I2V_LORA_LOW = ("loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors")

PICTURE_MODEL = ("diffusion_models", "flux-2-klein-4b-fp8.safetensors")
PICTURE_ENCODER = ("text_encoders", "qwen_3_4b.safetensors")
PICTURE_VAE = ("vae", "flux2-vae.safetensors")
# Apple graphics cannot calculate with FP8, so Macs use the larger files.
TEXT_ENCODER_16 = ("text_encoders", "umt5_xxl_fp16.safetensors")
PICTURE_MODEL_16 = ("diffusion_models", "flux-2-klein-4b.safetensors")
FOR_APPLE = {TEXT_ENCODER: TEXT_ENCODER_16, PICTURE_MODEL: PICTURE_MODEL_16}
_ELSEWHERE = {
    PICTURE_MODEL_16: "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B/resolve/main/"
    + PICTURE_MODEL_16[1],
    PICTURE_MODEL: "https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/"
    + PICTURE_MODEL[1],
    PICTURE_ENCODER: "https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/"
    + "/".join(PICTURE_ENCODER),
    PICTURE_VAE: "https://huggingface.co/Comfy-Org/flux2-dev/resolve/main/split_files/"
    + "/".join(PICTURE_VAE),
}

# What each ability needs on the ComfyUI server.
NEEDS = {
    "standard": (MODEL_5B, VAE_22, TEXT_ENCODER),
    "high": (
        T2V_HIGH, T2V_LOW, T2V_LORA_HIGH, T2V_LORA_LOW,
        I2V_HIGH, I2V_LOW, I2V_LORA_HIGH, I2V_LORA_LOW, VAE_21, TEXT_ENCODER,
    ),
    "picture": (PICTURE_MODEL, PICTURE_ENCODER, PICTURE_VAE),
    "speech": (SPEECH_MODEL, SPEECH_ENCODER, SPEECH_LORA, VAE_21, TEXT_ENCODER),
}

def needs(apple: bool) -> dict[str, tuple[tuple[str, str], ...]]:
    """The files of each ability. The 14B models exist only in FP8 at a usable size."""
    if not apple:
        return NEEDS
    return {
        name: tuple(FOR_APPLE.get(item, item) for item in NEEDS[name])
        for name in ("standard", "picture")
    }


def abilities(have: dict[str, set[str]], apple: bool) -> dict:
    return {
        name: {
            "ready": all(file in have.get(folder, ()) for folder, file in items),
            "missing": [
                {"folder": folder, "file": file, "url": download_url((folder, file))}
                for folder, file in items
                if file not in have.get(folder, ())
            ],
        }
        for name, items in needs(apple).items()
    }


# The negative prompt that Wan was published with.
NEGATIVE = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，"
    "低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，"
    "毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"
)
SIZES = {
    "standard": {"landscape": (1280, 704), "portrait": (704, 1280), "square": (960, 960)},
    "high": {"landscape": (1280, 720), "portrait": (720, 1280), "square": (960, 960)},
    # A Mac needs hours for 720p, so its clips are smaller and are enlarged in the edit.
    "light": {"landscape": (832, 480), "portrait": (480, 832), "square": (640, 640)},
    "pictures": {"landscape": (1536, 864), "portrait": (864, 1536), "square": (1152, 1152)},
    "speech": {"landscape": (832, 480), "portrait": (480, 832), "square": (640, 640)},
}
CLIP = {"standard": (24, 121), "high": (16, 81)}  # frames per second, most frames in one clip
SPEECH_FPS = 16
SPEECH_CHUNK = 77


class EngineError(RuntimeError):
    """The video engine could not make a clip. The message is safe to show."""


class Cancelled(RuntimeError):
    pass


def download_url(item: tuple[str, str]) -> str:
    if item in _ELSEWHERE:
        return _ELSEWHERE[item]
    folder, name = item
    base = _REPACKED_21 if item in (TEXT_ENCODER, TEXT_ENCODER_16) else _REPACKED_22
    return f"{base}{folder}/{name}"


def is_this_computer(url: str) -> bool:
    return urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}


def clean_engine_url(value: str) -> str:
    """Allow this computer, the home network, or any HTTPS address the owner rents."""
    value = value.strip().rstrip("/")
    parsed = urlsplit(value)
    host = parsed.hostname
    if (
        parsed.scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "\\" in value
        or ".." in parsed.path
    ):
        raise ValueError("Enter an address such as http://127.0.0.1:8188")
    if parsed.scheme == "http" and not is_this_computer(value):
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is None or not address.is_private or address.is_link_local:
            raise ValueError(
                "Use https for a server on the internet, so that your files are encrypted on the way"
            )
    return value


def for_apple(graph: dict) -> dict:
    names = {old[1]: new[1] for old, new in FOR_APPLE.items()}
    for node in graph.values():
        for key, value in node["inputs"].items():
            if isinstance(value, str) and value in names:
                node["inputs"][key] = names[value]
    return graph


# --- graphs -------------------------------------------------------------------------------


def _loaders(vae: tuple[str, str], prompt: str) -> dict:
    return {
        "clip": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": TEXT_ENCODER[1], "type": "wan", "device": "default"},
        },
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": vae[1]}},
        "positive": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["clip", 0]},
        },
        "negative": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": NEGATIVE, "clip": ["clip", 0]},
        },
    }


def _model(graph: dict, key: str, model, shift: float, lora=None) -> list:
    graph[key] = {
        "class_type": "UNETLoader",
        "inputs": {"unet_name": model[1], "weight_dtype": "default"},
    }
    source = [key, 0]
    if lora:
        graph[key + "_lora"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"lora_name": lora[1], "strength_model": 1.0, "model": source},
        }
        source = [key + "_lora", 0]
    graph[key + "_shift"] = {
        "class_type": "ModelSamplingSD3",
        "inputs": {"shift": shift, "model": source},
    }
    return [key + "_shift", 0]


def _save(graph: dict, images: list, fps: int) -> dict:
    graph["video"] = {"class_type": "CreateVideo", "inputs": {"images": images, "fps": fps}}
    graph["save"] = {
        "class_type": "SaveVideo",
        "inputs": {
            "video": ["video", 0],
            "filename_prefix": "openflow/clip",
            "format": "auto",
            "codec": "auto",
        },
    }
    return graph


def picture_graph(prompt: str, size, seed: int, references: list[str]) -> dict:
    """FLUX.2 Klein 4B in 4 steps: the first frame of a clip, like the reference pictures."""
    graph = {
        "clip": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": PICTURE_ENCODER[1], "type": "flux2", "device": "default"},
        },
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": PICTURE_VAE[1]}},
        "model": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": PICTURE_MODEL[1], "weight_dtype": "default"},
        },
        "positive": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}},
        "negative": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["positive", 0]}},
    }
    guide = {"positive": ["positive", 0], "negative": ["negative", 0]}
    for n, name in enumerate(references):
        graph[f"image{n}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        graph[f"scaled{n}"] = {
            "class_type": "ImageScaleToTotalPixels",
            "inputs": {
                "image": [f"image{n}", 0], "upscale_method": "lanczos", "megapixels": 1.0,
                "resolution_steps": 16,
            },
        }
        graph[f"seen{n}"] = {
            "class_type": "VAEEncode", "inputs": {"pixels": [f"scaled{n}", 0], "vae": ["vae", 0]},
        }
        for side, source in guide.items():
            graph[f"{side}{n}"] = {
                "class_type": "ReferenceLatent",
                "inputs": {"conditioning": source, "latent": [f"seen{n}", 0]},
            }
            guide[side] = [f"{side}{n}", 0]
    width, height = size
    graph |= {
        "guider": {"class_type": "CFGGuider", "inputs": {"model": ["model", 0], "cfg": 1.0, **guide}},
        "sampler": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "steps": {
            "class_type": "Flux2Scheduler", "inputs": {"steps": 4, "width": width, "height": height},
        },
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "latent": {
            "class_type": "EmptyFlux2LatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
        "sample": {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {
                "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0],
                "sigmas": ["steps", 0], "latent_image": ["latent", 0],
            },
        },
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "save": {
            "class_type": "SaveImage",
            "inputs": {"images": ["decode", 0], "filename_prefix": "openflow/picture"},
        },
    }
    return graph


def standard_graph(prompt: str, size, frames: int, seed: int, image: str | None = None) -> dict:
    """Wan 2.2 5B: text or image to video at 720p and 24 frames per second."""
    graph = _loaders(VAE_22, prompt)
    model = _model(graph, "model", MODEL_5B, 8.0)
    start = {"width": size[0], "height": size[1], "length": frames, "batch_size": 1}
    if image:
        graph["image"] = {"class_type": "LoadImage", "inputs": {"image": image}}
        start["start_image"] = ["image", 0]
    graph["latent"] = {
        "class_type": "Wan22ImageToVideoLatent",
        "inputs": {**start, "vae": ["vae", 0]},
    }
    graph["sample"] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": seed, "steps": 20, "cfg": 5.0, "sampler_name": "uni_pc", "scheduler": "simple",
            "denoise": 1.0, "model": model, "positive": ["positive", 0],
            "negative": ["negative", 0], "latent_image": ["latent", 0],
        },
    }
    graph["decode"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]},
    }
    return _save(graph, ["decode", 0], CLIP["standard"][0])


def high_graph(prompt: str, size, frames: int, seed: int, image: str | None = None) -> dict:
    """Wan 2.2 14B with the 4-step LoRAs: a high-noise and a low-noise model in turn."""
    graph = _loaders(VAE_21, prompt)
    chosen = (
        (I2V_HIGH, I2V_LORA_HIGH, I2V_LOW, I2V_LORA_LOW)
        if image
        else (T2V_HIGH, T2V_LORA_HIGH, T2V_LOW, T2V_LORA_LOW)
    )
    high = _model(graph, "high", chosen[0], 5.0, chosen[1])
    low = _model(graph, "low", chosen[2], 5.0, chosen[3])
    start = {"width": size[0], "height": size[1], "length": frames, "batch_size": 1}
    if image:
        graph["image"] = {"class_type": "LoadImage", "inputs": {"image": image}}
        graph["start"] = {
            "class_type": "WanImageToVideo",
            "inputs": {
                **start, "positive": ["positive", 0], "negative": ["negative", 0],
                "vae": ["vae", 0], "start_image": ["image", 0],
            },
        }
        positive, negative, latent = ["start", 0], ["start", 1], ["start", 2]
    else:
        graph["start"] = {"class_type": "EmptyHunyuanLatentVideo", "inputs": start}
        positive, negative, latent = ["positive", 0], ["negative", 0], ["start", 0]
    common = {
        "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple",
        "positive": positive, "negative": negative,
    }
    graph["sample_high"] = {
        "class_type": "KSamplerAdvanced",
        "inputs": {
            **common, "add_noise": "enable", "noise_seed": seed, "start_at_step": 0,
            "end_at_step": 2, "return_with_leftover_noise": "enable", "model": high,
            "latent_image": latent,
        },
    }
    graph["sample_low"] = {
        "class_type": "KSamplerAdvanced",
        "inputs": {
            **common, "add_noise": "disable", "noise_seed": 0, "start_at_step": 2,
            "end_at_step": 4, "return_with_leftover_noise": "disable", "model": low,
            "latent_image": ["sample_high", 0],
        },
    }
    graph["decode"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["sample_low", 0], "vae": ["vae", 0]},
    }
    return _save(graph, ["decode", 0], CLIP["high"][0])


def speech_chunks(seconds: float) -> int:
    return max(1, math.ceil(seconds * SPEECH_FPS / 80))


def speech_graph(prompt: str, size, seconds: float, seed: int, image: str, audio: str) -> dict:
    """Wan 2.2 S2V: a photo speaks a recording. Longer speech continues in more chunks."""
    graph = _loaders(VAE_21, prompt)
    model = _model(graph, "model", SPEECH_MODEL, 8.0, SPEECH_LORA)
    graph["image"] = {"class_type": "LoadImage", "inputs": {"image": image}}
    graph["audio"] = {"class_type": "LoadAudio", "inputs": {"audio": audio}}
    graph["ears"] = {
        "class_type": "AudioEncoderLoader",
        "inputs": {"audio_encoder_name": SPEECH_ENCODER[1]},
    }
    graph["heard"] = {
        "class_type": "AudioEncoderEncode",
        "inputs": {"audio_encoder": ["ears", 0], "audio": ["audio", 0]},
    }
    shared = {
        "positive": ["positive", 0], "negative": ["negative", 0], "vae": ["vae", 0],
        "length": SPEECH_CHUNK, "audio_encoder_output": ["heard", 0], "ref_image": ["image", 0],
    }

    def sample(key: str, start: str, chunk_seed: int) -> None:
        graph[key] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": chunk_seed, "steps": 4, "cfg": 1.0, "sampler_name": "uni_pc",
                "scheduler": "simple", "denoise": 1.0, "model": model, "positive": [start, 0],
                "negative": [start, 1], "latent_image": [start, 2],
            },
        }

    graph["start0"] = {
        "class_type": "WanSoundImageToVideo",
        "inputs": {**shared, "width": size[0], "height": size[1], "batch_size": 1},
    }
    sample("part0", "start0", seed)
    whole = ["part0", 0]
    for n in range(1, speech_chunks(seconds)):
        graph[f"start{n}"] = {
            "class_type": "WanSoundImageToVideoExtend",
            "inputs": {**shared, "video_latent": whole},
        }
        sample(f"part{n}", f"start{n}", seed + n)
        graph[f"joined{n}"] = {
            "class_type": "LatentConcat",
            "inputs": {"samples1": whole, "samples2": [f"part{n}", 0], "dim": "t"},
        }
        whole = [f"joined{n}", 0]
    # The template repeats the first latent frame and drops it after decoding, because the VAE
    # overexposes the first frame.
    graph["first"] = {
        "class_type": "LatentCut",
        "inputs": {"samples": whole, "dim": "t", "index": 0, "amount": 1},
    }
    graph["padded"] = {
        "class_type": "LatentConcat",
        "inputs": {"samples1": ["first", 0], "samples2": whole, "dim": "t"},
    }
    graph["decode"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["padded", 0], "vae": ["vae", 0]},
    }
    graph["frames"] = {
        "class_type": "ImageFromBatch",
        "inputs": {"image": ["decode", 0], "batch_index": 3, "length": 4096},
    }
    return _save(graph, ["frames", 0], SPEECH_FPS)


def clip_frames(quality: str, seconds: float) -> int:
    """Wan makes 4n+1 frames."""
    fps, most = CLIP[quality]
    return min(most, max(17, math.ceil(seconds * fps / 4) * 4 + 1))


# --- server -------------------------------------------------------------------------------


class Engine:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None):
        self.url = clean_engine_url(url)
        self._transport = transport

    def _client(self, timeout: float = 30) -> httpx.Client:
        return httpx.Client(
            base_url=self.url,
            timeout=httpx.Timeout(timeout, connect=5),
            follow_redirects=False,
            # A proxy setting must not carry traffic for this computer or the home network.
            trust_env=self.url.startswith("https://"),
            transport=self._transport,
        )

    def status(self) -> dict:
        """What this server can do, and which model files are missing for the rest."""
        base = {"url": self.url, "this_computer": is_this_computer(self.url)}
        try:
            with self._client(8) as client:
                stats = client.get("/api/system_stats")
                stats.raise_for_status()
                system = stats.json()
                have: dict[str, set[str]] = {}
                for folder in {item[0] for items in NEEDS.values() for item in items}:
                    reply = client.get(f"/api/models/{folder}")
                    have[folder] = set(reply.json()) if reply.status_code == 200 else set()
        except (httpx.HTTPError, ValueError, TypeError):
            return {**base, "connected": False, "abilities": {}}
        devices = system.get("devices") or [{}]
        return {
            **base,
            "connected": True,
            "version": str((system.get("system") or {}).get("comfyui_version", ""))[:40],
            "device": str(devices[0].get("name", ""))[:120],
            "memory_gb": round((devices[0].get("vram_total") or 0) / 2**30, 1),
            "apple": devices[0].get("type") == "mps",
            "graphics": devices[0].get("type") != "cpu",
            "computer_gb": round(((system.get("system") or {}).get("ram_total") or 0) / 2**30, 1),
            "abilities": abilities(have, devices[0].get("type") == "mps"),
        }

    def answers(self) -> bool:
        try:
            with self._client(5) as client:
                return client.get("/api/system_stats").status_code == 200
        except httpx.HTTPError:
            return False

    def model_folders(self) -> dict[str, Path]:
        """Where this server reads its models. Only useful for a server on this computer."""
        try:
            with self._client(8) as client:
                reply = client.get("/api/experiment/models")
                reply.raise_for_status()
                return {
                    item["name"]: Path(item["folders"][0])
                    for item in reply.json() if item.get("folders")
                }
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as error:
            raise EngineError(
                "This ComfyUI does not say where it keeps its models. Update ComfyUI, or download "
                "the files yourself."
            ) from error

    def _upload(self, client: httpx.Client, path: Path) -> str:
        name = f"openflow_{uuid4().hex}{path.suffix}"
        with path.open("rb") as source:
            reply = client.post(
                "/api/upload/image", files={"image": (name, source)}, data={"overwrite": "true"}
            )
        reply.raise_for_status()
        return str(reply.json()["name"])

    @staticmethod
    def _refusal(reply: httpx.Response) -> str:
        try:
            body = reply.json()
            details = [
                f"{error.get('message')}: {error.get('details')}"
                for node in (body.get("node_errors") or {}).values()
                for error in node.get("errors") or []
            ]
            text = "; ".join(details) or str((body.get("error") or {}).get("message", ""))
        except (ValueError, AttributeError):
            text = ""
        return text[:400] or f"status {reply.status_code}"

    def run(
        self,
        build: Callable[[dict[str, str]], dict],
        files: dict[str, Path],
        target: Path,
        cancelled: Callable[[], bool],
        kinds: tuple[str, ...] = VIDEO_FILES,
    ) -> None:
        """Send files, queue one graph, wait for it, and download what it made."""
        try:
            with self._client(120) as client:
                names = {key: self._upload(client, path) for key, path in files.items()}
                reply = client.post(
                    "/api/prompt", json={"prompt": build(names), "client_id": "openflow"}
                )
                if reply.status_code != 200:
                    raise EngineError(f"ComfyUI refused the job: {self._refusal(reply)}")
                job = str(reply.json()["prompt_id"])
                output = self._wait(client, job, cancelled, kinds)
                self._download(client, output, target)
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
            raise EngineError(
                "The connection to ComfyUI was lost. Check that it is still running."
            ) from error

    def free(self) -> None:
        """Give the graphics memory back, so that a checking model on this computer fits in it."""
        try:
            with self._client(20) as client:
                client.post("/api/free", json={"unload_models": True, "free_memory": True})
        except httpx.HTTPError:
            pass  # only slower without it

    def _wait(
        self, client: httpx.Client, job: str, cancelled: Callable[[], bool], kinds: tuple[str, ...]
    ) -> dict:
        deadline = time.monotonic() + CLIP_TIMEOUT_SECONDS
        lost = 0
        while time.monotonic() < deadline:
            if cancelled():
                self._stop(client, job)
                raise Cancelled
            try:
                record = client.get(f"/api/history/{job}").json().get(job)
                lost = 0
            except httpx.TransportError:
                # A busy server can miss a few answers while it loads a large model.
                lost += 1
                if lost > 10:
                    raise
                record = None
            if record:
                status = record.get("status") or {}
                if status.get("status_str") == "error":
                    raise EngineError(self._failure(status))
                for output in (record.get("outputs") or {}).values():
                    for value in output.values():
                        for item in value if isinstance(value, list) else ():
                            if isinstance(item, dict) and str(item.get("filename", "")).endswith(
                                kinds
                            ):
                                return item
                raise EngineError("ComfyUI finished without a file")
            time.sleep(POLL_SECONDS)
        self._stop(client, job)
        raise EngineError("ComfyUI needed more than 3 hours for one clip, so it was stopped")

    @staticmethod
    def _failure(status: dict) -> str:
        for kind, detail in status.get("messages") or []:
            if kind == "execution_error":
                text = str(detail.get("exception_message", "")).strip()
                if "out of memory" in text.lower() or "OutOfMemory" in str(
                    detail.get("exception_type")
                ):
                    return (
                        "The graphics card ran out of memory. Choose Standard quality, or close "
                        "other programs that use the card."
                    )
                return f"ComfyUI stopped in {detail.get('node_type')}: {text[:300]}"
            if kind == "execution_interrupted":
                return "The clip was stopped in ComfyUI"
        return "ComfyUI could not make this clip"

    @staticmethod
    def _stop(client: httpx.Client, job: str) -> None:
        try:
            client.post("/api/queue", json={"delete": [job]})
            client.post("/api/interrupt", json={"prompt_id": job})
        except httpx.HTTPError:
            pass  # the render stops here either way

    @staticmethod
    def _download(client: httpx.Client, item: dict, target: Path) -> None:
        query = {
            "filename": str(item["filename"]),
            "subfolder": str(item.get("subfolder", "")),
            "type": str(item.get("type", "output")),
        }
        size = 0
        with client.stream("GET", "/api/view", params=query) as reply:
            reply.raise_for_status()
            with target.open("wb") as out:
                for chunk in reply.iter_bytes():
                    size += len(chunk)
                    if size > MAX_CLIP_BYTES:
                        raise EngineError("The clip from ComfyUI is larger than 500 MB")
                    out.write(chunk)
