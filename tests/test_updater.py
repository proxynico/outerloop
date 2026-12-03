"""The nightly updater's checker, section writes, refusals, batching and write-mode guard.

Every page, meeting and model reply here is fabricated. Tests use temporary folders only
and never call a model: the model command is a stub or `call_model` is patched."""

import contextlib
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_path = Path(__file__).resolve().parents[1] / "brain" / "updater" / "updater"
_loader = importlib.machinery.SourceFileLoader("updater", str(_path))
_spec = importlib.util.spec_from_loader("updater", _loader)
up = importlib.util.module_from_spec(_spec)
_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
_loader.exec_module(up)
sys.dont_write_bytecode = _bytecode
# Tests never read a real style guide, labels file or model command.
up.STYLE = Path(tempfile.gettempdir()) / "updater-test-missing" / "STYLE.md"
up.LABELS = {}
up.MODEL_CMD = ""
up.LOG_FILE = ""
up.log = lambda msg: None

STEM = "2026-09-24 Contoso Foods - Review"
INTRO = "2026-09-01 Contoso Foods - Intro"
CITE = f"[Source: [[{STEM}]]]"
INTRO_CITE = f"[Source: [[{INTRO}]]]"
DIRECT = "[Source: Ana Silva, direct 2026-09-02]"
LABELS = {"company": ("Relationship", "Editor", "Edition", "Format", "Problems")}

PAGE = f"""---
type: company
code: CTF
last-enriched: 2026-09-01
---
# Contoso Foods

> Fabricated customer.

## Now
- **Posture:** steady customer. {INTRO_CITE}
- **Judgment:** always check the printed proof. {DIRECT}

## Open Threads
- **Poster layout (2026-09-01)** — Contoso Foods requests a wider margin. {INTRO_CITE}

## How to work with them

## See Also
- [[Northwind Lines]]: prints their posters

## Timeline
- **2026-09-01** | First call held with Contoso Foods about the poster design. {INTRO_CITE}
"""

LABELLED = f"""---
type: company
---
# Contoso Foods

> Fabricated customer.

## Now
- **Relationship:** steady customer. [Source: [[2026-08-01 Contoso Foods - Intro]]] {INTRO_CITE} [Source: [[2026-W37]]] [Source: WhatsApp, Contoso ops, 2026-09-05]
- **Relationship:** always check the printed proof. {DIRECT}
- **Problems:** needs a larger type size. {INTRO_CITE}

## Open Threads

## How to work with them

## See Also

## Timeline
- **2026-09-01** | First call held with Contoso Foods about the poster design. {INTRO_CITE}
"""


def proposal(**changes):
    return dict(dict(timeline=[], state=[], threads=[]), **changes)


def fabricated_vault(tmp, page=PAGE, meeting_text="Fabricated note about Contoso Foods.\n"):
    vault = Path(tmp)
    for name in ("companies", "people", "meetings", "weeks", ".git"):
        (vault / name).mkdir(parents=True)
    (vault / "companies/Contoso Foods.md").write_text(page)
    (vault / "companies/Northwind Lines.md").write_text(
        PAGE.replace("# Contoso Foods", "# Northwind Lines").replace("code: CTF", "code: NWL")
        .replace("- [[Northwind Lines]]: prints their posters", "- [[Contoso Foods]]: a customer"))
    (vault / "meetings" / f"{STEM}.md").write_text(meeting_text)
    return vault


def reply(*names):
    return json.dumps({"entities": [
        {"entity": name, "state": [], "threads": [],
         "timeline": [f"{name} agreed to the revised poster design."]} for name in names]})


