"""All geography games in one cog. Answers are typed, not chosen from options.

Prefix commands (public, in the channel):

* `.geoquiz [flags|capitals|countries|continents] [rounds] [language]`: type the answer
  as a message. Only the player who started the quiz can answer.
* `.higherlower [population|area]` (alias `.hilo`): reply `higher` or `lower`.

Slash commands (private, answers hidden): each question has an "Answer" button that
opens a text box. Only you see the question and your result.

* `/geodaily`: one shared puzzle per day, scored. A spoiler-free grid is posted publicly.
* `/geoquiz`: personal practice round, not scored.
* `/geoleaderboard`: public leaderboard for the server.
* `/flagpie`: name the country from a colour pie chart drawn from flag colour shares.

Data sources (see each folder's NOTICE.md):

* `assets/games/quizzity/geodata/`: country names and capitals (MIT, quizzity; capitals from GeoNames, CC BY 4.0).
* `assets/games/wikidata/`: population, area, continent and translated labels (CC0, Wikidata).
* `assets/games/shaheeilyas/pie_data.json`: flag colour shares (CC BY-NC 3.0, Shahee Ilyas).

Charts are drawn here with matplotlib. No images from the sources are reused.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import io
import json
import random
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import discord
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from discord import app_commands  # noqa: E402
from discord.ext import commands  # noqa: E402

# ---------------------------------------------------------------------------
# Constants and paths
# ---------------------------------------------------------------------------

QUESTION_TIMEOUT = 20          # seconds per prefix-game question or streak turn
ANSWER_TIMEOUT = 60            # seconds per slash-game question
MAX_ROUNDS = 10
DEFAULT_ROUNDS = 5
GEOQUIZ_CATEGORIES = ("flags", "capitals", "countries", "continents")
HIGHERLOWER_METRICS = ("population", "area")
LANGUAGES = ("en", "es", "fr", "it", "ko", "de", "pt")

DAILY_QUESTIONS = 10
DAILY_CATEGORIES = ("flags", "capitals", "countries", "continents")
PRACTICE_MAX_ROUNDS = 10
LEADERBOARD_SIZE = 10
PIE_MIN_SLICES = 2
FUZZY_THRESHOLD = 0.85         # similarity for typos in names of 6+ letters

CORRECT = "correct"
WRONG = "wrong"
TIMEOUT = "timeout"
_GRID_SYMBOL = {CORRECT: "🟩", WRONG: "🟥", TIMEOUT: "⬛"}

_DATA_ROOT = Path(__file__).resolve().parent.parent / "assets" / "games"
_GEODATA_DIR = _DATA_ROOT / "quizzity" / "geodata"
_STATS_PATH = _DATA_ROOT / "wikidata" / "countries.json"
_LABELS_PATH = _DATA_ROOT / "wikidata" / "labels.json"
_PIE_DATA_PATH = _DATA_ROOT / "shaheeilyas" / "pie_data.json"
_DB_PATH = Path(__file__).resolve().parent.parent / "geo_scores.sqlite3"


# ---------------------------------------------------------------------------
# Country data
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Country:
    name: str
    iso: str  # ISO 3166-1 alpha-2
    capital: str
    continent: str = ""
    population: int | None = None
    area_km2: float | None = None


def load_countries(
    countries_path: Path = _GEODATA_DIR / "countries.json",
    capitals_path: Path = _GEODATA_DIR / "cities-capitals.json",
) -> tuple[Country, ...]:
    """Pair each country name with its capital.

    Countries without a capital are skipped, and so is any capital already used
    by an earlier country, so every capital in the result is unique.
    """
    names = json.loads(Path(countries_path).read_text(encoding="utf-8"))
    cities = json.loads(Path(capitals_path).read_text(encoding="utf-8"))

    capital_by_iso: dict[str, str] = {}
    for entry in cities:
        capital_by_iso.setdefault(entry["country"].upper(), entry["name"])

    countries: list[Country] = []
    used_capitals: set[str] = set()
    for iso, name in names.items():
        iso = iso.upper()
        capital = capital_by_iso.get(iso)
        if not capital or capital in used_capitals:
            continue
        used_capitals.add(capital)
        countries.append(Country(name=name, iso=iso, capital=capital))
    return tuple(countries)


def load_stats(path: Path = _STATS_PATH) -> dict[str, dict]:
    try:
        records = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {r["iso"].upper(): r for r in records}


def with_stats(countries: tuple[Country, ...], stats: dict[str, dict]) -> tuple[Country, ...]:
    enriched = []
    for c in countries:
        s = stats.get(c.iso)
        if s:
            c = replace(
                c,
                continent=s.get("continent") or "",
                population=s.get("population"),
                area_km2=s.get("area_km2"),
            )
        enriched.append(c)
    return tuple(enriched)


def load_labels(path: Path = _LABELS_PATH) -> dict[str, dict[str, dict[str, str]]]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


COUNTRIES: tuple[Country, ...] = with_stats(load_countries(), load_stats())
LABELS = load_labels()


def country_name(country: Country, lang: str = "en") -> str:
    if lang == "en":
        return country.name
    return LABELS.get(country.iso, {}).get(lang, {}).get("country") or country.name


def capital_name(country: Country, lang: str = "en") -> str:
    if lang == "en":
        return country.capital
    return LABELS.get(country.iso, {}).get(lang, {}).get("capital") or country.capital


def flag_emoji(iso: str) -> str:
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso.upper())


# ---------------------------------------------------------------------------
# Typed answers
# ---------------------------------------------------------------------------

def normalize_answer(text: str) -> str:
    """Lower-case, strip accents and punctuation, drop a leading 'the', collapse spaces."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = stripped.lower().replace("&", " and ")
    cleaned = "".join(ch if ch.isalnum() else " " for ch in lowered)
    words = cleaned.split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def match_answer(guess: str, answer: str) -> bool:
    """True if `guess` matches `answer`, allowing small typos for longer names."""
    g = normalize_answer(guess)
    a = normalize_answer(answer)
    if not g:
        return False
    if g == a:
        return True
    if len(a) < 6:
        return False
    return difflib.SequenceMatcher(None, g, a).ratio() >= FUZZY_THRESHOLD


