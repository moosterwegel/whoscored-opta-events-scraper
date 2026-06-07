#!/usr/bin/env bash
set -euo pipefail

# Start Tor
service tor start
echo "Waiting for Tor to bootstrap..."
sleep 10

# Start Xvfb
Xvfb :99 -screen 0 1920x1080x24 &
export DISPLAY=:99
sleep 2

# Jobs are passed as arguments: "LEAGUE|SEASON" pairs
total=$#
current=0
failed=0
for job in "$@"; do
    current=$((current + 1))
    league="${job%%|*}"
    season="${job##*|}"
    echo "============================================"
    echo "[${current}/${total}] Scraping: ${league} ${season}"
    echo "============================================"
    uv run src/main.py "${league}" "${season}" || {
        failed=$((failed + 1))
        echo "[${current}/${total}] FAILED: ${league} ${season}"
        continue
    }
    echo "[${current}/${total}] DONE: ${league} ${season}"
done

echo "============================================"
echo "All jobs complete. ${failed}/${total} failed."
