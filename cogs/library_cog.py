from config import OWNER_ID_BIDET, OWNER_ID_ASFRO
import os
import discord
from discord.ext import commands
import sqlite3
import math
from typing import Optional, List, Tuple
import re
import asyncio
from contextlib import contextmanager
from difflib import SequenceMatcher
from utils.paths import DB_DIR


# ============================================================================
# CONFIGURATION
# ============================================================================
LIBRARIAN_IDS = [
    321117543378976771,  # Nicolepl 
    365954082281881600,  # Gear 
    887214529170268190,  # Blone
    1234829080898310197, # Rui
    320504417520582664,  # derin 
    197169839863758848,  # paidActor 
    OWNER_ID_BIDET,  # Bidet
    570023325653270548,  # Marnew
    OWNER_ID_ASFRO,  # Asfro 
    538814265599983617,  # Rebel 
    319848617814917120,  # Qua
    556911428712398869,  # jeydrive
    9556911428712398869, # unknown-user
    629760692660207626,  # valerio
    514728129395294210,  # Edoardo64
    760039727314239488,  # m.p
    677235023270772745,  # richi 
] 
# LIBRARIAN_IDS = [321117543378976771, 365954082281881600, 887214529170268190, 1234829080898310197, 320504417520582664, 197169839863758848, 450772749829537793, 570023325653270548, 691180618402234399, 538814265599983617, 319848617814917120, 556911428712398869, 9556911428712398869, 629760692660207626, 514728129395294210, 760039727314239488]
EMBED_COLOR = 0xff3fb9
EMBED_FOOTER_TEXT = "Village Game"
EMBED_FOOTER_ICON = None

TEAMS = {
    1: "Village",
    2: "Evil",
    3: "Random Killer",
    4: "Neutral",
    5: "Bonus/Extra"
}

def add_fields_paginated(embed: discord.Embed, name: str, lines: list, inline: bool = False):
    """Add lines across multiple fields if they exceed 1024 chars (Discord limit)."""
    chunk, current_len, field_num = [], 0, 0
    for line in lines:
        if current_len + len(line) > 1024:
            embed.add_field(
                name=name if field_num == 0 else "\u200b",
                value="".join(chunk) or "\u200b",
                inline=inline,
            )
            chunk, current_len, field_num = [], 0, field_num + 1
        chunk.append(line)
        current_len += len(line)
    embed.add_field(
        name=name if field_num == 0 else "\u200b",
        value="".join(chunk) or "*No content.*",
        inline=inline,
    )


# ============================================================================
# GAME SEARCH — parsing & evaluation for `.gamesearch`
# ============================================================================

SEARCH_TEAM_ALIASES = {
    "village": 1,
    "evil": 2,
    "rk": 3,
    "randomkiller": 3,
    "random": 3,
    "neutral": 4,
}

SEARCH_TEAM_EMOJI = {1: "🏘️", 2: "😈", 3: "🔪", 4: "⚖️"}

SEARCH_TEAM_ABBR = {1: "V", 2: "E", 3: "RK", 4: "N"}

SEARCH_COUNT_ALIASES = {
    "villagecount": 1,
    "villages": 1,
    "villagecounts": 1,
    "evilcount": 2,
    "evils": 2,
    "evilcounts": 2,
    "rkcount": 3,
    "randomkillercount": 3,
    "randomkillercounts": 3,
    "neutralcount": 4,
    "neutrals": 4,
    "neutralcounts": 4,
}

SEARCH_PLAYER_ALIASES = {"players", "playercount", "totalplayers", "total", "totalcount"}

COUNT_DISPLAY_NAMES = {
    1: "Village count",
    2: "Evil count",
    3: "RK count",
    4: "Neutral count",
}

MAX_ROLE_COUNT = 1000

GAME_SEARCH_USAGE = (
    "**Usage:** `.gamesearch <condition> [AND|OR <condition> ...]`\n"
    "`.gamesearchn` uses the same syntax but recalculates percentages excluding Neutral roles (role counts stay the same).\n\n"
    "**Conditions (percentages):**\n"
    "• `<Team> > <percent>%` — team made up more than `<percent>%` of the roles\n"
    "• `<Team> < <percent>%` — team made up less than `<percent>%` of the roles\n"
    "• `<Team> Win` — team was among the winners\n"
    "• `<Team> Lose` — team was not among the winners\n\n"
    "**Conditions (role counts):**\n"
    "• `<Variable> > <count>` — variable has more than `<count>` roles\n"
    "• `<Variable> < <count>` — variable has fewer than `<count>` roles\n\n"
    "**Teams:** `Village`, `Evil`, `RK`, `Neutral`\n"
    "**Role-count variables:** `VillageCount`, `EvilCount`, `RKCount`, `NeutralCount`, `Players` (total roles in the game)\n"
    "*(use `AND` / `OR` between conditions)*\n\n"
    "**Stats lines use abbreviations:** `V` = Village · `E` = Evil · `RK` = Random Killer · `N` = Neutral\n\n"
    "**Examples:**\n"
    "• `.gamesearch Village > 69% AND Evil > 22% AND RK Win`\n"
    "• `.gamesearchn Village > 69% AND Evil > 22% AND RK Win`\n"
    "• `.gamesearch Evil > 40% OR Neutral Win`\n"
    "• `.gamesearch Village Lose AND Evil < 30%`\n"
    "• `.gamesearch VillageCount > 15 AND Players > 25`\n"
    "• `.gamesearch NeutralCount > 2 OR RKCount < 1`"
)


def _tokenize_game_search(query: str):
    """Split a `.gamesearch` query into tagged tokens.

    Returns (tokens, error). Tokens are tuples like
    ('team', team_id), ('op', 'gt'|'lt'), ('num', value),
    ('win', None), ('lose', None), ('and', None), ('or', None)."""
    tokens = []
    words = query.strip().split()
    i = 0
    while i < len(words):
        w = words[i]
        low = w.lower()

        if low in ("and", "or"):
            tokens.append((low, None))
            i += 1
            continue

        if low == "random" and i + 1 < len(words) and words[i + 1].lower() == "killer":
            tokens.append(("team", 3))
            i += 2
            continue

        team_id = SEARCH_TEAM_ALIASES.get(low)
        if team_id is not None:
            tokens.append(("team", team_id))
            i += 1
            continue

        count_team = SEARCH_COUNT_ALIASES.get(low)
        if count_team is not None:
            tokens.append(("count", count_team))
            i += 1
            continue

        if low in SEARCH_PLAYER_ALIASES:
            tokens.append(("total", None))
            i += 1
            continue

        if low in ("win", "won"):
            tokens.append(("win", None))
            i += 1
            continue

        if low in ("lose", "lost", "loss"):
            tokens.append(("lose", None))
            i += 1
            continue

        if w.startswith(">") or w.startswith("<"):
            op = "gt" if w.startswith(">") else "lt"
            rest = w[1:].strip()
            pct = False
            value = None
            if rest:
                if rest.endswith("%"):
                    pct = True
                    rest = rest[:-1]
                try:
                    value = float(rest)
                except ValueError:
                    return None, f"❌ Invalid number `{w}` — use a number like `69`, `69%` or `20`."
            tokens.append(("op", op))
            if value is not None:
                tokens.append(("num", value, pct))
            i += 1
            continue

        if w == "%":
            if tokens and tokens[-1][0] == "num":
                kind, val, _ = tokens[-1]
                tokens[-1] = (kind, val, True)
                i += 1
                continue
            return None, "❌ A bare `%` needs a number before it, e.g. `69%`."

        pct = False
        candidate = w
        if candidate.endswith("%"):
            pct = True
            candidate = candidate[:-1]
        try:
            num = float(candidate)
            tokens.append(("num", num, pct))
            i += 1
            continue
        except ValueError:
            pass

        return None, (
            f"❌ Unknown token `{w}`\n\n"
            f"Valid teams: `Village`, `Evil`, `RK`, `Neutral`\n"
            f"Role-count variables: `VillageCount`, `EvilCount`, `RKCount`, `NeutralCount`, `Players`\n"
            f"Joiners: `AND`, `OR`\n\n{GAME_SEARCH_USAGE}"
        )

    return tokens, None


def parse_game_search_query(query: str):
    """Parse a `.gamesearch` query into an evaluable term list.

    Returns (terms, error). `terms` is a list alternating between
    condition dicts ({kind: 'percent'|'outcome', team, ...}) and the
    joiners 'AND' / 'OR'. On failure `terms` is None and `error` is a
    human-readable message to show the user."""
    tokens, err = _tokenize_game_search(query)
    if err:
        return None, err

    terms = []
    expect_condition = True
    i = 0
    n = len(tokens)
    while i < n:
        kind = tokens[i][0]

        if kind in ("and", "or"):
            if expect_condition:
                return None, f"❌ Unexpected `{kind.upper()}` — joiners go between conditions.\n\n{GAME_SEARCH_USAGE}"
            terms.append(kind.upper())
            expect_condition = True
            i += 1
            continue

        if not expect_condition:
            return None, f"❌ Missing `AND` or `OR` between conditions.\n\n{GAME_SEARCH_USAGE}"

        if kind == "team":
            team_id = tokens[i][1]
            display = TEAMS.get(team_id, "Team")

            if i + 1 < n and tokens[i + 1][0] in ("win", "lose"):
                outcome = "win" if tokens[i + 1][0] == "win" else "lose"
                terms.append({"kind": "outcome", "team": team_id, "outcome": outcome})
                expect_condition = False
                i += 2
                continue

            if i + 2 < n and tokens[i + 1][0] == "op" and tokens[i + 2][0] == "num":
                op = tokens[i + 1][1]
                value = tokens[i + 2][1]
                if not (0 <= value <= 100):
                    return None, f"❌ Percentage must be between 0 and 100, got `{value:g}`."
                terms.append({"kind": "percent", "team": team_id, "op": op, "value": value})
                expect_condition = False
                i += 3
                continue

            if i + 1 < n and tokens[i + 1][0] == "op":
                arrow = ">" if tokens[i + 1][1] == "gt" else "<"
                return None, (
                    f"❌ Missing percentage after `{display} {arrow}`.\n\n"
                    f"Example: `.gamesearch {display} {arrow} 50%`"
                )

            return None, (
                f"❌ Malformed condition for **{display}**.\n\n"
                f"Use one of:\n"
                f"• `{display} > 50%`\n"
                f"• `{display} < 50%`\n"
                f"• `{display} Win`\n"
                f"• `{display} Lose`"
            )

        if kind in ("count", "total"):
            team_id = tokens[i][1] if kind == "count" else None
            display = COUNT_DISPLAY_NAMES.get(team_id, "Total player count")

            if i + 1 < n and tokens[i + 1][0] in ("win", "lose"):
                return None, (
                    f"❌ `{display}` is a role-count filter — `Win`/`Lose` only applies to teams.\n\n"
                    f"Example: `.gamesearch {display} > 20`"
                )

            if i + 2 < n and tokens[i + 1][0] == "op" and tokens[i + 2][0] == "num":
                op = tokens[i + 1][1]
                value = tokens[i + 2][1]
                if tokens[i + 2][2]:
                    return None, (
                        f"❌ Percentages don't apply to `{display}` — use a plain number.\n\n"
                        f"Example: `.gamesearch {display} > 20`"
                    )
                if not (0 <= value <= MAX_ROLE_COUNT):
                    return None, f"❌ Role count must be between 0 and {MAX_ROLE_COUNT}, got `{value:g}`."
                terms.append({"kind": "count", "team": team_id, "op": op, "value": value})
                expect_condition = False
                i += 3
                continue

            if i + 1 < n and tokens[i + 1][0] == "op":
                arrow = ">" if tokens[i + 1][1] == "gt" else "<"
                return None, (
                    f"❌ Missing number after `{display} {arrow}`.\n\n"
                    f"Example: `.gamesearch {display} {arrow} 20`"
                )

            return None, (
                f"❌ Malformed condition for **{display}**.\n\n"
                f"Use `{display} > 20` or `{display} < 20`."
            )

        return None, f"❌ Expected a team (`Village`, `Evil`, `RK`, `Neutral`) or a role-count filter here.\n\n{GAME_SEARCH_USAGE}"

    if not terms:
        return None, f"❌ The query has no valid conditions.\n\n{GAME_SEARCH_USAGE}"
    if terms[-1] in ("AND", "OR"):
        return None, f"❌ The query cannot end with `{terms[-1]}`.\n\n{GAME_SEARCH_USAGE}"
    return terms, None


def _game_search_total(game: dict, no_neutrals: bool = False) -> int:
    """Total roles used as the percentage denominator.

    In no-neutrals mode the Neutral roster is excluded, so Village/Evil/RK
    percentages are recalculated over the remaining pool."""
    total = game["total_roles"]
    if no_neutrals:
        total = total - game["team_counts"].get(4, 0)
    return total


def _game_condition_matches(cond: dict, game: dict, no_neutrals: bool = False) -> bool:
    """Evaluate a single parsed condition against a game stats dict."""
    if cond["kind"] == "percent":
        total = _game_search_total(game, no_neutrals)
        pct = (game["team_counts"].get(cond["team"], 0) / total * 100) if total else 0.0
        if cond["op"] == "gt":
            return pct > cond["value"]
        return pct < cond["value"]

    if cond["kind"] == "count":
        value = game["total_roles"] if cond["team"] is None else game["team_counts"].get(cond["team"], 0)
        if cond["op"] == "gt":
            return value > cond["value"]
        return value < cond["value"]

    won = cond["team"] in game["winning_teams"]
    return won if cond["outcome"] == "win" else not won


def evaluate_game_search(terms: list, game: dict, no_neutrals: bool = False) -> bool:
    """Evaluate parsed terms against a game with AND binding tighter than OR."""
    out = []
    op_stack = []
    precedence = {"AND": 2, "OR": 1}
    for item in terms:
        if isinstance(item, dict):
            out.append(_game_condition_matches(item, game, no_neutrals=no_neutrals))
        else:
            while op_stack and precedence[op_stack[-1]] >= precedence[item]:
                out.append(op_stack.pop())
            op_stack.append(item)
    while op_stack:
        out.append(op_stack.pop())

    stack = []
    for tok in out:
        if isinstance(tok, bool):
            stack.append(tok)
        elif tok == "AND":
            b = stack.pop()
            a = stack.pop()
            stack.append(a and b)
        else:
            b = stack.pop()
            a = stack.pop()
            stack.append(a or b)
    return stack[0] if stack else True


def _build_game_search_wins_summary(results: list) -> str:
    """Count team wins across all matching games (full team names)."""
    wins = {team_id: 0 for team_id in (1, 2, 3, 4)}
    for game in results:
        for team_id in game.get("winning_teams", []):
            if team_id in wins:
                wins[team_id] += 1
    parts = [
        f"{SEARCH_TEAM_EMOJI.get(t, '')}{TEAMS.get(t, f'Team {t}')} {wins[t]}"
        for t in (1, 2, 3, 4)
    ]
    return "🏆 Wins: " + " · ".join(parts)


def _format_game_search_result(game: dict, no_neutrals: bool = False) -> str:
    """Render a single game with its compact stats line for the results embed."""
    team_parts = []
    for team_id in (1, 2, 3, 4):
        if no_neutrals and team_id == 4:
            continue
        cnt = game["team_counts"].get(team_id, 0)
        pct = (cnt / _game_search_total(game, no_neutrals) * 100) if _game_search_total(game, no_neutrals) else 0
        team_parts.append(
            f"{SEARCH_TEAM_EMOJI.get(team_id, '')} "
            f"{SEARCH_TEAM_ABBR.get(team_id, '?')} {pct:.0f}% ({cnt})"
        )

    if game["winning_teams"]:
        winner_names = ", ".join(
            f"{SEARCH_TEAM_EMOJI.get(t, '')}{TEAMS.get(t, f'Team {t}')}"
            for t in game["winning_teams"]
        )
        winner_text = f"🏆 **Winners:** {winner_names}"
    else:
        winner_text = "🏆 **Winners:** _not set_"

    return (
        f"**#{game['game_number']} — {game['game_name'].replace('-', ' ').title()}** · 👥 {game['total_roles']} roles\n"
        f"{' · '.join(team_parts)}\n"
        f"{winner_text}"
    )


