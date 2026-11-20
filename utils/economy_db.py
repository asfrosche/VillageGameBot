"""Economy database layer.

All economy tables and functions live in their own database file
(``db/economy.db``), separate from the general-purpose ``db/bot.db``.

On first use, the schema is created and any economy data that previously
lived inside ``bot.db`` is migrated over (preserving IDs and relationships).
After that, economy code reads/writes ONLY from ``economy.db``.
"""

import difflib
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(BASE_DIR, "runtime", "db")
DB_PATH = os.path.join(DB_DIR, "economy.db")

# Versioned marker used to record a successful bot.db -> economy.db migration.
MIGRATION_MARKER_KEY = "bot_db_economy_tables"
MIGRATION_VERSION = "1"

# Order matters: shop items are referenced (via FK) by the inventory tables,
# so they must be copied first.
MIGRATION_TABLES = [
    "economy_shop_items",
    "economy_removed_default_items",
    "economy_channel_balance",
    "economy_channel_inventory",
]

_DB_READY = False
_BOT_DB_MIGRATED = False


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Yield a connection that commits on success, rolls back on error, and is always closed."""
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        with conn:
            yield conn
    finally:
        conn.close()


def _ensure_ready() -> None:
    global _DB_READY, _BOT_DB_MIGRATED
    if not _DB_READY:
        init_db()
        _DB_READY = True

    # One-time migration of any legacy economy tables living in bot.db.
    if not _BOT_DB_MIGRATED:
        _BOT_DB_MIGRATED = True
        _migrate_from_bot_db()


def init_db() -> None:
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS economy_shop_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                price INTEGER NOT NULL,
                is_default INTEGER NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS economy_removed_default_items (
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                PRIMARY KEY (guild_id, name)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS economy_channel_balance (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                balance INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, channel_id)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS economy_channel_inventory (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                item_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, channel_id, item_id),
                FOREIGN KEY (item_id) REFERENCES economy_shop_items(id) ON DELETE CASCADE
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS migration_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        # Deduplicate shop items before creating unique index
        cur.execute("""
            DELETE FROM economy_shop_items
            WHERE id NOT IN (
                SELECT MIN(id) FROM economy_shop_items GROUP BY guild_id, name
            )
        """)
        # Unique constraint on shop item names per guild (prevents duplicates)
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_shop_items_guild_name ON economy_shop_items(guild_id, name)")

        # Idempotent column migration: databases created before the "stock"
        # column existed get it added here with the default (0 = unlimited).
        cols = {r["name"] for r in cur.execute("PRAGMA table_info(economy_shop_items)").fetchall()}
        if "stock" not in cols:
            cur.execute("ALTER TABLE economy_shop_items ADD COLUMN stock INTEGER NOT NULL DEFAULT 0")

        # Drop orphaned per-user economy tables from legacy builds. Nothing
        # references them anymore; removing them keeps the DB aligned with code.
        cur.execute("DROP TABLE IF EXISTS economy_accounts")
        cur.execute("DROP TABLE IF EXISTS economy_inventory")

        conn.commit()


def _get_migration_marker() -> str | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT value FROM migration_meta WHERE key = ?",
            (MIGRATION_MARKER_KEY,),
        ).fetchone()
        return row["value"] if row else None


def _set_migration_marker() -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO migration_meta (key, value) VALUES (?, ?)",
            (MIGRATION_MARKER_KEY, MIGRATION_VERSION),
        )
        conn.commit()


def _migrate_from_bot_db() -> None:
    """Copy economy tables from bot.db into economy.db (idempotent).

    Safe to run multiple times: existing economy.db rows are never
    overwritten or duplicated, and the old bot.db data is left untouched
    (it simply stops being used by economy code).
    """
    from utils import bot_db as _bot_db

    src_path = _bot_db.DB_PATH
    if not os.path.exists(src_path):
        return
    try:
        if _get_migration_marker() is not None:
            return
        src = sqlite3.connect(src_path)
        try:
            src.row_factory = sqlite3.Row
            src_tables = {
                r["name"]
                for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            with _connect() as conn:
                for table in MIGRATION_TABLES:
                    if table not in src_tables:
                        continue
                    columns = [
                        r["name"]
                        for r in src.execute(f"PRAGMA table_info({table})").fetchall()
                    ]
                    if not columns:
                        continue
                    col_list = ", ".join(columns)
                    placeholders = ", ".join("?" for _ in columns)
                    # Only keep inventory rows whose referenced shop item still
                    # exists, so FK relationships stay valid in the new DB.
                    if table == "economy_channel_inventory":
                        guard = " WHERE item_id IN (SELECT id FROM economy_shop_items WHERE guild_id = economy_channel_inventory.guild_id)"
                    else:
                        guard = ""
                    rows = src.execute(f"SELECT {col_list} FROM {table}{guard}").fetchall()
                    for row in rows:
                        try:
                            conn.execute(
                                f"INSERT OR IGNORE INTO {table} ({col_list}) VALUES ({placeholders})",
                                tuple(row),
                            )
                        except sqlite3.Error:
                            # Skip any single bad row rather than aborting; the
                            # marker stays unset until every table succeeds.
                            continue
                # Write the marker on the same connection/transaction: opening a
                # second connection here would hit "database is locked" while
                # this connection still holds an uncommitted write transaction.
                conn.execute(
                    "INSERT OR REPLACE INTO migration_meta (key, value) VALUES (?, ?)",
                    (MIGRATION_MARKER_KEY, MIGRATION_VERSION),
                )
        finally:
            src.close()
    except sqlite3.Error:
        # Leave the marker unset so a later run retries.
        return


# ---------------------------------------------------------------------------
# Economy helpers
# ---------------------------------------------------------------------------


def get_shop_items(guild_id: int) -> list[dict]:
    _ensure_ready()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, name, description, price, is_default, stock
            FROM economy_shop_items
            WHERE guild_id = ?
            ORDER BY price ASC, name ASC
            """,
            (guild_id,),
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "name": r["name"],
                "description": r["description"] or "",
                "price": int(r["price"]),
                "is_default": bool(r["is_default"]),
                "stock": int(r["stock"]) if r["stock"] is not None else 0,
            }
            for r in rows
        ]


