import math
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

# Rendered with Blender by art/render.py, which has the same measurements
ASSETS = Path(__file__).parent / "assets"
QUEEN_BEE = ASSETS / "queen_bee.jpg"
RIBBON = ASSETS / "ribbon.png"

BOARD_SCALE = 122  # Pixels per unit; a patch's side is one unit
PATCH_SCALE = 100
QUILT_MARGIN = 34

# Each player sews with one cloth, named in messages by the square of its color
FABRICS = {
    "🟥": "red", "🟦": "blue", "🟨": "yellow", "🟩": "green",
    "🟪": "purple", "🟧": "orange", "🟫": "brown", "⬛": "black",
}
SHARED_FABRIC = "⬜"  # For everyone who joins after those run out

def to_jpeg(image):
    output = BytesIO()
    image.save(output, "JPEG", quality=88)
    return output.getvalue()

# Every server gets the same daily
@lru_cache(maxsize=8)
def draw_board(center, outer):
    """Sew the puzzle's letters onto the seven patches and return the picture as a JPEG."""
    board = Image.open(ASSETS / "board.jpg").convert("RGB")
    apart = math.sqrt(3) * BOARD_SCALE
    places = [(0, 0)] + [(apart * math.cos(math.radians(a)), -apart * math.sin(math.radians(a))) for a in (90, 30, -30, -90, -150, 150)]
    for i, ((x, y), letter) in enumerate(zip(places, [center, *outer])):
        sprite = Image.open(ASSETS / "letters" / ("petal" if i else "center") / f"{letter}.png")
        board.paste(sprite, (round((board.width - sprite.width) / 2 + x), round((board.height - sprite.height) / 2 + y)), sprite)
    return to_jpeg(board)

def quilt_places(count, stretch=1.5):
    """Where the quilt's patches go, from the middle outwards, in units."""
    reach = math.ceil(math.sqrt(count)) + 1
    places = [(1.5 * q, math.sqrt(3) * (r + (q % 2) / 2)) for q in range(-reach, reach + 1) for r in range(-reach, reach + 1)]
    places.sort(key=lambda place: (round((place[0] / stretch) ** 2 + place[1] ** 2, 6), math.atan2(place[1], place[0])))
    return places[:count]

@lru_cache(maxsize=64)
def load_sprite(name, scale):
    sprite = Image.open(ASSETS / f"{name}.png").convert("RGBA")
    return sprite.resize([max(1, round(side * scale)) for side in sprite.size], Image.LANCZOS)

def draw_quilt(patches, total):
    """The game as a quilt, as a JPEG: a patch for each word found, and chalk marks for the rest.

    patches are (square from FABRICS, whether the word is a pangram), in the order they were found.
    """
    quilt = Image.open(ASSETS / "cloth.jpg").convert("RGB")
    places = quilt_places(total)
    (left, right), (top, bottom) = ((min(side), max(side)) for side in zip(*places))
    scale = min(
        (quilt.width - 2 * QUILT_MARGIN) / (right - left + 2), (quilt.height - 2 * QUILT_MARGIN) / (bottom - top + math.sqrt(3)), PATCH_SCALE
    )
    centers = [(quilt.width / 2 + (x - (left + right) / 2) * scale, quilt.height / 2 + (y - (top + bottom) / 2) * scale) for x, y in places]

    # Drawn double size, because Pillow doesn't smooth lines
    chalk, sewn = (Image.new("L", (quilt.width * 2, quilt.height * 2)) for _ in range(2))
    for i, (x, y) in enumerate(centers):
        corners = [(2 * (x + scale * math.cos(math.radians(a))), 2 * (y + scale * math.sin(math.radians(a)))) for a in range(0, 360, 60)]
        if i < len(patches):
            ImageDraw.Draw(sewn).polygon(corners, fill=255)
            continue
        for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
            for start in (0.04, 0.24, 0.44, 0.64, 0.84):  # Dashes
                end = start + 0.12
                ImageDraw.Draw(chalk).line(
                    [(x1 + (x2 - x1) * start, y1 + (y2 - y1) * start), (x1 + (x2 - x1) * end, y1 + (y2 - y1) * end)], fill=215, width=5
                )
    quilt.paste("white", mask=chalk.resize(quilt.size, Image.LANCZOS))
    shadow = Image.new("L", quilt.size)
    shadow.paste(sewn.resize(quilt.size, Image.LANCZOS), (5, 6))
    quilt.paste("#16352a", mask=shadow.filter(ImageFilter.GaussianBlur(4)).point(lambda value: value * 0.55))

    for i, ((x, y), (square, pangram)) in enumerate(zip(centers, patches)):
        names = [(f"patches/{FABRICS.get(square, 'white')}{i % 2}", scale / PATCH_SCALE * 1.012)]
        if pangram:
            names.append(("bee", scale / PATCH_SCALE * 1.05))
        for name, size in names:
            sprite = load_sprite(name, size)
            quilt.paste(sprite, (round(x - sprite.width / 2), round(y - sprite.height / 2)), sprite)
    return to_jpeg(quilt)
