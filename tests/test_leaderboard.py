from datetime import date

import pytest

from leaderboard import leaderboard_embed, period_start, streaks

TODAY = date(2026, 12, 30)


@pytest.mark.parametrize("days, expected", [
    ([], (0, 0)),
    (["2026-12-30"], (1, 1)),
    (["2026-12-29", "2026-12-28"], (2, 2)),  # Today can still extend it
    (["2026-12-28"], (0, 1)),
    (["2026-12-30", "2026-12-28", "2026-12-27", "2026-12-26"], (1, 3)),
    (["2026-02-28", "2026-03-01"], (0, 2)),
])
def test_streaks(days, expected):
    assert streaks(days, TODAY) == expected


def test_a_week_is_seven_days_including_today():
    assert period_start("week", TODAY) == date(2026, 12, 24)
    assert period_start("all", TODAY) is None


def row(user_id):
    return {"user_id": user_id, "points": 1000, "words": 2, "pangrams": 1}


def test_viewer_outside_the_top_is_listed():
    rows = [row(i) for i in range(1, 31)]
    text = leaderboard_embed(rows, {1: ["2026-12-29", "2026-12-30"]}, "all", TODAY, viewer_id=20).description
    lines = text.splitlines()
    assert lines[0] == "🥇 <@1> **1,000 points**, 2 words, 1 pangram, 2-day streak"
    assert lines[10:] == ["…", "20. <@20> **1,000 points**, 2 words, 1 pangram"]
    assert "…" not in leaderboard_embed(rows, {}, "all", TODAY, viewer_id=11).description
