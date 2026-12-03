#!/usr/bin/env python3
"""Link each email file to the company page that owns its sender's domain.

A company page lists its email domains in frontmatter, `domains: [example.com]`.
Pages with `relationship: own` are your own company: mail they send links to its
recipients' pages instead, and also to the sender's own page when that page sets
`link_own: true`. Own domains are
otherwise never linked. A domain listed on two pages is an error, not a guess.

An email file gets a last line `Companies: [[Contoso Foods]] ...`. Run this script
over the stored files after pages gain domains; it rewrites only files whose line
changes.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import email_settings

# JavaScript's \s, so slugs match tools that slugify with it.
JS_SPACE = '\t\n\v\f\r                  　﻿'
JS_SPACE_RUN = re.compile(f'[{JS_SPACE}]+')
ADDRESS = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
TRAILER = re.compile(r'\n\nCompanies: \[\[[^\]\n]+\]\](?: \[\[[^\]\n]+\]\])*\s*\Z')
LINK = re.compile(r'\[\[[^\]\n]+\]\]')


class DomainConflict(ValueError):
    """Raised when two pages list one domain; carries the map without that domain."""

    def __init__(self, message, domain_map, own):
        super().__init__(message)
        self.domain_map, self.own = domain_map, own


def slugify_segment(segment):
    """Lowercase, accents and marks removed, whitespace runs to one hyphen."""
    text = unicodedata.normalize('NFD', segment)
    text = re.sub('[̀-ͯ]', '', text)
    text = re.sub('[֑-ׇ]', '', text)
    text = unicodedata.normalize('NFC', text)
    text = re.sub('[︀-️\U000e0100-\U000e01ef]', '', text)
    text = text.lower()
    text = ''.join(
        ch for ch in text
        if ch in '._-' or ch in JS_SPACE
        or unicodedata.category(ch) in ('Ll', 'Lm', 'Lo')
        or unicodedata.category(ch)[0] in 'MN'
    )
    text = JS_SPACE_RUN.sub('-', text)
    text = re.sub('-+', '-', text)
    return re.sub('^-|-$', '', text)


def slugify_path(path):
    path = re.sub(r'\.mdx?$', '', path, flags=re.I).replace('\\', '/')
    path = re.sub(r'^\.?/', '', path)
    return '/'.join(s for s in (slugify_segment(p) for p in path.split('/')) if s)


def frontmatter(text):
    if not text.startswith('---\n'):
        return {}
    end = text.find('\n---', 3)
    if end < 0:
        return {}
    fields, key = {}, None
    for line in text[4:end].splitlines():
        m = re.match(r'([A-Za-z_][\w-]*):\s*(.*)$', line)
        if m:
            key = m.group(1)
            fields[key] = _uncomment(m.group(2))
        elif key and re.match(r'\s*-\s', line) and (fields[key] == '' or isinstance(fields[key], list)):
            fields[key] = fields[key] or []
            fields[key].append(_uncomment(line.strip()[1:]))
    return fields


def _uncomment(value):
    value = value.strip()
    m = re.match(r'("(?:[^"\\]|\\.)*"|\'[^\']*\')(?:\s+#.*)?$', value)
    return m.group(1) if m else re.sub(r'\s+#.*$', '', value)


def _unquote(value):
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] == '"':
        return value[1:-1].replace('\\"', '"').replace('\\\\', '\\').strip()
    return value.strip('"\'').strip()


def _domain_list(value):
    items = value if isinstance(value, list) else value.strip().strip('[]').split(',')
    return [_unquote(i).lower().lstrip('@').rstrip('.') for i in items if _unquote(i)]


def page_link(rel, link_format):
    """The Companies-line text for the page at `rel` (a path inside the vault)."""
    path = re.sub(r'\.mdx?$', '', rel, flags=re.I)
    return link_format.format(title=Path(path).name, path=path, slug=slugify_path(path))


def load_domain_map(pages_dir, folders=None, link_format=None):
    """Return ({domain: page link}, {own domain: whether its own page is linked})."""
    pages_dir = Path(pages_dir).expanduser()
    folders = folders or email_settings.DEFAULTS['page_folders']
    link_format = link_format or email_settings.DEFAULTS['link_format']
    if not any((pages_dir / folder).is_dir() for folder in folders):
        raise FileNotFoundError(f'no page folders ({", ".join(folders)}) under {pages_dir}')
    owners, own = {}, {}
    for folder in folders:
        for page in sorted((pages_dir / folder).glob('*.md')):
            fields = frontmatter(page.read_text(encoding='utf-8'))
            domains = _domain_list(fields.get('domains', ''))
            rel = page.relative_to(pages_dir).as_posix()
            for domain in domains:
                owners.setdefault(domain, set()).add(rel)
            if _unquote(str(fields.get('relationship', ''))) == 'own':
                own.update(dict.fromkeys(domains, _unquote(str(fields.get('link_own', ''))) == 'true'))
    conflicts = {d: pages for d, pages in owners.items() if len(pages) > 1}
    domain_map = {d: page_link(next(iter(p)), link_format) for d, p in owners.items() if d not in conflicts}
    if conflicts:
        raise DomainConflict('domain listed on more than one page: ' + '; '.join(
            f'{d} on {", ".join(sorted(p))}' for d, p in sorted(conflicts.items())), domain_map, own)
    return domain_map, own


def _match(domain, keys):
    """The domain or its nearest parent that is in keys: mail.example.com maps through example.com."""
    labels = domain.split('.')
    for i in range(len(labels) - 1):
        candidate = '.'.join(labels[i:])
        if candidate in keys:
            return candidate
    return None


def _domain(address):
    _, at, domain = (address or '').strip().rpartition('@')
    return domain.strip().lower().rstrip('.') if at and domain else None


def _addresses(field):
    """Addresses outside quoted display names; the converter quotes names with ' or "."""
    field, outside, quote = field or '', [], None
    for i, ch in enumerate(field):
        if quote:
            quote = None if ch == quote else quote
        elif ch in '"\'' and (i == 0 or field[i - 1] in ' \t,;:<'):
            quote = ch
        else:
            outside.append(ch)
    return ADDRESS.findall(field if quote else ''.join(outside))


