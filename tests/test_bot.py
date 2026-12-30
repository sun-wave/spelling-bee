import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from aiohttp import ClientSession
from PIL import Image

import database
import main
from http_server import start_http_server

PUZZLE = {"center": "E", "outer": list("ABCDFG"), "words": ["EDGE", "BADGEFC"], "pangrams": ["BADGEFC"]}
GUILD, CHANNEL = 1, 2
MONDAY, TUESDAY, WEDNESDAY = "2026-12-28", "2026-12-29", "2026-12-30"


@pytest.fixture(autouse=True)
async def clean_state(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "test.db"))
    for state in (main.active_games, main.channel_configs, main.channel_locks):
        state.clear()
    await database.init_db()


@pytest.fixture
def fetch(monkeypatch):
    mock = AsyncMock(return_value=PUZZLE)
    monkeypatch.setattr(main, "fetch_sb_data", mock)
    return mock


@pytest.fixture
def clock(monkeypatch):
    """Sets the time in New York."""
    def set_time(day, hour=12):
        monkeypatch.setattr(main, "now", lambda: datetime.fromisoformat(day).replace(hour=hour, tzinfo=main.PUZZLE_TIMEZONE))
    set_time(TUESDAY)
    return set_time


@pytest.fixture
def daily_channel(monkeypatch):
    """The channel the bot finds when it posts a daily."""
    channel = make_channel()
    monkeypatch.setattr(main.bot, "get_channel", lambda channel_id: channel if channel_id == CHANNEL else None)
    return channel


def make_channel(channel_id=CHANNEL, attach_files=True, manage_messages=False):
    permissions = SimpleNamespace(attach_files=attach_files, manage_messages=manage_messages)
    return SimpleNamespace(
        id=channel_id, mention=f"<#{channel_id}>", guild=SimpleNamespace(id=GUILD, me="the bot"),
        send=AsyncMock(), permissions_for=lambda member: permissions,
    )


def make_ctx(channel_id=CHANNEL, player=9, **permissions):
    @asynccontextmanager
    async def typing():
        yield
    channel = make_channel(channel_id, **permissions)
    return SimpleNamespace(
        guild=channel.guild, channel=channel, command="sb", send=AsyncMock(), typing=typing,
        author=SimpleNamespace(id=player, display_name=f"Player {player}"),
    )


def make_message(content, guild=True, channel_id=CHANNEL, player=9):
    channel = make_channel(channel_id)
    return SimpleNamespace(
        content=content,
        author=SimpleNamespace(bot=False, id=player, mention=f"<@{player}>"),
        guild=channel.guild if guild else None,
        channel=channel,
        add_reaction=AsyncMock(),
    )


async def guess(word, **kwargs):
    message = make_message(word, **kwargs)
    await main.on_message(message)
    return message


async def totals():
    return {row["user_id"]: row["points"] for row in await database.load_totals(GUILD)}


async def start(date_str=None):
    ctx = make_ctx()
    await main.sb.callback(ctx, date_str=date_str)
    return ctx


async def test_full_game(fetch):
    await start()
    first = make_message("edge")
    await main.on_message(first)
    assert "reached" in first.channel.send.await_args.args[0]

    last = make_message("badgefc")
    await main.on_message(last)
    assert "QUEEN BEE" in last.channel.send.await_args.kwargs["content"]
    assert main.active_games == {}
    assert await database.load_all_active_sessions() == []


async def test_game_and_reaction_setting_survive_a_restart(fetch):
    await start()
    await main.sbreact.callback(make_ctx())
    await main.on_message(make_message("edge"))

    main.active_games.clear()
    await main.restore_games()
    game = main.active_games[CHANNEL]["game"]
    assert game.found_words == {"EDGE": "<@9>"}
    assert game.reactions_enabled


async def test_reactions(fetch):
    await start()
    await main.sbreact.callback(make_ctx())
    for expected in ("✅", "🔁"):
        message = make_message("edge")
        await main.on_message(message)
        message.add_reaction.assert_awaited_once_with(expected)


async def test_simultaneous_starts_create_one_game(fetch):
    async def slow(date):
        await asyncio.sleep(0.01)
        return PUZZLE
    fetch.side_effect = slow
    first, second = await asyncio.gather(start(), start())
    assert fetch.await_count == 1
    assert "already active" in second.send.await_args.args[0]


async def test_falls_back_to_yesterday_only_without_a_date(fetch):
    fetch.return_value = None
    ctx = await start("2026-03-29")
    assert fetch.await_count == 1
    assert "2026-03-29" in ctx.send.await_args.args[0]

    fetch.reset_mock()
    fetch.side_effect = [None, PUZZLE]
    await start()
    today, yesterday = [call.args[0] for call in fetch.await_args_list]
    assert today == datetime.now(main.PUZZLE_TIMEZONE).date()
    assert (today - yesterday).days == 1
    assert CHANNEL in main.active_games


