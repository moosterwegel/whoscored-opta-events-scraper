"""Transparent gzip-aware IO helpers for WhoScored data files.

Data on disk may live as either ``foo.json`` or ``foo.json.gz`` (and likewise
for ``.html``). These helpers let callers stay agnostic.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import IO, Iterable, Iterator


# Directory names skipped by the directory walkers below. ``sample/`` holds a
# single uncompressed example file in each WhoScored subdir for inspection.
SKIP_DIRNAMES = frozenset({"sample"})


def resolve_data_path(path: str | Path) -> Path:
    """Return the existing on-disk path for a logical filename.

    Accepts a path that may or may not include a ``.gz`` suffix and returns
    whichever of ``path`` / ``path + .gz`` actually exists. Raises
    ``FileNotFoundError`` if neither is present.
    """
    p = Path(path)
    if p.exists():
        return p
    if p.suffix == ".gz":
        plain = p.with_suffix("")
        if plain.exists():
            return plain
    else:
        gz = p.with_suffix(p.suffix + ".gz")
        if gz.exists():
            return gz
    raise FileNotFoundError(p)


def open_text(path: str | Path) -> IO[str]:
    """Open a possibly-gzipped text file for reading (utf-8)."""
    p = resolve_data_path(path)
    if p.suffix == ".gz":
        return gzip.open(p, "rt", encoding="utf-8")
    return open(p, "rt", encoding="utf-8")


def load_json(path: str | Path):
    """Load a JSON file that may or may not be gzipped."""
    with open_text(path) as f:
        return json.load(f)


def match_id_from_path(path: str | Path) -> str:
    """Extract the bare filename stem, stripping ``.gz`` then the extension.

    ``Path.stem`` only strips one suffix, so ``1234.json.gz``.stem is
    ``1234.json`` — this returns ``1234``.
    """
    name = Path(path).name
    if name.endswith(".gz"):
        name = name[:-3]
    return Path(name).stem


def iter_data_files(directory: str | Path, exts: Iterable[str]) -> Iterator[Path]:
    """Yield files in ``directory`` whose extension matches one of ``exts``.

    Matches both plain (``.json``) and gzipped (``.json.gz``) variants. Each
    logical match is yielded once: if both exist for the same stem, the plain
    file is preferred.
    """
    directory = Path(directory)
    seen: set[str] = set()
    plain_exts = tuple(exts)
    gz_exts = tuple(e + ".gz" for e in exts)

    for p in sorted(directory.iterdir()):
        if not p.is_file():
            continue
        if p.name.endswith(plain_exts):
            key = p.name
            if key in seen:
                continue
            seen.add(key)
            seen.add(key + ".gz")
            yield p
        elif p.name.endswith(gz_exts):
            key = p.name[:-3]
            if key in seen:
                continue
            seen.add(key)
            seen.add(p.name)
            yield p


def iter_subdirs(root: str | Path) -> Iterator[Path]:
    """Yield direct subdirectories of ``root``, skipping ``sample/``."""
    root = Path(root)
    for d in sorted(root.iterdir()):
        if d.is_dir() and d.name not in SKIP_DIRNAMES:
            yield d
