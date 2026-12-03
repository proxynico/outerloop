"""This repository is shared: it names nothing from the setup it was drawn from,
and its links resolve inside it."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Setup-shaped identifiers: local paths, private workspace links, addresses, long IDs.
PRIVATE_PATTERNS = re.compile(
    r"/(?:users|volumes|root|home)/|(?:[\w-]+\.)?notion\.(?:so|com)/|\.ts\.net"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}\b|\b\d{17,20}\b|\+\d{1,3}[ -]?\d{3,4}[ -]?\d{4}\b",
    re.IGNORECASE,
)
# Email addresses, except the reserved example domains the fixtures use.
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
EXAMPLE_DOMAINS = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|example|invalid|test)$", re.IGNORECASE)

MARKDOWN_LINK = re.compile(r"\]\(([^)\s]+)\)")


def shared_files():
    # Source archives omit the private repository's maintenance files.
    attributes = ROOT / ".gitattributes"
    excluded = set()
    if attributes.exists():
        excluded = {line.removesuffix(" export-ignore") for line in attributes.read_text().splitlines()
                    if line.endswith(" export-ignore")}
    for folder, directories, names in os.walk(ROOT):
        directories[:] = [d for d in directories if d not in {".git", ".venv", "__pycache__"}]
        for name in names:
            path = Path(folder) / name
            if name != ".git" and path.relative_to(ROOT).as_posix() not in excluded:
                yield path


class ShareableTests(unittest.TestCase):
    def test_release_files_omit_private_addresses(self):
        found: list[str] = []
        for path in shared_files():
            rel = path.relative_to(ROOT)
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                found.append(f"{rel}: not UTF-8 text, so it cannot be checked")
                continue
            for number, line in enumerate(text.splitlines(), 1):
                for match in PRIVATE_PATTERNS.finditer(line):
                    found.append(f"{rel}:{number}: {match.group(0)}")
                for match in EMAIL.finditer(line):
                    if not EXAMPLE_DOMAINS.search(match.group(1)):
                        found.append(f"{rel}:{number}: {match.group(0)}")
        self.assertEqual(found, [], "this repository must stay shareable:\n" + "\n".join(found))

    def test_markdown_links_resolve_inside_the_repository(self):
        root = ROOT.resolve()
        for path in shared_files():
            if path.suffix != ".md":
                continue
            for ref in MARKDOWN_LINK.findall(path.read_text(encoding="utf-8")):
                clean = ref.split("#", 1)[0]
                if not clean or clean.startswith(("http://", "https://", "mailto:")):
                    continue
                target = (path.parent / clean).resolve()
                with self.subTest(path=str(path.relative_to(ROOT)), ref=ref):
                    self.assertTrue(target.exists(), f"{ref} does not exist")
                    self.assertTrue(target.is_relative_to(root), f"{ref} leaves the repository")


if __name__ == "__main__":
    unittest.main()
