"""Leave out mail nobody will read, by subject, and log each skip to a ledger.

The filter only skips; it never changes a message. Any error keeps the message.
The ledger has one JSON line per skipped message, so a caller can count
a skipped message as accounted for, and a message already in it is skipped
again without a second line.
"""

from __future__ import annotations

import datetime
import json
import re

import email_settings


def compile_patterns(specs: list[dict]) -> list[tuple[str, re.Pattern]]:
    return [(spec["name"], re.compile(spec["subject"], re.IGNORECASE)) for spec in specs]


DEFAULT_PATTERNS = compile_patterns(email_settings.DEFAULTS["noise_patterns"])


def classify(subject, patterns=None):
    """Return the name of the first pattern the subject matches, else None."""
    if not subject:
        return None
    for name, rx in DEFAULT_PATTERNS if patterns is None else patterns:
        if rx.search(subject.strip()):
            return name
    return None


class NoiseFilter:
    def __init__(self, ledger_path, patterns=None):
        self.ledger_path = ledger_path
        self.patterns = DEFAULT_PATTERNS if patterns is None else patterns
        self.ledger_ids = set()
        self.skipped_new = 0
        self.skipped_known = 0
        try:
            with open(ledger_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self.ledger_ids.add(str(json.loads(line)["email_id"]))
                    except (ValueError, KeyError):
                        continue
        except FileNotFoundError:
            pass

    def check(self, email):
        """Return a pattern name if this email should be skipped, else None.

        Fail-open: any unexpected error returns None, so the email is kept.
        """
        try:
            eid = str(email.get("id", ""))
            if eid and eid in self.ledger_ids:
                self.skipped_known += 1
                return "already-skipped"
            pattern = classify(email.get("subject", ""), self.patterns)
            if not pattern:
                return None
            row = {
                "email_id": eid,
                "date": email.get("date_iso", ""),
                "date_raw": email.get("date", ""),
                "from": email.get("from", ""),
                "subject": email.get("subject", ""),
                "pattern": pattern,
                "skipped_at": datetime.datetime.now(
                    datetime.timezone.utc).isoformat(timespec="seconds"),
            }
            with open(self.ledger_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if eid:
                self.ledger_ids.add(eid)
            self.skipped_new += 1
            return pattern
        except Exception:
            return None

    def summary(self):
        return (f"Skipped (noise): {self.skipped_new} new"
                f" + {self.skipped_known} previously ledgered")
