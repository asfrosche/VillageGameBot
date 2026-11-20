"""Tests for the geography games cog (typed answers, pure logic and storage)."""

import datetime as dt
import json
import random

import pytest

from cogs.games_cog import (
    COUNTRIES,
    CORRECT,
    TIMEOUT,
    WRONG,
    Country,
    PieCountry,
    Question,
    Session,
    build_question,
    capital_name,
    country_name,
    current_streak,
    daily_quiz,
    flag_emoji,
    guess_is_correct,
    has_played,
    init_db,
    leaderboard_rows,
    load_countries,
    load_pie_countries,
    load_stats,
    make_pie_question,
    make_quiz,
    match_answer,
    metric_value,
    normalize_answer,
    parse_geoquiz_args,
    parse_guess,
    parse_higherlower_args,
    pick_pair,
    render_pie,
    result_grid,
    save_result,
    with_stats,
)


# -- country data -----------------------------------------------------------

def test_flag_emoji_maps_iso_code_to_regional_indicators():
    assert flag_emoji("GB") == "\U0001F1EC\U0001F1E7"


def test_loaded_countries_come_from_vendored_data():
    assert len(COUNTRIES) > 200
    fr = next(c for c in COUNTRIES if c.iso == "FR")
    assert fr.name == "France" and fr.capital == "Paris"
    assert fr.continent == "Europe" and fr.population > 60_000_000


def test_load_countries_skips_missing_and_duplicate_capitals(tmp_path):
    countries = tmp_path / "countries.json"
    cities = tmp_path / "cities.json"
    countries.write_text('{"AA": "Alpha", "BB": "Beta", "CC": "Gamma"}', encoding="utf-8")
    cities.write_text('[{"country": "AA", "name": "Same"}, {"country": "BB", "name": "Same"}]',
                      encoding="utf-8")
    assert [(c.name, c.capital) for c in load_countries(countries, cities)] == [("Alpha", "Same")]


def test_load_stats_missing_file_and_with_stats_passthrough(tmp_path):
    assert load_stats(tmp_path / "nope.json") == {}
    base = (Country("Nowhere", "ZZ", "Void"),)
    assert with_stats(base, {}) == base


def test_translated_names_fall_back_to_english():
    fr = next(c for c in COUNTRIES if c.iso == "FR")
    assert country_name(fr, "es") == "Francia"
    assert capital_name(fr, "es") == "París"
    ghost = Country("Ghostland", "ZZ", "Phantom")
    assert country_name(ghost, "fr") == "Ghostland"


# -- typed answers ----------------------------------------------------------

@pytest.mark.parametrize("guess", ["france", "FRANCE", "  France! ", "Frnce"])
def test_match_answer_accepts_case_punctuation_and_small_typos(guess):
    assert match_answer(guess, "France")


def test_match_answer_ignores_leading_the_and_accents():
    assert match_answer("the Bahamas", "Bahamas")
    assert match_answer("Brasilia", "Brasília")
    assert match_answer("washington dc", "Washington, D.C.")


def test_match_answer_rejects_wrong_and_empty():
    assert not match_answer("Spain", "France")
    assert not match_answer("   ", "France")
    assert not match_answer("Paris", "Rome")


def test_normalize_answer_strips_punctuation_and_accents():
    assert normalize_answer("Bogotá!") == "bogota"


# -- questions --------------------------------------------------------------

def test_build_question_is_typed_with_no_options():
    fr = next(c for c in COUNTRIES if c.iso == "FR")
    q = build_question("capitals", fr)
    assert q.answer == "Paris"
    assert "Paris" not in q.prompt
    assert "France" in q.prompt


def test_build_question_flags_prompt_contains_emoji():
    country = COUNTRIES[0]
    assert flag_emoji(country.iso) in build_question("flags", country).prompt


def test_build_question_countries_asks_for_country_from_capital():
    country = Country("Testland", "TL", "Testville")
    q = build_question("countries", country)
    assert "Testville" in q.prompt and q.answer == "Testland"


