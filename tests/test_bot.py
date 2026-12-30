import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession

import database
import main
from http_server import start_http_server

PUZZLE = {"center": "E", "outer": list("ABCDFG"), "words": ["EDGE", "BADGEFC"], "pangrams": ["BADGEFC"]}
GUILD, CHANNEL = 1, 2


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


def make_ctx(channel_id=CHANNEL):
    @asynccontextmanager
    async def typing():
        yield
    return SimpleNamespace(
        guild=SimpleNamespace(id=GUILD),
        channel=SimpleNamespace(id=channel_id, mention=f"<#{channel_id}>"),
        command="sb", send=AsyncMock(), typing=typing,
    )


def make_message(content, guild=True, channel_id=CHANNEL):
    return SimpleNamespace(
        content=content,
        author=SimpleNamespace(bot=False, mention="<@9>"),
        guild=SimpleNamespace(id=GUILD) if guild else None,
        channel=SimpleNamespace(id=channel_id, send=AsyncMock()),
        add_reaction=AsyncMock(),
    )


async def start(date_str=None):
    ctx = make_ctx()
    await main.sb.callback(ctx, date_str=date_str)
    return ctx


async def test_full_game(fetch):
    await start()
    first = make_message("edge")
    await main.on_message(first)
    first.channel.send.assert_not_awaited()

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
