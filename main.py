import asyncio
import logging
import os
import signal
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from io import BytesIO
from typing import Literal
from zoneinfo import ZoneInfo

import discord
from dateutil import parser as date_parser
from discord.ext import commands, tasks
from dotenv import load_dotenv

# Load environment variables from .env before importing modules that read them
load_dotenv()

import database  # noqa: E402
from board import QUEEN_BEE, RIBBON, draw_board, draw_quilt  # noqa: E402
from game_logic import RED, Game, day_name  # noqa: E402
from http_server import start_http_server  # noqa: E402
from leaderboard import leaderboard_embed, period_start, player_embed  # noqa: E402
from scraper import fetch_sb_data, get_sb_number  # noqa: E402

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Puzzles are dated in New York time, whatever timezone the host runs in
PUZZLE_TIMEZONE = ZoneInfo("America/New_York")

# The New York Times publishes at 3 AM; nytbee.com follows a little later
DAILY_HOUR = 3
DAILY_CHECK_MINUTES = 10

NO_GAME = "There's no game here. Start one with `;sb`."

# Active games by channel_id
active_games = {}

# Designated channel_id by server_id, mirroring the database
channel_configs = {}

# Held while a channel's game is started, changed or ended, so that a slow puzzle
# download can't start two games and a late save can't revive a finished one
channel_locks = defaultdict(asyncio.Lock)

# Held while dailies are posted, so that two checks can't post the same one
daily_lock = asyncio.Lock()

# Today's downloaded puzzle by date, so that retrying a failed post doesn't download it again
daily_puzzle = {}

def now():
    return datetime.now(PUZZLE_TIMEZONE)

class SpellingBeeBot(commands.Bot):
    http_runner = None

    # Runs once per process, unlike on_ready, which fires again after reconnects
    async def setup_hook(self):
        await database.init_db()
        channel_configs.update(await database.load_channel_configs())
        await restore_games()
        self.http_runner = await start_http_server(lambda: self.is_ready() and not self.is_closed())
        daily_loop.start()

    async def close(self):
        daily_loop.cancel()
        if self.http_runner:
            await self.http_runner.cleanup()
        await super().close()

async def restore_games():
    for session_data in await database.load_all_active_sessions():
        channel_id = session_data["channel_id"]
        session_id = session_data["session_id"]
        try:
            game = Game.from_dict(session_data["game_data"])
        except Exception:
            logging.exception(f"Error loading game session {session_id} for Channel {channel_id}")
            continue
        active_games[channel_id] = {"game": game, "session_id": session_id, "server_id": session_data["server_id"]}
        logging.info(f"Loaded active game for Channel {channel_id} (Session ID: {session_id}).")

intents = discord.Intents.default()
intents.message_content = True
bot = SpellingBeeBot(command_prefix=";", intents=intents)

@bot.event
async def on_ready():
    logging.info(f"Logged in as {bot.user.name} ({bot.user.id})")

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.NoPrivateMessage):
        reply = "This command only works in a server channel."
    elif isinstance(error, commands.MissingPermissions):
        reply = "You need to be a server administrator to do that."
    elif isinstance(error, commands.UserInputError):
        reply = "I didn't understand that. See `;sbhelp`."
    else:
        logging.error(f"Error in command {ctx.command}", exc_info=error)
        reply = "Something went wrong. Please try again."
    try:
        await ctx.send(reply)
    except discord.HTTPException:
        logging.warning(f"Could not report an error in Channel {ctx.channel.id}")

async def send_embeds(target, *posts, content=None):
    """Send embeds to a channel or context with their pictures, if the bot may attach files.

    posts are (embed, picture), and pictures (file name, bytes or path, "image" or "thumbnail", alt text).
    """
    channel = getattr(target, "channel", target)
    files = []
    if channel.permissions_for(channel.guild.me).attach_files:
        for embed, picture in posts:
            if picture:
                name, source, place, alt_text = picture
                file = discord.File(BytesIO(source) if isinstance(source, bytes) else source, filename=name, description=alt_text)
                files.append(file)
                getattr(embed, f"set_{place}")(url=file.uri)
    await target.send(content=content, embeds=[embed for embed, _ in posts], files=files)

