"""
build_penalty_lineups_df.py
---------------------------
Build a tidy DataFrame of the players on the field at the moment of every
penalty kick from Opta/WhoScored match JSON feeds.

Long-format companion to build_penalty_df: one row per (penalty x player on
field). Join against penalties_all on (match_id, event_id).

Public API
----------
build_penalty_lineups_dataframe(data, match_id="", competition="", season="") -> pd.DataFrame
    Parse a single already-loaded JSON dict and return a DataFrame with one
    row per player on the field at the moment of each penalty.

collect_penalty_lineups(data_dir, output_dir=None, competition="", season="") -> pd.DataFrame
    Map build_penalty_lineups_dataframe over every *.json file in `data_dir`
    and concatenate the results.

collect_all_penalty_lineups(events_root, output_dir, n_workers) -> pd.DataFrame
    Iterate over every season subdirectory in `events_root` and call
    collect_penalty_lineups() for each one.

Columns produced (one row = one player on the field at one penalty)
-------------------------------------------------------------------
  match_id          : filename stem (e.g. "1729253")
  competition       : competition name (passed in as parameter)
  season            : season label (passed in as parameter)
  event_id          : unique Opta event id of the penalty shot
                      (join key with penalties_all)
  is_shootout       : True if the penalty is part of a shootout
  player_id         : Opta playerId of a player on the field at the kick
  player_name       : player name
  team_id           : teamId of this player's side
  team_name         : name of this player's side
  ha                : "home" or "away"
  is_taking_team    : True if this player's side is the one taking the kick
  position          : position code from the roster (e.g. "GK", "DC", "FW")
  shirt_no          : shirt number
  is_starter        : True if player was in the starting XI
  minutes_on_pitch  : minutes the player has been on the field at time of kick
  is_taker          : True if this player took the penalty
  is_gk             : True if this player is the goalkeeper facing the kick
"""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from src.io_utils import iter_data_files, iter_subdirs, load_json, match_id_from_path


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _load_feed(path: Path) -> dict:
    """Load a JSON feed from disk, handling double-encoded payloads."""
    data = load_json(path)

    if data is None:
        raise ValueError(f"{path.name}: file contains null.")

    if isinstance(data, str):
        data = json.loads(data)

    if not isinstance(data, dict):
        raise ValueError(
            f"{path.name}: expected a JSON object at the root level, "
            f"got {type(data).__name__!r}."
        )

    return data


def _has_qualifier(qualifiers: list, display_name: str) -> bool:
    return any(q.get("type", {}).get("displayName") == display_name for q in qualifiers)


# ---------------------------------------------------------------------------
# Core parser  (single match)
# ---------------------------------------------------------------------------

SHOOTOUT_PERIOD_VALUES = {5}
PENALTY_SHOT_TYPES = {"SavedShot", "Goal", "MissedShots", "ShotOnPost"}