class CompilePageTest(unittest.TestCase):
    def test_edits_cite_the_meeting_and_leave_other_sections_alone(self):
        changes = proposal(
            timeline=["Contoso Foods agreed to the revised poster design after a second review."],
            state=[{"op": "replace", "old": f"- **Posture:** steady customer. {INTRO_CITE}",
                    "new": "**Posture:** committed customer since the design review."}],
            threads=[{"op": "close", "old": up.line_ids(PAGE)["T1"], "new": ""}])
        after = up.compile_page(PAGE, changes, STEM, "2026-09-24")
        self.assertIn(f"- **Posture:** committed customer since the design review. {INTRO_CITE} {CITE}",
                      after)
        self.assertNotIn("Poster layout", after)
        self.assertIn("- **2026-09-24** | Contoso Foods agreed to the revised poster design after a "
                      f"second review. {CITE}\n- **2026-09-01**", after)
        self.assertIn("last-enriched: 2026-09-24", after)
        self.assertIn(DIRECT, after)
        self.assertIn("> Fabricated customer.\n\n## Now", after)
        self.assertIn("## See Also\n- [[Northwind Lines]]: prints their posters\n\n", after)

    def test_a_direct_statement_is_never_edited(self):
        changes = proposal(state=[{
            "op": "replace", "old": f"- **Judgment:** always check the printed proof. {DIRECT}",
            "new": "**Judgment:** the editor approved the colour proof."}])
        with self.assertRaises(up.Refused):
            up.compile_page(PAGE, changes, STEM, "2026-09-24")

    def test_personal_page_is_refused(self):
        personal = PAGE.replace("type: company", "type: person\ncategory: personal")
        with self.assertRaises(up.Refused):
            up.compile_page(personal, proposal(
                timeline=["Contoso Foods agreed to the revised poster design."]), STEM, "2026-09-24")

    def test_a_page_without_its_sections_is_refused(self):
        for missing in ("## Now\n", "## Open Threads\n", "## Timeline\n"):
            page = PAGE.replace(missing, "## Notes\n")
            with self.subTest(missing=missing), self.assertRaises(up.Refused):
                up.compile_page(page, proposal(
                    timeline=["Contoso Foods agreed to the revised poster design."]), STEM, "2026-09-24")

    def test_text_that_supplies_its_own_source_or_breaks_the_length_limits_is_refused(self):
        for bad in (f"Contoso Foods agreed to the revised poster design. {INTRO_CITE}",
                    "Too short.", "x" * 301):
            with self.subTest(bad=bad[:20]), self.assertRaises(up.Refused):
                up.compile_page(PAGE, proposal(timeline=[bad]), STEM, "2026-09-24")

    def test_section_caps_hold(self):
        threads = "".join(f"- **Thread {i} (2026-09-01)** — fabricated open item. {INTRO_CITE}\n"
                          for i in range(up.MAX_THREADS))
        page = PAGE.replace(f"- **Poster layout (2026-09-01)** — Contoso Foods requests a wider margin. "
                            f"{INTRO_CITE}\n", threads)
        add = {"op": "add", "old": "", "new": "**Another thread** — one past the cap of seven."}
        with self.assertRaises(up.Refused):
            up.compile_page(page, proposal(threads=[add]), STEM, "2026-09-24")
        now = "".join(f"- **Point {i}:** fabricated detail. {INTRO_CITE}\n" for i in range(up.MAX_NOW))
        page = PAGE.replace(f"- **Posture:** steady customer. {INTRO_CITE}\n", now)
        add = {"op": "add", "old": "", "new": "**Point x:** one more fabricated detail."}
        with self.assertRaises(up.Refused):
            up.compile_page(page, proposal(state=[add]), STEM, "2026-09-24")

    def test_timeline_only_grows_and_keeps_dates_in_order(self):
        after = up.compile_page(PAGE, proposal(
            timeline=["Contoso Foods agreed to the revised poster design."]), STEM, "2026-09-24")
        timeline = after.split("## Timeline\n")[1].splitlines()
        self.assertEqual([l[4:14] for l in timeline], ["2026-09-24", "2026-09-01"])
        self.assertIn(PAGE.split("## Timeline\n")[1].strip(), after)
        self.assertEqual(up.compile_page(after, proposal(
            timeline=["Contoso Foods agreed to the revised poster design."]), STEM, "2026-09-24"), after)


class PromptTest(unittest.TestCase):
    def test_prompt_states_every_section_cap_the_checker_enforces(self):
        for section, cap in (("Now", up.MAX_NOW), ("Open Threads", up.MAX_THREADS),
                             ("lessons", up.MAX_LESSONS)):
            self.assertRegex(up.PROMPT, rf"{section}\s+at\s+most\s+{cap}\b")

    def test_prompt_keeps_plans_as_plans_and_unnamed_parties_unnamed(self):
        self.assertIn('"was to", "will", "agreed to" or "proposed" keeps that tense', up.PROMPT)
        self.assertIn("Never name a person or company the meeting does not name.", up.PROMPT)

    def test_prompt_carries_the_style_guide_and_runs_without_it(self):
        style = ("# Style\n\n## Scope\n\n- Fabricated scope.\n\n## Rules\n\n| Rule | Evidence |\n"
                 "|---|---|\n| Open with the fact. | \"Fabricated quote\" |\n"
                 "| No em dashes. Sentences end in periods. | None. |\n\n"
                 "## Avoid\n\n- Template enthusiasm.\n- Passive voice when someone did something.\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "STYLE.md"
            path.write_text(style)
            with mock.patch.object(up, "STYLE", path):
                prompt = up.prompt_for(STEM, "2026-09-24", "Fabricated note.", {"Contoso Foods": PAGE})
        for line in ("- Open with the fact.", "- No em dashes. Sentences end in periods.",
                     "- Template enthusiasm.", "- Passive voice when someone did something."):
            self.assertIn(line, prompt)
        for absent in ("Fabricated quote", "Fabricated scope"):
            self.assertNotIn(absent, prompt)
        bare = up.prompt_for(STEM, "2026-09-24", "Fabricated note.", {"Contoso Foods": PAGE})
        self.assertNotIn("style guide", bare)
        self.assertIn("Fabricated note.", bare)


class ModelCommandTest(unittest.TestCase):
    def test_the_command_gets_the_prompt_on_stdin_and_the_schema_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = Path(tmp) / "seen.txt"
            stub = Path(tmp) / "stub.py"
            stub.write_text(
                "import json, os, sys\n"
                f"open({str(seen)!r}, 'w').write(sys.stdin.read() + '\\n' + "
                "json.load(open(os.environ['UPDATER_SCHEMA_FILE']))['required'][0])\n"
                "print(json.dumps({'structuredOutput': {'entities': []}}))\n")
            with mock.patch.object(up, "MODEL_CMD", f'"{sys.executable}" "{stub}"'):
                self.assertEqual(up.propose(STEM, "2026-09-24", "END-OF-NOTE", {}), [])
            self.assertIn("END-OF-NOTE", seen.read_text())
            self.assertTrue(seen.read_text().endswith("\nentities"))

    def test_unreadable_or_failed_model_output_is_refused(self):
        self.assertEqual(up.entities_from('```json\n{"entities": []}\n```'), [])
        self.assertEqual(up.entities_from(json.dumps({"result": '{"entities": []}'})), [])
        for bad in ("not json", '{"entities": "x"}', "[]"):
            with self.subTest(bad=bad), self.assertRaises(up.Refused):
                up.entities_from(bad)
        with mock.patch.object(up, "MODEL_CMD", "exit 3"), self.assertRaises(up.Refused):
            up.call_model("prompt")
        with mock.patch.object(up, "MODEL_CMD", ""), self.assertRaises(up.Refused):
            up.call_model("prompt")


class BatchingTest(unittest.TestCase):
    def test_a_big_meeting_reaches_the_model_whole_in_batches(self):
        names = [f"Fabricated Person {i:02d}" for i in range(40)]
        now = "".join(f"- **Point {j}:** {'fabricated detail ' * 10}{INTRO_CITE}\n" for j in range(15))
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "people").mkdir()
            for name in names:
                (vault / "people" / f"{name}.md").write_text(
                    f"---\ntype: person\n---\n# {name}\n\n## Now\n{now}\n"
                    "## Open Threads\n\n## Timeline\n")
            meeting = vault / f"{STEM}.md"
            meeting.write_text("Fabricated note naming " + ", ".join(names) + ". END-OF-NOTE\n")
            with mock.patch.object(up, "STATE_DIR", vault / "state"), \
                    mock.patch.object(up, "call_model", return_value=reply()) as model:
                self.assertEqual(up.run_meeting(meeting, up.entity_index(vault), True, 80), (0, 0))
        prompts = [c.args[0] for c in model.call_args_list]
        self.assertGreater(len(prompts), 1)
        for prompt in prompts:
            self.assertLess(len(prompt.encode()), up.BATCH_BYTES + 9000)
            self.assertIn("END-OF-NOTE", prompt)
        sent = [n for p in prompts for n in re.findall(r"^### (.+)$", p, re.M)]
        self.assertEqual(sorted(sent), names)


class LabelledNowTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(up, "LABELS", LABELS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_now_takes_only_its_labels_once_each_in_order(self):
        add = lambda new: proposal(state=[{"op": "add", "old": "", "new": new}])
        for bad in ("**Posture:** a label companies do not have.",
                    "**Problems:** a second Problems bullet for this page."):
            with self.subTest(bad=bad), self.assertRaises(up.Refused):
                up.compile_page(LABELLED, add(bad), STEM, "2026-09-24")
        after = up.compile_page(LABELLED, add("**Editor:** the editor selects the cover."),
                                STEM, "2026-09-24")
        now = after.split("## Now\n")[1].split("\n\n")[0].splitlines()
        self.assertEqual([up.label_of(l[2:]) for l in now],
                         ["Relationship", "Relationship", "Editor", "Problems"])
        self.assertTrue(up.protected(now[1]))

    def test_a_rewritten_now_line_keeps_the_new_source_and_the_two_newest_old_ones(self):
        old = LABELLED.split("## Now\n")[1].splitlines()[0]
        after = up.compile_page(LABELLED, proposal(state=[{
            "op": "replace", "old": old, "new": "**Relationship:** committed customer."}]),
            STEM, "2026-09-24")
        self.assertIn(f"- **Relationship:** committed customer. {CITE} [Source: [[2026-W37]]] "
                      "[Source: WhatsApp, Contoso ops, 2026-09-05]\n", after)

    def test_the_page_shows_its_labels_and_empty_lessons_to_the_model(self):
        rendered = up.render_page("Contoso Foods", LABELLED)
        self.assertIn("now labels: " + ", ".join(LABELS["company"]), rendered)
        self.assertIn("lessons: none yet", rendered)
        self.assertIn("S3: **Problems:** needs a larger type size.", rendered)
        after = up.compile_page(LABELLED, proposal(analysis=[{
            "op": "add", "old": "", "new": "**Write it down.** Contoso Foods moves only on paper."}]),
            STEM, "2026-09-24")
        self.assertIn(f"## How to work with them\n- **Write it down.** Contoso Foods moves only "
                      f"on paper. {CITE}\n", after)


class SectionsTest(unittest.TestCase):
    def test_summary_and_see_also_are_written_by_the_same_checker(self):
        changes = proposal(summary="Fabricated customer that approved the revised poster design.",
                           see_also=["[[Northwind Lines]]: prints their illustrated posters",
                                     "[[Contoso Foods]]: its own page"])
        page = PAGE.replace("- [[Northwind Lines]]: prints their posters", "- [[Fabrikam]]: a supplier")
        after = up.compile_page(page, changes, STEM, "2026-09-24",
                                known={"Contoso Foods", "Northwind Lines"})
        self.assertIn("# Contoso Foods\n\n> Fabricated customer that approved the revised poster design."
                      "\n\n## Now", after)
        self.assertIn("- [[Fabrikam]]: a supplier\n- [[Northwind Lines]]: prints their illustrated "
                      "posters\n", after)
        self.assertNotIn("its own page", after)

    def test_lessons_need_their_section(self):
        changes = proposal(analysis=[{"op": "add", "old": "",
                                      "new": "**Layout:** they move only when the layout is written down."}])
        with self.assertRaises(up.Refused):
            up.compile_page(PAGE.replace("## How to work with them\n\n", ""), changes, STEM,
                            "2026-09-24")
        after = up.compile_page(PAGE, changes, STEM, "2026-09-24")
        self.assertIn(f"## How to work with them\n- **Layout:** they move only when the layout is "
                      f"written down. {CITE}\n", after)

    def test_see_also_to_a_missing_page_is_refused(self):
        with self.assertRaises(up.Refused):
            up.compile_page(PAGE, proposal(see_also=["[[Nowhere]]: invented link"]), STEM,
                            "2026-09-24", known={"Contoso Foods", "Northwind Lines"})

    def test_lines_are_named_by_id_or_exact_text_and_unknown_ids_are_refused(self):
        line = f"- **Posture:** steady customer. {INTRO_CITE}"
        for ref in ("S1", line):
            resolved = up.resolve_ids(proposal(state=[{"op": "replace", "old": ref, "new": "x"}]),
                                      up.line_ids(PAGE))
            self.assertEqual(resolved["state"][0]["old"], line)
        with self.assertRaises(up.Refused):
            up.resolve_ids(proposal(state=[{"op": "replace", "old": "S9", "new": "x"}]),
                           up.line_ids(PAGE))

    def test_plain_sources_cite_as_text_and_bad_ones_are_refused(self):
        for stem in ("Email #86206, Ana Silva, 2026-10-12", "Email 86206, Ana Silva, 2026-10-12", "WeChat, Ana Silva, 2026-10-12",
                     "Sheet, Exhibit planner, Posters, 2026-10-12"):
            self.assertEqual(up.source_window(stem), ("2026-10-12", "2026-10-12"))
            after = up.compile_page(PAGE, proposal(
                timeline=["Contoso Foods confirmed the poster design in writing."]), stem, "2026-10-12")
            self.assertIn("- **2026-10-12** | Contoso Foods confirmed the poster design in writing. "
                          f"[Source: {stem}]", after)
        for bad in ("Email 86 206, Ana Silva, 2026-10-12", "Email #86206, Silva, Ana, 2026-10-12",
                    "WhatsApp, Contoso [ops], 2026-10-12", "WhatsApp, A, B, 2026-10-12"):
            with self.subTest(bad=bad), self.assertRaises(up.Refused):
                up.source_window(bad)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = fabricated_vault(self.tmp.name,
                                      meeting_text="Fabricated note about Contoso Foods and NWL.\n")
        self.state = self.vault / "state"
        self.contoso = self.vault / "companies/Contoso Foods.md"
        self.northwind = self.vault / "companies/Northwind Lines.md"

    def night(self, max_writes, model_reply, *extra, mode="git"):
        argv = ["--meeting", STEM, "--max-writes", str(max_writes), *extra]
        with mock.patch.object(up, "VAULT", self.vault), \
                mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.object(up, "MODEL_CMD", "stub"), \
                mock.patch.dict(up.os.environ, {"UPDATER_WRITE_MODE": mode}), \
                mock.patch.object(up, "call_model", return_value=model_reply), \
                mock.patch.object(up, "log") as log, \
                contextlib.redirect_stdout(io.StringIO()):
            rc = up.main(argv)
        return rc, "\n".join(c.args[0] for c in log.call_args_list)

    def test_pages_are_found_by_name_alias_or_code(self):
        index = up.entity_index(self.vault)
        self.assertEqual(sorted(up.mentioned_entities("Contoso Foods and NWL met.", index)),
                         ["Contoso Foods", "Northwind Lines"])
        self.northwind.write_text(self.northwind.read_text().replace(
            "code: NWL", "aliases: [Northwind, NW Lines]"))
        self.assertEqual(up.mentioned_entities("Called Northwind today.", index), ["Northwind Lines"])

    def test_write_limit_defers_the_note_and_refusals_keep_it_open(self):
        # Contoso fits the two-line budget, Northwind does not, and a page outside the batch is refused.
        rc, logs = self.night(2, reply("Ghost", "Contoso Foods", "Northwind Lines"))
        self.assertEqual(rc, 1, logs)
        self.assertIn("applied=2 failed=1 limited=true", logs)
        self.assertIn("REFUSED Ghost: not one of the pages sent", logs)
        self.assertFalse((self.state / "processed.txt").exists())
        self.assertEqual((self.state / "done" / f"{STEM}.txt").read_text(), "Contoso Foods\n")
        after_first = self.contoso.read_text()
        self.assertIn("Contoso Foods agreed to the revised poster design.", after_first)

        rc, logs = self.night(80, reply("Contoso Foods", "Northwind Lines"))
        self.assertEqual(rc, 0, logs)
        self.assertIn("applied=2 failed=0 limited=false", logs)
        self.assertIn(STEM, (self.state / "processed.txt").read_text())
        self.assertFalse((self.state / "done" / f"{STEM}.txt").exists())
        self.assertEqual(self.contoso.read_text(), after_first)
        self.assertIn("Northwind Lines agreed to the revised poster design.", self.northwind.read_text())

    def test_write_limit_alone_does_not_fail_the_run(self):
        rc, logs = self.night(1, reply("Contoso Foods"))
        self.assertEqual(rc, 0, logs)
        self.assertIn("applied=0 failed=0 limited=true", logs)

    def test_a_page_already_citing_the_note_is_skipped(self):
        self.contoso.write_text(PAGE.replace(
            "## Timeline\n", f"## Timeline\n- **2026-09-24** | Already compiled here. {CITE}\n"))
        self.northwind.unlink()
        with mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.object(up, "call_model") as model:
            result = up.run_meeting(self.vault / "meetings" / f"{STEM}.md",
                                    up.entity_index(self.vault), False, 80)
        model.assert_not_called()
        self.assertEqual(result, (0, 0))

    def test_a_page_edited_since_it_was_read_is_refused_and_retried(self):
        original_compile = up.compile_page

        def edit_while_compiling(*args, **kwargs):
            after = original_compile(*args, **kwargs)
            self.contoso.write_text(PAGE + "\n## Notes\nEdited by hand during the run.\n")
            return after

        with mock.patch.object(up, "compile_page", side_effect=edit_while_compiling):
            rc, logs = self.night(80, reply("Contoso Foods"))
        self.assertEqual(rc, 1, logs)
        self.assertIn("REFUSED Contoso Foods: page changed since it was read", logs)
        self.assertIn("Edited by hand during the run.", self.contoso.read_text())
        self.assertNotIn("agreed to the revised poster design", self.contoso.read_text())
        self.assertFalse((self.state / "processed.txt").exists())

    def test_dry_run_writes_no_pages(self):
        rc, logs = self.night(80, reply("Contoso Foods"), "--dry-run", mode="")
        self.assertEqual(rc, 0, logs)
        self.assertIn("would update Contoso Foods", logs)
        self.assertEqual(self.contoso.read_text(), PAGE)
        self.assertFalse(self.state.exists())

    def test_preview_leaves_a_writers_lock_untouched_and_writers_still_exclude_each_other(self):
        self.state.mkdir()
        lock_path = self.state / ".run.lock"
        lock_path.write_text("held by writer\n")
        before = lock_path.stat().st_mtime_ns
        with lock_path.open("r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rc, logs = self.night(80, reply("Contoso Foods"), "--dry-run", mode="")
            self.assertEqual(rc, 0, logs)
            self.assertIn("would update Contoso Foods", logs)
            self.assertEqual(self.contoso.read_text(), PAGE)
            self.assertEqual(lock_path.read_text(), "held by writer\n")
            self.assertEqual(lock_path.stat().st_mtime_ns, before)
            self.assertEqual(sorted(p.name for p in self.state.iterdir()), [".run.lock"])

            rc, logs = self.night(80, reply("Contoso Foods"))
            self.assertEqual(rc, 1, logs)
            self.assertIn("ABORT: another run holds the lock", logs)
            self.assertEqual(self.contoso.read_text(), PAGE)

    def test_write_mode_is_declared_and_needs_the_vaults_git(self):
        self.assertIsNone(up.mode_error("git", self.vault))
        self.assertIsNotNone(up.mode_error("", self.vault))
        self.assertIsNotNone(up.mode_error("copy", self.vault))
        rc, logs = self.night(80, reply("Contoso Foods"), mode="")
        self.assertEqual(rc, 1)
        self.assertIn("ABORT: UPDATER_WRITE_MODE must be 'git'", logs)
        (self.vault / ".git").rmdir()
        rc, logs = self.night(80, reply("Contoso Foods"))
        self.assertEqual(rc, 1)
        self.assertIn("ABORT: git mode needs the vault's .git", logs)
        self.assertEqual(self.contoso.read_text(), PAGE)

    def test_a_nightly_run_without_a_model_command_stops(self):
        with mock.patch.object(up, "VAULT", self.vault), \
                mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.object(up, "MODEL_CMD", ""), \
                mock.patch.dict(up.os.environ, {"UPDATER_WRITE_MODE": "git"}), \
                mock.patch.object(up, "log") as log:
            self.assertEqual(up.main(["--meeting", STEM]), 1)
        self.assertIn("UPDATER_MODEL_CMD", log.call_args_list[-1].args[0])


class AttendedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = fabricated_vault(self.tmp.name)
        self.state = self.vault / "state"
        self.contoso = self.vault / "companies/Contoso Foods.md"
        self.northwind = self.vault / "companies/Northwind Lines.md"

    @staticmethod
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def apply(self, envelope, *argv, dry_run=False):
        payload = self.vault / "proposals.json"
        payload.write_text(json.dumps(envelope))
        argv = [*argv, "--proposals", str(payload)] + (["--dry-run"] if dry_run else [])
        with mock.patch.object(up, "VAULT", self.vault), \
                mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.dict(up.os.environ, {"UPDATER_WRITE_MODE": "git"}), \
                mock.patch.object(up, "call_model") as model, \
                mock.patch.object(up, "log") as log, \
                contextlib.redirect_stdout(io.StringIO()):
            rc = up.main(argv)
        model.assert_not_called()
        return rc, "\n".join(c.args[0] for c in log.call_args_list)

    def test_attended_proposals_write_without_calling_the_model(self):
        rc, logs = self.apply({"entities": [proposal(
            entity="Contoso Foods", timeline=["Contoso Foods agreed to the revised poster design."])]},
            "--meeting", STEM)
        self.assertEqual(rc, 0, logs)
        self.assertIn(f"- **2026-09-24** | Contoso Foods agreed to the revised poster design. {CITE}",
                      self.contoso.read_text())

    def test_retrying_an_attended_source_adds_nothing_twice(self):
        envelope = {"entities": [proposal(entity="Contoso Foods", state=[
            {"op": "add", "old": "", "new": "**Terms:** poster design confirmed in writing."}])]}
        for _ in range(2):
            rc, logs = self.apply(envelope, "--source", "Email key, Example sales, 2026-10-12")
            self.assertEqual(rc, 0, logs)
        self.assertEqual(self.contoso.read_text().count("poster design confirmed in writing"), 1)
        self.assertIn("UNCHANGED Contoso Foods", logs)

    def test_direct_statements_are_cited_to_the_person_and_protected(self):
        line = f"- **Posture:** steady customer. {INTRO_CITE}"
        rc, logs = self.apply({"entities": [proposal(entity="Contoso Foods", state=[{
            "op": "replace", "old": line, "new": "**Posture:** owned by Contoso Holdings since 2025."}])]},
            "--direct", "Ben Okafor", "2026-10-10")
        self.assertEqual(rc, 0, logs)
        posture = next(l for l in self.contoso.read_text().splitlines()
                       if l.startswith("- **Posture:**"))
        self.assertTrue(posture.endswith(f"{INTRO_CITE} [Source: Ben Okafor, direct 2026-10-10]"))
        self.assertTrue(up.protected(posture))
        self.assertEqual(self.apply({"entities": []}, "--direct", "Okafor, Ben", "2026-10-10")[0], 1)

    def test_chat_facts_cite_the_chat_day_and_stay_editable(self):
        stem = "WhatsApp, Contoso ops, 2026-10-12"
        line = f"- **Posture:** steady customer. {INTRO_CITE}"
        rc, logs = self.apply({"entities": [proposal(
            entity="Contoso Foods",
            timeline=["Contoso's buyer wrote that the poster design works for 2027 budgets."],
            state=[{"op": "replace", "old": line,
                    "new": "**Posture:** steady customer; the buyer answers within hours."}])]},
            "--source", stem)
        self.assertEqual(rc, 0, logs)
        text = self.contoso.read_text()
        self.assertIn("- **2026-10-12** | Contoso's buyer wrote that the poster design works for 2027 "
                      f"budgets. [Source: {stem}]", text)
        posture = next(l for l in text.splitlines() if l.startswith("- **Posture:**"))
        self.assertFalse(up.protected(posture))
        with self.assertRaises(up.Refused):
            up.compile_page(PAGE, proposal(timeline=["2026-10-13 | A fact from the next day's chat."]),
                            stem, "2026-10-12")
        self.assertEqual(self.apply({"entities": []}, "--source", STEM)[0], 1)

    def test_weekly_timeline_lines_carry_their_own_dates_inside_the_week(self):
        week = "2026-W39"
        source = self.vault / "weeks" / f"{week}.md"
        source.write_text("Fabricated weekly about Contoso Foods.\n")
        envelope = lambda day: {"source_sha256": self.digest(source), "entities": [proposal(
            entity="Contoso Foods", base_sha256=self.digest(self.contoso),
            timeline=[f"{day} | Contoso Foods confirmed the poster design by email."])]}
        self.assertEqual(self.apply(envelope("2026-10-02"), "--meeting", week)[0], 1)
        rc, logs = self.apply(envelope("2026-09-23"), "--meeting", week)
        self.assertEqual(rc, 0, logs)
        text = self.contoso.read_text()
        self.assertIn("- **2026-09-23** | Contoso Foods confirmed the poster design by email. "
                      f"[Source: [[{week}]]]", text)
        self.assertNotIn("2026-10-02", text)


class ReconcileTest(unittest.TestCase):
    """Attended weeklies and redone meetings, reconciled against source and page hashes."""
    WEEK = "2026-W39"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = fabricated_vault(self.tmp.name)
        self.source = self.vault / "weeks" / f"{self.WEEK}.md"
        self.source.write_text("Fabricated weekly about Contoso Foods and Northwind Lines.\n")
        self.contoso = self.vault / "companies/Contoso Foods.md"
        self.northwind = self.vault / "companies/Northwind Lines.md"
        self.state = self.vault / "state"

    @staticmethod
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def proposal(self, path=None, **changes):
        path = path or self.contoso
        return dict(proposal(entity=path.stem, base_sha256=self.digest(path), timeline=[
            "2026-09-23 | Contoso Foods confirmed the poster design by email."]), **changes)

    def run_week(self, proposals, source_hash=None, dry_run=False, stem=None):
        stem = stem or self.WEEK
        source = self.source if stem == self.WEEK else self.vault / "meetings" / f"{stem}.md"
        payload = self.vault / "proposals.json"
        payload.write_text(json.dumps({"source_sha256": source_hash or self.digest(source),
                                       "entities": proposals}))
        argv = ["--meeting", stem, "--proposals", str(payload)] + (["--dry-run"] if dry_run else [])
        with mock.patch.object(up, "VAULT", self.vault), \
                mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.dict(up.os.environ, {"UPDATER_WRITE_MODE": "git"}), \
                mock.patch.object(up, "call_model") as model, \
                mock.patch.object(up, "log") as log, \
                contextlib.redirect_stdout(io.StringIO()):
            rc = up.main(argv)
        model.assert_not_called()
        return rc, "\n".join(c.args[0] for c in log.call_args_list)

    def test_rebuilt_week_adds_late_facts_and_corrections_despite_old_receipts(self):
        old_fact = (f"- **2026-09-23** | Contoso Foods rejected the poster design. "
                    f"[Source: [[{self.WEEK}]]]\n")
        self.contoso.write_text(PAGE.replace("## Timeline\n", "## Timeline\n" + old_fact))
        done = self.state / "done" / f"{self.WEEK}.txt"
        done.parent.mkdir(parents=True)
        done.write_text("Contoso Foods\n")
        (self.state / "processed.txt").write_text(self.WEEK + "\n")
        rc, logs = self.run_week([self.proposal(timeline=[
            "2026-09-23 | Correction: Contoso Foods accepted the poster design; the rejection was wrong.",
            "2026-09-24 | Contoso Foods confirmed the first invoice would arrive next week."])])
        self.assertEqual(rc, 0, logs)
        self.assertIn("CHANGED Contoso Foods", logs)
        text = self.contoso.read_text()
        self.assertIn(old_fact, text)
        self.assertIn("Correction: Contoso Foods accepted", text)
        self.assertIn("**2026-09-24** | Contoso Foods confirmed", text)
        self.assertEqual(done.read_text(), "Contoso Foods\n")
        self.assertEqual((self.state / "processed.txt").read_text(), self.WEEK + "\n")

    def test_exact_replay_covers_all_sections_and_is_unchanged_the_second_time(self):
        self.contoso.write_text(PAGE.replace("- [[Northwind Lines]]: prints their posters\n", ""))
        ids = up.line_ids(self.contoso.read_text())
        changes = self.proposal(
            state=[{"op": "replace", "old": ids["S1"],
                    "new": "**Posture:** committed customer after the design review."},
                   {"op": "add", "old": "", "new": "**Contract:** signed for the next year."}],
            threads=[{"op": "close", "old": ids["T1"], "new": ""}],
            analysis=[{"op": "add", "old": "", "new": "**Layout:** written terms settled the dispute."}],
            summary="Fabricated customer with an agreed poster design.",
            timeline=["2026-09-23 | Contoso Foods accepted the written terms, closing the dispute."],
            see_also=["[[Northwind Lines]]: prints their posters"])
        self.assertEqual(self.run_week([changes])[0], 0)
        after = self.contoso.read_text()
        self.assertIn(INTRO, after)
        self.assertIn(DIRECT, after)
        # A later unrelated edit does not invalidate an outcome already achieved.
        self.contoso.write_text(after + "\n## Notes\nA separate note added by hand.\n")
        after = self.contoso.read_text()
        rc, logs = self.run_week([changes])
        self.assertEqual(rc, 0, logs)
        self.assertIn("UNCHANGED Contoso Foods", logs)
        self.assertEqual(self.contoso.read_text(), after)

    def test_partial_retry_skips_success_and_requires_a_fresh_base_for_a_changed_page(self):
        first, second = self.proposal(), self.proposal(self.northwind)
        self.northwind.write_text(self.northwind.read_text() + "\n## Notes\nA later fact.\n")
        rc, logs = self.run_week([first, second])
        self.assertEqual(rc, 1, logs)
        self.assertIn("REFUSED Northwind Lines: base_sha256", logs)
        after_first = self.contoso.read_text()
        second["base_sha256"] = self.digest(self.northwind)
        rc, logs = self.run_week([first, second])
        self.assertEqual(rc, 0, logs)
        self.assertIn("UNCHANGED Contoso Foods", logs)
        self.assertIn("CHANGED Northwind Lines", logs)
        self.assertEqual(self.contoso.read_text(), after_first)

    def test_stale_source_aborts_before_any_page_and_missing_hashes_are_refused(self):
        changes = self.proposal()
        for source_hash in ("0" * 64, "not-a-hash"):
            rc, logs = self.run_week([changes], source_hash=source_hash)
            self.assertEqual(rc, 1, logs)
            self.assertIn("source_sha256", logs)
            self.assertEqual(self.contoso.read_text(), PAGE)
        changes.pop("base_sha256")
        rc, logs = self.run_week([changes])
        self.assertEqual(rc, 1, logs)
        self.assertIn("base_sha256", logs)
        self.assertEqual(self.contoso.read_text(), PAGE)

    def test_dry_run_checks_stale_inputs_without_writing_pages_or_state(self):
        changes = self.proposal()
        rc, logs = self.run_week([changes], dry_run=True)
        self.assertEqual(rc, 0, logs)
        self.assertIn("CHANGED Contoso Foods", logs)
        self.assertEqual(self.contoso.read_text(), PAGE)
        self.assertFalse(self.state.exists())
        changes["base_sha256"] = "0" * 64
        self.assertEqual(self.run_week([changes], dry_run=True)[0], 1)
        self.assertFalse(self.state.exists())

    def test_rejects_ids_ambiguous_targets_and_unproven_closures(self):
        line, thread = up.line_ids(PAGE)["S1"], up.line_ids(PAGE)["T1"]
        for target in ("S1", "- **Missing:** an old bullet that was never here."):
            self.assertEqual(self.run_week([self.proposal(state=[{
                "op": "replace", "old": target, "new": "**Posture:** committed after the design review."}])])[0], 1)
        self.contoso.write_text(PAGE.replace(line, line + "\n" + line))
        self.assertEqual(self.run_week([self.proposal(state=[{
            "op": "replace", "old": line, "new": "**Posture:** committed after the design review."}])])[0], 1)
        self.contoso.write_text(PAGE.replace(thread, ""))
        self.assertEqual(self.run_week([self.proposal(threads=[
            {"op": "close", "old": thread, "new": ""}])])[0], 1)
        self.contoso.write_text(PAGE)
        self.assertEqual(self.run_week([self.proposal(timeline=[], threads=[
            {"op": "close", "old": thread, "new": ""}])])[0], 1)

    def test_rejects_operation_chains_and_duplicate_targets_or_outcomes(self):
        old = up.line_ids(PAGE)["S1"]
        new = "**Posture:** committed after the written design review."
        replacement = {"op": "replace", "old": old, "new": new}
        rendered = f"- {new} {INTRO_CITE} [Source: [[{self.WEEK}]]]"
        addition = {"op": "add", "old": "", "new": "**Contract:** signed for the coming year."}
        closure = {"op": "close", "old": up.line_ids(PAGE)["T1"], "new": ""}
        cases = [
            ("chain", {"state": [replacement, {"op": "replace", "old": rendered,
                                             "new": "**Posture:** reconsidering the agreement."}]}),
            ("duplicate replace", {"state": [replacement, replacement]}),
            ("duplicate add", {"state": [addition, addition]}),
            ("duplicate close", {"threads": [closure, closure]}),
        ]
        for label, changes in cases:
            with self.subTest(label=label):
                page = PAGE
                if label == "duplicate close":
                    page = PAGE.replace("## Timeline\n", "## Timeline\n"
                                        "- **2026-09-23** | Contoso Foods confirmed the poster design "
                                        f"by email. [Source: [[{self.WEEK}]]]\n")
                self.contoso.write_text(page)
                rc, logs = self.run_week([self.proposal(**changes)])
                self.assertEqual(rc, 1, logs)
                self.assertIn("REFUSED Contoso Foods", logs)
                self.assertEqual(self.contoso.read_text(), page)

    def test_changes_during_a_batch_are_reread_before_writing(self):
        original_compile = up.compile_page

        def edit_while_compiling(*args, **kwargs):
            after = original_compile(*args, **kwargs)
            self.contoso.write_text(PAGE + "\n## Notes\nEdited by hand during the run.\n")
            return after

        with mock.patch.object(up, "compile_page", side_effect=edit_while_compiling):
            rc, logs = self.run_week([self.proposal()])
        self.assertEqual(rc, 1, logs)
        self.assertIn("changed before write", logs)
        self.assertNotIn("confirmed the poster design", self.contoso.read_text())

        write = up.atomic_write

        def rebuild_after_first_write(path, text):
            write(path, text)
            self.source.write_text("Weekly rebuilt during the run.\n")

        self.contoso.write_text(PAGE)
        with mock.patch.object(up, "atomic_write", side_effect=rebuild_after_first_write):
            rc, logs = self.run_week([self.proposal(), self.proposal(self.northwind)])
        self.assertEqual(rc, 1, logs)
        self.assertIn("source_sha256", logs)
        self.assertIn("applied=2 failed=1", logs)
        self.assertNotIn("confirmed the poster design", self.northwind.read_text())

    def test_a_redone_meeting_with_hashes_corrects_a_page_that_cites_it(self):
        intro = self.vault / "meetings" / f"{INTRO}.md"
        intro.write_text("Rewritten note: Contoso Foods accepted the poster design.\n")
        fix = "Correction: Contoso Foods accepted the poster design on the first call."
        # Without hashes a page that cites the meeting is skipped.
        payload = self.vault / "plain.json"
        payload.write_text(json.dumps({"entities": [proposal(entity="Contoso Foods", timeline=[fix])]}))
        with mock.patch.object(up, "VAULT", self.vault), \
                mock.patch.object(up, "STATE_DIR", self.state), \
                mock.patch.dict(up.os.environ, {"UPDATER_WRITE_MODE": "git"}), \
                mock.patch.object(up, "log") as log:
            up.main(["--meeting", INTRO, "--proposals", str(payload)])
        self.assertIn("already cite this note", "\n".join(c.args[0] for c in log.call_args_list))
        self.assertEqual(self.contoso.read_text(), PAGE)
        rc, logs = self.run_week([self.proposal(timeline=[fix])], stem=INTRO)
        self.assertEqual(rc, 0, logs)
        self.assertIn(f"- **2026-09-01** | {fix} [Source: [[{INTRO}]]]", self.contoso.read_text())
        self.assertIn("First call held with Contoso Foods", self.contoso.read_text())
        rc, logs = self.run_week([self.proposal(timeline=[fix])], stem=INTRO)
        self.assertIn("UNCHANGED Contoso Foods", logs)

    def test_an_older_source_keeps_the_later_thread_date(self):
        thread = (f"- **Poster layout (2026-09-20)** — Contoso Foods requests a wider margin. {INTRO_CITE} "
                  "[Source: Email #9, Ana Silva, 2026-09-20]")
        page = PAGE.replace(up.line_ids(PAGE)["T1"], thread)
        update = {"op": "update", "old": thread,
                  "new": "**Poster layout** — Contoso Foods contests the border around the poster."}
        (self.vault / "meetings" / f"{INTRO}.md").write_text("Rewritten note.\n")
        for stem, date in ((INTRO, "2026-09-20"), (STEM, "2026-09-24")):
            with self.subTest(stem=stem):
                self.contoso.write_text(page)
                rc, logs = self.run_week([self.proposal(timeline=[], threads=[update])], stem=stem)
                self.assertEqual(rc, 0, logs)
                self.assertIn(f"- **Poster layout ({date})** — Contoso Foods contests the border around",
                              self.contoso.read_text())


if __name__ == "__main__":
    unittest.main()