# ---------------------------------------------------------------------------
# Typed questions (prefix quiz, /geodaily, /geoquiz)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Question:
    prompt: str
    answer: str


def build_question(category: str, country: Country, lang: str = "en") -> Question:
    """A typed question about `country`."""
    if category == "flags":
        return Question(
            prompt=f"Which country does this flag belong to?\n{flag_emoji(country.iso)}",
            answer=country_name(country, lang),
        )
    if category == "capitals":
        return Question(
            prompt=f"What is the capital of **{country_name(country, lang)}**?",
            answer=capital_name(country, lang),
        )
    if category == "countries":
        return Question(
            prompt=f"Which country has the capital **{capital_name(country, lang)}**?",
            answer=country_name(country, lang),
        )
    if category == "continents":
        if not country.continent:
            raise ValueError(f"{country.name} has no continent data")
        return Question(
            prompt=f"Which continent is **{country_name(country, lang)}** in?",
            answer=country.continent,
        )
    raise ValueError(f"unknown category: {category!r}")


def make_quiz(category: str, rounds: int, rng: random.Random | None = None,
              countries=COUNTRIES, lang: str = "en") -> list[Question]:
    rng = rng or random.Random()
    if category == "continents":
        countries = tuple(c for c in countries if c.continent)
    chosen = rng.sample(list(countries), rounds)
    return [build_question(category, c, lang) for c in chosen]


GEO_COLOR = 0x3498DB
CORRECT_COLOR = 0x57F287
WRONG_COLOR = 0xED4245
NEUTRAL_COLOR = 0x95A5A6


def question_embed(index: int, total: int, question: Question, timeout: int = ANSWER_TIMEOUT) -> discord.Embed:
    embed = discord.Embed(description=f"**{question.prompt}**", color=GEO_COLOR)
    embed.set_footer(text=f"Question {index} of {total} • {timeout}s to answer")
    return embed


def result_embed(text: str, color: int) -> discord.Embed:
    return discord.Embed(description=text, color=color)


def summary_embed(correct: int, total: int, grid: str = "", note: str | None = None) -> discord.Embed:
    embed = discord.Embed(title="🏁 Quiz complete", description=grid or None, color=GEO_COLOR)
    embed.add_field(name="Score", value=f"{correct}/{total}")
    embed.add_field(name="Wrong", value=str(total - correct))
    if note:
        embed.set_footer(text=note)
    return embed