@pytest.mark.parametrize("date_str, reply", [
    ("nonsense", "Invalid date"),
    ("9" * 30, "Invalid date"),
    ("2999-01-01", "isn't out yet"),
])
async def test_bad_dates(fetch, date_str, reply):
    ctx = await start(date_str)
    assert reply in ctx.send.await_args.args[0]
    fetch.assert_not_awaited()


async def test_direct_messages_are_ignored():
    await main.on_message(make_message("edge", guild=False))


async def test_guesses_outside_the_designated_channel_are_ignored(fetch):
    await start()
    ctx = make_ctx(channel_id=99)
    ctx.channel.mention = "<#99>"
    await main.sbc.callback(ctx)
    assert await database.load_channel_configs() == {GUILD: 99}
    await main.on_message(make_message("edge"))
    assert main.active_games[CHANNEL]["game"].found_words == {}


async def test_end_game(fetch):
    await start()
    await main.sbend.callback(make_ctx())
    assert main.active_games == {}
    assert await database.load_all_active_sessions() == []


async def test_health_endpoints(monkeypatch, unused_tcp_port):
    monkeypatch.setenv("PORT", str(unused_tcp_port))
    ready = False
    runner = await start_http_server(lambda: ready)
    try:
        async with ClientSession(f"http://127.0.0.1:{unused_tcp_port}") as session:
            assert (await session.get("/")).status == 200
            assert (await session.get("/healthz")).status == 503
            ready = True
            assert (await session.get("/healthz")).status == 200
    finally:
        await runner.cleanup()


def test_refuses_to_start_without_a_token(monkeypatch):
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="DISCORD_TOKEN"):
        main.main()


async def test_start_shows_the_board_only_when_files_are_allowed(fetch):
    ctx = await start("2026-03-29")
    sent = ctx.send.await_args.kwargs
    assert sent["embeds"][0].image.url == "attachment://puzzle.jpg"
    assert Image.open(BytesIO(sent["files"][0].fp.read())).size == (800, 800)

    main.active_games.clear()
    ctx = make_ctx(attach_files=False)
    await main.sb.callback(ctx, date_str="2026-03-29")
    sent = ctx.send.await_args.kwargs
    assert sent["files"] == [] and sent["embeds"][0].image.url is None


async def test_pangrams_and_ranks_are_announced(fetch, clock):
    fetch.return_value = {**PUZZLE, "words": [*PUZZLE["words"], "FACE", "BEAD"]}
    await start()
    text = (await guess("badgefc")).channel.send.await_args.args[0]
    assert "Pangram" in text and "14 points" in text and "**Genius** with 14 of 17" in text
    assert not (await guess("edge")).channel.send.await_count


async def test_words_are_credited_once_per_server(fetch, clock):
    fetch.return_value = {**PUZZLE, "words": [*PUZZLE["words"], "FACE"]}
    await start()
    await guess("edge", player=1)
    await guess("badgefc", player=2)
    assert await totals() == {1: 1, 2: 14}

    # Ending the game reveals FACE, so a replay earns nothing
    ctx = make_ctx()
    await main.sbend.callback(ctx)
    assert "||FACE||" in ctx.send.await_args.kwargs["embed"].fields[-1].value
    ctx = await start()
    assert "won't count" in ctx.send.await_args.kwargs["content"]
    for word in ("edge", "face"):
        await guess(word, player=3)
    assert await totals() == {1: 1, 2: 14}


async def test_ending_a_game_does_not_spoil_it_for_another_channel(fetch, clock):
    await start()
    other = make_ctx(channel_id=50)
    await main.sb.callback(other, date_str=None)
    await main.sbend.callback(other)
    assert "Missed" not in str(other.send.await_args.kwargs["embed"].to_dict())
    await guess("edge")
    assert await totals() == {9: 1}


async def test_games_saved_by_the_previous_version_still_work():
    old = {"center": "E", "outer": list("ABCDFG"), "all_words": ["EDGE", "BADGEFC"], "pangrams": ["BADGEFC"],
           "found_words": {"EDGE": "<@1>"}, "scores": {"<@1>": 1}, "found_pangrams": {}, "all_letters": list("ABCDEFG"),
           "reactions_enabled": True}
    await database.save_game_session("old", CHANNEL, GUILD, old)
    await main.restore_games()
    last = await guess("badgefc")
    assert "QUEEN BEE" in last.channel.send.await_args.kwargs["content"]
    assert await totals() == {}