def test_build_question_continent_requires_continent_data():
    with pytest.raises(ValueError):
        build_question("continents", Country("Nowhere", "ZZ", "Void"))


def test_build_question_rejects_unknown_category():
    with pytest.raises(ValueError):
        build_question("borders", COUNTRIES[0])


def test_make_quiz_uses_distinct_countries_and_continents_filter():
    quiz = make_quiz("capitals", 8, random.Random(3))
    assert len({q.answer for q in quiz}) == 8
    pool = (
        Country("Alpha", "AA", "A", continent="Africa"),
        Country("NoCont", "NN", "N"),
    )
    quiz = make_quiz("continents", 1, random.Random(2), countries=pool)
    assert quiz[0].answer == "Africa"


@pytest.mark.parametrize("raw, expected", [
    ("", ("flags", 5, "en")),
    ("capitals", ("capitals", 5, "en")),
    ("flags 3", ("flags", 3, "en")),
    ("7 CAPITALS", ("capitals", 7, "en")),
    ("capitals 4 es", ("capitals", 4, "es")),
    ("continents 3", ("continents", 3, "en")),
])
def test_parse_geoquiz_valid_args(raw, expected):
    assert parse_geoquiz_args(raw) == expected


@pytest.mark.parametrize("raw", ["borders", "flags 0", "flags 11", "capitals abc", "flags xx"])
def test_parse_geoquiz_rejects_bad_args(raw):
    with pytest.raises(ValueError):
        parse_geoquiz_args(raw)


# -- higher or lower --------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [("", "population"), ("area", "area"), ("POPULATION", "population")])
def test_parse_higherlower_valid(raw, expected):
    assert parse_higherlower_args(raw) == expected


@pytest.mark.parametrize("raw", ["gdp", "area population"])
def test_parse_higherlower_rejects_bad(raw):
    with pytest.raises(ValueError):
        parse_higherlower_args(raw)


def test_guess_is_correct_higher_lower_and_tie():
    assert guess_is_correct(100, 200, "higher")
    assert not guess_is_correct(100, 200, "lower")
    assert guess_is_correct(200, 100, "lower")
    assert guess_is_correct(100, 100, "lower")


def test_parse_guess_accepts_only_higher_or_lower():
    assert parse_guess(" Higher ") == "higher"
    assert parse_guess("maybe") is None


def test_pick_pair_gives_distinct_countries_with_metric():
    rng = random.Random(9)
    pool = [c for c in COUNTRIES if c.population is not None]
    ref, chal = pick_pair(pool, "population", rng)
    assert ref.iso != chal.iso
    assert metric_value(ref, "population") is not None
    ref2, chal2 = pick_pair(pool, "population", rng, exclude=ref)
    assert ref2 is ref and chal2.iso != ref.iso


# -- daily puzzle, session, grid, streaks ----------------------------------

def test_daily_quiz_same_for_everyone_and_changes_by_day():
    day = dt.date(2026, 11, 18)
    assert [q.answer for q in daily_quiz(day)] == [q.answer for q in daily_quiz(day)]
    assert [q.answer for q in daily_quiz(day)] != [q.answer for q in daily_quiz(dt.date(2026, 11, 19))]


def test_daily_quiz_fixed_size_and_mixed_categories():
    quiz = daily_quiz(dt.date(2026, 1, 1))
    assert len(quiz) == 10
    text = " ".join(q.prompt for q in quiz)
    assert "flag" in text and "capital" in text and "continent" in text


def test_daily_quiz_avoids_continent_questions_without_data():
    pool = tuple(Country(f"C{i}", f"X{i:02d}", f"Cap{i}") for i in range(20))
    quiz = daily_quiz(dt.date(2026, 3, 3), countries=pool)
    assert len(quiz) == 10 and all("continent" not in q.prompt for q in quiz)


