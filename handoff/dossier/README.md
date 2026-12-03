# Dossier

A brief on one person or company, built from the email source and the index,
for someone preparing a meeting or a reply. Every evidence line cites an email
ID or an index page.

It only reads: no page is changed, no reply or draft is written, no model is
called. It prints to stdout; redirect it if you want a file.

## Files

| File | Does |
|---|---|
| `dossier.py` | The brief: the email context pack plus `gbrain query` hits from each named source, with each source's status |
| `context_pack.py` | The email part on its own: matching messages, inbound and outbound counts, date range, literal writing examples, read status, and one evidence line per email |

## Input and output

Input is the email source written by the capture routine: Markdown files under
`sources/email/` (any depth), each with frontmatter like this.

```markdown
---
subject: "Spring exhibit"
from_name: "Ana Silva"
from_address: "ana@northwind-lines.example.com"
to: "Ben Ortiz <ben@contoso-team.example.com>"
cc: ""
date: 2026-10-21
folder: inbox
email_id: 1001
---
```

`email_id` falls back to the file name. A message counts as outbound when its
`folder` is `sent` or its sender is one of `BRAIN_OWN_ADDRESSES`.

A person matches only mail they sent or received. All name words must match one
participant; an email address must match exactly. Recipient lists accept commas
and semicolons and keep quoted display names together. Names are associated with
their written addresses rather than parsed as mail headers. A company matches the subject,
the people, and the current reply, not quoted history; a query of several words
needs the phrase or most of its words.

Output is Markdown (default) or JSON (`--format json`), with sections for the
selected email relationship, email evidence (`email:<id>`), writing examples, index hits
(`[<source>:<page>]`) and source status. A source that could not be read shows
as `error: …` in the status, never as an empty history. A partly readable email
folder shows `partial: …` with the unreadable path count. If no files can be read,
`matched_count` is null and the relationship summary is empty. Counts describe readable,
selected messages; they are not totals for unavailable mail.

JSON uses `schema_v: 2`; Markdown prints Format version 2. Version 2 removes
`voice_markers`, `relationship.open_questions` and dossier `open_loops`. It adds
`writing_examples`: literal openers and closers, with sender and email ID, only
from messages the named person sent. Company and topic queries leave these empty.
Readers of version 1 must migrate rather than treating removed fields as empty
task lists. The [format](../../docs/templates.md#a-context-pack-and-dossier) is shared
by both commands.

The index command must support `gbrain query --json`, returning a list of hits
with `source_id`, `slug`, `score` and `chunk_text`. Unreadable or unrecognized index
output is an error; an empty JSON list is a successful search with no hits.

## Settings

| Variable | Flag | Default | Meaning |
|---|---|---|---|
| `BRAIN_EMAIL_CORPUS` | `--corpus` | `~/brain/sources/email` | The email source folder |
| `GBRAIN_BIN` | `--gbrain` | `gbrain` | The gbrain command; it needs read access only |
| `BRAIN_DOSSIER_SOURCES` | `--source` (repeat) | `vault,email` | Index sources to query |
| `BRAIN_OWN_ADDRESSES` | | none | Comma list of your own addresses or `@domain`s, to tell outbound mail from inbound |
| | `--limit` | `6` | Emails and hits per source |

## Run it

Python 3.11 or later.

```sh
python3 handoff/dossier/dossier.py person "Ana Silva"
python3 handoff/dossier/dossier.py company "Northwind Lines" --source vault --source email --format json
python3 handoff/dossier/context_pack.py "Contoso Foods" --target-type topic --limit 5
```

## Check it worked

The brief lists `email:<id>` lines and `[<source>:<page>]` hits, and every row
under Source status reads `ok`. A `partial` status means some mail was unreadable;
resolve it before relying on complete coverage. The command exits 1 when every
source failed. Fix the status lines before
trusting an empty brief.

Tests: `python3 -m unittest tests.test_dossier` runs both files on fabricated
mail with a stub `gbrain`.
