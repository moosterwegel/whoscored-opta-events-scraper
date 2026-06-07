"""
penalty_events.py
-----------------
Build a tidy DataFrame of penalty kick events from Opta/WhoScored match JSON feeds.

Public API
----------
build_penalty_dataframe(data, match_id="", competition="", season="") -> pd.DataFrame
    Parse a single already-loaded JSON dict and return a DataFrame
    with one row per penalty kick.

collect_penalties(data_dir, output_dir=None, competition="", season="") -> pd.DataFrame
    Map build_penalty_dataframe over every *.json file in `data_dir`,
    concatenate the results, and return the combined DataFrame.
    Equivalent to purrr::map(files, parse_fn) |> list_rbind() in R.

    When output_dir is provided:
      - One CSV per match is written to output_dir/intermediate/<match_id>.csv
      - The combined DataFrame is written to output_dir/penalties_all.csv

Columns produced (one row = one penalty kick)
---------------------------------------------
  match_id                : filename stem (e.g. "1729253")
  competition             : competition name (passed in as parameter)
  season                  : season label (passed in as parameter)
  match_date              : match date (YYYY-MM-DD)
  match_hour              : kick-off hour in 24h format (0-23); None if not in feed
  venue                   : stadium name
  home_team_id            : teamId of the home side
  away_team_id            : teamId of the away side
  home_team_name          : name of the home side
  away_team_name          : name of the away side
  minute                  : match minute the penalty was taken
  second                  : second within that minute
  expanded_minute         : expanded minute (accounts for added time)
  period                  : FirstHalf / SecondHalf
  is_shootout             : True if the penalty is part of a shootout (PenaltyShootout period)
  taker_id                : playerId of the penalty taker
  taker_name              : name of the penalty taker
  taker_age               : age of the penalty taker at time of match (from player roster)
  taker_position          : position of the taker (from player roster, e.g. FW, MC, DC, Sub)
  taking_team_id          : teamId of the side taking the penalty
  taking_team_name        : name of the side taking the penalty
  taking_team_ha          : "home" or "away"
  gk_id                   : playerId of the goalkeeper facing the penalty
  gk_name                 : name of the goalkeeper
  gk_height               : goalkeeper height in cm (from player roster data)
  gk_weight               : goalkeeper weight in kg (from player roster data)
  gk_age                  : age of the goalkeeper at time of match (from player roster)
  goal_mouth_y            : lateral position on goal mouth (0-100 scale)
  goal_mouth_z            : height on goal mouth (0-100 scale)
  kick_foot               : "Right", "Left", or None
  outcome                 : "Goal" / "Saved" / "Missed" / "Post"
  is_saved                : True if the goalkeeper saved the shot
  score_at_time           : regular-time scoreline at moment of kick, e.g. "1-1" (home-away);
                            frozen at the end of extra time for shootout kicks
  home_score_at_time      : home regular-time goals before this kick (excludes shootout goals)
  away_score_at_time      : away regular-time goals before this kick (excludes shootout goals)
  fouled_player_id        : playerId of the player who won the penalty (may be None
                            for handballs or incidents where the feed does not attribute
                            a specific fouled player — e.g. match 1376160 where Doherty
                            committed a handball; the defensive foul event names Doherty
                            but the offensive/fouled side has no playerId)
  fouled_player_name      : name of that player (None when fouled_player_id is None)
  foul_type               : nature of the offence that won the penalty:
                            "Handball"    – handball (no penalty-won credit, so the
                                            offensive Foul event has no playerId)
                            "AerialFoul"  – physical foul in an aerial challenge
                            "Obstruction" – physical foul tagged as obstruction
                            "Foul"        – generic physical foul (the feed does not
                                            sub-classify tackle/push/trip/pull)
                            None          – no foul event found (e.g. shootout kicks)
  home_players_on_field   : home-team players on field at time of kick
  away_players_on_field   : away-team players on field at time of kick
  home_red_cards_before   : red cards received by home team before this kick
  away_red_cards_before   : red cards received by away team before this kick
  attendance              : number of people attending the match
  taker_is_captain        : True if the penalty taker is the captain of their team
                            at the time of the kick (based on active formation)
  event_id                : unique Opta event id of the penalty shot
  shootout_seq_total      : 1-based sequence number in shootout (None for in-play pens)
  shootout_seq_home       : shootout sequence for home team kicks only (None for in-play)
  shootout_seq_away       : shootout sequence for away team kicks only (None for in-play)
  shootout_team_kick_seq_nr : per-team kick sequence number within the shootout;
                            equals shootout_seq_home for home kicks, shootout_seq_away
                            for away kicks, None for in-play penalties
  shootout_score_home     : home shootout goals scored before this kick (None for in-play)
  shootout_score_away     : away shootout goals scored before this kick (None for in-play)
  taker_minutes_on_pitch  : minutes the taker has been on the field at time of kick
  taker_is_sub            : True if the taker was substituted on (not in starting XI)
  taker_sub_on_minute     : expanded minute the taker was substituted on (None if they
                            started or the substitution was not recorded)
  gk_minutes_on_pitch     : minutes the goalkeeper has been on the field at time of kick
  gk_is_sub               : True if the goalkeeper was substituted on
  gk_sub_on_minute        : expanded minute the goalkeeper was substituted on (None if
                            they started or the substitution was not recorded)
  time_since_foul         : minutes between the foul that won the penalty and the kick
                            (None for shootout penalties or when foul not found)
  home_fouls_before       : fouls committed by the home team before this kick
  away_fouls_before       : fouls committed by the away team before this kick
  home_yellow_cards_before : yellow cards received by the home team before this kick
  away_yellow_cards_before : yellow cards received by the away team before this kick
  taker_touches_before     : on-ball touches by the taker before this kick.
                             Counts Pass, BallTouch, TakeOn, Dispossessed, shots
                             (always); Aerial and Tackle (only if successful);
                             Interception, BallRecovery, Clearance (inherently
                             successful). Excludes Foul/Card/Sub/GK events.
  taker_fouls_before       : fouls committed by the penalty taker before this kick
  taker_yellow_cards_before: yellow cards received by the taker before this kick
  taker_red_cards_before   : red cards received by the taker before this kick
  gk_movement             : goalkeeper movement when facing the penalty:
                            "Diving" or "Standing" (from DivingSave / StandingSave
                            qualifiers on the PenaltyFaced event)
  gk_dive_direction       : direction the goalkeeper dove: "Left", "Right", or None
                            (only present when gk_movement is "Diving")
  gk_save_outcome         : goalkeeper-specific outcome: "Saved", "Missed",
                            or "WentWide" (from KeeperSaved / KeeperMissed /
                            KeeperWentWide qualifiers)
  rebound                 : "Danger" if the save produced a dangerous rebound,
                            "Safe" if parried to safety; None for goals/misses/posts
                            or when the Save event is absent from the feed
  score_diff_taking_team  : signed regular-time score differential from taking team's perspective
                            (frozen at end of extra time for shootout kicks)
  referee_id              : Opta officialId of the match referee (None if not in feed)
  referee_name            : full name of the match referee (None if not in feed)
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
    level (i.e. the dict is double-encoded).  In that situation json.load()
    returns a str, so we decode it a second time before returning.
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


def _get_qualifier(qualifiers: list, display_name: str) -> str | None:
    """Return the value of a named qualifier, or None if absent."""
    for q in qualifiers:
        if q.get("type", {}).get("displayName") == display_name:
            return q.get("value")
    return None


def _has_qualifier(qualifiers: list, display_name: str) -> bool:
    return any(q.get("type", {}).get("displayName") == display_name for q in qualifiers)


# Qualifiers Opta attaches to a Foul event that describe the physical offence.
# Checked in order; the first match wins.
_PHYSICAL_FOUL_QUALIFIERS = ("AerialFoul", "Obstruction")


def _classify_foul_type(off_foul: dict | None, def_foul: dict | None,
                        fouled_player_id) -> str | None:
    """Classify the offence that won a penalty from its Foul event(s).

    Opta awards no "penalty won" for a handball, so a handball produces an
    Offensive penalty-Foul event with *no* playerId (no attacker is credited),
    whereas a physical foul (tackle / push / trip / pull) credits the fouled
    attacker. We use that to separate handballs from physical fouls:

      "Handball"   – offensive penalty foul present but no fouled player credited
      "AerialFoul" – physical foul tagged as an aerial challenge
      "Obstruction"– physical foul tagged as obstruction
      "Foul"       – generic physical foul (the feed does not sub-classify
                     tackle vs push vs trip vs pull/hold)
      None         – no foul event found (e.g. shootout kicks)
    """
    if off_foul is None and def_foul is None:
        return None
    # Handball: an offensive foul exists but no player is credited the penalty.
    if off_foul is not None and fouled_player_id is None:
        return "Handball"
    names: set = set()
    for fe in (off_foul, def_foul):
        if fe:
            names |= {
                (q.get("type") or {}).get("displayName")
                for q in fe.get("qualifiers", [])
            }
    for q in _PHYSICAL_FOUL_QUALIFIERS:
        if q in names:
            return q
    return "Foul"


def _get_foot(qualifiers: list) -> str | None:
    """Return 'Right', 'Left', or None from RightFoot/LeftFoot qualifiers."""
    for q in qualifiers:
        name = q.get("type", {}).get("displayName", "")
        if name == "RightFoot":
            return "Right"
        if name == "LeftFoot":
            return "Left"
    return None


def _benefiting_team_id(event: dict, home_team_id: int, away_team_id: int) -> int:
    """
    Return the team that benefits from a goal event.

    WhoScored records own goals with teamId set to the team of the player who
    put the ball into their own net, plus an "OwnGoal" qualifier. The goal
    counts for the OPPOSING team, so we flip the attribution here.
    """
    scoring_team = event.get("teamId")
    if _has_qualifier(event.get("qualifiers", []), "OwnGoal"):
        return away_team_id if scoring_team == home_team_id else home_team_id
    return scoring_team


def _resolve_score(goal_events: list, before_em: int, before_sec: int,
                   home_team_id: int, away_team_id: int) -> tuple[int, int]:
    """Return (home_goals, away_goals) scored strictly before (before_em, before_sec)."""
    home_goals = away_goals = 0
    for e in goal_events:
        if (e.get("expandedMinute", 999), e.get("second", 0)) < (before_em, before_sec):
            beneficiary = _benefiting_team_id(e, home_team_id, away_team_id)
            if beneficiary == home_team_id:
                home_goals += 1
            else:
                away_goals += 1
    return home_goals, away_goals


def _red_cards_before(red_card_events: list, at_expanded_minute: int,
                      home_team_id: int) -> tuple[int, int]:
    """
    Return (home_reds, away_reds) issued strictly before `at_expanded_minute`.
    Includes both straight reds and second yellows.
    """
    home_reds = away_reds = 0
    for e in red_card_events:
        if e.get("expandedMinute", 999) < at_expanded_minute:
            if e.get("teamId") == home_team_id:
                home_reds += 1
            else:
                away_reds += 1
    return home_reds, away_reds


def _players_on_field(home_reds: int, away_reds: int) -> tuple[int, int]:
    """Derive players on field from red card counts."""
    return 11 - home_reds, 11 - away_reds


def _get_taker_position(taker_id: int, home_block: dict, away_block: dict,
                        taking_team_id: int) -> str | None:
    """Return the taker's position from the player roster (e.g. 'FW', 'MC', 'DC')."""
    team_block = home_block if home_block.get("teamId") == taking_team_id else away_block
    for p in team_block.get("players", []):
        if p.get("playerId") == taker_id:
            return p.get("position")
    return None



