# The nightly updater

`updater` keeps the brain's pages current from new meeting notes. A model proposes
changes; a checker in code applies the ones that follow the rules and refuses the rest.
It never creates a page. See the [example page and proposal](../../docs/templates.md#a-page).

It is one Python file, standard library only, Python 3.11 or later.

## What it does

Each run, for every meeting note from the last 21 days it has not finished:

1. Finds the pages the note names, by page name, an `aliases:` entry, or a `code:` in the
   page's frontmatter. It skips pages marked `category: personal` and pages that already cite
   the note.
2. Sends the note and those pages to the model, with each page's existing lines numbered
   (`S1` for Now, `T1` for Open Threads, `A1` for How to work with them). Large meetings go
   in batches of about 90 KB of prompt each.
3. Checks each page's proposal and writes the pages that pass. A refused page is logged as
   `REFUSED <page>: <reason>`; its note stays open and is retried next run, while the pages
   already written are not touched again.

The checker refuses a page when:

- it lacks exactly one `## Now`, `## Open Threads` and `## Timeline`, or is personal
- anything changes outside the `>` summary, Now, Open Threads, How to work with them,
  See Also, Timeline and `last-enriched`
- a proposed line carries its own `[Source: ...]` (the updater adds the citation), or is too
  short or too long
- Now would pass 15 bullets, Open Threads 7 or lessons 8
- it targets a line cited `[Source: <name>, direct YYYY-MM-DD]`: what a person stated
  directly is never edited or removed
- a See Also link points to a page that does not exist
- a Timeline fact is dated outside its source's day (or week)
- the page changed on disk since the updater read it

The Timeline only grows, and a rewritten line keeps its old citations. If you give a page
type Now labels (`UPDATER_LABELS`), each Now bullet must start with one of them, once each,
kept in order, and a rewritten bullet keeps only its three newest citations.

## What it reads and writes

| | Path |
|---|---|
| Reads | the page folders and meeting notes in the vault, the optional style guide and labels file |
| Writes | the pages, in place; nothing else in the vault |
| Run state | `processed.txt` (finished notes), `done/<note>.txt` (pages written on a partial run), `.run.lock` |
| Log | stdout, and `UPDATER_LOG` if set |

It does not commit. Git is the audit trail and the undo, so the write mode is declared,
never inferred: a run that writes needs `UPDATER_WRITE_MODE=git` and a vault with `.git`.
Whatever runs the updater commits afterwards.

## Settings

| Variable | Default | What it is |
|---|---|---|
| `UPDATER_VAULT` | `~/brain/vault` | The notes vault, a Git repository |
| `UPDATER_PAGE_DIRS` | `companies,people,projects` | Page folders inside the vault, comma-separated |
| `UPDATER_MEETINGS` | `meetings` | Meeting notes, named `YYYY-MM-DD <title>.md`; relative to the vault unless absolute |
| `UPDATER_WEEKS` | `weeks` | Weekly notes, named `YYYY-Www.md`, for attended runs |
| `UPDATER_MODEL_CMD` | none; set it | Shell command that reads the prompt on stdin and prints `{"entities": [...]}` |
| `UPDATER_TIMEOUT` | `1200` | Seconds before the model command's whole process group is killed |
| `UPDATER_BATCH_BYTES` | `90000` | Prompt size per model call |
| `UPDATER_STYLE` | `~/brain/STYLE.md` | Optional style guide: its `## Rules` table (first column) and `## Avoid` bullets go into the prompt |
| `UPDATER_LABELS` | none | Optional JSON file of Now labels by page `type`, such as `{"company": ["Status", "Next edition"]}` |
| `UPDATER_STATE` | `~/.local/state/updater` | Run state folder |
| `UPDATER_LOG` | none | Optional file the log is appended to |
| `UPDATER_WRITE_MODE` | none | Must be `git` for any run that writes |
| `UPDATER_MAX_WRITES` | `80` | Lines a nightly run may write; the rest waits for the next run |

The model command gets the whole prompt on stdin and `$UPDATER_SCHEMA_FILE`, a JSON schema
of the answer, in its environment. It may print the answer bare, in a code fence, or inside
a CLI's JSON envelope under `structuredOutput`, `structured_output` or `result`. Check that
your CLI takes a long prompt whole: some cut it and leave the rest in a file for the model to
read back. It runs in an empty temporary folder; the prompt tells the model to use no tools.

## Run it

Set `UPDATER_VAULT` to the folder holding your pages. To try the
[example proposal](../../docs/templates.md#a-nightly-updater-proposal), save it
as `proposal.json` and add a note named `meetings/2026-04-10 Garden review.md`
that mentions Garden Atlas. Run from the repository root:

```sh
brain/updater/updater --dry-run --meeting "2026-04-10 Garden review" --proposals proposal.json
```

Read the diff. To apply it, the vault must be a Git repository. Set
`UPDATER_WRITE_MODE=git` and repeat the command without `--dry-run`. Inspect
and commit the changed pages in that vault, including accepted pages from a
partly refused batch.

Omit `--proposals` to generate changes using `UPDATER_MODEL_CMD`. That command
receives the note and the matching pages, including on a dry run.

Other proposal sources include a person's direct statement
(`--direct "Example Author" 2026-04-10`), a chat
(`--source "Slack, Garden club, 2026-04-10"`), an email or a sheet tab.
Supply one source per file. For a weekly note (`--meeting 2026-W15`) or a
revised meeting, include the note's `source_sha256` and each page's
`base_sha256`. Use exact text for old lines and start each timeline fact with
`YYYY-MM-DD | `. The checker refuses a stale input and recognizes edits it
has already applied.

## The check that a run worked

The last log line reads `summary: applied=N failed=0 limited=... meetings=N` and the exit
code is 0. Any refusal makes it exit 1. Then `git -C "$UPDATER_VAULT" diff` (or the commit)
shows only cited lines in the sections above, and `processed.txt` in the state folder lists
each finished note.

## Tests

```bash
python3 -m unittest tests.test_updater
```

They use fabricated pages in temporary folders and never call a model.
