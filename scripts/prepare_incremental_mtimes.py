#!/usr/bin/env python3
"""Keep Visual Studio incremental builds effective across GitHub Actions cache restores.

`actions/checkout` writes every tracked source file with the current time, so
restoring a cached build directory alone would make every source newer than
its cached .obj and force a full rebuild.  This helper stores a manifest of
tracked blobs in the build directory on each run.  When a previous manifest is
present (from a restored build cache):

* unchanged tracked files get an old mtime, so cached objects newer than them
  are reused;
* changed or newly added tracked files keep the current mtime, so MSBuild
  recompiles them (and anything whose cached header dependencies changed).

If no previous manifest exists (first build), source mtimes are left alone and
the current manifest is recorded for the next run's cache restore.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Tuple


MANIFEST_NAME = ".cached_tree_manifest"
OLD_MTIME = 946684800.0  # 2000-01-01T00:00:00Z
CACHED_OUTPUT_MTIME = 1735689600.0  # 2025-01-01T00:00:00Z
CACHED_OUTPUT_SUFFIXES = (".obj", ".pch", ".tlog", ".lastbuildstate")
CACHED_OUTPUT_COUNT = 0


def read_manifest(path: Path) -> Tuple[str, Dict[str, str]]:
    raw = path.read_text(encoding="utf-8")
    entries: Dict[str, str] = {}
    for line in raw.splitlines():
        if not line:
            continue
        meta, _, name = line.partition("\t")
        parts = meta.split()
        if len(parts) < 3:
            continue
        entries[name] = parts[1]
    return raw, entries


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--build-dir", type=Path, default=Path("build-arm32-v4"))
    args = parser.parse_args(argv)

    root = args.root.resolve()
    build_dir = args.build_dir if args.build_dir.is_absolute() else (root / args.build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = build_dir / MANIFEST_NAME

    proc = subprocess.run(
        ["git", "ls-files", "-s"],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    current_raw = proc.stdout
    _current_raw, current = read_manifest_text(current_raw)

    previous = None
    if manifest_path.exists():
        try:
            _old_raw, previous = read_manifest(manifest_path)
        except Exception as exc:  # corrupt cache manifest: fall back to safe full rebuild
            print(f"warning: ignoring unreadable {manifest_path}: {exc}", file=sys.stderr)
            previous = None

    now = time.time()
    if previous is None:
        print("No previous source manifest in build directory; keeping checkout mtimes.")
    else:
        changed = []
        for name, blob in current.items():
            full = root / name
            if not full.exists():
                continue
            if previous.get(name) != blob:
                changed.append(name)
                os.utime(full, (now, now))
            else:
                os.utime(full, (OLD_MTIME, OLD_MTIME))
        # Files deleted since the cached build are reported for visibility.
        removed = sorted(set(previous) - set(current))
        print(
            f"Prepared incremental source timestamps: {len(changed)} changed/new, "
            f"{len(removed)} removed, {len(current) - len(changed)} unchanged."
        )
        for name in changed[:40]:
            print(f"  changed: {name}")
        if len(changed) > 40:
            print(f"  ... and {len(changed) - 40} more")
        for name in removed[:20]:
            print(f"  removed: {name}")
        age_cached_inputs(build_dir)

    manifest_path.write_text(current_raw, encoding="utf-8")
    return 0


def age_cached_inputs(build_dir: Path) -> None:
    """Normalize restored intermediate mtimes below changed sources.

    GitHub cache restores can preserve or rewrite timestamps depending on how
    the archive was produced.  Pinning cached compile outputs to a fixed date
    between the OLD_MTIME of unchanged sources and the current mtime of changed
    sources keeps MSBuild's timestamp checks deterministic.
    """
    global CACHED_OUTPUT_COUNT
    CACHED_OUTPUT_COUNT = 0
    for dirpath, _dirnames, filenames in os.walk(build_dir):
        for filename in filenames:
            if not filename.lower().endswith(CACHED_OUTPUT_SUFFIXES):
                continue
            path = Path(dirpath) / filename
            try:
                os.utime(path, (CACHED_OUTPUT_MTIME, CACHED_OUTPUT_MTIME))
                CACHED_OUTPUT_COUNT += 1
            except OSError as exc:
                print(f"warning: failed to timestamp {path}: {exc}", file=sys.stderr)
    print(f"Normalized timestamps of {CACHED_OUTPUT_COUNT} cached build outputs.")


def read_manifest_text(raw: str) -> Tuple[str, Dict[str, str]]:
    entries: Dict[str, str] = {}
    for line in raw.splitlines():
        if not line:
            continue
        meta, _, name = line.partition("\t")
        parts = meta.split()
        if len(parts) < 3:
            continue
        entries[name] = parts[1]
    return raw, entries


if __name__ == "__main__":
    raise SystemExit(main())
