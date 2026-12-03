"""Email capture: dump parsing, conversion, noise filtering and company links.

Every message, page, person and domain here is made up.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EMAIL = ROOT / "capture/email"
sys.path.insert(0, str(EMAIL))

import company_links  # noqa: E402
import convert  # noqa: E402
import noise_filter  # noqa: E402
import parse_dump  # noqa: E402

classify = noise_filter.classify
NoiseFilter = noise_filter.NoiseFilter

PAGES = {
    "companies/Northwind + Söhne Lines.md": "type: company\ndomains: [northwind-lines.example]\n",
    "companies/Contoso Foods.md": "type: customer\ndomains:\n  - contoso-foods.example\n  - contoso.example\n",
    "companies/Our Company.md": "type: company\nrelationship: own\ndomains: [ourco.example]\n",
    "companies/Fabrikam.md": "type: company\nrelationship: external\n",
}
NORTHWIND = "[[Northwind + Söhne Lines]]"
CONTOSO = "[[Contoso Foods]]"


def make_vault(root, pages=PAGES):
    for rel, fm in pages.items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\n{fm}---\n# {path.stem}\n", encoding="utf-8")
    return Path(root)


def email_file(from_address, to="", cc=""):
    lines = ["---", 'subject: "Drawings"', f'from: "{from_address}"', f'from_address: "{from_address}"']
    if to:
        lines.append(f'to: "{to}"')
    if cc:
        lines.append(f'cc: "{cc}"')
    return "\n".join(lines + ["email_id: 1", "---", "", "# Drawings", "", "Body.", ""])


def run_script(name, *args, cwd=None):
    env = {k: v for k, v in os.environ.items() if k != "EMAIL_CAPTURE_SETTINGS"}
    return subprocess.run([sys.executable, str(EMAIL / name), *args],
                          capture_output=True, text=True, cwd=cwd, env=env)


class ClassifyTests(unittest.TestCase):
    def test_calendar_receipts_skipped(self):
        for subject in ["Accepted: Weekly ops call", "Declined: Contoso Foods review",
                        "Tentative: Northwind spring exhibit", "Canceled: Board meeting",
                        "Accettato: riunione", "已接受: team catch up"]:
            self.assertEqual(classify(subject), "calendar-receipt", subject)

    def test_replies_and_mentions_kept(self):
        self.assertIsNone(classify("RE: Accepted: team catch up"))
        self.assertIsNone(classify("Design request accepted by Northwind"))

    def test_auto_reply_skipped(self):
        self.assertEqual(classify("Automatic reply: Spring exhibit"), "auto-reply")

    def test_commercial_mail_kept(self):
        for subject in ["Northwind drawings for July", "Contoso Foods exhibit draft list",
                        "Design changes ready for review", "", None]:
            self.assertIsNone(classify(subject), subject)

    def test_settings_patterns_replace_defaults(self):
        patterns = noise_filter.compile_patterns([{"name": "digest", "subject": r"^weekly digest"}])
        self.assertEqual(classify("Weekly Digest #4", patterns), "digest")
        self.assertIsNone(classify("Accepted: call", patterns))

    def test_example_settings_load_and_compile(self):
        cfg = convert.email_settings.load(EMAIL / "settings.example.json")
        patterns = noise_filter.compile_patterns(cfg["noise_patterns"])
        self.assertEqual(classify("Build digest 4471 is ready", patterns), "build-digest")
        self.assertIsNone(classify("RE: Build digest 4471 is ready", patterns))

    def test_unknown_setting_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "s.json"
            path.write_text('{"out_dri": "x"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "out_dri"):
                convert.email_settings.load(path)


class NoiseLedgerTests(unittest.TestCase):
    def _email(self, eid, subject):
        return {"id": eid, "subject": subject, "from": "no-reply@studio.example", "date_iso": "2026-07-15"}

    def test_skip_writes_ledger_and_dedups(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "ledger.jsonl"
            nf = NoiseFilter(ledger)
            self.assertEqual(nf.check(self._email("1", "Automatic reply: drawings")), "auto-reply")
            self.assertIsNone(nf.check(self._email("2", "Contoso exhibit draft list")))
            rows = [json.loads(line) for line in ledger.read_text().splitlines()]
            self.assertEqual([(r["email_id"], r["pattern"]) for r in rows], [("1", "auto-reply")])
            nf2 = NoiseFilter(ledger)
            self.assertEqual(nf2.check(self._email("1", "Automatic reply: drawings")), "already-skipped")
            self.assertEqual(len(ledger.read_text().splitlines()), 1)
            self.assertEqual(nf2.skipped_known, 1)

    def test_unwritable_ledger_fails_open(self):
        with tempfile.TemporaryDirectory() as td:
            nf = NoiseFilter(Path(td) / "missing-dir" / "ledger.jsonl")
            self.assertIsNone(nf.check(self._email("9", "Automatic reply: drawings")))


DUMP = """\
===MSG_START===
ID: 812
Subject: Spring exhibit
From: "Dana Reyes <dana@else.example>" <dana.reyes@northwind-lines.example>
To: ops@contoso-foods.example
Cc:
Date: Wednesday, October 21, 2026 at 9:12:00 AM
Read: true
Attachments: drawings.xlsx|20480|application/vnd.ms-excel;;;map.png|512|image/png
Body:
The exhibit opens with twelve sketches.
Date: this line is body text.
===MSG_END===
===MSG_START===
ID: 813
Subject: Accepted: Weekly ops call
From: Sam Lee <sam.lee@contoso-foods.example>
Date: Wednesday, October 21, 2026 at 10:00:00 AM
Body:
===MSG_END===
"""


class ParseDumpTests(unittest.TestCase):
    def test_dump_file_fields(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "inbox_2026-10-21.txt"
            path.write_text(DUMP, encoding="utf-8")
            first, second = parse_dump.parse_dump_file(path)
        self.assertEqual(first["id"], "812")
        self.assertEqual(first["folder"], "inbox")
        self.assertEqual(first["date_iso"], "2026-10-21")
        self.assertEqual(first["year"], 2026)
        self.assertEqual(first["cc"], "")
        self.assertTrue(first["is_read"])
        self.assertEqual([a["filename"] for a in first["attachments"]], ["drawings.xlsx", "map.png"])
        self.assertEqual([a["position"] for a in first["attachments"]], [1, 2])
        self.assertEqual(first["attachment_count"], 2)
        self.assertIn("Date: this line is body text.", first["body"])
        self.assertEqual(second["body"], "")

    def test_date_forms(self):
        self.assertEqual(parse_dump.parse_date("October 21, 2026 9:12 AM"), (2026, "2026-10-21"))
        self.assertEqual(parse_dump.parse_date("2026-10-21T09:12:00"), (2026, "2026-10-21"))
        self.assertEqual(parse_dump.parse_date("21 Oct 2026"), (2026, "2026-10-21"))
        self.assertEqual(parse_dump.parse_date("not a date"), (None, None))

    def test_offset_dates_file_by_local_day(self):
        old = os.environ.get("TZ")
        self.addCleanup(lambda: (os.environ.__setitem__("TZ", old) if old else os.environ.pop("TZ", None),
                                 __import__("time").tzset()))
        os.environ["TZ"] = "Asia/Singapore"
        __import__("time").tzset()
        self.assertEqual(parse_dump.parse_date("Tue, 20 Oct 2026 23:30:00 +0000"), (2026, "2026-10-21"))
        self.assertEqual(parse_dump.parse_date("2026-10-20T23:30:00Z"), (2026, "2026-10-21"))

    def test_merge_keeps_longer_body_and_attachments(self):
        short = {"id": "1", "body": "hi", "attachments": [{"filename": "a.pdf"}]}
        longer = {"id": "1", "body": "hi there", "attachments": []}
        merged, changed = parse_dump.merge_message(short, longer)
        self.assertTrue(changed)
        self.assertEqual(merged["body"], "hi there")
        self.assertEqual(merged["attachments"], [{"filename": "a.pdf"}])
        same, changed = parse_dump.merge_message(merged, short)
        self.assertFalse(changed)

    def test_equal_length_dump_copies_keep_first_metadata(self):
        first = {"id": "1", "body": "first", "folder": "inbox"}
        second = {"id": "1", "body": "other", "folder": "archive",
                  "attachments": [{"filename": "drawings.pdf"}]}
        merged, changed = parse_dump.merge_message(first, second)
        self.assertTrue(changed)
        self.assertEqual(merged["body"], "first")
        self.assertEqual(merged["folder"], "inbox")
        self.assertEqual(merged["attachments"], second["attachments"])

    def test_same_message_in_two_dumps_is_one(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "inbox_1.txt").write_text(DUMP, encoding="utf-8")
            (Path(td) / "archive_1.txt").write_text(DUMP.replace("twelve sketches", "twelve sketches, confirmed"), encoding="utf-8")
            messages = parse_dump.read_dumps([Path(td)])
        self.assertEqual(sorted(m["id"] for m in messages), ["812", "813"])
        self.assertIn("confirmed", next(m for m in messages if m["id"] == "812")["body"])

    def test_missing_dump_folder_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            parse_dump.read_dumps([Path("/nonexistent-dump-folder")])


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.work = Path(self.td.name)
        self.out = self.work / "sources"
        self.state = self.work / "state"

    def tearDown(self):
        self.td.cleanup()

    def run_convert(self, emails=None, *extra, expect=0):
        args = ["--out", str(self.out), "--state", str(self.state), "--pages", str(self.work / "vault"), *extra]
        if emails is not None:
            path = self.work / "emails.json"
            path.write_text(json.dumps(emails), encoding="utf-8")
            args += ["--json", str(path)]
        proc = run_script("convert.py", *args, cwd=self.work)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc.stdout

    def files(self):
        return sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*.md"))

    def stored_ids(self):
        conn = sqlite3.connect(self.state / "emails.db")
        try:
            return {r[0] for r in conn.execute("SELECT email_id FROM emails")}
        finally:
            conn.close()

    def test_long_message_keys_that_cut_to_the_same_name_keep_two_files(self):
        base = {"subject": "Space", "from": "Dana <dana@northwind-lines.example>", "to": "",
                "date_iso": "2026-10-21", "body": "Body one."}
        emails = [dict(base, id="a" * 40 + "1@northwind-lines.example", date="21 October 2026 at 09:00:01"),
                  dict(base, id="a" * 40 + "2@northwind-lines.example", date="21 October 2026 at 09:00:02",
                       body="Body two.")]
        self.run_convert(emails)
        bodies = [(self.out / f).read_text(encoding="utf-8") for f in self.files()]
        self.assertEqual(len(bodies), 2)
        self.assertTrue(any("Body one." in b for b in bodies) and any("Body two." in b for b in bodies))

    def test_dump_to_files_by_year_and_month(self):
        dump = self.work / "dump"
        dump.mkdir()
        (dump / "inbox_2026-10-21.txt").write_text(DUMP, encoding="utf-8")
        out = self.run_convert(None, "--dump", str(dump))
        self.assertEqual(self.files(), ["2026/10/2026-10-21_812_Spring_exhibit.md"])
        text = (self.out / self.files()[0]).read_text(encoding="utf-8")
        self.assertIn('from_address: "dana.reyes@northwind-lines.example"', text)
        self.assertIn("attachments_manifest: ", text)
        self.assertIn("- drawings.xlsx (20,480 bytes) [application/vnd.ms-excel]", text)
        self.assertIn("Skipped (noise): 1 new", out)
        self.assertTrue((self.state / "noise-skip-ledger.jsonl").exists())

    def test_dump_and_standalone_cli_keep_longest_body_and_attachments(self):
        dump = self.work / "dump"
        dump.mkdir()
        blocks = []
        for body, folder, attachments in [("a" * 10, "inbox", "drawings.pdf|128|application/pdf"),
                                           ("b" * 20, "archive", ""),
                                           ("c" * 15, "sent", ""), ("d" * 20, "sent", "")]:
            blocks.append(f"===MSG_START===\nID: 7\nSubject: Northwind Lines drawings\n"
                          f"From: ops@example.com\nDate: October 21, 2026 9:12 AM\n"
                          f"Folder: {folder}\nAttachments: {attachments}\nBody:\n{body}\n===MSG_END===\n")
        blocks.append("===MSG_START===\nID: 8\nSubject: Contoso Foods drawings\n"
                      "From: ops@example.com\nDate: October 22, 2026 9:12 AM\n"
                      "Body:\nA newer offer.\n===MSG_END===\n")
        (dump / "messages.txt").write_text("".join(blocks), encoding="utf-8")
        parsed = self.work / "parsed.json"
        proc = run_script("parse_dump.py", "--dump", str(dump), "--output", str(parsed))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        messages = json.loads(parsed.read_text(encoding="utf-8"))
        self.assertEqual([m["id"] for m in messages], ["8", "7"])
        self.assertEqual(messages[1]["body"], "b" * 20)
        self.assertEqual(messages[1]["folder"], "archive")
        self.assertEqual(messages[1]["attachments"][0]["filename"], "drawings.pdf")
        self.run_convert(None, "--dump", str(dump))
        self.assertEqual(self.stored_ids(), {"7", "8"})
        path = self.out / "2026/10/2026-10-21_7_Northwind_Lines_drawings.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn("b" * 20, text)
        self.assertIn("folder: archive", text)
        self.assertIn('attachment_titles: "drawings.pdf"', text)
        before = path.stat().st_mtime_ns
        self.assertIn("Unchanged: 2", self.run_convert(None, "--dump", str(dump)))
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_noise_skipped_normal_kept_and_rerun_quiet(self):
        noisy = {"id": "100", "subject": "Automatic reply: drawings", "from": "away@studio.example",
                 "date_iso": "2026-07-15", "folder": "inbox", "body": "machine"}
        normal = {"id": "101", "subject": "Northwind drawings for July",
                  "from": "Dana Reyes <dana.reyes@northwind-lines.example>",
                  "date_iso": "2026-07-15", "folder": "inbox", "body": "real"}
        out = self.run_convert([noisy, normal])
        self.assertEqual(len(self.files()), 1)
        self.assertIn("_101_", self.files()[0])
        self.assertEqual(self.stored_ids(), {"101"})
        self.assertIn("Skipped (noise): 1 new", out)
        out = self.run_convert([noisy, normal])
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(len((self.state / "noise-skip-ledger.jsonl").read_text().splitlines()), 1)
        self.assertIn("0 new + 1 previously ledgered", out)
        self.assertIn("Unchanged: 1", out)

    def test_noise_filter_is_forward_only(self):
        stored = {"id": "200", "subject": "Exhibit update (older import)", "from": "no-reply@studio.example",
                  "date_iso": "2026-07-14", "folder": "inbox", "body": "machine"}
        self.run_convert([stored])
        out = self.run_convert([dict(stored, subject="Automatic reply: exhibit")])
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.stored_ids(), {"200"})
        self.assertIn("Skipped (noise): 0 new", out)

    def test_refiled_copy_with_a_new_key_is_skipped(self):
        base = {"subject": "Spring exhibit", "from": "Dana Reyes <dana.reyes@northwind-lines.example>",
                "date": "Wednesday, October 21, 2026 at 9:12:00 AM", "folder": "inbox", "body": "Cut to 40."}
        self.run_convert([dict(base, id="1")])
        out = self.run_convert([dict(base, id="2", folder="archive")])
        self.assertEqual(self.stored_ids(), {"1"})
        self.assertEqual(len(self.files()), 1)
        self.assertIn("Skipped (copy of a stored message): 1", out)

    def test_bodiless_copy_skipped_but_copy_with_body_replaces_bodiless(self):
        base = {"subject": "Space", "from": "a@northwind-lines.example", "date": "October 21, 2026 9:12 AM"}
        self.run_convert([dict(base, id="1", body="")])
        self.run_convert([dict(base, id="2", body="")])
        self.assertEqual(self.stored_ids(), {"1"})
        self.run_convert([dict(base, id="3", body="Now with text")])
        self.assertEqual(self.stored_ids(), {"1", "3"})

    def test_shorter_body_never_replaces_a_stored_one(self):
        mail = {"id": "7", "subject": "Drawings", "from": "a@northwind-lines.example",
                "date_iso": "2026-10-21", "body": "The full text of the design brief."}
        self.run_convert([mail])
        path = self.out / self.files()[0]
        self.run_convert([dict(mail, body="The full")])
        self.assertIn("full text of the design brief", path.read_text(encoding="utf-8"))
        self.run_convert([dict(mail, body="The full text of the design brief, now longer.")])
        self.assertIn("now longer", path.read_text(encoding="utf-8"))
        self.assertEqual(len(self.files()), 1)

    def test_json_duplicate_ids_keep_longest_body_and_attachments_on_rerun(self):
        mail = {"id": "7", "subject": "Northwind Lines drawings", "from": "ops@example.com",
                "date_iso": "2026-10-21"}
        attachment = {"filename": "drawings.pdf", "size": 128, "content_type": "application/pdf"}
        emails = [dict(mail, body="a" * 10, attachments=[attachment]),
                  dict(mail, id=7, body="b" * 20), dict(mail, body="c" * 15)]
        self.run_convert(emails)
        [rel] = self.files()
        path = self.out / rel
        text = path.read_text(encoding="utf-8")
        self.assertIn("b" * 20, text)
        self.assertIn('"name": "drawings.pdf", "size": 128, "content_type": "application/pdf"', text)
        conn = sqlite3.connect(self.state / "emails.db")
        try:
            self.assertEqual(conn.execute(
                "SELECT email_id, body, has_attachments, attachment_count FROM emails").fetchall(),
                [("7", "b" * 20, 1, 1)])
        finally:
            conn.close()
        before = path.stat().st_mtime_ns
        out = self.run_convert(emails)
        self.assertEqual(self.files(), [rel])
        self.assertEqual(path.stat().st_mtime_ns, before)
        self.assertIn("New: 0", out)
        self.assertIn("Refreshed: 0", out)
        self.assertIn("Unchanged: 1", out)

    def test_equal_length_json_copies_keep_latest_metadata_and_attachments(self):
        mail = {"id": "7", "subject": "Northwind Lines drawings", "from": "ops@example.com",
                "date_iso": "2026-10-21", "folder": "inbox", "body": "first"}
        self.run_convert([dict(mail, attachments=[{"filename": "drawings.pdf"}]),
                          dict(mail, body="other", folder="archive", attachments=[])])
        [rel] = self.files()
        text = (self.out / rel).read_text(encoding="utf-8")
        self.assertIn("\nother\n", text)
        self.assertIn("folder: archive", text)
        self.assertIn('attachment_titles: "drawings.pdf"', text)
        self.assertIn("has_attachments: true", text)
        self.assertIn("attachment_count: 1", text)

    def test_json_shorter_copy_can_supply_missing_attachments(self):
        mail = {"id": "7", "subject": "Northwind Lines drawings", "from": "ops@example.com",
                "date_iso": "2026-10-21", "body": "The full design brief."}
        self.run_convert([mail, dict(mail, body="Short", attachments=[{"filename": "drawings.pdf"}])])
        [rel] = self.files()
        text = (self.out / rel).read_text(encoding="utf-8")
        self.assertIn(mail["body"], text)
        self.assertIn('attachment_titles: "drawings.pdf"', text)

    def test_json_messages_without_ids_keep_original_positions_after_merging(self):
        mail = {"subject": "Contoso Foods drawings", "from": "ops@example.com",
                "date_iso": "2026-10-21", "body": "First offer."}
        emails = [dict(mail, id="duplicate"), dict(mail, id="duplicate", body="A longer offer."),
                  mail, dict(mail, body="Second offer.")]
        self.run_convert(emails)
        expected = ["2026/10/2026-10-21_2_Contoso_Foods_drawings.md",
                    "2026/10/2026-10-21_3_Contoso_Foods_drawings.md",
                    "2026/10/2026-10-21_duplicate_Contoso_Foods_drawings.md"]
        self.assertEqual(self.files(), expected)
        self.assertEqual(self.stored_ids(), {"duplicate", "2", "3"})
        self.assertIn("First offer.", (self.out / expected[0]).read_text(encoding="utf-8"))
        self.assertIn("Second offer.", (self.out / expected[1]).read_text(encoding="utf-8"))
        before = {rel: (self.out / rel).stat().st_mtime_ns for rel in expected}
        self.assertIn("Unchanged: 3", self.run_convert(emails))
        self.assertEqual({rel: (self.out / rel).stat().st_mtime_ns for rel in expected}, before)

    def test_json_header_copies_keep_first_seen_id(self):
        mail = {"subject": "Contoso Foods drawings", "from": "ops@example.com",
                "date": "October 21, 2026 9:12 AM", "body": "First offer."}
        out = self.run_convert([dict(mail, id="z-first"),
                                dict(mail, id="a-second", body="A longer refiled copy."),
                                dict(mail, id="z-first", body="The complete first offer.")])
        self.assertEqual(self.stored_ids(), {"z-first"})
        self.assertIn("Skipped (copy of a stored message): 1", out)
        [rel] = self.files()
        self.assertIn("_z-first_", rel)
        self.assertIn("The complete first offer.", (self.out / rel).read_text(encoding="utf-8"))

    def test_json_merged_refresh_keeps_stored_path(self):
        mail = {"id": "7", "subject": "Northwind Lines drawings", "from": "ops@example.com",
                "date_iso": "2026-10-21", "body": "Original."}
        self.run_convert([mail])
        [rel] = self.files()
        updated = dict(mail, subject="Northwind Lines revised drawings", date_iso="2026-10-22")
        self.run_convert([dict(updated, body="a" * 10), dict(updated, body="b" * 20),
                          dict(updated, body="c" * 15)])
        self.assertEqual(self.files(), [rel])
        self.assertIn("b" * 20, (self.out / rel).read_text(encoding="utf-8"))

    def test_unchanged_file_is_not_rewritten(self):
        mail = {"id": "8", "subject": "Drawings", "from": "a@northwind-lines.example",
                "date_iso": "2026-10-21", "body": "Text."}
        self.run_convert([mail])
        path = self.out / self.files()[0]
        before = path.stat().st_mtime_ns
        self.run_convert([mail])
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_message_without_a_date_goes_to_unknown(self):
        self.run_convert([{"id": "9", "subject": "No date", "from": "a@northwind-lines.example", "body": "x"}])
        self.assertEqual(self.files(), ["unknown/unknown_9_No_date.md"])

    def test_converter_adds_the_companies_line(self):
        make_vault(self.work / "vault")
        mail = {"id": "301", "subject": "Space", "from": "Dana <dana@northwind-lines.example>",
                "to": "ops@ourco.example", "date_iso": "2026-07-15", "folder": "inbox", "body": "Hi"}
        self.run_convert([mail])
        [path] = self.out.rglob("*.md")
        self.assertEqual(path.read_text(encoding="utf-8").splitlines()[-1], f"Companies: {NORTHWIND}")

    def test_missing_vault_converts_without_links(self):
        out = self.run_convert([{"id": "1", "subject": "x", "from": "a@northwind-lines.example",
                                 "date_iso": "2026-07-15", "body": "x"}])
        self.assertEqual(len(self.files()), 1)
        self.assertNotIn("Companies:", (self.out / self.files()[0]).read_text(encoding="utf-8"))
        self.assertIn("New: 1", out)

    def test_settings_file_sets_the_folders(self):
        settings = self.work / "settings.json"
        settings.write_text(json.dumps({"out_dir": str(self.out), "state_dir": str(self.state),
                                        "pages_dir": str(self.work / "vault")}), encoding="utf-8")
        (self.work / "emails.json").write_text(json.dumps([{"id": "5", "subject": "x", "from": "a@b.example",
                                                            "date_iso": "2026-07-15", "body": "x"}]))
        proc = run_script("convert.py", "--settings", str(settings), "--json", str(self.work / "emails.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.files(), ["2026/07/2026-07-15_5_x.md"])
        self.assertTrue((self.state / "emails.db").exists())

    def test_missing_input_fails(self):
        proc = run_script("convert.py", "--json", str(self.work / "absent.json"),
                          "--out", str(self.out), "--state", str(self.state))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error:", proc.stderr)


class CompanyLinksTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.domains = company_links.load_domain_map(make_vault(self.td.name))

    def tearDown(self):
        self.td.cleanup()

    def link(self, text):
        return company_links.link(text, *self.domains)

    def test_sender_match(self):
        out = self.link(email_file("ann@northwind-lines.example", to="me@ourco.example"))
        self.assertTrue(out.endswith(f"Body.\n\nCompanies: {NORTHWIND}\n"))

    def test_subdomain_maps_through_parent(self):
        out = self.link(email_file("ann@mail.contoso.example"))
        self.assertTrue(out.endswith(f"\n\nCompanies: {CONTOSO}\n"))

    def test_own_sender_uses_to_in_order_without_repeats(self):
        to = ("Ann <ann@contoso-foods.example>; Bob <bob@northwind-lines.example>; "
              "cy@contoso.example")
        out = self.link(email_file("me@ourco.example", to=to))
        self.assertEqual(out.splitlines()[-1], f"Companies: {CONTOSO} {NORTHWIND}")

    def test_cc_ignored(self):
        text = email_file("me@ourco.example", to="you@unknown.example", cc="Ann <ann@northwind-lines.example>")
        self.assertEqual(self.link(text), text)

    def test_own_domains_never_linked(self):
        text = email_file("me@ourco.example", to="you@mail.ourco.example")
        self.assertEqual(self.link(text), text)
        self.assertNotIn("Our Company", self.link(email_file("ann@northwind-lines.example", to="me@ourco.example")))

    def test_no_line_when_no_match(self):
        text = email_file("x@unknown.example", to="me@ourco.example")
        self.assertEqual(self.link(text), text)

    def test_duplicate_domain_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            pages = dict(PAGES, **{"companies/Copy.md": "domains: [northwind-lines.example]\n"})
            with self.assertRaises(company_links.DomainConflict) as caught:
                company_links.load_domain_map(make_vault(td, pages))
            self.assertIn("northwind-lines.example", str(caught.exception))
            self.assertNotIn("northwind-lines.example", caught.exception.domain_map)
            self.assertIn("contoso.example", caught.exception.domain_map)

    def test_inline_comments_do_not_hide_own_or_domains(self):
        with tempfile.TemporaryDirectory() as td:
            pages = dict(PAGES, **{"companies/Our Company.md":
                                   "relationship: own # us\ndomains: [ourco.example] # mail\n"})
            domains = company_links.load_domain_map(make_vault(td, pages))
            out = company_links.link(email_file("me@ourco.example", to="ann@northwind-lines.example"), *domains)
            self.assertTrue(out.endswith(f"Companies: {NORTHWIND}\n"))

    def test_quoted_own_value_with_comment_is_own(self):
        with tempfile.TemporaryDirectory() as td:
            pages = dict(PAGES, **{"companies/Our Company.md":
                                   'relationship: "own" # us\ndomains: [ourco.example]\n'})
            domains = company_links.load_domain_map(make_vault(td, pages))
            out = company_links.link(email_file("me@ourco.example", to="ann@northwind-lines.example"), *domains)
            self.assertTrue(out.endswith(f"Companies: {NORTHWIND}\n"))

    def test_quoted_display_name_with_comma_is_not_an_address(self):
        to = '\\"team@contoso.example, Ann\\" <ann@northwind-lines.example>'
        out = self.link(email_file("me@ourco.example", to=to))
        self.assertTrue(out.endswith(f"Companies: {NORTHWIND}\n"))

    def test_converter_quoted_names_groups_and_apostrophes(self):
        addresses = company_links._addresses
        self.assertEqual(addresses("'team@contoso.example, Ann' <ann@northwind-lines.example>"),
                         ["ann@northwind-lines.example"])
        self.assertEqual(addresses("Team: ann@northwind-lines.example, bob@contoso.example;"),
                         ["ann@northwind-lines.example", "bob@contoso.example"])
        self.assertEqual(addresses("Sean O'Brien <sean@contoso.example>; Ann <ann@northwind-lines.example>"),
                         ["sean@contoso.example", "ann@northwind-lines.example"])

    def test_own_page_with_link_own_gets_its_mail_and_recipients_keep_theirs(self):
        with tempfile.TemporaryDirectory() as td:
            pages = dict(PAGES, **{"companies/Sister Lines.md":
                                   "relationship: own\nlink_own: true\ndomains: [sister.example]\n"})
            domains = company_links.load_domain_map(make_vault(td, pages))
            sent = company_links.link(email_file("cfo@sister.example", to="ann@northwind-lines.example"), *domains)
            self.assertTrue(sent.endswith(f"Companies: [[Sister Lines]] {NORTHWIND}\n"))
            received = company_links.link(email_file("me@ourco.example", to="cfo@sister.example"), *domains)
            self.assertTrue(received.endswith("Companies: [[Sister Lines]]\n"))
            internal = company_links.link(email_file("me@ourco.example", to="you@ourco.example"), *domains)
            self.assertNotIn("Companies:", internal)

    def test_link_format_path_and_slug(self):
        with tempfile.TemporaryDirectory() as td:
            vault = make_vault(td)
            by_slug = company_links.load_domain_map(vault, ["companies"], "[[vault:{slug}]]")
            by_path = company_links.load_domain_map(vault, ["companies"], "[[{path}]]")
        self.assertEqual(by_slug[0]["northwind-lines.example"], "[[vault:companies/northwind-sohne-lines]]")
        self.assertEqual(by_path[0]["contoso.example"], "[[companies/Contoso Foods]]")
        out = company_links.link(email_file("a@northwind-lines.example"), *by_slug)
        self.assertEqual(company_links.link(out, *by_slug), out)

    def test_trailer_followed_by_blank_lines_is_replaced(self):
        again = self.link(self.link(email_file("ann@northwind-lines.example")) + "\n\n")
        self.assertEqual(again.count("Companies:"), 1)
        self.assertTrue(again.endswith(f"Companies: {NORTHWIND}\n"))

    def test_rerun_is_idempotent_and_unchanged_files_are_not_rewritten(self):
        once = self.link(email_file("ann@northwind-lines.example"))
        self.assertEqual(self.link(once), once)
        out = Path(self.td.name) / "sources" / "2026" / "10"
        out.mkdir(parents=True)
        (out / "a.md").write_text(once, encoding="utf-8")
        before = (out / "a.md").stat().st_mtime_ns
        result = run_script("company_links.py", "--out", str(Path(self.td.name) / "sources"),
                            "--pages", self.td.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unchanged: 1", result.stdout)
        self.assertEqual((out / "a.md").stat().st_mtime_ns, before)

    def test_script_adds_lines_to_stored_files_and_fails_on_conflict(self):
        out = Path(self.td.name) / "sources"
        out.mkdir()
        (out / "a.md").write_text(email_file("ann@northwind-lines.example"), encoding="utf-8")
        dry = run_script("company_links.py", "--out", str(out), "--pages", self.td.name, "--dry-run")
        self.assertIn("changed: 1", dry.stdout)
        self.assertNotIn("Companies:", (out / "a.md").read_text(encoding="utf-8"))
        result = run_script("company_links.py", "--out", str(out), "--pages", self.td.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((out / "a.md").read_text(encoding="utf-8").endswith(f"Companies: {NORTHWIND}\n"))
        make_vault(self.td.name, {"companies/Copy.md": "domains: [northwind-lines.example]\n"})
        conflict = run_script("company_links.py", "--out", str(out), "--pages", self.td.name)
        self.assertEqual(conflict.returncode, 2)
        self.assertIn("more than one page", conflict.stderr)

    def test_line_replaced_or_removed_when_domains_change(self):
        original = email_file("ann@northwind-lines.example")
        linked = self.link(original)
        with tempfile.TemporaryDirectory() as td:
            moved = dict(PAGES, **{
                "companies/Northwind + Söhne Lines.md": "domains: []\n",
                "companies/Contoso Foods.md": "domains: [contoso.example, northwind-lines.example]\n",
            })
            replaced = company_links.link(linked, *company_links.load_domain_map(make_vault(td, moved)))
        self.assertTrue(replaced.endswith(f"Body.\n\nCompanies: {CONTOSO}\n"))
        with tempfile.TemporaryDirectory() as td:
            gone = dict(PAGES, **{"companies/Northwind + Söhne Lines.md": "domains: []\n"})
            removed = company_links.link(linked, *company_links.load_domain_map(make_vault(td, gone)))
        self.assertEqual(removed, original)


if __name__ == "__main__":
    unittest.main()