def add_shop_item(
    guild_id: int,
    name: str,
    description: str,
    price: int,
    *,
    is_default: bool = False,
    stock: int = 0,
) -> int:
    _ensure_ready()
    if not name or not name.strip():
        return 0
    price = max(0, int(price))
    stock = max(0, int(stock))
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO economy_shop_items (guild_id, name, description, price, is_default, stock)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO NOTHING
            """,
            (guild_id, name, description, price, 1 if is_default else 0, stock),
        )
        conn.commit()
        # Resolve the item id by name: lastrowid is unreliable (returns 0) when
        # ON CONFLICT DO NOTHING skips a duplicate insert, so always look it up.
        row = cur.execute(
            "SELECT id FROM economy_shop_items WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        ).fetchone()
        return int(row["id"]) if row else 0


def remove_shop_item(guild_id: int, item_id: int) -> bool:
    _ensure_ready()
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM economy_shop_items WHERE guild_id = ? AND id = ?",
            (guild_id, item_id),
        )
        deleted = cur.rowcount > 0
        conn.commit()
        return deleted


def _record_removed_default_item(guild_id: int, name: str) -> None:
    """Tombstone a removed default item so the auto-seeder does not re-add it."""
    _ensure_ready()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO economy_removed_default_items (guild_id, name)
            VALUES (?, ?)
            """,
            (guild_id, name),
        )
        conn.commit()


def get_removed_default_items(guild_id: int) -> set[str]:
    """Return names of default shop items that were intentionally removed by an admin."""
    _ensure_ready()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT name FROM economy_removed_default_items WHERE guild_id = ?",
            (guild_id,),
        ).fetchall()
        return {r["name"] for r in rows}