def parse_geoquiz_args(raw: str) -> tuple[str, int, str]:
    """Parse `[category] [rounds] [language]`. Raises ValueError with a user-facing message."""
    category = "flags"
    rounds = DEFAULT_ROUNDS
    lang = "en"
    for part in raw.split():
        token = part.lower()
        if token in GEOQUIZ_CATEGORIES:
            category = token
        elif token in LANGUAGES:
            lang = token
        elif part.isdigit():
            rounds = int(part)
        else:
            raise ValueError(
                f"Unknown option `{part}`. Use a category "
                f"({', '.join(f'`{c}`' for c in GEOQUIZ_CATEGORIES)}), a language "
                f"({', '.join(f'`{l}`' for l in LANGUAGES)}) and/or a number of rounds."
            )
    if not 1 <= rounds <= MAX_ROUNDS:
        raise ValueError(f"Rounds must be between 1 and {MAX_ROUNDS}.")
    return category, rounds, lang


# ---------------------------------------------------------------------------
# Higher or lower
# ---------------------------------------------------------------------------

def parse_higherlower_args(raw: str) -> str:
    parts = raw.split()
    if not parts:
        return "population"
    if len(parts) == 1 and parts[0].lower() in HIGHERLOWER_METRICS:
        return parts[0].lower()
    raise ValueError("Use `.higherlower population` or `.higherlower area`.")


def metric_value(country: Country, metric: str) -> float | None:
    return country.population if metric == "population" else country.area_km2


def pick_pair(pool, metric: str, rng: random.Random, exclude: Country | None = None):
    eligible = [c for c in pool if metric_value(c, metric) is not None]
    reference = exclude if exclude is not None else rng.choice(eligible)
    challenger = rng.choice([c for c in eligible if c.iso != reference.iso])
    return reference, challenger


def guess_is_correct(reference_value: float, challenger_value: float, guess: str) -> bool:
    if challenger_value == reference_value:
        return True
    actual = "higher" if challenger_value > reference_value else "lower"
    return guess == actual


def parse_guess(text: str) -> str | None:
    word = text.strip().lower()
    return word if word in ("higher", "lower") else None


def format_metric(value: float, metric: str) -> str:
    if metric == "population":
        return f"{int(value):,} people"
    return f"{value:,.0f} km²"


# ---------------------------------------------------------------------------
# Daily puzzle, sessions and results
# ---------------------------------------------------------------------------

def daily_quiz(day: dt.date, countries=COUNTRIES) -> list[Question]:
    """The same questions for everyone on `day`. Deterministic for a given date."""
    rng = random.Random(f"geodaily-{day.isoformat()}")
    picks = rng.sample(list(countries), DAILY_QUESTIONS)
    quiz = []
    for i, country in enumerate(picks):
        category = DAILY_CATEGORIES[i % len(DAILY_CATEGORIES)]
        if category == "continents" and not country.continent:
            category = "flags"
        quiz.append(build_question(category, country))
    return quiz


def result_grid(marks: list[str]) -> str:
    return "".join(_GRID_SYMBOL[m] for m in marks)


def current_streak(days: list[dt.date]) -> int:
    unique = sorted(set(days), reverse=True)
    if not unique:
        return 0
    streak = 1
    for previous, current in zip(unique, unique[1:]):
        if previous - current == dt.timedelta(days=1):
            streak += 1
        else:
            break
    return streak


@dataclass
class Session:
    user_id: int
    user_name: str
    guild_id: int | None
    channel: discord.abc.Messageable | None
    questions: list[Question]
    scored: bool
    index: int = 0
    marks: list[str] = field(default_factory=list)
    last_interaction: discord.Interaction | None = None
    day: dt.date | None = None
    attachment_png: bytes | None = None

    @property
    def done(self) -> bool:
        return self.index >= len(self.questions)

    @property
    def current(self) -> Question:
        return self.questions[self.index]

    @property
    def correct(self) -> int:
        return self.marks.count(CORRECT)

    @property
    def wrong(self) -> int:
        return len(self.marks) - self.correct

    def record(self, outcome: str) -> None:
        self.marks.append(outcome)
        self.index += 1


