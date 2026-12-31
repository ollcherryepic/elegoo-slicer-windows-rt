#!/usr/bin/env python3
"""Keep Visual Studio incremental builds effective across GitHub Actions cache restores.

`actions/checkout` writes every tracked source file with the current time, so
restoring a cached build directory alone would make every source newer than
its cached .obj and force a full rebuild.  This helper stores a manifest of
tracked blobs in the build directory on each run.  When a previous manifest is
present (from a restored build cache):

* unchanged tracked files get an old mtime, so cached objects newer than them
  are reused;
* changed or newly added tracked files get a timestamp newer than the cached
  outputs, so MSBuild recompiles them (and anything whose cached header
  dependencies changed).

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
# Cached compile outputs are pinned a few minutes AFTER "now" so they are newer
# than every input produced earlier in this run: the freshly installed Windows
# SDK 10.0.14393.0 headers, extracted dependency headers, restored build inputs
# and any files rewritten when the build itself re-runs CMake.  Changed or new
# sources are pushed further into the future so they still recompile (together
# with anything that depends on them), while unchanged inputs stay at
# OLD_MTIME.  Previously objects were pinned slightly before "now", which left
# them older than inputs touched later in the same job and forced full rebuilds.
OUTPUT_FUTURE_SECONDS = 300.0
CHANGED_SOURCE_FUTURE_SECONDS = 600.0
CACHED_OUTPUT_SUFFIXES = (".obj", ".pch", ".tlog", ".lastbuildstate")
# Generated project/header files are inputs, not outputs: age them below the
# cached objects even if the just-finished CMake configure rewrote them.
BUILD_INPUT_SUFFIXES = (
    ".vcxproj", ".vcxproj.filters", ".sln", ".props", ".targets",
    ".filters", ".rule", ".h", ".hpp", ".hxx", ".inl",
    ".c", ".cc", ".cpp", ".cxx", ".rc", ".def", ".manifest",
)
CACHED_OUTPUT_COUNT = 0
AGED_INPUT_COUNT = 0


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
                changed_time = now + CHANGED_SOURCE_FUTURE_SECONDS
                os.utime(full, (changed_time, changed_time))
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
        age_cached_inputs(build_dir, now)

    manifest_path.write_text(current_raw, encoding="utf-8")
    return 0


def age_cached_inputs(build_dir: Path, now: float) -> None:
    """Place restored intermediates between unchanged and changed sources.

    * unchanged tracked sources: OLD_MTIME (2000-01-01)
    * generated build inputs (project files, generated headers): now + 295s,
      i.e. slightly older than the cached objects so configure-time generated
      headers do not force recompiles, but newer than unchanged sources so
      custom commands that produce them are still considered up to date
    * cached compile outputs (.obj/.pch/.tlog/.lastbuildstate): now + 300s
    * changed/new tracked sources: now + 600s
    """
    global CACHED_OUTPUT_COUNT, AGED_INPUT_COUNT
    CACHED_OUTPUT_COUNT = 0
    AGED_INPUT_COUNT = 0
    output_mtime = now + OUTPUT_FUTURE_SECONDS
    input_mtime = output_mtime - 5.0
    for dirpath, _dirnames, filenames in os.walk(build_dir):
        for filename in filenames:
            lower = filename.lower()
            if lower.endswith(CACHED_OUTPUT_SUFFIXES):
                path = Path(dirpath) / filename
                try:
                    os.utime(path, (output_mtime, output_mtime))
                    CACHED_OUTPUT_COUNT += 1
                except OSError as exc:
                    print(f"warning: failed to timestamp {path}: {exc}", file=sys.stderr)
            elif lower.endswith(BUILD_INPUT_SUFFIXES):
                path = Path(dirpath) / filename
                try:
                    os.utime(path, (input_mtime, input_mtime))
                    AGED_INPUT_COUNT += 1
                except OSError as exc:
                    print(f"warning: failed to timestamp {path}: {exc}", file=sys.stderr)
    print(
        f"Normalized timestamps of {CACHED_OUTPUT_COUNT} cached build outputs "
        f"and {AGED_INPUT_COUNT} generated build inputs."
    )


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