async def start_post(game):
    """The embed that opens a game, and its picture."""
    embed = game.get_game_start_embed(get_sb_number(datetime.fromisoformat(game.puzzle_date)))
    image = await asyncio.to_thread(draw_board, game.center, "".join(game.outer))
    alt_text = f"Seven quilt patches with felt letters: {game.center} in the middle, {', '.join(game.outer)} around it."
    return embed, ("puzzle.jpg", image, "image", alt_text)

async def scores_post(game, title, reveal=False):
    """The game's scores, and its quilt once there is a word on it."""
    embed = game.get_stats_embed(title=title, reveal=reveal)
    if not game.found_words:
        return embed, None
    image = await asyncio.to_thread(draw_quilt, game.quilt(), len(game.all_words))
    alt_text = f"A quilt with {len(game.found_words)} of its {len(game.all_words)} patches sewn on, colored by who found each word."
    return embed, ("quilt.jpg", image, "image", alt_text)

async def activate_game(game, channel_id, server_id):
    """Make this the channel's game. Call with the channel's lock held."""
    session_id = str(uuid.uuid4())
    await database.clear_game_sessions(channel_id, server_id)
    await database.save_game_session(session_id, channel_id, server_id, game.to_dict())
    active_games[channel_id] = {"game": game, "session_id": session_id, "server_id": server_id}
    logging.info(f"Server {server_id}, Channel {channel_id}: Game started (Session: {session_id}).")

def played_elsewhere(channel_id, session):
    """Whether another channel of the server is still playing the same puzzle."""
    return session["game"].puzzle_date is not None and any(
        other_id != channel_id and other["server_id"] == session["server_id"]
        and other["game"].puzzle_date == session["game"].puzzle_date
        for other_id, other in active_games.items()
    )

async def save_session(channel_id, session):
    await database.save_game_session(session["session_id"], channel_id, session["server_id"], session["game"].to_dict())

async def end_game(channel_id, session, reveal):
    """Close the channel's game. Call with the channel's lock held.

    reveal says that its answers are now known, so the puzzle stops earning points.
    """
    if reveal and session["game"].puzzle_date:
        await database.mark_revealed(session["server_id"], session["game"].puzzle_date)
    active_games.pop(channel_id, None)
    await database.clear_game_sessions(channel_id, session["server_id"])

async def leaderboard_post(server_id, period, last_day, viewer_id=None):
    """The leaderboard's embed and its picture."""
    rows = await database.load_totals(server_id, period_start(period, last_day))
    embed = leaderboard_embed(rows, await database.load_play_days(server_id), period, last_day, viewer_id)
    return embed, ("ribbon.png", RIBBON, "thumbnail", "A blue prize ribbon with a bee on it.")

@tasks.loop(minutes=DAILY_CHECK_MINUTES)
async def daily_loop():
    try:
        await post_dailies()
    except Exception:  # An error that escaped would stop the loop for good
        logging.exception("Could not post the daily puzzles")

@daily_loop.before_loop
async def before_daily_loop():
    await bot.wait_until_ready()

async def post_dailies():
    """Post today's puzzle in every server that has dailies on and hasn't had it yet."""
    if now().hour < DAILY_HOUR:
        return
    today = now().date()
    async with daily_lock:
        due = await database.load_dailies_due(today.isoformat())
        if due and today not in daily_puzzle:
            data = await fetch_sb_data(today)
            if not data:  # Not published yet: the next check tries again
                return
            daily_puzzle.clear()
            daily_puzzle[today] = data
        for daily in due:
            server_id = daily["server_id"]
            channel_id = channel_configs.get(server_id) or daily["channel_id"]
            try:
                await post_daily(server_id, channel_id, daily_puzzle[today], today)
            except discord.HTTPException as e:
                logging.warning(f"Server {server_id}, Channel {channel_id}: could not post the daily puzzle: {e}")
            except Exception:
                logging.exception(f"Server {server_id}, Channel {channel_id}: could not post the daily puzzle")