class GameSearchResultView(discord.ui.View):
    """Paginated result view for `.gamesearch`."""

    PAGE_SIZE = 8

    def __init__(self, results: list, query: str, no_neutrals: bool = False):
        super().__init__(timeout=300)
        self.results = results
        self.query = query
        self.no_neutrals = no_neutrals
        self.page = 0
        self.max_page = max(0, (len(results) - 1) // self.PAGE_SIZE)
        self._rebuild_buttons()

    def _rebuild_buttons(self):
        for child in list(self.children):
            self.remove_item(child)
        self.prev_btn = discord.ui.Button(
            label="◀ Previous",
            style=discord.ButtonStyle.secondary,
            disabled=self.page == 0,
            row=0,
        )
        self.prev_btn.callback = self._prev_page
        self.add_item(self.prev_btn)
        self.add_item(discord.ui.Button(
            label=f"Page {self.page + 1}/{self.max_page + 1}",
            style=discord.ButtonStyle.secondary,
            disabled=True,
            row=0,
        ))
        self.next_btn = discord.ui.Button(
            label="Next ▶",
            style=discord.ButtonStyle.secondary,
            disabled=self.page >= self.max_page,
            row=0,
        )
        self.next_btn.callback = self._next_page
        self.add_item(self.next_btn)

    def build_embed(self) -> discord.Embed:
        start = self.page * self.PAGE_SIZE
        items = self.results[start:start + self.PAGE_SIZE]
        embed = discord.Embed(
            title=f"🔍 Game Search Results — {len(self.results)} match(es)",
            color=EMBED_COLOR,
        )
        embed.description = "\n".join(
        [
            f"Query: `{self.query}`"
            + (" *(percentages exclude Neutrals)*" if self.no_neutrals else ""),
            _build_game_search_wins_summary(self.results),
            "",
            *(
                _format_game_search_result(g, no_neutrals=self.no_neutrals)
                for g in items
            ),
        ]
    )
        embed.set_footer(
            text=f"{EMBED_FOOTER_TEXT} | Tip: use `.lib search <game#>` to view a game's full roles",
            icon_url=EMBED_FOOTER_ICON,
        )
        return embed

    async def _prev_page(self, interaction: discord.Interaction):
        if self.page > 0:
            self.page -= 1
            self._rebuild_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _next_page(self, interaction: discord.Interaction):
        if self.page < self.max_page:
            self.page += 1
            self._rebuild_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

# ============================================================================
# DATABASE CLASS
# ============================================================================

class LibraryDatabase:
    def __init__(self, db_path: str = os.path.join(DB_DIR, "roles_library.db")):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.init_database()

    @contextmanager
    def _connect(self):
        """Context manager for database connections. Always use this instead of
        calling sqlite3.connect() directly — it guarantees the connection is
        closed and sets row_factory so columns can be accessed by name."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def init_database(self):
        """Initialize database and create tables."""
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='roles'")
            table_exists = cursor.fetchone() is not None

            if table_exists:
                cursor.execute("PRAGMA table_info(roles)")
                column_names = [col["name"] for col in cursor.fetchall()]

                if "count" in column_names:
                    count_index = column_names.index("count")
                    desc1_index = column_names.index("description1") if "description1" in column_names else -1

                    if desc1_index > 0 and count_index < desc1_index:
                        print("⚠️  Detected wrong column order. Starting migration...")
                        self._migrate_database(conn, cursor)
                        print("✅ Migration completed successfully!")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS roles (
                    game_number INTEGER NOT NULL,
                    game_name TEXT NOT NULL,
                    role_id INTEGER NOT NULL,
                    role_name TEXT NOT NULL,
                    team INTEGER NOT NULL,
                    player_name TEXT,
                    player_id INTEGER,
                    sponsor_name TEXT,
                    sponsor_id INTEGER,
                    win BOOLEAN DEFAULT 0,
                    description1 TEXT,
                    description2 TEXT,
                    description3 TEXT,
                    description4 TEXT,
                    count BOOLEAN DEFAULT 1,
                    mvp BOOLEAN DEFAULT 0,
                    PRIMARY KEY (game_number, role_id)
                )
            """)

            # Migrate existing databases that are missing the mvp column
            cursor.execute("PRAGMA table_info(roles)")
            existing_cols = [col["name"] for col in cursor.fetchall()]
            if "mvp" not in existing_cols:
                cursor.execute("ALTER TABLE roles ADD COLUMN mvp BOOLEAN DEFAULT 0")
                conn.commit()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS game_hosts (
                    game_number INTEGER NOT NULL,
                    host_name TEXT NOT NULL,
                    host_id INTEGER,
                    count BOOLEAN DEFAULT 1,
                    PRIMARY KEY (game_number, host_name)
                )
            """)

            conn.commit()

    def _migrate_database(self, conn, cursor):
        """Migrate database to fix column order (count must come after descriptions)."""
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS roles_new (
                game_number INTEGER NOT NULL,
                game_name TEXT NOT NULL,
                role_id INTEGER NOT NULL,
                role_name TEXT NOT NULL,
                team INTEGER NOT NULL,
                player_name TEXT,
                player_id INTEGER,
                sponsor_name TEXT,
                sponsor_id INTEGER,
                win BOOLEAN DEFAULT 0,
                description1 TEXT,
                description2 TEXT,
                description3 TEXT,
                description4 TEXT,
                count BOOLEAN DEFAULT 1,
                mvp BOOLEAN DEFAULT 0,
                PRIMARY KEY (game_number, role_id)
            )
        """)
        cursor.execute("""
            INSERT INTO roles_new
            (game_number, game_name, role_id, role_name, team, player_name,
             player_id, sponsor_name, sponsor_id, win, description1, description2,
             description3, description4, count)
            SELECT
                game_number, game_name, role_id, role_name, team, player_name,
                player_id, sponsor_name, sponsor_id, win, description1, description2,
                description3, description4, count
            FROM roles
        """)
        cursor.execute("DROP TABLE roles")
        cursor.execute("ALTER TABLE roles_new RENAME TO roles")
        conn.commit()

    # -------------------------------------------------------------------------
    # Role / game writes
    # -------------------------------------------------------------------------

    def get_next_role_id(self, game_number: int) -> int:
        """Get next available role_id for a game."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT MAX(role_id) FROM roles WHERE game_number = ?", (game_number,))
            result = cursor.fetchone()[0]
            return (result + 1) if result is not None else 1

    def add_role(self, game_number: int, game_name: str, role_id: int,
                 role_name: str, team: int, player_name: Optional[str] = None,
                 player_id: Optional[int] = None, sponsor_name: Optional[str] = None,
                 sponsor_id: Optional[int] = None, description1: Optional[str] = None):
        """Add or replace a role."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT OR REPLACE INTO roles
                (game_number, game_name, role_id, role_name, team, player_name,
                 player_id, sponsor_name, sponsor_id, description1, win, count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1)
            """, (game_number, game_name, role_id, role_name, team, player_name,
                  player_id, sponsor_name, sponsor_id, description1))
            conn.commit()

    def import_roles_atomic(self, game_number: int, game_name: str, roles: list[dict]) -> int:
        """Import a complete approved game in one SQLite transaction."""
        with self._connect() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("BEGIN")
                team_order: dict[int, list] = {1: [], 2: [], 3: [], 4: [], 5: []}
                for role in roles:
                    team = role.get("team")
                    if team is None:
                        continue
                    if team not in team_order:
                        team = 1
                    team_order[team].append(role)
                role_id = 0
                for team_num in sorted(team_order.keys()):
                    for r in team_order[team_num]:
                        role_id += 1
                        r["_role_id"] = role_id
                for role in roles:
                    rid = role.get("_role_id", 1)
                    cursor.execute(
                        """
                        INSERT OR REPLACE INTO roles
                            (game_number, game_name, role_id, role_name, team,
                             player_name, player_id, sponsor_name, sponsor_id,
                             description1, description2, description3, description4,
                             win, count, mvp)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, 0)
                        """,
                        (
                            game_number,
                            game_name,
                            rid,
                            role["role_name"],
                            role["team"],
                            role.get("player_name"),
                            role.get("player_id"),
                            role.get("sponsor_name"),
                            role.get("sponsor_id"),
                            role.get("description1"),
                            role.get("description2"),
                            role.get("description3"),
                            role.get("description4"),
                        ),
                    )
                conn.commit()
                return role_id
            except Exception:
                conn.rollback()
                raise

    def update_field(self, game_number: int, role_id: int, field: str, value):
        """Update a specific field for a role."""
        valid_fields = [
            "team", "player_name", "player_id", "sponsor_name", "sponsor_id",
            "description1", "description2", "description3", "description4",
            "role_name", "win", "count", "mvp",
        ]
        if field not in valid_fields:
            raise ValueError(f"Invalid field: {field}")
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE roles SET {field} = ? WHERE game_number = ? AND role_id = ?",
                (value, game_number, role_id),
            )
            conn.commit()

    def update_game_count(self, game_number: int, count_value: int):
        """Include or exclude an entire game from stats."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE roles SET count = ? WHERE game_number = ?", (count_value, game_number))
            conn.commit()

    def delete_role(self, game_number: int, role_id: int):
        """Delete a single role."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM roles WHERE game_number = ? AND role_id = ?", (game_number, role_id))
            conn.commit()

    def delete_game(self, game_number: int):
        """Delete an entire game and all its roles."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM roles WHERE game_number = ?", (game_number,))
            conn.commit()

    def set_winners(self, game_number: int, winning_teams: List[int]):
        """Set winning teams for a game."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE roles SET win = 0 WHERE game_number = ?", (game_number,))
            if winning_teams:
                placeholders = ",".join("?" * len(winning_teams))
                cursor.execute(
                    f"UPDATE roles SET win = 1 WHERE game_number = ? AND team IN ({placeholders})",
                    [game_number] + winning_teams,
                )
            conn.commit()

    def add_hosts(self, game_number: int, hosts: list):
        """Add or replace host entries for a game (max 5)."""
        with self._connect() as conn:
            cursor = conn.cursor()
            for member in hosts[:5]:
                cursor.execute("""
                    INSERT OR REPLACE INTO game_hosts (game_number, host_name, host_id, count)
                    VALUES (?, ?, ?, 1)
                """, (game_number, getattr(member, 'display_name', member.name), member.id))
            conn.commit()

    def remove_host(self, game_number: int, host_id: int) -> bool:
        """Remove a host from a game. Returns True if host was found and removed."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM game_hosts WHERE game_number = ? AND host_id = ?", (game_number, host_id))
            conn.commit()
            return cursor.rowcount > 0

    # -------------------------------------------------------------------------
    # Reads — games / roles
    # -------------------------------------------------------------------------

    def get_all_games(self) -> List[Tuple[int, str]]:
        """Return all games ordered newest first."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT game_number, game_name FROM roles ORDER BY game_number DESC")
            return [(row[0], row[1]) for row in cursor.fetchall()]

    def get_winning_teams(self, game_number: int) -> List[str]:
        """Return names of winning teams for a game."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT DISTINCT team FROM roles WHERE game_number = ? AND win = 1",
                (game_number,),
            )
            return [TEAMS.get(row[0], "Unknown") for row in cursor.fetchall()]

    def get_roles_by_team(self, game_number: int, team: int) -> List[Tuple]:
        """Return (role_id, role_name, player_name, count) for a team."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT role_id, role_name, player_name, count FROM roles "
                "WHERE game_number = ? AND team = ? ORDER BY role_id",
                (game_number, team),
            )
            return cursor.fetchall()

    def get_role_details(self, game_number: int, role_id: int) -> Optional[dict]:
        """Return all fields for a single role as a dict, or None."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM roles WHERE game_number = ? AND role_id = ?",
                (game_number, role_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_game_players(self, game_number: int):
        """Return (player_name, sponsor_name, team, win) rows for counted non-bonus players."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT player_name, sponsor_name, team, win
                FROM roles
                WHERE game_number = ? AND player_id IS NOT NULL AND count = 1 AND team != 5
            """, (game_number,))
            return cursor.fetchall()

    def get_game_summary(self, game_number: int):
        """Return team counts, total roles, and winning teams for a game."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT team, COUNT(*) AS cnt FROM roles WHERE game_number = ? GROUP BY team",
                (game_number,),
            )
            team_counts = {row["team"]: row["cnt"] for row in cursor.fetchall()}

            cursor.execute("SELECT COUNT(*) FROM roles WHERE game_number = ?", (game_number,))
            total_roles = cursor.fetchone()[0]

            cursor.execute(
                "SELECT DISTINCT team FROM roles WHERE game_number = ? AND win = 1",
                (game_number,),
            )
            winning_teams = [row[0] for row in cursor.fetchall()]

        return {"team_counts": team_counts, "total_roles": total_roles, "winning_teams": winning_teams}

    def get_all_game_summaries(self) -> List[dict]:
        """Return stats dicts for every recorded game, newest first.

        Used by `.gamesearch`. Percentages are computed over all roles in a
        game (including bonus roles), matching the in-game role list;
        `winning_teams` holds numeric team ids."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT game_number, team, COUNT(*) AS cnt
                FROM roles
                GROUP BY game_number, team
            """)
            team_map = {}
            for row in cursor.fetchall():
                team_map.setdefault(row["game_number"], {})[row["team"]] = row["cnt"]

            cursor.execute("""
                SELECT game_number, COUNT(*) AS total
                FROM roles
                GROUP BY game_number
            """)
            totals = {row["game_number"]: row["total"] for row in cursor.fetchall()}

            cursor.execute("""
                SELECT DISTINCT game_number, team
                FROM roles
                WHERE win = 1
            """)
            winners = {}
            for row in cursor.fetchall():
                winners.setdefault(row["game_number"], []).append(row["team"])

        summaries = []
        for game_number, game_name in self.get_all_games():
            summaries.append({
                "game_number": game_number,
                "game_name": game_name or f"Game {game_number}",
                "team_counts": team_map.get(game_number, {}),
                "total_roles": totals.get(game_number, 0),
                "winning_teams": winners.get(game_number, []),
            })
        return summaries

    def get_hosts_for_game(self, game_number: int):
        """Return host names for a game."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT host_name FROM game_hosts WHERE game_number = ? AND count = 1",
                (game_number,),
            )
            return [row[0] for row in cursor.fetchall()]

    # -------------------------------------------------------------------------
    # Search
    # -------------------------------------------------------------------------

    def search_roles_fuzzy(self, query: str, limit: int = 25) -> List[dict]:
        """LIKE-based search across role name, player name, and sponsor name."""
        with self._connect() as conn:
            cursor = conn.cursor()
            q = f"%{query.lower()}%"
            cursor.execute("""
                SELECT * FROM roles
                WHERE LOWER(role_name) LIKE ?
                   OR LOWER(player_name) LIKE ?
                   OR LOWER(sponsor_name) LIKE ?
                ORDER BY game_number DESC
                LIMIT ?
            """, (q, q, q, limit))
            return [dict(row) for row in cursor.fetchall()]

    def search_roles_deep(self, tokens: List[str], limit: int = 25) -> List[dict]:
        """Substring search across all text fields of roles.

        Returns roles where ANY text field contains the token (OR semantics
        across tokens). Returns all roles with row data plus a '_matches' key
        containing the number of distinct token matches."""
        with self._connect() as conn:
            cursor = conn.cursor()
            all_roles = [dict(row) for row in cursor.execute("SELECT * FROM roles ORDER BY game_number DESC").fetchall()]

        TEAM_NAMES = {1: "Village", 2: "Evil", 3: "Random Killer", 4: "Neutral", 5: "Bonus/Extra"}

        results = []
        for role in all_roles:
            text_fields = [
                role.get("role_name") or "",
                role.get("player_name") or "",
                role.get("sponsor_name") or "",
                role.get("game_name") or "",
                role.get("description1") or "",
                role.get("description2") or "",
                role.get("description3") or "",
                role.get("description4") or "",
                TEAM_NAMES.get(role.get("team"), ""),
            ]
            combined = " ".join(text_fields).lower()
            matched_count = 0
            for token in tokens:
                if token.lower() in combined:
                    matched_count += 1
            if matched_count > 0:
                role["_matches"] = matched_count
                results.append(role)

        results.sort(key=lambda r: r["_matches"], reverse=True)
        return results[:limit]

    def search_roles_deep_phrase(self, phrase: str, limit: int = 25) -> List[dict]:
        """Exact phrase search across all text fields.

        Returns roles where the phrase (case-insensitive substring) appears
        anywhere in any text field. Returns results ordered by game_number DESC."""
        with self._connect() as conn:
            cursor = conn.cursor()
            q = f"%{phrase.lower()}%"
            cursor.execute("""
                SELECT DISTINCT roles.* FROM roles
                WHERE LOWER(role_name) LIKE ?
                   OR LOWER(player_name) LIKE ?
                   OR LOWER(sponsor_name) LIKE ?
                   OR LOWER(game_name) LIKE ?
                   OR LOWER(description1) LIKE ?
                   OR LOWER(description2) LIKE ?
                   OR LOWER(description3) LIKE ?
                   OR LOWER(description4) LIKE ?
                ORDER BY game_number DESC
                LIMIT ?
            """, (q, q, q, q, q, q, q, q, limit))
            return [dict(row) for row in cursor.fetchall()]

    def search_roles_by_player_name(self, player_name: str) -> List[dict]:
        """Exact (case-insensitive) player name search across all games."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM roles WHERE LOWER(player_name) = LOWER(?)", (player_name,))
            return [dict(row) for row in cursor.fetchall()]

    def search_roles_by_player_id(self, player_id: int) -> List[dict]:
        """Player ID search across all games."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM roles WHERE player_id = ?", (player_id,))
            return [dict(row) for row in cursor.fetchall()]

    def search_roles_by_sponsor_name(self, sponsor_name: str) -> List[dict]:
        """Exact (case-insensitive) sponsor name search across all games."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM roles WHERE LOWER(sponsor_name) = LOWER(?)", (sponsor_name,))
            return [dict(row) for row in cursor.fetchall()]

    def search_roles_by_sponsor_id(self, sponsor_id: int) -> List[dict]:
        """Sponsor ID search across all games."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM roles WHERE sponsor_id = ?", (sponsor_id,))
            return [dict(row) for row in cursor.fetchall()]

    def get_host_name_by_id(self, discord_id: int) -> str | None:
        """Return the most recent host_name for a Discord ID, or None."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT host_name FROM game_hosts
                WHERE host_id = ? AND host_name IS NOT NULL
                ORDER BY game_number DESC LIMIT 1
            """, (discord_id,))
            row = cursor.fetchone()
            return row[0] if row else None

    def get_sponsor_name_by_id(self, discord_id: int) -> str | None:
        """Backward-compat alias for get_host_name_by_id."""
        return self.get_host_name_by_id(discord_id)

    def search_games_by_host_name(self, host_name: str) -> List[Tuple[int, str]]:
        """Search games overseered by a host (case-insensitive)."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT h.game_number, r.game_name
                FROM game_hosts h
                JOIN roles r ON r.game_number = h.game_number
                WHERE LOWER(h.host_name) = LOWER(?)
                ORDER BY h.game_number DESC
            """, (host_name,))
            seen = {}
            for row in cursor.fetchall():
                if row[0] not in seen:
                    seen[row[0]] = row[1]
            return list(seen.items())

    def search_hosts_fuzzy(self, query: str, limit: int = 25) -> List[str]:
        """LIKE-based search for host names, returns matching distinct names."""
        with self._connect() as conn:
            cursor = conn.cursor()
            q = f"%{query.lower()}%"
            cursor.execute("""
                SELECT DISTINCT host_name FROM game_hosts
                WHERE LOWER(host_name) LIKE ?
                ORDER BY host_name
                LIMIT ?
            """, (q, limit))
            return [row[0] for row in cursor.fetchall()]

    def search_games_by_sponsor_name(self, sponsor_name: str) -> List[Tuple[int, str]]:
        """Backward-compat alias for search_games_by_host_name."""
        return self.search_games_by_host_name(sponsor_name)

    def get_overseer_stats(self, host_name: str) -> dict:
        """Get team winrates for games overseered by a host."""
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                SELECT DISTINCT game_number FROM game_hosts
                WHERE LOWER(host_name) = LOWER(?)
            """, (host_name,))
            game_numbers = [row[0] for row in cursor.fetchall()]

            if not game_numbers:
                return {}

            total_games = len(game_numbers)
            placeholders = ','.join(['?'] * len(game_numbers))
            params = game_numbers

            cursor.execute(f"""
                SELECT team,
                       COUNT(DISTINCT game_number) AS games,
                       SUM(win) AS wins
                FROM roles
                WHERE game_number IN ({placeholders}) AND count = 1 AND team != 5
                GROUP BY team
            """, params)

            team_stats = {}
            for row in cursor.fetchall():
                team_name = TEAMS.get(row["team"], f"Team {row['team']}")
                games = row["games"] or 0
                wins = row["wins"] or 0
                team_stats[team_name] = {
                    "games": games,
                    "wins": wins,
                    "winrate": (wins / games * 100) if games else 0,
                }

            return {
                "total_games": total_games,
                "team_stats": team_stats,
            }

    def get_overseer_game_history(self, host_name: str) -> List[dict]:
        """Return per-game details for all games overseered by a host."""
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                SELECT DISTINCT h.game_number, r.game_name
                FROM game_hosts h
                JOIN roles r ON r.game_number = h.game_number
                WHERE LOWER(h.host_name) = LOWER(?)
                ORDER BY h.game_number DESC
            """, (host_name,))
            seen = {}
            for row in cursor.fetchall():
                if row[0] not in seen:
                    seen[row[0]] = row[1]
            games = list(seen.items())

            if not games:
                return []

            game_nums = [g[0] for g in games]
            placeholders = ','.join(['?'] * len(game_nums))

            cursor.execute(f"""
                SELECT game_number, team, COUNT(*) AS cnt
                FROM roles
                WHERE game_number IN ({placeholders}) AND count = 1 AND team != 5
                GROUP BY game_number, team
            """, game_nums)
            team_counts_data = {}
            for row in cursor.fetchall():
                gn = row["game_number"]
                if gn not in team_counts_data:
                    team_counts_data[gn] = {}
                team_counts_data[gn][row["team"]] = row["cnt"]

            cursor.execute(f"""
                SELECT game_number, team
                FROM roles
                WHERE game_number IN ({placeholders}) AND win = 1
                GROUP BY game_number, team
            """, game_nums)
            winning_data = {}
            for row in cursor.fetchall():
                gn = row["game_number"]
                if gn not in winning_data:
                    winning_data[gn] = []
                winning_data[gn].append(row["team"])

            result = []
            for game_number, game_name in games:
                result.append({
                    "game_number": game_number,
                    "game_name": game_name.replace('-', ' ').title(),
                    "team_counts": team_counts_data.get(game_number, {}),
                    "winning_teams": winning_data.get(game_number, []),
                })

            return result

    def get_all_overseer_stats(self, min_games: int = 1) -> List[dict]:
        """Return aggregated stats for every overseer (host)."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    h.host_id,
                    MAX(h.host_name) AS host_name,
                    COUNT(DISTINCT h.game_number) AS total_games,
                    COUNT(DISTINCT CASE WHEN r.team = 1 AND r.win = 1 THEN h.game_number END) AS village_wins,
                    COUNT(DISTINCT CASE WHEN r.team = 2 AND r.win = 1 THEN h.game_number END) AS evil_wins,
                    COUNT(DISTINCT CASE WHEN r.team = 3 AND r.win = 1 THEN h.game_number END) AS rk_wins,
                    COUNT(DISTINCT CASE WHEN r.team = 4 AND r.win = 1 THEN h.game_number END) AS neutral_wins
                FROM game_hosts h
                LEFT JOIN roles r ON r.game_number = h.game_number AND r.count = 1 AND r.team != 5
                WHERE h.host_name IS NOT NULL AND h.host_name != ''
                GROUP BY h.host_id
                HAVING COUNT(DISTINCT h.game_number) >= ?
                ORDER BY COUNT(DISTINCT h.game_number) DESC
            """, (min_games,))

            results = []
            for row in cursor.fetchall():
                total = row["total_games"] or 0
                vw = row["village_wins"] or 0
                ew = row["evil_wins"] or 0
                rw = row["rk_wins"] or 0
                nw = row["neutral_wins"] or 0
                total_wins = vw + ew + rw + nw

                results.append({
                    "sponsor_id": row["host_id"],
                    "sponsor_name": row["host_name"],
                    "total_games": total,
                    "village_wins": vw,
                    "village_wr": (vw / total * 100) if total else 0,
                    "evil_wins": ew,
                    "evil_wr": (ew / total * 100) if total else 0,
                    "rk_wins": rw,
                    "rk_wr": (rw / total * 100) if total else 0,
                    "neutral_wins": nw,
                    "neutral_wr": (nw / total * 100) if total else 0,
                    "total_wins": total_wins,
                    "winrate": (total_wins / total * 100) if total else 0,
                })

            return results

    # Deprecated — kept for backward compatibility
    def search_role_by_name(self, game_number: int, role_name: str) -> Optional[dict]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM roles WHERE game_number = ? AND LOWER(role_name) = LOWER(?)",
                (game_number, role_name),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    # Deprecated — kept for backward compatibility
    def search_roles_by_name_all(self, role_name: str) -> List[dict]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM roles WHERE LOWER(role_name) = LOWER(?)", (role_name,))
            return [dict(row) for row in cursor.fetchall()]

    # -------------------------------------------------------------------------
    # Player stats
    # -------------------------------------------------------------------------

    def get_player_stats(self, player_id: int) -> dict:
        """Return a full stats dict for a player using minimal round-trips."""
        with self._connect() as conn:
            cursor = conn.cursor()

            # All player-side stats + per-team breakdown in one query
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT game_number) AS games_as_player,
                    SUM(CASE WHEN win = 1 THEN 1 ELSE 0 END) AS wins_as_player,
                    SUM(CASE WHEN team = 1 THEN 1 ELSE 0 END) AS village_total,
                    SUM(CASE WHEN team = 1 AND win = 1 THEN 1 ELSE 0 END) AS village_wins,
                    SUM(CASE WHEN team = 2 THEN 1 ELSE 0 END) AS evil_total,
                    SUM(CASE WHEN team = 2 AND win = 1 THEN 1 ELSE 0 END) AS evil_wins,
                    SUM(CASE WHEN team = 3 THEN 1 ELSE 0 END) AS rk_total,
                    SUM(CASE WHEN team = 3 AND win = 1 THEN 1 ELSE 0 END) AS rk_wins,
                    SUM(CASE WHEN team = 4 THEN 1 ELSE 0 END) AS neutral_total,
                    SUM(CASE WHEN team = 4 AND win = 1 THEN 1 ELSE 0 END) AS neutral_wins,
                    SUM(CASE WHEN team = 5 THEN 1 ELSE 0 END) AS bonus_total,
                    SUM(CASE WHEN team = 5 AND win = 1 THEN 1 ELSE 0 END) AS bonus_wins,
                    SUM(CASE WHEN mvp = 1 AND team != 5 THEN 1 ELSE 0 END) AS total_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 1 THEN 1 ELSE 0 END) AS village_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 2 THEN 1 ELSE 0 END) AS evil_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 3 THEN 1 ELSE 0 END) AS rk_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 4 THEN 1 ELSE 0 END) AS neutral_mvps
                FROM roles
                WHERE player_id = ? AND count = 1
            """, (player_id,))
            pr = cursor.fetchone()

            # Sponsor stats
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT game_number) AS games_as_sponsor,
                    SUM(CASE WHEN win = 1 THEN 1 ELSE 0 END) AS wins_as_sponsor
                FROM roles
                WHERE sponsor_id = ? AND count = 1 AND team != 5
            """, (player_id,))
            sr = cursor.fetchone()

            # Unique participations — counts a game only once even if the person
            # was both player AND sponsor in the same game. Overseered (hosted)
            # games count toward participation too.
            cursor.execute("""
                SELECT COUNT(DISTINCT game_number)
                FROM (
                    SELECT game_number FROM roles
                    WHERE (player_id = ? OR sponsor_id = ?) AND count = 1 AND team != 5
                    UNION
                    SELECT game_number FROM game_hosts
                    WHERE host_id = ? AND count = 1
                )
            """, (player_id, player_id, player_id))
            total_participations = cursor.fetchone()[0]

            # Total counted non-bonus games in the database
            cursor.execute("SELECT COUNT(DISTINCT game_number) FROM roles WHERE count = 1 AND team != 5")
            total_games = cursor.fetchone()[0]

            # Village winstreak
            cursor.execute("""
                SELECT game_number, win FROM roles
                WHERE player_id = ? AND count = 1 AND team = 1
                ORDER BY game_number ASC
            """, (player_id,))
            streak_rows = cursor.fetchall()

            # Overall streaks and form
            cursor.execute("""
                SELECT win FROM roles
                WHERE player_id = ? AND count = 1 AND team != 5
                ORDER BY game_number ASC
            """, (player_id,))
            all_streak_rows = cursor.fetchall()

        games_as_player = pr["games_as_player"] or 0
        wins_as_player = pr["wins_as_player"] or 0
        games_as_sponsor = sr["games_as_sponsor"] or 0
        wins_as_sponsor = sr["wins_as_sponsor"] or 0

        longest_winstreak = current_streak = 0
        for row in streak_rows:
            if row["win"] == 1:
                current_streak += 1
                longest_winstreak = max(longest_winstreak, current_streak)
            else:
                current_streak = 0

        ws = ls = cws = cls = 0
        form_list = []
        for row in all_streak_rows:
            if row["win"] == 1:
                cws += 1
                cls = 0
                ws = max(ws, cws)
                form_list.append("W")
            else:
                cls += 1
                cws = 0
                ls = max(ls, cls)
                form_list.append("L")
        
        form_str = " ".join(form_list[-5:]) if form_list else ""

        team_stats = {
            TEAMS[1]: {"total": pr["village_total"] or 0, "wins": pr["village_wins"] or 0},
            TEAMS[2]: {"total": pr["evil_total"] or 0,   "wins": pr["evil_wins"] or 0},
            TEAMS[3]: {"total": pr["rk_total"] or 0,     "wins": pr["rk_wins"] or 0},
            TEAMS[4]: {"total": pr["neutral_total"] or 0,"wins": pr["neutral_wins"] or 0},
            TEAMS[5]: {"total": pr["bonus_total"] or 0,  "wins": pr["bonus_wins"] or 0},
        }

        return {
            "games_as_player": games_as_player,
            "games_as_sponsor": games_as_sponsor,
            "total_games": total_games,
            "total_participations": total_participations,
            "participation_rate": (total_participations / total_games * 100) if total_games else 0,
            "wins_as_player": wins_as_player,
            "wins_as_sponsor": wins_as_sponsor,
            "total_wins": wins_as_player,
            "winrate": (wins_as_player / games_as_player * 100) if games_as_player else 0,
            "team_stats": team_stats,
            "longest_winstreak": longest_winstreak,
            "ws": ws,
            "ls": ls,
            "cws": cws,
            "cls": cls,
            "form": form_str,
            "total_mvps": pr["total_mvps"] or 0,
            "village_mvps": pr["village_mvps"] or 0,
            "evil_mvps": pr["evil_mvps"] or 0,
            "rk_mvps": pr["rk_mvps"] or 0,
            "neutral_mvps": pr["neutral_mvps"] or 0,
        }

    def get_all_players_stats(self) -> List[dict]:
        """Return aggregated stats for every player."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    player_id, MAX(player_name) AS player_name, COUNT(*) AS games,
                    SUM(CASE WHEN win = 1 THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN team = 1 THEN 1 ELSE 0 END) AS village_games,
                    SUM(CASE WHEN team = 1 AND win = 1 THEN 1 ELSE 0 END) AS village_wins,
                    SUM(CASE WHEN team = 2 THEN 1 ELSE 0 END) AS evil_games,
                    SUM(CASE WHEN team = 2 AND win = 1 THEN 1 ELSE 0 END) AS evil_wins,
                    SUM(CASE WHEN team = 3 THEN 1 ELSE 0 END) AS rk_games,
                    SUM(CASE WHEN team = 3 AND win = 1 THEN 1 ELSE 0 END) AS rk_wins,
                    SUM(CASE WHEN team = 4 THEN 1 ELSE 0 END) AS neutral_games,
                    SUM(CASE WHEN team = 4 AND win = 1 THEN 1 ELSE 0 END) AS neutral_wins,
                    SUM(CASE WHEN mvp = 1 AND team != 5 THEN 1 ELSE 0 END) AS total_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 1 THEN 1 ELSE 0 END) AS village_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 2 THEN 1 ELSE 0 END) AS evil_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 3 THEN 1 ELSE 0 END) AS rk_mvps,
                    SUM(CASE WHEN mvp = 1 AND team = 4 THEN 1 ELSE 0 END) AS neutral_mvps
                FROM roles
                WHERE player_id IS NOT NULL AND count = 1 AND team != 5
                GROUP BY player_id
            """)
            rows = cursor.fetchall()

            cursor.execute("""
                SELECT game_number, MIN(player_id) AS player_id
                FROM roles
                WHERE win = 1 AND player_id IS NOT NULL AND count = 1 AND team != 5
                GROUP BY game_number
                HAVING COUNT(*) = 1
            """)
            solo_rows = cursor.fetchall()

            # Streak tracking for all players
            cursor.execute("""
                SELECT player_id, win FROM roles
                WHERE player_id IS NOT NULL AND count = 1 AND team != 5
                ORDER BY player_id, game_number ASC
            """)
            game_rows = cursor.fetchall()

        solo_map: dict = {}
        for row in solo_rows:
            pid = row["player_id"]
            if pid:
                solo_map[pid] = solo_map.get(pid, 0) + 1

        streak_map = {}
        for row in game_rows:
            pid = row["player_id"]
            win = row["win"]
            if pid not in streak_map:
                streak_map[pid] = {"ws_max": 0, "ws_curr": 0, "ws_freq": 0, "ls_max": 0, "ls_curr": 0, "ls_freq": 0}
            
            s = streak_map[pid]
            if win == 1:
                s["ws_curr"] += 1
                s["ls_curr"] = 0
                if s["ws_curr"] > s["ws_max"]:
                    s["ws_max"] = s["ws_curr"]
                    s["ws_freq"] = 1
                elif s["ws_curr"] == s["ws_max"] and s["ws_max"] > 0:
                    s["ws_freq"] += 1
            else:
                s["ls_curr"] += 1
                s["ws_curr"] = 0
                if s["ls_curr"] > s["ls_max"]:
                    s["ls_max"] = s["ls_curr"]
                    s["ls_freq"] = 1
                elif s["ls_curr"] == s["ls_max"] and s["ls_max"] > 0:
                    s["ls_freq"] += 1

        stats = []
        for row in rows:
            pid = row["player_id"]
            if not pid:
                continue
            games = row["games"] or 0
            wins = row["wins"] or 0
            vg = row["village_games"] or 0
            vw = row["village_wins"] or 0
            eg = row["evil_games"] or 0
            ew = row["evil_wins"] or 0
            rg = row["rk_games"] or 0
            rw = row["rk_wins"] or 0
            ng = row["neutral_games"] or 0
            nw = row["neutral_wins"] or 0
            tm = row["total_mvps"] or 0
            vm = row["village_mvps"] or 0
            em = row["evil_mvps"] or 0
            rm = row["rk_mvps"] or 0
            nm = row["neutral_mvps"] or 0
            stats.append({
                "player_id": pid,
                "player_name": row["player_name"] or f"User-{pid}",
                "games": games,
                "wins": wins,
                "winrate": (wins / games * 100) if games > 0 else 0.0,
                "village_games": vg, "village_wins": vw,
                "village_wr": (vw / vg * 100) if vg > 0 else 0.0,
                "evil_games": eg, "evil_wins": ew,
                "evil_wr": (ew / eg * 100) if eg > 0 else 0.0,
                "rk_games": rg, "rk_wins": rw,
                "rk_wr": (rw / rg * 100) if rg > 0 else 0.0,
                "neutral_games": ng, "neutral_wins": nw,
                "neutral_wr": (nw / ng * 100) if ng > 0 else 0.0,
                "solo_wins": solo_map.get(pid, 0),
                "total_mvps": tm,
                "village_mvps": vm,
                "evil_mvps": em,
                "rk_mvps": rm,
                "neutral_mvps": nm,
                "ws_max": streak_map.get(pid, {}).get("ws_max", 0),
                "ws_freq": streak_map.get(pid, {}).get("ws_freq", 0),
                "ls_max": streak_map.get(pid, {}).get("ls_max", 0),
                "ls_freq": streak_map.get(pid, {}).get("ls_freq", 0),
            })

        return stats

    def get_winrate_stats(self) -> dict:
        """Return win/loss totals and winrate per team.

        Team roles (Village/Evil/RK) are counted per game: a team win marks
        every role on that team in the DB, so totals and wins use distinct
        game numbers. Neutrals win as individuals, so they stay per role.
        Each entry carries total_games (the shared counted game pool) for the
        split display.
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(DISTINCT game_number) AS total_games "
                "FROM roles WHERE count = 1 AND team != 5"
            )
            total_games = cursor.fetchone()["total_games"]
            stats = {}
            for team_id, team_name in TEAMS.items():
                if team_id == 5:
                    continue
                if team_id == 4:
                    cursor.execute("""
                        SELECT COUNT(*) AS total,
                            SUM(CASE WHEN win = 1 THEN 1 ELSE 0 END) AS wins
                        FROM roles
                        WHERE team = ? AND count = 1
                    """, (team_id,))
                else:
                    cursor.execute("""
                        SELECT COUNT(DISTINCT game_number) AS total,
                            COUNT(DISTINCT CASE WHEN win = 1 THEN game_number END) AS wins
                        FROM roles
                        WHERE team = ? AND count = 1
                    """, (team_id,))
                row = cursor.fetchone()
                total = row["total"]
                wins = row["wins"] or 0
                stats[team_name] = {
                    "total": total,
                    "wins": wins,
                    "winrate": (wins / total * 100) if total else 0.0,
                    "total_games": total_games,
                }
        return stats

    def get_team_win_games(self, team_id: int) -> List[Tuple[int, str]]:
        """Return the (game_number, game_name) of games a team won, newest first."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT game_number, game_name
                FROM roles
                WHERE team = ? AND win = 1 AND count = 1
                ORDER BY game_number DESC
            """, (team_id,))
            return [(row[0], row[1]) for row in cursor.fetchall()]

    def get_first_game_played(self, player_id: int):
        """Return (game_number, game_name) of the first counted game for a player."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT game_number, game_name FROM roles
                WHERE player_id = ? AND count = 1 AND team != 5
                ORDER BY game_number ASC LIMIT 1
            """, (player_id,))
            row = cursor.fetchone()
            return (row["game_number"], row["game_name"]) if row else (None, None)

    def get_games_played(self, player_id: int):
        """Return an ordered list of game numbers the player appeared in
        (played games plus games they overseered as host)."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT game_number FROM roles
                WHERE player_id = ? AND count = 1 AND team != 5
                UNION
                SELECT game_number FROM game_hosts
                WHERE host_id = ? AND count = 1
                ORDER BY game_number ASC
            """, (player_id, player_id))
            return [row[0] for row in cursor.fetchall()]

    def get_player_game_history(self, player_id: int):
        """Return full ordered game history for a player."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT game_number, game_name, role_id, role_name, team, win, mvp
                FROM roles
                WHERE player_id = ? AND count = 1 AND team != 5
                ORDER BY game_number DESC
            """, (player_id,))
            return [
                {
                    "game_number": row["game_number"],
                    "game_name": row["game_name"],
                    "role_id": row["role_id"],
                    "role_name": row["role_name"],
                    "team": row["team"],
                    "result": "🏆 Win" if row["win"] == 1 else "❌ Loss",
                    "mvp": row["mvp"] == 1,
                }
                for row in cursor.fetchall()
            ]

    # -------------------------------------------------------------------------
    # Allies / nemeses (shared helpers)
    # -------------------------------------------------------------------------

    @staticmethod
    def _latest_player_names(cursor) -> dict[int, str]:
        """Map each player_id to the name they were most recently recorded under.

        A player's stored name can change between games (nickname vs username, or
        even a raw mention), so reports show one canonical name per player rather
        than whichever name happened to land on a given row.
        """
        cursor.execute("""
            SELECT player_id, player_name
            FROM roles
            WHERE player_id IS NOT NULL
              AND player_name IS NOT NULL
              AND player_name != ''
            ORDER BY player_id, game_number DESC, role_id DESC
        """)
        latest: dict[int, str] = {}
        for row in cursor.fetchall():
            pid = row["player_id"]
            if pid not in latest:
                latest[pid] = row["player_name"]
        return latest

    def _get_teammate_rows(self, player_id: int):
        """Return same-team co-occurrence rows for ally computation."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                WITH shared_games AS (
                    SELECT
                        r1.game_number AS game_number,
                        r2.player_id AS ally_player_id,
                        MAX(CASE WHEN r1.win = 1 AND r2.win = 1 THEN 1 ELSE 0 END) AS win_together
                    FROM roles r1
                    JOIN roles r2 ON r1.game_number = r2.game_number
                    WHERE r1.player_id = ?
                      AND r2.player_id IS NOT NULL
                      AND r2.player_id != r1.player_id
                      AND r1.team = r2.team
                      AND r1.count = 1 AND r2.count = 1
                      AND r1.team != 5 AND r2.team != 5
                    GROUP BY r1.game_number, r2.player_id
                )
                SELECT
                    ally_player_id AS player_id,
                    SUM(win_together) AS wins_together,
                    COUNT(*) AS games_together
                FROM shared_games
                GROUP BY ally_player_id
            """, (player_id,))
            agg_rows = cursor.fetchall()

            latest_names = self._latest_player_names(cursor)

            return [
                (row["player_id"], latest_names.get(row["player_id"], f"Player {row['player_id']}"), row["wins_together"], row["games_together"])
                for row in agg_rows
            ]

    def _get_opponent_rows(self, player_id: int):
        """Return opposing-team co-occurrence rows for nemesis computation.

        Grouped by player_id only. Grouping by player_name too would split one
        person into a row per name they were recorded under (a nickname and a
        username, say), which both double-counts them in the nemesis list and
        spreads their real record across several weaker entries. The display
        name is resolved once per player from their most recent game.
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    r2.player_id AS player_id,
                    SUM(CASE WHEN r2.win = 1 AND r1.win = 0 THEN 1 ELSE 0 END) AS losses_to,
                    COUNT(*) AS games_together
                FROM roles r1
                JOIN roles r2 ON r1.game_number = r2.game_number
                WHERE r1.player_id = ?
                  AND r2.player_id IS NOT NULL
                  AND r2.player_id != r1.player_id
                  AND r1.team != r2.team
                  AND r1.count = 1 AND r2.count = 1
                  AND r1.team != 5 AND r2.team != 5
                GROUP BY r2.player_id
            """, (player_id,))
            agg_rows = cursor.fetchall()

            latest_names = self._latest_player_names(cursor)

            return [
                (row["player_id"], latest_names.get(row["player_id"], f"Player {row['player_id']}"), row["losses_to"], row["games_together"])
                for row in agg_rows
            ]

    def _get_player_game_count(self, player_id: int) -> int:
        """Return total counted non-bonus games for a player."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COUNT(DISTINCT game_number) FROM roles
                WHERE player_id = ? AND count = 1 AND team != 5
            """, (player_id,))
            return cursor.fetchone()[0] or 0

    @staticmethod
    def _rank_rows(rows, threshold: int, top_n: int, key_fn, reverse=True):
        """Sort and fill rows into strong / backup / tiny tiers."""
        MIN_SAMPLE = 3
        strong, backup, tiny = [], [], []
        for pid, pname, primary_stat, games in rows:
            if games <= 0:
                continue
            rate = primary_stat / games
            entry = (pid, pname, primary_stat, games, rate)
            if primary_stat >= threshold:
                strong.append(entry)
            elif games >= MIN_SAMPLE:
                backup.append(entry)
            else:
                tiny.append(entry)

        for bucket in (strong, backup, tiny):
            bucket.sort(key=key_fn, reverse=reverse)

        result = strong[:]
        if len(result) < top_n:
            result.extend(backup[: top_n - len(result)])
        if len(result) < top_n:
            result.extend(tiny[: top_n - len(result)])
        return result[:top_n]

    def get_top_allies2(self, player_id: int):
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        rows = self._get_teammate_rows(player_id)
        return self._rank_rows(rows, threshold, 5, key_fn=lambda x: (x[4], x[3]), reverse=True)

    def get_worst_allies2(self, player_id: int):
        """Return the 5 worst same-team allies, sorted ascending by winrate (lowest first).

        Unlike get_top_allies2, the tuple returned is still (pid, pname, wins, games, wr)
        so callers can display winrate consistently. The "strong" tier threshold is based
        on losses (games - wins), not wins — many losses together = definitively a bad ally.
        """
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        MIN_SAMPLE = 3
        TOP_N = 5

        strong, backup, tiny = [], [], []
        for pid, pname, wins, games in self._get_teammate_rows(player_id):
            if games <= 0:
                continue
            wr = wins / games
            entry = (pid, pname, wins, games, wr)
            # Threshold on losses, not wins — many losses = confirmed bad ally
            if (games - wins) >= threshold:
                strong.append(entry)
            elif games >= MIN_SAMPLE:
                backup.append(entry)
            else:
                tiny.append(entry)

        # Ascending by WR (lowest WR = worst ally first), then descending by games for ties
        for bucket in (strong, backup, tiny):
            bucket.sort(key=lambda x: (x[4], -x[3]))

        result = strong[:]
        if len(result) < TOP_N:
            result.extend(backup[: TOP_N - len(result)])
        if len(result) < TOP_N:
            result.extend(tiny[: TOP_N - len(result)])
        return result[:TOP_N]

    def get_top_nemeses2(self, player_id: int):
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        rows = self._get_opponent_rows(player_id)
        return self._rank_rows(rows, threshold, 5, key_fn=lambda x: (x[4], x[3]), reverse=True)

    def get_all_allies2(self, player_id: int):
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        rows = self._get_teammate_rows(player_id)
        return self._rank_rows(rows, threshold, len(rows), key_fn=lambda x: (x[4], x[3]), reverse=True)

    def get_all_worst_allies2(self, player_id: int):
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        MIN_SAMPLE = 3

        strong, backup, tiny = [], [], []
        for pid, pname, wins, games in self._get_teammate_rows(player_id):
            if games <= 0:
                continue
            wr = wins / games
            entry = (pid, pname, wins, games, wr)
            if (games - wins) >= threshold:
                strong.append(entry)
            elif games >= MIN_SAMPLE:
                backup.append(entry)
            else:
                tiny.append(entry)

        for bucket in (strong, backup, tiny):
            bucket.sort(key=lambda x: (x[4], -x[3]))

        result = strong[:]
        result.extend(backup)
        result.extend(tiny)
        return result

    def get_all_nemeses2(self, player_id: int):
        total = self._get_player_game_count(player_id)
        if total == 0:
            return []
        threshold = math.ceil(total * 0.15)
        rows = self._get_opponent_rows(player_id)
        return self._rank_rows(rows, threshold, len(rows), key_fn=lambda x: (x[4], x[3]), reverse=True)

    def get_relation_between(self, player_id: int, other_id: int):
        """Return pairwise relation counts between two players.

        Returns a row with ``same_wins``/``same_games`` (played on the same
        team, won together) and ``diff_games``/``my_wins_vs``/``their_wins_vs``
        (opposite teams, games I won / games they won). Uses the same
        counted-role filters (count=1, team!=5) as the ally/nemesis lists.
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT CASE WHEN r1.team = r2.team AND r1.win = 1 AND r2.win = 1
                                        THEN r1.game_number END) AS same_wins,
                    COUNT(DISTINCT CASE WHEN r1.team = r2.team THEN r1.game_number END)
                        AS same_games,
                    COUNT(DISTINCT CASE WHEN r1.team != r2.team THEN r1.game_number END)
                        AS diff_games,
                    COUNT(DISTINCT CASE WHEN r1.team != r2.team AND r1.win = 1 AND r2.win = 0
                                        THEN r1.game_number END) AS my_wins_vs,
                    COUNT(DISTINCT CASE WHEN r1.team != r2.team AND r2.win = 1 AND r1.win = 0
                                        THEN r1.game_number END) AS their_wins_vs
                FROM roles r1
                JOIN roles r2 ON r1.game_number = r2.game_number
                WHERE r1.player_id = ?
                  AND r2.player_id = ?
                  AND r1.count = 1 AND r2.count = 1
                  AND r1.team != 5 AND r2.team != 5
            """, (player_id, other_id))
            return cursor.fetchone()

    def get_shared_games(self, player_id: int, other_id: int):
        """Return the games both players appeared in, newest first.

        Uses the same counted-role filters as ``get_relation_between``
        (count=1, team!=5) so the shared list lines up with the ally/opponent
        counts next to it. One row per game: if a player somehow has more than
        one counted role in the same game, the lowest role_id is used.
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    r1.game_number AS game_number,
                    r1.game_name AS game_name,
                    r1.role_id AS my_role_id,
                    r1.role_name AS my_role,
                    r1.team AS my_team,
                    r1.win AS my_win,
                    r1.mvp AS my_mvp,
                    r2.role_id AS their_role_id,
                    r2.role_name AS their_role,
                    r2.team AS their_team,
                    r2.win AS their_win
                FROM roles r1
                JOIN roles r2 ON r1.game_number = r2.game_number
                WHERE r1.player_id = ?
                  AND r2.player_id = ?
                  AND r1.count = 1 AND r2.count = 1
                  AND r1.team != 5 AND r2.team != 5
                ORDER BY r1.game_number DESC, r1.role_id ASC, r2.role_id ASC
            """, (player_id, other_id))
            rows = cursor.fetchall()

        shared = []
        seen = set()
        for row in rows:
            if row["game_number"] in seen:
                continue
            seen.add(row["game_number"])
            shared.append({
                "game_number": row["game_number"],
                "game_name": row["game_name"],
                "my_role_id": row["my_role_id"],
                "my_role": row["my_role"],
                "my_team": row["my_team"],
                "my_result": "🏆 Win" if row["my_win"] == 1 else "❌ Loss",
                "my_mvp": row["my_mvp"] == 1,
                "their_role_id": row["their_role_id"],
                "their_role": row["their_role"],
                "their_team": row["their_team"],
                "their_result": "🏆 Win" if row["their_win"] == 1 else "❌ Loss",
                "same_team": row["my_team"] == row["their_team"],
            })
        return shared

    # -------------------------------------------------------------------------
    # Account management
    # -------------------------------------------------------------------------

    def find_accounts_by_name(self, name: str):
        """Return [(id, name)] for every account matching the given name."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT player_id, player_name FROM roles
                WHERE LOWER(player_name) = LOWER(?) AND player_id IS NOT NULL
            """, (name,))
            players = cursor.fetchall()
            cursor.execute("""
                SELECT DISTINCT sponsor_id, sponsor_name FROM roles
                WHERE LOWER(sponsor_name) = LOWER(?) AND sponsor_id IS NOT NULL
            """, (name,))
            sponsors = cursor.fetchall()

        accounts: dict = {}
        for row in players + sponsors:
            accounts[row[0]] = row[1]
        return list(accounts.items())

    def merge_accounts(self, source_id: int, target_id: int, target_name: str):
        """Move all stats from source account to target account."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE roles SET player_id = ?, player_name = ? WHERE player_id = ?",
                (target_id, target_name, source_id),
            )
            cursor.execute(
                "UPDATE roles SET sponsor_id = ?, sponsor_name = ? WHERE sponsor_id = ?",
                (target_id, target_name, source_id),
            )
            conn.commit()

    def get_account_stat_counts(self, discord_id: int):
        """Return (player_rows, sponsor_rows) for a Discord ID."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM roles WHERE player_id = ?", (discord_id,))
            player_rows = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM roles WHERE sponsor_id = ?", (discord_id,))
            sponsor_rows = cursor.fetchone()[0]
        return player_rows, sponsor_rows

    def sync_account_name(
        self,
        discord_id: int,
        new_name: str,
        *,
        include_player: bool = True,
        include_sponsor: bool = True,
    ) -> Tuple[int, int]:
        """Update stored player/sponsor names for a given Discord ID.
        Returns (updated_player_rows, updated_sponsor_rows)."""
        with self._connect() as conn:
            cursor = conn.cursor()
            updated_player = updated_sponsor = 0
            if include_player:
                cursor.execute(
                    "UPDATE roles SET player_name = ? WHERE player_id = ?",
                    (new_name, discord_id),
                )
                updated_player = cursor.rowcount
            if include_sponsor:
                cursor.execute(
                    "UPDATE roles SET sponsor_name = ? WHERE sponsor_id = ?",
                    (new_name, discord_id),
                )
                updated_sponsor = cursor.rowcount
            conn.commit()
        return updated_player, updated_sponsor

    def migrate_account_by_id(self, old_id: int, new_id: int, new_name: str):
        """Re-key all rows from old_id to new_id."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE roles SET player_id = ?, player_name = ? WHERE player_id = ?",
                (new_id, new_name, old_id),
            )
            cursor.execute(
                "UPDATE roles SET sponsor_id = ?, sponsor_name = ? WHERE sponsor_id = ?",
                (new_id, new_name, old_id),
            )
            conn.commit()

    def assign_player_id(self, player_name: str, new_id: int):
        """Set player_id for all rows matching player_name where it is currently unset."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE roles SET player_id = ?
                WHERE LOWER(player_name) = LOWER(?) AND (player_id IS NULL OR player_id = 0)
            """, (new_id, player_name))
            conn.commit()

    def get_players_missing_ids(self) -> List[str]:
        """Return distinct player names with no Discord ID assigned anywhere in the DB."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT player_name FROM roles
                WHERE player_name IS NOT NULL AND (player_id IS NULL OR player_id = 0)
                AND LOWER(player_name) NOT IN (
                    SELECT LOWER(player_name) FROM roles
                    WHERE player_name IS NOT NULL AND player_id IS NOT NULL AND player_id != 0
                )
            """)
            return [row[0] for row in cursor.fetchall()]

    def get_all_account_ids(self) -> List[int]:
        """Return all distinct player_id and sponsor_id values in the database."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT player_id FROM roles WHERE player_id IS NOT NULL
                UNION
                SELECT DISTINCT sponsor_id FROM roles WHERE sponsor_id IS NOT NULL
            """)
            return [row[0] for row in cursor.fetchall() if row[0] is not None]


