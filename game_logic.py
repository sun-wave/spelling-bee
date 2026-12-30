from collections import Counter

import discord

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

class Game:
    def __init__(self, center, outer, words, pangrams, reactions_enabled=False, puzzle_date=None, daily=False):
        self.center = center.upper()
        self.outer = [c.upper() for c in outer]
        self.all_words = [w.upper() for w in words]
        self.pangrams = [p.upper() for p in pangrams]
        self.found_words = {} # word -> user_mention (e.g. <@id>)
        self.all_letters = sorted([self.center] + self.outer)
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
        if self.is_complete():
            return "Queen Bee"
        points = self.points()
        # Rounding gives neighboring ranks of a tiny puzzle the same threshold, so the last match wins
        return [name for needed, name in self.rank_thresholds()[:-1] if points >= needed][-1]

    def get_progress(self):
        return f"**{self.rank()}** with {self.points()} of {self.total_points()} points"

    def get_game_start_embed(self, sb_number):
        embed = discord.Embed(
            title=f"Spelling Bee #{sb_number}",
            description=f"Date: {self.puzzle_date}",
            color=0xF7DA21
        )
        embed.add_field(name="Center Letter", value=f"**{self.center}**", inline=True)
        embed.add_field(name="Outer Letters", value=" ".join(self.outer), inline=True)
        embed.add_field(name="Words to find", value=str(len(self.all_words)), inline=True)
        genius = dict((name, needed) for needed, name in self.rank_thresholds())["Genius"]
        embed.add_field(name="Points for Genius", value=f"{genius} of {self.total_points()}", inline=True)
        embed.set_footer(text="Type words in the channel to guess!")
        return embed

    def get_stats_embed(self, title="Game Ended", reveal=False):
        """The score so far. With reveal, also the words nobody found, as a spoiler."""
        embed = discord.Embed(title=title, color=0xF7DA21)
        missed = sorted(word for word in self.all_words if word not in self.found_words)

        words_by_player = {}
        for word, user_mention in self.found_words.items():
            words_by_player.setdefault(user_mention, []).append(word)
        players = sorted(
            ((sum(map(self.word_points, words)), user_mention, words) for user_mention, words in words_by_player.items()),
            key=lambda player: player[0], reverse=True
        )
        leaderboard = []
        for i, (points, user_mention, words) in enumerate(players, 1):
            pangrams = sum(word in self.pangrams for word in words)
            pangram_str = f" ({pangrams} pangram{'s' if pangrams != 1 else ''})" if pangrams else ""
            leaderboard.append(
                f"{i}. {user_mention}: {points} point{'s' if points != 1 else ''}, "
                f"{len(words)} word{'s' if len(words) != 1 else ''}{pangram_str}"
            )

        if leaderboard:
            embed.description = self.get_progress()
            embed.add_field(name="Leaderboard", value=join_within(leaderboard, "\n", MAX_FIELD_VALUE), inline=False)
        else:
            embed.description = "No words found yet!" if not reveal else "No words were found."
        if reveal and missed:
            embed.add_field(name="Missed words", value=f"||{join_within(missed, ', ', MAX_FIELD_VALUE - 4)}||", inline=False)
        embed.set_footer(text=f"Total found: {len(self.found_words)}/{len(self.all_words)}")
        return embed

    def get_hints_embed(self):
        remaining = [w for w in self.all_words if w not in self.found_words]
        if not remaining:
            return discord.Embed(title="Hints", description="All words found! Queen Bee! 🐝", color=0xF7DA21)

        embed = discord.Embed(title="Spelling Bee Hints", color=0xF7DA21)
        embed.add_field(name="Center Letter", value=f"**{self.center}**", inline=True)
        embed.add_field(name="Outer Letters", value=" ".join(self.outer), inline=True)
        embed.description = f"Total words left: **{len(remaining)}**"

        hints_by_length = {}
        for word in remaining:
            length = len(word)
            hints_by_length.setdefault(length, []).append(word)

        for length in sorted(hints_by_length.keys()):
            words_of_length = hints_by_length[length]
            two_letter_counts = Counter([w[:2] for w in words_of_length])
            sorted_combos = sorted(two_letter_counts.items())

            combo_str = join_within([f"{k}-{v}" for k, v in sorted_combos], "  ", MAX_FIELD_VALUE)
            embed.add_field(
                name=f"{length} Letter Words ({len(words_of_length)} left)",
                value=combo_str,
                inline=False
            )

        return embed

    def get_found_words_embed(self):
        if not self.found_words:
            return discord.Embed(title="Found Words", description="No words found yet.", color=0xF7DA21)

        found_by_two_letters = {}
        for word in sorted(self.found_words):
            found_by_two_letters.setdefault(word[:2], []).append(word)

        # One line per prefix, not one field: Discord allows only 25 fields.
        lines = [f"Total words found: **{len(self.found_words)}**", ""]
        lines += [f"**{prefix}**: {', '.join(words)}" for prefix, words in found_by_two_letters.items()]

        return discord.Embed(
            title="Words Found So Far",
            description=join_within(lines, "\n", MAX_DESCRIPTION),
            color=0xF7DA21
        )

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
