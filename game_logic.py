from collections import Counter
from datetime import date

import discord

from board import FABRICS, SHARED_FABRIC

# The red of the board's middle patch
RED = 0xD63A2B

# Discord rejects messages whose embeds go over these limits.
MAX_DESCRIPTION = 4096
MAX_FIELD_VALUE = 1024

# The New York Times' ranks, by the share of the puzzle's points they need.
RANKS = [
    (0, "Beginner"),
    (0.02, "Good Start"),
    (0.05, "Moving Up"),
    (0.08, "Good"),
    (0.15, "Solid"),
    (0.25, "Nice"),
    (0.40, "Great"),
    (0.50, "Amazing"),
    (0.70, "Genius"),
    (1, "Queen Bee"),
]

def join_within(parts, separator, limit):
    """Join parts, replacing whatever doesn't fit in limit with a count."""
    text = separator.join(parts)
    kept = len(parts)
    while len(text) > limit:
        kept -= 1
        text = separator.join(parts[:kept] + [f"…and {len(parts) - kept} more"])
    return text

def day_name(puzzle_date):
    """2026-12-29 as Tuesday, December 29, 2026."""
    day = date.fromisoformat(puzzle_date)
    return f"{day:%A, %B} {day.day}, {day.year}"

def plural(count, noun):
    return f"{count:,} {noun}{'' if count == 1 else 's'}"

