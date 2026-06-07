import argparse
import gzip
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Iterable, Optional, Union

os.environ["SOCCERDATA_DIR"] = os.getcwd()

import soccerdata as sd
from soccerdata._common import BaseReader, BaseSeleniumReader, SeasonCode
from src.definitions import DATA_DIR

# Upstream soccerdata hardcodes "2021" -> "2020" (and "1920" -> "1919") inside
# SeasonCode.parse even for SINGLE_YEAR leagues, to disambiguate the European
# 2020-21 season. That collapses calendar-year leagues (BRA-Brasileirao,
# USA-Major League Soccer) into duplicate season keys and silently produces
# empty scrapes. Override parse to honor the literal year for SINGLE_YEAR.
_original_parse = SeasonCode.parse


def _patched_parse(self, season):
    s = str(season)
    if self == SeasonCode.SINGLE_YEAR and s in ("2021", "1920"):
        return s
    return _original_parse(self, season)


SeasonCode.parse = _patched_parse


# ---------------------------------------------------------------------------
# Transparent gzip cache for soccerdata
# ---------------------------------------------------------------------------
# Files on disk live as ``foo.json.gz`` / ``foo.html.gz``. We patch
# ``BaseReader._is_cached`` so existing .gz files count as a cache hit,
# ``BaseReader.get`` so cache reads decompress on the fly, and
# ``BaseSeleniumReader._download_and_save`` so new downloads land as .gz.

def _gz_path(filepath: Path) -> Path:
    return filepath.with_suffix(filepath.suffix + ".gz")


def _patched_is_cached(self, filepath, max_age=None):
    if filepath is None:
        return False
    plain = Path(filepath)
    gz = _gz_path(plain)
    target = plain if plain.exists() else (gz if gz.exists() else None)
    if target is None:
        return False
    if max_age is not None:
        if isinstance(max_age, int):
            _max_age = timedelta(days=max_age)
        elif isinstance(max_age, timedelta):
            _max_age = max_age
        else:
            raise TypeError("'max_age' must be of type int or datetime.timedelta")
        last_modified = datetime.fromtimestamp(target.stat().st_mtime, tz=timezone.utc)
        if (datetime.now(timezone.utc) - last_modified) > _max_age:
            return False
    return True


_original_get = BaseReader.get


def _patched_get(self, url, filepath=None, max_age=None, no_cache=False, var=None):
    if (
        filepath is not None
        and not no_cache
        and not getattr(self, "no_cache", False)
        and not Path(filepath).exists()
        and _gz_path(Path(filepath)).exists()
        and self._is_cached(filepath, max_age)
    ):
        with gzip.open(_gz_path(Path(filepath)), "rb") as fh:
            return io.BytesIO(fh.read())
    return _original_get(self, url, filepath, max_age, no_cache, var)


def _patched_download_and_save(self, url, filepath=None, var=None):
    import json as _json
    import random as _random
    import time as _time

    from selenium.common.exceptions import JavascriptException, WebDriverException

    for i in range(5):
        try:
            self._driver.get(url)
            _time.sleep(self.rate_limit + _random.random() * self.max_delay)
            if "Incapsula incident ID" in self._driver.page_source:
                raise WebDriverException(
                    "Your IP is blocked. Use tor or a proxy to continue scraping."
                )
            if var is None:
                response = self._driver.execute_script(
                    "return document.body.innerHTML;"
                ).encode("utf-8")
                if response == b"":
                    raise Exception("Empty response.")
            else:
                if not isinstance(var, str):
                    raise NotImplementedError("Only implemented for single variables.")
                try:
                    response = _json.dumps(
                        self._driver.execute_script("return " + var)
                    ).encode("utf-8")
                except JavascriptException:
                    response = _json.dumps(None).encode("utf-8")
            if not self.no_store and filepath is not None:
                gz = _gz_path(Path(filepath))
                gz.parent.mkdir(parents=True, exist_ok=True)
                with gzip.open(gz, "wb") as fh:
                    fh.write(response)
                # Drop any stale uncompressed copy left over from older runs.
                if Path(filepath).exists():
                    Path(filepath).unlink()
            return io.BytesIO(response)
        except Exception:
            from soccerdata._common import logger as _logger

            _logger.exception(
                "Error while scraping %s. Retrying in %d seconds... (attempt %d of 5).",
                url,
                i * 10,
                i + 1,
            )
            _time.sleep(i * 10)
            self._driver = self._init_webdriver()
            continue

    raise ConnectionError(f"Could not download {url}.")


BaseReader._is_cached = _patched_is_cached
BaseReader.get = _patched_get
BaseSeleniumReader._download_and_save = _patched_download_and_save


def main(competition: str, season: str) -> None:

    ws = sd.WhoScored(leagues=competition, seasons=season, data_dir=DATA_DIR / "WhoScored", headless=False, proxy="tor")
    schedule = ws.read_schedule()
    events_df = ws.read_events(output_fmt=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("competition", help='e.g. "ENG-Premier League"')
    parser.add_argument("season", help='e.g. "2024-25"')
    args = parser.parse_args()
    main(args.competition, args.season)