@contextmanager
def _db(path: Path) -> Iterator[sqlite3.Connection]:
    """Connection that commits on success and is always closed."""
    conn = sqlite3.connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(path: Path) -> None:
    with _db(path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS daily_results (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                user_name TEXT NOT NULL,
                day TEXT NOT NULL,
                correct INTEGER NOT NULL,
                wrong INTEGER NOT NULL,
                grid TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id, day)
            )"""
        )


def has_played(path: Path, guild_id: int, user_id: int, day: dt.date) -> str | None:
    with _db(path) as conn:
        row = conn.execute(
            "SELECT grid FROM daily_results WHERE guild_id=? AND user_id=? AND day=?",
            (guild_id, user_id, day.isoformat()),
        ).fetchone()
    return row[0] if row else None


def save_result(path: Path, guild_id: int, user_id: int, user_name: str,
                day: dt.date, correct: int, wrong: int, grid: str) -> None:
    """Save a day's result. An empty grid is the placeholder written when a game starts."""
    with _db(path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO daily_results VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, user_name, day.isoformat(), correct, wrong, grid),
        )


def leaderboard_rows(path: Path, guild_id: int) -> list[dict]:
    with _db(path) as conn:
        rows = conn.execute(
            "SELECT user_id, user_name, day, correct, wrong FROM daily_results "
            "WHERE guild_id=? AND grid != ''",
            (guild_id,),
        ).fetchall()

    players: dict[int, dict] = {}
    for user_id, name, day, correct, wrong in rows:
        p = players.setdefault(user_id, {"name": name, "correct": 0, "wrong": 0, "days": []})
        p["name"] = name
        p["correct"] += correct
        p["wrong"] += wrong
        p["days"].append(dt.date.fromisoformat(day))

    board = []
    for p in players.values():
        total = p["correct"] + p["wrong"]
        board.append({
            "name": p["name"],
            "correct": p["correct"],
            "accuracy": p["correct"] / total if total else 0.0,
            "played": len(p["days"]),
            "streak": current_streak(p["days"]),
        })
    board.sort(key=lambda r: (-r["correct"], -r["accuracy"], -r["played"]))
    return board[:LEADERBOARD_SIZE]


# ---------------------------------------------------------------------------
# Flag colour pie charts
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PieCountry:
    name: str
    slices: tuple[tuple[str, float], ...]  # (hex colour, percent)


def load_pie_countries(path: Path = _PIE_DATA_PATH) -> tuple[PieCountry, ...]:
    try:
        records = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    countries = []
    for r in records:
        slices = tuple((s["hex"], float(s["percent"])) for s in r["slices"])
        if len(slices) >= PIE_MIN_SLICES:
            countries.append(PieCountry(name=r["name"], slices=slices))
    return tuple(countries)


def render_pie(slices: tuple[tuple[str, float], ...]) -> bytes:
    """Plain pie chart with no labels. Returns PNG bytes."""
    fig, ax = plt.subplots(figsize=(3, 3), dpi=100)
    ax.pie(
        [pct for _, pct in slices],
        colors=[hex_colour for hex_colour, _ in slices],
        startangle=90,
        counterclock=False,
        wedgeprops={"edgecolor": "white", "linewidth": 0.5},
    )
    ax.set_aspect("equal")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", transparent=True)
    plt.close(fig)
    return buf.getvalue()


def make_pie_question(countries: tuple[PieCountry, ...], rng: random.Random) -> tuple[PieCountry, Question]:
    country = rng.choice(countries)
    question = Question(prompt="Which country's flag has this colour pie chart?", answer=country.name)
    return country, question


# ---------------------------------------------------------------------------
# Discord UI for the hidden-answer slash games
# ---------------------------------------------------------------------------

class AnswerModal(discord.ui.Modal, title="Your answer"):
    text = discord.ui.TextInput(label="Type the answer", max_length=100)

    def __init__(self, cog: "GamesCog", session: Session, index: int):
        super().__init__()
        self.cog = cog
        self.session = session
        self.index = index

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.submit_answer(self.session, self.index, self.text.value, interaction)


