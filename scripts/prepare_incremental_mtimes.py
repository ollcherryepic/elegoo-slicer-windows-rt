#!/usr/bin/env python3
"""Keep Visual Studio incremental builds effective across GitHub Actions cache restores.

`actions/checkout` writes every tracked source file with the current time, so
restoring a cached build directory alone would make every source newer than
its cached .obj and force a full rebuild.  This helper stores a manifest of
tracked blobs in the build directory on each run.  When a previous manifest is
present (from a restored build cache):

* unchanged tracked files get an old mtime, so cached objects newer than them
  are reused;
* changed or newly added tracked files get the current time, so MSBuild
  recompiles them (and anything whose cached header dependencies changed);
* cached outputs are placed just before "now", below the timestamps of any
  object compiled during this run, so later build invocations in the same job
  (the package target) see them as up to date.

The run happens after CMake configure.  CMake files are left old because the
configure step already applied their changes, and a perpetually newer
CMakeLists.txt would make every MSBuild invocation re-run CMake.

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
# Offsets relative to "now" at the moment this helper runs (just before the
# build starts).  Newly compiled .obj files get real timestamps after "now", so
# they are newer than every input and every restored output.
GENERATED_INPUT_OFFSET = -10.0
CACHED_INTERMEDIATE_OFFSET = -5.0
CACHED_FINAL_OUTPUT_OFFSET = 0.0

# Cached intermediate compile outputs.  They must be older than cached link
# outputs (.lib/.dll/.exe) so unchanged libraries are not relinked, but newer
# than generated inputs and fresh SDK headers.
CACHED_INTERMEDIATE_SUFFIXES = (
    ".obj", ".pch", ".tlog", ".lastbuildstate", ".idb", ".ipdb", ".iobj",
)
# Cached link outputs.  Kept older than changed sources (which equal "now") so
# a changed source still triggers recompilation; the link itself only runs when
# an object is newer than the library/executable.
CACHED_FINAL_OUTPUT_SUFFIXES = (
    ".lib", ".dll", ".exe", ".pdb", ".ilk", ".exp", ".res",
)
# Generated project/header files are inputs, not outputs.
BUILD_INPUT_SUFFIXES = (
    ".vcxproj", ".vcxproj.filters", ".sln", ".props", ".targets",
    ".filters", ".rule", ".h", ".hpp", ".hxx", ".inl",
    ".c", ".cc", ".cpp", ".cxx", ".rc", ".def", ".manifest",
)

# The only generated header whose content changes on every commit.  Only a few
# translation units include it, so when its content changes we mark it newer
# than the cached objects to recompile just those files.
GIT_HASH_HEADER = Path("src") / "libslic3r" / "git_commit_hash.h"
GIT_HASH_CACHE = ".cached_git_commit_hash.h"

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


def is_cmake_config(name: str) -> bool:
    lower = name.replace("\\", "/").lower()
    base = lower.rsplit("/", 1)[-1]
    return (
        base == "cmakelists.txt"
        or lower.endswith(".cmake")
        or lower.endswith(".cmake.in")
    )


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
        # Remember the current generated hash header for the next run.
        refresh_generated_git_hash(build_dir, now, force=True)
    else:
        changed = []
        for name, blob in current.items():
            full = root / name
            if not full.exists():
                continue
            if previous.get(name) != blob:
                changed.append(name)
                # CMake configure already ran with the new files, so leave
                # them old to avoid re-running CMake on every build invocation.
                stamp = OLD_MTIME if is_cmake_config(name) else now
                os.utime(full, (stamp, stamp))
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
        refresh_generated_git_hash(build_dir, now, force=False)

    manifest_path.write_text(current_raw, encoding="utf-8")
    return 0


def age_cached_inputs(build_dir: Path, now: float) -> None:
    """Place restored intermediates between unchanged and changed sources.

    * unchanged tracked sources: OLD_MTIME (2000-01-01)
    * generated build inputs (project files, generated headers): now - 10s
    * cached compile outputs (.obj/.pch/.tlog/.lastbuildstate): now - 5s
    * cached link outputs (.lib/.dll/.exe): now
    * changed/new tracked sources: now (set by main)

    Fresh SDK headers and extracted dependency headers are written well before
    this helper runs, so they are older than the cached intermediates and do
    not trigger recompiles.
    """
    global CACHED_OUTPUT_COUNT, AGED_INPUT_COUNT
    CACHED_OUTPUT_COUNT = 0
    AGED_INPUT_COUNT = 0
    intermediate_mtime = now + CACHED_INTERMEDIATE_OFFSET
    final_mtime = now + CACHED_FINAL_OUTPUT_OFFSET
    input_mtime = now + GENERATED_INPUT_OFFSET
    for dirpath, _dirnames, filenames in os.walk(build_dir):
        for filename in filenames:
            lower = filename.lower()
            path = Path(dirpath) / filename
            try:
                if lower.endswith(CACHED_FINAL_OUTPUT_SUFFIXES):
                    os.utime(path, (final_mtime, final_mtime))
                    CACHED_OUTPUT_COUNT += 1
                elif lower.endswith(CACHED_INTERMEDIATE_SUFFIXES):
                    os.utime(path, (intermediate_mtime, intermediate_mtime))
                    CACHED_OUTPUT_COUNT += 1
                elif lower.endswith(BUILD_INPUT_SUFFIXES):
                    os.utime(path, (input_mtime, input_mtime))
                    AGED_INPUT_COUNT += 1
            except OSError as exc:
                print(f"warning: failed to timestamp {path}: {exc}", file=sys.stderr)
    print(
        f"Normalized timestamps of {CACHED_OUTPUT_COUNT} cached build outputs "
        f"and {AGED_INPUT_COUNT} generated build inputs."
    )


def refresh_generated_git_hash(build_dir: Path, now: float, force: bool) -> None:
    """Recompile the few hash-reporting files when the commit hash changed.

    CMake's configure_file() only rewrites git_commit_hash.h when its contents
    change, but it runs before this helper, so the header would otherwise be
    aged below the cached object files and the old build hash would survive.
    """
    header = build_dir / GIT_HASH_HEADER
    cache = build_dir / GIT_HASH_CACHE
    if not header.is_file():
        return
    content = header.read_bytes()
    previous = cache.read_bytes() if cache.is_file() else None
    try:
        if force or previous != content:
            os.utime(header, (now, now))
            if previous is not None:
                print("Generated git_commit_hash.h changed; will recompile build-hash users.")
        cache.write_bytes(content)
    except OSError as exc:
        print(f"warning: failed to update {header}: {exc}", file=sys.stderr)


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