def company_links(from_address, to, domain_map, own):
    """Ordered unique page links for one email. Cc is ignored."""
    sender = _domain(from_address)
    if not sender:
        return []
    sender_own = _match(sender, own)
    if not sender_own:
        candidates = [sender]
    else:
        candidates = ([sender] if own[sender_own] else []) + [_domain(a) for a in _addresses(to)]
    links = []
    for domain in candidates:
        if not domain:
            continue
        own_hit = _match(domain, own)
        if own_hit and not own[own_hit]:
            continue
        hit = _match(domain, domain_map)
        if hit and domain_map[hit] not in links:
            links.append(domain_map[hit])
    return links


def with_companies_line(text, links):
    m = TRAILER.search(text)
    base = text[:m.start()] + '\n' if m else text
    if not links:
        return base
    return base.rstrip('\n') + '\n\nCompanies: ' + ' '.join(links) + '\n'


def link(text, domain_map, own):
    """Add, replace or remove the Companies line of one email file's text."""
    fields = frontmatter(text)
    links = company_links(_unquote(fields.get('from_address', '')), _unquote(fields.get('to', '')),
                          domain_map, own)
    return with_companies_line(text, links)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Add or refresh the Companies line in stored email files')
    parser.add_argument('--settings', help=f'settings JSON (default: ${email_settings.ENV_VAR})')
    parser.add_argument('--out', help='the email files folder (default: out_dir)')
    parser.add_argument('--pages', help='the vault with company pages (default: pages_dir)')
    parser.add_argument('--files', nargs='+', help='only these files, relative to the email folder')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)

    cfg = email_settings.load(args.settings)
    pages = Path(args.pages).expanduser() if args.pages else email_settings.folder(cfg, 'pages_dir')
    try:
        domain_map, own = load_domain_map(pages, cfg['page_folders'], cfg['link_format'])
    except (DomainConflict, FileNotFoundError) as e:
        print(f'error: {e}', file=sys.stderr)
        return 2

    out = Path(args.out).expanduser() if args.out else email_settings.folder(cfg, 'out_dir')
    paths = [out / f for f in args.files] if args.files else sorted(out.rglob('*.md'))
    counts, per_link = Counter(), Counter()
    for path in paths:
        old = path.read_text(encoding='utf-8')
        new = link(old, domain_map, own)
        had, has = bool(TRAILER.search(old)), TRAILER.search(new)
        status = 'unchanged' if new == old else 'removed' if had and not has else 'changed'
        counts['scanned'] += 1
        counts[status] += 1
        if has:
            per_link.update(LINK.findall(has.group(0)))
        if status != 'unchanged' and not args.dry_run:
            tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
            tmp.write_text(new, encoding='utf-8')
            tmp.replace(path)
        if args.files:
            print(f'{path.name}: {status}: {has.group(0).strip() if has else "-"}')

    if args.dry_run:
        print('dry run: nothing written')
    print(f'domains: {len(domain_map)} mapped, {len(own)} own')
    for key in ('scanned', 'changed', 'removed', 'unchanged'):
        print(f'{key}: {counts[key]}')
    for page, n in sorted(per_link.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f'  {page}: {n}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
