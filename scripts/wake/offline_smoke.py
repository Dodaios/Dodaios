"""Run with python -I in a clean, wheel-only environment with NumPy."""

from __future__ import annotations

import asyncio
import importlib.metadata
import sys
from pathlib import Path
from types import SimpleNamespace


def deny_network(event: str, args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise AssertionError(f"Network operation during offline wake test: {event}")


async def main(fixture: Path) -> None:
    # Initialize the asyncio event loop before the network guard on Windows.
    sys.addaudithook(deny_network)
    import numpy as np

    from dodaios.assets import bundled_wake_model
    from dodaios.core.wake_model import wake_model_verified

    path = bundled_wake_model()
    assert path is not None and path.is_relative_to(Path(sys.prefix))
    assert wake_model_verified()
    (entry,) = importlib.metadata.entry_points(group="jarvis.wakeword", name="dodaios")
    provider = entry.load()()

    async def stream(pcm: bytes):
        for i in range(0, len(pcm), 1024):
            yield SimpleNamespace(pcm=pcm[i : i + 1024])

    with np.load(fixture, allow_pickle=False) as clips:
        for label in ("other", "close", "target"):
            heard = [word async for word in provider.detect(stream(clips[label].tobytes()))]
            print(label, heard)
            assert heard == (["Dodaios"] if label == "target" else [])
    await provider.stop()
    print("Verified", path, "with network disabled")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
