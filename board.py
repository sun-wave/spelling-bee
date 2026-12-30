import json
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image

# Rendered with Blender by art/render.py
ASSETS = Path(__file__).parent / "assets"
QUEEN_BEE = ASSETS / "queen_bee.jpg"
TROPHY = ASSETS / "trophy.png"

# Every server gets the same daily
@lru_cache(maxsize=8)
def draw_board(center, outer):
    """Place the puzzle's letters on the honeycomb and return it as a JPEG."""
    board = Image.open(ASSETS / "board.png").convert("RGB")
    layout = json.loads((ASSETS / "layout.json").read_text())  # center tile first
    for (x, y), letter in zip(layout, [center, *outer]):
        sprite = Image.open(ASSETS / "letters" / f"{letter}.png")
        board.paste(sprite, (x - sprite.width // 2, y - sprite.height // 2), sprite)
    output = BytesIO()
    board.save(output, "JPEG", quality=88)
    return output.getvalue()
