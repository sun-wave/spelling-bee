import json
import os
from datetime import datetime

import aiosqlite

DB_NAME = os.getenv("DATABASE_PATH", "spelling_bee.db")

async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS server_configs (
                server_id INTEGER PRIMARY KEY,
                channel_id INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS game_sessions (
                session_id TEXT PRIMARY KEY,
                channel_id INTEGER,
                server_id INTEGER,
                game_data TEXT,
                timestamp TEXT
            )
        """)
        # The first find of each word of each puzzle in a server. Replaying a puzzle adds nothing.
        await db.execute("""
            CREATE TABLE IF NOT EXISTS finds (
                server_id INTEGER,
                puzzle_date TEXT,
                word TEXT,
                user_id INTEGER,
                points INTEGER,
                pangram INTEGER,
                found_on TEXT,
                PRIMARY KEY (server_id, puzzle_date, word)
            )
        """)
        # Puzzles whose answers a server has seen, so finds in them no longer count
        await db.execute("""
            CREATE TABLE IF NOT EXISTS revealed_puzzles (
                server_id INTEGER,
                puzzle_date TEXT,
                PRIMARY KEY (server_id, puzzle_date)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS dailies (
                server_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                last_posted TEXT
            )
        """)
        await db.commit()

async def set_channel_config(server_id, channel_id):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT OR REPLACE INTO server_configs (server_id, channel_id) VALUES (?, ?)",
            (server_id, channel_id)
        )
        await db.commit()

async def load_channel_configs():
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT server_id, channel_id FROM server_configs") as cursor:
            return dict(await cursor.fetchall())

async def save_game_session(session_id, channel_id, server_id, game_data):
    async with aiosqlite.connect(DB_NAME) as db:
        timestamp = datetime.now().isoformat()
        await db.execute("""
            INSERT OR REPLACE INTO game_sessions (session_id, channel_id, server_id, game_data, timestamp)
            VALUES (?, ?, ?, ?, ?)
        """, (
            session_id,
            channel_id,
            server_id,
            json.dumps(game_data), # Store game_data as JSON string
            timestamp
        ))
        await db.commit()

async def clear_game_sessions(channel_id, server_id):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "DELETE FROM game_sessions WHERE channel_id = ? AND server_id = ?",
            (channel_id, server_id)
        )
        await db.commit()

async def load_all_active_sessions():
    async with aiosqlite.connect(DB_NAME) as db:
        # Subquery to get the latest session_id for each channel_id and server_id
        async with db.execute("""
            SELECT
                s1.session_id, s1.channel_id, s1.server_id, s1.game_data
            FROM
                game_sessions s1
            INNER JOIN (
                SELECT
                    channel_id, server_id, MAX(timestamp) as max_timestamp
                FROM
                    game_sessions
                GROUP BY
                    channel_id, server_id
            ) AS s2
            ON s1.channel_id = s2.channel_id AND s1.server_id = s2.server_id AND s1.timestamp = s2.max_timestamp
        """) as cursor:
            rows = await cursor.fetchall()
            sessions = []
            for row in rows:
                session_id, channel_id, server_id, game_data_json = row
                sessions.append({
                    "session_id": session_id,
                    "channel_id": channel_id,
                    "server_id": server_id,
                    "game_data": json.loads(game_data_json)
                })
            return sessions

async def _write(sql, parameters):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(sql, parameters)
        await db.commit()

async def _read(sql, parameters=()):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, parameters) as cursor:
            return [dict(row) for row in await cursor.fetchall()]

async def record_find(server_id, puzzle_date, word, user_id, points, pangram, found_on):
    """Credit a player, unless the word was already credited or the answers were revealed."""
    await _write("""
        INSERT OR IGNORE INTO finds (server_id, puzzle_date, word, user_id, points, pangram, found_on)
        SELECT ?1, ?2, ?3, ?4, ?5, ?6, ?7
        WHERE NOT EXISTS (SELECT 1 FROM revealed_puzzles WHERE server_id = ?1 AND puzzle_date = ?2)
    """, (server_id, puzzle_date, word, user_id, points, pangram, found_on))

async def mark_revealed(server_id, puzzle_date):
    await _write("INSERT OR IGNORE INTO revealed_puzzles VALUES (?, ?)", (server_id, puzzle_date))

async def is_revealed(server_id, puzzle_date):
    return bool(await _read(
        "SELECT 1 FROM revealed_puzzles WHERE server_id = ? AND puzzle_date = ?", (server_id, puzzle_date)
    ))

async def load_totals(server_id, since=None):
    """Each player's points, words and pangrams found on or after a day, best first."""
    return await _read("""
        SELECT user_id, SUM(points) AS points, COUNT(*) AS words, SUM(pangram) AS pangrams
        FROM finds WHERE server_id = ? AND found_on >= ?
        GROUP BY user_id ORDER BY points DESC, words DESC, user_id
    """, (server_id, since.isoformat() if since else ""))

async def load_play_days(server_id):
    """The puzzles each player found a word in while they were current, as {user_id: [date]}.

    The next day still counts, because a puzzle stays up until the following one is posted.
    """
    days = {}
    for row in await _read("""
        SELECT DISTINCT user_id, puzzle_date FROM finds
        WHERE server_id = ? AND julianday(found_on) - julianday(puzzle_date) <= 1
    """, (server_id,)):
        days.setdefault(row["user_id"], []).append(row["puzzle_date"])
    return days

async def load_longest_word(server_id, user_id):
    rows = await _read(
        "SELECT word FROM finds WHERE server_id = ? AND user_id = ? ORDER BY LENGTH(word) DESC, found_on LIMIT 1",
        (server_id, user_id)
    )
    return rows[0]["word"] if rows else None

async def set_daily(server_id, channel_id, last_posted=None):
    await _write("INSERT OR REPLACE INTO dailies VALUES (?, ?, ?)", (server_id, channel_id, last_posted))

async def remove_daily(server_id):
    await _write("DELETE FROM dailies WHERE server_id = ?", (server_id,))

async def mark_daily_posted(server_id, puzzle_date):
    await _write("UPDATE dailies SET last_posted = ? WHERE server_id = ?", (puzzle_date, server_id))

async def load_dailies_due(puzzle_date):
    """The servers that haven't had this day's puzzle."""
    return await _read(
        "SELECT server_id, channel_id FROM dailies WHERE last_posted IS NOT ?", (puzzle_date,)
    )
