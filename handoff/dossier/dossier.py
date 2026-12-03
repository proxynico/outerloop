#!/usr/bin/env python3
"""Dossier: a read-only brief on one person or company.

    dossier.py person "Ana Silva"
    dossier.py company "Northwind Lines" --source vault --source email --format json

Combines the email context pack (context_pack.py) with index hits from named
gbrain sources. Every evidence line cites an email id or a source:page. It writes
nothing, drafts nothing and calls no model; it prints to stdout.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context_pack  # noqa: E402

TARGET_TYPES = {"person", "company"}
QUERY_TIMEOUT_SECONDS = 45


def default_gbrain() -> str:
    return os.environ.get("GBRAIN_BIN", "gbrain")


def default_sources() -> list[str]:
    value = os.environ.get("BRAIN_DOSSIER_SOURCES", "vault,email")
    return [s.strip() for s in value.split(",") if s.strip()]


def parse_gbrain_query_output(output: str, source_id: str) -> list[dict]:
    rows = json.loads(output)
    if not isinstance(rows, list):
        raise ValueError("expected a JSON list of index hits")
    hits = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("source_id"), str)
                or not row["source_id"] or (source_id != "__all__" and row["source_id"] != source_id)):
            raise ValueError("index hit has a missing or unexpected source")
        page, snippet = row["slug"], row["chunk_text"]
        if not isinstance(page, str) or not page or not isinstance(snippet, str):
            raise ValueError("index hit needs a page and text")
        hits.append({"source_id": row["source_id"], "score": float(row["score"]),
                     "page": page, "snippet": snippet})
    return hits


def build_dossier(
    target: str,
    target_type: str,
    email_context: dict,
    source_hits: dict[str, list[dict]],
    source_status: dict[str, str] | None = None,
) -> dict:
    if target_type not in TARGET_TYPES:
        raise ValueError(f"target_type must be one of {sorted(TARGET_TYPES)}")
    relationship = email_context.get("relationship", {})
    return {
        "schema_v": 2,
        "kind": "dossier",
        "target": target,
        "target_type": target_type,
        "generated_at": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat(),
        "boundaries": {
            "page_writes": "none",
            "reply_generation": "none",
            "mailbox_drafts": "none",
            "model_calls": "none",
            "sources": "the email folder plus the named index sources only",
        },
        "relationship": relationship,
        "writing_examples": email_context.get("writing_examples", []),
        "email_evidence": email_context.get("evidence", []),
        "source_hits": source_hits,
        "source_status": source_status or {},
    }


def render_dossier_markdown(dossier: dict) -> str:
    lines = [
        f"# Dossier: {dossier['target']}",
        "",
        f"- Type: {dossier['target_type']}",
        f"- Format version: {dossier['schema_v']}",
        "- Boundary: read-only; no reply written, no page changed, no draft made.",
        f"- Generated: {dossier['generated_at']}",
        "",
        "## Selected email relationship",
    ]
    statuses = dossier.get("source_status", {})
    relationship = dossier.get("relationship", {})
    direction_counts = relationship.get("direction_counts", {})
    date_range = relationship.get("date_range", {})
    if direction_counts:
        lines.append(f"- Direction counts: {_format_counts(direction_counts)}")
    if date_range and (date_range.get("first") or date_range.get("last")):
        lines.append(f"- Date range: {date_range.get('first') or '?'} -> {date_range.get('last') or '?'}")
    if not direction_counts:
        lines.append("- No email relationship summary.")

    lines.extend(["", "## Email evidence"])
    evidence = dossier.get("email_evidence", [])
    if evidence:
        for item in evidence[:8]:
            lines.append(
                f"- email:{item.get('email_id', '?')} {item.get('date', '')} "
                f"{item.get('direction', '')} {item.get('subject', '')}: "
                f"{_compact(item.get('signal', ''), 220)}"
            )
    else:
        lines.append("- Email source unavailable." if statuses.get("email folder", "").startswith("error")
                     else "- No email evidence.")

    examples = dossier.get("writing_examples", [])
    if examples:
        lines.extend(["", "## Writing examples"])
        for example in examples:
            for field in ("opener", "closer"):
                if example[field]:
                    lines.append(f"- email:{example['email_id']} {example['from']}: {example[field]}")

    lines.extend(["", "## Index hits"])
    source_hits = dossier.get("source_hits", {})
    if source_hits:
        for source_id, hits in source_hits.items():
            lines.append(f"### {source_id}")
            if not hits:
                lines.append("- Source unavailable." if statuses.get(source_id, "").startswith("error")
                             else "- No hits.")
                continue
            for hit in hits[:5]:
                lines.append(
                    f"- [{hit.get('source_id', source_id)}:{hit.get('page', '?')}] score={hit.get('score', 0):.4f} "
                    f"{_compact(hit.get('snippet', ''), 260)}"
                )
    else:
        lines.append("- No index hits.")

    source_status = dossier.get("source_status", {})
    if source_status:
        lines.extend(["", "## Source status"])
        lines.extend(f"- {source_id}: {status}" for source_id, status in source_status.items())

    return "\n".join(lines).rstrip() + "\n"


def query_source(gbrain: str, target: str, source_id: str, limit: int) -> tuple[list[dict], str]:
    """One read-only `gbrain query` against one source. Returns (hits, status)."""
    argv = [gbrain, "query", target, "--source-id", source_id, "--limit", str(limit), "--detail", "low", "--json"]
    try:
        result = subprocess.run(
            argv, check=False, capture_output=True, text=True, timeout=QUERY_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"error: {exc}"
    if result.returncode != 0:
        return [], f"error: {_compact(result.stderr or result.stdout, 300)}"
    try:
        hits = parse_gbrain_query_output(result.stdout, source_id=source_id)
    except (ValueError, KeyError, TypeError) as exc:
        return [], f"error: invalid index output: {exc}"
    return hits, f"ok: {len(hits)} hit(s)"


def email_context(target: str, target_type: str, corpus: Path, limit: int) -> tuple[dict, str]:
    if not corpus.is_dir():
        return {"relationship": {}, "writing_examples": [], "evidence": []}, f"error: no email folder at {corpus}"
    pack = context_pack.build_context_pack(
        corpus, target, limit=limit, target_type="person" if target_type == "person" else "topic"
    )
    return pack, context_pack.source_status(pack)


def build_live_dossier(
    target: str,
    target_type: str,
    corpus: Path,
    gbrain: str,
    sources: list[str],
    limit: int,
) -> dict:
    context, email_status = email_context(target, target_type, corpus, limit)
    source_status = {"email folder": email_status}
    source_hits: dict[str, list[dict]] = {}
    for source_id in sources:
        source_hits[source_id], source_status[source_id] = query_source(gbrain, target, source_id, limit)
    return build_dossier(target, target_type, context, source_hits, source_status)


def everything_failed(dossier: dict) -> bool:
    statuses = dossier.get("source_status", {}).values()
    return bool(statuses) and all(status.startswith("error") for status in statuses)


def _format_counts(counts: dict) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def _compact(value: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a read-only brief on one person or company.")
    parser.add_argument("target_type", choices=sorted(TARGET_TYPES))
    parser.add_argument("target", help="Person or company name, or an email address.")
    parser.add_argument("--corpus", type=Path, default=None, help="Email source folder (BRAIN_EMAIL_CORPUS).")
    parser.add_argument("--gbrain", default=None, help="gbrain command (GBRAIN_BIN).")
    parser.add_argument(
        "--source", action="append", dest="sources", default=None,
        help="Index source to query; repeat for more (BRAIN_DOSSIER_SOURCES).",
    )
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    dossier = build_live_dossier(
        target=args.target,
        target_type=args.target_type,
        corpus=args.corpus or context_pack.default_corpus(),
        gbrain=args.gbrain or default_gbrain(),
        sources=args.sources or default_sources(),
        limit=args.limit,
    )
    if args.format == "json":
        print(json.dumps(dossier, ensure_ascii=False, indent=2))
    else:
        print(render_dossier_markdown(dossier), end="")
    # Nothing could be read: say so with the exit code, not just an empty brief.
    return 1 if everything_failed(dossier) else 0


if __name__ == "__main__":
    raise SystemExit(main())
