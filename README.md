# Spelling Bee Discord Bot

A quilting bee for your server: everyone plays the New York Times Spelling Bee together, and each word found sews another patch onto the game's quilt.

## Features

*   **Start Game (`;sb <date>`):** Start a new Spelling Bee game. If no date is provided, it defaults to today's puzzle (New York time), or yesterday's if today's isn't out yet. You can specify a date in `YYYY-MM-DD` format (e.g., `;sb 2026-03-29`).
*   **Daily Puzzle (`;sbdaily on`):** Posts each day's puzzle on its own, soon after 3 AM New York time, together with the previous game's results and the words nobody found. On Mondays it adds the last week's leaderboard.
*   **Guessing:** Once a game is active, any single word message sent in the channel (not starting with the command prefix) will be treated as a guess.
*   **Points and Ranks (`;sbscore`):** Words score as in the New York Times: 1 point for four letters, the word's length for longer ones, and 7 extra for a pangram. The bot announces pangrams and each new rank, from Beginner to Genius and Queen Bee.
*   **The Quilt:** `;sbscore` and the final results show the game as a quilt, with one patch for each of the puzzle's words. Patches are in their finder's cloth, matched to the colored square beside each name, and pangrams get a bee. Words still to find are chalk outlines. After eight players, newcomers share a white cloth.
*   **Leaderboard (`;sblb`):** Ranks the server's players over the last 7 days, 30 days or all time.
*   **Player Stats (`;sbstats`):** Points, words, pangrams, longest word, and current and best streaks.
*   **End Game (`;sbend`):** Ends the current Spelling Bee game in the channel and displays the final scores and the missed words. Ending a daily puzzle takes the Manage Messages permission.
*   **Hints (`;sbhint`):** Provides hints for the active game, a table counting the remaining words by their first two letters and their length.
*   **Found Words (`;ans`):** Displays all words that have been found so far in the current game.
*   **Toggle Reactions (`;sbreact`):** Toggles reactions (✅ for correct, 🔁 for already found) for the current Spelling Bee game.

## Usage

Invite your bot to a Discord server and use the following commands:

*   `;sb` - Start a new Spelling Bee game for today's puzzle.
*   `;sb 2026-03-29` - Start a Spelling Bee game for a specific date.
*   `;sbhint` - Get hints for the current active game.
*   `;ans` - See the words that have already been found.
*   `;sbscore` - See the current game's rank and scores.
*   `;sblb`, `;sblb month`, `;sblb all` - See the server's leaderboard.
*   `;sbstats`, `;sbstats @player` - See your stats, or another player's.
*   `;sbreact` - Toggle reactions for word guesses.
*   `;sbend` - End the current game and see the final scores.
*   `;sbdaily on`, `;sbdaily off` - (Admins) Post every day's puzzle automatically in this channel.
*   `;sbc` - (Admins) Make the current channel the only one the bot plays in.
*   `;sbhelp` - List the commands.

### How leaderboards and streaks count

*   In each server, the first player to find a word gets its points. Finding it again in a replay earns nothing.
*   Once a puzzle's missed words have been shown in a server, it no longer earns points there.
*   A streak counts consecutive daily puzzles in which you found a word, on the puzzle's day or the day after. Older puzzles earn points but don't extend streaks.
*   Words found before this version was installed aren't counted.

## Running the bot

1.  Create an application at the [Discord developer portal](https://discord.com/developers/applications), add a bot, and turn on its **Message Content Intent**.
2.  Invite it with the `bot` scope and the View Channels, Send Messages, Embed Links, Attach Files and Add Reactions permissions. Without Attach Files the bot still works, but posts no pictures. `assets/avatar.png` is a ready-made avatar for it.
3.  Copy `.env.example` to `.env` and set `DISCORD_TOKEN`.
4.  Start it with Python 3.11 or later:

    ```sh
    pip install -r requirements.txt
    python main.py
    ```

    or with Docker:

    ```sh
    docker build -t spelling-bee .
    docker run -d --env-file .env -e DATABASE_PATH=/data/spelling_bee.db -v spelling-bee:/data -p 8080:8080 spelling-bee
    ```

| Variable | Default | Purpose |
| --- | --- | --- |
| `DISCORD_TOKEN` | required | The bot's token. Never commit or log it. |
| `PORT` | `8080` | Port of the health check server. |
| `DATABASE_PATH` | `spelling_bee.db` | Where games, scores and settings are saved. Put it on a persistent disk, or they are lost on redeploy. |

`/` answers whenever the process is up, so point uptime pingers there. `/healthz` answers 503 while the bot isn't connected to Discord.

## Development

```sh
pip install -r requirements-dev.txt
ruff check .
pytest
```

Puzzles come from [nytbee.com](https://nytbee.com). If its page layout changes, `parse_puzzle` in `scraper.py` is the place to fix.

The pictures in `assets/` are rendered with Blender by `art/render.py`, which explains how to run it. `board.py` puts the puzzle's letters and the game's patches on them. To see new avatar art on Discord, upload `assets/avatar.png` in the developer portal.

Happy puzzling!
