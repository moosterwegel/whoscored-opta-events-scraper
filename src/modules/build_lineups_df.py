"""
build_lineups_df.py
-------------------
Build a tidy DataFrame of match lineups from Opta/WhoScored match JSON feeds.

Public API
----------
build_lineups_dataframe(data, match_id="", competition="", season="") -> pd.DataFrame
    Parse a single already-loaded JSON dict and return a DataFrame
    with one row per player per match.

collect_lineups(data_dir, output_dir=None, competition="", season="") -> pd.DataFrame
    Map build_lineups_dataframe over every *.json file in `data_dir`,
    concatenate the results, and return the combined DataFrame.

    When output_dir is provided:
      - The combined DataFrame is written to output_dir/lineups_all.csv

collect_all_lineups(events_root, output_dir, n_workers) -> pd.DataFrame
    Iterate over every season subdirectory in `events_root` and call
    collect_lineups() for each one.

Columns produced (one row = one player in a match)
---------------------------------------------------
  match_id            : filename stem (e.g. "1729253")
  competition         : competition name (passed in as parameter)
  season              : season label (passed in as parameter)
  match_date          : match date (YYYY-MM-DD)
  match_hour          : kick-off hour in 24h format (0-23); None if not in feed
  venue               : stadium name
  home_team_id        : teamId of the home side
  away_team_id        : teamId of the away side
  home_team_name      : name of the home side
  away_team_name      : name of the away side
  team_id             : teamId of this player's side
  team_name           : name of this player's side
  ha                  : "home" or "away"
  formation_name      : formation used at kick-off (e.g. "442", "4231")
  player_id           : Opta playerId
  player_name         : player name
  position            : position code from the roster (e.g. "GK", "DC", "MC", "FW")
  shirt_no            : shirt number
  age                 : player age at time of match (years)
  height              : player height in cm (None if not in feed)
  weight              : player weight in kg (None if not in feed)
  is_first_eleven     : True if player was in the starting XI
  is_captain          : True if player was captain at kick-off
  formation_x         : horizontal position in the kick-off formation (0-10 scale);
                        None for substitutes
  formation_y         : vertical position in the kick-off formation (0-10 scale);
                        None for substitutes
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
    """
    Load a JSON feed from disk.

    Handles the case where the file contains a JSON-encoded string at the root
    level (i.e. the dict is double-encoded).
    """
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


def _kickoff_formation(team_block: dict) -> dict | None:
    """Return the formation active at kick-off (startMinuteExpanded == 0)."""
    for formation in team_block.get("formations", []):
        if formation.get("startMinuteExpanded") == 0:
            return formation
    return None


def _parse_team_players(
    team_block: dict,
    ha: str,
) -> list[dict]:
    """
    Return a list of player dicts for one team, enriched with formation
    position data from the kick-off formation.
    """
    formation = _kickoff_formation(team_block)
    raw_name = formation.get("formationName") if formation else None
    formation_name = str(raw_name) if raw_name is not None else None
    captain_id = formation.get("captainPlayerId") if formation else None

    # Build a map: playerId -> (formation_x, formation_y) for starters
    position_map: dict[int, tuple] = {}
    if formation:
        starter_ids = formation.get("playerIds", [])
        formation_positions = formation.get("formationPositions", [])
        for i, pos in enumerate(formation_positions):
            if i < len(starter_ids):
                pid = starter_ids[i]
                position_map[pid] = (
                    pos.get("horizontal"),
                    pos.get("vertical"),
                )

    rows = []
    for player in team_block.get("players", []):
        pid = player.get("playerId")
        form_x, form_y = position_map.get(pid, (None, None))
        rows.append({
            "ha":           ha,
            "formation_name": formation_name,
            "player_id":    pid,
            "player_name":  player.get("name"),
            "position":     player.get("position"),
            "shirt_no":     player.get("shirtNo"),
            "age":          player.get("age"),
            "height":       player.get("height"),
            "weight":       player.get("weight"),
            "is_first_eleven": player.get("isFirstEleven", False),
            "is_captain":   pid == captain_id if pid is not None else False,
            "formation_x":  form_x,
            "formation_y":  form_y,
        })
    return rows


# ---------------------------------------------------------------------------
# Core parser  (single match)
# ---------------------------------------------------------------------------

def build_lineups_dataframe(
    data: dict,
    match_id: str = "",
    competition: str = "",
    season: str = "",
) -> pd.DataFrame:
    """
    Parse a single match feed dict and return a tidy DataFrame,
    one row per player. Returns an empty DataFrame if no player data
    is found.
    """
    if isinstance(data, str):
        data = json.loads(data)

    home_block = data.get("home", {})
    away_block = data.get("away", {})

    home_team_id   = home_block.get("teamId")
    away_team_id   = away_block.get("teamId")
    home_team_name = home_block.get("name")
    away_team_name = away_block.get("name")

    # Match meta
    match_date = data.get("startDate", "")[:10] or None
    start_time = data.get("startTime", "")
    try:
        # startTime is ISO format: "2020-12-26T17:30:00"
        match_hour = int(start_time.split("T")[1].split(":")[0]) if start_time and "T" in start_time else None
    except (ValueError, AttributeError, IndexError):
        match_hour = None
    venue = data.get("venueName")

    rows = []
    for team_block, ha, team_id, team_name in (
        (home_block, "home", home_team_id, home_team_name),
        (away_block, "away", away_team_id, away_team_name),
    ):
        for player_row in _parse_team_players(team_block, ha):
            rows.append({
                "match_id":       match_id,
                "competition":    competition,
                "season":         season,
                "match_date":     match_date,
                "match_hour":     match_hour,
                "venue":          venue,
                "home_team_id":   home_team_id,
                "away_team_id":   away_team_id,
                "home_team_name": home_team_name,
                "away_team_name": away_team_name,
                "team_id":        team_id,
                "team_name":      team_name,
                **player_row,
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
        df = build_lineups_dataframe(
            _load_feed(path),
            match_id=match_id_from_path(path),
            competition=competition,
            season=season,
        )
        return (path.name, df if not df.empty else None, None)
    except Exception as exc:
        return (path.name, None, str(exc))


def collect_lineups(
    data_dir: str | Path,
    output_dir: str | Path | None = None,
    competition: str = "",
    season: str = "",
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Map build_lineups_dataframe over every *.json file in `data_dir`
    and concatenate the results into one DataFrame.

    Parameters
    ----------
    data_dir : str or Path
        Directory containing WhoScored/Opta match JSON files.

    output_dir : str, Path, or None  (default: None)
        Optional directory for CSV output. When provided:
          - output_dir/lineups_all.csv   – the full combined table.
          - output_dir/parse_errors.log  – log of files that failed to parse.

    competition : str
        Competition name to embed in every row.

    season : str
        Season label to embed in every row.

    n_workers : int  (default: 1)
        Number of parallel workers. 1 = sequential (no multiprocessing).

    Returns
    -------
    pd.DataFrame
        All player rows across every match, reset-indexed.
    """
    data_dir = Path(data_dir)
    json_files = list(iter_data_files(data_dir, [".json"]))

    if not json_files:
        raise FileNotFoundError(f"No *.json files found in {data_dir}")

    if output_dir is not None:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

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

    combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    if output_dir is not None:
        if not combined.empty:
            all_path = output_dir / "lineups_all.parquet"
            combined.to_parquet(all_path, index=False, compression="zstd")
            print(f"[INFO] Written combined file → {all_path}  ({len(combined)} rows)")

        if errors:
            log_path = output_dir / "parse_errors.log"
            with open(log_path, "w", encoding="utf-8") as f:
                for filename, reason in errors:
                    f.write(f"{filename}\t{reason}\n")
            print(f"[INFO] Written error log → {log_path}  ({len(errors)} failures)")

    return combined


# ---------------------------------------------------------------------------
# Wrapper: run collect_lineups() for every season directory
# ---------------------------------------------------------------------------

def collect_all_lineups(
    events_root: str | Path = "data/WhoScored/events",
    output_dir: str | Path = "results/parsed-data",
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Iterate over every subdirectory in `events_root` and call
    collect_lineups() for each one.  Directory names are expected to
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
            df = collect_lineups(
                data_dir=season_dir,
                output_dir=output_dir / name,
                competition=competition,
                season=season_label,
                n_workers=n_workers,
            )
            if not df.empty:
                all_frames.append(df)
                print(f"  -> {len(df)} player rows found")
            else:
                print(f"  -> No player data found")
        except Exception as exc:
            print(f"  -> ERROR: {exc}")

    combined = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()

    if not combined.empty:
        all_path = output_dir / "lineups_all_seasons.parquet"
        all_path.parent.mkdir(parents=True, exist_ok=True)
        combined.to_parquet(all_path, index=False, compression="zstd")
        print(f"\n[INFO] Written combined file → {all_path}  ({len(combined)} rows)")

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
        print(f"[INFO] Written combined error log → {all_log_path}  ({len(all_errors)} failures)")

    return combined


if __name__ == "__main__":
    collect_all_lineups()
