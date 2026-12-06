"""Run the pinned shared-font renderer without reopening its fonts per glyph."""

import functools
import runpy
import sys

from PIL import ImageFont


def render(script):
    original = ImageFont.truetype
    cached = functools.lru_cache(maxsize=2)(original)

    def truetype(font, *args, **kwargs):
        if isinstance(font, str) and font in {"Montserrat-Regular.otf", "unifont-10.0.05.ttf"}:
            return cached(font, *args, **kwargs)
        return original(font, *args, **kwargs)

    ImageFont.truetype = truetype
    try:
        runpy.run_path(script, run_name="__main__")
    finally:
        ImageFont.truetype = original


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: render_shared_font.py create_png.py")
    render(sys.argv[1])
