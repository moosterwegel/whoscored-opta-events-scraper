# whoscored-opta-events-scraper

A scraper for Opta match-event feeds from [WhoScored](https://www.whoscored.com/),
plus parsing modules that turn the raw feeds into tidy, analysis-ready tables.

The scraper itself is **general** — it downloads and caches the full Opta event
JSON for whole competitions/seasons, which you can parse however you like. On
top of that cache, this repo currently ships a parsing module that **extracts
penalty kicks and builds a penalty DataFrame across all scraped seasons** (with
supporting lineup and player-nationality builders). The same cached feeds can
back any other extractor you want to write.

Two layers:

1. **Scraper** — a thin wrapper around [`soccerdata`](https://github.com/probberechts/soccerdata)
   that downloads and caches the raw per-match event JSON. It drives a real
   Chrome browser (via Selenium) behind Tor, and is packaged in Docker so many
   seasons can be scraped in parallel.
2. **Parsers** — pure functions over the cached event JSON that build tidy
   `pandas` DataFrames (written as Parquet). The current focus is penalty kicks.

> **Note on the data.** This repository contains only the *tooling*. No scraped
> match data or derived datasets are included — you run the scraper yourself to
> produce them. See [Legal & responsible use](#legal--responsible-use).

## The penalty module

The headline output is `penalties_all_seasons.parquet`: **one row per penalty
kick** (in-play and shoot-out), with rich context. A few of the ~70 columns:

- **Identity / context** — `match_id`, `competition`, `season`, `match_date`,
  `venue`, home/away teams, `minute`, `period`, `is_shootout`, `attendance`,
  `referee_name`.
- **Taker & keeper** — `taker_name`, `taker_age`, `taker_position`,
  `taker_is_sub`, `taker_is_captain`, `gk_name`, `gk_height`, `gk_age`,
  `gk_is_sub`.
- **The kick** — `outcome` (`Goal` / `Saved` / `Missed` / `Post`), `is_saved`,
  `kick_foot`, `goal_mouth_y` / `goal_mouth_z` (placement), `gk_dive_direction`,
  `rebound`.
- **Game state** — `score_at_time`, `score_diff_taking_team`,
  red/yellow-card counts, fouls before the kick, players on field.
- **Shoot-out bookkeeping** — `shootout_seq_total`, per-team sequence and
  running `shootout_score_home` / `shootout_score_away`.

The full column list for each table lives in the module docstring at the top of
the corresponding file in [`src/modules/`](src/modules/).

Modules currently included:

| Output file | Builder | Grain |
| --- | --- | --- |
| `penalties_all_seasons.parquet` | [build_penalty_df.py](src/modules/build_penalty_df.py) | one penalty kick |
| `lineups_all_seasons.parquet` | [build_lineups_df.py](src/modules/build_lineups_df.py) | one player per match |
| `penalty_lineups_all_seasons.parquet` | [build_penalty_lineups_df.py](src/modules/build_penalty_lineups_df.py) | one player on field per penalty |
| `player_nationalities_transfermarkt.parquet` | [build_player_nationalities_transfermarkt_df.py](src/modules/build_player_nationalities_transfermarkt_df.py) | one player |
| `player_nationalities_wikidata.parquet` | [build_player_nationalities_wikidata_df.py](src/modules/build_player_nationalities_wikidata_df.py) | one (player, citizenship) |

## Requirements

- **Python ≥ 3.14** (managed via [uv](https://github.com/astral-sh/uv))
- For scraping: **Docker** (recommended), or locally a working **Google
  Chrome** + **Tor** install. Tor is used because WhoScored sits behind
  Incapsula/Cloudflare and aggressively rate-limits / blocks scrapers.

## Installation

```bash
# install dependencies into a local .venv from the lockfile
uv sync
```

## Usage

All commands are run from the repository root.

### 1. Scrape

**Single competition + season** (writes cached JSON under `data/WhoScored/`):

```bash
uv run src/main.py "ENG-Premier League" "2024-25"
```

**Bulk scrape** of every competition listed in
[`config/whoscored_first_season_event_data.csv`](config/whoscored_first_season_event_data.csv),
using Docker to run up to `MAX_CONTAINERS` seasons in parallel:

```bash
# build the scraper image, then run the orchestrator
docker build -t penalty-stats-scraper .
tmux new-session -s scrape \
  'bash run_scrape.sh 2>&1 | tee logs/run_scrape_$(date +%Y%m%d_%H%M%S).log'
```

WhoScored frequently serves block pages, so a single pass rarely captures
everything. Re-run in **retry mode** to clean bad cache files (Cloudflare
blocks, empty/`null` pages, timeouts) and re-fetch only the missing seasons:

```bash
bash run_scrape.sh --retry
```

The cache is gzip-on-disk: files are stored as `foo.json.gz`, and the scraper
reads/writes them transparently (see the patches in
[src/main.py](src/main.py)). If you have an older uncompressed cache, migrate it
with [scripts/migrate_compress_data.py](scripts/migrate_compress_data.py).

### 2. Parse

Once the raw event JSON is cached, build the tidy tables. Each builder fans out
across season folders with a process pool (`n_workers`):

```bash
# penalties → results/parsed-data/penalties_all_seasons.parquet
uv run python -c "from src.modules.build_penalty_df import collect_all_penalties; df = collect_all_penalties(n_workers=7); print(f'Total penalties: {len(df)}')"

# lineups
uv run python -c "from src.modules.build_lineups_df import collect_all_lineups; collect_all_lineups(n_workers=7)"

# players on field at each penalty
uv run python -c "from src.modules.build_penalty_lineups_df import collect_all_penalty_lineups; collect_all_penalty_lineups(n_workers=7)"
```

Optional player-nationality enrichment (these read the penalties parquet you
just built):

```bash
uv run python -m src.modules.build_player_nationalities_transfermarkt_df
uv run python -m src.modules.build_player_nationalities_wikidata_df
```

## Project layout

```
src/
  main.py                 # scraper entrypoint + soccerdata patches (Tor cache, gzip, season codes)
  io_utils.py             # gzip-aware file helpers
  definitions.py          # path constants
  modules/                # the parsers (see table above)
config/
  league_dict.json        # competition → WhoScored region/name mapping
  whoscored_first_season_event_data.csv   # which competitions/seasons to scrape
scripts/
  migrate_compress_data.py # one-shot: gzip an existing uncompressed cache
tests/                    # parser correctness tests (see below)
data/WhoScored/           # scrape cache (gitignored); structure + dictionary.csv/tiers.json kept
results/parsed-data/      # parser output Parquet (gitignored)
Dockerfile, scrape_batch.sh, run_scrape.sh  # parallel scraping
```

See [data/README.md](data/README.md) for the on-disk cache layout.

## Tests

```bash
uv run pytest
```

Two suites guard the penalty parser; both **skip cleanly until you have scraped
data**, so a fresh clone runs green:

- **`tests/test_ground_truth.py`** cross-checks `build_penalty_dataframe`
  against a hand-verified fixture
  ([`tests/data/ground_truth_penalties.csv`](tests/data/ground_truth_penalties.csv)).
  The fixture deliberately covers the awkward cases: shoot-outs, own goals
  (which move the scoreline), penalties that are missed/saved and then scored on
  the rebound, and matches that contain **both** a shoot-out and in-play
  penalties. Each of these was verified by hand against external sources
  (e.g. Transfermarkt and video footage). It is a curated check of the most
  important columns on those matches, not an exhaustive check of every column —
  there are almost certainly edge cases I have not covered.
- **`tests/test_shootout_alternation.py`** asserts every shoot-out in the
  combined Parquet strictly alternates home/away kicks (ABAB). It is skipped
  entirely until `results/parsed-data/penalties_all_seasons.parquet` exists.

## Known data-source defects

The parser stays **faithful to Opta's event order** and does *not* silently
re-sort kicks, so a handful of upstream feed glitches are documented and encoded
as expected (`xfail`) cases rather than worked around:

- The Opta feed occasionally swaps two *adjacent* shoot-out kicks, giving the
  wrong taker an earlier timestamp. This corrupts `shootout_seq_total` and the
  running `shootout_score_*` for the swapped kicks and breaks ABAB alternation.
  Confirmed, hand-verified cases: `1246858` (League Cup 2017/18,
  Leicester–Man City), `1650529` (League Cup 2022/23, Accrington–Tranmere),
  `1789448` (Europa League 2023/24, Roma–Feyenoord). None are the ABBA format
  (only ever trialled in youth competitions). They are listed as
  `KNOWN_FEED_ORDER_DEFECTS` in both test modules. **Exclude these matches from
  shoot-out sequence/score analysis.**

## Known limitations & data caveats

- **The "nice to have" context columns are less battle-tested.** The core kick
  fields (taker, keeper, outcome, scoreline, shoot-out sequence) are the ones
  checked against ground truth. The supporting context variables — e.g.
  `home_red_cards_before` / `away_red_cards_before`, the foul counts, cards and
  touches "before this kick" — have **not** been validated as extensively and
  can be wrong in edge cases. One known example: the red card shown to Denzel
  Dumfries *during* the shoot-out in Netherlands–Argentina (2022 World Cup) is
  mis-attributed in the red-card-before-kick counts. Treat these columns as
  best-effort.
- **Player ages** (`taker_age`, `gk_age`) come from the WhoScored roster, which
  stores the player's age *at scrape time*, not at match date — so they do not
  vary across seasons for a given player. Computing age-at-match would need each
  player's DOB, which the feed does not provide.
- **`null` cache files** mean WhoScored has no match-centre event data for that
  fixture. In the top-5 leagues this is usually a match with an empty match
  centre; in smaller competitions it usually means no match centre exists at all.
- **Coverage is uneven for lower divisions.** ENG-League One/Two only expose
  event data for play-off matches in their earliest covered seasons.
- **No data** is available for the 2010 World Cup on WhoScored.
- Some season labels for calendar-year leagues (e.g. Brasileirão / MLS 2021)
  and international tournaments can be encoded oddly by the upstream season-code
  logic; double-check `season` values before pooling across competitions.

## Legal & responsible use

Scraping sits in a legal grey area and may conflict with WhoScored's and Opta's
terms of service. This project is shared for **personal, educational and
research use**. You are responsible for how you use it: scrape gently, respect
rate limits and `robots.txt`, and do not redistribute the scraped data or use it
commercially. No match data or derived datasets are distributed here.

## License

Released into the public domain under [The Unlicense](LICENSE) — no attribution
required.
