import asyncio
import logging
import os
import signal
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from dateutil import parser as date_parser
from discord.ext import commands
from dotenv import load_dotenv

# Load environment variables from .env before importing modules that read them
load_dotenv()

from database import (  # noqa: E402
    clear_game_sessions,
    init_db,
    load_all_active_sessions,
    load_channel_configs,
    save_game_session,
    set_channel_config,
)
from game_logic import Game  # noqa: E402
from http_server import start_http_server  # noqa: E402
from scraper import fetch_sb_data, get_sb_number  # noqa: E402

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Puzzles are dated in New York time, whatever timezone the host runs in
PUZZLE_TIMEZONE = ZoneInfo("America/New_York")

# Active games by channel_id
active_games = {}

# Designated channel_id by server_id, mirroring the database
channel_configs = {}

# Held while a channel's game is started, changed or ended, so that a slow puzzle
# download can't start two games and a late save can't revive a finished one
channel_locks = defaultdict(asyncio.Lock)

class SpellingBeeBot(commands.Bot):
    http_runner = None

    # Runs once per process, unlike on_ready, which fires again after reconnects
    async def setup_hook(self):
        await init_db()
        channel_configs.update(await load_channel_configs())
        await restore_games()
        self.http_runner = await start_http_server(lambda: self.is_ready() and not self.is_closed())

    async def close(self):
        if self.http_runner:
            await self.http_runner.cleanup()
        await super().close()

async def restore_games():
    for session_data in await load_all_active_sessions():
        channel_id = session_data["channel_id"]
        session_id = session_data["session_id"]
        try:
            game = Game.from_dict(session_data["game_data"])
        except Exception:
            logging.exception(f"Error loading game session {session_id} for Channel {channel_id}")
            continue
        active_games[channel_id] = {"game": game, "session_id": session_id}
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

@bot.command()
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def sbc(ctx):
    """Set the current channel as the dedicated Spelling Bee channel for this server."""
    server_id = ctx.guild.id
    channel_id = ctx.channel.id
    await set_channel_config(server_id, channel_id)
    channel_configs[server_id] = channel_id
    await ctx.send(f"This channel ({ctx.channel.mention}) has been set as the Spelling Bee channel for this server.")
    logging.info(f"Server {server_id}: Spelling Bee channel set to {channel_id}")

@bot.command()
async def sbhelp(ctx):
    """Displays the list of Spelling Bee bot commands and their functionality."""
    help_embed = discord.Embed(
        title="Spelling Bee Bot Commands",
        description="Here's how you can play the Spelling Bee game:",
        color=0xF7DA21
    )
    help_embed.add_field(
        name="`;sb <date>`",
        value="Start a new Spelling Bee game. Date is optional (YYYY-MM-DD).",
        inline=False
    )
    help_embed.add_field(
        name="`;sbend`",
        value="End the current game and display final scores.",
        inline=False
    )
    help_embed.add_field(
        name="`;sbhint`",
        value="Get hints for the current active game.",
        inline=False
    )
    help_embed.add_field(
        name="`;ans`",
        value="Show found words grouped by their first two letters.",
        inline=False
    )
    help_embed.add_field(
        name="`;sbreact`",
        value="Toggle ✅/🔁 reactions for guesses.",
        inline=False
    )
    help_embed.add_field(
        name="`;sbc` (Admin Only)",
        value="Set the current channel as the dedicated Spelling Bee channel.",
        inline=False
    )
    help_embed.set_footer(text="Happy puzzling! Commands start with ';'")
    await ctx.send(embed=help_embed)

async def check_channel(ctx):
    configured_channel_id = channel_configs.get(ctx.guild.id)
    if configured_channel_id and ctx.channel.id != configured_channel_id:
        await ctx.send(f"Please use the designated Spelling Bee channel: <#{configured_channel_id}>", delete_after=5)
        return False
    return True

