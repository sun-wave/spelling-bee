from datetime import date, timedelta

import discord

from game_logic import RED, plural

PERIODS = {
    "week": ("last 7 days", 7),
    "month": ("last 30 days", 30),
    "all": ("all time", None),
}
TOP = 10
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}

def period_start(period, today):
    """The first day a leaderboard covers, or None if it covers everything."""
    days = PERIODS[period][1]
    return today - timedelta(days=days - 1) if days else None

def streaks(days, today):
    """The current and best runs of consecutive days.

    A run still counts as current the day after it was last extended, since there is
    still time to extend it.
    """
    days = sorted({date.fromisoformat(day) for day in days})
    best = run = 0
    previous = None
    for day in days:
        run = run + 1 if previous and (day - previous).days == 1 else 1
        best = max(best, run)
        previous = day
    current = run if previous and (today - previous).days <= 1 else 0
    return current, best

def leaderboard_embed(rows, days_by_player, period, today, viewer_id=None):
    """rows are the players' totals, best first. The viewer is listed even outside the top."""
    embed = discord.Embed(title=f"Leaderboard, {PERIODS[period][0]}", color=RED)
    if not rows:
        embed.description = "No points yet. Start a puzzle with `;sb`."
        return embed

    lines = []
    for place, row in enumerate(rows, 1):
        if place > TOP and row["user_id"] != viewer_id:
            continue
        if place > TOP + 1:
            lines.append("…")
        streak, _ = streaks(days_by_player.get(row["user_id"], []), today)
        line = f"{MEDALS.get(place, f'{place}.')} <@{row['user_id']}> **{plural(row['points'], 'point')}**, {plural(row['words'], 'word')}"
        if row["pangrams"]:
            line += f", {plural(row['pangrams'], 'pangram')}"
        if streak > 1:
            line += f", {streak}-day streak"
        lines.append(line)
    embed.description = "\n".join(lines)
    return embed

def player_embed(user_id, name, rows, days, longest_word, today):
    """rows are the all-time totals of every player, best first."""
    embed = discord.Embed(title=name[:256], color=RED)
    place = next((i for i, row in enumerate(rows, 1) if row["user_id"] == user_id), None)
    if place is None:
        embed.description = "No points yet."
        return embed

    row = rows[place - 1]
    current, best = streaks(days, today)
    embed.description = "\n".join([
        f"**{plural(row['points'], 'point')}**, number {place} of {plural(len(rows), 'player')} here",
        f"{plural(row['words'], 'word')}, {plural(row['pangrams'], 'pangram')}",
        f"Longest word: {longest_word}",
        f"Streak: {plural(current, 'day')} (best {best})",
    ])
    return embed
