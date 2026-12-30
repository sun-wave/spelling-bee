from datetime import date
from types import SimpleNamespace

import pytest

import scraper

PANGRAM = "BADGEFC"


def page(words, pangrams, item='<div class="flex-list-item">{} <a href="#">&nbsp;&#8599;&nbsp;</a></div>'):
    entries = [f"<mark><strong>{p.lower()}</strong></mark>" for p in pangrams] + [w.lower() for w in words]
    items = "".join(f"<li>\n  {item.format(entry)}\n</li>" for entry in entries)
    return f'<ul><li>menu</li></ul><div id="main-answer-list"><ul>{items}</ul></div>'


def test_parses_letters_words_and_pangrams():
    data = scraper.parse_puzzle(page(["FACE", "BEAD", "DECAF", "EDGE"], [PANGRAM]))
    assert data["center"] == "E"
    assert data["outer"] == list("ABCDFG")
    assert data["words"] == [PANGRAM, "FACE", "BEAD", "DECAF", "EDGE"]
    assert data["pangrams"] == [PANGRAM]


def test_parses_the_older_page_layout():
    words = ["FACE", "BEAD", "EDGE"]
    assert scraper.parse_puzzle(page(words, [PANGRAM], item="{}")) == scraper.parse_puzzle(page(words, [PANGRAM]))


def test_parses_the_oldest_page_layout():
    html = page(["FACE", "BEAD", "EDGE"], [PANGRAM], item="{}").replace('id="main-answer-list"', 'class="answer-list"')
    html += '<div class="answer-list"><ul><li>gaffe</li></ul></div>'
    assert "GAFFE" not in scraper.parse_puzzle(html)["words"]


def test_center_is_the_consonant_when_there_is_only_one_vowel():
    # From 2026-09-15, whose center is M: every answer also contains I
    data = scraper.parse_puzzle(page(["CRIMP", "MINI", "GRIM", "MIMIC"], ["CRIMPING"]))
    assert data["center"] == "M"


def test_repeated_words_are_dropped():
    data = scraper.parse_puzzle(page(["FACE", "BEAD", "EDGE", "EDGE"], [PANGRAM]))
    assert data["words"].count("EDGE") == 1


@pytest.mark.parametrize("html, message", [
    ("<html></html>", "no words"),
    (page(["FACE"], []), "no pangrams"),
    (page(["FACE"], ["FACED"]), "7 letters"),
    (page(["ADAGE", "BEEF", "ADD"], [PANGRAM]), "center letter"),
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
