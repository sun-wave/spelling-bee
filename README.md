# Spelling Bee Discord Bot

## Features

*   **Start Game (`;sb <date>`):** Start a new Spelling Bee game. If no date is provided, it defaults to today's puzzle (New York time), or yesterday's if today's isn't out yet. You can specify a date in `YYYY-MM-DD` format (e.g., `;sb 2026-03-29`).
*   **Guessing:** Once a game is active, any single word message sent in the channel (not starting with the command prefix) will be treated as a guess.
*   **End Game (`;sbend`):** Ends the current Spelling Bee game in the channel and displays the final scores.
*   **Hints (`;sbhint`):** Provides hints for the active game, including a letter/length grid and two-letter combinations of remaining words.
*   **Found Words (`;ans`):** Displays all words that have been found so far in the current game.
*   **Toggle Reactions (`;sbreact`):** Toggles reactions (✅ for correct, 🔁 for already found) for the current Spelling Bee game.

## Usage

Invite your bot to a Discord server and use the following commands:

*   `;sb` - Start a new Spelling Bee game for today's puzzle.
*   `;sb 2026-03-29` - Start a Spelling Bee game for a specific date.
*   `;sbhint` - Get hints for the current active game.
*   `;ans` - See the words that have already been found.
*   `;sbreact` - Toggle reactions for word guesses.
*   `;sbend` - End the current game and see the final scores.
*   `;sbc` - (Admins) Make the current channel the only one the bot plays in.
*   `;sbhelp` - List the commands.

## Running the bot

1.  Create an application at the [Discord developer portal](https://discord.com/developers/applications), add a bot, and turn on its **Message Content Intent**.
2.  Invite it with the `bot` scope and the View Channels, Send Messages, Embed Links and Add Reactions permissions.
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
| `DATABASE_PATH` | `spelling_bee.db` | Where games are saved. Put it on a persistent disk, or games are lost on redeploy. |

`/` answers whenever the process is up, so point uptime pingers there. `/healthz` answers 503 while the bot isn't connected to Discord.

## Development

```sh
pip install -r requirements-dev.txt
ruff check .
pytest
```

Puzzles come from [nytbee.com](https://nytbee.com). If its page layout changes, `parse_puzzle` in `scraper.py` is the place to fix.

Happy puzzling!
