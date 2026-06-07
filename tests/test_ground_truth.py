"""Ground-truth cross-check for build_penalty_dataframe().

Validates the parser against a hand-verified set of penalties in
``tests/data/ground_truth_penalties.csv``. The fixture deliberately covers the
tricky cases: shootouts, matches with *both* a shootout and in-play penalties,
own goals (affecting the scoreline), saved/missed kicks, and substitute
takers/keepers.

Run with::

    pytest tests/test_ground_truth.py

or standalone (prints a human-readable diff)::

    python tests/test_ground_truth.py
"""
from __future__ import annotations

import glob
import math
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pytest

from src.io_utils import load_json
from src.modules.build_penalty_df import build_penalty_dataframe

REPO_ROOT = Path(__file__).resolve().parents[1]
GROUND_TRUTH_CSV = Path(__file__).parent / "data" / "ground_truth_penalties.csv"
EVENTS_ROOT = REPO_ROOT / "data" / "WhoScored" / "events"

# Columns checked against ground truth (everything in the CSV except the
# identity columns used to locate the match and the matching row).
IDENTITY_COLS = {"match_id", "competition", "season", "match_date", "taker_name"}
BOOL_COLS = {"is_shootout", "is_saved", "taker_is_sub", "gk_is_sub"}
INT_COLS = {
    "shootout_seq_total", "shootout_score_home", "shootout_score_away",
    "home_score_at_time", "away_score_at_time", "score_diff_taking_team",
}


def _normalize(col: str, value):
    """Coerce a CSV string or a DataFrame cell to a comparable Python value.

    "NA"/NaN/None all collapse to None; booleans parse TRUE/FALSE
    case-insensitively; integer columns are compared as ints (so 0 == 0.0).
    """
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str) and value.strip() in ("", "NA"):
        return None
    if col in BOOL_COLS:
        if isinstance(value, str):
            return value.strip().upper() == "TRUE"
        return bool(value)
    if col in INT_COLS:
        return int(float(value))
    return str(value)


@lru_cache(maxsize=None)
def _feed_path(match_id: str) -> str | None:
    """Locate the feed for a match id (gzipped or plain), or None if absent."""
    hits = glob.glob(str(EVENTS_ROOT / "**" / f"{match_id}.json*"), recursive=True)
    return hits[0] if hits else None


@lru_cache(maxsize=None)
def _parsed_match(match_id: str) -> pd.DataFrame:
    """Build (and cache) the penalty DataFrame for one match."""
    path = _feed_path(match_id)
    if path is None:
        pytest.skip(f"feed for match {match_id} not present under {EVENTS_ROOT}")
    return build_penalty_dataframe(load_json(path), match_id=match_id)


def _ground_truth_rows() -> list[dict]:
    if not GROUND_TRUTH_CSV.exists():
        return []
    # dtype=str keeps every field a string so we control all coercion in
    # _normalize; keep_default_na=False so the literal "NA" survives intact.
    df = pd.read_csv(GROUND_TRUTH_CSV, dtype=str, keep_default_na=False)
    return df.to_dict("records")


def _locate_row(df: pd.DataFrame, expected: dict) -> pd.DataFrame:
    """Find the single parsed row matching an expected ground-truth row.

    Shootout kicks are keyed by shootout_seq_total (unique within a match);
    in-play kicks by taker name among the non-shootout rows.
    """
    seq = _normalize("shootout_seq_total", expected["shootout_seq_total"])
    if seq is None:
        return df[(df["taker_name"] == expected["taker_name"]) & (~df["is_shootout"])]
    return df[df["shootout_seq_total"] == seq]


def _row_id(expected: dict) -> str:
    return f"{expected['match_id']}-seq{expected['shootout_seq_total']}-{expected['taker_name']}"


# Rows where the parser deliberately disagrees with the hand-verified ground
# truth because the Opta feed itself logs the shoot-out kicks out of order. The
# parser stays faithful to feed order (it does not silently re-sort kicks), so
# for these kicks its shootout_seq_total / running score / sub flag differ from
# reality. The ground truth records reality; these rows are therefore expected
# (xfail) mismatches. See README ("Known data-source defects") and the ABAB
# alternation test in tests/test_shootout_alternation.py.
# Keyed by (match_id, shootout_seq_total) as they appear in the CSV (strings).
KNOWN_FEED_ORDER_DEFECTS = {
    ("1789448", "7"): "Opta logs Hartman's kick before Aouar's: feed-order kick "
                      "#7 is Hartman, but the real #7 kicker was Aouar.",
    ("1789448", "8"): "Opta logs Hartman's kick before Aouar's: feed-order kick "
                      "#8 is Aouar, but the real #8 kicker was Hartman.",
}


def _make_param(row: dict):
    key = (row["match_id"], row["shootout_seq_total"])
    marks = (
        [pytest.mark.xfail(reason=KNOWN_FEED_ORDER_DEFECTS[key], strict=True)]
        if key in KNOWN_FEED_ORDER_DEFECTS
        else []
    )
    return pytest.param(row, id=_row_id(row), marks=marks)


_ROWS = _ground_truth_rows()
_PARAMS = [_make_param(r) for r in _ROWS]


@pytest.mark.skipif(not _ROWS, reason="ground truth CSV missing or empty")
@pytest.mark.parametrize("expected", _PARAMS)
def test_penalty_matches_ground_truth(expected: dict):
    df = _parsed_match(expected["match_id"])
    cand = _locate_row(df, expected)
    assert len(cand) == 1, (
        f"expected exactly one parsed penalty for {_row_id(expected)}, "
        f"found {len(cand)}"
    )
    row = cand.iloc[0]

    mismatches = []
    for col, exp_raw in expected.items():
        if col in IDENTITY_COLS or col not in row.index:
            continue
        exp = _normalize(col, exp_raw)
        act = _normalize(col, row[col])
        if exp != act:
            mismatches.append(f"  {col}: expected {exp!r}, got {act!r}")

    assert not mismatches, (
        f"{_row_id(expected)} mismatches:\n" + "\n".join(mismatches)
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