# ============================================================================
# UI VIEWS
# ============================================================================

class GameSelectView(discord.ui.View):
    """View for selecting a game."""
    def __init__(self, games: List[Tuple[int, str]], db, page: int = 0):
        super().__init__(timeout=300)
        self.games = games
        self.db = db
        self.page = page
        self.max_page = math.ceil(len(games) / 10) - 1

        if self.max_page > 0:
            self.prev_btn = discord.ui.Button(label="◀ Previous", style=discord.ButtonStyle.primary, disabled=True)
            self.prev_btn.callback = self.prev_page
            self.add_item(self.prev_btn)

            self.next_btn = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.primary)
            self.next_btn.callback = self.next_page
            self.add_item(self.next_btn)

    def get_embed(self) -> discord.Embed:
        start_idx = self.page * 10
        end_idx = min(start_idx + 10, len(self.games))
        page_games = self.games[start_idx:end_idx]

        embed = discord.Embed(
            title="📚 Game Library - Select a Game",
            description="Use the input field below to enter the game number you want to view.",
            color=EMBED_COLOR,
        )

        games_text = ""
        for game_num, game_name in page_games:
            winners = self.db.get_winning_teams(game_num)
            winner_str = f" | 🏆 {', '.join(winners)}" if winners else ""
            games_text += f"**{game_num}** | {game_name.replace('-', ' ').title()}{winner_str}\n"

        embed.add_field(name="Available Games", value=games_text, inline=False)

        if self.max_page > 0:
            embed.set_footer(text=f"{EMBED_FOOTER_TEXT} | Page {self.page + 1}/{self.max_page + 1}", icon_url=EMBED_FOOTER_ICON)
        else:
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)

        return embed

    async def prev_page(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        await self.update_view(interaction)

    async def next_page(self, interaction: discord.Interaction):
        self.page = min(self.max_page, self.page + 1)
        await self.update_view(interaction)

    async def update_view(self, interaction: discord.Interaction):
        if self.max_page > 0:
            self.prev_btn.disabled = (self.page == 0)
            self.next_btn.disabled = (self.page == self.max_page)
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="🔢 Enter Game Number", style=discord.ButtonStyle.success, row=1)
    async def open_game_modal(self, interaction: discord.Interaction, button: discord.ui.Button):
        modal = GameNumberModal(self.games, self.db)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="🔍 Search", style=discord.ButtonStyle.primary, row=1)
    async def open_search(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = InteractiveSearchView(self.db)
        embed = discord.Embed(
            title="🔍 Search Library",
            description=(
                "Search by:\n"
                "• Role name (fuzzy)\n"
                "• Game number\n"
                "• Game number + role name\n\n"
                "Examples:\n"
                "`.lib search doctor`\n"
                "`.lib search 12`\n"
                "`.lib search 12 doctor`"
            ),
            color=EMBED_COLOR,
        )
        await interaction.response.edit_message(embed=embed, view=view)


class GameNumberModal(discord.ui.Modal, title="Enter Game Number"):
    """Modal for entering game number."""
    def __init__(self, games: List[Tuple[int, str]], db):
        super().__init__()
        self.games = games
        self.db = db

    game_number = discord.ui.TextInput(
        label="Game Number",
        placeholder="Enter the game number...",
        required=True,
        max_length=5,
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            game_num = int(self.game_number.value)
            game_data = next((g for g in self.games if g[0] == game_num), None)
            if game_data:
                view = TeamSelectView(game_num, game_data[1], self.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                await interaction.response.send_message("❌ Game not found! Please enter a valid game number.", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid number!", ephemeral=True)


class TeamSelectView(discord.ui.View):
    """View for selecting team and browsing roles."""
    def __init__(self, game_number: int, game_name: str, db, selected_team: int = 1):
        super().__init__(timeout=300)
        self.game_number = game_number
        self.game_name = game_name
        self.selected_team = selected_team
        self.db = db

    def get_embed(self) -> discord.Embed:
        roles_basic = self.db.get_roles_by_team(self.game_number, self.selected_team)

        if roles_basic:
            lines = []
            for role_id, role_name, player_name, count_flag in roles_basic:
                role_details = self.db.get_role_details(self.game_number, role_id)
                if role_details and role_details.get("count", 1):
                    is_mvp = bool(role_details.get("mvp"))
                    if role_details["win"]:
                        win_emoji = "🏆⭐" if is_mvp else "🏆"
                    else:
                        win_emoji = "❌⭐" if is_mvp else "❌"
                    emoji_part = f" {win_emoji}"
                else:
                    emoji_part = ""
                player_str = f" - {player_name}{emoji_part}" if player_name else ""
                lines.append(f"**{role_id}** - {role_name}{player_str}\n")
            role_list = "".join(lines)
            description = (
                f"**Team: {TEAMS[self.selected_team]}**\n\n"
                f"**Roles ({len(roles_basic)})**\n\n"
                f"{role_list}"
                f"\nSelect a team from the dropdown or enter a role ID below."
            )
        else:
            description = (
                f"**Team: {TEAMS[self.selected_team]}**\n\n"
                f"*No roles found for this team.*\n\n"
                f"Select a team from the dropdown or enter a role ID below."
            )

        embed = discord.Embed(
            title=f"🎮 {self.game_number}-{self.game_name.replace('-', ' ').title()}",
            description=description,
            color=EMBED_COLOR,
        )

        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
        return embed

    async def rebuild_view(self, interaction: discord.Interaction):
        new_view = TeamSelectView(self.game_number, self.game_name, self.db, self.selected_team)
        await interaction.response.edit_message(embed=new_view.get_embed(), view=new_view)

    @discord.ui.select(
        placeholder="Select a team...",
        options=[
            discord.SelectOption(label="Village", value="1", emoji="🏘️"),
            discord.SelectOption(label="Evil", value="2", emoji="😈"),
            discord.SelectOption(label="Random Killer", value="3", emoji="🔪"),
            discord.SelectOption(label="Neutral", value="4", emoji="⚖️"),
            discord.SelectOption(label="Bonus/Extra", value="5", emoji="⭐"),
        ],
        row=0,
    )
    async def team_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.selected_team = int(select.values[0])
        new_view = TeamSelectView(self.game_number, self.game_name, self.db, self.selected_team)
        await interaction.response.edit_message(embed=new_view.get_embed(), view=new_view)

    @discord.ui.button(label="🔢 Enter Role ID", style=discord.ButtonStyle.primary, row=2)
    async def enter_role_id(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RoleIDModal(self.game_number, self.game_name, self.db))

    @discord.ui.button(label="👥 Show Players", style=discord.ButtonStyle.success, row=2)
    async def show_players(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = GamePlayersView(self.game_number, self.game_name, self.db, self.selected_team)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)

    @discord.ui.button(label="↩️ Back to Games", style=discord.ButtonStyle.secondary, row=2)
    async def back_to_games(self, interaction: discord.Interaction, button: discord.ui.Button):
        games = self.db.get_all_games()
        view = GameSelectView(games, self.db)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class GamePlayersView(discord.ui.View):
    """View for displaying game players."""
    def __init__(self, game_number: int, game_name: str, db, previous_team: int = 1, selected_filter: str = "all"):
        super().__init__(timeout=300)
        self.game_number = game_number
        self.game_name = game_name
        self.db = db
        self.previous_team = previous_team
        self.selected_filter = selected_filter
        self.page = 0
        self.page_size = 10
        self._rebuild_lists()

    def _rebuild_lists(self):
        winners, losers = [], []
        for player_name, sponsor_name, team, win in self.db.get_game_players(self.game_number):
            team_name = TEAMS.get(team, "Unknown")
            base = player_name or "Unknown"
            if sponsor_name:
                base = f"{base} + {sponsor_name}"
            display = f"{base} - {team_name}"
            (winners if win == 1 else losers).append(display)
        self._winners = winners
        self._losers = losers

    def get_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"👥 {self.game_name.replace('-', ' ').title()} - Players",
            color=EMBED_COLOR,
        )

        if self.selected_filter == "all":
            start = self.page * self.page_size
            end = start + self.page_size
            winners_lines = [f"{w}\n" for w in self._winners[start:end]] or ["*No winners*"]
            losers_lines = [f"{l}\n" for l in self._losers[start:end]] or ["*No losers*"]
            add_fields_paginated(embed, "🏆 Winners", winners_lines)
            add_fields_paginated(embed, "❌ Losers", losers_lines)
        else:
            team_id = int(self.selected_filter)
            team_name = TEAMS.get(team_id, "Unknown")
            team_lines = []
            for player_name, sponsor_name, team, win in self.db.get_game_players(self.game_number):
                if team == team_id:
                    win_emoji = "🏆" if win == 1 else "❌"
                    base = player_name or "Unknown"
                    if sponsor_name:
                        base = f"{base} + {sponsor_name}"
                    team_lines.append(f"{win_emoji} {base}\n")
            add_fields_paginated(embed, f"{team_name} Team", team_lines or ["*No players on this team*"])

        if self.selected_filter == "all":
            max_items = max(len(self._winners), len(self._losers))
            max_page = max(0, (max_items - 1) // self.page_size)
            footer_extra = f" | Page {self.page + 1}/{max_page + 1}" if max_items > self.page_size else ""
        else:
            footer_extra = ""
        embed.set_footer(text=f"{EMBED_FOOTER_TEXT}{footer_extra}", icon_url=EMBED_FOOTER_ICON)
        return embed

    @discord.ui.select(
        placeholder="Filter by...",
        options=[
            discord.SelectOption(label="All Players (Winners/Losers)", value="all", emoji="👥"),
            discord.SelectOption(label="Village Team", value="1", emoji="🏘️"),
            discord.SelectOption(label="Evil Team", value="2", emoji="😈"),
            discord.SelectOption(label="Random Killer Team", value="3", emoji="🔪"),
            discord.SelectOption(label="Neutral Team", value="4", emoji="⚖️"),
            discord.SelectOption(label="Bonus/Extra Team", value="5", emoji="⭐"),
        ],
        row=0,
    )
    async def filter_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.selected_filter = select.values[0]
        self.page = 0
        if self.selected_filter == "all":
            self._rebuild_lists()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="◀ Prev Page", style=discord.ButtonStyle.secondary, row=1)
    async def prev_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.selected_filter != "all":
            await interaction.response.send_message("Pagination is only available when viewing all players.", ephemeral=True)
            return
        if self.page > 0:
            self.page -= 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Next Page ▶", style=discord.ButtonStyle.secondary, row=1)
    async def next_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.selected_filter != "all":
            await interaction.response.send_message("Pagination is only available when viewing all players.", ephemeral=True)
            return
        max_items = max(len(self._winners), len(self._losers))
        max_page = max(0, (max_items - 1) // self.page_size)
        if self.page < max_page:
            self.page += 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="↩️ Back to Roles", style=discord.ButtonStyle.secondary, row=1)
    async def back_to_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = TeamSelectView(self.game_number, self.game_name, self.db, selected_team=self.previous_team)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class RoleIDModal(discord.ui.Modal, title="Enter Role ID"):
    """Modal for entering role ID."""
    def __init__(self, game_number: int, game_name: str, db):
        super().__init__()
        self.game_number = game_number
        self.game_name = game_name
        self.db = db

    role_id = discord.ui.TextInput(label="Role ID", placeholder="Enter the role ID...", required=True, max_length=5)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            role_id = int(self.role_id.value)
            role_data = self.db.get_role_details(self.game_number, role_id)
            if role_data:
                roles = self.db.get_roles_by_team(self.game_number, role_data["team"])
                index = next(i for i, r in enumerate(roles) if r[0] == role_id)
                view = RoleDescriptionView(self.game_number, self.game_name, roles, index, self.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                await interaction.response.send_message("❌ Role not found! Please enter a valid role ID.", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid number!", ephemeral=True)


class RoleDescriptionView(discord.ui.View):
    """View for displaying role descriptions."""
    def __init__(self, game_number: int, game_name: str, roles: list, current_index: int, db):
        super().__init__(timeout=300)
        self.game_number = game_number
        self.game_name = game_name
        self.roles = roles
        self.current_index = current_index
        self.db = db
        self.current_desc = 1
        self._update_available_descs()

    def _update_available_descs(self):
        role_data = self.get_role_data()
        self.available_descs = [
            i for i in range(1, 5)
            if role_data.get(f"description{i}") and str(role_data[f"description{i}"]).strip()
        ]
        if not self.available_descs:
            self.available_descs = [1]
        if self.current_desc not in self.available_descs:
            self.current_desc = self.available_descs[0]

    def get_role_data(self):
        role_id = self.roles[self.current_index][0]
        return self.db.get_role_details(self.game_number, role_id)

    def get_embed(self) -> discord.Embed:
        role = self.get_role_data()
        description = role.get(f"description{self.current_desc}") or "*No description available.*"
        if not str(description).strip():
            description = "*No description available.*"

        embed = discord.Embed(title=f"📜 {role['role_name']}", description=description, color=EMBED_COLOR)

        info_text = f"**Game:** {self.game_number}-{self.game_name.replace('-', ' ').title()}\n"
        info_text += f"**Role ID:** {role['role_id']}\n"
        info_text += f"**Team:** {TEAMS[role['team']]}\n"
        if role.get("player_name"):
            info_text += f"**Player:** {role['player_name']}\n"
        if role.get("sponsor_name"):
            info_text += f"**Sponsor:** {role['sponsor_name']}\n"
        info_text += f"**Result:** {'✅ Winner' if role['win'] else '❌ Loss'}\n"
        info_text += f"**MVP:** {'⭐ Yes' if role.get('mvp') else '—'}"

        embed.add_field(name="Role Information", value=info_text, inline=False)

        max_desc = max(self.available_descs)
        embed.set_footer(
            text=f"{EMBED_FOOTER_TEXT} | Description {self.current_desc}/{max_desc} | Role {self.current_index + 1}/{len(self.roles)}",
            icon_url=EMBED_FOOTER_ICON,
        )
        return embed

    @discord.ui.button(label="◀ Desc", style=discord.ButtonStyle.primary, row=0)
    async def prev_desc(self, interaction: discord.Interaction, button: discord.ui.Button):
        idx = self.available_descs.index(self.current_desc)
        if idx > 0:
            self.current_desc = self.available_descs[idx - 1]
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Desc ▶", style=discord.ButtonStyle.primary, row=0)
    async def next_desc(self, interaction: discord.Interaction, button: discord.ui.Button):
        idx = self.available_descs.index(self.current_desc)
        if idx < len(self.available_descs) - 1:
            self.current_desc = self.available_descs[idx + 1]
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="◀◀ Role", style=discord.ButtonStyle.secondary, row=1)
    async def prev_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_index > 0:
            self.current_index -= 1
            self._update_available_descs()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Role ▶▶", style=discord.ButtonStyle.secondary, row=1)
    async def next_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_index < len(self.roles) - 1:
            self.current_index += 1
            self._update_available_descs()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="↩️ Back to Roles", style=discord.ButtonStyle.secondary, row=2)
    async def back_to_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        current_role = self.get_role_data()
        view = TeamSelectView(self.game_number, self.game_name, self.db, selected_team=current_role["team"])
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class LeaderboardView(discord.ui.View):
    """Leaderboard view."""
    def __init__(self, stats, min_games: int = 10, sort_mode: str = "winrate", page: int = 0):
        super().__init__(timeout=300)
        self.raw_stats = stats
        self.min_games = min_games
        self.sort_mode = sort_mode
        self.page = page
        self.page_size = 10

    def get_sorted_players(self) -> List[dict]:
        # Use min_games=2 if sorting by streaks as requested, otherwise use set min_games
        min_g = 2 if self.sort_mode in ["win_streak", "loss_streak"] else self.min_games
        players = [p for p in self.raw_stats if p["games"] >= min_g]
        key_map = {
            "games":       lambda p: (-p["games"], -p["wins"], -p["winrate"]),
            "winrate":     lambda p: (-p["winrate"], -p["wins"], -p["games"]),
            "win_streak":  lambda p: (-p.get("ws_max", 0), -p.get("ws_freq", 0), -p["winrate"]),
            "loss_streak": lambda p: (-p.get("ls_max", 0), -p.get("ls_freq", 0), p["winrate"]),
            "village_wr":  lambda p: (-p.get("village_wr", 0), -p.get("village_wins", 0), -p.get("village_games", 0)),
            "evil_wr":     lambda p: (-p.get("evil_wr", 0), -p.get("evil_wins", 0), -p.get("evil_games", 0)),
            "rk_wr":       lambda p: (-p.get("rk_wr", 0), -p.get("rk_wins", 0), -p.get("rk_games", 0)),
            "neutral_wr":  lambda p: (-p.get("neutral_wr", 0), -p.get("neutral_wins", 0), -p.get("neutral_games", 0)),
            "solo_wins":   lambda p: (-p.get("solo_wins", 0), -p["wins"], -p["games"]),
            "name":        lambda p: p["player_name"].lower(),
            # MVP sort modes
            "mvp_total":   lambda p: (-p.get("total_mvps", 0), -p["wins"], -p["games"]),
            "mvp_pct":     lambda p: (-((p.get("total_mvps", 0) / p["games"] * 100) if p["games"] else 0.0), -p.get("total_mvps", 0), -p["games"]),
            "mvp_village": lambda p: (-p.get("village_mvps", 0), -p.get("village_wins", 0), -p.get("village_games", 0)),
            "mvp_evil":    lambda p: (-p.get("evil_mvps", 0), -p.get("evil_wins", 0), -p.get("evil_games", 0)),
            "mvp_rk":      lambda p: (-p.get("rk_mvps", 0), -p.get("rk_wins", 0), -p.get("rk_games", 0)),
            "mvp_neutral": lambda p: (-p.get("neutral_mvps", 0), -p.get("neutral_wins", 0), -p.get("neutral_games", 0)),
            # Win-count sort modes
            "village_wins": lambda p: (-p.get("village_wins", 0), -p.get("village_wr", 0), -p.get("village_games", 0)),
            "evil_wins":    lambda p: (-p.get("evil_wins", 0), -p.get("evil_wr", 0), -p.get("evil_games", 0)),
            "other_wins":   lambda p: (-(p.get("rk_wins", 0) + p.get("neutral_wins", 0)), -p["wins"], -p["games"]),
        }
        key = key_map.get(self.sort_mode, key_map["winrate"])
        players.sort(key=key)
        return players

    def get_embed(self) -> discord.Embed:
        players = self.get_sorted_players()
        total = len(players)

        embed = discord.Embed(title=f"🏆 Leaderboard — {self.min_games}+ Games", color=EMBED_COLOR)

        if total == 0:
            embed.description = "No players match this filter."
            return embed

        max_page = max(0, (total - 1) // self.page_size)
        self.page = min(self.page, max_page)

        start = self.page * self.page_size
        page_players = players[start:start + self.page_size]

        sort_labels = {
            "winrate": "Winrate", "name": "Alphabetical", "games": "Games Played",
            "win_streak": "Win Streak", "loss_streak": "Loss Streak",
            "village_wr": "Village Winrate", "evil_wr": "Evil Winrate",
            "rk_wr": "RK Winrate", "neutral_wr": "Neutral Winrate", "solo_wins": "Solo Wins",
            "mvp_total": "Total MVPs", "mvp_village": "Village MVPs",
            "mvp_evil": "Evil MVPs", "mvp_rk": "RK MVPs", "mvp_neutral": "Neutral MVPs",
            "mvp_pct": "MVP %",
            "village_wins": "Village Wins", "evil_wins": "Evil Wins", "other_wins": "RK+Neutral Wins",
        }

        desc_lines = []
        for idx, p in enumerate(page_players, start=start + 1):
            line = f"**#{idx} — {p['player_name']}**\n"
            line += f"Games: {p['games']} | Wins: {p['wins']} | WR: {p['winrate']:.1f}%\n"
            if self.sort_mode == "village_wr":
                line += f"Village WR: {p.get('village_wr', 0):.1f}% ({p.get('village_wins', 0)}W / {p.get('village_games', 0)}G)\n"
            elif self.sort_mode == "evil_wr":
                line += f"Evil WR: {p.get('evil_wr', 0):.1f}% ({p.get('evil_wins', 0)}W / {p.get('evil_games', 0)}G)\n"
            elif self.sort_mode == "rk_wr":
                line += f"RK WR: {p.get('rk_wr', 0):.1f}% ({p.get('rk_wins', 0)}W / {p.get('rk_games', 0)}G)\n"
            elif self.sort_mode == "neutral_wr":
                line += f"Neutral WR: {p.get('neutral_wr', 0):.1f}% ({p.get('neutral_wins', 0)}W / {p.get('neutral_games', 0)}G)\n"
            elif self.sort_mode == "win_streak":
                line += f"Longest WS: {p.get('ws_max', 0)} ({p.get('ws_freq', 0)}x)\n"
            elif self.sort_mode == "loss_streak":
                line += f"Longest LS: {p.get('ls_max', 0)} ({p.get('ls_freq', 0)}x)\n"
            elif self.sort_mode == "solo_wins":
                line += f"Solo Wins: {p.get('solo_wins', 0)}\n"
            elif self.sort_mode == "mvp_total":
                line += f"⭐ Total MVPs: {p.get('total_mvps', 0)}\n"
            elif self.sort_mode == "mvp_pct":
                mvps = p.get("total_mvps", 0)
                rate = (mvps / p["games"] * 100) if p["games"] else 0.0
                line += f"⭐ MVP Rate: {rate:.1f}% ({mvps} MVPs / {p['games']}G)\n"
            elif self.sort_mode == "mvp_village":
                line += f"⭐ Village MVPs: {p.get('village_mvps', 0)} (Village: {p.get('village_wins', 0)}W / {p.get('village_games', 0)}G)\n"
            elif self.sort_mode == "mvp_evil":
                line += f"⭐ Evil MVPs: {p.get('evil_mvps', 0)} (Evil: {p.get('evil_wins', 0)}W / {p.get('evil_games', 0)}G)\n"
            elif self.sort_mode == "mvp_rk":
                line += f"⭐ RK MVPs: {p.get('rk_mvps', 0)} (RK: {p.get('rk_wins', 0)}W / {p.get('rk_games', 0)}G)\n"
            elif self.sort_mode == "mvp_neutral":
                line += f"⭐ Neutral MVPs: {p.get('neutral_mvps', 0)} (Neutral: {p.get('neutral_wins', 0)}W / {p.get('neutral_games', 0)}G)\n"
            elif self.sort_mode == "village_wins":
                line += f"Village Wins: {p.get('village_wins', 0)} / {p.get('village_games', 0)}G ({p.get('village_wr', 0):.1f}%)\n"
            elif self.sort_mode == "evil_wins":
                line += f"Evil Wins: {p.get('evil_wins', 0)} / {p.get('evil_games', 0)}G ({p.get('evil_wr', 0):.1f}%)\n"
            elif self.sort_mode == "other_wins":
                other_w = p.get("rk_wins", 0) + p.get("neutral_wins", 0)
                other_g = p.get("rk_games", 0) + p.get("neutral_games", 0)
                line += f"RK+Neutral Wins: {other_w} / {other_g}G\n"
            desc_lines.append(line)

        embed.description = "\n".join(desc_lines)
        min_g = 2 if self.sort_mode in ["win_streak", "loss_streak"] else self.min_games
        embed.set_footer(
            text=f"{EMBED_FOOTER_TEXT} | {min_g}+ games | Sorted by {sort_labels.get(self.sort_mode, 'Winrate')} | Page {self.page + 1}/{max_page + 1}",
            icon_url=EMBED_FOOTER_ICON,
        )
        return embed

    @discord.ui.select(
        placeholder="Sort by...",
        options=[
            discord.SelectOption(label="Winrate", value="winrate"),
            discord.SelectOption(label="Alphabetical (A–Z)", value="name"),
            discord.SelectOption(label="Games Played", value="games"),
            discord.SelectOption(label="Win Streak", value="win_streak"),
            discord.SelectOption(label="Loss Streak", value="loss_streak"),
            discord.SelectOption(label="Village Winrate", value="village_wr"),
            discord.SelectOption(label="Evil Winrate", value="evil_wr"),
            discord.SelectOption(label="RK Winrate", value="rk_wr"),
            discord.SelectOption(label="Neutral Winrate", value="neutral_wr"),
            discord.SelectOption(label="Solo Wins", value="solo_wins"),
            discord.SelectOption(label="⭐ Total MVPs", value="mvp_total"),
            discord.SelectOption(label="⭐ MVP % (MVPs / Games)", value="mvp_pct"),
            discord.SelectOption(label="⭐ Village MVPs", value="mvp_village"),
            discord.SelectOption(label="⭐ Evil MVPs", value="mvp_evil"),
            discord.SelectOption(label="⭐ RK MVPs", value="mvp_rk"),
            discord.SelectOption(label="⭐ Neutral MVPs", value="mvp_neutral"),
            discord.SelectOption(label="Village Wins (count)", value="village_wins"),
            discord.SelectOption(label="Evil Wins (count)", value="evil_wins"),
            discord.SelectOption(label="RK + Neutral Wins", value="other_wins"),
        ],
        row=0,
    )
    async def sort_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.sort_mode = select.values[0]
        self.page = 0
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="🔢 Set Min Games", style=discord.ButtonStyle.primary, row=1)
    async def set_min_games(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MinGamesModal(self))

    @discord.ui.button(label="◀ Prev Page", style=discord.ButtonStyle.secondary, row=2)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Next Page ▶", style=discord.ButtonStyle.secondary, row=2)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        max_page = max(0, (len(self.get_sorted_players()) - 1) // self.page_size)
        if self.page < max_page:
            self.page += 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)


class GameHistoryView(discord.ui.View):
    def __init__(self, history, player_name, db=None, page=0):
        super().__init__(timeout=300)
        self.history = history
        self.player_name = player_name
        self.db = db
        self.page = page
        self.page_size = 10
        self._build_role_select()

    def _current_items(self):
        start = self.page * self.page_size
        return self.history[start:start + self.page_size]

    def _build_role_select(self):
        for item in list(self.children):
            if isinstance(item, discord.ui.Select):
                self.remove_item(item)

        items = self._current_items()
        if not items or self.db is None:
            return

        options = []
        for i, h in enumerate(items):
            relation_tag = " (Sponsor)" if h.get("relation") == "sponsor" else ""
            label = f"#{h['game_number']} · {h['role_name']}{relation_tag}"[:100]
            description = (
                f"{TEAMS.get(h['team'], 'Unknown')} · {h['result']}"
            )[:100]
            options.append(discord.SelectOption(label=label, description=description, value=str(i)))

        select = discord.ui.Select(
            placeholder="📖 View a role's description...",
            options=options,
            row=0,
        )
        select.callback = self._on_role_select
        self.add_item(select)

    async def _on_role_select(self, interaction: discord.Interaction):
        idx = int(interaction.data["values"][0])
        items = self._current_items()
        if idx >= len(items):
            await interaction.response.send_message("❌ Invalid selection.", ephemeral=True)
            return

        h = items[idx]
        role_data = self.db.get_role_details(h["game_number"], h["role_id"])
        if not role_data:
            await interaction.response.send_message("❌ Role not found.", ephemeral=True)
            return

        roles = [(h["role_id"],)]
        view = RoleDescriptionView(h["game_number"], h["game_name"], roles, 0, self.db)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)

    def get_embed(self):
        total_pages = max(1, (len(self.history) - 1) // self.page_size + 1)
        items = self._current_items()

        embed = discord.Embed(title=f"📜 Game History — {self.player_name}", color=EMBED_COLOR)

        if not items:
            embed.description = "*No games found.*"
            return embed

        desc = ""
        for h in items:
            mvp_line = "• **MVP:** ⭐ Yes\n" if h.get("mvp") else ""
            relation_line = " *(as Sponsor)*" if h.get("relation") == "sponsor" else ""
            desc += (
                f"**Game {h['game_number']} — {h['game_name'].replace('-', ' ').title()}**\n"
                f"• Role: {h['role_name']} (ID: {h['role_id']}){relation_line}\n"
                f"• Team: {TEAMS.get(h['team'], 'Unknown')}\n"
                f"• Result: {h['result']}\n"
                f"{mvp_line}\n"
            )

        embed.description = desc
        embed.set_footer(text=f"Page {self.page + 1}/{total_pages}")
        return embed

    async def update(self, interaction):
        self._build_role_select()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=1)
    async def prev_page(self, interaction, button):
        if self.page > 0:
            self.page -= 1
        await self.update(interaction)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction, button):
        max_page = (len(self.history) - 1) // self.page_size
        if self.page < max_page:
            self.page += 1
        await self.update(interaction)


