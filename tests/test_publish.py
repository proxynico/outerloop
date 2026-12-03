"""brain/publish: copy, commit, index and push, against real git in a temp dir and a stub gbrain."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("brain_publish", ROOT / "brain/publish/publish.py")
publish_mod = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = publish_mod
SPEC.loader.exec_module(publish_mod)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def configure(repo: Path, hooks: Path) -> None:
    for key, value in (
        ("user.name", "Test Operator"),
        ("user.email", "operator@example.com"),
        ("commit.gpgsign", "false"),
        ("core.hooksPath", str(hooks)),
    ):
        git(repo, "config", key, value)


@unittest.skipUnless(shutil.which("git") and shutil.which("rsync"), "needs git and rsync")
class PublishTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hooks = self.root / "no-hooks"
        self.hooks.mkdir()
        self.remote = self.root / "remote.git"
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(self.remote)], check=True)
        self.repo = self.root / "brain"
        subprocess.run(["git", "init", "--quiet", "-b", "main", str(self.repo)], check=True)
        configure(self.repo, self.hooks)
        (self.repo / "README.md").write_text("sources\n", encoding="utf-8")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "--quiet", "-m", "init")
        git(self.repo, "remote", "add", "origin", str(self.remote))
        git(self.repo, "push", "--quiet", "origin", "main")

        self.capture = self.root / "capture" / "chats"
        (self.capture / "2026").mkdir(parents=True)
        (self.capture / "2026" / "2026-10-21-northwind-ops.md").write_text(
            "# Northwind ops, 2026-10-21\n\nThe exhibit opens with twelve sketches.\n", encoding="utf-8"
        )
        (self.capture / ".obsidian").mkdir()
        (self.capture / ".obsidian" / "app.json").write_text("{}\n", encoding="utf-8")

        self.trace = self.root / "trace"
        self.gbrain = self.root / "gbrain"
        self._stub("exit 0")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _stub(self, body: str) -> None:
        self.gbrain.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{self.trace}"\n{body}\n', encoding="utf-8"
        )
        self.gbrain.chmod(0o755)

    def settings(self, **overrides) -> "publish_mod.Settings":
        values = dict(
            repo=self.repo,
            gbrain=str(self.gbrain),
            sources={"chats": self.capture, "sheets": self.root / "capture" / "sheets"},
            extract=frozenset({"chats"}),
            lock_wait_seconds=0,
        )
        values.update(overrides)
        return publish_mod.Settings(**values)

    def calls(self) -> list[str]:
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def remote_log(self) -> list[str]:
        return git(self.remote, "log", "--format=%s", "main").splitlines()

    def remote_files(self) -> set[str]:
        return set(git(self.remote, "ls-tree", "-r", "--name-only", "main").splitlines())

    def test_copies_commits_indexes_and_pushes(self) -> None:
        publish_mod.publish("chats", None, self.settings())

        dest = self.repo / "sources" / "chats"
        self.assertTrue((dest / "2026" / "2026-10-21-northwind-ops.md").exists())
        self.assertFalse((dest / ".obsidian").exists())
        self.assertIn("sources/chats/2026/2026-10-21-northwind-ops.md", self.remote_files())
        self.assertTrue(self.remote_log()[0].startswith("snapshot: chats "))
        self.assertEqual(
            [f"sync --repo {dest} --source chats --no-pull --no-embed --yes"], self.calls()
        )
        self.assertEqual("", git(self.repo, "status", "--porcelain"))

    def test_sources_not_listed_for_extraction_pass_no_extract(self) -> None:
        sheets = self.root / "capture" / "sheets"
        sheets.mkdir(parents=True)
        (sheets / "exhibit.md").write_text("| Room | Posters |\n|---|---|\n| 44 | 40 |\n", encoding="utf-8")

        publish_mod.publish("sheets", None, self.settings())

        self.assertTrue(self.calls()[0].endswith("--no-extract"))

    def test_keeps_index_edits_to_tracked_files_but_not_files_it_adds(self) -> None:
        dest = self.repo / "sources" / "chats"
        self._stub(
            f'printf "indexed: yes\\n" >> "{dest}/2026/2026-10-21-northwind-ops.md"\n'
            f'printf "derived\\n" > "{dest}/derived-page.md"'
        )

        publish_mod.publish("chats", None, self.settings())

        log = self.remote_log()
        self.assertTrue(log[0].startswith("index: post-sync chats "))
        self.assertTrue(log[1].startswith("snapshot: chats "))
        self.assertNotIn("sources/chats/derived-page.md", self.remote_files())
        pushed = git(self.remote, "show", "main:sources/chats/2026/2026-10-21-northwind-ops.md")
        self.assertIn("indexed: yes", pushed)

    def test_removed_capture_files_are_removed_from_the_repository(self) -> None:
        publish_mod.publish("chats", None, self.settings())
        (self.capture / "2026" / "2026-10-22-northwind-ops.md").write_text("# day two\n", encoding="utf-8")
        (self.capture / "2026" / "2026-10-21-northwind-ops.md").unlink()

        publish_mod.publish("chats", None, self.settings())

        files = self.remote_files()
        self.assertIn("sources/chats/2026/2026-10-22-northwind-ops.md", files)
        self.assertNotIn("sources/chats/2026/2026-10-21-northwind-ops.md", files)

    def test_index_failure_still_pushes_the_sources_and_reports_its_code(self) -> None:
        self._stub("exit 3")

        with self.assertRaises(publish_mod.PublishError) as caught:
            publish_mod.publish("chats", None, self.settings())

        self.assertEqual(3, caught.exception.code)
        self.assertIn("sources/chats/2026/2026-10-21-northwind-ops.md", self.remote_files())

    def test_index_past_its_time_limit_is_killed(self) -> None:
        self._stub("sleep 30")
        started = time.monotonic()

        with self.assertRaises(publish_mod.PublishError) as caught:
            publish_mod.publish("chats", None, self.settings(sync_timeout=1))

        self.assertEqual(publish_mod.EXIT_TIMEOUT, caught.exception.code)
        self.assertLess(time.monotonic() - started, 20)

    def test_push_rebases_when_someone_pushed_meanwhile(self) -> None:
        other = self.root / "other"
        subprocess.run(["git", "clone", "--quiet", str(self.remote), str(other)], check=True)
        configure(other, self.hooks)
        dest = self.repo / "sources" / "chats"
        # While the index runs, another machine pushes a commit of its own.
        self._stub(
            f'git -C "{other}" pull --quiet --rebase origin main && '
            f'printf "x\\n" > "{other}/archive-note.md" && '
            f'git -C "{other}" add archive-note.md && '
            f'git -C "{other}" commit --quiet -m "archive: note" && '
            f'git -C "{other}" push --quiet origin main && '
            f'printf "indexed: yes\\n" >> "{dest}/2026/2026-10-21-northwind-ops.md"'
        )

        publish_mod.publish("chats", None, self.settings())

        log = self.remote_log()
        self.assertTrue(log[0].startswith("index: post-sync chats "))
        self.assertEqual("archive: note", log[1])

    def test_unknown_source_exits_64_and_runs_nothing(self) -> None:
        with self.assertRaises(publish_mod.PublishError) as caught:
            publish_mod.publish("email", None, self.settings())
        self.assertEqual(64, caught.exception.code)
        self.assertEqual([], self.calls())
        self.assertEqual(["init"], self.remote_log())

    def test_missing_or_empty_folder_publishes_nothing(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        for folder in (self.root / "missing", empty):
            with self.subTest(folder=folder.name):
                with self.assertRaises(publish_mod.PublishError) as caught:
                    publish_mod.publish("chats", folder, self.settings())
                self.assertEqual(2, caught.exception.code)
        self.assertEqual([], self.calls())
        self.assertEqual(["init"], self.remote_log())

    def test_a_held_lock_stops_the_run_and_a_stale_one_is_cleared(self) -> None:
        lock = self.repo / ".git" / publish_mod.LOCK_NAME
        lock.mkdir()
        with self.assertRaises(publish_mod.PublishError) as caught:
            publish_mod.publish("chats", None, self.settings())
        self.assertEqual(publish_mod.EXIT_LOCKED, caught.exception.code)

        old = time.time() - 3600
        os.utime(lock, (old, old))
        publish_mod.publish("chats", None, self.settings())
        self.assertFalse(lock.exists())

    def test_command_line_reads_settings_from_the_environment(self) -> None:
        env = {
            **os.environ,
            "BRAIN_REPO": str(self.repo),
            "BRAIN_CAPTURE_ROOT": str(self.root / "capture"),
            "BRAIN_PUBLISH_SOURCES": "chats",
            "GBRAIN_BIN": str(self.gbrain),
        }
        result = subprocess.run(
            [sys.executable, str(ROOT / "brain/publish/publish.py"), "chats", "--no-index"],
            env=env, capture_output=True, text=True, check=False,
        )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)
        self.assertEqual([], self.calls())
        self.assertIn("sources/chats/2026/2026-10-21-northwind-ops.md", self.remote_files())

    def test_source_settings_parse(self) -> None:
        capture = Path("/srv/capture")
        self.assertEqual(
            {"chats": capture / "chats", "sheets": Path("/srv/exports/sheets")},
            publish_mod.parse_sources("chats, sheets=/srv/exports/sheets", capture),
        )
        with self.assertRaises(ValueError):
            publish_mod.parse_sources("../escape", capture)


if __name__ == "__main__":
    unittest.main()