async def test_daily_replaces_yesterdays_game_once(fetch, clock, daily_channel):
    ctx = make_ctx()
    await main.sbdaily.callback(ctx, "on")
    assert daily_channel.send.await_count == 1
    await guess("edge")

    clock(WEDNESDAY, hour=2)
    await main.post_dailies()
    assert daily_channel.send.await_count == 1  # Not out yet

    clock(WEDNESDAY, hour=3)
    await asyncio.gather(main.post_dailies(), main.post_dailies())
    assert daily_channel.send.await_count == 2
    results, puzzle = daily_channel.send.await_args.kwargs["embeds"]
    assert TUESDAY in results.title and "||BADGEFC||" in results.fields[-1].value
    assert WEDNESDAY in puzzle.description
    game = main.active_games[CHANNEL]["game"]
    assert game.puzzle_date == WEDNESDAY and game.daily and not game.found_words
    assert await database.is_revealed(GUILD, TUESDAY)


async def test_daily_waits_until_the_puzzle_is_published(fetch, clock, daily_channel):
    fetch.return_value = None
    await main.sbdaily.callback(make_ctx(), "on")
    daily_channel.send.assert_not_awaited()
    fetch.return_value = PUZZLE
    await main.post_dailies()
    assert daily_channel.send.await_count == 1


async def test_a_failed_daily_keeps_the_old_game_and_is_retried(fetch, clock, daily_channel):
    await main.sbdaily.callback(make_ctx(), "on")
    clock(WEDNESDAY)
    daily_channel.send.side_effect = discord.HTTPException(SimpleNamespace(status=500, reason=""), "down")
    await main.post_dailies()
    assert main.active_games[CHANNEL]["game"].puzzle_date == TUESDAY
    daily_channel.send.side_effect = None
    await main.post_dailies()
    assert main.active_games[CHANNEL]["game"].puzzle_date == WEDNESDAY


async def test_one_servers_missing_channel_does_not_stop_the_others(fetch, clock, daily_channel):
    await database.set_daily(0, 404)
    await database.set_daily(GUILD, CHANNEL)
    await main.post_dailies()
    assert daily_channel.send.await_count == 1


async def test_turning_dailies_on_does_not_cut_a_game_short(fetch, clock, daily_channel):
    await start("2026-03-29")
    await main.sbdaily.callback(make_ctx(), "on")
    await main.post_dailies()
    daily_channel.send.assert_not_awaited()
    clock(WEDNESDAY)
    await main.post_dailies()
    assert daily_channel.send.await_count == 1


async def test_a_puzzle_started_by_hand_becomes_the_daily(fetch, clock, daily_channel):
    await database.set_daily(GUILD, CHANNEL)
    await start()
    await guess("edge")
    await main.post_dailies()
    daily_channel.send.assert_not_awaited()
    game = main.active_games[CHANNEL]["game"]
    assert game.daily and "EDGE" in game.found_words


async def test_mondays_daily_includes_last_weeks_leaderboard(fetch, clock, daily_channel):
    clock("2026-12-27")
    await main.sbdaily.callback(make_ctx(), "on")
    await guess("edge")
    clock(MONDAY)
    await main.post_dailies()
    sent = daily_channel.send.await_args.kwargs
    assert "<@9>" in sent["embeds"][1].description
    assert [file.filename for file in sent["files"]] == ["trophy.png", "puzzle.jpg"]


async def test_dailies_can_be_turned_off(fetch, clock, daily_channel):
    await main.sbdaily.callback(make_ctx(), "on")
    await main.sbdaily.callback(make_ctx(), "off")
    clock(WEDNESDAY)
    await main.post_dailies()
    assert daily_channel.send.await_count == 1


async def test_only_message_managers_can_end_the_daily(fetch, clock, daily_channel):
    await main.sbdaily.callback(make_ctx(), "on")
    await main.sbend.callback(make_ctx())
    assert CHANNEL in main.active_games
    await main.sbend.callback(make_ctx(manage_messages=True))
    assert main.active_games == {}


async def test_leaderboard_and_stats_commands(fetch, clock):
    clock(TUESDAY)
    await start()
    await guess("edge")
    clock(WEDNESDAY)
    ctx = make_ctx()
    await main.sblb.callback(ctx, "week")
    assert "🥇 <@9>: **1 point**, 1 word" in ctx.send.await_args.kwargs["embeds"][0].description
    await main.sbstats.callback(ctx, None)
    fields = {field.name: field.value for field in ctx.send.await_args.kwargs["embed"].fields}
    assert fields["Current streak"] == "1 day" and fields["Longest word"] == "EDGE" and fields["Server place"] == "🥇 1 of 1"


async def test_old_puzzles_earn_points_but_not_streaks(fetch, clock):
    await start("2026-03-29")
    await guess("edge")
    assert await totals() == {9: 1}
    assert await database.load_play_days(GUILD) == {}
