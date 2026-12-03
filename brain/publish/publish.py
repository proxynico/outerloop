#!/usr/bin/env python3
"""Publish one capture routine's output into the sources repository.

    publish.py <source id> [<folder>]

Copies the folder into <repo>/sources/<id>, commits and pushes that path, has
the index re-read it, then commits and pushes any edits the index made to files
already tracked there. Every git step holds one lock on the repository, so routines that
publish at the same time wait for each other. See README.md for the settings.
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

EXIT_USAGE = 64  # unknown source id
EXIT_NO_INPUT = 2  # the folder to publish is missing or empty
EXIT_LOCKED = 75  # another run held the lock for too long
EXIT_TIMEOUT = 124  # the index sync ran past its time limit

COPY_EXCLUDES = (".git/", ".obsidian/", ".DS_Store")
SYNC_FLAGS = ("--no-pull", "--no-embed", "--yes")
LOCK_NAME = "brain-publish.lock"
SOURCE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


@dataclass
class Settings:
    repo: Path
    remote: str = "origin"
    branch: str = "main"
    gbrain: str = "gbrain"
    sources: dict[str, Path] = field(default_factory=dict)
    extract: frozenset[str] = frozenset()
    sync_timeout: int = 1200
    lock_stale_seconds: int = 1800
    lock_wait_seconds: int = 900


def _expand(value: str) -> Path:
    return Path(os.path.expandvars(value)).expanduser()


def parse_sources(value: str, capture_root: Path) -> dict[str, Path]:
    """`whatsapp,calendar=~/exports/cal` -> {id: folder}; a bare id reads <capture_root>/<id>."""
    sources: dict[str, Path] = {}
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        source_id, _, folder = item.partition("=")
        source_id = source_id.strip()
        if not SOURCE_ID.match(source_id):
            raise ValueError(f"bad source id {source_id!r} in BRAIN_PUBLISH_SOURCES")
        sources[source_id] = _expand(folder.strip()) if folder.strip() else capture_root / source_id
    return sources


def settings_from_env(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ if env is None else env)
    capture_root = _expand(env.get("BRAIN_CAPTURE_ROOT", "~/capture"))
    return Settings(
        repo=_expand(env.get("BRAIN_REPO", "~/brain")),
        remote=env.get("BRAIN_REMOTE", "origin"),
        branch=env.get("BRAIN_BRANCH", "main"),
        gbrain=env.get("GBRAIN_BIN", "gbrain"),
        sources=parse_sources(env.get("BRAIN_PUBLISH_SOURCES", ""), capture_root),
        extract=frozenset(
            s.strip() for s in env.get("BRAIN_PUBLISH_EXTRACT", "").split(",") if s.strip()
        ),
        sync_timeout=int(env.get("BRAIN_PUBLISH_SYNC_TIMEOUT", "1200")),
    )


class PublishError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _fail(code: int, message: str) -> PublishError:
    return PublishError(code, f"publish: {message}")


class RepoLock:
    """One mkdir lock inside .git, shared by every publish on this repository."""

    def __init__(self, settings: Settings):
        self.path = settings.repo / ".git" / LOCK_NAME
        self.stale = settings.lock_stale_seconds
        self.wait = settings.lock_wait_seconds

    def __enter__(self) -> "RepoLock":
        waited = 0
        while True:
            try:
                self.path.mkdir()
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age > self.stale:
                    # A dead run's lock: clear it and try again.
                    try:
                        self.path.rmdir()
                    except OSError:
                        pass
                    continue
                if waited >= self.wait:
                    raise _fail(EXIT_LOCKED, f"another run has held {self.path} for {waited} seconds")
                time.sleep(5)
                waited += 5

    def __exit__(self, *exc) -> None:
        try:
            self.path.rmdir()
        except OSError:
            pass


def _git(settings: Settings, *args: str, quiet_ok: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", "-C", str(settings.repo), *args], capture_output=True, text=True, check=False
    )
    if result.returncode != 0 and not quiet_ok:
        detail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        raise _fail(result.returncode, f"git {args[0]} failed: {' | '.join(detail)}")
    return result


def _commit(settings: Settings, message: str, paths: list[str], *, tracked_only: bool) -> bool:
    """Commit only these paths; anything else staged in the checkout stays out. True if it committed."""
    present = [p for p in paths if (settings.repo / p).exists()]
    if not present:
        return False
    _git(settings, "add", "-u" if tracked_only else "-A", "--", *present)
    staged = _git(settings, "diff", "--cached", "--quiet", "--", *present, quiet_ok=True)
    if staged.returncode == 0:
        return False  # nothing changed
    _git(settings, "commit", "--quiet", "-m", message, "--", *present)
    return True


def _pull(settings: Settings) -> None:
    # --autostash: files the index leaves in the checkout must never block the pull.
    _git(settings, "pull", "--rebase", "--autostash", "--quiet", settings.remote, settings.branch)


def _push(settings: Settings) -> None:
    first = _git(settings, "push", "--quiet", settings.remote, f"HEAD:{settings.branch}", quiet_ok=True)
    if first.returncode == 0:
        return
    # Someone pushed in between: rebase onto theirs and try once more.
    _pull(settings)
    _git(settings, "push", "--quiet", settings.remote, f"HEAD:{settings.branch}")


def _copy(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    argv = ["rsync", "-a", "--delete"]
    for pattern in COPY_EXCLUDES:
        argv.extend(["--exclude", pattern])
    argv.extend([f"{src}/", f"{dest}/"])
    result = subprocess.run(argv, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise _fail(result.returncode, f"copy failed: {result.stderr.strip()}")


def _sync_index(settings: Settings, source_id: str, dest: Path) -> None:
    argv = [settings.gbrain, "sync", "--repo", str(dest), "--source", source_id, *SYNC_FLAGS]
    if source_id not in settings.extract:
        argv.append("--no-extract")
    try:
        proc = subprocess.Popen(argv, start_new_session=True)
    except OSError as exc:
        raise _fail(EXIT_USAGE, f"cannot run {settings.gbrain}: {exc}") from exc
    try:
        rc = proc.wait(timeout=settings.sync_timeout or None)
    except subprocess.TimeoutExpired:
        # Kill the whole process tree, not only the parent.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        raise _fail(EXIT_TIMEOUT, f"index sync of {source_id} ran past {settings.sync_timeout} seconds")
    if rc != 0:
        raise _fail(rc, f"index sync of {source_id} exited {rc}")


def publish(source_id: str, src: Path | None, settings: Settings, *, index: bool = True) -> None:
    if source_id not in settings.sources:
        known = ", ".join(sorted(settings.sources)) or "none; set BRAIN_PUBLISH_SOURCES"
        raise _fail(EXIT_USAGE, f"unknown source {source_id!r} (known: {known})")
    folder = src if src is not None else settings.sources[source_id]
    if not folder.is_dir():
        raise _fail(EXIT_NO_INPUT, f"missing folder {folder}")
    if not any(p.name not in {".DS_Store"} for p in folder.iterdir()):
        # An empty capture is a failed read, not a quiet day; copying it would delete the source.
        raise _fail(EXIT_NO_INPUT, f"empty folder {folder}")
    if not (settings.repo / ".git").is_dir():
        raise _fail(EXIT_NO_INPUT, f"{settings.repo} is not a git repository")

    rel = f"sources/{source_id}"
    dest = settings.repo / rel
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    with RepoLock(settings):
        _pull(settings)
        _copy(folder, dest)
        _commit(settings, f"snapshot: {source_id} {stamp}", [rel], tracked_only=False)
        # Push before indexing, so the sources reach the remote even if the index fails,
        # and every time, so a commit an earlier failed run left behind goes out too.
        _push(settings)

    if not index:
        return
    # Outside the lock: a sync takes minutes and other routines must not wait on it.
    _sync_index(settings, source_id, dest)

    with RepoLock(settings):
        # The index may edit files it reads; keep those edits, never files it adds.
        if _commit(settings, f"index: post-sync {source_id} {stamp}", [rel, ".gitignore"], tracked_only=True):
            _push(settings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a capture routine's output to the sources repository.")
    parser.add_argument("source_id", help="Source id, one of BRAIN_PUBLISH_SOURCES")
    parser.add_argument("folder", nargs="?", type=Path, help="Folder to publish instead of the configured one")
    parser.add_argument("--no-index", action="store_true", help="Commit and push only; skip the index sync")
    args = parser.parse_args(argv)
    try:
        settings = settings_from_env()
        publish(args.source_id, args.folder, settings, index=not args.no_index)
    except ValueError as exc:
        print(f"publish: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except PublishError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
