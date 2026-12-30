from datetime import date
from types import SimpleNamespace

import pytest

import scraper

PANGRAM = "BADGEFC"


def page(words, pangrams):
    items = [f'<div class="flex-list-item"><mark><strong>{p.lower()}</strong></mark><a href="#">def</a></div>' for p in pangrams]
    items += [f'<div class="flex-list-item">{w.lower()} <a href="#">[def]</a></div>' for w in words]
    return "<html>" + "".join(items) + "</html>"


def test_parses_letters_words_and_pangrams():
    data = scraper.parse_puzzle(page(["FACE", "BEAD", "DECAF", "EDGE"], [PANGRAM]))
    assert data["center"] == "E"
    assert data["outer"] == list("ABCDFG")
    assert data["words"] == [PANGRAM, "FACE", "BEAD", "DECAF", "EDGE"]
    assert data["pangrams"] == [PANGRAM]


def test_repeated_words_are_dropped():
    data = scraper.parse_puzzle(page(["FACE", "BEAD", "EDGE", "EDGE"], [PANGRAM]))
    assert data["words"].count("EDGE") == 1


@pytest.mark.parametrize("html, message", [
    ("<html></html>", "no words"),
    (page(["FACE"], []), "no pangrams"),
    (page(["FACE"], ["FACED"]), "7 letters"),
    (page(["FACE"], [PANGRAM]), "center letter"),
])
def test_unexpected_pages_are_rejected(html, message):
    with pytest.raises(ValueError, match=message):
        scraper.parse_puzzle(html)


async def test_fetch_returns_none_on_http_and_network_errors(monkeypatch):
    monkeypatch.setattr(scraper, "_download", lambda url: SimpleNamespace(status_code=404, text=""))
    assert await scraper.fetch_sb_data(date(2026, 3, 29)) is None

    def fail(url):
        raise ConnectionError("down")
    monkeypatch.setattr(scraper, "_download", fail)
    assert await scraper.fetch_sb_data(date(2026, 3, 29)) is None


def test_puzzle_number():
    assert scraper.get_sb_number(date(2026, 3, 29)) == 2882
    assert scraper.get_sb_number(date(2026, 4, 1)) == 2885
