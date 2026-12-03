#!/usr/bin/env python3
"""Email context pack: what the email source says about one person or topic.

Reads the captured email files (Markdown with frontmatter), picks the messages
about the target, and summarises them: direction counts, date range, literal
writing examples, and one evidence line per email with its id. It
reads files only: no index, no model, no writes.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from email.utils import getaddresses
from pathlib import Path
from typing import Iterable

ADDRESS = r"""(?:[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+|"(?:[^"\\]|\\.)*")@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"""
RECIPIENT = re.compile(
    r"""(?P<quoted>(?<![^\s,;:])(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*(?=<))|"""
    rf"(?P<angle><{ADDRESS}>)|(?P<bare>{ADDRESS})"
)
TARGET_TYPES = {"person", "topic"}
# The current reply ends where quoted history starts.
QUOTE_DIVIDERS = (
    "from:",
    "sent:",
    "date:",
    "发件人",
    "发送时间",
    "-----original message-----",
    "on ",
)


def default_corpus() -> Path:
    return Path(os.environ.get("BRAIN_EMAIL_CORPUS", "~/brain/sources/email")).expanduser()


def default_own_addresses() -> frozenset[str]:
    return parse_own_addresses(os.environ.get("BRAIN_OWN_ADDRESSES", ""))


def parse_own_addresses(value: str) -> frozenset[str]:
    """Comma list of addresses (`ana@example.com`) or whole domains (`@example.com`)."""
    return frozenset(item.strip().lower() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class EmailRecord:
    path: Path
    meta: dict[str, str]
    body: str

    @property
    def email_id(self) -> str:
        return str(self.meta.get("email_id", self.path.stem))

    @property
    def subject(self) -> str:
        return self.meta.get("subject", "")

    @property
    def from_name(self) -> str:
        return self.meta.get("from_name") or self.meta.get("from", "")

    @property
    def from_address(self) -> str:
        return self.meta.get("from_address", "").lower()

    @property
    def to(self) -> str:
        return self.meta.get("to", "")

    @property
    def cc(self) -> str:
        return self.meta.get("cc", "")

    @property
    def folder(self) -> str:
        return self.meta.get("folder", "")

    @property
    def date(self) -> str:
        return self.meta.get("date", "")

    def direction(self, own: frozenset[str] = frozenset()) -> str:
        if self.folder == "sent" or _is_own(self.from_address, own):
            return "outbound"
        return "inbound"


def _is_own(address: str, own: frozenset[str]) -> bool:
    if not address:
        return False
    if address in own:
        return True
    domain = address.rpartition("@")[2]
    return bool(domain) and f"@{domain}" in own


def parse_corpus_markdown(path: Path, text: str | None = None) -> EmailRecord:
    if text is None:
        text = path.read_text(encoding="utf-8", errors="ignore")
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            _, frontmatter, body = parts
            meta = _parse_frontmatter(frontmatter)
    return EmailRecord(path=path, meta=meta, body=body.strip())


def _parse_frontmatter(frontmatter: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    for raw in frontmatter.splitlines():
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        meta[key] = value
    return meta


def build_context_pack(
    corpus_dir: Path,
    query: str,
    limit: int = 10,
    target_type: str = "topic",
    own_addresses: frozenset[str] | None = None,
) -> dict:
    if target_type not in TARGET_TYPES:
        raise ValueError(f"target_type must be one of {sorted(TARGET_TYPES)}")
    own = default_own_addresses() if own_addresses is None else own_addresses
    records = []
    unreadable = []
    paths = []
    for directory, _, names in os.walk(corpus_dir, onerror=unreadable.append):
        paths.extend(Path(directory) / name for name in names if name.endswith(".md"))
    files_read = 0
    for path in sorted(paths):
        try:
            record = parse_corpus_markdown(path)
        except OSError as exc:
            unreadable.append(exc)
            continue
        files_read += 1
        score = _score_record(record, query, target_type=target_type)
        if score > 0:
            records.append((score, record))

    records.sort(key=lambda item: (_date_key(item[1].date), item[0], _email_id_int(item[1].email_id)), reverse=True)
    selected = [record for _, record in records[:limit]]
    unavailable = bool(unreadable) and files_read == 0

    return {
        "schema_v": 2,
        "kind": "email-context-pack",
        "query": query,
        "target_type": target_type,
        "generated_at": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat(),
        "corpus_dir": str(corpus_dir),
        "matched_count": None if unavailable else len(records),
        "included_count": len(selected),
        "read_status": {"files_read": files_read, "unreadable_paths": len(unreadable)},
        "relationship": {} if unavailable else _relationship_summary(selected, own),
        "writing_examples": _writing_examples(selected, query) if target_type == "person" else [],
        "evidence": [_evidence_item(record, corpus_dir, own) for record in selected],
    }


def _score_record(record: EmailRecord, query: str, target_type: str = "topic") -> int:
    tokens = _query_tokens(query)
    if not tokens:
        return 0
    participants = [_sender(record), *_recipients(record.to), *_recipients(record.cc)]
    if target_type == "person" and not any(_person_matches(p, query) for p in participants):
        return 0
    structured = " ".join(
        [record.from_name, record.from_address, record.to, record.cc, record.subject]
    ).lower()
    current_body = "\n".join(_top_reply_lines(record)).lower()
    search_text = f"{structured}\n{current_body}"
    if target_type == "topic" and not _topic_matches(search_text, tokens):
        return 0
    body = record.body.lower()
    score = 0
    for token in tokens:
        if _contains_token(structured, token):
            score += 20
        if _contains_token(body, token):
            score += 2
    if query.lower() in structured:
        score += 15
    if query.lower() in body:
        score += 3
    if target_type == "topic" and _contains_phrase(search_text, tokens):
        score += 30
    return score


def _recipients(field: str) -> list[tuple[str, str]]:
    participants = []
    start = 0
    for match in RECIPIENT.finditer(field):
        if match.group("quoted"):
            continue
        name = field[start:match.start()].strip(" ,;:\"'\t")
        address = match.group("angle")
        participants.append((name, address[1:-1] if address else match.group("bare")))
        start = match.end()
    return participants


def _sender(record: EmailRecord) -> tuple[str, str]:
    if not record.from_address:
        parsed = getaddresses([record.meta.get("from", "")])
        if parsed and "@" in parsed[-1][1]:
            return parsed[-1]
    return record.from_name, record.from_address


def _person_matches(participant: tuple[str, str], query: str) -> bool:
    tokens = _query_tokens(query)
    if "@" in query:
        parsed = getaddresses([query])
        if len(parsed) == 1 and "@" in parsed[0][1]:
            tokens = [*_query_tokens(parsed[0][0]), parsed[0][1].lower()]
    name, address = (part.lower() for part in participant)
    text = f"{name} {address}"
    return bool(tokens) and all(
        token == address if "@" in token else
        re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None
        for token in tokens
    )


def _query_tokens(query: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9@._-]+", query.lower()) if len(t) > 1]


def _contains_token(text: str, token: str) -> bool:
    if "@" in token or "." in token or "_" in token or "-" in token:
        return token in text
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None


def _topic_matches(text: str, tokens: list[str]) -> bool:
    unique_tokens = list(dict.fromkeys(tokens))
    if len(unique_tokens) == 1:
        return _contains_token(text, unique_tokens[0])
    matched = sum(1 for token in unique_tokens if _contains_token(text, token))
    if len(unique_tokens) <= 3:
        required = 2
    else:
        required = (len(unique_tokens) * 3 + 3) // 4
    return matched >= required


def _contains_phrase(text: str, tokens: list[str]) -> bool:
    if not tokens:
        return False
    pattern = r"(?<![a-z0-9])" + r"[^a-z0-9]+".join(re.escape(token) for token in tokens) + r"(?![a-z0-9])"
    return re.search(pattern, text) is not None


def _date_key(value: str) -> int:
    try:
        return int(dt.date.fromisoformat(value[:10]).strftime("%Y%m%d"))
    except ValueError:
        return 0


def _email_id_int(value: str) -> int:
    return int(re.sub(r"\D", "", value)[:18] or "0")


def _relationship_summary(records: list[EmailRecord], own: frozenset[str]) -> dict:
    dates = sorted(r.date for r in records if r.date)
    direction_counts = Counter(r.direction(own) for r in records)
    folder_counts = Counter(r.folder or "unknown" for r in records)
    return {
        "date_range": {"first": dates[0] if dates else "", "last": dates[-1] if dates else ""},
        "direction_counts": {
            "inbound": direction_counts.get("inbound", 0),
            "outbound": direction_counts.get("outbound", 0),
        },
        "folder_counts": dict(folder_counts),
        "top_subjects": _counter_items(r.subject for r in records if r.subject),
        "top_counterparties": _counter_items(_counterparty_label(r, own) for r in records),
    }


def _writing_examples(records: list[EmailRecord], query: str) -> list[dict]:
    examples = []
    for record in records:
        if not _person_matches(_sender(record), query):
            continue
        lines = _top_reply_lines(record)
        opener = _opener(lines)
        closer = _closer(lines)
        if opener or closer:
            examples.append({"email_id": record.email_id, "from": record.from_name or record.from_address,
                             "opener": opener, "closer": closer})
    return examples


def _top_reply_lines(record: EmailRecord) -> list[str]:
    lines = []
    for raw in record.body.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            continue
        lower = line.lower()
        if any(lower.startswith(prefix) for prefix in QUOTE_DIVIDERS):
            break
        lines.append(line)
    return lines


def _opener(lines: list[str]) -> str:
    if not lines:
        return ""
    first = lines[0]
    if len(first) <= 80 and re.match(r"^(dear|hi|hello|good day|hola)\b", first, re.I):
        return first
    return ""


def _closer(lines: list[str]) -> str:
    for line in reversed(lines):
        if len(line) > 80:
            continue
        if re.match(r"^(best regards|regards|rgds|thanks|thank you|saludos|brgds),?$", line, re.I):
            return line
    return ""


def _evidence_item(record: EmailRecord, corpus_dir: Path, own: frozenset[str]) -> dict:
    lines = _top_reply_lines(record)
    try:
        path = str(record.path.relative_to(corpus_dir))
    except ValueError:
        path = str(record.path)
    return {
        "email_id": record.email_id,
        "date": record.date,
        "direction": record.direction(own),
        "folder": record.folder,
        "from": record.from_name or record.from_address,
        "to": record.to,
        "cc": record.cc,
        "subject": record.subject,
        "signal": _compact(" ".join(lines), 220),
        "path": path,
    }


def _counterparty_label(record: EmailRecord, own: frozenset[str]) -> str:
    if record.direction(own) == "outbound":
        return record.to or record.cc or "unknown"
    return record.from_name or record.from_address or "unknown"


def _counter_items(values: Iterable[str], limit: int = 8) -> list[dict]:
    return _counter_objects(Counter(v for v in values if v), limit=limit)


def _counter_objects(counter: Counter, limit: int = 8) -> list[dict]:
    return [{"text": key, "count": count} for key, count in counter.most_common(limit)]


def _compact(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def source_status(pack: dict) -> str:
    reads = pack["read_status"]
    unreadable = reads["unreadable_paths"]
    if unreadable and not reads["files_read"]:
        return f"error: {unreadable} unreadable path(s); no email files read"
    counts = f"{pack['matched_count']} matched, {pack['included_count']} included"
    if unreadable:
        return f"partial: {counts} in readable files; {unreadable} unreadable path(s)"
    return f"ok: {counts}"


def render_markdown(pack: dict) -> str:
    relationship = pack["relationship"]
    lines = [
        f"# Email context pack: {pack['query']}",
        "",
        f"- Format version: {pack['schema_v']}",
        f"- Corpus: `{pack['corpus_dir']}`",
        f"- Source status: {source_status(pack)}",
    ]
    if relationship:
        dates, counts = relationship["date_range"], relationship["direction_counts"]
        lines.extend([f"- Date range: {dates['first']} to {dates['last']}", "",
                      "## Selected email relationship",
                      f"- Inbound: {counts['inbound']}", f"- Outbound: {counts['outbound']}"])
    lines.extend(["", "## Writing examples"])
    for example in pack["writing_examples"]:
        for field in ("opener", "closer"):
            if example[field]:
                lines.append(f"- email:{example['email_id']} {example['from']}: {example[field]}")
    lines.extend(["", "## Evidence"])
    for item in pack["evidence"]:
        lines.append(
            f"- {item['date']} {item['direction']} `email:{item['email_id']}`: {item['subject']} - {item['signal']}"
        )
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build an email context pack for a person or topic.")
    parser.add_argument("query", help="Person, company, address, or topic.")
    parser.add_argument("--corpus", type=Path, default=None, help="Email source folder (BRAIN_EMAIL_CORPUS).")
    parser.add_argument("--limit", type=int, default=10, help="Most evidence emails to include.")
    parser.add_argument("--target-type", choices=sorted(TARGET_TYPES), default="topic")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args(argv)

    corpus = args.corpus or default_corpus()
    if not corpus.is_dir():
        parser.exit(2, f"context_pack: no email folder at {corpus}\n")
    pack = build_context_pack(corpus, args.query, limit=args.limit, target_type=args.target_type)
    if args.format == "json":
        print(json.dumps(pack, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(pack), end="")
    return 1 if source_status(pack).startswith("error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
