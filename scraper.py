import asyncio
import logging
import re
from datetime import datetime

import cloudscraper
from bs4 import BeautifulSoup

# Keeping REF_DATE and REF_NUM for compatibility if needed elsewhere,
# though we are moving to date-based fetching.
REF_DATE = datetime(2026, 3, 29)
REF_NUM = 2882

REQUEST_TIMEOUT = 20  # seconds

def get_sb_number(date_obj):
    # Ensure date_obj is at midnight for accurate delta
    date_obj = datetime(date_obj.year, date_obj.month, date_obj.day)
    delta = (date_obj - REF_DATE).days
    return REF_NUM + delta

def parse_puzzle(html):
    """Extract the puzzle from an nytbee.com page. Raises ValueError if it doesn't look right."""
    soup = BeautifulSoup(html, "html.parser")

    # Dicts rather than lists: a repeated word would make the game impossible to complete.
    words = {}
    pangrams = {}

    # One <li> per word, with pangrams wrapped in <strong>. Pages from mid-2024 on also
    # wrap each word in a <div> with a definition link; older ones are plain text.
    # The oldest have no id on the list, but it is the first of its class.
    answers = soup.find(id="main-answer-list") or soup.find(class_="answer-list")
    for item in answers.find_all("li") if answers else []:
        strong_tag = item.find("strong")
        text = (strong_tag or item).get_text(strip=True)
        # Drop anything after the word itself, such as the definition link.
        match = re.match(r"[A-Za-z]+", text)
        if not match:
            continue
        word = match.group().upper()
        words[word] = True
        if strong_tag:
            pangrams[word] = True

    if not words:
        raise ValueError("no words found")
    if not pangrams:
        raise ValueError("no pangrams found")

    letters = set("".join(pangrams))
    if len(letters) != 7:
        raise ValueError(f"expected 7 letters, found {len(letters)}")

    # The center letter is in every word. If the puzzle has only one vowel, that vowel is
    # too (as is U in a Q puzzle), so prefer a consonant.
    candidates = [letter for letter in letters if all(letter in word for word in words)]
    if not candidates:
        raise ValueError("could not identify the center letter")

    center = min(candidates, key=lambda letter: (letter in "AEIOU", letter))
    return {
        "center": center,
        "outer": sorted(letters - {center}),
        "words": list(words),
        "pangrams": list(pangrams),
    }

def _download(url):
    return cloudscraper.create_scraper().get(url, timeout=REQUEST_TIMEOUT)

async def fetch_sb_data(date_obj):
    # URL format: https://nytbee.com/Bee_YYYYMMDD.html
    url = f"https://nytbee.com/Bee_{date_obj.strftime('%Y%m%d')}.html"

    try:
        # cloudscraper is synchronous, so run it in a thread to avoid blocking the event loop
        response = await asyncio.to_thread(_download, url)
        if response.status_code != 200:
            logging.error(f"Failed to fetch {url} with status code {response.status_code}")
            return None
        return parse_puzzle(response.text)
    except ValueError as e:
        logging.error(f"Could not read the puzzle at {url}: {e}")
    except Exception:
        logging.exception(f"An error occurred while fetching {url}")
    return None
