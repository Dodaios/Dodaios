"""A foreign picture is decoded as a raster picture only; no program is started for it."""
import httpx
import pytest
from PIL import EpsImagePlugin, UnidentifiedImageError

from dodaios.marketplace.custom_api_discovery import ApiDiscovery
from dodaios.nodes.clip.media import MediaError, import_media
from dodaios.ui.web import link_icon_routes

EPS = (
    b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 64 64\n%%EndComments\nshowpage\n%%EOF\n"
)
_WHERE = (32).to_bytes(4, "little") + len(EPS).to_bytes(4, "little")
DOS_EPS = b"\xc5\xd0\xd3\xc6" + _WHERE + bytes(20) + EPS


@pytest.fixture
def interpreter(monkeypatch):
    """Records every start of the PostScript interpreter instead of running one."""
    started = []

    def record(*args, **kwargs):
        started.append(args)
        raise OSError("stand-in interpreter")

    monkeypatch.setattr(EpsImagePlugin, "Ghostscript", record)
    return started


@pytest.mark.parametrize("decode", [link_icon_routes.to_png, ApiDiscovery._png])
@pytest.mark.parametrize("raw", [EPS, DOS_EPS], ids=["eps", "dos-eps"])
def test_a_postscript_icon_is_refused_without_starting_a_program(interpreter, decode, raw):
    with pytest.raises(UnidentifiedImageError):
        decode(raw)
    assert interpreter == []


def test_a_clip_takes_no_postscript_named_like_a_picture(interpreter, tmp_path):
    photo = tmp_path / "photo.png"
    photo.write_bytes(EPS)
    with pytest.raises(MediaError):
        import_media(tmp_path / "run", photo)
    assert interpreter == []


async def test_a_site_with_a_postscript_icon_has_no_icon(interpreter):
    def site(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            return httpx.Response(200, text='<link rel="icon" href="/i.png">')
        return httpx.Response(200, content=EPS, headers={"content-type": "image/png"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        assert await link_icon_routes.fetch_icon("example.com", client) is None
    assert interpreter == []