class MinGamesModal(discord.ui.Modal, title="Set Minimum Games"):
    """Modal for minimum games filter."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view
        self.min_games_input = discord.ui.TextInput(
            label="Minimum Games",
            placeholder="Enter minimum number of games (e.g., 10)...",
            required=True,
            max_length=3,
            default=str(parent_view.min_games),
        )
        self.add_item(self.min_games_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            value = int(self.min_games_input.value)
            if not 0 <= value <= 1000:
                await interaction.response.send_message("❌ Minimum games must be between 0 and 1000!", ephemeral=True)
                return
            self.parent_view.min_games = value
            self.parent_view.page = 0
            await interaction.response.edit_message(embed=self.parent_view.get_embed(), view=self.parent_view)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid number!", ephemeral=True)


class InteractiveSearchView(discord.ui.View):
    """Interactive search view."""
    def __init__(self, db):
        super().__init__(timeout=300)
        self.db = db
        self.selected_team = None

    @discord.ui.select(
        placeholder="Select a team (optional)...",
        options=[
            discord.SelectOption(label="Village", value="1", emoji="🏘️"),
            discord.SelectOption(label="Evil", value="2", emoji="😈"),
            discord.SelectOption(label="Random Killer", value="3", emoji="🔪"),
            discord.SelectOption(label="Neutral", value="4", emoji="⚖️"),
            discord.SelectOption(label="Bonus/Extra", value="5", emoji="⭐"),
        ],
        row=0,
    )
    async def team_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.selected_team = int(select.values[0])
        await interaction.response.send_message(
            f"✅ Selected team: {TEAMS[self.selected_team]}\nNow enter a game number or role name using the buttons below.",
            ephemeral=True,
        )

    @discord.ui.button(label="🔢 Enter Game Number", style=discord.ButtonStyle.primary, row=1)
    async def enter_game(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchGameModal(self))

    @discord.ui.button(label="📝 Enter Role Name", style=discord.ButtonStyle.primary, row=1)
    async def enter_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchRoleModal(self))

    @discord.ui.button(label="👤 Enter Player Name", style=discord.ButtonStyle.primary, row=2)
    async def enter_player_name(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchPlayerNameModal(self))

    @discord.ui.button(label="🆔 Enter Player ID", style=discord.ButtonStyle.primary, row=2)
    async def enter_player_id(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchPlayerIDModal(self))

    @discord.ui.button(label="💼 Enter Sponsor Name", style=discord.ButtonStyle.primary, row=3)
    async def enter_sponsor_name(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchSponsorNameModal(self))

    @discord.ui.button(label="🔖 Enter Sponsor ID", style=discord.ButtonStyle.primary, row=3)
    async def enter_sponsor_id(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchSponsorIDModal(self))


class SearchGameModal(discord.ui.Modal, title="Enter Game Number"):
    """Modal for searching by game."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    game_num = discord.ui.TextInput(label="Game Number", placeholder="Enter game number...", required=True, max_length=5)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            game_number = int(self.game_num.value)
            games = self.parent_view.db.get_all_games()
            game_data = next((g for g in games if g[0] == game_number), None)
            if game_data:
                selected_team = self.parent_view.selected_team or 1
                view = TeamSelectView(game_number, game_data[1], self.parent_view.db, selected_team=selected_team)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                await interaction.response.send_message("❌ Game not found!", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid number!", ephemeral=True)


class SearchRoleModal(discord.ui.Modal, title="Enter Role Name"):
    """Modal for searching by role name (fuzzy)."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    role_name = discord.ui.TextInput(
        label="Role Name (partial or typo OK)",
        placeholder="e.g. doctor, doc, vig, kill...",
        required=True,
        max_length=100,
    )

    async def on_submit(self, interaction: discord.Interaction):
        query = self.role_name.value.strip()
        all_roles = self.parent_view.db.search_roles_fuzzy(query)

        def score(name):
            return SequenceMatcher(None, query.lower(), (name or "").lower()).ratio()

        all_roles.sort(
            key=lambda r: max(score(r["role_name"]), score(r["player_name"] or ""), score(r["sponsor_name"] or "")),
            reverse=True,
        )

        if self.parent_view.selected_team:
            all_roles = [r for r in all_roles if r["team"] == self.parent_view.selected_team]

        if not all_roles:
            await interaction.response.send_message(f"❌ No roles matching '{query}' found.", ephemeral=True)
            return

        if len(all_roles) == 1:
            role = all_roles[0]
            roles = self.parent_view.db.get_roles_by_team(role["game_number"], role["team"])
            index = next(i for i, r in enumerate(roles) if r[0] == role["role_id"])
            view = RoleDescriptionView(role["game_number"], role["game_name"], roles, index, self.parent_view.db)
            await interaction.response.edit_message(embed=view.get_embed(), view=view)
            return

        view = RoleSelectionView(all_roles, self.parent_view.db)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class SearchPlayerNameModal(discord.ui.Modal, title="Enter Player Name"):
    """Modal for searching by player name."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    player_name = discord.ui.TextInput(label="Player Name", placeholder="Enter player name...", required=True, max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        all_roles = self.parent_view.db.search_roles_by_player_name(self.player_name.value)
        filtered_roles = [r for r in all_roles if r["team"] == self.parent_view.selected_team] if self.parent_view.selected_team else all_roles

        if not filtered_roles:
            await interaction.response.send_message(f"❌ No roles found for player '{self.player_name.value}'!", ephemeral=True)
            return

        if len(filtered_roles) == 1:
            role = filtered_roles[0]
            roles = self.parent_view.db.get_roles_by_team(role["game_number"], role["team"])
            index = next(i for i, r in enumerate(roles) if r[0] == role["role_id"])
            view = RoleDescriptionView(role["game_number"], role["game_name"], roles, index, self.parent_view.db)
            await interaction.response.edit_message(embed=view.get_embed(), view=view)
        else:
            view = RoleSelectionView(filtered_roles, self.parent_view.db)
            await interaction.response.edit_message(embed=view.get_embed(), view=view)


class SearchPlayerIDModal(discord.ui.Modal, title="Enter Player ID"):
    """Modal for searching by player ID."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    player_id = discord.ui.TextInput(label="Player ID", placeholder="Enter player ID...", required=True, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            pid = int(self.player_id.value)
            all_roles = self.parent_view.db.search_roles_by_player_id(pid)
            filtered_roles = [r for r in all_roles if r["team"] == self.parent_view.selected_team] if self.parent_view.selected_team else all_roles

            if not filtered_roles:
                await interaction.response.send_message(f"❌ No roles found for player ID '{pid}'!", ephemeral=True)
                return

            if len(filtered_roles) == 1:
                role = filtered_roles[0]
                roles = self.parent_view.db.get_roles_by_team(role["game_number"], role["team"])
                index = next(i for i, r in enumerate(roles) if r[0] == role["role_id"])
                view = RoleDescriptionView(role["game_number"], role["game_name"], roles, index, self.parent_view.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                view = RoleSelectionView(filtered_roles, self.parent_view.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid player ID!", ephemeral=True)


class SearchSponsorNameModal(discord.ui.Modal, title="Enter Sponsor Name"):
    """Modal for searching by sponsor name."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    sponsor_name = discord.ui.TextInput(label="Sponsor Name", placeholder="Enter sponsor name...", required=True, max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        all_roles = self.parent_view.db.search_roles_by_sponsor_name(self.sponsor_name.value)
        filtered_roles = [r for r in all_roles if r["team"] == self.parent_view.selected_team] if self.parent_view.selected_team else all_roles

        if not filtered_roles:
            await interaction.response.send_message(f"❌ No roles found for sponsor '{self.sponsor_name.value}'!", ephemeral=True)
            return

        if len(filtered_roles) == 1:
            role = filtered_roles[0]
            roles = self.parent_view.db.get_roles_by_team(role["game_number"], role["team"])
            index = next(i for i, r in enumerate(roles) if r[0] == role["role_id"])
            view = RoleDescriptionView(role["game_number"], role["game_name"], roles, index, self.parent_view.db)
            await interaction.response.edit_message(embed=view.get_embed(), view=view)
        else:
            view = RoleSelectionView(filtered_roles, self.parent_view.db)
            await interaction.response.edit_message(embed=view.get_embed(), view=view)


class SearchSponsorIDModal(discord.ui.Modal, title="Enter Sponsor ID"):
    """Modal for searching by sponsor ID."""
    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view

    sponsor_id = discord.ui.TextInput(label="Sponsor ID", placeholder="Enter sponsor ID...", required=True, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            sid = int(self.sponsor_id.value)
            all_roles = self.parent_view.db.search_roles_by_sponsor_id(sid)
            filtered_roles = [r for r in all_roles if r["team"] == self.parent_view.selected_team] if self.parent_view.selected_team else all_roles

            if not filtered_roles:
                await interaction.response.send_message(f"❌ No roles found for sponsor ID '{sid}'!", ephemeral=True)
                return

            if len(filtered_roles) == 1:
                role = filtered_roles[0]
                roles = self.parent_view.db.get_roles_by_team(role["game_number"], role["team"])
                index = next(i for i, r in enumerate(roles) if r[0] == role["role_id"])
                view = RoleDescriptionView(role["game_number"], role["game_name"], roles, index, self.parent_view.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                view = RoleSelectionView(filtered_roles, self.parent_view.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid sponsor ID!", ephemeral=True)


class RoleSelectionView(discord.ui.View):
    """View for selecting from multiple roles."""
    def __init__(self, roles: List[dict], db, page: int = 0):
        super().__init__(timeout=300)
        self.roles = roles
        self.db = db
        self.page = page
        self.page_size = 10
        self.max_page = math.ceil(len(roles) / self.page_size) - 1

        if self.max_page > 0:
            self.prev_btn = discord.ui.Button(label="◀ Previous", style=discord.ButtonStyle.primary, disabled=True)
            self.prev_btn.callback = self.prev_page
            self.add_item(self.prev_btn)

            self.next_btn = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.primary)
            self.next_btn.callback = self.next_page
            self.add_item(self.next_btn)

    def get_embed(self) -> discord.Embed:
        start_idx = self.page * self.page_size
        end_idx = min(start_idx + self.page_size, len(self.roles))
        page_roles = self.roles[start_idx:end_idx]

        embed = discord.Embed(
            title="🔍 Search Results - Multiple Roles Found",
            description="Select a role by entering its number below.",
            color=EMBED_COLOR,
        )

        lines = []
        for idx, role in enumerate(page_roles, start=start_idx + 1):
            game_label = f"{role['game_number']}-{role['game_name'].replace('-', ' ').title()}"
            player = role.get("player_name") or "Unknown"
            lines.append(f"**{idx}. |** {game_label} **|** {TEAMS[role['team']]} - {role['role_name']} - {player}\n")

        add_fields_paginated(embed, "Roles", lines)

        if self.max_page > 0:
            embed.set_footer(text=f"{EMBED_FOOTER_TEXT} | Page {self.page + 1}/{self.max_page + 1}", icon_url=EMBED_FOOTER_ICON)
        else:
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)

        return embed

    async def prev_page(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        await self.update_view(interaction)

    async def next_page(self, interaction: discord.Interaction):
        self.page = min(self.max_page, self.page + 1)
        await self.update_view(interaction)

    async def update_view(self, interaction: discord.Interaction):
        if self.max_page > 0:
            self.prev_btn.disabled = (self.page == 0)
            self.next_btn.disabled = (self.page == self.max_page)
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="🔢 Enter Selection Number", style=discord.ButtonStyle.success, row=2)
    async def select_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RoleSelectionModal(self.roles, self.db))


class RoleSelectionModal(discord.ui.Modal, title="Select Role"):
    """Modal for selecting role from list."""
    def __init__(self, roles: List[dict], db):
        super().__init__()
        self.roles = roles
        self.db = db

    selection = discord.ui.TextInput(
        label="Selection Number",
        placeholder="Enter the number of the role...",
        required=True,
        max_length=5,
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            idx = int(self.selection.value) - 1
            if 0 <= idx < len(self.roles):
                role = self.roles[idx]
                team_roles = self.db.get_roles_by_team(role["game_number"], role["team"])
                role_index = next(i for i, r in enumerate(team_roles) if r[0] == role["role_id"])
                view = RoleDescriptionView(role["game_number"], role["game_name"], team_roles, role_index, self.db)
                await interaction.response.edit_message(embed=view.get_embed(), view=view)
            else:
                await interaction.response.send_message("❌ Invalid selection number!", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Please enter a valid number!", ephemeral=True)


class StatsView(discord.ui.View):
    """View with leaderboard and game history buttons."""
    def __init__(self, db, target_member):
        super().__init__(timeout=300)
        self.db = db
        self.target = target_member

    @discord.ui.button(label="🏆 View Leaderboard", style=discord.ButtonStyle.primary)
    async def show_leaderboard(self, interaction: discord.Interaction, button: discord.ui.Button):
        stats = self.db.get_all_players_stats()
        if not stats:
            await interaction.response.send_message("❌ No player data found.", ephemeral=True)
            return
        view = LeaderboardView(stats)
        await interaction.response.send_message(embed=view.get_embed(), view=view)

    @discord.ui.button(label="📜 View Game History", style=discord.ButtonStyle.secondary)
    async def show_history(self, interaction: discord.Interaction, button: discord.ui.Button):
        history = self.db.get_player_game_history(self.target.id)
        if not history:
            await interaction.response.send_message("📜 No recorded game history.", ephemeral=True)
            return
        view = GameHistoryView(history, self.target.display_name, db=self.db)
        await interaction.response.send_message(embed=view.get_embed(), view=view)


class OverseerSearchSelectView(discord.ui.View):
    """View for selecting from overseer search results (list of games)."""
    def __init__(self, games: List[Tuple[int, str]], db, page: int = 0):
        super().__init__(timeout=300)
        self.games = games
        self.db = db
        self.page = page
        self.max_page = math.ceil(len(games) / 10) - 1

        if self.max_page > 0:
            self.prev_btn = discord.ui.Button(label="◀ Previous", style=discord.ButtonStyle.primary, disabled=True)
            self.prev_btn.callback = self.prev_page
            self.add_item(self.prev_btn)

            self.next_btn = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.primary)
            self.next_btn.callback = self.next_page
            self.add_item(self.next_btn)

    def get_embed(self) -> discord.Embed:
        start_idx = self.page * 10
        end_idx = min(start_idx + 10, len(self.games))
        page_games = self.games[start_idx:end_idx]

        embed = discord.Embed(
            title="🔍 Overseer Search Results",
            description=f"Found **{len(self.games)}** game(s). Select one to view.",
            color=EMBED_COLOR,
        )

        games_text = ""
        for game_num, game_name in page_games:
            winners = self.db.get_winning_teams(game_num)
            winner_str = f" | 🏆 {', '.join(winners)}" if winners else ""
            games_text += f"**{game_num}** | {game_name.replace('-', ' ').title()}{winner_str}\n"

        embed.add_field(name="Games Overseered", value=games_text, inline=False)

        if self.max_page > 0:
            embed.set_footer(text=f"{EMBED_FOOTER_TEXT} | Page {self.page + 1}/{self.max_page + 1}", icon_url=EMBED_FOOTER_ICON)
        else:
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)

        return embed

    async def prev_page(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        await self._update(interaction)

    async def next_page(self, interaction: discord.Interaction):
        self.page = min(self.max_page, self.page + 1)
        await self._update(interaction)

    async def _update(self, interaction: discord.Interaction):
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.max_page
        await interaction.response.edit_message(embed=self.get_embed(), view=self)


class InteractiveOverseerSearchView(discord.ui.View):
    """Interactive search view for overseer search."""
    def __init__(self, db):
        super().__init__(timeout=300)
        self.db = db

    @discord.ui.button(label="👤 Enter Overseer Name", style=discord.ButtonStyle.primary, row=0)
    async def enter_overseer(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OverseerSearchModal(self.db))


class OverseerSearchModal(discord.ui.Modal, title="Search by Overseer Name"):
    """Modal for entering an overseer name to search."""
    def __init__(self, db):
        super().__init__()
        self.db = db

    overseer_name = discord.ui.TextInput(
        label="Overseer Name",
        placeholder="Enter overseer name...",
        required=True,
        max_length=100,
    )

    async def on_submit(self, interaction: discord.Interaction):
        name = self.overseer_name.value.strip()
        games = self.db.search_games_by_host_name(name)
        if not games:
            await interaction.response.send_message(f"❌ No games found for overseer '{name}'!", ephemeral=True)
            return
        view = OverseerSearchSelectView(games, self.db)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class OverseerLeaderboardView(discord.ui.View):
    """Leaderboard view for overseers."""
    def __init__(self, stats, min_games: int = 5, sort_mode: str = "games", page: int = 0):
        super().__init__(timeout=300)
        self.raw_stats = stats
        self.min_games = min_games
        self.sort_mode = sort_mode
        self.page = page
        self.page_size = 10

    def get_embed(self) -> discord.Embed:
        players = self._get_sorted()
        total = len(players)

        embed = discord.Embed(
            title=f"🏆 Overseer Leaderboard — {self.min_games}+ Games",
            color=EMBED_COLOR,
        )

        if total == 0:
            embed.description = "No overseers match this filter."
            return embed

        max_page = max(0, (total - 1) // self.page_size)
        self.page = min(self.page, max_page)
        start = self.page * self.page_size
        page_players = players[start:start + self.page_size]

        sort_labels = {
            "games": "Games Overseered", "winrate": "Winrate",
            "village_wr": "Village Winrate", "evil_wr": "Evil Winrate",
            "rk_wr": "RK Winrate", "neutral_wr": "Neutral Winrate",
            "name": "Alphabetical",
        }

        desc = ""
        for idx, p in enumerate(page_players, start=start + 1):
            parts = [f"V {p['village_wins']}W", f"E {p['evil_wins']}W",
                     f"RK {p['rk_wins']}W", f"N {p['neutral_wins']}W"]
            line = (
                f"**#{idx} — {p['sponsor_name']}**\n"
                f"{p['total_games']} games • {' • '.join(parts)}\n"
            )
            desc += line + "\n"

        embed.description = desc
        embed.set_footer(
            text=f"{EMBED_FOOTER_TEXT} | {self.min_games}+ games | Sorted by {sort_labels.get(self.sort_mode, 'Games')} | Page {self.page + 1}/{max_page + 1}",
            icon_url=EMBED_FOOTER_ICON,
        )
        return embed

    def _get_sorted(self):
        players = [p for p in self.raw_stats if p["total_games"] >= self.min_games]
        key_map = {
            "games":       lambda p: (-p["total_games"], -p["winrate"]),
            "winrate":     lambda p: (-p["winrate"], -p["total_games"]),
            "village_wr":  lambda p: (-p["village_wr"], -p["village_wins"], -p["total_games"]),
            "evil_wr":     lambda p: (-p["evil_wr"], -p["evil_wins"], -p["total_games"]),
            "rk_wr":       lambda p: (-p["rk_wr"], -p["rk_wins"], -p["total_games"]),
            "neutral_wr":  lambda p: (-p["neutral_wr"], -p["neutral_wins"], -p["total_games"]),
            "name":        lambda p: p["sponsor_name"].lower(),
        }
        players.sort(key=key_map.get(self.sort_mode, key_map["games"]))
        return players

    @discord.ui.select(
        placeholder="Sort by...",
        options=[
            discord.SelectOption(label="Games Overseered", value="games"),
            discord.SelectOption(label="Winrate", value="winrate"),
            discord.SelectOption(label="Alphabetical (A–Z)", value="name"),
            discord.SelectOption(label="Village Winrate", value="village_wr"),
            discord.SelectOption(label="Evil Winrate", value="evil_wr"),
            discord.SelectOption(label="RK Winrate", value="rk_wr"),
            discord.SelectOption(label="Neutral Winrate", value="neutral_wr"),
        ],
        row=0,
    )
    async def sort_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.sort_mode = select.values[0]
        self.page = 0
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="🔢 Set Min Games", style=discord.ButtonStyle.primary, row=1)
    async def set_min_games(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MinGamesModal(self))

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=2)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=2)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        max_page = max(0, (len(self._get_sorted()) - 1) // self.page_size)
        if self.page < max_page:
            self.page += 1
        await interaction.response.edit_message(embed=self.get_embed(), view=self)


class OverseerStatsView(discord.ui.View):
    """View for overseer stats with paginated game history."""
    TEAM_EMOJI = {1: "🏘️", 2: "😈", 3: "🔪", 4: "⚖️"}

    def __init__(self, db, stats: dict, history: List[dict], overseer_name: str, avatar_url: str = None, page: int = 0):
        super().__init__(timeout=300)
        self.db = db
        self.stats = stats
        self.history = history
        self.overseer_name = overseer_name
        self.avatar_url = avatar_url
        self.page = page
        self.page_size = 10
        self.max_page = max(0, (len(history) - 1) // self.page_size)

        self.prev_btn = discord.ui.Button(label="◀ Prev", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.next_btn = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.secondary, disabled=self.max_page == 0)
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.lb_btn = discord.ui.Button(label="🏆 View Leaderboard", style=discord.ButtonStyle.primary, row=1)
        self.lb_btn.callback = self.show_leaderboard
        self.add_item(self.lb_btn)

    async def show_leaderboard(self, interaction: discord.Interaction):
        all_stats = self.db.get_all_overseer_stats()
        if not all_stats:
            await interaction.response.send_message("❌ No overseer data found.", ephemeral=True)
            return
        view = OverseerLeaderboardView(all_stats)
        await interaction.response.send_message(embed=view.get_embed(), view=view)

    # ── helpers ─────────────────────────────────────────────────────────────────

    def _compute_faction_stats(self):
        factions = [
            (1, "🏘️", "Village"),
            (2, "😈", "Evil"),
            (3, "🔪", "Random Killer"),
            (4, "⚖️", "Neutral"),
        ]
        results = []
        for tid, emoji, name in factions:
            games = sum(1 for g in self.history if tid in g["team_counts"])
            wins = sum(1 for g in self.history if tid in g["winning_teams"])
            results.append((emoji, name, wins, games))
        return results

    def _compute_overview(self):
        games_os = self.stats["total_games"]
        if not self.history:
            return games_os, 0.0, 0, None
        per_game_totals = [sum(g["team_counts"].values()) for g in self.history]
        avg_players = sum(per_game_totals) / len(per_game_totals)
        largest_game = max(per_game_totals)
        first_game = min(g["game_number"] for g in self.history)
        return games_os, avg_players, largest_game, first_game

    def get_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"📊 Overseer Stats • {self.overseer_name}",
            color=EMBED_COLOR,
        )
        if self.avatar_url:
            embed.set_thumbnail(url=self.avatar_url)

        # ── Overview ─────────────────────────────────────────────────────────────
        games_os, avg_players, largest_game, first_game = self._compute_overview()
        overview_lines = [
            f"├─ Games Hosted      {games_os}",
            f"├─ Average Players   {avg_players:.1f}",
            f"├─ Largest Game      {largest_game}",
        ]
        if first_game is not None:
            overview_lines.append(f"└─ First Game        #{first_game}")
        else:
            overview_lines.append("└─ First Game        —")
        embed.add_field(name="📈 Overview", value="\n".join(overview_lines), inline=False)

        # ── Faction Results ──────────────────────────────────────────────────────
        faction_data = self._compute_faction_stats()
        name_pad = max(len(n) for _, _, n, _, _ in [(e, n, n, w, g) for e, n, w, g in faction_data])
        faction_lines = []
        for emoji, name, wins, games in faction_data:
            padded_name = name.ljust(name_pad)
            if games:
                wr = f"{wins / games * 100:.1f}%"
                faction_lines.append(f"{emoji} {padded_name}  {wins}/{games}   {wr}")
            else:
                faction_lines.append(f"{emoji} {padded_name}  0/0   —")
        embed.add_field(name="🏆 Faction Results", value="\n".join(faction_lines), inline=False)

        # ── Recent Games ─────────────────────────────────────────────────────────
        ABBR = {1: "V", 2: "E", 3: "RK", 4: "N"}
        start = self.page * self.page_size
        items = self.history[start:start + self.page_size]

        desc_lines = []
        if items:
            for g in items:
                desc_lines.append(f"#{g['game_number']} {g['game_name']}")
                comp_parts = []
                for tid in (1, 2, 3, 4):
                    if tid in g["team_counts"]:
                        comp_parts.append(f"{g['team_counts'][tid]}{ABBR[tid]}")
                desc_lines.append(" • ".join(comp_parts))
                primary = [t for t in g["winning_teams"] if t != 4]
                if not primary:
                    primary = g["winning_teams"]
                winner_name = TEAMS.get(primary[0], "?") if primary else "—"
                desc_lines.append(f"🏆 {winner_name}" if primary else "—")
                desc_lines.append("")

        total_pages = max(1, (len(self.history) - 1) // self.page_size + 1)
        field_name = f"📜 Recent Games • Page {self.page + 1}/{total_pages}"
        embed.add_field(
            name=field_name,
            value="\n".join(desc_lines).strip() if desc_lines else "*No games found.*",
            inline=False,
        )

        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
        return embed

    async def prev_page(self, interaction: discord.Interaction):
        if self.page > 0:
            self.page -= 1
        await self._update(interaction)

    async def next_page(self, interaction: discord.Interaction):
        if self.page < self.max_page:
            self.page += 1
        await self._update(interaction)

    async def _update(self, interaction: discord.Interaction):
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.max_page
        await interaction.response.edit_message(embed=self.get_embed(), view=self)


class MissingIDPageView(discord.ui.View):
    def __init__(self, cog, missing_players, page=0):
        super().__init__(timeout=300)
        self.cog = cog
        self.missing = sorted(missing_players, key=lambda x: x.lower())
        self.page = page
        self.page_size = 25
        self.max_page = (len(self.missing) - 1) // self.page_size

        start = page * self.page_size
        page_names = self.missing[start:start + self.page_size]
        self.visible_names = page_names

        self.dropdown = discord.ui.Select(
            placeholder=f"Select player ({len(self.missing)} total)",
            min_values=1,
            max_values=1,
            options=[discord.SelectOption(label=name, value=name) for name in page_names],
        )
        self.dropdown.callback = self.select_player
        self.add_item(self.dropdown)

        if page > 0:
            prev_btn = discord.ui.Button(label="◀ Prev", style=discord.ButtonStyle.secondary)
            prev_btn.callback = self.prev_page
            self.add_item(prev_btn)

        if page < self.max_page:
            next_btn = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.secondary)
            next_btn.callback = self.next_page
            self.add_item(next_btn)

    async def select_player(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AssignIDModal(self.cog, self.dropdown.values[0]))

    async def prev_page(self, interaction: discord.Interaction):
        new_view = MissingIDPageView(self.cog, self.missing, self.page - 1)
        new_embed = self.cog.generate_missingid_embed(new_view.visible_names, new_view.page, new_view.max_page)
        await interaction.response.edit_message(embed=new_embed, view=new_view)

    async def next_page(self, interaction: discord.Interaction):
        new_view = MissingIDPageView(self.cog, self.missing, self.page + 1)
        new_embed = self.cog.generate_missingid_embed(new_view.visible_names, new_view.page, new_view.max_page)
        await interaction.response.edit_message(embed=new_embed, view=new_view)


class AssignIDModal(discord.ui.Modal, title="Assign Discord ID"):
    def __init__(self, cog, player_name):
        super().__init__()
        self.cog = cog
        self.player_name = player_name

        self.discord_id = discord.ui.TextInput(
            label=f"Assign ID to {player_name}",
            placeholder="123456789012345678",
            max_length=20,
            required=True,
        )
        self.add_item(self.discord_id)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            new_id = int(self.discord_id.value)
        except ValueError:
            await interaction.response.send_message("❌ Invalid ID.", ephemeral=True)
            return

        self.cog.db.assign_player_id(self.player_name, new_id)
        await interaction.response.send_message(
            f"✅ Updated **{self.player_name}** → `{new_id}`",
            ephemeral=False,
        )

# ---------------------------
# RelationsView
# ---------------------------
class RelationsView(discord.ui.View):
    def __init__(self, ctx, player, allies, worst, nemesis):
        super().__init__(timeout=120)
        self.ctx = ctx
        self.player = player
        self.allies = allies
        self.worst = worst
        self.nemesis = nemesis

    def build_embed(self, title, data):
        embed = discord.Embed(title=title, color=discord.Color.blurple())

        if not data:
            embed.description = "No data found."
            return embed

        lines = []
        for i, (name, score, win_pct) in enumerate(data, 1):
            lines.append(f"**{i}. {name}** — {score} ({win_pct}%)")

        embed.description = "\n".join(lines[:25])  # Discord limit safety
        return embed

    @discord.ui.button(label="Allies", style=discord.ButtonStyle.success)
    async def allies_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=self.build_embed(f"Allies of {self.player}", self.allies),
            view=self
        )

    @discord.ui.button(label="Worst", style=discord.ButtonStyle.danger)
    async def worst_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=self.build_embed(f"Worst Allies of {self.player}", self.worst),
            view=self
        )

    @discord.ui.button(label="Nemesis", style=discord.ButtonStyle.secondary)
    async def nemesis_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=self.build_embed(f"Nemesis of {self.player}", self.nemesis),
            view=self
        )

