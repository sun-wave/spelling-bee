import json
from itertools import product

from board import SHARED_FABRIC
from game_logic import Game


def assert_within_discord_limits(embed):
    assert len(embed) <= 6000
    assert len(embed.fields) <= 25
    assert len(embed.description or "") <= 4096
    for field in embed.fields:
        assert 0 < len(field.value) <= 1024


def big_game():
    words = [a + b + "E" * n for a, b in product("ABCDEFG", repeat=2) for n in range(2, 6)]
    return Game("E", list("ABCDFG"), words, [])


def test_embeds_fit_discord_limits_for_a_huge_game():
    game = big_game()
    assert_within_discord_limits(game.get_hints_embed())
    for i, word in enumerate(game.all_words):
        game.add_found_word(word, f"<@{10**18 + i}>")
    assert_within_discord_limits(game.get_found_words_embed())
    assert_within_discord_limits(game.get_stats_embed())
    assert_within_discord_limits(big_game().get_stats_embed(reveal=True))
    assert "…and" in game.get_stats_embed().description


def test_every_found_word_is_listed():
    game = big_game()
    for word in game.all_words:
        game.add_found_word(word, "<@1>")
    description = game.get_found_words_embed().description
    assert all(word in description for word in game.all_words)


def test_scores_and_completion():
    game = Game("E", list("ABCDFG"), ["EDGE", "BADGEFC"], ["BADGEFC"])
    assert game.is_valid_word("edge")
    assert game.add_found_word("edge", "<@1>")
    assert not game.is_valid_word("EDGE")
    assert not game.is_complete()
    game.add_found_word("BADGEFC", "<@2>")
    assert game.is_complete()
    assert "🟦 <@2> **14 points**, 1 word, 1 pangram\n🟥 <@1> **1 point**, 1 word" in game.get_stats_embed().description


def test_round_trips_through_json():
    game = Game("E", list("ABCDFG"), ["EDGE", "BADGEFC"], ["BADGEFC"], reactions_enabled=True)
    game.add_found_word("EDGE", "<@1>")
    assert Game.from_dict(json.loads(json.dumps(game.to_dict()))).to_dict() == game.to_dict()


def test_points_and_ranks():
    # 100 points: a 14-point pangram, 6 more from FACADE and 80 from four-letter words
    words = ["BADGEFC", "FACADE"] + [a + b + c + "E" for a, b, c in product("ABCDEFG", repeat=3)][:80]
    game = Game("E", list("ABCDFG"), words, ["BADGEFC"])
    assert game.total_points() == 100
    assert game.rank() == "Beginner"
    ranks = {}
    for word in game.all_words[::-1]:
        game.add_found_word(word, "<@1>")
        ranks.setdefault(game.rank(), game.points())
    assert ranks == {"Beginner": 1, "Good Start": 2, "Moving Up": 5, "Good": 8, "Solid": 15, "Nice": 25,
                     "Great": 40, "Amazing": 50, "Genius": 70, "Queen Bee": 100}


def test_hints_count_words_by_start_and_length():
    game = Game("E", list("ABCDFG"), ["EDGE", "EDGED", "BADGE", "BADGEFC"], ["BADGEFC"])
    game.add_found_word("EDGED", "<@1>")
    table = game.get_hints_embed().description.split("```")[1].strip("\n").splitlines()
    assert [line.split() for line in table] == [
        ["4", "5", "7"], ["BA", "·", "1", "1"], ["ED", "1", "·", "·"], ["All", "1", "1", "1"],
    ]


def test_players_keep_their_cloth_and_share_one_when_they_run_out():
    game = big_game()
    for i, word in enumerate(game.all_words[:12]):
        game.add_found_word(word, f"<@{i % 10}>")
    squares = [square for square, _ in game.quilt()]
    assert len(set(squares[:8])) == 8
    assert squares[8:10] == [SHARED_FABRIC] * 2
    assert squares[10:] == squares[:2]


def test_next_rank():
    game = Game("E", list("ABCDFG"), ["EDGE", "BADGEFC"], ["BADGEFC"])
    game.add_found_word("BADGEFC", "<@1>")
    assert game.next_rank() == (1, "Queen Bee")
    game.add_found_word("EDGE", "<@1>")
    assert game.next_rank() is None