def _get_captain_id(expanded_minute: int, team_block: dict) -> int | None:
    """Return the captainPlayerId from the active formation at the given minute."""
    formations = team_block.get("formations", [])
    active_formation = None
    for formation in formations:
        start = formation.get("startMinuteExpanded", 0)
        end = formation.get("endMinuteExpanded", 9999)
        if start <= expanded_minute <= end:
            active_formation = formation
            break

    if active_formation is None and formations:
        active_formation = max(formations, key=lambda f: f.get("endMinuteExpanded", 0))

    if active_formation is None:
        return None

    return active_formation.get("captainPlayerId")


# ---------------------------------------------------------------------------
# Core parser  (single match)
# ---------------------------------------------------------------------------

def build_penalty_dataframe(
    data: dict,
    match_id: str = "",
    competition: str = "",
    season: str = "",
) -> pd.DataFrame:
    """
    Parse a single match feed dict and return a tidy DataFrame,
    one row per penalty kick. Returns an empty DataFrame if the match
    contains no penalties.
    """
    if isinstance(data, str):
        data = json.loads(data)

    player_names: dict = data.get("playerIdNameDictionary", {})
    home_block = data.get("home", {})
    away_block = data.get("away", {})

    # Build player physical attributes lookup: playerId -> {height, weight, age}
    player_attrs: dict = {}
    for block in (home_block, away_block):
        for p in block.get("players", []):
            pid = p.get("playerId")
            if pid is not None:
                player_attrs[pid] = {
                    "height": p.get("height"),
                    "weight": p.get("weight"),
                    "age": p.get("age"),
                }

    home_team_id: int = home_block.get("teamId")
    away_team_id: int = away_block.get("teamId")
    home_team_name: str = home_block.get("name", "Home")
    away_team_name: str = away_block.get("name", "Away")
    venue: str = data.get("venueName", "")
    match_date: str = data.get("startDate", "")[:10]  # "YYYY-MM-DD"
    _start_time: str = data.get("startTime", "")
    match_hour: int | None = int(_start_time[11:13]) if len(_start_time) >= 13 else None
    attendance: int | None = data.get("attendance")
    referee_block = data.get("referee") or {}
    referee_id: int | None = referee_block.get("officialId")
    referee_name: str | None = referee_block.get("name")

    all_events: list = data.get("events", [])

    SHOOTOUT_PERIOD_VALUES = {5}

    goal_events = [
        e for e in all_events
        if e.get("type", {}).get("displayName") == "Goal"
    ]
    # Regular-time goals only (excludes shootout period 5) – used for score_at_time etc.
    regular_goal_events = [
        e for e in goal_events
        if e.get("period", {}).get("value") not in SHOOTOUT_PERIOD_VALUES
    ]
    red_card_events = [
        e for e in all_events
        if e.get("type", {}).get("displayName") == "Card"
        and any(
            q.get("type", {}).get("displayName") in ("Red", "SecondYellow")
            for q in e.get("qualifiers", [])
        )
    ]

    # Index PenaltyFaced by (defending_team_id, expandedMinute)
    pf_index: dict = {
        (e.get("teamId"), e.get("expandedMinute")): e
        for e in all_events
        if e.get("type", {}).get("displayName") == "PenaltyFaced"
    }

    # Penalty-winning fouls, in chronological order. The feed is chronological
    # and every penalty kick is preceded by the Foul event that won it: the
    # offensive foul is credited to the taking team, the defensive foul to the
    # conceding team. We pair each kick to the most recent preceding foul of the
    # relevant team rather than using a fixed time window, because VAR-reviewed
    # penalties can be taken several minutes after the foul (the gap reaches ~14
    # expanded minutes; a window would silently drop those).
    penalty_fouls: list = sorted(
        (
            e for e in all_events
            if e.get("type", {}).get("displayName") == "Foul"
            and _has_qualifier(e.get("qualifiers", []), "Penalty")
        ),
        key=lambda e: (e.get("expandedMinute") or 0, e.get("second") or 0),
    )

    # Substitution-on index: playerId -> expandedMinute they entered
    sub_on_minute: dict[int, int] = {}
    for e in all_events:
        if e.get("type", {}).get("displayName") == "SubstitutionOn":
            pid = e.get("playerId")
            if pid is not None:
                sub_on_minute[pid] = e.get("expandedMinute", 0)

    # Set of players who started (isFirstEleven) – they entered at minute 0
    starter_set: set[int] = set()
    for block in (home_block, away_block):
        for p in block.get("players", []):
            if p.get("isFirstEleven"):
                starter_set.add(p.get("playerId"))

    # All foul events (for counting fouls before a penalty)
    foul_events = [
        e for e in all_events
        if e.get("type", {}).get("displayName") == "Foul"
    ]

    # All yellow card events
    yellow_card_events = [
        e for e in all_events
        if e.get("type", {}).get("displayName") == "Card"
        and any(
            q.get("type", {}).get("displayName") == "Yellow"
            for q in e.get("qualifiers", [])
        )
    ]

    # Index Save events (goalkeeper perspective) by (teamId, expandedMinute)
    # Used to extract rebound info (ParriedDanger / ParriedSafe) on saved penalties
    save_index: dict = {
        (e.get("teamId"), e.get("expandedMinute")): e
        for e in all_events
        if e.get("type", {}).get("displayName") == "Save"
        and _has_qualifier(e.get("qualifiers", []), "Penalty")
    }

    # Touch event types: counted regardless of outcome (the player handled the ball)
    TOUCH_TYPES_ALWAYS = {
        "Pass", "BallTouch", "TakeOn", "Dispossessed",
        "Goal", "SavedShot", "MissedShots", "ShotOnPost",
        "Interception", "BallRecovery", "Clearance",
    }
    # Touch event types: only counted when successful (failed = no contact)
    TOUCH_TYPES_IF_SUCCESSFUL = {"Aerial", "Tackle"}

    penalty_shot_types = {"SavedShot", "Goal", "MissedShots", "ShotOnPost"}
    penalty_shots = [
        e for e in all_events
        if e.get("type", {}).get("displayName") in penalty_shot_types
        and _has_qualifier(e.get("qualifiers", []), "Penalty")
    ]

    outcome_map = {
        "Goal":        "Goal",
        "SavedShot":   "Saved",
        "ShotOnPost":  "Post",
        "MissedShots": "Missed",
    }

    # Shootout sequence counters
    shootout_counter_total = 0
    shootout_counter_home = 0
    shootout_counter_away = 0

    # Running shootout goal tally, advanced as we walk the kicks in feed order.
    # shootout_score_home/away record the tally *before* the current kick, so
    # these are read first and incremented after. Deriving the running score
    # straight from the kick sequence (rather than re-counting goal events by
    # timestamp) keeps it consistent with shootout_seq_total and is immune to
    # the feed stamping several kicks with the same (expandedMinute, second).
    shootout_made_home = 0
    shootout_made_away = 0


    rows = []

    for shot in penalty_shots:
        qualifiers = shot.get("qualifiers", [])
        shot_type = shot.get("type", {}).get("displayName")
        expanded_minute = shot.get("expandedMinute")
        second = shot.get("second", 0)
        period_val = shot.get("period", {}).get("value")

        event_id = shot.get("id")
        outcome = outcome_map.get(shot_type, "Unknown")
        is_saved = shot_type == "SavedShot"
        is_shootout = period_val in SHOOTOUT_PERIOD_VALUES

        # Shootout sequence
        if is_shootout:
            shootout_counter_total += 1
            shootout_seq_total = shootout_counter_total
            if shot.get("teamId") == home_team_id:
                shootout_counter_home += 1
                shootout_seq_home = shootout_counter_home
                shootout_seq_away = None
            else:
                shootout_counter_away += 1
                shootout_seq_away = shootout_counter_away
                shootout_seq_home = None
        else:
            shootout_seq_total = None
            shootout_seq_home = None
            shootout_seq_away = None

        if not is_shootout:
            shootout_team_kick_seq_nr = None
        elif shootout_seq_home is not None:
            shootout_team_kick_seq_nr = shootout_seq_home
        else:
            shootout_team_kick_seq_nr = shootout_seq_away

        # Taker
        taker_id = shot.get("playerId")
        taker_name = player_names.get(str(taker_id), str(taker_id)) if taker_id else None
        taking_team_id = shot.get("teamId")
        taking_team_name = home_team_name if taking_team_id == home_team_id else away_team_name
        taking_team_ha = "home" if taking_team_id == home_team_id else "away"

        # Taker position from formations
        taker_position = _get_taker_position(
            taker_id, home_block, away_block, taking_team_id
        )

        # Captain check
        taking_team_block = home_block if taking_team_id == home_team_id else away_block
        captain_id = _get_captain_id(expanded_minute, taking_team_block)
        taker_is_captain = (taker_id is not None and taker_id == captain_id)

        # Goalkeeper – PenaltyFaced event belongs to the defending team
        defending_team_id = away_team_id if taking_team_id == home_team_id else home_team_id
        pf = pf_index.get((defending_team_id, expanded_minute))
        gk_id = pf.get("playerId") if pf else None
        gk_name = (
            player_names.get(str(gk_id), str(gk_id))
            if gk_id else None
        )
        gk_attrs = player_attrs.get(gk_id, {}) if gk_id else {}
        gk_height = gk_attrs.get("height")
        gk_weight = gk_attrs.get("weight")
        gk_age = gk_attrs.get("age")

        taker_attrs = player_attrs.get(taker_id, {}) if taker_id else {}
        taker_age = taker_attrs.get("age")

        # Goalkeeper movement & dive direction from PenaltyFaced qualifiers
        pf_quals = pf.get("qualifiers", []) if pf else []
        if _has_qualifier(pf_quals, "DivingSave"):
            gk_movement = "Diving"
        elif _has_qualifier(pf_quals, "StandingSave"):
            gk_movement = "Standing"
        else:
            gk_movement = None

        if _has_qualifier(pf_quals, "MissLeft"):
            gk_dive_direction = "Left"
        elif _has_qualifier(pf_quals, "MissRight"):
            gk_dive_direction = "Right"
        else:
            gk_dive_direction = None

        if _has_qualifier(pf_quals, "KeeperSaved"):
            gk_save_outcome = "Saved"
        elif _has_qualifier(pf_quals, "KeeperWentWide"):
            gk_save_outcome = "WentWide"
        elif _has_qualifier(pf_quals, "KeeperMissed"):
            gk_save_outcome = "Missed"
        else:
            gk_save_outcome = None

        # Rebound – only present on SavedShot; from the Save event on the
        # defending team at the same expanded minute
        if shot_type == "SavedShot":
            save_ev = save_index.get((defending_team_id, expanded_minute))
            save_quals = save_ev.get("qualifiers", []) if save_ev else []
            if _has_qualifier(save_quals, "ParriedDanger"):
                rebound = "Danger"
            elif _has_qualifier(save_quals, "ParriedSafe"):
                rebound = "Safe"
            else:
                rebound = None
        else:
            rebound = None

        # Goal mouth coords
        raw_y = _get_qualifier(qualifiers, "GoalMouthY")
        raw_z = _get_qualifier(qualifiers, "GoalMouthZ")
        goal_mouth_y = float(raw_y) if raw_y is not None else None
        goal_mouth_z = float(raw_z) if raw_z is not None else None

        # Kick foot
        kick_foot = _get_foot(qualifiers)

        # Regular-time score before this kick (frozen at end of extra time during shootouts)
        home_score, away_score = _resolve_score(
            regular_goal_events, expanded_minute, second, home_team_id, away_team_id
        )

        # Shootout score before this kick = the running tally of goals made by
        # earlier kicks in the sequence. Read the pre-kick score, then advance
        # the tally if this kick was scored.
        if is_shootout:
            shootout_score_home = shootout_made_home
            shootout_score_away = shootout_made_away
            if outcome == "Goal":
                if taking_team_id == home_team_id:
                    shootout_made_home += 1
                else:
                    shootout_made_away += 1
        else:
            shootout_score_home = None
            shootout_score_away = None

        # Red cards before this kick
        home_reds, away_reds = _red_cards_before(red_card_events, expanded_minute, home_team_id)

        # Players on field
        home_players, away_players = _players_on_field(home_reds, away_reds)

        # The foul that won the penalty is the most recent penalty-Foul before
        # the kick. Pair by team: the taking team's foul is the offensive one
        # (the player who won it, or no player for a handball — Opta credits no
        # "penalty won" for handball), the conceding team's is the defensive one
        # (the offender). Walk the chronologically-sorted fouls up to the kick
        # and keep the last of each team.
        #
        # Shootout kicks are never won by a foul, so we skip pairing entirely.
        # Without this guard, every shootout kick would walk the full list of
        # preceding penalty fouls and inherit the last in-play penalty foul of
        # its team, fabricating a fouled_player / foul_type for shootout rows.
        shot_key = (expanded_minute or 0, second or 0)
        off_foul = def_foul = None
        if not is_shootout:
            for fe in penalty_fouls:
                if (fe.get("expandedMinute") or 0, fe.get("second") or 0) > shot_key:
                    break
                if fe.get("teamId") == taking_team_id:
                    off_foul = fe
                elif fe.get("teamId") == defending_team_id:
                    def_foul = fe

        fouled_player_id = off_foul.get("playerId") if off_foul else None
        fouled_player_name = (
            player_names.get(str(fouled_player_id), str(fouled_player_id))
            if fouled_player_id else None
        )

        foul_type = _classify_foul_type(off_foul, def_foul, fouled_player_id)

        # Time on pitch & sub status for taker
        taker_is_sub = taker_id is not None and taker_id not in starter_set
        if taker_id is not None:
            if taker_id in starter_set:
                taker_minutes_on_pitch = expanded_minute
            elif taker_id in sub_on_minute:
                taker_minutes_on_pitch = expanded_minute - sub_on_minute[taker_id]
            else:
                taker_minutes_on_pitch = None
        else:
            taker_minutes_on_pitch = None

        # Time on pitch & sub status for goalkeeper
        gk_is_sub = gk_id is not None and gk_id not in starter_set
        if gk_id is not None:
            if gk_id in starter_set:
                gk_minutes_on_pitch = expanded_minute
            elif gk_id in sub_on_minute:
                gk_minutes_on_pitch = expanded_minute - sub_on_minute[gk_id]
            else:
                gk_minutes_on_pitch = None
        else:
            gk_minutes_on_pitch = None

        # Expanded minute the taker / goalkeeper were substituted on
        # (None if they started or were never recorded entering).
        taker_sub_on_minute = sub_on_minute.get(taker_id) if taker_is_sub else None
        gk_sub_on_minute = sub_on_minute.get(gk_id) if gk_is_sub else None

        # Time since foul (only for in-play penalties)
        # Use the offensive foul if found; otherwise fall back to the defensive
        # (conceding team's) foul.
        foul_event_for_timing = off_foul
        if foul_event_for_timing is None and not is_shootout:
            foul_event_for_timing = def_foul
        if foul_event_for_timing is not None and not is_shootout:
            foul_minute = foul_event_for_timing.get("expandedMinute")
            time_since_foul = (expanded_minute - foul_minute) if foul_minute is not None else None
        else:
            time_since_foul = None

        # Fouls & cards before this kick (by team)
        home_fouls_before = sum(
            1 for e in foul_events
            if e.get("teamId") == home_team_id
            and e.get("expandedMinute", 999) < expanded_minute
        )
        away_fouls_before = sum(
            1 for e in foul_events
            if e.get("teamId") == away_team_id
            and e.get("expandedMinute", 999) < expanded_minute
        )
        home_yellow_cards_before = sum(
            1 for e in yellow_card_events
            if e.get("teamId") == home_team_id
            and e.get("expandedMinute", 999) < expanded_minute
        )
        away_yellow_cards_before = sum(
            1 for e in yellow_card_events
            if e.get("teamId") == away_team_id
            and e.get("expandedMinute", 999) < expanded_minute
        )

        # Fouls & cards by the taker personally
        taker_fouls_before = sum(
            1 for e in foul_events
            if e.get("playerId") == taker_id
            and e.get("expandedMinute", 999) < expanded_minute
        ) if taker_id else 0
        taker_yellow_cards_before = sum(
            1 for e in yellow_card_events
            if e.get("playerId") == taker_id
            and e.get("expandedMinute", 999) < expanded_minute
        ) if taker_id else 0
        if taker_id is not None:
            taker_touches_before = 0
            for e in all_events:
                if e.get("playerId") != taker_id:
                    continue
                if e.get("expandedMinute", 999) >= expanded_minute:
                    continue
                etype = e.get("type", {}).get("displayName")
                if etype in TOUCH_TYPES_ALWAYS:
                    taker_touches_before += 1
                elif etype in TOUCH_TYPES_IF_SUCCESSFUL:
                    if e.get("outcomeType", {}).get("value") == 1:
                        taker_touches_before += 1
        else:
            taker_touches_before = 0

        taker_red_cards_before = sum(
            1 for e in red_card_events
            if e.get("playerId") == taker_id
            and e.get("expandedMinute", 999) < expanded_minute
        ) if taker_id else 0

        # Signed score differential from taking team's perspective
        if taking_team_id == home_team_id:
            score_diff_taking_team = home_score - away_score
        else:
            score_diff_taking_team = away_score - home_score

        rows.append({
            "match_id":                     match_id,
            "competition":                  competition,
            "season":                       season,
            "match_date":                   match_date,
            "match_hour":                   match_hour,
            "venue":                        venue,
            "home_team_id":                 home_team_id,
            "away_team_id":                 away_team_id,
            "home_team_name":               home_team_name,
            "away_team_name":               away_team_name,
            "minute":                       shot.get("minute"),
            "second":                       shot.get("second"),
            "expanded_minute":              expanded_minute,
            "period":                       shot.get("period", {}).get("displayName", ""),
            "is_shootout":                  is_shootout,
            "taker_id":                     taker_id,
            "taker_name":                   taker_name,
            "taker_age":                    taker_age,
            "taker_position":               taker_position,
            "taking_team_id":               taking_team_id,
            "taking_team_name":             taking_team_name,
            "taking_team_ha":               taking_team_ha,
            "gk_id":                        gk_id,
            "gk_name":                      gk_name,
            "gk_height":                    gk_height,
            "gk_weight":                    gk_weight,
            "gk_age":                       gk_age,
            "goal_mouth_y":                 goal_mouth_y if goal_mouth_y is not None else float("nan"),
            "goal_mouth_z":                 goal_mouth_z if goal_mouth_z is not None else float("nan"),
            "kick_foot":                    kick_foot,
            "outcome":                      outcome,
            "is_saved":                     is_saved,
            "score_at_time":                f"{home_score}-{away_score}",
            "home_score_at_time":           home_score,
            "away_score_at_time":           away_score,
            "fouled_player_id":             fouled_player_id,
            "fouled_player_name":           fouled_player_name,
            "foul_type":                    foul_type,
            "home_players_on_field":        home_players,
            "away_players_on_field":        away_players,
            "home_red_cards_before":        home_reds,
            "away_red_cards_before":        away_reds,
            "attendance":                   attendance,
            "taker_is_captain":             taker_is_captain,
            "event_id":                     event_id,
            "shootout_seq_total":           shootout_seq_total,
            "shootout_seq_home":            shootout_seq_home,
            "shootout_seq_away":            shootout_seq_away,
            "shootout_team_kick_seq_nr":    shootout_team_kick_seq_nr,
            "shootout_score_home":          shootout_score_home,
            "shootout_score_away":          shootout_score_away,
            "taker_minutes_on_pitch":       taker_minutes_on_pitch,
            "taker_is_sub":                 taker_is_sub,
            "taker_sub_on_minute":          taker_sub_on_minute,
            "gk_minutes_on_pitch":          gk_minutes_on_pitch,
            "gk_is_sub":                    gk_is_sub,
            "gk_sub_on_minute":             gk_sub_on_minute,
            "time_since_foul":              time_since_foul,
            "home_fouls_before":            home_fouls_before,
            "away_fouls_before":            away_fouls_before,
            "home_yellow_cards_before":     home_yellow_cards_before,
            "away_yellow_cards_before":     away_yellow_cards_before,
            "taker_touches_before":         taker_touches_before,
            "taker_fouls_before":           taker_fouls_before,
            "taker_yellow_cards_before":    taker_yellow_cards_before,
            "taker_red_cards_before":       taker_red_cards_before,
            "gk_movement":                  gk_movement,
            "gk_dive_direction":            gk_dive_direction,
            "gk_save_outcome":              gk_save_outcome,
            "rebound":                      rebound,
            "score_diff_taking_team":       score_diff_taking_team,
            "referee_id":                   referee_id,
            "referee_name":                 referee_name,
        })

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Directory-level collector  (the list_rbind() equivalent)
# ---------------------------------------------------------------------------

