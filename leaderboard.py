from datetime import date, timedelta

import discord

PERIODS = {
    "week": ("Last 7 Days", 7),
    "month": ("Last 30 Days", 30),
    "all": ("All Time", None),
}
TOP = 10
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}

def plural(count, noun):
    return f"{count:,} {noun}{'' if count == 1 else 's'}"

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
    embed = discord.Embed(title=f"Leaderboard: {PERIODS[period][0]}", color=0xF7DA21)
    if not rows:
        embed.description = "No points yet. Start a puzzle with `;sb`!"
        return embed

    lines = []
    for place, row in enumerate(rows, 1):
        if place > TOP and row["user_id"] != viewer_id:
            continue
        if place > TOP + 1:
            lines.append("…")
        streak, _ = streaks(days_by_player.get(row["user_id"], []), today)
        line = f"{MEDALS.get(place, f'{place}.')} <@{row['user_id']}>: **{plural(row['points'], 'point')}**, {plural(row['words'], 'word')}"
        if row["pangrams"]:
            line += f", {plural(row['pangrams'], 'pangram')}"
        if streak > 1:
            line += f" 🔥{streak}"
        lines.append(line)
    embed.description = "\n".join(lines)
    return embed

def player_embed(user_id, name, rows, days, longest_word, today):
    """rows are the all-time totals of every player, best first."""
    embed = discord.Embed(title=f"Stats for {name}"[:256], color=0xF7DA21)
    place = next((i for i, row in enumerate(rows, 1) if row["user_id"] == user_id), None)
    if place is None:
        embed.description = "No points yet."
        return embed

    row = rows[place - 1]
    current, best = streaks(days, today)
    for label, value in (
        ("Points", f"{row['points']:,}"),
        ("Server place", f"{MEDALS.get(place, '')} {place} of {len(rows)}".strip()),
        ("Words", f"{row['words']:,}"),
        ("Pangrams", f"{row['pangrams']:,}"),
        ("Current streak", plural(current, "day")),
        ("Best streak", plural(best, "day")),
        ("Longest word", longest_word),
    ):
        embed.add_field(name=label, value=value, inline=True)
    return embed