def build_penalty_lineups_dataframe(
    data: dict,
    match_id: str = "",
    competition: str = "",
    season: str = "",
) -> pd.DataFrame:
    """
    Parse a single match feed dict and return a tidy DataFrame with one row
    per player on the field at the moment of each penalty. Returns an empty
    DataFrame if the match contains no penalties.
    """
    if isinstance(data, str):
        data = json.loads(data)

    player_names: dict = data.get("playerIdNameDictionary", {})
    home_block = data.get("home", {})
    away_block = data.get("away", {})

    home_team_id = home_block.get("teamId")
    away_team_id = away_block.get("teamId")
    home_team_name = home_block.get("name")
    away_team_name = away_block.get("name")

    all_events: list = data.get("events", [])

    # Per-player roster lookup: playerId -> (team_id, team_name, ha, position,
    # shirt_no, is_starter)
    player_meta: dict[int, dict] = {}
    for block, ha, team_id, team_name in (
        (home_block, "home", home_team_id, home_team_name),
        (away_block, "away", away_team_id, away_team_name),
    ):
        for p in block.get("players", []):
            pid = p.get("playerId")
            if pid is None:
                continue
            player_meta[pid] = {
                "team_id":    team_id,
                "team_name":  team_name,
                "ha":         ha,
                "position":   p.get("position"),
                "shirt_no":   p.get("shirtNo"),
                "is_starter": bool(p.get("isFirstEleven")),
            }

    starter_ids: set[int] = {pid for pid, m in player_meta.items() if m["is_starter"]}

    # Substitution-on / off and red-card minute lookups
    sub_on_minute: dict[int, int] = {}
    sub_off_minute: dict[int, int] = {}
    red_card_minute: dict[int, int] = {}
    for e in all_events:
        etype = e.get("type", {}).get("displayName")
        pid = e.get("playerId")
        emin = e.get("expandedMinute")
        if pid is None or emin is None:
            continue
        if etype == "SubstitutionOn":
            sub_on_minute[pid] = emin
        elif etype == "SubstitutionOff":
            sub_off_minute[pid] = emin
        elif etype == "Card" and any(
            q.get("type", {}).get("displayName") in ("Red", "SecondYellow")
            for q in e.get("qualifiers", [])
        ):
            red_card_minute[pid] = emin

    # Index PenaltyFaced by (defending_team_id, expandedMinute) for GK lookup
    pf_index: dict = {
        (e.get("teamId"), e.get("expandedMinute")): e
        for e in all_events
        if e.get("type", {}).get("displayName") == "PenaltyFaced"
    }

    penalty_shots = [
        e for e in all_events
        if e.get("type", {}).get("displayName") in PENALTY_SHOT_TYPES
        and _has_qualifier(e.get("qualifiers", []), "Penalty")
    ]

    rows = []

    for shot in penalty_shots:
        event_id = shot.get("id")
        expanded_minute = shot.get("expandedMinute")
        period_val = shot.get("period", {}).get("value")
        is_shootout = period_val in SHOOTOUT_PERIOD_VALUES

        taker_id = shot.get("playerId")
        taking_team_id = shot.get("teamId")
        defending_team_id = (
            away_team_id if taking_team_id == home_team_id else home_team_id
        )
        pf = pf_index.get((defending_team_id, expanded_minute))
        gk_id = pf.get("playerId") if pf else None

        for pid, meta in player_meta.items():
            # Determine when this player came on the field (None = never)
            if pid in starter_ids:
                on_at = 0
            elif pid in sub_on_minute:
                on_at = sub_on_minute[pid]
            else:
                continue  # never entered the match

            if on_at >= expanded_minute:
                continue  # came on after the kick

            # Determine when (if ever) they left the field
            off_minute = sub_off_minute.get(pid)
            rc_minute = red_card_minute.get(pid)
            if rc_minute is not None and (off_minute is None or rc_minute < off_minute):
                off_minute = rc_minute

            if off_minute is not None and off_minute < expanded_minute:
                continue  # already off the pitch

            minutes_on_pitch = expanded_minute - on_at

            rows.append({
                "match_id":          match_id,
                "competition":       competition,
                "season":            season,
                "event_id":          event_id,
                "is_shootout":       is_shootout,
                "player_id":         pid,
                "player_name":       player_names.get(str(pid), str(pid)),
                "team_id":           meta["team_id"],
                "team_name":         meta["team_name"],
                "ha":                meta["ha"],
                "is_taking_team":    meta["team_id"] == taking_team_id,
                "position":          meta["position"],
                "shirt_no":          meta["shirt_no"],
                "is_starter":        meta["is_starter"],
                "minutes_on_pitch":  minutes_on_pitch,
                "is_taker":          pid == taker_id,
                "is_gk":             pid == gk_id,
            })

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Directory-level collector
# ---------------------------------------------------------------------------

def _process_single_file(args: tuple) -> tuple[str, pd.DataFrame | None, str | None]:
    """Worker function for parallel processing. Must be at module level for pickling."""
    path, competition, season = args
    path = Path(path)
    try:
        df = build_penalty_lineups_dataframe(
            _load_feed(path),
            match_id=match_id_from_path(path),
            competition=competition,
            season=season,
        )
        return (path.name, df if not df.empty else None, None)
    except Exception as exc:
        return (path.name, None, str(exc))