# ---------------------------
# SharedGamesView
# ---------------------------
class SharedGamesView(discord.ui.View):
    """The shared slice of two players' histories — every game both played.

    A paged list (10 games per page) driven by ◀ Prev / Next ▶. Just the
    list — role descriptions are reached via .role, not from here.
    """

    def __init__(self, db, player_name, other_name, shared, page=0, page_size=10):
        super().__init__(timeout=300)
        self.db = db
        self.player_name = player_name[:40]
        self.other_name = other_name[:40]
        self.shared = shared
        self.page = page
        self.page_size = page_size

    def _current_items(self):
        start = self.page * self.page_size
        return self.shared[start:start + self.page_size]

    def get_embed(self):
        total_pages = max(1, (len(self.shared) - 1) // self.page_size + 1)
        items = self._current_items()

        embed = discord.Embed(
            title=f"\U0001f3ae Games Together — {self.player_name} ⇄ {self.other_name}",
            color=EMBED_COLOR,
        )

        if not items:
            embed.description = "*No shared games found.*"
            embed.set_footer(text=f"Page {self.page + 1}/{total_pages}")
            return embed

        desc = ""
        for entry in items:
            tag = "\U0001f91d Allies" if entry["same_team"] else "⚔️ Opponents"
            mvp = " ⭐" if entry["my_mvp"] else ""
            desc += (
                f"**Game {entry['game_number']} — {entry['game_name'].replace('-', ' ').title()}** ({tag})\n"
                f"• {self.player_name}: {entry['my_role']}{mvp} — "
                f"{TEAMS.get(entry['my_team'], 'Unknown')} ({entry['my_result']})\n"
                f"• {self.other_name}: {entry['their_role']} — "
                f"{TEAMS.get(entry['their_team'], 'Unknown')} ({entry['their_result']})\n\n"
            )

        embed.description = desc
        together = sum(1 for entry in self.shared if entry["same_team"])
        embed.set_footer(
            text=(
                f"{len(self.shared)} shared game{'s' if len(self.shared) != 1 else ''} • "
                f"{together} as allies • Page {self.page + 1}/{total_pages}"
            )
        )
        return embed

    async def update(self, interaction):
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=1)
    async def prev_page(self, interaction, button):
        if self.page > 0:
            self.page -= 1
        await self.update(interaction)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction, button):
        max_page = (len(self.shared) - 1) // self.page_size
        if self.page < max_page:
            self.page += 1
        await self.update(interaction)

