#!/usr/bin/env python3
"""Prepare the kmail brand marks used by the StreetScope header.

The source artwork (`logo-mark.png`) is a distressed circular ring painted in
black, kmail red and green on a transparent canvas. On the app's dark surface the
black strokes disappear, so this script writes two variants:

    static/brand/kmail-ring.png       black -> light (dark theme)
    static/brand/kmail-ring-ink.png   black kept dark (light theme)

Both are trimmed to the ring's bounding box, padded slightly, and resized so the
header can render them at 2x without blurring.

    ./.venv/bin/python scripts/prepare_brand.py [--source PATH]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = PROJECT_ROOT / "static" / "brand"
DEFAULT_SOURCE = Path.home() / "Downloads" / "logo-mark.png"

SIZE = 320  # rendered at 44 px in the header, 2x-3x for retina
PAD = 0.03  # breathing room around the trimmed ring
RED = (226, 0, 26)  # kmail red, used when normalising stray bright pixels
GREEN = (0, 146, 69)


def load(source: Path) -> Image.Image:
    mark = Image.open(source)
    if mark.mode != "RGBA":
        mark = mark.convert("RGBA")
    return mark


def trim(mark: Image.Image) -> Image.Image:
    bbox = mark.getchannel("A").getbbox()
    if bbox is None:
        raise SystemExit("the source logo is fully transparent")
    mark = mark.crop(bbox)
    side = max(mark.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(mark, ((side - mark.width) // 2, (side - mark.height) // 2), mark)
    return canvas


def recolour_dark(mark: Image.Image, ink: tuple[int, int, int, int]) -> Image.Image:
    """Map the near-black strokes to `ink`, leaving the red/green brush alone."""
    out = mark.copy()
    px = out.load()
    for y in range(out.height):
        for x in range(out.width):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            if max(r, g, b) < 60 and abs(r - g) < 28 and abs(g - b) < 28:
                px[x, y] = (ink[0], ink[1], ink[2], a)
    return out


def resize(mark: Image.Image) -> Image.Image:
    inner = int(SIZE * (1 - 2 * PAD))
    scaled = mark.resize((inner, inner), Image.LANCZOS)
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    canvas.paste(scaled, ((SIZE - inner) // 2, (SIZE - inner) // 2), scaled)
    return canvas


def report_geometry(mark: Image.Image) -> None:
    """Print the ring's inner hole so the CSS can nest the glyph in it."""
    w, h = mark.size
    mid = h // 2
    row = [mark.getpixel((x, mid))[3] > 24 for x in range(w)]
    runs, start = [], None
    for x, on in enumerate(row):
        if on and start is None:
            start = x
        elif not on and start is not None:
            runs.append((start, x - 1))
            start = None
    if start is not None:
        runs.append((start, w - 1))
    if len(runs) >= 2:
        left, right = runs[0], runs[-1]
        hole = right[0] - left[1]
        print(f"  ring strokes at x={left} and x={right}, transparent hole ≈ {hole}px "
              f"({hole / w:.0%} of the width)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    args = parser.parse_args()

    source = Path(args.source).expanduser()
    if not source.exists():
        raise SystemExit(f"source logo not found: {source}")

    mark = trim(load(source))
    report_geometry(mark)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    dark = resize(recolour_dark(mark, (233, 238, 248, 255)))  # --text
    ink = resize(mark)
    dark.save(OUT_DIR / "kmail-ring.png", optimize=True)
    ink.save(OUT_DIR / "kmail-ring-ink.png", optimize=True)
    print(f"  wrote {OUT_DIR / 'kmail-ring.png'} and kmail-ring-ink.png at {SIZE}px")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
