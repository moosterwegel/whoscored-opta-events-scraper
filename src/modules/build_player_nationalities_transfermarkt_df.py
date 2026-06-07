"""
build_player_nationalities_transfermarkt_df.py
----------------------------------------------
Look up each unique penalty taker / goalkeeper from
results/parsed-data/penalties_all_seasons.parquet against the Transfermarkt
datasets players table and extract nationality fields.

Data source: https://github.com/dcaribou/transfermarkt-datasets

The players table is downloaded once and cached locally as
data/transfermarkt/players.csv.gz. Reruns use the cached file.

Matching strategy
-----------------
1. Normalise both sides: lower-case, strip NFD diacritics, collapse
   whitespace, drop trailing "Jr.", "Jr", "Sr.", "II", "III".
2. Exact match on normalised name.
3. When multiple Transfermarkt rows share a normalised name, pick the one
   with the highest `highest_market_value_in_eur` as the best guess and
   tag status="ambiguous".

Public API
----------
build_player_nationalities_dataframe(player_names, cache_path, force_download)
    -> pd.DataFrame
    Match a list of player names and return one row per player.

collect_player_nationalities(penalties_path, output_path, cache_path,
                             force_download) -> pd.DataFrame
    Read penalties_all_seasons.parquet, take unique taker_name + gk_name,
    match them, and write the result as parquet.

Columns produced (one row = one player)
---------------------------------------
  player_name              : input name as it appears in penalties_all_seasons
  tm_player_id             : Transfermarkt player_id (None if not found)
  tm_name                  : Transfermarkt display name (for QA)
  country_of_citizenship   : primary citizenship country (e.g. "Germany")
  country_of_birth         : country of birth
  current_national_team_id : Transfermarkt competition ID of national team
                             (populated only for currently active NT players)
  status                   : "ok" | "ambiguous" | "not_found"
"""

import argparse
import re
import unicodedata
from pathlib import Path

import pandas as pd
import requests

TM_PLAYERS_URL = (
    "https://pub-e682421888d945d684bcae8890b0ec20.r2.dev/data/players.csv.gz"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize_name(name: str) -> str:
    """Lowercase, strip NFD diacritics, collapse whitespace, drop suffixes."""
    name = unicodedata.normalize("NFD", str(name))
    name = "".join(c for c in name if unicodedata.category(c) != "Mn")
    name = name.lower().strip()
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"\b(jr\.?|sr\.?|ii|iii)\s*$", "", name).strip()
    return name


def _download_players(cache_path: Path, force: bool = False) -> pd.DataFrame:
    """Download the Transfermarkt players CSV and cache it locally."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists() and not force:
        print(f"[INFO] Using cached {cache_path}")
    else:
        print(f"[INFO] Downloading Transfermarkt players table -> {cache_path}")
        r = requests.get(TM_PLAYERS_URL, timeout=120)
        r.raise_for_status()
        cache_path.write_bytes(r.content)
        print(f"[INFO] Downloaded ({len(r.content) / 1e6:.1f} MB)")
    return pd.read_csv(cache_path, compression="gzip", low_memory=False)


# ---------------------------------------------------------------------------
# Main builders
# ---------------------------------------------------------------------------

def build_player_nationalities_dataframe(
    player_names: list[str],
    cache_path: Path = Path("data/transfermarkt/players.csv.gz"),
    force_download: bool = False,
) -> pd.DataFrame:
    """
    Match player names against the Transfermarkt players table and return
    a DataFrame with one row per player.
    """
    cache_path = Path(cache_path)
    tm = _download_players(cache_path, force=force_download)

    tm["name_norm"] = tm["name"].map(_normalize_name)

    # Sort by market value descending so the highest-value player wins ties
    tm_sorted = tm.sort_values("highest_market_value_in_eur", ascending=False, na_position="last")

    # Build lookup: normalized name -> list[row] (already sorted by market value)
    lookup: dict[str, list] = {}
    for row in tm_sorted.itertuples(index=False):
        key = row.name_norm
        if key not in lookup:
            lookup[key] = []
        lookup[key].append(row)

    rows = []
    for name in player_names:
        norm = _normalize_name(name)
        matches = lookup.get(norm, [])

        if not matches:
            rows.append({
                "player_name":              name,
                "tm_player_id":             None,
                "tm_name":                  None,
                "country_of_citizenship":   None,
                "country_of_birth":         None,
                "current_national_team_id": None,
                "status":                   "not_found",
            })
        else:
            best = matches[0]
            status = "ok" if len(matches) == 1 else "ambiguous"
            nt_id = best.current_national_team_id
            rows.append({
                "player_name":              name,
                "tm_player_id":             int(best.player_id),
                "tm_name":                  best.name,
                "country_of_citizenship":   best.country_of_citizenship,
                "country_of_birth":         best.country_of_birth,
                "current_national_team_id": None if pd.isna(nt_id) else int(nt_id),
                "status":                   status,
            })

    df = pd.DataFrame(rows)
    df["tm_player_id"] = df["tm_player_id"].astype("Int64")
    df["current_national_team_id"] = df["current_national_team_id"].astype("Int64")
    ok = (df["status"] == "ok").sum()
    ambig = (df["status"] == "ambiguous").sum()
    nf = (df["status"] == "not_found").sum()
    print(f"[INFO] Matched: {ok} ok, {ambig} ambiguous, {nf} not_found "
          f"(total {len(df)})")
    return df


def collect_player_nationalities(
    penalties_path: str | Path = "results/parsed-data/penalties_all_seasons.parquet",
    output_path: str | Path = "results/parsed-data/player_nationalities_transfermarkt.parquet",
    cache_path: str | Path = "data/transfermarkt/players.csv.gz",
    force_download: bool = False,
) -> pd.DataFrame:
    """
    Read penalties_all_seasons.parquet, collect unique taker_name + gk_name,
    match against Transfermarkt, and write a tidy parquet.
    """
    penalties_path = Path(penalties_path)
    output_path = Path(output_path)
    cache_path = Path(cache_path)

    df = pd.read_parquet(penalties_path, columns=["taker_name", "gk_name"])
    names = (
        pd.concat([df["taker_name"], df["gk_name"]], ignore_index=True)
        .dropna()
        .unique()
        .tolist()
    )
    names.sort()
    print(f"[INFO] {len(names)} unique players from {penalties_path}")

    out = build_player_nationalities_dataframe(
        names,
        cache_path=cache_path,
        force_download=force_download,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output_path, index=False, compression="zstd")
    print(f"[INFO] Written {output_path} ({len(out)} rows)")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--penalties-path",
                        default="results/parsed-data/penalties_all_seasons.parquet")
    parser.add_argument("--output-path",
                        default="results/parsed-data/player_nationalities_transfermarkt.parquet")
    parser.add_argument("--cache-path",
                        default="data/transfermarkt/players.csv.gz")
    parser.add_argument("--force-download", action="store_true",
                        help="Re-download the Transfermarkt players table even if cached")
    args = parser.parse_args()

    collect_player_nationalities(
        penalties_path=args.penalties_path,
        output_path=args.output_path,
        cache_path=args.cache_path,
        force_download=args.force_download,
    )
