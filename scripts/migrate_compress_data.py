"""One-shot migration: gzip every WhoScored data file in place.

For each ``*.json`` / ``*.html`` under ``data/WhoScored/{events,matches,seasons}``
this script writes ``<file>.gz`` next to it, verifies byte-for-byte that the
gzip round-trips the original, and then deletes the original. Re-running is
safe: files that already have a ``.gz`` sibling are skipped, and a partial
``.gz.tmp`` is cleaned up on the next run.

It also creates a ``sample/`` folder in each WhoScored subdirectory containing
one random uncompressed file, before doing any deletes.

Usage
-----
    python scripts/migrate_compress_data.py [--dry-run] [--workers N] [--root PATH]
"""
from __future__ import annotations

import argparse
import gzip
import os
import random
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

# WhoScored subdirs to migrate, with the file extensions we expect inside.
TARGETS = {
    "events": (".json",),
    "matches": (".json", ".html"),
    "seasons": (".html", ".json"),
}

SAMPLE_DIR = "sample"


def _candidates(subdir: Path, exts: tuple[str, ...]) -> list[Path]:
    """All plain files under ``subdir`` (recursive) we want to gzip.

    Skips anything already inside a ``sample/`` folder, anything already
    gzipped, and any ``.gz.tmp`` leftovers.
    """
    out: list[Path] = []
    for p in subdir.rglob("*"):
        if not p.is_file():
            continue
        if SAMPLE_DIR in p.parts:
            continue
        if p.suffix == ".gz" or p.name.endswith(".gz.tmp"):
            continue
        if p.suffix in exts:
            out.append(p)
    return out


def _cleanup_stale_tmp(subdir: Path) -> int:
    n = 0
    for p in subdir.rglob("*.gz.tmp"):
        if p.is_file():
            p.unlink()
            n += 1
    return n


def _compress_one(path_str: str) -> tuple[str, int, int, str | None]:
    """Compress a single file with verification.

    Returns (path, orig_bytes, gz_bytes, error). If ``<path>.gz`` already
    exists and round-trips correctly, the function deletes ``path`` and
    returns the existing gz size.
    """
    path = Path(path_str)
    gz = path.with_suffix(path.suffix + ".gz")
    tmp = Path(str(gz) + ".tmp")

    try:
        orig = path.read_bytes()
        orig_size = len(orig)
    except FileNotFoundError:
        # Another worker may have processed it already.
        return (path_str, 0, 0, None)

    if gz.exists():
        # Verify the existing gz matches the plain file before deleting plain.
        with gzip.open(gz, "rb") as fh:
            if fh.read() != orig:
                return (path_str, orig_size, gz.stat().st_size,
                        f"existing {gz.name} does not round-trip; left both in place")
        path.unlink()
        return (path_str, orig_size, gz.stat().st_size, None)

    try:
        with gzip.open(tmp, "wb", compresslevel=6) as fh:
            fh.write(orig)
        # Verify before any rename or delete.
        with gzip.open(tmp, "rb") as fh:
            if fh.read() != orig:
                tmp.unlink(missing_ok=True)
                return (path_str, orig_size, 0, "round-trip mismatch (tmp)")
        os.replace(tmp, gz)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        return (path_str, orig_size, 0, f"compression failed: {exc}")

    # Final guard: make sure the renamed gz still round-trips before deleting plain.
    with gzip.open(gz, "rb") as fh:
        if fh.read() != orig:
            return (path_str, orig_size, gz.stat().st_size,
                    "round-trip mismatch (post-rename); plain file left in place")

    path.unlink()
    return (path_str, orig_size, gz.stat().st_size, None)


def _ensure_sample(subdir: Path, exts: tuple[str, ...], rng: random.Random) -> Path | None:
    """Place one random uncompressed example file in ``subdir/sample/``.

    Returns the destination path, or None if no candidate was found.
    Idempotent: if the sample folder already contains a file, returns it.
    """
    sample = subdir / SAMPLE_DIR
    sample.mkdir(parents=True, exist_ok=True)

    existing = [p for p in sample.iterdir() if p.is_file() and p.suffix in exts]
    if existing:
        return existing[0]

    candidates = _candidates(subdir, exts)
    if not candidates:
        return None
    src = rng.choice(candidates)
    dst = sample / src.name
    shutil.copy2(src, dst)
    return dst


