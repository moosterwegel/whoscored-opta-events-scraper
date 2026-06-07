"""Shoot-out kicks must alternate teams (ABAB).

None of the competitions in this dataset ever used the experimental ABBA
shoot-out format, so a shoot-out must strictly alternate home/away kicks. A run
of two consecutive same-team kicks therefore means the Opta feed logged the
kicks out of order — a data-source defect that also knocks `shootout_seq_total`
and the running shoot-out score out of sync with reality (the parser stays
faithful to feed order and does not silently re-sort kicks).

This test scans the combined parser output and asserts every shoot-out
alternates. Matches with a *known* feed-order defect are listed in
KNOWN_FEED_ORDER_DEFECTS and marked xfail (documented, expected). A new,
undocumented non-alternating match fails loudly so it can be investigated and
either fixed upstream or documented here. See README ("Known data-source
defects").

Run with::

    pytest tests/test_shootout_alternation.py
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PARQUET = REPO_ROOT / "results" / "parsed-data" / "penalties_all_seasons.parquet"

# match_id -> reason. These shoot-outs are logged out of order by Opta (it
# swaps one or more *adjacent* kicks, giving the wrong taker/team an earlier
# timestamp). The parser reproduces feed order faithfully, so shootout_seq_total
# and the running score for the swapped kicks differ from reality and the
# sequence (correctly) fails strict ABAB alternation. None are the ABBA format
# (that was only ever trialled in youth competitions, never these). Each was
# cross-checked against the real shoot-out before being listed here.
KNOWN_FEED_ORDER_DEFECTS = {
    "1246858": (
        "ENG-League Cup 2017/18, Leicester-Man City. Real order alternates "
        "(Fuchs, Gundogan, Maguire, Toure, Iborra, Nmecha, Vardy, Jesus, "
        "Mahrez); the feed swaps kicks 3<->4 and 7<->8, giving HAAHHAAHH."
    ),
    "1650529": (
        "ENG-League Cup 2022/23, Accrington-Tranmere. The feed swaps kicks "
        "3<->4 (Hawkes logged before Whalley), giving an A-A at position 3."
    ),
    "1789448": (
        "EUR-Europa League 2023/24, Roma-Feyenoord. The feed logs Hartman's "
        "kick (expandedMinute 135) before Aouar's (expandedMinute 136), so the "
        "final kicks read ...A A H H instead of the real ...A H A H."
    ),
}


def _shootout_sequences() -> dict[str, list[str]]:
    """Return match_id -> list of 'home'/'away' ordered by shootout_seq_total."""
    if not PARQUET.exists():
        return {}
    df = pd.read_parquet(
        PARQUET,
        columns=["match_id", "is_shootout", "shootout_seq_total", "taking_team_ha"],
    )
    so = df[df["is_shootout"]].dropna(subset=["shootout_seq_total"])
    sequences: dict[str, list[str]] = {}
    for match_id, g in so.groupby("match_id"):
        g = g.sort_values("shootout_seq_total")
        sequences[str(match_id)] = list(g["taking_team_ha"])
    return sequences


_SEQUENCES = _shootout_sequences()


def _param(match_id: str):
    marks = []
    if match_id in KNOWN_FEED_ORDER_DEFECTS:
        marks = [pytest.mark.xfail(reason=KNOWN_FEED_ORDER_DEFECTS[match_id], strict=True)]
    return pytest.param(match_id, id=match_id, marks=marks)


@pytest.mark.skipif(
    not _SEQUENCES,
    reason="combined parquet not present; run the parser (collect_all_penalties) first",
)
@pytest.mark.parametrize("match_id", [_param(m) for m in sorted(_SEQUENCES)])
def test_shootout_alternates(match_id: str):
    seq = _SEQUENCES[match_id]
    repeats = [i + 1 for i in range(1, len(seq)) if seq[i] == seq[i - 1]]
    pattern = "".join("H" if x == "home" else "A" for x in seq)
    assert not repeats, (
        f"match {match_id} shoot-out does not strictly alternate: {pattern} "
        f"(consecutive same-team kick at sequence position(s) {repeats})"
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
