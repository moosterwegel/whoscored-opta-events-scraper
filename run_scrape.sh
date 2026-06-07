#!/usr/bin/env bash
# run_scrape.sh — unified scraper orchestrator
#
# Usage:
#   bash run_scrape.sh           # full scrape of all leagues in CSV
#   bash run_scrape.sh --retry   # retry only missing / failed seasons
#
# CSV columns (config/whoscored_first_season_event_data.csv):
#   league; first_season; interval; last_season
#
#   first_season  YYYY/YY → annual two-part season (e.g. 2009/10 → "2009-10")
#                 YYYY    → single-year season     (e.g. 2006)
#   interval      1 = annual (default), 4 = every four years
#   last_season   (optional) last year to include; defaults to current season

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CSV_FILE="${SCRIPT_DIR}/config/whoscored_first_season_event_data.csv"
SEASONS_DIR="${SCRIPT_DIR}/data/WhoScored/seasons"
EVENTS_DIR="${SCRIPT_DIR}/data/WhoScored/events"
IMAGE_NAME="penalty-stats-scraper"
MAX_CONTAINERS=20
CURRENT_SEASON_END_YEAR=2025   # start year of last two-part season (2025-26)
CURRENT_YEAR=2025              # last completed single-year season

RETRY_MODE=false
[[ "${1:-}" == "--retry" ]] && RETRY_MODE=true
RETRY_INNER=false  # set internally to run a single retry pass without looping
[[ "${1:-}" == "--retry-inner" ]] && { RETRY_MODE=true; RETRY_INNER=true; }

# ── Build full job list from CSV ─────────────────────────────────────────────

declare -a ALL_JOBS=()

