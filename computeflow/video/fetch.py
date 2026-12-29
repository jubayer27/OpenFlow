"""Downloads one published file whose size and SHA-256 are known beforehand."""

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

import httpx

from computeflow.video.engine import Cancelled


class Refused(RuntimeError):
    """The file did not arrive as published. The message is safe to show."""


def fetch(
    url: str,
    target: Path,
    size: int,
    digest: str,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
    transport: httpx.BaseTransport | None = None,
) -> None:
    part = target.with_name(target.name + ".part")
    seen, count = hashlib.sha256(), 0
    try:
        with (
            httpx.Client(
                follow_redirects=True, timeout=httpx.Timeout(60, connect=15), transport=transport
            ) as client,
            client.stream("GET", url) as reply,
            part.open("wb") as out,
        ):
            reply.raise_for_status()
            for chunk in reply.iter_bytes(1 << 20):
                if cancelled():
                    raise Cancelled
                count += len(chunk)
                if count > size:
                    break
                seen.update(chunk)
                out.write(chunk)
                progress(count)
        if count != size or seen.hexdigest() != digest:
            raise Refused("The downloaded file does not match the expected one, so it was removed.")
        os.replace(part, target)
    except httpx.HTTPError as error:
        raise Refused("Check that you are online and try again.") from error
    finally:
        part.unlink(missing_ok=True)