class Game:
    def __init__(self, center, outer, words, pangrams, reactions_enabled=False, puzzle_date=None, daily=False):
        self.center = center.upper()
        self.outer = [c.upper() for c in outer]
        self.all_words = [w.upper() for w in words]
        self.pangrams = [p.upper() for p in pangrams]
        self.found_words = {} # word -> user_mention (e.g. <@id>)
        self.reactions_enabled = reactions_enabled
        self.puzzle_date = puzzle_date # YYYY-MM-DD; None in games saved before scores were kept
        self.daily = daily # Posted automatically

    def is_valid_word(self, word):
        word = word.upper()
        return word in self.all_words and word not in self.found_words

    def add_found_word(self, word, user_mention):
        word = word.upper()
        if word not in self.found_words:
            self.found_words[word] = user_mention
            return True
        return False

    def is_complete(self):
        return len(self.found_words) == len(self.all_words)

    def word_points(self, word):
        """A four-letter word is worth 1, longer ones their length, and pangrams 7 extra."""
        points = 1 if len(word) == 4 else len(word)
        return points + 7 if word in self.pangrams else points

    def points(self):
        return sum(map(self.word_points, self.found_words))

    def total_points(self):
        return sum(map(self.word_points, self.all_words))

    def rank_thresholds(self):
        total = self.total_points()
        return [(round(share * total), name) for share, name in RANKS]

    def rank(self):
        points = self.points()
        # Rounding gives neighboring ranks of a tiny puzzle the same threshold, so the last match wins
        return [name for needed, name in self.rank_thresholds() if points >= needed][-1]

    def next_rank(self):
        """The points still needed for the next rank and its name, or None at the top."""
        points = self.points()
        return next(((needed - points, name) for needed, name in self.rank_thresholds() if needed > points), None)

    def get_progress(self):
        return f"**{self.rank()}** with {self.points()} of {self.total_points()} points"

    def fabrics(self):
        """Each player's cloth in the quilt, by mention, given out in the order they joined in."""
        players = list(dict.fromkeys(self.found_words.values()))
        squares = [*FABRICS, *[SHARED_FABRIC] * len(players)]
        return dict(zip(players, squares))

    def quilt(self):
        """The patches of the game's quilt, for draw_quilt."""
        fabrics = self.fabrics()
        return [(fabrics[user_mention], word in self.pangrams) for word, user_mention in self.found_words.items()]

    def letters(self):
        return f"**{self.center}** with {' '.join(self.outer)}"

    def get_game_start_embed(self, sb_number):
        genius = next(needed for needed, name in self.rank_thresholds() if name == "Genius")
        embed = discord.Embed(
            title=f"Spelling Bee #{sb_number}",
            description=(
                f"{day_name(self.puzzle_date)}\n\n"
                f"Every word uses **{self.center}**, plus any of **{' '.join(self.outer)}**. "
                "Four letters or more, and letters can repeat.\n\n"
                f"{plural(len(self.all_words), 'word')} to find. Genius takes {genius} of {self.total_points()} points."
            ),
            color=RED
        )
        embed.set_footer(text="Type a word in this channel to guess it.")
        return embed

    def get_stats_embed(self, title="Final scores", reveal=False):
        """The score so far. With reveal, also the words nobody found, as a spoiler."""
        embed = discord.Embed(title=title, color=RED)
        missed = sorted(word for word in self.all_words if word not in self.found_words)

        words_by_player = {}
        for word, user_mention in self.found_words.items():
            words_by_player.setdefault(user_mention, []).append(word)
        players = sorted(
            ((sum(map(self.word_points, words)), user_mention, words) for user_mention, words in words_by_player.items()),
            key=lambda player: player[0], reverse=True
        )
        fabrics = self.fabrics()
        lines = []
        for points, user_mention, words in players:
            pangrams = sum(word in self.pangrams for word in words)
            pangram_str = f", {plural(pangrams, 'pangram')}" if pangrams else ""
            lines.append(f"{fabrics[user_mention]} {user_mention} **{plural(points, 'point')}**, {plural(len(words), 'word')}{pangram_str}")

        if lines:
            progress = f"{self.get_progress()}."
            if not reveal and self.next_rank():
                needed, name = self.next_rank()
                progress += f" {needed} more for {name}."
            embed.description = f"{progress}\n\n" + join_within(lines, "\n", MAX_FIELD_VALUE)
        else:
            embed.description = "Nobody found a word." if reveal else "No words found yet."
        if reveal and missed:
            embed.add_field(name="Words nobody found", value=f"||{join_within(missed, ', ', MAX_FIELD_VALUE - 4)}||", inline=False)
        embed.set_footer(text=f"{len(self.found_words)} of {plural(len(self.all_words), 'word')} found")
        return embed

    def get_hints_embed(self):
        """A table of the words left, by their first two letters and their length."""
        remaining = [w for w in self.all_words if w not in self.found_words]
        lengths = sorted({len(word) for word in remaining})
        counts = Counter((word[:2], len(word)) for word in remaining)

        def row(label, values):
            return f"{label:<3}" + "".join(f"{value or '·':>3}" for value in values)

        table = [row("", lengths)]
        table += [row(prefix, [counts[prefix, length] for length in lengths]) for prefix in sorted({word[:2] for word in remaining})]
        table.append(row("All", [sum(len(word) == length for word in remaining) for length in lengths]))
        return discord.Embed(
            title="Hints",
            description=(
                f"{plural(len(remaining), 'word')} left, from {self.letters()}.\n"
                "Down the side: how a word starts. Across the top: how long it is.\n"
                "```\n" + join_within(table, "\n", MAX_DESCRIPTION - 300) + "\n```"
            ),
            color=RED
        )

    def get_found_words_embed(self):
        embed = discord.Embed(title="Words found so far", description="No words found yet.", color=RED)
        if not self.found_words:
            return embed

        found_by_two_letters = {}
        for word in sorted(self.found_words):
            found_by_two_letters.setdefault(word[:2], []).append(word)

        # One line per prefix, not one field: Discord allows only 25 fields.
        lines = [f"**{prefix}** {', '.join(words)}" for prefix, words in found_by_two_letters.items()]
        embed.description = join_within(lines, "\n", MAX_DESCRIPTION)
        embed.set_footer(text=f"{len(self.found_words)} of {plural(len(self.all_words), 'word')} found")
        return embed

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data_dict):
        game = cls(
            data_dict["center"],
            data_dict["outer"],
            data_dict["all_words"], # all_words is what was originally passed as 'words'
            data_dict["pangrams"],
            data_dict.get("reactions_enabled", False),
            data_dict.get("puzzle_date"),
            data_dict.get("daily", False)
        )
        game.found_words = data_dict.get("found_words", {})
        return game
