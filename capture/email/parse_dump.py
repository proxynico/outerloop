#!/usr/bin/env python3
"""Read a mail app's text dump into a list of messages, merged by message key.

A dump is one or more `.txt` files, each holding messages in this shape:

    ===MSG_START===
    ID: 812
    Folder: inbox
    Subject: Spring exhibit
    From: Dana Reyes <dana.reyes@northwind-lines.example>
    To: ops@contoso-foods.example
    Cc:
    Date: Wednesday, October 21, 2026 at 9:12:00 AM
    Read: true
    Attachments: drawings.xlsx|20480|application/vnd.ms-excel;;;map.png|512|image/png
    Body:
    The body, to the end marker.
    ===MSG_END===

`Folder:` is optional; without it the folder is taken from the file name when it
contains inbox, sent or archive. Each attachment is name|size|type, with an
optional fourth field for its position in the message.

Run it alone to write the messages as JSON, or let convert.py read the dump
directly with --dump.
"""

from __future__ import annotations

import argparse
import email.utils
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

FOLDERS = ("inbox", "sent", "archive")


def parse_date(date_str: str) -> tuple[int | None, str | None]:
    """Return (year, YYYY-MM-DD) for a date as a mail app writes it, or (None, None).

    Accepts ISO 8601, RFC 2822 ("Wed, 21 Oct 2026 09:12:00 +0800") and the long
    form desktop apps print ("Wednesday, October 21, 2026 at 9:12:00 AM"). A date
    with a UTC offset is filed by this machine's local day; one without is taken
    as already local.
    """
    text = (date_str or "").strip()
    if not text:
        return None, None

    moment = None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    if moment is None and re.search(r"\d{1,2}:\d{2}", text) and re.search(r"[+-]\d{4}|GMT|UTC", text):
        try:
            moment = email.utils.parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            moment = None
    if moment is not None:
        if moment.tzinfo is not None:
            moment = moment.astimezone()
        return moment.year, moment.strftime("%Y-%m-%d")

    for pattern, date_format in (
        (r"([A-Za-z]+,\s+[A-Za-z]+\s+\d+,\s+\d{4})", "%A, %B %d, %Y"),
        (r"([A-Za-z]+\s+\d+,\s+\d{4})", "%B %d, %Y"),
        (r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})", "%d %b %Y"),
    ):
        match = re.search(pattern, text)
        if not match:
            continue
        try:
            day = datetime.strptime(match.group(1), date_format)
        except ValueError:
            continue
        return day.year, day.strftime("%Y-%m-%d")
    return None, None


def norm_subject(subject: str) -> str:
    text = (subject or "").strip()
    while True:
        stripped = re.sub(r"^(re|fw|fwd|回复|转发):\s*", "", text, flags=re.I)
        if stripped == text:
            return stripped.lower().strip()
        text = stripped


def thread_key(message: dict) -> str:
    subject = norm_subject(message.get("subject", ""))
    participants = "|".join(
        [message.get("from", ""), message.get("to", ""), message.get("cc", "")]
    ).lower()
    participants = re.sub(r"\s+", " ", participants).strip()
    return f"{subject}||{participants[:200]}"


def parse_attachments(attach_str: str) -> list[dict]:
    attachments = []
    for item in (attach_str or "").split(";;;"):
        item = item.strip()
        if not item:
            continue
        parts = item.split("|")
        attachment = {
            "filename": parts[0],
            "size": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0,
            "content_type": parts[2] if len(parts) > 2 else "",
            "position": int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0,
        }
        if attachment["filename"]:
            attachments.append(attachment)
    for idx, attachment in enumerate(attachments, start=1):
        if not attachment["position"]:
            attachment["position"] = idx
    return attachments


HEADERS = {
    "ID": "id", "Folder": "folder", "Subject": "subject", "From": "from", "To": "to",
    "Cc": "cc", "Date": "date", "Read": "is_read", "Priority": "priority",
    "Categories": "categories", "Attachments": "attachments",
}


def finish(message: dict) -> dict:
    """Fill the derived fields convert.py expects."""
    body = (message.get("body") or "").strip()
    message["body"] = body
    message.setdefault("body_preview", body[:500])
    if not message.get("date_iso"):
        message["year"], message["date_iso"] = parse_date(message.get("date", ""))
    message.setdefault("thread_key", thread_key(message))
    attachments = message.get("attachments") or []
    if isinstance(attachments, list):
        message["has_attachments"] = bool(attachments)
        message["attachment_count"] = len(attachments)
    return message