class AnswerButtonView(discord.ui.View):
    """One 'Answer' button for the current question. Only the player can press it."""

    def __init__(self, cog: "GamesCog", session: Session):
        super().__init__(timeout=ANSWER_TIMEOUT)
        self.cog = cog
        self.session = session
        self.index = session.index
        button = discord.ui.Button(label="Answer", style=discord.ButtonStyle.primary)
        button.callback = self._open
        self.add_item(button)

    async def _open(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This is someone else's game.", ephemeral=True)
            return
        if self.session.index != self.index or self.session.done:
            await interaction.response.send_message("You've already answered this question.", ephemeral=True)
            return
        await interaction.response.send_modal(AnswerModal(self.cog, self.session, self.index))

    async def on_timeout(self):
        session = self.session
        if session.index != self.index or session.done:
            return  # already answered
        feedback = f"⏰ Time's up. It was **{session.current.answer}**."
        session.record(TIMEOUT)
        await self.cog.continue_game(session, feedback)


# ---------------------------------------------------------------------------
# The cog
# ---------------------------------------------------------------------------

class GamesCog(commands.Cog, name="Games"):
    """All geography games."""

    def __init__(self, bot: commands.Bot, db_path: Path = _DB_PATH):
        self.bot = bot
        self.db_path = Path(db_path)
        self._active_channels: set[int] = set()   # prefix games: one per channel
        self._active_users: set[int] = set()      # slash games: one per player
        self.pie_countries = load_pie_countries()
        init_db(self.db_path)

    # -- shared helpers -------------------------------------------------------

    def _claim_channel(self, ctx: commands.Context) -> bool:
        if ctx.channel.id in self._active_channels:
            return False
        self._active_channels.add(ctx.channel.id)
        return True

    def _release_channel(self, ctx: commands.Context) -> None:
        self._active_channels.discard(ctx.channel.id)

    def release(self, session: Session) -> None:
        self._active_users.discard(session.user_id)

    # -- prefix: .geoquiz -----------------------------------------------------

    @commands.command(name="geoquiz", aliases=["geo"])
    async def geoquiz_prefix(self, ctx: commands.Context, *, args: str = ""):
        """Public quiz: `.geoquiz [category] [rounds] [language]`. Type your answers."""
        try:
            category, rounds, lang = parse_geoquiz_args(args)
        except ValueError as e:
            await ctx.send(str(e))
            return
        if not self._claim_channel(ctx):
            await ctx.send("A game is already running in this channel.")
            return
        try:
            await self._run_quiz(ctx, category, rounds, lang)
        finally:
            self._release_channel(ctx)

    async def _run_quiz(self, ctx: commands.Context, category: str, rounds: int, lang: str):
        quiz = make_quiz(category, rounds, lang=lang)
        score = 0
        intro = discord.Embed(
            title="🌍 Geography quiz",
            description=(f"**{category.title()}** · {lang.upper()} · {rounds} question(s)\n"
                         f"Type your answers in this channel, {ctx.author.display_name}."),
            color=GEO_COLOR,
        )
        await ctx.send(embed=intro)

        def is_reply(message: discord.Message) -> bool:
            return message.author.id == ctx.author.id and message.channel.id == ctx.channel.id

        for number, question in enumerate(quiz, start=1):
            await ctx.send(embed=question_embed(number, rounds, question, QUESTION_TIMEOUT))
            try:
                reply = await self.bot.wait_for("message", check=is_reply, timeout=QUESTION_TIMEOUT)
            except asyncio.TimeoutError:
                await ctx.send(embed=result_embed(f"⏰ Time's up! The answer was **{question.answer}**.", NEUTRAL_COLOR))
                continue
            if match_answer(reply.content, question.answer):
                score += 1
                await ctx.send(embed=result_embed("✅ Correct!", CORRECT_COLOR))
            else:
                await ctx.send(embed=result_embed(f"❌ Not quite. The answer was **{question.answer}**.", WRONG_COLOR))
        await ctx.send(embed=summary_embed(score, rounds, note=f"Well played, {ctx.author.display_name}!"))

    # -- prefix: .higherlower -------------------------------------------------

    @commands.command(name="higherlower", aliases=["hilo"])
    async def higherlower_prefix(self, ctx: commands.Context, *, args: str = ""):
        """Public streak game: `.higherlower [population|area]`. Reply `higher` or `lower`."""
        try:
            metric = parse_higherlower_args(args)
        except ValueError as e:
            await ctx.send(str(e))
            return
        if not self._claim_channel(ctx):
            await ctx.send("A game is already running in this channel.")
            return
        try:
            await self._run_higherlower(ctx, metric)
        finally:
            self._release_channel(ctx)

    async def _run_higherlower(self, ctx: commands.Context, metric: str):
        rng = random.Random()
        pool = [c for c in COUNTRIES if metric_value(c, metric) is not None]
        if len(pool) < 2:
            await ctx.send("Not enough country data for that game yet.")
            return

        def is_guess(message: discord.Message) -> bool:
            return (
                message.author.id == ctx.author.id
                and message.channel.id == ctx.channel.id
                and parse_guess(message.content) is not None
            )

        reference, challenger = pick_pair(pool, metric, rng)
        streak = 0
        intro = discord.Embed(
            title="📊 Higher or lower",
            description=(f"**{metric.title()}** · Reply `higher` or `lower` to keep your streak going, "
                         f"{ctx.author.display_name}."),
            color=GEO_COLOR,
        )
        await ctx.send(embed=intro)
        while True:
            ref_value = metric_value(reference, metric)
            chal_value = metric_value(challenger, metric)
            prompt = discord.Embed(
                description=(f"**{reference.name}** has {format_metric(ref_value, metric)}.\n"
                             f"Is **{challenger.name}** higher or lower?"),
                color=GEO_COLOR,
            )
            prompt.set_footer(text=f"Streak {streak} • {QUESTION_TIMEOUT}s to reply")
            await ctx.send(embed=prompt)
            try:
                reply = await self.bot.wait_for("message", check=is_guess, timeout=QUESTION_TIMEOUT)
            except asyncio.TimeoutError:
                await ctx.send(embed=result_embed(f"⏰ Time's up! Game over. Streak: **{streak}**.", NEUTRAL_COLOR))
                return
            guess = parse_guess(reply.content)
            actual_text = f"**{challenger.name}** has {format_metric(chal_value, metric)}."
            if guess_is_correct(ref_value, chal_value, guess):
                streak += 1
                await ctx.send(embed=result_embed(f"✅ Correct! {actual_text} Streak: **{streak}**.", CORRECT_COLOR))
                reference = challenger
                _, challenger = pick_pair(pool, metric, rng, exclude=reference)
            else:
                await ctx.send(embed=result_embed(f"❌ Wrong. {actual_text} Final streak: **{streak}**.", WRONG_COLOR))
                return

    # -- slash: hidden-answer flow -------------------------------------------

    async def start(self, interaction: discord.Interaction, session: Session) -> None:
        self._active_users.add(session.user_id)
        session.last_interaction = interaction
        embed = question_embed(session.index + 1, len(session.questions), session.current)
        kwargs = {}
        if session.attachment_png is not None:
            kwargs["file"] = discord.File(io.BytesIO(session.attachment_png), filename="pie.png")
            embed.set_image(url="attachment://pie.png")
        await interaction.response.send_message(
            embed=embed,
            view=AnswerButtonView(self, session),
            ephemeral=True,
            **kwargs,
        )

    async def submit_answer(self, session: Session, index: int, text: str,
                            interaction: discord.Interaction) -> None:
        if session.index != index or session.done:
            await interaction.response.send_message("You've already answered this question.", ephemeral=True)
            return
        question = session.current
        if match_answer(text, question.answer):
            session.record(CORRECT)
            feedback, color = "✅ Correct!", CORRECT_COLOR
        else:
            session.record(WRONG)
            feedback, color = f"❌ Not quite. It was **{question.answer}**.", WRONG_COLOR
        session.last_interaction = interaction
        await interaction.response.defer(ephemeral=True)
        await self.continue_game(session, feedback, color)

    async def continue_game(self, session: Session, feedback: str, color: int = NEUTRAL_COLOR) -> None:
        """Send the next question, or the result, as an ephemeral follow-up."""
        target = session.last_interaction
        if session.done:
            await self._finish(session, feedback, color)
            return
        embeds = [
            result_embed(feedback, color),
            question_embed(session.index + 1, len(session.questions), session.current),
        ]
        view = AnswerButtonView(self, session)
        try:
            await target.followup.send(embeds=embeds, view=view, ephemeral=True)
        except discord.HTTPException:
            self.release(session)  # the follow-up can no longer be delivered

    async def _finish(self, session: Session, feedback: str, color: int = NEUTRAL_COLOR) -> None:
        self.release(session)
        grid = result_grid(session.marks)
        total = len(session.questions)
        note = None
        if session.scored and session.guild_id is not None and session.day is not None:
            await asyncio.to_thread(
                save_result, self.db_path, session.guild_id, session.user_id, session.user_name,
                session.day, session.correct, session.wrong, grid)
            note = "Your result has been posted to the channel."
            if session.channel is not None:
                try:
                    post = discord.Embed(
                        title=f"🌍 Geo Daily {session.day.isoformat()}",
                        description=f"**{session.user_name}** scored **{session.correct}/{total}**\n{grid}",
                        color=GEO_COLOR,
                    )
                    await session.channel.send(embed=post)
                except discord.HTTPException:
                    pass
        summary = summary_embed(session.correct, total, grid, note)
        target = session.last_interaction
        try:
            await target.followup.send(embeds=[result_embed(feedback, color), summary], ephemeral=True)
        except discord.HTTPException:
            pass

    # -- slash commands -------------------------------------------------------

    @app_commands.command(name="geodaily", description="Today's shared geography puzzle (scored, answers hidden)")
    async def geodaily(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        today = dt.datetime.now(dt.timezone.utc).date()
        previous = await asyncio.to_thread(
            has_played, self.db_path, interaction.guild.id, interaction.user.id, today)
        if previous is not None:
            await interaction.response.send_message(
                f"You've already played today's puzzle.\n{previous or 'That game was not finished.'}",
                ephemeral=True)
            return
        if interaction.user.id in self._active_users:
            await interaction.response.send_message("Finish your current game first.", ephemeral=True)
            return
        session = Session(
            user_id=interaction.user.id,
            user_name=interaction.user.display_name,
            guild_id=interaction.guild.id,
            channel=interaction.channel,
            questions=daily_quiz(today),
            scored=True,
            day=today,
        )
        # Mark today as started, so a crash or failed follow-up cannot be replayed.
        await asyncio.to_thread(
            save_result, self.db_path, interaction.guild.id, interaction.user.id,
            interaction.user.display_name, today, 0, 0, "")
        await self.start(interaction, session)

    @app_commands.command(name="geoquiz", description="Personal geography practice (not posted publicly)")
    @app_commands.describe(category="Kind of question", rounds="Number of questions, 1-10")
    @app_commands.choices(category=[
        app_commands.Choice(name="flags", value="flags"),
        app_commands.Choice(name="capitals", value="capitals"),
        app_commands.Choice(name="countries", value="countries"),
        app_commands.Choice(name="continents", value="continents"),
    ])
    async def geoquiz_slash(self, interaction: discord.Interaction,
                            category: app_commands.Choice[str] | None = None,
                            rounds: app_commands.Range[int, 1, PRACTICE_MAX_ROUNDS] = 5):
        if interaction.user.id in self._active_users:
            await interaction.response.send_message("Finish your current game first.", ephemeral=True)
            return
        session = Session(
            user_id=interaction.user.id,
            user_name=interaction.user.display_name,
            guild_id=interaction.guild.id if interaction.guild else None,
            channel=None,
            questions=make_quiz(category.value if category else "flags", rounds),
            scored=False,
        )
        await self.start(interaction, session)

    @app_commands.command(name="geoleaderboard", description="Public geography leaderboard for this server")
    async def geoleaderboard(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        board = await asyncio.to_thread(leaderboard_rows, self.db_path, interaction.guild.id)
        if not board:
            await interaction.response.send_message("No Geo Daily results yet. Try `/geodaily`.")
            return
        medals = ["🥇", "🥈", "🥉"]
        entries = []
        for rank, row in enumerate(board, start=1):
            badge = medals[rank - 1] if rank <= len(medals) else f"`{rank}.`"
            entries.append(
                f"{badge} **{row['name']}**\n"
                f"{row['correct']} correct · {row['accuracy']:.0%} accuracy · "
                f"{row['played']} played · 🔥 {row['streak']} streak"
            )
        embed = discord.Embed(title="🌍 Geo Daily leaderboard", description="\n\n".join(entries), color=GEO_COLOR)
        embed.set_footer(text="Play today's puzzle with /geodaily")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="flagpie", description="Name the country from its flag colour pie chart (personal)")
    async def flagpie(self, interaction: discord.Interaction):
        if len(self.pie_countries) < 4:
            await interaction.response.send_message("Flag colour data isn't available.", ephemeral=True)
            return
        if interaction.user.id in self._active_users:
            await interaction.response.send_message("Finish your current game first.", ephemeral=True)
            return
        country, question = make_pie_question(self.pie_countries, random.Random())
        session = Session(
            user_id=interaction.user.id,
            user_name=interaction.user.display_name,
            guild_id=interaction.guild.id if interaction.guild else None,
            channel=None,
            questions=[question],
            scored=False,
            attachment_png=render_pie(country.slices),
        )
        await self.start(interaction, session)


async def setup(bot: commands.Bot):
    await bot.add_cog(GamesCog(bot))