async def post_daily(server_id, channel_id, data, today):
    """Replace the channel's game with today's puzzle, along with the old game's results."""
    channel = bot.get_channel(channel_id)
    if channel is None:
        logging.warning(f"Server {server_id}, Channel {channel_id}: the daily puzzle's channel is gone")
        return

    puzzle_date = today.isoformat()
    async with channel_locks[channel_id]:
        old = active_games.get(channel_id)
        if old and old["game"].puzzle_date == puzzle_date:
            # Someone already started it by hand
            old["game"].daily = True
            await save_session(channel_id, old)
        elif not await database.is_revealed(server_id, puzzle_date):
            game = Game(data["center"], data["outer"], data["words"], data["pangrams"], puzzle_date=puzzle_date, daily=True)
            posts = []
            show_missed = old and not played_elsewhere(channel_id, old)
            if old:
                game.reactions_enabled = old["game"].reactions_enabled
                day = old["game"].puzzle_date
                title = f"Results for {day_name(day)}" if day else "Final scores"
                posts.append(await scores_post(old["game"], title, reveal=show_missed))
            if today.weekday() == 0:
                posts.append(await leaderboard_post(server_id, "week", today - timedelta(days=1)))
            posts.append(await start_post(game))
            # Sent first, so that a failed post leaves the old game running
            await send_embeds(channel, *posts)
            if old:
                await end_game(channel_id, old, reveal=show_missed)
            await activate_game(game, channel_id, server_id)
        await database.mark_daily_posted(server_id, puzzle_date)

@bot.command()
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def sbdaily(ctx, setting: Literal["on", "off"]):
    """Turn the automatic daily puzzle on or off."""
    if setting == "off":
        await database.remove_daily(ctx.guild.id)
        await ctx.send("Daily puzzles are now **off**.")
        return
    if not await check_channel(ctx): return

    # A game in progress isn't cut short: dailies then start tomorrow
    today = now().date().isoformat()
    session = active_games.get(ctx.channel.id)
    wait = session is not None or await database.is_revealed(ctx.guild.id, today)
    await database.set_daily(ctx.guild.id, ctx.channel.id, today if wait else None)
    await ctx.send(
        "Daily puzzles are now **on** in this channel. "
        f"{'The next one' if wait else 'Each one'} comes soon after {DAILY_HOUR} AM New York time, with the previous game's results."
    )
    if not wait:
        await post_dailies()

@bot.command()
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def sbc(ctx):
    """Set the current channel as the dedicated Spelling Bee channel for this server."""
    server_id = ctx.guild.id
    channel_id = ctx.channel.id
    await database.set_channel_config(server_id, channel_id)
    channel_configs[server_id] = channel_id
    await ctx.send(f"The Spelling Bee now runs only in {ctx.channel.mention}.")
    logging.info(f"Server {server_id}: Spelling Bee channel set to {channel_id}")

@bot.command()
async def sbhelp(ctx):
    """Displays the list of Spelling Bee bot commands and their functionality."""
    help_embed = discord.Embed(
        title="How to play",
        description=(
            "Start a puzzle with `;sb`, then type words in the channel. Everyone plays together, and each word "
            "sews a patch onto the game's quilt in its finder's color. A bee marks a pangram, a word that uses all seven letters."
        ),
        color=RED
    )
    for name, lines in (
        ("Playing", (
            "`;sb` starts today's puzzle, `;sb 2026-03-29` an older one",
            "`;sbhint` counts the words left by first letters and length",
            "`;ans` lists the words found",
            "`;sbend` ends the game and shows what was missed",
            "`;sbreact` turns ✅ and 🔁 reactions to guesses on or off",
        )),
        ("Scores", (
            "`;sbscore` shows this game's scores and quilt",
            "`;sblb` ranks the server over 7 days, `;sblb month` over 30, `;sblb all` over all time",
            "`;sbstats` shows your points and streak, `;sbstats @player` someone else's",
        )),
        ("For server administrators", (
            "`;sbdaily on` posts every day's puzzle in this channel, `;sbdaily off` stops it",
            "`;sbc` keeps the bot to this channel",
        )),
    ):
        help_embed.add_field(name=name, value="\n".join(lines), inline=False)
    await ctx.send(embed=help_embed)

