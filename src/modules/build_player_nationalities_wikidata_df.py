"""
build_player_nationalities_wikidata_df.py
-----------------------------------------
Look up each unique penalty taker / goalkeeper from
results/parsed-data/penalties_all_seasons.parquet against Wikidata and write
out a tidy DataFrame of their countries of citizenship (P27).

Flow per name
-------------
1. wbsearchentities -> top N candidate QIDs.
2. One batched wbgetentities call to fetch claims for all candidates.
3. Pick the first candidate (in search rank order) whose occupation (P106)
   is association football player (Q937857) OR whose sport (P641) is
   association football (Q2736).
4. Extract every P27 (country of citizenship) value from that entity.
5. After all names are resolved, batch-resolve country QIDs to English
   labels in chunks of 50.

Resolution results are appended to a JSONL cache as soon as they are
returned, so reruns / interrupts skip already-queried names.

Public API
----------
build_player_nationalities_dataframe(player_names, cache_path, sleep=0.2,
                                     search_limit=5) -> pd.DataFrame
    Resolve a list of player names. Returns one row per
    (player, citizenship). Players with no match get a single row with
    status="not_found"; matched players with no P27 get one row with
    status="no_citizenship".

collect_player_nationalities(penalties_path, output_path, cache_path,
                             sleep=0.2) -> pd.DataFrame
    Read penalties_all_seasons.parquet, take unique taker_name + gk_name,
    resolve them, and write the result as parquet.

Columns produced (one row = one (player, country) pair)
-------------------------------------------------------
  player_name   : input name as it appears in penalties_all_seasons
  wikidata_qid  : QID of the matched footballer entity (None if not found)
  country_qid   : QID of country of citizenship (None for not_found /
                  no_citizenship)
  country_name  : English label of country
  status        : "ok" | "not_found" | "no_citizenship"
"""

import argparse
import json
import time
from pathlib import Path

import pandas as pd
import os

import requests

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
# Wikidata etiquette asks for a contact in the User-Agent. Set WIKIDATA_CONTACT
# to your own email or project URL before running.
_CONTACT = os.environ.get("WIKIDATA_CONTACT", "set WIKIDATA_CONTACT env var")
USER_AGENT = (
    "whoscored-opta-events-scraper/0.1 "
    f"(https://github.com/whoscored-opta-events-scraper; contact: {_CONTACT}) "
    "python-requests"
)

ASSOCIATION_FOOTBALL_PLAYER_QID = "Q937857"
ASSOCIATION_FOOTBALL_QID = "Q2736"
P27 = "P27"    # country of citizenship
P106 = "P106"  # occupation
P641 = "P641"  # sport


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    return s