class MigrateConfirmView(discord.ui.View):
    def __init__(self, ctx):
        super().__init__(timeout=30)
        self.ctx = ctx
        self.value = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("❌ This is not your confirmation.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✔ Yes", style=discord.ButtonStyle.green)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="❌ No", style=discord.ButtonStyle.red)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = False
        self.stop()
        await interaction.response.defer()

# ============================================================================
# TEAM WINS BUTTONS
# ============================================================================

class TeamWinsView(discord.ui.View):
    """Buttons under .winrate that list every game each team won."""

    def __init__(self, db: LibraryDatabase):
        super().__init__(timeout=300)
        self.db = db

    async def _show_team_games(self, interaction: discord.Interaction, team_id: int):
        games = self.db.get_team_win_games(team_id)
        team_name = TEAMS.get(team_id, str(team_id))
        if not games:
            await interaction.response.send_message(
                f"No games won by **{team_name}**.", ephemeral=True
            )
            return
        description = "\n".join(f"`#{num}` {name}" for num, name in games)
        if len(description) > 4000:
            description = description[:3997] + "..."
        embed = discord.Embed(
            title=f"🏆 {team_name} Wins ({len(games)})",
            description=description,
            color=EMBED_COLOR,
        )
        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Village Wins", style=discord.ButtonStyle.success)
    async def village_wins(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show_team_games(interaction, 1)

    @discord.ui.button(label="Evil Wins", style=discord.ButtonStyle.danger)
    async def evil_wins(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show_team_games(interaction, 2)

    @discord.ui.button(label="RK Wins", style=discord.ButtonStyle.blurple)
    async def rk_wins(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show_team_games(interaction, 3)

# ============================================================================
# COMMANDS COG
# ============================================================================

class GameLibrary(commands.Cog):
    """Main cog for game library."""
    def __init__(self, bot):
        self.bot = bot
        self.db = LibraryDatabase()

    def is_librarian(self, user_id: int) -> bool:
        return user_id in LIBRARIAN_IDS

    def generate_missingid_embed(self, names, page, max_page):
        listed = "\n".join([f"• {n}" for n in names])
        return discord.Embed(
            title="Players Missing Discord IDs",
            description=f"Page **{page + 1}/{max_page + 1}**\n\n{listed}",
            color=EMBED_COLOR,
        )

    def get_game_info_from_channel(self, channel: discord.TextChannel) -> Optional[Tuple[int, str]]:
        if not channel.category or channel.category.name not in ("📖 Library A", "📖 Library B"):
            return None
        try:
            parts = channel.name.split("│", 1)
            if len(parts) == 2:
                return (int(parts[0].strip()), parts[1].strip())
        except (ValueError, AttributeError):
            pass
        return None

    # -------------------------------------------------------------------------
    # lib group
    # -------------------------------------------------------------------------

    @commands.group(name="lib", invoke_without_command=True)
    async def lib(self, ctx):
        """Browse game library."""
        games = self.db.get_all_games()
        if not games:
            await ctx.send("❌ The library is empty!")
            return
        view = GameSelectView(games, self.db)
        await ctx.send(embed=view.get_embed(), view=view)

    @lib.command(name="add")
    async def lib_add(self, ctx, role_name: str, team: Optional[int] = None, *args):
        """
        Add a role or hosts to the game.

        ROLE:   .lib add <role_name> <team> [@player] [@sponsor]
        HOST:   .lib add host @host1 @host2 ...
        """
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission to use this command!")
            return

        game_info = self.get_game_info_from_channel(ctx.channel)
        if not game_info:
            await ctx.send("❌ This command must be used in a Library game channel!")
            return

        game_number, game_name = game_info

        # --- HOST MODE ---
        if role_name.lower() == "host":
            mention_ids = [int(i) for i in re.findall(r"<@!?(\d+)>", ctx.message.content)]
            if not mention_ids:
                await ctx.send("❌ Please mention at least one host.")
                return
            if len(mention_ids) > 5:
                await ctx.send("❌ Maximum of 5 hosts per game.")
                return

            hosts = []
            for mid in mention_ids:
                try:
                    hosts.append(await ctx.guild.fetch_member(mid))
                except Exception:
                    try:
                        hosts.append(await ctx.bot.fetch_user(mid))
                    except Exception:
                        pass

            if not hosts:
                await ctx.send("❌ Could not resolve mentioned users.")
                return

            self.db.add_hosts(game_number, hosts)
            embed = discord.Embed(
                title="🎤 Hosts Added",
                description=", ".join(getattr(m, 'display_name', m.name) for m in hosts),
                color=discord.Color.green(),
            )
            embed.add_field(name="Game", value=f"{game_number} | {game_name}")
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)
            return

        # --- ROLE MODE ---
        if team is None:
            await ctx.send("❌ Usage: .lib add <role_name> <team> [@player] [@sponsor]")
            return

        if team not in TEAMS:
            await ctx.send(f"❌ Invalid team! Use: {', '.join([f'{k}={v}' for k, v in TEAMS.items()])}")
            return

        role_id = self.db.get_next_role_id(game_number)
        mention_ids = [int(i) for i in re.findall(r"<@!?(\d+)>", ctx.message.content)]

        mentioned_members = []
        for mid in mention_ids:
            try:
                mentioned_members.append(await ctx.guild.fetch_member(mid))
            except Exception:
                try:
                    mentioned_members.append(await ctx.bot.fetch_user(mid))
                except Exception:
                    pass

        player_name = player_id = sponsor_name = sponsor_id = None
        args_list = list(args)
        idx = mention_idx = 0

        if idx < len(args_list) and args_list[idx].startswith("<@") and mention_idx < len(mentioned_members):
            m = mentioned_members[mention_idx]
            player_name, player_id = getattr(m, 'display_name', m.name), m.id
            mention_idx += 1
            idx += 1

        if idx < len(args_list) and args_list[idx].startswith("<@") and mention_idx < len(mentioned_members):
            m = mentioned_members[mention_idx]
            sponsor_name, sponsor_id = getattr(m, 'display_name', m.name), m.id

        description1 = None
        if ctx.message.reference:
            try:
                replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                description1 = replied.content
            except Exception:
                pass

        try:
            self.db.add_role(
                game_number=game_number, game_name=game_name, role_id=role_id,
                role_name=role_name, team=team, player_name=player_name,
                player_id=player_id, sponsor_name=sponsor_name,
                sponsor_id=sponsor_id, description1=description1,
            )

            embed = discord.Embed(
                title="✅ Role Added",
                description=f"**{role_name}** (ID: {role_id})",
                color=discord.Color.green(),
            )
            embed.add_field(name="Game", value=f"{game_number} | {game_name}")
            embed.add_field(name="Team", value=TEAMS[team])
            if player_name:
                embed.add_field(name="Player", value=player_name)
            if sponsor_name:
                embed.add_field(name="Sponsor", value=sponsor_name)
            if description1:
                preview = description1[:200] + ("..." if len(description1) > 200 else "")
                embed.add_field(name="Description", value=preview, inline=False)
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)

        except Exception as e:
            await ctx.send(f"❌ Error adding role: `{e}`")

    def generate_team_pie_chart(self, team_counts: dict, game_number: int):
        import matplotlib.pyplot as plt
        teams = [TEAMS.get(tid, "Unknown") for tid, cnt in team_counts.items() if cnt > 0]
        counts = [cnt for cnt in team_counts.values() if cnt > 0]
        plt.figure()
        plt.pie(counts, labels=teams, autopct="%1.1f%%")
        plt.title(f"Game {game_number} — Team Distribution")
        file_path = f"game_{game_number}_distribution.png"
        plt.savefig(file_path)
        plt.close()
        return file_path

    @lib.command(name="summary")
    async def lib_summary(self, ctx, game_number: int):
        """Show game summary with pie chart."""
        summary = self.db.get_game_summary(game_number)
        if not summary or summary["total_roles"] == 0:
            await ctx.send("❌ Game not found or empty.")
            return

        team_lines = "".join(
            f"**{TEAMS[tid]}:** {summary['team_counts'].get(tid, 0)} roles\n"
            for tid in TEAMS
        )
        winner_names = [TEAMS[t] for t in summary["winning_teams"]]
        winner_text = ", ".join(winner_names) if winner_names else "Not set"

        embed = discord.Embed(title=f"📊 Game {game_number} Summary", color=EMBED_COLOR)
        embed.add_field(name="📦 Role Distribution", value=team_lines, inline=False)
        embed.add_field(name="👥 Total Roles", value=str(summary["total_roles"]))
        embed.add_field(name="🏆 Winning Team(s)", value=winner_text)

        hosts = self.db.get_hosts_for_game(game_number)
        if hosts:
            embed.add_field(name="🎤 Host(s)", value=", ".join(hosts), inline=False)

        chart_path = self.generate_team_pie_chart(summary["team_counts"], game_number)
        file = discord.File(chart_path, filename="distribution.png")
        embed.set_image(url="attachment://distribution.png")
        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)

        await ctx.send(embed=embed, file=file)
        if os.path.exists(chart_path):
            os.remove(chart_path)

    @lib.command(name="edit")
    async def lib_edit(self, ctx, field: str, game_number: int, role_id_or_value: str, *, value: str = None):
        """Edit role field — Usage: .lib edit <field> <game#> <role_id> <value>"""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        # gamecount shortcut
        if field.lower() == "gamecount":
            try:
                count_value = int(role_id_or_value)
                if count_value not in [0, 1]:
                    await ctx.send("❌ Invalid value for gamecount! Use: 1 (yes) or 0 (no)")
                    return
                self.db.update_game_count(game_number, count_value)
                embed = discord.Embed(
                    title="✅ Game Count Updated",
                    description=f"All roles in game {game_number} set to count = {count_value}.",
                    color=discord.Color.green(),
                )
                embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
                await ctx.send(embed=embed)
                return
            except ValueError:
                await ctx.send("❌ Invalid value!")
                return

        try:
            role_id = int(role_id_or_value)
        except ValueError:
            await ctx.send("❌ Invalid role ID!")
            return

        valid_fields = [
            "team", "player_name", "player_id", "sponsor_name", "sponsor_id",
            "description1", "description2", "description3", "description4",
            "role_name", "win", "count", "mvp",
        ]
        if field.lower() not in valid_fields:
            await ctx.send(f"❌ Invalid field! Valid: {', '.join(valid_fields + ['gamecount'])}")
            return

        if field.lower() in ["description1", "description2", "description3", "description4"]:
            if ctx.message.reference:
                try:
                    replied_message = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                    value = replied_message.content
                except Exception:
                    if not value:
                        await ctx.send("❌ Could not fetch reply and no value provided!")
                        return
            elif not value:
                await ctx.send("❌ Please provide value or reply to message!")
                return
        elif not value:
            await ctx.send("❌ Please provide a value!")
            return

        try:
            if field.lower() in ["team", "player_id", "sponsor_id"]:
                value = int(value)
                if field.lower() == "team" and value not in TEAMS:
                    await ctx.send(f"❌ Invalid team! Use: {', '.join([f'{k}={v}' for k, v in TEAMS.items()])}")
                    return
            elif field.lower() in ["win", "count", "mvp"]:
                value = int(value)
                if value not in [0, 1]:
                    await ctx.send(f"❌ Invalid value for {field}! Use: 1 (yes) or 0 (no)")
                    return

            self.db.update_field(game_number, role_id, field.lower(), value)

            embed = discord.Embed(
                title="✅ Role Updated",
                description=f"Field **{field}** updated for role ID {role_id} in game {game_number}.",
                color=discord.Color.green(),
            )
            if field.lower() in ["description1", "description2", "description3", "description4"]:
                preview = str(value)[:100] + ("..." if len(str(value)) > 100 else "")
                embed.add_field(name="New Value (Preview)", value=f"```{preview}```")
            elif field.lower() in ["win", "count"]:
                embed.add_field(name="New Value", value="✅ Yes" if value == 1 else "❌ No")
            elif field.lower() == "mvp":
                embed.add_field(name="New Value", value="⭐ MVP" if value == 1 else "— Not MVP")
            else:
                embed.add_field(name="New Value", value=str(value)[:1024])
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)
        except ValueError as e:
            await ctx.send(f"❌ Invalid value type! {e}")
        except Exception as e:
            await ctx.send(f"❌ Error: {e}")

    @lib.command(name="delete")
    async def lib_delete(self, ctx, game_number: int, role_id: int):
        """Delete role — Usage: .lib delete <game#> <role_id>"""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        role = self.db.get_role_details(game_number, role_id)
        if not role:
            await ctx.send(f"❌ Role ID {role_id} not found in game {game_number}!")
            return

        try:
            self.db.delete_role(game_number, role_id)
            embed = discord.Embed(
                title="✅ Role Deleted",
                description=f"Role **{role['role_name']}** (ID: {role_id}) deleted from game {game_number}.",
                color=discord.Color.green(),
            )
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)
        except Exception as e:
            await ctx.send(f"❌ Error: {e}")

    @lib.command(name="deletegame")
    async def lib_deletegame(self, ctx, game_number: int):
        """Delete entire game — Usage: .lib deletegame <game#>"""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        game_data = next((g for g in self.db.get_all_games() if g[0] == game_number), None)
        if not game_data:
            await ctx.send(f"❌ Game {game_number} not found!")
            return

        await ctx.send(f"⚠️ Delete game {game_number} ({game_data[1]})? This cannot be undone.\nReply with **yes** to confirm.")
        try:
            def check(m):
                return m.author.id == ctx.author.id and m.channel.id == ctx.channel.id
            msg = await self.bot.wait_for("message", check=check, timeout=30)
            if msg.content.lower() != "yes":
                await ctx.send("❌ Cancelled.")
                return
        except asyncio.TimeoutError:
            await ctx.send("❌ Timed out.")
            return

        await ctx.send(f"⚠️ **Final confirmation required** — type **yes** again to permanently delete game {game_number}.")
        try:
            msg = await self.bot.wait_for("message", check=check, timeout=30)
            if msg.content.lower() != "yes":
                await ctx.send("❌ Cancelled.")
                return
        except asyncio.TimeoutError:
            await ctx.send("❌ Timed out.")
            return

        try:
            self.db.delete_game(game_number)
            embed = discord.Embed(
                title="✅ Game Deleted",
                description=f"Game {game_number} ({game_data[1]}) and all roles deleted.",
                color=discord.Color.green(),
            )
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)
        except Exception as e:
            await ctx.send(f"❌ Error: {e}")

    @lib.command(name="remove")
    async def lib_remove(self, ctx, target: str, *, args: str = None):
        """Remove a host from a game — Usage: .lib remove host @player"""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        game_info = self.get_game_info_from_channel(ctx.channel)
        if not game_info:
            await ctx.send("❌ This command must be used in a Library game channel!")
            return

        game_number, game_name = game_info

        if target.lower() == "host":
            if not args:
                await ctx.send("❌ Usage: `.lib remove host @player`")
                return
            mention_ids = [int(i) for i in re.findall(r"<@!?(\d+)>", args)]
            if not mention_ids:
                await ctx.send("❌ Please mention the host to remove.")
                return
            removed_any = False
            for host_id in mention_ids:
                if self.db.remove_host(game_number, host_id):
                    removed_any = True
            if removed_any:
                hosts = self.db.get_hosts_for_game(game_number)
                embed = discord.Embed(
                    title="🎤 Host Removed",
                    description=f"Host removed from game {game_number} | {game_name}.",
                    color=discord.Color.orange(),
                )
                if hosts:
                    embed.add_field(name="Remaining Hosts", value=", ".join(hosts))
                else:
                    embed.add_field(name="Remaining Hosts", value="None")
                embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ Host not found in this game.")
        else:
            await ctx.send("❌ Unknown target. Use: `.lib remove host @player`")

    @lib.command(name="setwin")
    async def lib_setwin(self, ctx, game_number: int, *teams: int):
        """Set winners — Usage: .lib setwin <game#> <team1> [team2]..."""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        invalid_teams = [t for t in teams if t not in TEAMS]
        if invalid_teams:
            await ctx.send(f"❌ Invalid teams: {', '.join(map(str, invalid_teams))}\nValid: {', '.join([f'{k}={v}' for k, v in TEAMS.items()])}")
            return

        try:
            self.db.set_winners(game_number, list(teams))
            team_names = [TEAMS[t] for t in teams] if teams else ["None"]
            embed = discord.Embed(
                title="✅ Winners Set",
                description=f"Winners set for game {game_number}.",
                color=discord.Color.green(),
            )
            embed.add_field(name="Winning Team(s)", value=", ".join(team_names))
            embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
            await ctx.send(embed=embed)
        except Exception as e:
            await ctx.send(f"❌ Error: {e}")

    @lib.command(name="search")
    async def lib_search(self, ctx, *args):
        """Search roles (fuzzy). Supports: .lib search, .lib search <name>, .lib search <game#>, .lib search <game#> <name>"""
        if not args:
            view = InteractiveSearchView(self.db)
            embed = discord.Embed(
                title="🔍 Search Library",
                description=(
                    "Search by:\n"
                    "• Role name (fuzzy)\n"
                    "• Game number\n"
                    "• Game number + role name\n\n"
                    "Examples:\n"
                    "`.lib search doctor`\n"
                    "`.lib search 12`\n"
                    "`.lib search 12 doctor`"
                ),
                color=EMBED_COLOR,
            )
            await ctx.send(embed=embed, view=view)
            return

        if len(args) == 1 and args[0].isdigit():
            game_number = int(args[0])
            game = next((g for g in self.db.get_all_games() if g[0] == game_number), None)
            if not game:
                await ctx.send("❌ Game not found.")
                return
            view = TeamSelectView(game_number, game[1], self.db)
            await ctx.send(embed=view.get_embed(), view=view)
            return

        if args[0].isdigit():
            game_number = int(args[0])
            query = " ".join(args[1:]).strip()
            if not query:
                await ctx.send("❌ Please provide a role name to search.")
                return
            roles = [r for r in self.db.search_roles_fuzzy(query) if r["game_number"] == game_number]
        else:
            query = " ".join(args).strip()
            roles = self.db.search_roles_fuzzy(query)

        def score(name):
            return SequenceMatcher(None, query.lower(), (name or "").lower()).ratio()

        roles.sort(
            key=lambda r: max(score(r["role_name"]), score(r["player_name"] or ""), score(r["sponsor_name"] or "")),
            reverse=True,
        )

        if not roles:
            await ctx.send("❌ No matching roles found.")
            return

        if len(roles) == 1:
            role = roles[0]
            team_roles = self.db.get_roles_by_team(role["game_number"], role["team"])
            index = next(i for i, r in enumerate(team_roles) if r[0] == role["role_id"])
            view = RoleDescriptionView(role["game_number"], role["game_name"], team_roles, index, self.db)
            await ctx.send(embed=view.get_embed(), view=view)
            return

        view = RoleSelectionView(roles, self.db)
        await ctx.send(embed=view.get_embed(), view=view)

    def _parse_search_query(self, args: tuple) -> tuple[List[str], List[str]]:
        """Parse search args into quoted phrases and unquoted tokens.

        Returns (phrases, tokens) where phrases are quoted substrings
        and tokens are individual unquoted words.

        Example: .lib searchdisc "teleport" visit
        -> phrases=["teleport"], tokens=["visit"]"""
        raw = " ".join(args)
        if not raw.strip():
            return [], []
        phrases = []
        for match in re.finditer(r'"([^"]*)"', raw):
            phrases.append(match.group(1))
        for match in re.finditer(r"'([^']*)'", raw):
            phrases.append(match.group(1))
        remaining = re.sub(r'"[^"]*"', '', raw)
        remaining = re.sub(r"'[^']*'", '', remaining)
        tokens = [t for t in remaining.split() if t.strip()]
        return phrases, tokens

    def _score_deep_match(self, role: dict, terms: List[str]) -> float:
        """Score a role against a list of search terms.

        Uses substring matching across all text fields. Higher scores for:
        - More total matches across tokens
        - Matches spread across more distinct fields
        - Matches in role_name (weighted 3x higher)"""
        TEAM_NAMES = {1: "Village", 2: "Evil", 3: "Random Killer", 4: "Neutral", 5: "Bonus/Extra"}
        fields = {
            "role_name": (role.get("role_name") or "").lower(),
            "player_name": (role.get("player_name") or "").lower(),
            "sponsor_name": (role.get("sponsor_name") or "").lower(),
            "game_name": (role.get("game_name") or "").lower(),
            "description1": (role.get("description1") or "").lower(),
            "description2": (role.get("description2") or "").lower(),
            "description3": (role.get("description3") or "").lower(),
            "description4": (role.get("description4") or "").lower(),
            "team": TEAM_NAMES.get(role.get("team"), "").lower(),
        }
        total_matches = 0
        fields_hit = set()
        for term in terms:
            t = term.lower()
            for fname, fval in fields.items():
                if t in fval:
                    total_matches += 1
                    fields_hit.add(fname)
                    if fname == "role_name":
                        total_matches += 2
        spread_bonus = len(fields_hit) * 0.5
        return total_matches + spread_bonus

    @lib.command(name="searchdisc")
    async def lib_searchdisc(self, ctx, *, query: str = ""):
        """Search role descriptions and all text fields.

        Supports:
        - Unquoted tokens: OR semantics (match any)
          Example: .lib searchdisc teleport visit
        - Quoted phrases: AND semantics across multiple phrases
          Example: .lib searchdisc "teleport" "visit" (both in same role)
        - Mixed quoted + unquoted: AND across all
          Example: .lib searchdisc "teleport" visit
        - Optional game number at the end
          Example: .lib searchdisc teleport 87"""
        if not query.strip():
            view = InteractiveSearchView(self.db)
            embed = discord.Embed(
                title="🔍 Search Role Descriptions",
                description=(
                    "Search across ALL role text fields:\n"
                    "• Role name, aliases\n"
                    "• Description, abilities\n"
                    "• Player & sponsor names\n"
                    "• Game names\n\n"
                    "**Query syntax:**\n"
                    "• Words = OR (match any)\n"
                    "• `\"quoted\"` = exact substring\n"
                    "• Multiple `\"quoted\"` = AND (all in same role)\n"
                    "• End with a number = filter by game\n\n"
                    "Examples:\n"
                    "`.lib searchdisc teleport` — OR\n"
                    "`.lib searchdisc \"teleport\" \"visit\"` — AND\n"
                    "`.lib searchdisc teleport 87` — by game"
                ),
                color=EMBED_COLOR,
            )
            await ctx.send(embed=embed, view=view)
            return

        game_number = None
        # Check if query ends with a numeric game number
        parts = query.rsplit(None, 1)
        if len(parts) == 2 and parts[1].isdigit():
            game_number = int(parts[1])
            query = parts[0]

        if not query.strip():
            await ctx.send("❌ Invalid query.")
            return

        phrases, tokens = self._parse_search_query((query,))

        if not phrases and not tokens:
            await ctx.send("❌ Invalid query.")
            return

        if phrases and not tokens:
            if len(phrases) == 1:
                roles = self.db.search_roles_deep_phrase(phrases[0], limit=500)
            else:
                role_sets = []
                for phrase in phrases:
                    role_sets.append(set(
                        (r["game_number"], r["role_id"])
                        for r in self.db.search_roles_deep_phrase(phrase, limit=500)
                    ))
                common_ids = role_sets[0]
                for rs in role_sets[1:]:
                    common_ids &= rs
                all_roles = []
                for phrase in phrases:
                    all_roles.extend(self.db.search_roles_deep_phrase(phrase, limit=500))
                roles = [r for r in all_roles
                         if (r["game_number"], r["role_id"]) in common_ids]
                seen = set()
                roles = [r for r in roles
                         if not ((r["game_number"], r["role_id"]) in seen
                                 or seen.add((r["game_number"], r["role_id"])))]
            roles.sort(key=lambda r: self._score_deep_match(r, phrases), reverse=True)
        elif tokens and not phrases:
            roles = self.db.search_roles_deep(tokens, limit=500)
        else:
            all_terms = phrases + tokens
            all_roles = []
            for term in all_terms:
                all_roles.extend(self.db.search_roles_deep_phrase(term, limit=500))
            term_matches = []
            for role_dict in all_roles:
                matched_all = True
                for term in all_terms:
                    if not self._check_role_matches_term(role_dict, term):
                        matched_all = False
                        break
                if matched_all:
                    term_matches.append(role_dict)
            seen = set()
            roles = []
            for r in term_matches:
                k = (r["game_number"], r["role_id"])
                if k not in seen:
                    seen.add(k)
                    roles.append(r)
            roles.sort(key=lambda r: self._score_deep_match(r, all_terms), reverse=True)

        # Filter by game number if specified
        if game_number is not None:
            roles = [r for r in roles if r["game_number"] == game_number]

        if not roles:
            await ctx.send("❌ No matching roles found.")
            return

        if len(roles) == 1:
            role = roles[0]
            team_roles = self.db.get_roles_by_team(role["game_number"], role["team"])
            index = next(i for i, r in enumerate(team_roles) if r[0] == role["role_id"])
            view = RoleDescriptionView(role["game_number"], role["game_name"], team_roles, index, self.db)
            await ctx.send(embed=view.get_embed(), view=view)
            return

        view = RoleSelectionView(roles, self.db)
        await ctx.send(embed=view.get_embed(), view=view)

    def _check_role_matches_term(self, role: dict, term: str) -> bool:
        """Check if a role matches a single search term across all text fields."""
        TEAM_NAMES = {1: "Village", 2: "Evil", 3: "Random Killer", 4: "Neutral", 5: "Bonus/Extra"}
        text_fields = [
            role.get("role_name") or "",
            role.get("player_name") or "",
            role.get("sponsor_name") or "",
            role.get("game_name") or "",
            role.get("description1") or "",
            role.get("description2") or "",
            role.get("description3") or "",
            role.get("description4") or "",
            TEAM_NAMES.get(role.get("team"), ""),
        ]
        combined = " ".join(text_fields).lower()
        return term.lower() in combined

    @lib.command(name="searchos")
    async def lib_searchos(self, ctx, *, name: str = None):
        """Search games overseered by a specific person — Usage: .lib searchos <name> or .lib searchos @ping"""
        if not name:
            view = InteractiveOverseerSearchView(self.db)
            embed = discord.Embed(
                title="🔍 Search by Overseer",
                description=(
                    "Search for all games overseered by a specific person.\n\n"
                    "Examples:\n"
                    "`.lib searchos PlayerName`\n"
                    "`.lib searchos @Player`"
                ),
                color=EMBED_COLOR,
            )
            await ctx.send(embed=embed, view=view)
            return

        sponsor_name, _ = await self._resolve_overseer_input(ctx, name)
        if not sponsor_name:
            await ctx.send(f"❌ Could not resolve '{name}' to an overseer!")
            return

        games = self.db.search_games_by_host_name(sponsor_name)
        if not games:
            await ctx.send(f"❌ No games found for overseer '{sponsor_name}'!")
            return

        view = OverseerSearchSelectView(games, self.db)
        await ctx.send(embed=view.get_embed(), view=view)

    @lib.command(name="idsearch")
    async def lib_idsearch(self, ctx, game_number: int, role_id: int):
        """Jump to a role by ID — Usage: .lib idsearch <game#> <role_id>"""
        role_data = self.db.get_role_details(game_number, role_id)
        if not role_data:
            await ctx.send(f"❌ Role ID {role_id} not found in game {game_number}!")
            return
        roles = self.db.get_roles_by_team(game_number, role_data["team"])
        index = next(i for i, r in enumerate(roles) if r[0] == role_id)
        view = RoleDescriptionView(game_number, role_data["game_name"], roles, index, self.db)
        await ctx.send(embed=view.get_embed(), view=view)

    @lib.command(name="migrateaccount")
    async def lib_migrateaccount(self, ctx, old_identifier: str, new_member: discord.Member):
        """
        Migrate stats from old account (name OR id) to a new Discord account.

        Examples:
        .lib migrateaccount "OldName" @NewUser
        .lib migrateaccount 123456789 @NewUser
        """
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        db = self.db
        old_id = None

        if old_identifier.isdigit():
            old_id = int(old_identifier)
        else:
            matches = db.find_accounts_by_name(old_identifier)
            if len(matches) == 0:
                await ctx.send("❌ No accounts found with that name.")
                return

            if len(matches) > 1:
                msg = "⚠️ Multiple accounts found. Reply with the number:\n\n"
                for i, (pid, pname) in enumerate(matches, start=1):
                    msg += f"**{i}.** {pname} (`{pid}`)\n"
                await ctx.send(msg)

                def check(m):
                    return m.author == ctx.author and m.channel == ctx.channel and m.content.isdigit()

                try:
                    reply = await self.bot.wait_for("message", check=check, timeout=30)
                    choice = int(reply.content)
                    if choice < 1 or choice > len(matches):
                        await ctx.send("❌ Invalid selection.")
                        return
                    old_id = matches[choice - 1][0]
                except asyncio.TimeoutError:
                    await ctx.send("⌛ Timed out. Migration cancelled.")
                    return
            else:
                old_id = matches[0][0]

        if old_id == new_member.id:
            await ctx.send("❌ Source and target accounts are the same.")
            return

        old_player_rows, old_sponsor_rows = db.get_account_stat_counts(old_id)
        if old_player_rows == 0 and old_sponsor_rows == 0:
            await ctx.send("⚠️ Warning: Source account has no stats recorded.")

        new_player_rows, new_sponsor_rows = db.get_account_stat_counts(new_member.id)
        if new_player_rows > 0 or new_sponsor_rows > 0:
            await ctx.send("⚠️ Target account already has stats.\nUse `.lib mergeaccount` instead.")
            return

        button_preview = (
            "⚠️ **ACCOUNT MIGRATION CONFIRMATION** ⚠️\n\n"
            "**SOURCE (Will lose stats reference)**\n"
            f"`{old_id}`\n"
            f"{old_player_rows} player games | {old_sponsor_rows} sponsor games\n\n"
            "**TARGET (Will receive stats)**\n"
            f"{new_member.display_name} (`{new_member.id}`)\n\n"
            "Click **✔ Yes** to proceed, or **❌ No** to cancel."
        )
        view = MigrateConfirmView(ctx)
        msg = await ctx.send(button_preview, view=view)
        await view.wait()

        if view.value is None:
            await msg.edit(content="⌛ Migration confirmation timed out.", view=None)
            return
        if not view.value:
            await msg.edit(content="❌ Migration cancelled.", view=None)
            return

        await msg.edit(view=None)

        preview = (
            "⚠️ **ACCOUNT MIGRATION CONFIRMATION** ⚠️\n\n"
            "**SOURCE (Will lose stats reference)**\n"
            f"`{old_id}`\n"
            f"{old_player_rows} player games | {old_sponsor_rows} sponsor games\n\n"
            "**TARGET (Will receive stats)**\n"
            f"{new_member.display_name} (`{new_member.id}`)\n\n"
            "Type **MIGRATE** to confirm\nType **CANCEL** to abort\n(Times out in 30s)"
        )
        await ctx.send(preview)

        def confirm_check(m):
            return m.author == ctx.author and m.channel == ctx.channel and m.content.upper() in ["MIGRATE", "CANCEL"]

        try:
            reply = await self.bot.wait_for("message", check=confirm_check, timeout=30)
            if reply.content.upper() == "CANCEL":
                await ctx.send("❌ Migration cancelled.")
                return
        except asyncio.TimeoutError:
            await ctx.send("⌛ Migration confirmation timed out.")
            return

        db.migrate_account_by_id(old_id, new_member.id, new_member.display_name)
        await ctx.send(f"✅ Migration complete → **{new_member.display_name}** now owns old stats.")

    @lib.command(name="mergeaccount")
    async def mergeaccount(self, ctx, source_input: str, target_input: str):
        """Merge two accounts. Source stats will be absorbed into target."""
        db = self.db

        async def resolve_account(user_input, label):
            if ctx.message.mentions:
                for m in ctx.message.mentions:
                    if user_input in [m.mention, str(m.id)]:
                        return m.id, m.display_name
            if user_input.isdigit():
                return int(user_input), f"User-{user_input}"
            matches = db.find_accounts_by_name(user_input)
            if not matches:
                await ctx.send(f"❌ No matches found for `{user_input}`")
                return None, None
            if len(matches) == 1:
                return matches[0][0], matches[0][1]
            msg = f"🔎 Multiple matches for **{label}** `{user_input}`:\n\n"
            for i, (pid, pname) in enumerate(matches[:10], 1):
                msg += f"{i}. **{pname}** ({pid})\n"
            msg += "\nReply with the number."
            await ctx.send(msg)

            def check(m):
                return m.author == ctx.author and m.channel == ctx.channel and m.content.isdigit()

            try:
                reply = await self.bot.wait_for("message", check=check, timeout=30)
                idx = int(reply.content) - 1
                if 0 <= idx < len(matches):
                    return matches[idx][0], matches[idx][1]
            except Exception:
                pass
            await ctx.send("❌ Selection failed.")
            return None, None

        source_id, source_name = await resolve_account(source_input, "SOURCE")
        if not source_id:
            return

        target_id, target_name = await resolve_account(target_input, "TARGET")
        if not target_id:
            return

        if source_id == target_id:
            await ctx.send("❌ Source and target accounts are the same.")
            return

        src_player, src_sponsor = db.get_account_stat_counts(source_id)
        tgt_player, tgt_sponsor = db.get_account_stat_counts(target_id)

        button_preview = (
            "⚠️ **MERGE CONFIRMATION** ⚠️\n\n"
            "**SOURCE (Will be absorbed)**\n"
            f"{source_name} (`{source_id}`)\n"
            f"{src_player} player games | {src_sponsor} sponsor games\n\n"
            "**TARGET (Will keep everything)**\n"
            f"{target_name} (`{target_id}`)\n"
            f"{tgt_player} player games | {tgt_sponsor} sponsor games\n\n"
            "Click **✔ Yes** to proceed, or **❌ No** to cancel."
        )
        view = MigrateConfirmView(ctx)
        msg = await ctx.send(button_preview, view=view)
        await view.wait()

        if view.value is None:
            await msg.edit(content="⌛ Merge confirmation timed out.", view=None)
            return
        if not view.value:
            await msg.edit(content="❌ Merge cancelled.", view=None)
            return

        await msg.edit(view=None)

        preview = (
            "⚠️ **MERGE CONFIRMATION** ⚠️\n\n"
            "**SOURCE (Will be absorbed)**\n"
            f"{source_name} (`{source_id}`)\n"
            f"{src_player} player games | {src_sponsor} sponsor games\n\n"
            "**TARGET (Will keep everything)**\n"
            f"{target_name} (`{target_id}`)\n"
            f"{tgt_player} player games | {tgt_sponsor} sponsor games\n\n"
            "Type **MERGE** to confirm\nType **CANCEL** to abort\n(Times out in 30s)"
        )
        await ctx.send(preview)

        def confirm_check(m):
            return m.author == ctx.author and m.channel == ctx.channel and m.content.upper() in ["MERGE", "CANCEL"]

        try:
            reply = await self.bot.wait_for("message", check=confirm_check, timeout=30)
            if reply.content.upper() == "CANCEL":
                await ctx.send("❌ Merge cancelled.")
                return
        except asyncio.TimeoutError:
            await ctx.send("⌛ Merge confirmation timed out.")
            return

        try:
            db.merge_accounts(source_id, target_id, target_name)
            await ctx.send(f"✅ Merge complete!\nMoved all stats from **{source_name}** → **{target_name}**")
        except Exception as e:
            await ctx.send("❌ Merge failed. Contact admin.")
            print("Merge error:", e)

    @lib.command(name="syncname")
    async def lib_syncname(self, ctx, member: discord.Member, scope: str = "both"):
        """
        Sync stored name for a single account.

        Usage:
        .lib syncname @User
        .lib syncname @User player
        .lib syncname @User sponsor
        .lib syncname @User both
        """
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        scope = scope.lower()
        include_player = scope in ("player", "both")
        include_sponsor = scope in ("sponsor", "both")

        if not include_player and not include_sponsor:
            await ctx.send("❌ Scope must be one of: `player`, `sponsor`, `both`.")
            return

        updated_player, updated_sponsor = self.db.sync_account_name(
            member.id, member.display_name,
            include_player=include_player, include_sponsor=include_sponsor,
        )

        if updated_player == 0 and updated_sponsor == 0:
            await ctx.send(f"ℹ️ No stored stats found for **{member.display_name}** (by player_id / sponsor_id).")
            return

        parts = []
        if include_player:
            parts.append(f"{updated_player} player rows")
        if include_sponsor:
            parts.append(f"{updated_sponsor} sponsor rows")

        await ctx.send(f"✅ Synced stored name for **{member.display_name}** across {', '.join(parts)}.")

    @lib.command(name="bulksyncnames")
    async def lib_bulksyncnames(self, ctx):
        """Bulk-sync stored names for all known accounts using their current Discord display names."""
        if not self.is_librarian(ctx.author.id):
            await ctx.send("❌ You don't have permission!")
            return

        all_ids = self.db.get_all_account_ids()
        if not all_ids:
            await ctx.send("ℹ️ No accounts with stored IDs were found to sync.")
            return

        await ctx.send(
            f"⚠️ This will sync stored names for all known accounts in this server.\n"
            f"Total IDs detected: **{len(all_ids)}**\n\n"
            "Type **CONFIRM** to proceed or **CANCEL** to abort. (30s timeout)"
        )

        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel and m.content.upper() in ["CONFIRM", "CANCEL"]

        try:
            reply = await self.bot.wait_for("message", check=check, timeout=30)
            if reply.content.upper() == "CANCEL":
                await ctx.send("❌ Bulk sync cancelled.")
                return
        except asyncio.TimeoutError:
            await ctx.send("⌛ Bulk sync confirmation timed out.")
            return

        total_player_updates = total_sponsor_updates = missing_members = 0

        for discord_id in all_ids:
            try:
                member = ctx.guild.get_member(discord_id) or await ctx.guild.fetch_member(discord_id)
            except Exception:
                member = None

            if not member:
                missing_members += 1
                continue

            up, us = self.db.sync_account_name(discord_id, member.display_name)
            total_player_updates += up
            total_sponsor_updates += us

        msg = (
            f"✅ Bulk name sync complete.\n"
            f"Updated **{total_player_updates}** player rows and **{total_sponsor_updates}** sponsor rows.\n"
        )
        if missing_members:
            msg += f"⚠️ {missing_members} IDs were not found in this server (users may have left or never joined)."

        await ctx.send(msg)

    @lib.command(name="help")
    async def lib_help(self, ctx):
        """Display help."""
        embed = discord.Embed(
            title="📚 Game Library — Help",
            description="Browse roles, view stats, manage library.",
            color=EMBED_COLOR,
        )

        embed.add_field(name="🔍 Browse & Search", value=(
            "**`.lib`**\nOpen interactive game browser\n\n"
            "**`.lib search`**\nInteractive fuzzy search (roles, players, sponsors)\n\n"
            "**`.lib search <role name>`**\nFuzzy role search across all games\n\n"
            "**`.lib search <game#>`**\nJump directly to a game\n\n"
            "**`.lib search <game#> <role name>`**\nSearch within a specific game\n\n"
            "**`.lib idsearch <game#> <role_id>`**\nJump directly to a role by ID\n\n"
            "**`.lib searchos <name or @ping>`**\nSearch games overseered by a specific person\n\n"
            "**`.lib summary <game#>`**\nShow game summary + team pie chart"
        ), inline=False)

        embed.add_field(name="📊 Statistics", value=(
            "**`.stats`** or **`.stats @player`**\nView player statistics including ⭐ MVPs\n\n"
            "**`.statsos <name or @ping>`**\nView overseer stats (team winrates)\n\n"
            "**`.winrate`**\nView overall team winrates"
        ), inline=False)

        if self.is_librarian(ctx.author.id):
            embed.add_field(name="🔧 Role Management", value=(
                "**`.lib add <role_name> <team> [@player] [@sponsor]`**\nAdd a role (reply for description)\n\n"
                "**`.lib edit <field> <game#> <role_id> <value>`**\n"
                "Edit: team, role_name, player_name, player_id,\n"
                "sponsor_name, sponsor_id, description1-4, win, count, **mvp**\n\n"
                "**`.lib delete <game#> <role_id>`**\nDelete a role"
            ), inline=False)

            embed.add_field(name="🎮 Game Control", value=(
                "**`.lib edit gamecount <game#> <0|1>`**\nInclude/exclude game from stats\n\n"
                "**`.lib setwin <game#> <team> [team2]...`**\nSet winning team(s)\n\n"
                "**`.lib deletegame <game#>`**\nDelete entire game\n\n"
                "**`.lib add host @player1 [@player2...]`**\nAdd host(s) to this game (max 5)\n\n"
                "**`.lib remove host @player`**\nRemove a host from this game"
            ), inline=False)

            embed.add_field(name="👤 Account Tools", value=(
                "**`.lib migrateaccount <old_name|old_id> @new_user`**\nMove stats to a new account (with preview)\n\n"
                "**`.lib mergeaccount <source> <target>`**\nMerge two accounts (confirmation required)\n\n"
                "**`.lib syncname @user [player|sponsor|both]`**\nSync stored name for a single account\n\n"
                "**`.lib bulksyncnames`**\nBulk-sync stored names for all known accounts"
            ), inline=False)

        team_info = " • ".join([f"**{id}** = {name}" for id, name in TEAMS.items()])
        embed.add_field(name="🎯 Team IDs", value=team_info, inline=False)
        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # Standalone commands
    # -------------------------------------------------------------------------

    @commands.has_permissions(administrator=True)
    @commands.command(name="missingids")
    async def missing_ids(self, ctx):
        """Show players missing Discord IDs with pagination."""
        if not self.db.get_all_games():
            await ctx.send("❌ The library is empty! No games have been recorded yet.")
            return
        missing = self.db.get_players_missing_ids()

        if not missing:
            await ctx.send("✅ All players have IDs assigned.")
            return

        view = MissingIDPageView(self, missing, page=0)
        embed = self.generate_missingid_embed(view.visible_names, 0, view.max_page)
        await ctx.send(embed=embed, view=view)

    @commands.command(name="stats")
    async def stats(self, ctx, *, member_input: str = None):
        """View player stats — Usage: .stats or .stats @player or .stats PlayerName"""
        if ctx.guild is None:
            return await ctx.send("This command is not available in DMs.")
        member = None

        if not member_input:
            member = ctx.author
        else:
            mention_match = re.search(r"<@!?(\d+)>", member_input)
            if mention_match:
                try:
                    member = await ctx.guild.fetch_member(int(mention_match.group(1)))
                except Exception:
                    member = None

        if not member and member_input:
            lowered = member_input.lower()
            for m in ctx.guild.members:
                if m.display_name.lower() == lowered or m.name.lower() == lowered:
                    member = m
                    break

        if not member and member_input:
            matches = self.db.find_accounts_by_name(member_input)

            if len(matches) == 0:
                await ctx.send("❌ No player found with that name.")
                return

            if len(matches) > 1:
                msg = "⚠️ Multiple matches found. Reply with number:\n\n"
                for i, (pid, pname) in enumerate(matches, start=1):
                    msg += f"**{i}.** {pname} (`{pid}`)\n"
                await ctx.send(msg)

                def check(m):
                    return m.author == ctx.author and m.channel == ctx.channel and m.content.isdigit()

                try:
                    reply = await self.bot.wait_for("message", check=check, timeout=30)
                    choice = int(reply.content)
                    if choice < 1 or choice > len(matches):
                        await ctx.send("❌ Invalid selection.")
                        return
                    chosen_id, chosen_name = matches[choice - 1]
                except asyncio.TimeoutError:
                    await ctx.send("⌛ Timed out.")
                    return
            else:
                chosen_id, chosen_name = matches[0]

            class FakeMember:
                def __init__(self, id, name, avatar):
                    self.id = id
                    self.display_name = name
                    self.display_avatar = avatar

            member = FakeMember(chosen_id, chosen_name, ctx.author.display_avatar)

        if not member:
            await ctx.send("❌ Could not resolve player.")
            return

        stats = self.db.get_player_stats(member.id)

        if stats["total_participations"] == 0:
            await ctx.send(f"❌ No statistics found for {member.display_name}!")
            return

        embed = discord.Embed(title=f"📊 {member.display_name}", color=EMBED_COLOR)
        embed.set_thumbnail(url=member.display_avatar.url)

        first_game_num, first_game_name = self.db.get_first_game_played(member.id)
        first_game_line = (
            f"**First Game:** {first_game_num} — {first_game_name}\n"
            if first_game_num
            else "**First Game:** Unknown\n"
        )

        games_list = self.db.get_games_played(member.id)
        if len(games_list) >= 2:
            gaps = [games_list[i + 1] - games_list[i] for i in range(len(games_list) - 1)]
            avg_gap = sum(gaps) / len(gaps)
            total_from_start = max(games_list) - min(games_list) + 1
            participation_after_join = (len(games_list) / total_from_start) * 100
            avg_gap_line = f"**Avg Gap:** {avg_gap:.2f} games\n**Participation After Joining:** {participation_after_join:.1f}%\n"
        else:
            avg_gap_line = "**Avg Gap:** Not enough data\n"

        top_allies = self.db.get_top_allies2(member.id)
        ally_text = (
            "".join(f"• **{pname}** — {wr * 100:.1f}% WR ({wins}W / {games}G)\n"
                    for pid, pname, wins, games, wr in top_allies)
            or "*No strong allies found.*"
        )

        worst_allies = self.db.get_worst_allies2(member.id)
        worst_text = (
            "".join(f"• **{pname}** — {wr * 100:.1f}% WR ({wins}W / {games}G)\n"
                    for pid, pname, wins, games, wr in worst_allies)
            or "*No cursed alliances detected.*"
        )

        top_nemeses = self.db.get_top_nemeses2(member.id)
        nem_text = (
            "".join(f"• **{pname}** — {lr * 100:.1f}% Loss ({losses}L / {games}G)\n"
                    for pid, pname, losses, games, lr in top_nemeses)
            or "*No strong nemeses found.*"
        )

        overall = first_game_line + avg_gap_line
        overall += f"**Games:** {stats['games_as_player']} played · {stats['games_as_sponsor']} sponsored\n"
        overall += f"**Wins:** {stats['wins_as_player']}W (player) · {stats['wins_as_sponsor']}W (sponsor)\n"
        overall += f"**Winrate:** {stats['winrate']:.1f}% · **Participations:** {stats['total_participations']} ({stats['participation_rate']:.1f}%)\n"
        overall += f"**Village WS:** {stats.get('longest_winstreak', 0)}"

        embed.add_field(name="📈 Overall", value=overall, inline=False)

        # MVP breakdown field
        total_mvps = stats.get("total_mvps", 0)
        mvp_parts = []
        if stats.get("village_mvps", 0): mvp_parts.append(f"🏘️ Village: {stats['village_mvps']}")
        if stats.get("evil_mvps", 0):   mvp_parts.append(f"😈 Evil: {stats['evil_mvps']}")
        if stats.get("rk_mvps", 0):     mvp_parts.append(f"🔪 RK: {stats['rk_mvps']}")
        if stats.get("neutral_mvps", 0):mvp_parts.append(f"⚖️ Neutral: {stats['neutral_mvps']}")
        mvp_value = f"**Total:** ⭐ {total_mvps}\n" + ("\n".join(mvp_parts) if mvp_parts else "*No team breakdown*")
        embed.add_field(name="⭐ MVPs", value=mvp_value, inline=True)

        embed.add_field(
            name="📊 Streaks",
            value=(
                f"Best: {stats['ws']}W / {stats['ls']}L\n"
                f"Now: +{stats['cws']} / -{stats['cls']}\n"
                f"Form: {stats['form'] or '—'}"
            ),
            inline=True,
        )

        for team_name, team_data in stats["team_stats"].items():
            if team_data["total"] > 0 and team_name != "Bonus/Extra":
                team_winrate = team_data["wins"] / team_data["total"] * 100
                embed.add_field(
                    name=team_name,
                    value=f"{team_data['wins']}W/{team_data['total']}G ({team_winrate:.0f}%)",
                    inline=True,
                )

        embed.add_field(name="🟦 Top 5 Allies", value=ally_text, inline=False)
        embed.add_field(name="🟥 Top 5 Nemeses", value=nem_text, inline=False)
        embed.add_field(name="☠️ Worst Allies", value=worst_text, inline=False)
        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)

        await ctx.send(embed=embed, view=StatsView(self.db, member))

    async def _resolve_overseer_input(self, ctx, member_input: str):
        """Resolve ping, username, or nickname to (sponsor_name, avatar_url).
        Returns (None, None) and sends an error message if unresolvable."""
        member = None
        if ctx.guild:
            mention_match = re.search(r"<@!?(\d+)>", member_input)
            if mention_match:
                try:
                    member = await ctx.guild.fetch_member(int(mention_match.group(1)))
                except Exception:
                    member = None

            if not member:
                lowered = member_input.strip().lower()
                for m in ctx.guild.members:
                    if m.display_name.lower() == lowered or m.name.lower() == lowered:
                        member = m
                        break

        if member:
            db_name = self.db.get_host_name_by_id(member.id)
            if db_name:
                return db_name, member.display_avatar.url
            return member_input.strip(), member.display_avatar.url

        return member_input.strip(), None

    @commands.command(name="statsos")
    async def statsos(self, ctx, *, member_input: str = None):
        """View overseer stats — Usage: .statsos, .statsos <name>, or .statsos @ping"""
        if not member_input:
            db_name = self.db.get_host_name_by_id(ctx.author.id)
            if not db_name:
                await ctx.send("❌ You don't have any overseer stats on record.")
                return
            sponsor_name = db_name
            avatar_url = ctx.author.display_avatar.url
        else:
            sponsor_name, avatar_url = await self._resolve_overseer_input(ctx, member_input)
            if not sponsor_name:
                return

        stats = self.db.get_overseer_stats(sponsor_name)

        if not stats or stats["total_games"] == 0:
            fuzzy = self.db.search_hosts_fuzzy(sponsor_name)
            if len(fuzzy) == 1:
                sponsor_name = fuzzy[0]
                stats = self.db.get_overseer_stats(sponsor_name)
            elif len(fuzzy) > 1:
                matches = "\n".join(f"**{i+1}.** {n}" for i, n in enumerate(fuzzy[:10]))
                await ctx.send(f"❌ No overseer stats found for '{sponsor_name}'.\n\nDid you mean:\n{matches}")
                return

        if not stats or stats["total_games"] == 0:
            await ctx.send(f"❌ No overseer stats found for '{sponsor_name}'!")
            return

        history = self.db.get_overseer_game_history(sponsor_name)

        view = OverseerStatsView(self.db, stats, history, sponsor_name, avatar_url)
        await ctx.send(embed=view.get_embed(), view=view)

    async def _run_gamesearch(self, ctx, query: str | None, no_neutrals: bool = False):
        """Shared backend for `.gamesearch` / `.gamesearchn`."""
        if ctx.guild is None:
            return await ctx.send("This command is not available in DMs.")
        if not query:
            await ctx.send(GAME_SEARCH_USAGE)
            return

        terms, error = parse_game_search_query(query)
        if error:
            await ctx.send(error)
            return

        await ctx.typing()
        games = self.db.get_all_game_summaries()
        if not games:
            await ctx.send("❌ No games recorded in the library yet!")
            return

        results = [
            game for game in games
            if evaluate_game_search(terms, game, no_neutrals=no_neutrals)
        ]
        if not results:
            await ctx.send(
                "❌ **No games matched your query.**\n\n"
                f"**Query:** `{query}`\n\n"
                "Tip: use `.winrate` or `.lib` to browse what the library contains."
            )
            return

        view = GameSearchResultView(results, query, no_neutrals=no_neutrals)
        await ctx.send(embed=view.build_embed(), view=view)

    @commands.command(name="gamesearch")
    async def gamesearch(self, ctx, *, query: str = None):
        """Search past games by team stats, outcomes & role counts — Usage: .gamesearch <team> > <pct>% / <team> Win|Lose / <var> > <count> (vars: VillageCount, EvilCount, RKCount, NeutralCount, Players)"""
        await self._run_gamesearch(ctx, query)

    @commands.command(name="gamesearchn")
    async def gamesearchn(self, ctx, *, query: str = None):
        """Search past games with percentages excluding Neutral roles (role counts unchanged) — Usage: .gamesearchn <team> > <pct>% / <team> Win|Lose / <var> > <count>"""
        await self._run_gamesearch(ctx, query, no_neutrals=True)

    @commands.command(name="winrate")
    async def winrate(self, ctx):
        """View overall team winrates."""
        stats = self.db.get_winrate_stats()
        embed = discord.Embed(
            title="📊 Team Winrate Statistics",
            description="Overall performance across all games",
            color=EMBED_COLOR,
        )
        for team_name, data in stats.items():
            embed.add_field(
                name=team_name,
                value=f"**Games:** {data['total']}\n"
                      f"**Split:** {data['wins']}/{data['total_games']}\n"
                      f"**Wins:** {data['wins']}\n"
                      f"**Winrate:** {data['winrate']:.1f}%",
                inline=True,
            )
        embed.set_footer(text=EMBED_FOOTER_TEXT, icon_url=EMBED_FOOTER_ICON)
        await ctx.send(embed=embed, view=TeamWinsView(self.db))

    async def _send_pair_relations(self, ctx, left, right):
        """Relations embed + shared-games dropdown for any pair of players."""
        if left.id == right.id:
            await ctx.send("❌ Pick two different players.")
            return

        same_wins, same_games, diff_games, my_wins, their_wins = self.db.get_relation_between(
            left.id, right.id
        )
        if same_games == 0 and diff_games == 0:
            await ctx.send(
                f"❌ No relation data found between {left.display_name} and {right.display_name}!"
            )
            return

        lines = []
        if same_games:
            wr = same_wins / same_games * 100
            lines.append(
                f"**Allies** — {same_games} game{'s' if same_games != 1 else ''} together: "
                f"**{same_wins}W** ({wr:.1f}%)"
            )
        if diff_games:
            left_wr = my_wins / diff_games * 100
            lines.append(
                f"**Opponents** — {diff_games} game{'s' if diff_games != 1 else ''} against each other: "
                f"**{left.display_name}** {my_wins}W / **{right.display_name}** {their_wins}W "
                f"({left_wr:.1f}%)"
            )
        embed = discord.Embed(
            title=f"Relations: {left.display_name} ⇄ {right.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        shared = self.db.get_shared_games(left.id, right.id)
        if shared:
            view = SharedGamesView(self.db, left.display_name, right.display_name, shared)
            await ctx.send(embed=embed, view=view)
        else:
            await ctx.send(embed=embed)

    @commands.command(name="relations")
    async def relations(self, ctx, member: discord.Member = None, member2: discord.Member = None):
        """View relations between two players, or your own allies, worst allies, and nemeses.

        Usage: `.relations` | `.relations [@player]` | `.relations [@playerA] [@playerB]`
        """
        if member2 is not None:
            if member is None:
                await ctx.send("❌ Usage: `.relations [@playerA] [@playerB]`")
                return
            left, right = member, member2
        elif member is not None and member.id != ctx.author.id:
            left, right = ctx.author, member
        else:
            left = right = None

        if left is not None:
            await self._send_pair_relations(ctx, left, right)
            return

        member = ctx.author

        allies = self.db.get_all_allies2(member.id)
        worst_allies = self.db.get_all_worst_allies2(member.id)
        nemeses = self.db.get_all_nemeses2(member.id)

        if not allies and not worst_allies and not nemeses:
            await ctx.send(f"❌ No relation data found for {member.display_name}!")
            return

        def format_rows(rows, is_loss=False):
            return [(x[1], f"{x[2]}{'L' if is_loss else 'W'} / {x[3]}G", f"{x[4]*100:.1f}") for x in rows]

        view = RelationsView(
            ctx=ctx,
            player=member.display_name,
            allies=format_rows(allies),
            worst=format_rows(worst_allies),
            nemesis=format_rows(nemeses, is_loss=True)
        )
        
        embed = view.build_embed(f"Allies of {member.display_name}", view.allies)
        await ctx.send(embed=embed, view=view)


async def setup(bot):
    await bot.add_cog(GameLibrary(bot))