# Channel-based economy (rolechat balance & inventory)
def get_economy_channel_balance(guild_id: int, channel_id: int) -> int:
    _ensure_ready()
    with _connect() as conn:
        row = conn.execute(
            "SELECT balance FROM economy_channel_balance WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()
        return int(row["balance"]) if row else 0


def update_economy_channel_balance(guild_id: int, channel_id: int, delta: int) -> int:
    """Atomically adjust channel balance; clamps to >= 0. Returns new balance."""
    _ensure_ready()
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
            (guild_id, channel_id),
        )
        cur.execute(
            "UPDATE economy_channel_balance SET balance = MAX(0, balance + ?) WHERE guild_id = ? AND channel_id = ?",
            (delta, guild_id, channel_id),
        )
        conn.commit()
        row = cur.execute(
            "SELECT balance FROM economy_channel_balance WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()
        return int(row["balance"]) if row else 0


def take_economy_channel_balance(guild_id: int, channel_id: int, amount: int) -> tuple[int, int]:
    """Remove up to ``amount`` in one locked step. Returns (removed, new_balance)."""
    _ensure_ready()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
            (guild_id, channel_id),
        )
        old = int(cur.execute(
            "SELECT balance FROM economy_channel_balance WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()["balance"])
        removed = min(max(0, int(amount)), old)
        new_balance = old - removed
        cur.execute(
            "UPDATE economy_channel_balance SET balance = ? WHERE guild_id = ? AND channel_id = ?",
            (new_balance, guild_id, channel_id),
        )
        conn.commit()
        return removed, new_balance


def set_economy_channel_balance(guild_id: int, channel_id: int, value: int) -> int:
    """Set channel balance to an exact value (clamped >= 0). Returns new balance."""
    _ensure_ready()
    value = max(0, int(value))
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
            (guild_id, channel_id),
        )
        cur.execute(
            "UPDATE economy_channel_balance SET balance = ? WHERE guild_id = ? AND channel_id = ?",
            (value, guild_id, channel_id),
        )
        conn.commit()
        return value


def clear_channel_inventory(guild_id: int, channel_id: int) -> int:
    """Delete all inventory rows for a channel. Returns number of rows deleted."""
    _ensure_ready()
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM economy_channel_inventory WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        )
        conn.commit()
        return cur.rowcount


def get_top_economy_channels(guild_id: int, limit: int = 10) -> list[dict]:
    """Return top channels by balance, descending."""
    _ensure_ready()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT channel_id, balance
            FROM economy_channel_balance
            WHERE guild_id = ? AND balance > 0
            ORDER BY balance DESC
            LIMIT ?
            """,
            (guild_id, limit),
        ).fetchall()
        return [
            {"channel_id": int(r["channel_id"]), "balance": int(r["balance"])}
            for r in rows
        ]


def get_inventory_channel(guild_id: int, channel_id: int) -> list[dict]:
    _ensure_ready()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT i.item_id, i.quantity, s.name, s.description
            FROM economy_channel_inventory i
            LEFT JOIN economy_shop_items s ON s.id = i.item_id
            WHERE i.guild_id = ? AND i.channel_id = ? AND i.quantity > 0
            ORDER BY COALESCE(s.name, i.item_id) ASC
            """,
            (guild_id, channel_id),
        ).fetchall()
        result = []
        for r in rows:
            name = r["name"] if r["name"] is not None else f"Item {r['item_id']}"
            result.append(
                {
                    "item_id": int(r["item_id"]),
                    "name": name,
                    "description": r["description"] or "",
                    "quantity": int(r["quantity"]),
                }
            )
        return result


def add_inventory_item_channel(guild_id: int, channel_id: int, item_id: int, delta_qty: int) -> int:
    """Atomically adjust channel inventory quantity; clamps to >= 0. Returns new quantity."""
    _ensure_ready()
    try:
        with _connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT OR IGNORE INTO economy_channel_inventory (guild_id, channel_id, item_id, quantity) VALUES (?, ?, ?, 0)",
                (guild_id, channel_id, item_id),
            )
            cur.execute(
                "UPDATE economy_channel_inventory SET quantity = MAX(0, quantity + ?) WHERE guild_id = ? AND channel_id = ? AND item_id = ?",
                (delta_qty, guild_id, channel_id, item_id),
            )
            conn.commit()
            row = cur.execute(
                "SELECT quantity FROM economy_channel_inventory WHERE guild_id = ? AND channel_id = ? AND item_id = ?",
                (guild_id, channel_id, item_id),
            ).fetchone()
            return int(row["quantity"]) if row else 0
    except sqlite3.IntegrityError:
        # Item was deleted between lookup and add; nothing to adjust.
        return 0