while IFS=';' read -r league first_season interval last_season || [ -n "${league}" ]; do
    [[ "${league}" == "league"* ]] && continue

    league="${league#"${league%%[![:space:]]*}"}"; league="${league%"${league##*[![:space:]]}"}"
    first_season="${first_season#"${first_season%%[![:space:]]*}"}"; first_season="${first_season%"${first_season##*[![:space:]]}"}"
    interval="${interval:-1}"; interval="${interval#"${interval%%[![:space:]]*}"}"; interval="${interval%"${interval##*[![:space:]]}"}"
    last_season="${last_season:-}"; last_season="${last_season#"${last_season%%[![:space:]]*}"}"; last_season="${last_season%"${last_season##*[![:space:]]}"}"
    [[ -z "${interval}" ]] && interval=1

    if [[ "${first_season}" == *"/"* ]]; then
        # ── Annual two-part season (YYYY/YY) ──────────────────────────────
        start_year="${first_season%%/*}"
        start_short="${first_season##*/}"
        end_year=${CURRENT_SEASON_END_YEAR}
        [[ -n "${last_season}" ]] && end_year="${last_season}"

        year=${start_year}
        short=${start_short#0}   # strip leading zero for arithmetic

        while [ "${year}" -le "${end_year}" ]; do
            ALL_JOBS+=("${league}|${year}-$(printf '%02d' "${short}")")
            year=$((year + 1))
            short=$((short + 1))
        done
    else
        # ── Single-year season (YYYY) ─────────────────────────────────────
        end_year=${CURRENT_YEAR}
        [[ -n "${last_season}" ]] && end_year="${last_season}"

        year=${first_season}
        while [ "${year}" -le "${end_year}" ]; do
            ALL_JOBS+=("${league}|${year}")
            year=$((year + interval))
        done
    fi
done < "${CSV_FILE}"

# ── Retry mode: clean bad cache and filter to only missing seasons ────────────

if $RETRY_MODE; then
    echo "=== RETRY MODE ==="
    echo ""

    # Delete bad cache files (Cloudflare blocks, timeouts, empty files)
    echo "Scanning for bad cache files..."
    bad_count=0

    # seasons/*.html — Cloudflare blocks or error pages
    if [ -d "${SEASONS_DIR}" ]; then
        while IFS= read -r -d '' f; do
            if [ ! -s "$f" ] || grep -qiE "can't be reached|took too long|ERR_|enable cookies|cf-error|Cloudflare" "$f" 2>/dev/null; then
                echo "  Deleting bad season cache: $(basename "$f")"
                rm -f "$f"
                bad_count=$((bad_count + 1))
            fi
        done < <(find "${SEASONS_DIR}" -name "*.html" -print0)
    fi

    # seasons/*_{XXXX}.html that exist but produced no fixture files in matches/
    # These were fetched but soccerdata found no stage IDs in them — stale or bad page.
    MATCHES_DIR="${SCRIPT_DIR}/data/WhoScored/matches"
    if [ -d "${SEASONS_DIR}" ] && [ -d "${MATCHES_DIR}" ]; then
        while IFS= read -r -d '' f; do
            stem=$(basename "$f" .html)
            # Only season-specific files (end in _XXXX, not the league root page)
            [[ "${stem}" =~ _[0-9]{4}$ ]] || continue
            if ! ls "${MATCHES_DIR}/${stem}_"*.json 2>/dev/null | grep -q .; then
                echo "  Deleting season HTML with no fixture files: $(basename "$f")"
                rm -f "$f"
                bad_count=$((bad_count + 1))
            fi
        done < <(find "${SEASONS_DIR}" -name "*.html" -print0)
    fi

    # matches/*.json — empty files or valid JSON with no tournament data
    if [ -d "${MATCHES_DIR}" ]; then
        while IFS= read -r -d '' f; do
            if [ ! -s "$f" ]; then
                echo "  Deleting empty match cache: $(basename "$f")"
                rm -f "$f"
                bad_count=$((bad_count + 1))
            elif python3 -c "
import json, sys
try:
    d = json.load(open('$f'))
    matches = [m for t in d.get('tournaments', []) for m in t.get('matches', [])]
    sys.exit(0 if matches else 1)
except Exception:
    sys.exit(1)
" 2>/dev/null; then
                : # file is valid and has matches, keep it
            else
                echo "  Deleting bad match cache: $(basename "$f")"
                rm -f "$f"
                bad_count=$((bad_count + 1))
            fi
        done < <(find "${MATCHES_DIR}" -name "*.json" -print0)
    fi

    # matches/*.html — stage pages cached as "null" or with no corresponding fixture JSONs.
    # soccerdata writes the literal string "null" when the JS variable doesn't exist on
    # the page (e.g. Cloudflare served a different page). If the fixture-fetch step also
    # failed, no _*.json siblings exist even though the stage .html looks valid.
    # Either case must be cleared so the stage gets re-scraped fresh on the next round.
    if [ -d "${MATCHES_DIR}" ]; then
        while IFS= read -r -d '' f; do
            stem=$(basename "$f" .html)
            if ! ls "${MATCHES_DIR}/${stem}_"*.json 2>/dev/null | grep -q .; then
                echo "  Deleting stage HTML with no fixture files: $(basename "$f")"
                rm -f "$f"
                bad_count=$((bad_count + 1))
            fi
        done < <(find "${MATCHES_DIR}" -name "*.html" -print0)
    fi

    echo "Deleted ${bad_count} bad cache file(s)."
    echo ""

    # Find seasons whose events directory is missing
    declare -a MISSING_JOBS=()
    for job in "${ALL_JOBS[@]}"; do
        league="${job%%|*}"
        season="${job##*|}"

        if [[ "${season}" == *"-"* ]]; then
            # 2009-10 → 0910
            short="${season:2:2}${season:5:2}"
        else
            # 2006 → 2006
            short="${season}"
        fi

        if [ ! -d "${EVENTS_DIR}/${league}_${short}" ]; then
            MISSING_JOBS+=("${job}")
        fi
    done

    if [ ${#MISSING_JOBS[@]} -eq 0 ]; then
        echo "No missing seasons found. All done!"
        exit 0
    fi

    echo "Missing seasons to retry (${#MISSING_JOBS[@]}):"
    for job in "${MISSING_JOBS[@]}"; do
        echo "  - ${job}"
    done
    echo ""

    ALL_JOBS=("${MISSING_JOBS[@]}")
    CONTAINER_PREFIX="scraper-retry"
else
    CONTAINER_PREFIX="scraper"
fi

# ── Shuffle jobs for even load distribution across containers ────────────────

mapfile -t ALL_JOBS < <(printf '%s\n' "${ALL_JOBS[@]}" | shuf)

# ── Build image and launch containers ────────────────────────────────────────

total=${#ALL_JOBS[@]}
echo "Total jobs: ${total}"

if [ "${total}" -eq 0 ]; then
    echo "Nothing to do."
    exit 0
fi

echo "Building Docker image: ${IMAGE_NAME}..."
docker build -t "${IMAGE_NAME}" "${SCRIPT_DIR}"

jobs_per_container=$(( (total + MAX_CONTAINERS - 1) / MAX_CONTAINERS ))
container_num=0

for ((i = 0; i < total; i += jobs_per_container)); do
    container_num=$((container_num + 1))
    chunk=("${ALL_JOBS[@]:i:jobs_per_container}")

    echo "--------------------------------------------"
    echo "Container ${container_num}: ${#chunk[@]} jobs"
    for job in "${chunk[@]}"; do
        echo "  - ${job}"
    done

    docker run -d \
        --name "${CONTAINER_PREFIX}-${container_num}" \
        -v "${SCRIPT_DIR}/data:/app/data" \
        "${IMAGE_NAME}" \
        "${chunk[@]}"

    echo "Started ${CONTAINER_PREFIX}-${container_num}"
done

echo "============================================"
echo "Launched ${container_num} containers (max ${MAX_CONTAINERS})."
echo ""
echo "Monitor with:"
echo "  docker ps --filter name=${CONTAINER_PREFIX}"
for ((i = 1; i <= container_num && i <= 4; i++)); do
    echo "  docker logs -f ${CONTAINER_PREFIX}-${i}"
done
[[ ${container_num} -gt 4 ]] && echo "  ..."
echo ""

# ── Wait for all containers then auto-retry any gaps ─────────────────────────
# Run inside tmux/screen so this survives SSH disconnects:
#   tmux new-session -s scrape 'bash run_scrape.sh'

echo "Waiting for containers to finish..."
for ((i = 1; i <= container_num; i++)); do
    docker wait "${CONTAINER_PREFIX}-${i}" >/dev/null
    docker rm  "${CONTAINER_PREFIX}-${i}" >/dev/null
done
echo "All containers finished."

# Single inner pass — exit so the outer loop can check if gaps remain
$RETRY_INNER && exit 1

# Keep retrying until no gaps remain (max 5 rounds), whether called directly
# or chained after a full scrape. Each round spawns new containers with fresh
# Tor identities, which resolves persistent circuit-level blocks.
# If seasons are still missing after all rounds, verify manually that they
# actually exist on WhoScored — some seasons/competitions simply have no
# data (e.g. Nations League off-years, sparse FIFA Club World Cup editions).
MAX_RETRY_ROUNDS=10
for ((round=1; round<=MAX_RETRY_ROUNDS; round++)); do
    echo ""
    echo "=== Retry round ${round}/${MAX_RETRY_ROUNDS} ==="
    bash "$0" --retry-inner && { echo "No gaps remaining. All done!"; exit 0; }
done
echo "Warning: still missing seasons after ${MAX_RETRY_ROUNDS} retry rounds."
echo "Check if remaining seasons actually exist on WhoScored before retrying further."
