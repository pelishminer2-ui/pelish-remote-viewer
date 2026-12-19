"""Build assets/pelish.ico from the Pelish Remote Viewer artwork.

The source JPG uses a light checkerboard to fake transparency. Those pixels
are cleared, then a real multi-size Windows icon is written.
"""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

from PIL import Image

SOURCE = Path(
    r"C:\Users\Owner\.grok\agent-host-daemon\projects"
    r"\unrooted-2fa58ab5-a85a-443e-aab3-193da401c564\assets"
    r"\Untitlerm-dfbc6e7c-5bf5-4448-be12-e27b46b9e44a.jpg"
)
OUT_DIR = Path(__file__).resolve().parent / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def _is_checker(r: int, g: int, b: int) -> bool:
    """Light, low-saturation gray or white from the fake transparency grid."""
    hi = max(r, g, b)
    lo = min(r, g, b)
    if hi - lo > 28:
        return False
    return (r + g + b) / 3 >= 168


def _is_blue_edge(r: int, g: int, b: int) -> bool:
    return b > r + 28 and b >= g - 8 and b > 70


def knock_out_checker(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    pixels = rgba.load()
    transparent = [[False] * width for _ in range(height)]
    queue: deque[tuple[int, int]] = deque()

    def try_seed(x: int, y: int) -> None:
        r, g, b, _a = pixels[x, y]
        if _is_checker(r, g, b):
            transparent[y][x] = True
            queue.append((x, y))

    for x in range(width):
        try_seed(x, 0)
        try_seed(x, height - 1)
    for y in range(height):
        try_seed(0, y)
        try_seed(width - 1, y)

    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if nx < 0 or ny < 0 or nx >= width or ny >= height:
                continue
            if transparent[ny][nx]:
                continue
            r, g, b, _a = pixels[nx, ny]
            if _is_checker(r, g, b):
                transparent[ny][nx] = True
                queue.append((nx, ny))

    # Peel a thin gray halo off the rounded edge without eating the blue icon
    # or the white title, which is enclosed by the navy shape.
    for _ in range(4):
        fringe: list[tuple[int, int]] = []
        for y in range(height):
            row = transparent[y]
            for x in range(width):
                if row[x]:
                    continue
                if not any(
                    0 <= ny < height and 0 <= nx < width and transparent[ny][nx]
                    for nx, ny in (
                        (x - 1, y),
                        (x + 1, y),
                        (x, y - 1),
                        (x, y + 1),
                        (x - 1, y - 1),
                        (x + 1, y - 1),
                        (x - 1, y + 1),
                        (x + 1, y + 1),
                    )
                ):
                    continue
                r, g, b, _a = pixels[x, y]
                if _is_blue_edge(r, g, b):
                    continue
                if _is_checker(r, g, b) or (max(r, g, b) - min(r, g, b) <= 36 and (r + g + b) / 3 >= 150):
                    fringe.append((x, y))
        if not fringe:
            break
        for x, y in fringe:
            transparent[y][x] = True

    for y in range(height):
        for x in range(width):
            if transparent[y][x]:
                r, g, b, _a = pixels[x, y]
                pixels[x, y] = (r, g, b, 0)
    return rgba


def crop_square(image: Image.Image) -> Image.Image:
    alpha = image.getchannel("A")
    bbox = alpha.getbbox()
    if not bbox:
        raise RuntimeError("Icon artwork was not found after removing the checkerboard.")
    cropped = image.crop(bbox)
    side = max(cropped.size)
    pad = max(2, side // 64)
    side += pad * 2
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    left = (side - cropped.size[0]) // 2
    top = (side - cropped.size[1]) // 2
    canvas.paste(cropped, (left, top), cropped)
    return canvas


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"Artwork not found: {SOURCE}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    source = Image.open(SOURCE)
    print(f"source {source.size} {source.mode}")
    cleared = knock_out_checker(source)
    center = cleared.getpixel((cleared.size[0] // 2, cleared.size[1] // 2))
    if center[3] == 0:
        raise SystemExit("Checkerboard removal also cleared the icon. Aborting.")
    icon = crop_square(cleared)
    master = icon.resize((256, 256), Image.Resampling.LANCZOS)
    png_path = OUT_DIR / "pelish.png"
    ico_path = OUT_DIR / "pelish.ico"
    master.save(png_path, format="PNG")
    master.save(ico_path, format="ICO", sizes=[(size, size) for size in SIZES])

    import struct

    data = ico_path.read_bytes()
    _reserved, _kind, count = struct.unpack_from("<HHH", data, 0)
    stored: list[int] = []
    offset = 6
    for _ in range(count):
        width = data[offset] or 256
        stored.append(width)
        offset += 16
    print(f"wrote {png_path} {master.size}")
    print(f"wrote {ico_path} ({ico_path.stat().st_size} bytes) sizes={stored}")
    if stored != list(SIZES):
        raise SystemExit(f"Unexpected icon sizes: {stored}")


if __name__ == "__main__":
    sys.exit(main())