def parse_dump_file(filepath: Path) -> list[dict]:
    content = filepath.read_text(encoding="utf-8", errors="replace")
    lower_name = filepath.name.lower()
    folder = next((name for name in FOLDERS if name in lower_name), "unknown")

    messages = []
    for raw in content.split("===MSG_START===")[1:]:
        part = raw.split("===MSG_END===", 1)[0]
        if not part.strip():
            continue
        message = {"folder": folder, "source_file": filepath.name}
        body_lines: list[str] = []
        in_body = False
        for line in part.splitlines():
            if in_body:
                body_lines.append(line)
                continue
            if line.strip() == "Body:":
                in_body = True
                continue
            name, sep, value = line.partition(": ")
            if not sep and line.endswith(":"):
                name, value = line[:-1], ""
            key = HEADERS.get(name)
            if key is None:
                continue
            value = value.strip()
            if key == "is_read":
                message[key] = value.lower() in ("true", "yes", "1", "read")
            elif key == "attachments":
                message[key] = parse_attachments(value)
            elif key == "folder":
                message[key] = value.lower() or folder
            else:
                message[key] = value
        message["body"] = "\n".join(body_lines)
        if message.get("id"):
            messages.append(finish(message))
    return messages


def merge_message(existing: dict | None, message: dict, *, replace_equal=False) -> tuple[dict, bool]:
    """Keep the longer body and any attachments; replace_equal prefers the later copy on ties."""
    if existing is None:
        return message, True
    merged = dict(existing)
    changed = False
    body_length = len((message.get("body") or "").strip())
    existing_length = len((existing.get("body") or "").strip())
    if body_length > existing_length or (replace_equal and body_length == existing_length):
        if replace_equal:
            merged = dict(message)
        else:
            merged.update(message)
        changed = True
    if not merged.get("attachments"):
        donor = next((m for m in (message, existing) if m.get("attachments")), None)
        if donor is not None:
            merged["attachments"] = donor["attachments"]
            merged["has_attachments"] = True
            merged["attachment_count"] = len(donor["attachments"])
            changed = True
    return merged, changed


def merge_messages(messages: Iterable[dict], *, replace_equal=False) -> list[dict]:
    """Merge IDs in first-seen order; missing IDs keep their original input positions."""
    merged: list[dict] = []
    positions: dict[str, int] = {}
    for idx, message in enumerate(messages):
        if "id" not in message:
            merged.append(dict(message, id=str(idx)))
            continue
        key = str(message["id"])
        if key not in positions:
            positions[key] = len(merged)
            merged.append(message)
        else:
            position = positions[key]
            merged[position], _ = merge_message(merged[position], message, replace_equal=replace_equal)
    return merged


def collect_dump_files(dump_dirs: list[Path]) -> list[Path]:
    """Every .txt file in the folders; when two folders hold one name, the newer wins."""
    by_name: dict[str, Path] = {}
    for dump_dir in dump_dirs:
        if not dump_dir.is_dir():
            raise FileNotFoundError(f"dump folder not found: {dump_dir}")
        for path in dump_dir.glob("*.txt"):
            existing = by_name.get(path.name)
            if existing is None or path.stat().st_mtime > existing.stat().st_mtime:
                by_name[path.name] = path
    return [by_name[name] for name in sorted(by_name)]


def read_dumps(dump_dirs: list[Path]) -> list[dict]:
    """All messages in the dump folders, one per message key, newest first."""
    messages = merge_messages(
        message for path in collect_dump_files(dump_dirs) for message in parse_dump_file(path)
    )
    return sorted(
        messages,
        key=lambda m: (m.get("date_iso") or "", str(m.get("id") or "")),
        reverse=True,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read text mail dumps into one JSON list of messages")
    parser.add_argument("--dump", action="append", required=True, help="a folder of dump .txt files; repeatable")
    parser.add_argument("--output", required=True, help="the JSON file to write")
    args = parser.parse_args(argv)

    messages = read_dumps([Path(p).expanduser() for p in args.dump])
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.tmp")
    tmp.write_text(json.dumps(messages, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(output)

    years = Counter(m.get("year") for m in messages if m.get("year"))
    print(f"messages: {len(messages)}")
    print(f"with body: {sum(1 for m in messages if m.get('body'))}")
    print(f"with attachments: {sum(1 for m in messages if m.get('has_attachments'))}")
    print(f"by year: {dict(years.most_common())}")
    print(f"written: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