def _process_single_file(args: tuple) -> tuple[str, pd.DataFrame | None, str | None]:
    """Worker function for parallel processing. Must be at module level for pickling.

    Returns (filename, df_or_None, error_or_None).
    """
    path, competition, season = args
    path = Path(path)
    try:
        df = build_penalty_dataframe(
            _load_feed(path),
            match_id=match_id_from_path(path),
            competition=competition,
            season=season,
        )
        return (path.name, df if not df.empty else None, None)
    except Exception as exc:
        return (path.name, None, str(exc))


def collect_penalties(
    data_dir: str | Path,
    output_dir: str | Path | None = None,
    competition: str = "",
    season: str = "",
    write_intermediate: bool = False,
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Map build_penalty_dataframe over every *.json file in `data_dir`
    and concatenate the results into one DataFrame.

    Equivalent to:
        purrr::map(json_files, parse_fn) |> list_rbind()
    or with n_workers > 1:
        furrr::future_map(json_files, parse_fn) |> list_rbind()

    Parameters
    ----------
    data_dir : str or Path
        Directory containing WhoScored/Opta match JSON files, e.g.:
        "DATA_DIR/WhoScored/events/ENG-Premier League_2324"

    output_dir : str, Path, or None  (default: None)
        Optional directory for CSV output.  When provided:
          - output_dir/penalties_all.csv            – the full combined table.
          - output_dir/parse_errors.log             – log of files that failed to parse.
        When write_intermediate is True, also writes:
          - output_dir/intermediate/<match_id>.csv  – one file per match
            that contains at least one penalty.
        The directories are created automatically if they do not exist.
        Matches with no penalties produce no intermediate file.

    competition : str
        Competition name to embed in every row (e.g. "Premier League").

    season : str
        Season label to embed in every row (e.g. "2023/24").

    write_intermediate : bool  (default: False)
        Whether to write per-match CSV files to output_dir/intermediate/.

    n_workers : int  (default: 1)
        Number of parallel workers. 1 = sequential (no multiprocessing).
        Values > 1 use a ProcessPoolExecutor to parse files in parallel.

    Returns
    -------
    pd.DataFrame
        All penalty kicks found across every match, reset-indexed.
        Matches with no penalties contribute zero rows.
        Files that fail to parse are skipped with a warning.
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
            all_path = output_dir / "penalties_all.parquet"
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
# Wrapper: run collect_penalties() for every season directory
# ---------------------------------------------------------------------------

def collect_all_penalties(
    events_root: str | Path = "data/WhoScored/events",
    output_dir: str | Path = "results/parsed-data",
    write_intermediate: bool = False,
    n_workers: int = 1,
) -> pd.DataFrame:
    """
    Iterate over every subdirectory in `events_root` and call
    collect_penalties() for each one.  Directory names are expected to
    follow the pattern ``{COUNTRY}-{League}_{SSSS}`` (e.g.
    ``ENG-Premier League_2324``).

    Parameters
    ----------
    n_workers : int  (default: 1)
        Number of parallel workers passed to each collect_penalties() call.
        The parallelism is at the file level within each directory.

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
        # Split on the last underscore to get competition and season code
        parts = name.rsplit("_", 1)
        if len(parts) == 2 and len(parts[1]) == 4 and parts[1].isdigit():
            competition = parts[0]
            season_code = parts[1]
            first_half = int(season_code[:2])
            second_half = int(season_code[2:])
            # Split-year season (e.g. "2324" -> 2023/24, "9900" -> 1999/00)
            # iff the second half is the first half + 1.
            if (first_half + 1) % 100 == second_half:
                century = "19" if first_half >= 50 else "20"
                season_label = f"{century}{season_code[:2]}/{season_code[2:]}"
            else:
                # Single-year tournament (e.g. World Cup_2018, Brasileirao_2014)
                season_label = season_code
        else:
            competition = name
            season_label = ""

        print(f"\n{'='*60}")
        print(f"Processing: {name}  (competition={competition}, season={season_label})")
        print(f"{'='*60}")

        try:
            df = collect_penalties(
                data_dir=season_dir,
                output_dir=output_dir / name,
                competition=competition,
                season=season_label,
                write_intermediate=write_intermediate,
                n_workers=n_workers,
            )
            if not df.empty:
                all_frames.append(df)
                print(f"  -> {len(df)} penalties found")
            else:
                print(f"  -> No penalties found")
        except Exception as exc:
            print(f"  -> ERROR: {exc}")

    combined = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()

    if not combined.empty:
        all_path = output_dir / "penalties_all_seasons.parquet"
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
    collect_all_penalties()