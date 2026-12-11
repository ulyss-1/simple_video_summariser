"""The site icon: the files in ``web/public`` and the links in ``web/index.html``.

Without a file at ``/favicon.ico`` nginx answers it with the app's HTML page,
and a browser tab shows a blank globe. These read the files as bytes and text,
so they need no Docker, no Node and no browser.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

from tests.test_backend_image import REPO_ROOT

PUBLIC = REPO_ROOT / "web" / "public"
INDEX = REPO_ROOT / "web" / "index.html"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data.startswith(PNG_MAGIC), f"{path.name} is not a PNG"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _links() -> list[dict[str, str]]:
    html = INDEX.read_text(encoding="utf-8")
    links = []
    for tag in re.findall(r"<link\b[^>]*>", html):
        links.append(dict(re.findall(r'([a-z-]+)="([^"]*)"', tag)))
    return links


def test_the_svg_icon_is_a_square_svg() -> None:
    svg = (PUBLIC / "favicon.svg").read_text(encoding="utf-8")

    assert svg.lstrip().startswith("<svg")
    assert 'viewBox="0 0 64 64"' in svg
    assert "<script" not in svg  # an icon never runs code


def test_the_ico_holds_png_images_at_16_and_32_pixels() -> None:
    data = (PUBLIC / "favicon.ico").read_bytes()

    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1)
    sizes = set()
    for i in range(count):
        width, height, _, _, _, _, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i : 22 + 16 * i])
        assert data[offset : offset + 8] == PNG_MAGIC
        assert offset + length <= len(data)
        sizes.add((width, height))
    assert sizes == {(16, 16), (32, 32)}


def test_the_apple_touch_icon_is_a_180_pixel_png() -> None:
    assert _png_size(PUBLIC / "apple-touch-icon.png") == (180, 180)


def test_the_page_links_every_icon_by_a_root_path() -> None:
    links = _links()

    def href(**attrs: str) -> str | None:
        for link in links:
            if all(link.get(key) == value for key, value in attrs.items()):
                return link.get("href")
        return None

    assert href(rel="icon", type="image/svg+xml") == "/favicon.svg"
    assert href(rel="icon", sizes="32x32") == "/favicon-32.png"
    assert href(rel="apple-touch-icon") == "/apple-touch-icon.png"
    for link in links:
        if link.get("rel") in {"icon", "apple-touch-icon"}:
            assert (PUBLIC / link["href"].lstrip("/")).is_file(), link["href"]


def test_the_32_pixel_png_fallback_is_32_pixels() -> None:
    assert _png_size(PUBLIC / "favicon-32.png") == (32, 32)
