"""Archive public official NVIDIA pages without credentials; never overwrite."""
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "experiments/model-snapshots/nvidia-2026-10-15"
SOURCES = {
    "lightning-build": "https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/build",
    "lightning-card": "https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/modelcard",
    "super-build": "https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b/build",
    "super-card": "https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b/modelcard",
    "nim-lightning-guide": "https://docs.nvidia.com/nim/large-language-models/2.0.10/get-started/advanced/get-started-nemotron-3.5-lightning.html",
}


def main():
    if OUT.exists():
        raise ValueError("Preserve archived source snapshots; use another revision")
    OUT.mkdir(parents=True, mode=0o700)
    receipt = {"verified_on": "2026-10-15", "sources": [],
               "notice": "Public official pages; not proof of immutable served weights or account billing."}
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        for name, url in SOURCES.items():
            response = client.get(url)
            response.raise_for_status()
            if response.url.host not in {"build.nvidia.com", "docs.nvidia.com"}:
                raise ValueError("Official source redirected outside the expected origin")
            path = OUT / (name + ".html")
            path.write_bytes(response.content)
            receipt["sources"].append({"name": name, "url": url, "resolved_url": str(response.url),
                "retrieved_at_utc": datetime.now(UTC).isoformat(), "http_status": response.status_code,
                "sha256": hashlib.sha256(response.content).hexdigest(), "bytes": len(response.content)})
    target = ROOT / "docs/models/NVIDIA_SOURCE_REFRESH_2026-10-15.json"
    target.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