def buy_shop_item(guild_id: int, channel_id: int, item_id: int, price: int, quantity: int = 1) -> tuple[bool, int, str | None]:
    """
    Atomic purchase: check stock, deduct balance and add inventory in one
    transaction. ``stock == 0`` means unlimited.

    Returns (success, new_quantity, fail_reason). fail_reason is None on
    success, otherwise ``"stock"`` (not enough available) or ``"balance"``
    (insufficient coins) or ``"deleted"`` (item was removed mid-purchase).
    Nothing is changed on any failure.
    """
    _ensure_ready()
    if quantity <= 0:
        return False, 0, "balance"
    total_cost = price * quantity
    with _connect() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
                (guild_id, channel_id),
            )
            cur.execute(
                "INSERT OR IGNORE INTO economy_channel_inventory (guild_id, channel_id, item_id, quantity) VALUES (?, ?, ?, 0)",
                (guild_id, channel_id, item_id),
            )
            # Stock guard: only decrement when stock is being tracked (> 0).
            row = cur.execute(
                "SELECT stock FROM economy_shop_items WHERE id = ? AND guild_id = ?",
                (item_id, guild_id),
            ).fetchone()
            if row is None:
                conn.rollback()
                return False, 0, "deleted"
            stock = int(row["stock"] or 0)
            if stock > 0:
                cur.execute(
                    "UPDATE economy_shop_items SET stock = stock - ? WHERE id = ? AND stock >= ?",
                    (quantity, item_id, quantity),
                )
                if cur.rowcount == 0:
                    conn.rollback()
                    return False, 0, "stock"
            cur.execute(
                "UPDATE economy_channel_balance SET balance = balance - ? WHERE guild_id = ? AND channel_id = ? AND balance >= ?",
                (total_cost, guild_id, channel_id, total_cost),
            )
            if cur.rowcount == 0:
                conn.rollback()
                return False, 0, "balance"
            cur.execute(
                "UPDATE economy_channel_inventory SET quantity = quantity + ? WHERE guild_id = ? AND channel_id = ? AND item_id = ?",
                (quantity, guild_id, channel_id, item_id),
            )
            conn.commit()
            row = cur.execute(
                "SELECT quantity FROM economy_channel_inventory WHERE guild_id = ? AND channel_id = ? AND item_id = ?",
                (guild_id, channel_id, item_id),
            ).fetchone()
            return True, int(row["quantity"]) if row else 0, None
        except sqlite3.IntegrityError:
            # Item was deleted while the purchase was in flight; roll back so the
            # balance deduction is not persisted without the item being received.
            conn.rollback()
            return False, 0, "deleted"


def transfer_channel_balance(guild_id: int, from_channel_id: int, to_channel_id: int, amount: int) -> bool:
    """
    Atomic transfer between two channel balances.
    Deducts from source (fails if insufficient), adds to destination.
    Returns True if transfer succeeded.
    """
    _ensure_ready()
    if amount <= 0:
        return False
    with _connect() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
            (guild_id, from_channel_id),
        )
        cur.execute(
            "INSERT OR IGNORE INTO economy_channel_balance (guild_id, channel_id, balance) VALUES (?, ?, 0)",
            (guild_id, to_channel_id),
        )
        cur.execute(
            "UPDATE economy_channel_balance SET balance = balance - ? WHERE guild_id = ? AND channel_id = ? AND balance >= ?",
            (amount, guild_id, from_channel_id, amount),
        )
        if cur.rowcount == 0:
            conn.rollback()
            return False
        cur.execute(
            "UPDATE economy_channel_balance SET balance = balance + ? WHERE guild_id = ? AND channel_id = ?",
            (amount, guild_id, to_channel_id),
        )
        conn.commit()
        return True


# Shop by name (partial match, strip emoji)
def _normalize_name_for_match(name: str) -> str:
    import re
    return re.sub(r"\s+", "", re.sub(r"[^\w\s]", "", name)).lower()


def get_shop_item_by_id(guild_id: int, item_id: int) -> dict | None:
    """Exact lookup by id. Use this whenever the item is already known."""
    _ensure_ready()
    return next((it for it in get_shop_items(guild_id) if it["id"] == int(item_id)), None)


def get_shop_item_by_name(guild_id: int, name_substring: str) -> dict | None:
    """Return first shop item whose name contains name_substring (case-insensitive, emoji stripped)."""
    _ensure_ready()
    key = _normalize_name_for_match(name_substring)
    if not key:
        return None
    items = get_shop_items(guild_id)
    for it in items:
        if key in _normalize_name_for_match(it["name"]):
            return it
    return None


FUZZY_MIN_SCORE = 0.5


