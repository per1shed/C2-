from __future__ import annotations

import calendar
import datetime as dt
from pathlib import Path
from typing import NamedTuple

import aiosqlite

from timezone_utils import today_local
from work_types import WORK_TYPE_IDS

DB_PATH = Path(__file__).resolve().parent / "progress.db"


class DayEntry(NamedTuple):
    hours: float
    is_rest: bool


class WorkLog(NamedTuple):
    id: int
    user_id: int
    entry_date: dt.date
    hours: float
    work_type: str
    created_at: str


async def _ensure_is_rest_column(db: aiosqlite.Connection) -> None:
    cursor = await db.execute("PRAGMA table_info(entries)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "is_rest" not in columns:
        await db.execute(
            "ALTER TABLE entries ADD COLUMN is_rest INTEGER NOT NULL DEFAULT 0"
        )


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                joined_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                user_id INTEGER NOT NULL,
                entry_date TEXT NOT NULL,
                hours REAL NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                is_rest INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, entry_date)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS work_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                entry_date TEXT NOT NULL,
                hours REAL NOT NULL,
                work_type TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_work_logs_user_date
            ON work_logs (user_id, entry_date)
            """
        )
        await _ensure_is_rest_column(db)
        await db.commit()


async def register_user(user_id: int, display_name: str) -> None:
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO users (user_id, display_name, joined_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                display_name = excluded.display_name
            """,
            (user_id, display_name, now),
        )
        await db.commit()


async def get_registered_users() -> list[tuple[int, str]]:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT user_id, display_name FROM users
            ORDER BY display_name COLLATE NOCASE, user_id
            """
        )
        rows = await cursor.fetchall()
    return [(int(uid), name or f"ID {uid}") for uid, name in rows]


async def get_partner_id(user_id: int) -> int | None:
    users = await get_registered_users()
    others = [uid for uid, _ in users if uid != user_id]
    return others[0] if others else None


async def user_exists(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM users WHERE user_id = ? LIMIT 1",
            (user_id,),
        )
        row = await cursor.fetchone()
    return row is not None


async def _sync_daily_entry(
    db: aiosqlite.Connection,
    user_id: int,
    entry_date: dt.date,
    display_name: str,
) -> None:
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    cursor = await db.execute(
        """
        SELECT COALESCE(SUM(hours), 0) FROM work_logs
        WHERE user_id = ? AND entry_date = ?
        """,
        (user_id, entry_date.isoformat()),
    )
    total_hours = float((await cursor.fetchone())[0])
    await db.execute(
        """
        INSERT INTO entries (
            user_id, entry_date, hours, display_name, updated_at, is_rest
        )
        VALUES (?, ?, ?, ?, ?, 0)
        ON CONFLICT(user_id, entry_date) DO UPDATE SET
            hours = excluded.hours,
            display_name = excluded.display_name,
            updated_at = excluded.updated_at,
            is_rest = 0
        """,
        (user_id, entry_date.isoformat(), total_hours, display_name, now),
    )


async def add_work_log(
    user_id: int,
    entry_date: dt.date,
    hours: float,
    work_type: str,
    display_name: str,
) -> None:
    if work_type not in WORK_TYPE_IDS:
        raise ValueError(f"Unknown work type: {work_type}")
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO work_logs (user_id, entry_date, hours, work_type, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, entry_date.isoformat(), hours, work_type, now),
        )
        await _sync_daily_entry(db, user_id, entry_date, display_name)
        await db.commit()


async def mark_rest_day(
    user_id: int,
    entry_date: dt.date,
    display_name: str,
) -> None:
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM work_logs WHERE user_id = ? AND entry_date = ?",
            (user_id, entry_date.isoformat()),
        )
        await db.execute(
            """
            INSERT INTO entries (
                user_id, entry_date, hours, display_name, updated_at, is_rest
            )
            VALUES (?, ?, 0, ?, ?, 1)
            ON CONFLICT(user_id, entry_date) DO UPDATE SET
                hours = 0,
                display_name = excluded.display_name,
                updated_at = excluded.updated_at,
                is_rest = 1
            """,
            (user_id, entry_date.isoformat(), display_name, now),
        )
        await db.commit()


async def upsert_entry(
    user_id: int,
    entry_date: dt.date,
    hours: float,
    display_name: str,
    *,
    is_rest: bool = False,
) -> None:
    """Для автозаполнения пропущенных дней нулём."""
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO entries (
                user_id, entry_date, hours, display_name, updated_at, is_rest
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, entry_date) DO NOTHING
            """,
            (
                user_id,
                entry_date.isoformat(),
                hours,
                display_name,
                now,
                int(is_rest),
            ),
        )
        await db.commit()