@bot.command()
@commands.guild_only()
async def sb(ctx, *, date_str: str = None):
    """Start a Spelling Bee game."""
    if not await check_channel(ctx): return

    today = datetime.now(PUZZLE_TIMEZONE).date()
    puzzle_date = today
    if date_str:
        try:
            puzzle_date = date_parser.parse(date_str).date()
        except (ValueError, OverflowError):
            await ctx.send("Invalid date format. Use YYYY-MM-DD.")
            return
        if puzzle_date > today:
            await ctx.send("That puzzle isn't out yet.")
            return

    async with channel_locks[ctx.channel.id]:
        if ctx.channel.id in active_games:
            await ctx.send("A game is already active. End it with `;sbend` first.")
            return

        async with ctx.typing():
            data = await fetch_sb_data(puzzle_date)
            if not data and not date_str:
                # Today's puzzle may not be published yet
                puzzle_date -= timedelta(days=1)
                data = await fetch_sb_data(puzzle_date)

        if not data:
            wanted = f"for {puzzle_date}" if date_str else "for today or yesterday"
            await ctx.send(f"Error: Could not retrieve Spelling Bee data {wanted}.")
            return

        game = Game(data["center"], data["outer"], data["words"], data["pangrams"])
        session_id = str(uuid.uuid4())
        await clear_game_sessions(ctx.channel.id, ctx.guild.id)
        await save_game_session(session_id, ctx.channel.id, ctx.guild.id, game.to_dict())
        active_games[ctx.channel.id] = {"game": game, "session_id": session_id}

    await ctx.send(embed=game.get_game_start_embed(get_sb_number(puzzle_date), puzzle_date.isoformat()))
    logging.info(f"Server {ctx.guild.id}, Channel {ctx.channel.id}: Game started (Session: {session_id}).")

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
            await save_game_session(session["session_id"], ctx.channel.id, ctx.guild.id, game.to_dict())
    if session:
        await ctx.send(f"Word reactions are now **{'enabled' if game.reactions_enabled else 'disabled'}**.")
    else:
        await ctx.send("No active game in this channel.")

@bot.command()
@commands.guild_only()
async def sbend(ctx):
    """End the current game."""
    if not await check_channel(ctx): return
    async with channel_locks[ctx.channel.id]:
        session = active_games.pop(ctx.channel.id, None)
        if session:
            await clear_game_sessions(ctx.channel.id, ctx.guild.id)
    if session:
        await ctx.send("Game ended manually.", embed=session["game"].get_stats_embed(title="Spelling Bee - Final Results"))
        logging.info(f"Server {ctx.guild.id}, Channel {ctx.channel.id}: Game ended (Session: {session['session_id']}).")
    else:
        await ctx.send("No active game to end.")

@bot.command()
@commands.guild_only()
async def sbhint(ctx):
    """Get hints."""
    if not await check_channel(ctx): return
    if ctx.channel.id in active_games:
        await ctx.send(embed=active_games[ctx.channel.id]["game"].get_hints_embed())
    else:
        await ctx.send("No active game in this channel.")

@bot.command(name="ans")
@commands.guild_only()
async def ans(ctx):
    """Show found words."""
    if not await check_channel(ctx): return
    if ctx.channel.id in active_games:
        await ctx.send(embed=active_games[ctx.channel.id]["game"].get_found_words_embed())
    else:
        await ctx.send("No active game in this channel.")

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
    async with channel_locks[channel_id]:
        session = active_games.get(channel_id)
        if not session:  # The game ended while this guess waited
            return
        game = session["game"]

        if game.is_valid_word(guess):
            game.add_found_word(guess, message.author.mention)
            if game.is_complete():
                active_games.pop(channel_id)
                await clear_game_sessions(channel_id, message.guild.id)
            else:
                await save_game_session(session["session_id"], channel_id, message.guild.id, game.to_dict())
            reaction = "✅"
        elif guess in game.found_words:
            reaction = "🔁"

    if reaction == "✅" and game.is_complete():
        await message.channel.send(
            content="🐝 **QUEEN BEE!** 🐝 All words found!",
            embed=game.get_stats_embed(title="Spelling Bee - Queen Bee Victory!")
        )
        logging.info(f"Server {message.guild.id}, Channel {channel_id}: Queen Bee achieved.")
    elif reaction and game.reactions_enabled:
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