def search_shop_items(guild_id: int, query: str, limit: int = 6) -> list[dict]:
    """Fuzzy-search shop items by name (emoji stripped, case-insensitive).

    Returns items ranked by match score (highest first), each dict carrying a
    ``score`` key in [0, 1]. Only items scoring >= FUZZY_MIN_SCORE are included.
    """
    _ensure_ready()
    q = _normalize_name_for_match(query)
    if not q:
        return []
    scored = []
    for it in get_shop_items(guild_id):
        n = _normalize_name_for_match(it["name"])
        if not n:
            continue
        if q == n:
            score = 1.0
        elif q in n:
            score = 0.95
        else:
            score = difflib.SequenceMatcher(None, q, n).ratio()
        if score >= FUZZY_MIN_SCORE:
            item = dict(it)
            item["score"] = round(score, 3)
            scored.append(item)
    scored.sort(key=lambda x: (-x["score"], x["name"]))
    return scored[:limit]


def search_inventory_items(guild_id: int, channel_id: int, query: str, limit: int = 6) -> list[dict]:
    """Fuzzy-search the items currently owned by a channel. Same scoring as shop search."""
    q = _normalize_name_for_match(query)
    if not q:
        return []
    scored = []
    for it in get_inventory_channel(guild_id, channel_id):
        n = _normalize_name_for_match(it["name"])
        if not n:
            continue
        if q == n:
            score = 1.0
        elif q in n:
            score = 0.95
        else:
            score = difflib.SequenceMatcher(None, q, n).ratio()
        if score >= FUZZY_MIN_SCORE:
            item = dict(it)
            item["score"] = round(score, 3)
            scored.append(item)
    scored.sort(key=lambda x: (-x["score"], x["name"]))
    return scored[:limit]


def update_shop_item_by_name(guild_id: int, item_name: str, *, price: int | None = None, name: str | None = None, description: str | None = None, stock: int | None = None, item_id: int | None = None) -> bool:
    _ensure_ready()
    # item_id, when known, is authoritative; the name is only a fallback for raw user input.
    item = get_shop_item_by_id(guild_id, item_id) if item_id is not None else get_shop_item_by_name(guild_id, item_name)
    if not item:
        return False
    if name is not None and not name.strip():
        return False
    with _connect() as conn:
        cur = conn.cursor()
        updates = []
        params = []
        if price is not None:
            updates.append("price = ?")
            params.append(max(0, int(price)))
        if name is not None:
            updates.append("name = ?")
            params.append(name)
        if description is not None:
            updates.append("description = ?")
            params.append(description)
        if stock is not None:
            updates.append("stock = ?")
            params.append(max(0, int(stock)))
        if not updates:
            return True
        params.append(guild_id)
        params.append(item["id"])
        try:
            cur.execute(
                f"UPDATE economy_shop_items SET {', '.join(updates)} WHERE guild_id = ? AND id = ?",
                params,
            )
        except sqlite3.IntegrityError:
            # Renaming to a name that already exists in this guild (or a
            # duplicate from a race) must not crash the caller.
            return False
        ok = cur.rowcount > 0
        conn.commit()
        # Renaming a default item away must not let the seeder resurrect the
        # original default name, so tombstone the old (default) name.
        if ok and name is not None and item.get("is_default") and name != item["name"]:
            _record_removed_default_item(guild_id, item["name"])
        return ok


def remove_shop_item_by_name(guild_id: int, item_name: str, delete_from_inventory: bool = True, item_id: int | None = None) -> bool:
    item = get_shop_item_by_id(guild_id, item_id) if item_id is not None else get_shop_item_by_name(guild_id, item_name)
    if not item:
        return False
    if not delete_from_inventory:
        _ensure_ready()
        with _connect() as conn:
            cur = conn.cursor()
            # Drop FK constraints temporarily to delete shop item without cascade
            cur.execute("PRAGMA foreign_keys = OFF")
            try:
                cur.execute(
                    "DELETE FROM economy_shop_items WHERE guild_id = ? AND id = ?",
                    (guild_id, item["id"]),
                )
                deleted = cur.rowcount > 0
                conn.commit()
            finally:
                cur.execute("PRAGMA foreign_keys = ON")
    else:
        deleted = remove_shop_item(guild_id, item["id"])
    if deleted and item.get("is_default"):
        _record_removed_default_item(guild_id, item["name"])
    return deleted
