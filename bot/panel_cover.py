"""Render the Telegram display name into the blank title area of the panel cover."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ASSETS = Path(__file__).resolve().parent.parent / "assets"
TITLE_WIDTH = 610
TITLE_BASELINE = 240


def render_panel_cover(name: str) -> bytes:
    font = ImageFont.truetype(ASSETS / "fonts" / "Roboto-Bold.ttf", 115)
    name = " ".join(name.split())
    lines = [name]
    # Keep longer names legible on a phone. Prefer a word break near the middle.
    if font.getlength(name) > 1000:
        middle = len(name) // 2
        spaces = [
            i for i, ch in enumerate(name)
            if ch == " " and len(name) / 3 <= i <= 2 * len(name) / 3
        ]
        split = min(spaces, key=lambda i: abs(i - middle), default=middle)
        lines = [name[:split].rstrip(), name[split:].lstrip()]

    width = max(font.getlength(line) for line in lines)
    size = min(115 if len(lines) == 1 else 84, int(font.size * TITLE_WIDTH / max(width, 1)))
    font = font.font_variant(size=size)
    with Image.open(ASSETS / "panel-cover.png") as cover:
        draw = ImageDraw.Draw(cover)
        for i, line in enumerate(reversed(lines)):
            draw.text(
                (69, TITLE_BASELINE - i * round(size * 1.15)),
                line, font=font, anchor="ls", fill="white", stroke_width=1 if size >= 75 else 0,
            )
        output = BytesIO()
        cover.save(output, format="PNG")
        return output.getvalue()
