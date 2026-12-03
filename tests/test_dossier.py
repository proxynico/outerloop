"""handoff/dossier: the email context pack and the dossier, on fabricated mail and a stub gbrain."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOSSIER_DIR = ROOT / "handoff/dossier"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


context_pack = load("context_pack", DOSSIER_DIR / "context_pack.py")
dossier_mod = load("handoff_dossier", DOSSIER_DIR / "dossier.py")

OWN = frozenset({"@contoso-team.example.com"})


def email(email_id: str, subject: str, sender: str, address: str, body: str, *,
          to: str = "", cc: str = "", date: str = "2026-10-21", folder: str = "inbox") -> str:
    return (
        "---\n"
        f'subject: "{subject}"\n'
        f'from_name: "{sender}"\n'
        f'from_address: "{address}"\n'
        f'to: "{to}"\n'
        f'cc: "{cc}"\n'
        f"date: {date}\n"
        f"folder: {folder}\n"
        f"email_id: {email_id}\n"
        "---\n\n"
        f"# {subject}\n\n{body}\n"
    )


SENT_TO_ANA = email(
    "1002", "Re: Spring exhibit", "Ben Ortiz", "ben@contoso-team.example.com",
    "Thanks Ana, can you also print two posters for Contoso Foods?\n\n"
    "From: Ana Silva <ana@northwind-lines.example.com>\nDate: 21 October 2026\n\n"
    "Hi Ben,\n\nThe exhibit opens with twelve sketches of garden birds.\n",
    to="Ana Silva <ana@northwind-lines.example.com>", date="2026-10-22", folder="archive",
)
FROM_ANA = email(
    "1001", "Spring exhibit", "Ana Silva", "ana@northwind-lines.example.com",
    "Hi Ben,\n\nThe exhibit opens with twelve sketches of garden birds.\n"
    "Please confirm if Contoso Foods has its posters.\n\nBest regards,\nAna Silva\n",
    to="Ben Ortiz <ben@contoso-team.example.com>",
)
UNRELATED = email(
    "0900", "Office party", "Carla Diaz", "carla@contoso-team.example.com",
    "Dear team\n\nThe party moves to Friday.\n", date="2026-10-01",
)
NAME_IN_BODY_ONLY = email(
    "1003", "Design sheet", "Dan Kim", "dan@example.com",
    "Hi Ben,\n\nAna Silva can check the exhibit later, but this is about the design sheet.\n",
    to="Ben Ortiz <ben@contoso-team.example.com>",
)
SUBSTRING_TRAP = email(
    "1004", "Re: Design", "Eve Moss", "eve@example.com",
    "Bananas ripen today; please confirm.\n",
)
LINKPROTECT = email(
    "1005", "Re: Billing", "Eve Moss", "eve@example.com",
    "<https://linkprotect.cudasvc.com/url?a=https%3a%2f%2fexample.com%2f&c=E,1,noisy?...>\n"
    "Please confirm if Northwind removed the cover illustration.\n",
)
TOPIC_HIT = email(
    "1006", "Re: Northwind spring exhibit cover and drawings", "Ana Silva", "ana@northwind-lines.example.com",
    "Which drawings belong on the exhibit cover?\n",
)
TOPIC_NOISE_ONE_WORD = email("1007", "Drawings", "Eve Moss", "eve@example.com", "Please send drawings today.\n")
TOPIC_ONLY_IN_QUOTE = email(
    "1008", "Office update", "Eve Moss", "eve@example.com",
    "This reply is about something else.\n\nFrom: Ana Silva <ana@northwind-lines.example.com>\n"
    "Subject: Northwind spring exhibit cover and drawings\n\nWhich drawings belong on the exhibit cover?\n",
)


def write_corpus(root: Path, **files: str) -> Path:
    corpus = root / "email"
    for name, text in files.items():
        path = corpus / "2026" / "10" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return corpus


class ContextPackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def pack(self, query: str, target_type: str = "topic", **files: str) -> dict:
        corpus = write_corpus(self.root, **files)
        return context_pack.build_context_pack(corpus, query, limit=5, target_type=target_type, own_addresses=OWN)

    def test_parses_frontmatter_and_body(self) -> None:
        record = context_pack.parse_corpus_markdown(Path("x.md"), FROM_ANA)
        self.assertEqual("1001", record.email_id)
        self.assertEqual("Spring exhibit", record.subject)
        self.assertEqual("ana@northwind-lines.example.com", record.from_address)
        self.assertIn("The exhibit opens", record.body)

    def test_reads_nested_folders_counts_direction_and_sorts_newest_first(self) -> None:
        pack = self.pack("Ana Silva", a=SENT_TO_ANA, b=FROM_ANA, c=UNRELATED, d=SUBSTRING_TRAP)

        self.assertEqual(2, pack["matched_count"])
        self.assertEqual({"inbound": 1, "outbound": 1}, pack["relationship"]["direction_counts"])
        self.assertEqual(["1002", "1001"], [item["email_id"] for item in pack["evidence"]])
        self.assertEqual("2026/10/a.md", pack["evidence"][0]["path"])

    def test_own_addresses_decide_direction_and_default_to_the_sent_folder_only(self) -> None:
        corpus = write_corpus(self.root, a=SENT_TO_ANA)
        with_own = context_pack.build_context_pack(corpus, "Ana Silva", own_addresses=OWN)
        without = context_pack.build_context_pack(corpus, "Ana Silva", own_addresses=frozenset())
        self.assertEqual("outbound", with_own["evidence"][0]["direction"])
        self.assertEqual("inbound", without["evidence"][0]["direction"])
        self.assertEqual(
            frozenset({"ben@example.com", "@contoso-team.example.com"}),
            context_pack.parse_own_addresses(" Ben@example.com, @contoso-team.example.com ,"),
        )

    def test_writing_examples_are_literal_cited_and_from_the_target(self) -> None:
        pack = self.pack("Ana Silva", "person", a=SENT_TO_ANA, b=FROM_ANA)
        self.assertEqual(2, pack["schema_v"])
        self.assertNotIn("voice_markers", pack)
        self.assertNotIn("open_questions", pack["relationship"])
        self.assertEqual([{"email_id": "1001", "from": "Ana Silva", "opener": "Hi Ben,",
                           "closer": "Best regards,"}], pack["writing_examples"])
        markdown = context_pack.render_markdown(pack)
        self.assertIn("email:1001 Ana Silva: Hi Ben,", markdown)
        self.assertNotIn("Registers", markdown)

    def test_markdown_cites_ids_and_keeps_the_raw_body_out(self) -> None:
        markdown = context_pack.render_markdown(self.pack("Ana Silva", a=SENT_TO_ANA))
        self.assertIn("# Email context pack: Ana Silva", markdown)
        self.assertIn("`email:1002`", markdown)
        self.assertNotIn("The exhibit opens with twelve sketches of garden birds.", markdown)

    def test_resolved_mail_remains_evidence_without_inferred_tasks(self) -> None:
        resolved = email("1010", "Space", "Ana Silva", "ana@example.com",
                         "Confirmed, the issue is now resolved.")
        pack = self.pack("Ana Silva", "person", resolved=resolved)
        self.assertIn("resolved", pack["evidence"][0]["signal"])
        self.assertNotIn("open_questions", pack["relationship"])
        self.assertNotIn("voice_markers", pack)

    def test_person_match_cannot_combine_participants_or_address_substrings(self) -> None:
        split = email("1011", "Space", "Ana Cruz", "ana.cruz@example.com", "Design confirmed.",
                      to="Ben Silva <ben.silva@example.com>")
        other = email("1012", "Space", "Joana Silva", "joana@example.com", "Design confirmed.")
        self.assertEqual(0, self.pack("Ana Silva", "person", split=split)["matched_count"])
        self.assertEqual(0, self.pack("ana@example.com", "person", other=other)["matched_count"])

    def test_person_matches_one_quoted_participant_or_exact_tagged_address(self) -> None:
        quoted = email("1013", "Space", "Ben Ortiz", "ben@example.com", "Design confirmed.",
                       to='"Silva, Ana" <ana+space@example.com>')
        for query in ("Ana Silva", "ana+space@example.com"):
            with self.subTest(query=query):
                self.assertEqual(1, self.pack(query, "person", quoted=quoted)["matched_count"])
        fallback = FROM_ANA.replace('from_name: "Ana Silva"\n', '').replace(
            'from_address: "ana@northwind-lines.example.com"',
            'from: "Ana Silva <ana@northwind-lines.example.com>"')
        self.assertIn("1001", {item["email_id"] for item in
                              self.pack("Ana Silva", "person", fallback=fallback)["evidence"]})

    def test_semicolon_recipients_and_quoted_names_remain_separate_people(self) -> None:
        cases = [
            ("Ben Silva <ben.silva@example.com>; Ana Silva <ana@example.com>", ""),
            ("Ana Silva <ana@example.com>", "Mia Chen <mia@example.com>; Dan Kim <dan@example.com>"),
            ("Ben Ortiz <ben@example.com>", "Mia Chen <mia@example.com>; Ana Silva <ana@example.com>"),
            ('"Silva, Ana" <ana@example.com>; Ben Ortiz <ben@example.com>', ""),
            ("'Silva, Ana' <ana@example.com>; Ben Ortiz <ben@example.com>", ""),
            ('"Silva; Ana" <ana@example.com>; Ben Ortiz <ben@example.com>', ""),
            ("Operations: Ana Silva <ana@example.com>, Ben Ortiz <ben@example.com>;", ""),
            ("Ana Silva (Contoso Foods - Sales <ana@example.com>; Ben Ortiz <ben@example.com>", ""),
            ("Silva, Ana <ana@example.com>; Ben Ortiz <ben@example.com>", ""),
            ("Ana Silva' <ana@example.com>; Ben Ortiz' <ben@example.com>", ""),
            ("\"'Silva, Ana'\" <ana@example.com>; Ben Ortiz <ben@example.com>", ""),
        ]
        for to, cc in cases:
            for query in ("Ana Silva", "ana@example.com"):
                with self.subTest(to=to, cc=cc, query=query):
                    mail = email("1014", "Space", "Ben Ortiz", "ben@example.com", "Design confirmed.",
                                 to=to, cc=cc)
                    self.assertEqual(1, self.pack(query, "person", mail=mail)["matched_count"])

    def test_unclosed_client_display_names_do_not_hide_later_addresses(self) -> None:
        mail = email("1015", "Space", "Dan Kim", "dan@example.com", "Design confirmed.",
                     to="Ana Silva (Contoso Foods - Sales <ana@example.com>; Ben Ortiz <ben@example.com>",
                     cc="'Mia Chen <mia@example.com>; O'Brien, Ana <ana.obrien@example.com>")
        for query in ("Ana Silva", "ana@example.com", "Ben Ortiz", "ben@example.com",
                      "Mia Chen", "mia@example.com", "Ana O'Brien", "ana.obrien@example.com"):
            with self.subTest(query=query):
                self.assertEqual(1, self.pack(query, "person", mail=mail)["matched_count"])
        self.assertEqual(0, self.pack("Ana Mia", "person", mail=mail)["matched_count"])

    def test_unreadable_mail_is_partial_or_failed_not_a_complete_zero(self) -> None:
        corpus = write_corpus(self.root, a=FROM_ANA, b=SENT_TO_ANA)
        original = context_pack.parse_corpus_markdown
        def read(path):
            if path.name == "a.md":
                raise PermissionError("unreadable")
            return original(path)
        with patch.object(context_pack, "parse_corpus_markdown", side_effect=read):
            pack = context_pack.build_context_pack(corpus, "Ana Silva", target_type="person")
        self.assertEqual({"files_read": 1, "unreadable_paths": 1}, pack["read_status"])
        self.assertTrue(context_pack.source_status(pack).startswith("partial:"))
        with patch.object(context_pack, "parse_corpus_markdown", side_effect=PermissionError("unreadable")):
            pack, status = dossier_mod.email_context("Ana Silva", "person", corpus, 5)
        self.assertTrue(status.startswith("error:"))
        self.assertIsNone(pack["matched_count"])
        self.assertEqual({}, pack["relationship"])

    def test_person_needs_a_participant_match_and_topic_keeps_body_mentions(self) -> None:
        files = dict(a=SENT_TO_ANA, b=FROM_ANA, c=NAME_IN_BODY_ONLY)
        person = self.pack("Ana Silva", "person", **files)
        self.assertEqual({"1001", "1002"}, {item["email_id"] for item in person["evidence"]})
        topic = context_pack.build_context_pack(
            self.root / "email", "Ana Silva", limit=5, target_type="topic", own_addresses=OWN
        )
        self.assertIn("1003", {item["email_id"] for item in topic["evidence"]})

    def test_compound_topic_needs_most_words_and_ignores_quoted_history(self) -> None:
        pack = self.pack(
            "Northwind spring exhibit cover drawings",
            f=TOPIC_HIT, g=TOPIC_NOISE_ONE_WORD, h=TOPIC_ONLY_IN_QUOTE,
        )
        self.assertEqual(["1006"], [item["email_id"] for item in pack["evidence"]])

    def test_command_line_refuses_a_missing_folder(self) -> None:
        result = subprocess.run(
            [sys.executable, str(DOSSIER_DIR / "context_pack.py"), "Ana Silva", "--corpus", str(self.root / "none")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(2, result.returncode)
        self.assertIn("no email folder", result.stderr)


GBRAIN_OUTPUT = json.dumps([
    {"source_id": "vault", "score": 0.8601, "slug": "companies/northwind-lines",
     "chunk_text": "# Northwind Lines\n\n> Studio that prints the exhibit catalogue."},
    {"source_id": "vault", "score": 0.4941, "slug": "people/ana-silva",
     "chunk_text": "# Ana Silva\n\nSales manager at Northwind Lines."},
])


class DossierTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.trace = self.root / "trace"
        self.gbrain = self.root / "gbrain"
        (self.root / "hits.txt").write_text(GBRAIN_OUTPUT, encoding="utf-8")
        self.gbrain.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            f"with Path({str(self.trace)!r}).open('a') as trace: trace.write(' '.join(sys.argv[1:]) + '\\n')\n"
            "source = sys.argv[sys.argv.index('--source-id') + 1]\n"
            "if source == 'broken': print('unknown source', file=sys.stderr); sys.exit(2)\n"
            f"output = Path({str(self.root / 'hits.txt')!r}).read_text()\n"
            "print(output.replace('\"source_id\": \"vault\"', '\"source_id\": ' + json.dumps(source)))\n",
            encoding="utf-8",
        )
        self.gbrain.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parses_multiline_hits(self) -> None:
        hits = dossier_mod.parse_gbrain_query_output(GBRAIN_OUTPUT, source_id="vault")
        self.assertEqual(2, len(hits))
        self.assertEqual("vault", hits[0]["source_id"])
        self.assertEqual(0.8601, hits[0]["score"])
        self.assertEqual("companies/northwind-lines", hits[0]["page"])
        self.assertIn("prints the exhibit catalogue", hits[0]["snippet"])
        self.assertEqual("people/ana-silva", hits[1]["page"])

    def test_build_and_render_cite_email_ids_and_source_pages(self) -> None:
        dossier = dossier_mod.build_dossier(
            "Ana Silva",
            "person",
            {
                "relationship": {
                    "direction_counts": {"inbound": 1, "outbound": 1},
                    "date_range": {"first": "2026-10-21", "last": "2026-10-22"},
                },
                "writing_examples": [{"email_id": "1001", "from": "Ana Silva",
                                      "opener": "Hi Ben,", "closer": "Best regards,"}],
                "evidence": [{"email_id": "1001", "date": "2026-10-21", "direction": "inbound",
                              "subject": "Spring exhibit", "signal": "The exhibit opens with twelve sketches."}],
            },
            {"vault": dossier_mod.parse_gbrain_query_output(GBRAIN_OUTPUT, "vault")},
        )

        self.assertEqual("dossier", dossier["kind"])
        self.assertEqual("none", dossier["boundaries"]["page_writes"])
        self.assertEqual(2, dossier["schema_v"])
        self.assertNotIn("open_loops", dossier)
        self.assertNotIn("voice_markers", dossier)
        markdown = dossier_mod.render_dossier_markdown(dossier)
        self.assertIn("# Dossier: Ana Silva", markdown)
        self.assertIn("email:1001", markdown)
        self.assertIn("[vault:companies/northwind-lines]", markdown)
        self.assertIn("email:1001 Ana Silva: Hi Ben,", markdown)
        self.assertIn("no page changed", markdown)

    def test_invalid_index_output_is_not_reported_as_empty_success(self) -> None:
        for output in ('{"unexpected": true}', 'not json', '[{"source_id": "another"}]'):
            with self.subTest(output=output):
                (self.root / "hits.txt").write_text(output, encoding="utf-8")
                hits, status = dossier_mod.query_source(str(self.gbrain), "Ana Silva", "vault", 3)
                self.assertEqual([], hits)
                self.assertTrue(status.startswith("error: invalid index output:"))
        (self.root / "hits.txt").write_text('[]', encoding="utf-8")
        self.assertEqual(([], "ok: 0 hit(s)"),
                         dossier_mod.query_source(str(self.gbrain), "Ana Silva", "vault", 3))

    def test_rejects_other_target_types(self) -> None:
        with self.assertRaises(ValueError):
            dossier_mod.build_dossier("Contoso Foods", "topic", {}, {})

    def test_live_dossier_queries_each_source_read_only_and_reports_status(self) -> None:
        corpus = write_corpus(self.root, a=SENT_TO_ANA, b=FROM_ANA)
        before = sorted((p.name, p.stat().st_mtime_ns) for p in self.root.rglob("*"))

        dossier = dossier_mod.build_live_dossier(
            "Ana Silva", "person", corpus, str(self.gbrain), ["vault", "broken"], limit=3
        )

        self.assertEqual(
            ["query Ana Silva --source-id vault --limit 3 --detail low --json",
             "query Ana Silva --source-id broken --limit 3 --detail low --json"],
            self.trace.read_text().splitlines(),
        )
        self.assertEqual("ok: 2 matched, 2 included", dossier["source_status"]["email folder"])
        self.assertEqual("ok: 2 hit(s)", dossier["source_status"]["vault"])
        self.assertTrue(dossier["source_status"]["broken"].startswith("error: unknown source"))
        self.assertEqual([], dossier["source_hits"]["broken"])
        self.assertEqual({"1001", "1002"}, {item["email_id"] for item in dossier["email_evidence"]})
        after = sorted((p.name, p.stat().st_mtime_ns) for p in self.root.rglob("*") if p.name != "trace")
        self.assertEqual([item for item in before], after)

    def test_missing_email_folder_shows_as_an_error_not_an_empty_history(self) -> None:
        dossier = dossier_mod.build_live_dossier(
            "Ana Silva", "person", self.root / "none", str(self.gbrain), ["vault"], limit=3
        )
        self.assertTrue(dossier["source_status"]["email folder"].startswith("error: no email folder"))
        self.assertIn("email folder: error", dossier_mod.render_dossier_markdown(dossier))
        self.assertFalse(dossier_mod.everything_failed(dossier))

    def test_command_line_prints_json_and_exits_1_when_nothing_could_be_read(self) -> None:
        corpus = write_corpus(self.root, b=FROM_ANA)
        env = {**os.environ, "GBRAIN_BIN": str(self.gbrain), "BRAIN_DOSSIER_SOURCES": "vault,email"}
        script = str(DOSSIER_DIR / "dossier.py")

        ok = subprocess.run(
            [sys.executable, script, "company", "Northwind Lines", "--corpus", str(corpus), "--format", "json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(0, ok.returncode, ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertEqual(["vault", "email"], list(payload["source_hits"]))
        self.assertTrue(all(status.startswith("ok:") for status in payload["source_status"].values()))
        self.assertEqual(["1001"], [item["email_id"] for item in payload["email_evidence"]])

        failed = subprocess.run(
            [sys.executable, script, "person", "Ana Silva", "--corpus", str(self.root / "none"), "--source", "broken"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(1, failed.returncode)
        self.assertIn("# Dossier: Ana Silva", failed.stdout)


if __name__ == "__main__":
    unittest.main()
