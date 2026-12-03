#!/usr/bin/env python3
"""Write one Markdown file per email message for the index.

Input is a mail dump (--dump, the text format parse_dump.py reads) or a JSON list
of messages (--json). Output is one file per message under
<out_dir>/<year>/<month>/<date>_<message key>_<subject>.md, plus a small SQLite
state database that remembers what was written, so each run only adds and
refreshes.

How repeat imports work:
- A mail app can give a message a new key when it is filed to another folder.
  A new key whose sender, subject and received time match a stored message with
  a body is a copy and is skipped.
- A stored body is never replaced by a shorter one.
- A file is rewritten only when its text changes, and written to a temporary
  path first, so a failed run never leaves an empty file.
- Noise is filtered only for messages not stored yet, and every skip is logged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import company_links
import email_settings
import noise_filter
import parse_dump


def sanitize_filename(text, max_len=80):
    text = re.sub(r'[<>:"/\\|?*\[\]()\x00-\x1f]', '', text)
    text = re.sub(r'\s+', '_', text.strip())
    text = text[:max_len]
    return text or 'untitled'


def parse_email_address(raw):
    if not raw:
        return '', ''
    # The sending address is the last <...>: a display name can itself contain "<someone@else>".
    m = re.match(r'^(.*)<([^<>]+)>\s*$', raw.strip())
    if m:
        return m.group(2).strip(), m.group(1).strip().strip('"')
    if '@' in raw:
        return raw.strip(), ''
    return '', raw.strip()


def first_body_excerpt(body, max_len=220):
    if not body:
        return ''
    lines = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith(('from:', 'sent:', 'subject:', 'de:', 'enviada:', '发件人：', '发送时间')):
            continue
        lines.append(line)
        if len(' '.join(lines)) >= max_len:
            break
    excerpt = re.sub(r'\s+', ' ', ' '.join(lines).strip())
    if len(excerpt) > max_len:
        excerpt = excerpt[: max_len - 3].rstrip() + '...'
    return excerpt


def summarize_attachment_context(email):
    subject = (email.get('subject') or '(no subject)').strip()
    sender = (email.get('from_name') or email.get('from') or '').strip()
    date_iso = (email.get('date_iso') or '').strip()
    excerpt = first_body_excerpt(email.get('body', ''))
    parts = [f'Attached to "{subject}"']
    if sender:
        parts.append(f'from {sender}')
    if date_iso:
        parts.append(f'on {date_iso}')
    summary = ' '.join(parts) + '.'
    if excerpt:
        summary += f' Body context: {excerpt}'
    return summary


def _q(value):
    return str(value).replace('"', "'")


def email_to_markdown(email, max_body_chars=10000):
    lines = ['---']
    subject = email.get('subject') or '(no subject)'
    lines.append(f'subject: "{_q(subject)}"')

    from_raw = email.get('from', '')
    from_addr, from_name = parse_email_address(from_raw)
    lines.append(f'from: "{_q(from_raw)}"')
    if from_addr:
        lines.append(f'from_address: "{from_addr}"')
    if from_name:
        lines.append(f'from_name: "{_q(from_name)}"')
    for field in ('to', 'cc'):
        if email.get(field):
            lines.append(f'{field}: "{_q(email[field])}"')

    if email.get('date_iso'):
        lines.append(f'date: {email["date_iso"]}')
    if email.get('date'):
        lines.append(f'date_raw: "{_q(email["date"])}"')
    lines.append(f'folder: {email.get("folder") or "unknown"}')

    is_read = email.get('is_read', '')
    if isinstance(is_read, bool):
        lines.append(f'read: {str(is_read).lower()}')
    elif is_read:
        lines.append(f'read: {str(str(is_read).lower() == "read").lower()}')

    priority = email.get('priority', '')
    if priority and isinstance(priority, str) and 'normal' not in priority.lower():
        lines.append(f'priority: "{_q(priority)}"')
    categories = email.get('categories', '')
    if categories and isinstance(categories, str):
        lines.append(f'categories: "{_q(categories)}"')

    attachments = email.get('attachments', '')
    has_att = email.get('has_attachments', '')
    if has_att is True or (isinstance(has_att, str) and has_att.lower() == 'true'):
        lines.append('has_attachments: true')
    if isinstance(attachments, list) and attachments:
        lines.append(f'attachment_count: {len(attachments)}')
        named = [a for a in attachments if isinstance(a, dict) and a.get('filename')]
        if named:
            lines.append('attachment_titles: "' + ' | '.join(_q(a['filename']) for a in named) + '"')
            # One line naming each attachment without its file, for readers that list attachments.
            manifest = [{
                'position': int(a.get('position') or idx),
                'name': a['filename'],
                'size': int(a.get('size') or 0),
                'content_type': a.get('content_type') or '',
            } for idx, a in enumerate(named, start=1)]
            lines.append('attachments_manifest: ' + json.dumps(manifest, ensure_ascii=False))
    elif str(email.get('attachment_count', '')).isdigit() and int(email['attachment_count']) > 0:
        lines.append(f'attachment_count: {email["attachment_count"]}')

    lines.append(f'email_id: {email.get("id", "")}')
    if email.get('thread_key'):
        lines.append(f'thread_key: "{_q(email["thread_key"])}"')
    lines += ['---', '', f'# {subject}', '']

    body = (email.get('body') or '').strip()
    if body:
        if len(body) > max_body_chars:
            body = body[:max_body_chars] + '\n\n[... truncated ...]'
        lines.append(body)
    elif email.get('body_preview'):
        lines.append(f'*Preview: {email["body_preview"]}*')
    else:
        lines.append('*(no body content)*')
    lines.append('')

    if isinstance(attachments, list) and attachments:
        lines.append('## Attachments')
        context = summarize_attachment_context(email)
        for a in attachments:
            if isinstance(a, dict):
                size = a.get('size', '')
                ctype = a.get('content_type', '')
                size_str = f' ({size:,} bytes)' if isinstance(size, int) and size else ''
                type_str = f' [{ctype}]' if ctype else ''
                lines.append(f'- {a.get("filename", "unknown")}{size_str}{type_str}')
                lines.append(f'  Context: {context}')
            else:
                lines.append(f'- {a}')
        lines.append('')
    elif isinstance(attachments, str) and attachments.strip():
        lines.append('## Attachments')
        lines += [f'- {a.strip()}' for a in attachments.split('\n') if a.strip()]
        lines.append('')

    return '\n'.join(lines)


def relative_path(email, idx):
    """<year>/<month>/<date>_<message key>_<subject>.md, or unknown/ without a date."""
    date_iso = email.get('date_iso') or ''
    raw_id = str(email.get('id', idx))
    eid = sanitize_filename(raw_id, max_len=40)
    if eid != raw_id:
        # Sanitizing or cutting can make two keys equal; the full key's hash keeps them apart.
        eid = f"{eid}-{hashlib.sha256(raw_id.encode('utf-8')).hexdigest()[:8]}"
    subject = sanitize_filename(email.get('subject') or 'untitled', max_len=60)
    name = f'{date_iso or "unknown"}_{eid}_{subject}.md'
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', date_iso):
        return f'{date_iso[:4]}/{date_iso[5:7]}/{name}'
    return f'unknown/{name}'


def init_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute('''CREATE TABLE IF NOT EXISTS emails (
        id INTEGER PRIMARY KEY,
        email_id TEXT UNIQUE,
        subject TEXT,
        from_raw TEXT,
        from_address TEXT,
        to_field TEXT,
        cc TEXT,
        date_iso TEXT,
        date_raw TEXT,
        folder TEXT,
        has_attachments INTEGER,
        attachment_count INTEGER,
        thread_key TEXT,
        body TEXT,
        md_path TEXT
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_date ON emails(date_iso)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_from ON emails(from_address)')
    conn.commit()
    return conn


def load_existing_records(conn):
    """Map each stored message key to its file path and stored body length."""
    rows = conn.execute(
        'SELECT email_id, md_path, length(body) FROM emails WHERE email_id IS NOT NULL').fetchall()
    return {row[0]: (row[1], row[2] or 0) for row in rows if row[0]}


def header_key(sender, subject, date_raw):
    """A refiled copy of a message shares only its sender, subject and received time to the second."""
    return (sender or '', subject or '', date_raw) if date_raw else None


def load_existing_headers(conn):
    """Map each stored header key to whether a stored copy has a body."""
    headers = {}
    for sender, subject, date_raw, has_body in conn.execute(
            'SELECT from_raw, subject, date_raw, length(body) > 0 FROM emails'):
        key = header_key(sender, subject, date_raw)
        if key:
            headers[key] = headers.get(key, False) or bool(has_body)
    return headers


def upsert_email(conn, email, md_path):
    from_addr, _ = parse_email_address(email.get('from', ''))
    attachments = email.get('attachments', '')
    if isinstance(attachments, list):
        att_count = len(attachments)
    elif str(email.get('attachment_count', '')).isdigit():
        att_count = int(email['attachment_count'])
    else:
        att_count = 0
    has_att = email.get('has_attachments')
    has_att = 1 if att_count > 0 or has_att is True or str(has_att).lower() == 'true' else 0
    conn.execute('''INSERT OR REPLACE INTO emails
        (email_id, subject, from_raw, from_address, to_field, cc, date_iso, date_raw,
         folder, has_attachments, attachment_count, thread_key, body, md_path)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (str(email.get('id', '')), email.get('subject', ''), email.get('from', ''), from_addr,
         email.get('to', ''), email.get('cc', ''), email.get('date_iso', ''), email.get('date', ''),
         email.get('folder', ''), has_att, att_count, email.get('thread_key', ''),
         email.get('body', ''), md_path))


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


def load_messages(args):
    if args.dump:
        return parse_dump.read_dumps([Path(p).expanduser() for p in args.dump])
    path = Path(args.json).expanduser()
    messages = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(messages, list):
        raise ValueError(f'{path} must hold a JSON list of messages')
    return parse_dump.merge_messages(
        (parse_dump.finish(dict(m)) for m in messages), replace_equal=True
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description='Write one Markdown file per email message')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--dump', action='append', help='a folder of text dump files; repeatable')
    source.add_argument('--json', help='a JSON list of messages')
    parser.add_argument('--settings', help=f'settings JSON (default: ${email_settings.ENV_VAR})')
    parser.add_argument('--out', help='where the message files go (default: out_dir)')
    parser.add_argument('--state', help='the state database and noise ledger folder (default: state_dir)')
    parser.add_argument('--pages', help='the vault with company pages (default: pages_dir)')
    parser.add_argument('--full', action='store_true',
                        help='forget the state database and rewrite every file under the output folder')
    args = parser.parse_args(argv)

    cfg = email_settings.load(args.settings)
    out_dir = Path(args.out).expanduser() if args.out else email_settings.folder(cfg, 'out_dir')
    state_dir = Path(args.state).expanduser() if args.state else email_settings.folder(cfg, 'state_dir')
    pages_dir = Path(args.pages).expanduser() if args.pages else email_settings.folder(cfg, 'pages_dir')
    out_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / 'emails.db'

    try:
        emails = load_messages(args)
    except (OSError, ValueError) as e:
        print(f'error: {e}', file=sys.stderr)
        return 1
    print(f'Loaded {len(emails)} messages')

    if args.full:
        print('Full rebuild')
        for f in out_dir.rglob('*.md'):
            f.unlink()
        db_path.unlink(missing_ok=True)
    conn = init_db(str(db_path))
    existing_records = load_existing_records(conn)
    existing_headers = load_existing_headers(conn)
    if existing_records:
        print(f'Incremental: {len(existing_records)} messages already stored')

    noise = None
    try:
        noise = noise_filter.NoiseFilter(state_dir / 'noise-skip-ledger.jsonl',
                                         noise_filter.compile_patterns(cfg['noise_patterns']))
    except Exception as e:
        print(f'  Noise filter unavailable, keeping everything: {e}', file=sys.stderr)

    domains = None
    try:
        domains = company_links.load_domain_map(pages_dir, cfg['page_folders'], cfg['link_format'])
    except company_links.DomainConflict as e:
        print(f'  Company links: {e}', file=sys.stderr)
        domains = (e.domain_map, e.own)
    except Exception as e:
        print(f'  Company links off: {e}', file=sys.stderr)

    new = refreshed = unchanged = duplicates = errors = 0
    for idx, email in enumerate(emails):
        eid = str(email.get('id', idx))

        if noise is not None and eid not in existing_records and noise.check(email):
            continue

        key = header_key(email.get('from'), email.get('subject'), email.get('date'))
        has_body = bool((email.get('body') or '').strip())
        if key and eid not in existing_records:
            if key in existing_headers and (existing_headers[key] or not has_body):
                duplicates += 1
                continue
            existing_headers[key] = existing_headers.get(key, False) or has_body

        try:
            stored = existing_records.get(eid)
            if stored and len(email.get('body') or '') < stored[1]:
                unchanged += 1
                continue
            md = email_to_markdown(email, cfg['max_body_chars'])
            if domains is not None:
                md = company_links.link(md, *domains)
            rel = stored[0] if stored else relative_path(email, idx)
            path = out_dir / rel
            if stored and path.exists() and path.read_text(encoding='utf-8') == md:
                unchanged += 1
            else:
                write_atomic(path, md)
                if stored:
                    refreshed += 1
                else:
                    existing_records[eid] = (rel, len(email.get('body') or ''))
                    new += 1
            upsert_email(conn, email, rel)
        except Exception as e:
            errors += 1
            if errors <= 10:
                print(f'  Error on message {eid}: {e}', file=sys.stderr)

    conn.commit()
    total = conn.execute('SELECT COUNT(*) FROM emails').fetchone()[0]
    conn.close()

    print(f'New: {new}')
    print(f'Refreshed: {refreshed}')
    print(f'Unchanged: {unchanged}')
    print(f'Skipped (copy of a stored message): {duplicates}')
    if noise is not None:
        print(noise.summary())
    print(f'Errors: {errors}')
    print(f'Stored: {total}')
    print(f'Files: {out_dir}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