def collect_penalty_lineups(
    data_dir: str | Path,
    output_dir: str | Path | None = None,
    competition: str = "",
    season: str = "",
    write_intermediate: bool = False,
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Map build_penalty_lineups_dataframe over every *.json file in `data_dir`
    and concatenate the results into one DataFrame.

    Parameters
    ----------
    data_dir : str or Path
        Directory containing WhoScored/Opta match JSON files.

    output_dir : str, Path, or None  (default: None)
        Optional directory for parquet output. When provided:
          - output_dir/penalty_lineups_all.parquet  - the full combined table.
          - output_dir/parse_errors.log             - log of parse failures.
        When write_intermediate is True, also writes:
          - output_dir/intermediate/<match_id>.parquet  - one file per match
            that contains at least one penalty.

    competition, season : str
        Labels embedded in every row.

    write_intermediate : bool  (default: False)
        Whether to write per-match parquet files to output_dir/intermediate/.

    n_workers : int  (default: 1)
        Number of parallel workers. 1 = sequential (no multiprocessing).
    """
    data_dir = Path(data_dir)
    json_files = list(iter_data_files(data_dir, [".json"]))

    if not json_files:
        raise FileNotFoundError(f"No *.json files found in {data_dir}")

    if output_dir is not None:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        if write_intermediate:
            intermediate_dir = output_dir / "intermediate"
            intermediate_dir.mkdir(parents=True, exist_ok=True)

    work_items = [(str(p), competition, season) for p in json_files]

    if n_workers > 1:
        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            results = list(pool.map(_process_single_file, work_items))
    else:
        results = [_process_single_file(item) for item in work_items]

    frames = []
    errors = []
    for filename, df, error in results:
        if error is not None:
            errors.append((filename, error))
            print(f"[WARN] Skipping {filename}: {error}")
        elif df is not None:
            frames.append(df)
            if output_dir is not None and write_intermediate:
                stem = match_id_from_path(filename)
                out_path = intermediate_dir / f"{stem}.parquet"
                df.to_parquet(out_path, index=False, compression="zstd")
                print(f"[INFO] Written {out_path}")

    combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    if output_dir is not None:
        if not combined.empty:
            all_path = output_dir / "penalty_lineups_all.parquet"
            combined.to_parquet(all_path, index=False, compression="zstd")
            print(f"[INFO] Written combined file -> {all_path}  ({len(combined)} rows)")

        if errors:
            log_path = output_dir / "parse_errors.log"
            with open(log_path, "w", encoding="utf-8") as f:
                for filename, reason in errors:
                    f.write(f"{filename}\t{reason}\n")
            print(f"[INFO] Written error log -> {log_path}  ({len(errors)} failures)")

    return combined


# ---------------------------------------------------------------------------
# Wrapper: run collect_penalty_lineups() for every season directory
# ---------------------------------------------------------------------------

def collect_all_penalty_lineups(
    events_root: str | Path = "data/WhoScored/events",
    output_dir: str | Path = "results/parsed-data",
    write_intermediate: bool = False,
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Iterate over every subdirectory in `events_root` and call
    collect_penalty_lineups() for each one.  Directory names are expected to
    follow the pattern ``{COUNTRY}-{League}_{SSSS}``
    (e.g. ``ENG-Premier League_2324``).

    Returns the combined DataFrame across all seasons/competitions.
    """
    events_root = Path(events_root)
    output_dir = Path(output_dir)

    season_dirs = list(iter_subdirs(events_root))

    if not season_dirs:
        raise FileNotFoundError(f"No subdirectories found in {events_root}")

    all_frames = []
    for season_dir in season_dirs:
        name = season_dir.name  # e.g. "ENG-Premier League_2324"
        parts = name.rsplit("_", 1)
        if len(parts) == 2 and len(parts[1]) == 4 and parts[1].isdigit():
            competition = parts[0]
            season_code = parts[1]
            first_half = int(season_code[:2])
            second_half = int(season_code[2:])
            if (first_half + 1) % 100 == second_half:
                century = "19" if first_half >= 50 else "20"
                season_label = f"{century}{season_code[:2]}/{season_code[2:]}"
            else:
                season_label = season_code
        else:
            competition = name
            season_label = ""

        print(f"\n{'='*60}")
        print(f"Processing: {name}  (competition={competition}, season={season_label})")
        print(f"{'='*60}")

        try:
            df = collect_penalty_lineups(
                data_dir=season_dir,
                output_dir=output_dir / name,
                competition=competition,
                season=season_label,
                write_intermediate=write_intermediate,
                n_workers=n_workers,
            )
            if not df.empty:
                all_frames.append(df)
                print(f"  -> {len(df)} player-rows found")
            else:
                print(f"  -> No penalties found")
        except Exception as exc:
            print(f"  -> ERROR: {exc}")

    combined = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()

    if not combined.empty:
        all_path = output_dir / "penalty_lineups_all_seasons.parquet"
        all_path.parent.mkdir(parents=True, exist_ok=True)
        combined.to_parquet(all_path, index=False, compression="zstd")
        print(f"\n[INFO] Written combined file -> {all_path}  ({len(combined)} rows)")

    # Aggregate per-directory parse_errors.log into a single file
    all_errors = []
    for season_dir in season_dirs:
        name = season_dir.name
        log_path = output_dir / name / "parse_errors.log"
        if log_path.exists():
            with open(log_path, encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line:
                        all_errors.append(f"{name}\t{line}")

    if all_errors:
        all_log_path = output_dir / "parse_errors_all_seasons.log"
        with open(all_log_path, "w", encoding="utf-8") as f:
            for entry in all_errors:
                f.write(entry + "\n")
        print(f"[INFO] Written combined error log -> {all_log_path}  ({len(all_errors)} failures)")

    return combined


if __name__ == "__main__":
    collect_all_penalty_lineups()