async def check_channel(ctx):
    configured_channel_id = channel_configs.get(ctx.guild.id)
    if configured_channel_id and ctx.channel.id != configured_channel_id:
        await ctx.send(f"The Spelling Bee is in <#{configured_channel_id}>.", delete_after=5)
        return False
    return True

@bot.command()
@commands.guild_only()
async def sb(ctx, *, date_str: str = None):
    """Start a Spelling Bee game."""
    if not await check_channel(ctx): return

    today = now().date()
    puzzle_date = today
    if date_str:
        try:
            puzzle_date = date_parser.parse(date_str).date()
        except (ValueError, OverflowError):
            await ctx.send("I couldn't read that date. Write it like `2026-03-29`.")
            return
        if puzzle_date > today:
            await ctx.send("That puzzle isn't out yet.")
            return

    async with channel_locks[ctx.channel.id]:
        if ctx.channel.id in active_games:
            await ctx.send("There's already a game here. End it with `;sbend` first.")
            return

        async with ctx.typing():
            data = await fetch_sb_data(puzzle_date)
            if not data and not date_str:
                # Today's puzzle may not be published yet
                puzzle_date -= timedelta(days=1)
                data = await fetch_sb_data(puzzle_date)

        if not data:
            wanted = f"the puzzle for {day_name(puzzle_date.isoformat())}" if date_str else "today's puzzle or yesterday's"
            await ctx.send(f"I couldn't get {wanted}. Try again in a few minutes.")
            return

        game = Game(data["center"], data["outer"], data["words"], data["pangrams"], puzzle_date=puzzle_date.isoformat())
        revealed = await database.is_revealed(ctx.guild.id, game.puzzle_date)
        await activate_game(game, ctx.channel.id, ctx.guild.id)

    note = "This server has already seen this puzzle's answers, so it won't count for the leaderboard." if revealed else None
    await send_embeds(ctx, await start_post(game), content=note)

@bot.command()
@commands.guild_only()
async def sbreact(ctx):
    """Toggle reactions."""
    if not await check_channel(ctx): return
    async with channel_locks[ctx.channel.id]:
        session = active_games.get(ctx.channel.id)
        if session:
            game = session["game"]
            game.reactions_enabled = not game.reactions_enabled
            await save_session(ctx.channel.id, session)
    if session:
        await ctx.send(f"Reactions to guesses are now **{'on' if game.reactions_enabled else 'off'}**.")
    else:
        await ctx.send(NO_GAME)

@bot.command()
@commands.guild_only()
async def sbend(ctx):
    """End the current game."""
    if not await check_channel(ctx): return
    async with channel_locks[ctx.channel.id]:
        session = active_games.get(ctx.channel.id)
        if session and session["game"].daily and not ctx.channel.permissions_for(ctx.author).manage_messages:
            await ctx.send("Only members who can manage messages can end the daily puzzle. It ends when the next one is posted.")
            return
        if session:
            # Ending it here mustn't spoil the puzzle for another channel
            show_missed = not played_elsewhere(ctx.channel.id, session)
            await end_game(ctx.channel.id, session, reveal=show_missed)
    if session:
        await send_embeds(ctx, await scores_post(session["game"], "Final scores", reveal=show_missed))
        logging.info(f"Server {ctx.guild.id}, Channel {ctx.channel.id}: Game ended (Session: {session['session_id']}).")
    else:
        await ctx.send(NO_GAME)

async def current_game(ctx):
    """The channel's game, or None after telling the player why there isn't one."""
    if not await check_channel(ctx): return None
    if ctx.channel.id not in active_games:
        await ctx.send(NO_GAME)
        return None
    return active_games[ctx.channel.id]["game"]