def _human(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    f = float(n)
    for u in units:
        if f < 1024 or u == units[-1]:
            return f"{f:.1f} {u}"
        f /= 1024


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--root",
        default="data/WhoScored",
        help="WhoScored data root (default: data/WhoScored)",
    )
    ap.add_argument(
        "--workers",
        type=int,
        default=max(1, (os.cpu_count() or 4) - 1),
        help="Parallel workers (default: cpu_count-1)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be compressed; do not modify any files.",
    )
    ap.add_argument(
        "--seed",
        type=int,
        default=0,
        help="Seed for sample/ random pick (default: 0)",
    )
    args = ap.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        print(f"ERROR: {root} is not a directory", file=sys.stderr)
        return 2

    rng = random.Random(args.seed)

    # Pre-pass: place sample files (must happen before any deletions).
    if not args.dry_run:
        for name, exts in TARGETS.items():
            sub = root / name
            if not sub.is_dir():
                continue
            dst = _ensure_sample(sub, exts, rng)
            if dst is not None:
                print(f"[sample] {sub.name}/ -> {dst.relative_to(root)}")
            else:
                print(f"[sample] {sub.name}/ -> (no candidates)")

        # Clean up any leftover .gz.tmp from a previous interrupted run.
        for name in TARGETS:
            sub = root / name
            if sub.is_dir():
                n = _cleanup_stale_tmp(sub)
                if n:
                    print(f"[cleanup] removed {n} stale .gz.tmp under {sub.name}/")

    # Gather work.
    work: list[Path] = []
    per_subdir: dict[str, int] = {}
    for name, exts in TARGETS.items():
        sub = root / name
        if not sub.is_dir():
            continue
        files = _candidates(sub, exts)
        per_subdir[name] = len(files)
        work.extend(files)

    print()
    for name, count in per_subdir.items():
        print(f"  {name:<10s} {count:>7d} files to compress")
    print(f"  {'TOTAL':<10s} {len(work):>7d} files")
    print()

    if args.dry_run or not work:
        return 0

    total_orig = 0
    total_gz = 0
    n_ok = 0
    n_fail = 0
    failures: list[tuple[str, str]] = []
    started = time.monotonic()

    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(_compress_one, str(p)): p for p in work}
        for i, fut in enumerate(as_completed(futures), 1):
            path_str, orig_size, gz_size, err = fut.result()
            if err is None:
                n_ok += 1
                total_orig += orig_size
                total_gz += gz_size
            else:
                n_fail += 1
                failures.append((path_str, err))

            if i % 200 == 0 or i == len(work):
                elapsed = time.monotonic() - started
                rate = i / elapsed if elapsed > 0 else 0.0
                saved = total_orig - total_gz
                ratio = (total_orig / total_gz) if total_gz else 0.0
                print(
                    f"  [{i:>6d}/{len(work)}] "
                    f"ok={n_ok} fail={n_fail} "
                    f"orig={_human(total_orig)} gz={_human(total_gz)} "
                    f"saved={_human(saved)} ratio={ratio:.2f}x "
                    f"({rate:.0f} files/s)"
                )

    print()
    print(f"  done: ok={n_ok} fail={n_fail}")
    if total_orig:
        saved = total_orig - total_gz
        print(
            f"  total: orig={_human(total_orig)} gz={_human(total_gz)} "
            f"saved={_human(saved)} ({100 * saved / total_orig:.1f}%)"
        )
    if failures:
        print()
        print(f"  {len(failures)} failure(s):")
        for path, err in failures[:20]:
            print(f"    {path}\n      -> {err}")
        if len(failures) > 20:
            print(f"    ... and {len(failures) - 20} more")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
