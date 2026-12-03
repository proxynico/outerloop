# Email capture

Turns a mail dump into one Markdown file per message, for the index to read.
It leaves out noise, skips copies of messages it already stored, and ends each
file with a `Companies:` line naming the company page that owns the sender's
domain.

## Input and output

**Input**, either:

- `--dump DIR`: a folder of `.txt` files written by whatever reads your mailbox,
  in the `===MSG_START===` shape described at the top of `parse_dump.py`.
- `--json FILE`: a JSON list of messages, each with `id`, `subject`, `from`,
  `to`, `cc`, `date` (as the mail app wrote it), `folder`, `body` and
  `attachments` (`filename`, `size`, `content_type`). `date_iso` is filled from
  `date` when missing.

The `id` is the message key: the Internet Message-ID where your reader has it,
otherwise the mail app's own ID. A JSON message without `id` uses its original
zero-based position in the input list, even after other copies are merged.

**Output:**

- `<out_dir>/<year>/<month>/<date>_<message key>_<subject>.md`: the key is cut to
  40 safe characters, plus a short hash of the full key whenever cutting or
  cleaning changed it, so two messages never share a file. Frontmatter with
  sender, recipients, date, folder and each attachment's name, size and type,
  then the body (cut at `max_body_chars`), then the `Companies:` line.
- `<state_dir>/emails.db`: what has been written, so the next run only adds and
  refreshes. Keep it outside the indexed folder.
- `<state_dir>/noise-skip-ledger.jsonl`: one line per skipped message.

## Files

| File | Does |
|---|---|
| `convert.py` | The routine: reads the input, filters, writes the files |
| `parse_dump.py` | Reads text dumps; run alone to turn a dump into JSON |
| `noise_filter.py` | Subject patterns and the skip ledger |
| `company_links.py` | Builds the `Companies:` line; run alone to relink stored files |
| `email_settings.py` | Defaults and the settings file loader |
| `settings.example.json` | Every setting, with generic values |

## Settings

Copy `settings.example.json`, edit it, and point `EMAIL_CAPTURE_SETTINGS` (or
`--settings`) at it. Keys left out keep their defaults. `--out`, `--state` and
`--pages` override the three folders for one run.

| Key | Default | Means |
|---|---|---|
| `out_dir` | `~/brain/sources/email` | Where message files go |
| `state_dir` | `~/brain/state/email` | State database and noise ledger |
| `pages_dir` | `~/brain/vault` | The notes vault with company pages |
| `page_folders` | `["companies"]` | Folders in the vault whose pages list `domains:` |
| `link_format` | `[[{title}]]` | How a page is written on the `Companies:` line: `{title}`, `{path}` or `{slug}` |
| `max_body_chars` | `10000` | Longer bodies are cut, marked `[... truncated ...]` |
| `noise_patterns` | calendar receipts, automatic replies | Each a `name` and a `subject` regular expression, searched case-insensitively; anchor it with `^` |

A company page lists its domains in frontmatter:

```markdown
---
type: company
domains: [northwind-lines.example]
---
```

Give your own company's page `relationship: own`. Mail your staff send then links
to the recipients' pages; Cc is ignored. Set `link_own: true` on a sender page to include its link too.

## Run it

```sh
export EMAIL_CAPTURE_SETTINGS=~/brain/email-settings.json
capture/email/convert.py --dump ~/mail-dump
```

It prints counts: new, refreshed, unchanged, copies skipped, noise skipped,
errors and the total stored. It exits 1 if any message failed to convert or the
input could not be read.

After a company page gains a domain, relink the stored files; only files whose
line changes are rewritten:

```sh
capture/email/company_links.py --dry-run
capture/email/company_links.py
```

It exits 2 when two pages list one domain. `convert.py` keeps running in that
case and leaves that domain unlinked.

`--full` deletes every `.md` file under the output folder and the state database,
then writes everything again. Use it only on a folder this routine owns.

## Rules it keeps

- **A refiled message gets a new key.** Some mail apps change a message's ID
  when it moves to another folder. A new key whose sender, subject and received
  time (to the second) match a stored message with a body is skipped as a copy.
- **Never shorter.** A stored body is never replaced by a shorter one. Both
  input routes merge copies with the same ID before filtering or writing.
  The longest body wins. A copy without attachments keeps the other copy's
  attachments. On equal body lengths, JSON keeps the later copy's metadata;
  dumps keep the first copy's metadata. JSON retains first-seen ID order.
- **Only what changed.** A file is rewritten only when its text changes, through
  a temporary file, so the index re-reads only changed files and a failed run
  never leaves an empty one.
- **Noise is forward-only.** The filter runs only on messages not stored yet,
  logs every skip, and keeps a message if the filter itself fails.
- **The sender is the last `<address>`** on the From line; a display name can
  contain another address.
- **Days are local.** A date with a UTC offset is filed by this machine's local
  day. Run it on a machine set to the company's time zone.

## Check that it worked

- The run's `Errors: 0` and exit code 0.
- Every message in the dump is in exactly one place: a file (count with
  `sqlite3 <state_dir>/emails.db 'select count(*) from emails'`), a line in the
  noise ledger, or the `copy of a stored message` count.

Tests: `python3 -m unittest tests.test_email_capture` from the repository root.
