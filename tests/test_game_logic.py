import json
from itertools import product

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
    assert "more" in game.get_stats_embed().fields[0].value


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
    assert "<@2>: 1 word (1 pangram)" in game.get_stats_embed().fields[0].value


def test_round_trips_through_json():
    game = Game("E", list("ABCDFG"), ["EDGE", "BADGEFC"], ["BADGEFC"], reactions_enabled=True)
    game.add_found_word("EDGE", "<@1>")
    assert Game.from_dict(json.loads(json.dumps(game.to_dict()))).to_dict() == game.to_dict()