async def get_entry(user_id: int, entry_date: dt.date) -> DayEntry | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT hours, is_rest FROM entries
            WHERE user_id = ? AND entry_date = ?
            """,
            (user_id, entry_date.isoformat()),
        )
        row = await cursor.fetchone()
    if not row:
        return None
    return DayEntry(float(row[0]), bool(row[1]))


async def entry_exists(user_id: int, entry_date: dt.date) -> bool:
    return await get_entry(user_id, entry_date) is not None


async def has_marked_today(user_id: int) -> bool:
    today = today_local()
    entry = await get_entry(user_id, today)
    if entry is None:
        return False
    if entry.is_rest:
        return True
    if entry.hours > 0:
        return True
    logs = await get_work_logs_for_day(user_id, today)
    return len(logs) > 0


async def get_today_hours(user_id: int) -> float:
    entry = await get_entry(user_id, today_local())
    if entry is None or entry.is_rest:
        return 0.0
    return entry.hours


async def get_work_logs_for_day(user_id: int, entry_date: dt.date) -> list[WorkLog]:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT id, user_id, entry_date, hours, work_type, created_at
            FROM work_logs
            WHERE user_id = ? AND entry_date = ?
            ORDER BY created_at
            """,
            (user_id, entry_date.isoformat()),
        )
        rows = await cursor.fetchall()
    return [
        WorkLog(
            int(row[0]),
            int(row[1]),
            dt.date.fromisoformat(row[2]),
            float(row[3]),
            row[4],
            row[5],
        )
        for row in rows
    ]


async def get_month_work_logs(user_id: int, year: int, month: int) -> list[WorkLog]:
    prefix = f"{year:04d}-{month:02d}-"
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT id, user_id, entry_date, hours, work_type, created_at
            FROM work_logs
            WHERE user_id = ? AND entry_date LIKE ?
            ORDER BY entry_date, created_at
            """,
            (user_id, f"{prefix}%"),
        )
        rows = await cursor.fetchall()
    return [
        WorkLog(
            int(row[0]),
            int(row[1]),
            dt.date.fromisoformat(row[2]),
            float(row[3]),
            row[4],
            row[5],
        )
        for row in rows
    ]


async def fill_missed_days_for_month(
    user_id: int,
    display_name: str,
    year: int,
    month: int,
) -> None:
    today = today_local()
    _, last_day = calendar.monthrange(year, month)

    for day in range(1, last_day + 1):
        entry_date = dt.date(year, month, day)
        if entry_date >= today:
            continue
        if not await entry_exists(user_id, entry_date):
            await upsert_entry(user_id, entry_date, 0.0, display_name)


async def fill_all_missed_days() -> None:
    today = today_local()
    for user_id, name in await get_registered_users():
        await fill_missed_days_for_month(user_id, name, today.year, today.month)


async def get_month_entries(
    user_id: int, year: int, month: int
) -> dict[dt.date, DayEntry]:
    prefix = f"{year:04d}-{month:02d}-"
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT entry_date, hours, is_rest FROM entries
            WHERE user_id = ? AND entry_date LIKE ?
            """,
            (user_id, f"{prefix}%"),
        )
        rows = await cursor.fetchall()

    result: dict[dt.date, DayEntry] = {}
    for date_str, hours, is_rest in rows:
        result[dt.date.fromisoformat(date_str)] = DayEntry(
            float(hours), bool(is_rest)
        )
    return result