@bot.command()
@commands.guild_only()
async def sbhint(ctx):
    """Get hints."""
    if game := await current_game(ctx):
        await ctx.send(embed=game.get_hints_embed())

@bot.command(name="ans")
@commands.guild_only()
async def ans(ctx):
    """Show found words."""
    if game := await current_game(ctx):
        await ctx.send(embed=game.get_found_words_embed())

@bot.command()
@commands.guild_only()
async def sbscore(ctx):
    """Show the current game's scores."""
    if game := await current_game(ctx):
        await send_embeds(ctx, await scores_post(game, "Scores so far"))

@bot.command()
@commands.guild_only()
async def sblb(ctx, period: Literal["week", "month", "all"] = "week"):
    """Show the server's leaderboard."""
    if not await check_channel(ctx): return
    await send_embeds(ctx, await leaderboard_post(ctx.guild.id, period, now().date(), ctx.author.id))

@bot.command()
@commands.guild_only()
async def sbstats(ctx, player: discord.Member = None):
    """Show a player's stats."""
    if not await check_channel(ctx): return
    player = player or ctx.author
    days = await database.load_play_days(ctx.guild.id)
    await ctx.send(embed=player_embed(
        player.id, player.display_name, await database.load_totals(ctx.guild.id), days.get(player.id, []),
        await database.load_longest_word(ctx.guild.id, player.id), now().date()
    ))

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    # Process commands ONLY
    if message.content.startswith(bot.command_prefix):
        await bot.process_commands(message)
        return

    # Games only run in servers, so a direct message can't be a guess
    if message.guild is None:
        return

    configured_channel_id = channel_configs.get(message.guild.id)
    if configured_channel_id and message.channel.id != configured_channel_id:
        return

    if message.channel.id in active_games:
        guess = message.content.strip().upper()
        if len(guess.split()) == 1:
            await handle_guess(message, guess)

async def handle_guess(message, guess):
    channel_id = message.channel.id
    reaction = None
    news = []
    async with channel_locks[channel_id]:
        session = active_games.get(channel_id)
        if not session:  # The game ended while this guess waited
            return
        game = session["game"]

        if game.is_valid_word(guess):
            old_rank = game.rank()
            game.add_found_word(guess, message.author.mention)
            points, pangram = game.word_points(guess), guess in game.pangrams
            if game.puzzle_date:
                await database.record_find(
                    message.guild.id, game.puzzle_date, guess, message.author.id, points, pangram, now().date().isoformat()
                )
            if pangram:
                news.append(f"🐝 **Pangram!** {message.author.mention} found **{guess}** for {points} points.")
            if game.rank() != old_rank:
                news.append(f"New rank: {game.get_progress()}.")
            if game.is_complete():
                await end_game(channel_id, session, reveal=True)
            else:
                await save_session(channel_id, session)
            reaction = "✅"
        elif guess in game.found_words:
            reaction = "🔁"

    if reaction == "✅" and game.is_complete():
        queen = discord.Embed(title="Queen Bee!", description=f"You found all {len(game.all_words)} words.", color=RED)
        await send_embeds(
            message.channel,
            (queen, ("queen_bee.jpg", QUEEN_BEE, "image", "A patchwork bee wearing a crown.")),
            await scores_post(game, "The finished quilt"),
        )
        logging.info(f"Server {message.guild.id}, Channel {channel_id}: Queen Bee achieved.")
        return
    if news:
        await message.channel.send("\n".join(news), allowed_mentions=discord.AllowedMentions.none())
    if reaction and game.reactions_enabled:
        try:
            await message.add_reaction(reaction)
        except discord.HTTPException as e:
            logging.warning(f"Could not react in Channel {channel_id}: {e}")

def main():
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        sys.exit("DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token.")

    # Containers stop with SIGTERM; treat it like Ctrl+C so the bot disconnects cleanly
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    bot.run(token, log_handler=None)

if __name__ == "__main__":
    main()