def test_result_grid_symbols():
    assert result_grid([CORRECT, WRONG, TIMEOUT, CORRECT]) == "🟩🟥⬛🟩"


def test_session_scores_and_advances():
    quiz = [Question("Q?", "a") for _ in range(3)]
    s = Session(user_id=1, user_name="Ann", guild_id=10, channel=None, questions=quiz, scored=True)
    s.record(CORRECT)
    s.record(WRONG)
    s.record(TIMEOUT)
    assert s.done and s.correct == 1 and s.wrong == 2


def test_current_streak():
    d = dt.date(2026, 11, 18)
    assert current_streak([]) == 0
    assert current_streak([d, d - dt.timedelta(days=1), d - dt.timedelta(days=2)]) == 3
    assert current_streak([d, d - dt.timedelta(days=2)]) == 1


def test_storage_one_play_per_day_and_per_guild(tmp_path):
    db = tmp_path / "scores.sqlite3"
    init_db(db)
    day = dt.date(2026, 11, 18)
    save_result(db, 1, 2, "Ann", day, 7, 3, "🟩🟥")
    assert has_played(db, 1, 2, day) == "🟩🟥"
    assert has_played(db, 1, 2, dt.date(2026, 11, 19)) is None
    assert has_played(db, 99, 2, day) is None


def test_started_daily_blocks_replay_and_stays_off_leaderboard(tmp_path):
    db = tmp_path / "scores.sqlite3"
    init_db(db)
    day = dt.date(2026, 11, 18)
    save_result(db, 1, 2, "Ann", day, 0, 0, "")  # placeholder written when the game starts
    assert has_played(db, 1, 2, day) == ""
    assert leaderboard_rows(db, 1) == []
    save_result(db, 1, 2, "Ann", day, 7, 3, "🟩🟥")  # final result replaces the placeholder
    assert has_played(db, 1, 2, day) == "🟩🟥"
    assert [r["name"] for r in leaderboard_rows(db, 1)] == ["Ann"]


def test_leaderboard_orders_and_scopes_to_guild(tmp_path):
    db = tmp_path / "scores.sqlite3"
    init_db(db)
    d1, d2 = dt.date(2026, 11, 17), dt.date(2026, 11, 18)
    save_result(db, 1, 1, "Ann", d1, 8, 2, "g")
    save_result(db, 1, 1, "Ann", d2, 6, 4, "g")
    save_result(db, 1, 2, "Bob", d1, 9, 1, "g")
    save_result(db, 1, 2, "Bob", d2, 4, 6, "g")
    save_result(db, 2, 3, "Cat", d1, 20, 0, "g")
    board = leaderboard_rows(db, 1)
    assert [r["name"] for r in board] == ["Ann", "Bob"]
    assert board[0]["correct"] == 14 and board[0]["played"] == 2 and board[0]["streak"] == 2
    assert leaderboard_rows(db, 5) == []


# -- flag colour pie charts -------------------------------------------------

def test_pie_data_loads_and_skips_single_colour(tmp_path):
    assert len(load_pie_countries()) > 150
    data = tmp_path / "pie.json"
    data.write_text(json.dumps([
        {"name": "Solo", "slices": [{"hex": "#000000", "percent": 100.0}]},
        {"name": "Duo", "slices": [{"hex": "#ff0000", "percent": 60.0}, {"hex": "#00ff00", "percent": 40.0}]},
    ]), encoding="utf-8")
    assert [c.name for c in load_pie_countries(data)] == ["Duo"]
    assert load_pie_countries(tmp_path / "missing.json") == ()


def test_pie_question_answer_is_the_country_name():
    pool = tuple(PieCountry(f"C{i}", (("#000000", 50.0), ("#ffffff", 50.0))) for i in range(4))
    country, question = make_pie_question(pool, random.Random(3))
    assert question.answer == country.name


def test_render_pie_returns_png():
    png = render_pie((("#008000", 70.0), ("#ff0000", 30.0)))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 500
