"""The full server should use the same prebuilt gzip files as the boot server."""

import gzip
import os
from pathlib import Path

from dodaios.ui.web.server_parts.static_assets import _ImmutableAssets


async def test_asset_uses_published_gzip_and_ignores_stale_sidecars(tmp_path: Path) -> None:
    asset = tmp_path / "chat-abc.js"
    raw = b"export const content = '" + b"example" * 1000 + b"'"
    asset.write_bytes(raw)
    sidecar = tmp_path / "chat-abc.js.gz"
    compressed = gzip.compress(raw, compresslevel=9, mtime=1)
    sidecar.write_bytes(compressed)
    scope = {"type": "http", "method": "GET", "headers": [(b"accept-encoding", b"gzip")]}
    response = await _ImmutableAssets(str(tmp_path)).get_response(asset.name, scope)
    assert response.headers["content-encoding"] == "gzip"
    assert response.body == compressed

    os.utime(sidecar, (1, 1))
    asset.write_bytes(raw + b";")
    response = await _ImmutableAssets(str(tmp_path)).get_response(asset.name, scope)
    assert gzip.decompress(bytes(response.body)) == raw + b";"