def _api_get(session: requests.Session, params: dict, retries: int = 3) -> dict:
    """GET against the Wikidata API with simple retry/backoff."""
    for attempt in range(retries):
        try:
            r = session.get(WIKIDATA_API, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
    return {}


def _search_entities(name: str, session: requests.Session, limit: int) -> list[dict]:
    return _api_get(session, {
        "action":   "wbsearchentities",
        "format":   "json",
        "language": "en",
        "search":   name,
        "limit":    limit,
        "type":     "item",
    }).get("search", [])


def _get_entities_claims(qids: list[str], session: requests.Session) -> dict:
    if not qids:
        return {}
    return _api_get(session, {
        "action": "wbgetentities",
        "format": "json",
        "ids":    "|".join(qids),
        "props":  "claims",
    }).get("entities", {})


def _get_entities_labels(qids: list[str], session: requests.Session) -> dict[str, str]:
    """Batch-resolve QIDs to their English labels (50 per request)."""
    out: dict[str, str] = {}
    qids = list(dict.fromkeys(qids))  # de-dupe, preserve order
    for i in range(0, len(qids), 50):
        chunk = qids[i:i + 50]
        entities = _api_get(session, {
            "action":    "wbgetentities",
            "format":    "json",
            "ids":       "|".join(chunk),
            "props":     "labels",
            "languages": "en",
        }).get("entities", {})
        for qid, e in entities.items():
            label = e.get("labels", {}).get("en", {}).get("value")
            if label:
                out[qid] = label
    return out


# ---------------------------------------------------------------------------
# Claim extraction
# ---------------------------------------------------------------------------

def _claim_qid(claim: dict) -> str | None:
    try:
        return claim["mainsnak"]["datavalue"]["value"]["id"]
    except (KeyError, TypeError):
        return None


def _is_footballer(entity: dict) -> bool:
    claims = entity.get("claims", {})
    for c in claims.get(P106, []):
        if _claim_qid(c) == ASSOCIATION_FOOTBALL_PLAYER_QID:
            return True
    for c in claims.get(P641, []):
        if _claim_qid(c) == ASSOCIATION_FOOTBALL_QID:
            return True
    return False


def _extract_citizenships(entity: dict) -> list[str]:
    return [
        qid for qid in (_claim_qid(c) for c in entity.get("claims", {}).get(P27, []))
        if qid is not None
    ]


# ---------------------------------------------------------------------------
# Per-name resolver
# ---------------------------------------------------------------------------

def _resolve_player(name: str, session: requests.Session, search_limit: int) -> dict:
    candidates = _search_entities(name, session, limit=search_limit)
    if not candidates:
        return {"player_name": name, "wikidata_qid": None,
                "citizenships": [], "status": "not_found"}

    qids = [c["id"] for c in candidates]
    entities = _get_entities_claims(qids, session)

    for qid in qids:
        entity = entities.get(qid, {})
        if _is_footballer(entity):
            return {
                "player_name":  name,
                "wikidata_qid": qid,
                "citizenships": _extract_citizenships(entity),
                "status":       "ok",
            }

    return {"player_name": name, "wikidata_qid": None,
            "citizenships": [], "status": "not_found"}


# ---------------------------------------------------------------------------
# JSONL cache (one resolved name per line)
# ---------------------------------------------------------------------------

def _load_cache(cache_path: Path) -> dict[str, dict]:
    if not cache_path.exists():
        return {}
    cache: dict[str, dict] = {}
    with open(cache_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            cache[entry["player_name"]] = entry
    return cache


def _append_cache(cache_path: Path, entry: dict) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Main builders
# ---------------------------------------------------------------------------

def build_player_nationalities_dataframe(
    player_names: list[str],
    cache_path: Path,
    sleep: float = 0.2,
    search_limit: int = 5,
) -> pd.DataFrame:
    """
    Resolve player names against Wikidata and return a long-format DataFrame
    with one row per (player, country). Already-resolved names are read
    from the JSONL cache and not re-queried.
    """
    cache_path = Path(cache_path)
    cache = _load_cache(cache_path)

    todo = [n for n in player_names if n not in cache]
    print(f"[INFO] {len(cache)} cached, {len(todo)} to query")

    session = _make_session()

    for i, name in enumerate(todo, 1):
        try:
            entry = _resolve_player(name, session, search_limit=search_limit)
        except Exception as exc:  # noqa: BLE001 - log and continue on transient errors
            print(f"[WARN] {name!r}: {exc}")
            entry = {"player_name": name, "wikidata_qid": None,
                     "citizenships": [], "status": f"error: {exc}"}

        cache[name] = entry
        _append_cache(cache_path, entry)

        if i % 50 == 0 or i == len(todo):
            print(f"  [{i}/{len(todo)}] {name!r} -> {entry['status']} "
                  f"(qid={entry['wikidata_qid']}, "
                  f"{len(entry['citizenships'])} citizenship(s))")

        time.sleep(sleep)

    # Batch-resolve country labels for every distinct citizenship QID
    all_country_qids: list[str] = []
    for entry in cache.values():
        all_country_qids.extend(entry.get("citizenships", []))
    country_labels = _get_entities_labels(all_country_qids, session)

    rows = []
    for name in player_names:
        entry = cache.get(name)
        if entry is None:
            continue
        qid = entry.get("wikidata_qid")
        citizenships = entry.get("citizenships", [])
        status = entry.get("status", "not_found")

        if not citizenships:
            rows.append({
                "player_name":  name,
                "wikidata_qid": qid,
                "country_qid":  None,
                "country_name": None,
                "status":       status if status != "ok" else "no_citizenship",
            })
        else:
            for cqid in citizenships:
                rows.append({
                    "player_name":  name,
                    "wikidata_qid": qid,
                    "country_qid":  cqid,
                    "country_name": country_labels.get(cqid),
                    "status":       "ok",
                })

    return pd.DataFrame(rows)


def collect_player_nationalities(
    penalties_path: str | Path = "results/parsed-data/penalties_all_seasons.parquet",
    output_path: str | Path = "results/parsed-data/player_nationalities_wikidata.parquet",
    cache_path: str | Path = "results/parsed-data/wikidata_player_cache.jsonl",
    sleep: float = 0.2,
    search_limit: int = 5,
) -> pd.DataFrame:
    """
    Read penalties_all_seasons.parquet, collect unique taker_name + gk_name,
    resolve them against Wikidata, and write a tidy parquet.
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
        names, cache_path=cache_path, sleep=sleep, search_limit=search_limit,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output_path, index=False, compression="zstd")
    print(f"[INFO] Written {output_path} ({len(out)} rows, "
          f"{out['player_name'].nunique()} players)")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--penalties-path",
                        default="results/parsed-data/penalties_all_seasons.parquet")
    parser.add_argument("--output-path",
                        default="results/parsed-data/player_nationalities_wikidata.parquet")
    parser.add_argument("--cache-path",
                        default="results/parsed-data/wikidata_player_cache.jsonl")
    parser.add_argument("--sleep", type=float, default=0.2,
                        help="Seconds to sleep between names (default: 0.2)")
    parser.add_argument("--search-limit", type=int, default=5,
                        help="Top-N wbsearchentities candidates to consider")
    args = parser.parse_args()

    collect_player_nationalities(
        penalties_path=args.penalties_path,
        output_path=args.output_path,
        cache_path=args.cache_path,
        sleep=args.sleep,
        search_limit=args.search_limit,
    )