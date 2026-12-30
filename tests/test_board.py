from io import BytesIO

import pytest
from PIL import Image

from board import FABRICS, SHARED_FABRIC, draw_board, draw_quilt, quilt_places


@pytest.mark.parametrize("total", [1, 2, 7, 45, 200])
def test_quilts_of_any_size(total):
    places = quilt_places(total)
    assert len(set(places)) == total and places[0] == (0, 0)
    squares = [*FABRICS, SHARED_FABRIC]
    patches = [(squares[i % len(squares)], i % 5 == 0) for i in range(total)]
    for found in (0, total // 2, total):
        assert Image.open(BytesIO(draw_quilt(patches[:found], total))).size == (1000, 625)


def test_every_letter_has_felt_for_both_places():
    for start in range(0, 26, 7):
        letters = [chr(65 + (start + i) % 26) for i in range(7)]
        for i in range(7):
            turned = letters[i:] + letters[:i]
            draw_board(turned[0], "".join(turned[1:]))