async def get_productive_streak(user_id: int) -> int:
    today = today_local()
    day = today
    today_entry = await get_entry(user_id, today)
    if today_entry is None:
        day = today - dt.timedelta(days=1)
    elif today_entry.is_rest:
        day = today - dt.timedelta(days=1)
    elif today_entry.hours <= 0:
        day = today - dt.timedelta(days=1)

    streak = 0
    while day.year >= 2020:
        entry = await get_entry(user_id, day)
        if entry is None:
            break
        if entry.is_rest:
            day -= dt.timedelta(days=1)
            continue
        if entry.hours <= 0:
            break
        streak += 1
        day -= dt.timedelta(days=1)
    return streak


async def get_type_breakdown(
    user_id: int,
    year: int,
    month: int,
) -> dict[str, dict[str, float | int]]:
    logs = await get_month_work_logs(user_id, year, month)
    result: dict[str, dict[str, float | int]] = {
        wt: {"hours": 0.0, "count": 0} for wt in WORK_TYPE_IDS
    }
    for log in logs:
        result[log.work_type]["hours"] = float(result[log.work_type]["hours"]) + log.hours
        result[log.work_type]["count"] = int(result[log.work_type]["count"]) + 1
    return result


async def get_user_stats(user_id: int) -> dict[str, float | int]:
    month_start = today_local().replace(day=1).isoformat()
    today = today_local()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT
                COALESCE(SUM(hours), 0),
                COALESCE(SUM(CASE WHEN hours > 0 THEN 1 ELSE 0 END), 0),
                COALESCE(MAX(CASE WHEN hours > 0 THEN hours END), 0)
            FROM entries
            WHERE user_id = ? AND is_rest = 0
            """,
            (user_id,),
        )
        total_hours, productive_days, best_day = await cursor.fetchone()

        cursor = await db.execute(
            """
            SELECT COALESCE(SUM(hours), 0) FROM entries
            WHERE user_id = ? AND entry_date >= ? AND is_rest = 0
            """,
            (user_id, month_start),
        )
        month_hours = (await cursor.fetchone())[0]

        cursor = await db.execute(
            """
            SELECT COALESCE(SUM(hours), 0) FROM entries
            WHERE user_id = ? AND entry_date = ? AND is_rest = 0
            """,
            (user_id, today.isoformat()),
        )
        today_hours = (await cursor.fetchone())[0]

        cursor = await db.execute(
            """
            SELECT COUNT(*) FROM work_logs
            WHERE user_id = ?
            """,
            (user_id,),
        )
        total_logs = (await cursor.fetchone())[0]

        cursor = await db.execute(
            """
            SELECT COUNT(*) FROM work_logs
            WHERE user_id = ? AND entry_date LIKE ?
            """,
            (user_id, f"{today.year:04d}-{today.month:02d}-%"),
        )
        month_logs = (await cursor.fetchone())[0]

    productive_days = int(productive_days or 0)
    total_hours = float(total_hours or 0)
    month_hours = float(month_hours or 0)
    today_hours = float(today_hours or 0)
    days_in_month_so_far = today.day

    return {
        "total_hours": total_hours,
        "productive_days": productive_days,
        "best_day": float(best_day or 0),
        "month_hours": month_hours,
        "today_hours": today_hours,
        "streak": await get_productive_streak(user_id),
        "avg_daily": (
            month_hours / days_in_month_so_far if days_in_month_so_far else 0.0
        ),
        "total_logs": int(total_logs or 0),
        "month_logs": int(month_logs or 0),
    }


async def get_display_name(user_id: int) -> str | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT display_name FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
    if row and row[0]:
        return row[0]
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT display_name FROM entries
            WHERE user_id = ? AND display_name != ''
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
    return row[0] if row else None


async def get_users_without_mark_today() -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    for user_id, name in await get_registered_users():
        if not await has_marked_today(user_id):
            display = await get_display_name(user_id) or name
            result.append((user_id, display))
    return result
