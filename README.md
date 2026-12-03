<p align="center">
  <img src="assets/outerloop-icon.svg" width="96" height="96" alt="outerloop icon">
</p>

<h1 align="center">outerloop</h1>

<p align="center"><b>Turn email exports and meeting notes into searchable Markdown with links back to the evidence.</b></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
  <a href="#install"><img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey" alt="Platforms: macOS and Linux"></a>
</p>

Searching the [example email](examples/exhibit.json) for “Garden exhibit” returns this evidence line:

```text
- 2026-04-10 inbound `email:exhibit-1`: Garden exhibit - The garden exhibit opens on Saturday.
```

## Why this one

- Open any captured message in a text editor. Its date, sender and message ID travel with the text.
- See which messages support a brief. A partially readable folder is marked partial, and an unreadable one gives an unknown match count.
- Preview changes to a page. The updater shows a diff and protects lines that cite a direct statement.

## Try asking

| Question | Where to look |
| --- | --- |
| “When does the garden exhibit open?” | Search the email text for the exhibit. The result includes the message ID. |
| “What did Robin write to us?” | A person search lists Robin's message with its date and message ID. |
| “What would this meeting change on the project page?” | Give the updater the note and a proposal, then run it with `--dry-run`. |

## Routines

| Routine | What it does |
| --- | --- |
| [Capture email](capture/email/README.md) | Convert JSON or text exports to one Markdown file per message. |
| [Mirror a calendar](capture/calendar/README.md) | Copy iCalendar events to a selected Google calendar. |
| [Publish files](brain/publish/README.md) | Copy a folder to a Git repository, push it and optionally index it. |
| [Update pages](brain/updater/README.md) | Check proposed edits against the source note and the existing page. |
| [Build a brief](handoff/dossier/README.md) | Find email or index evidence for a person, company or topic. |

## Install

Use Python 3.11 or later on macOS or Linux. From the repository root, try the sample in a temporary folder:

```sh
demo=$(mktemp -d)
mkdir -p "$demo/pages/companies"
python3 capture/email/convert.py --json examples/exhibit.json \
  --out "$demo/mail" --state "$demo/state" --pages "$demo/pages"
python3 handoff/dossier/context_pack.py "Garden exhibit" --target-type topic --corpus "$demo/mail"
```

The import should report `Stored: 1`, and the brief should include the evidence line above. These commands use the Python standard library. For the calendar mirror or the full test suite, install the additional package:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

## Tools

- To search the same folder by sender or recipient, run `python3 handoff/dossier/context_pack.py "Robin Example" --target-type person --corpus "$demo/mail"`. Add `--format json` for structured output.
- To try a page update without calling a model, use the [sample page and proposal](docs/templates.md) and the [updater's dry-run command](brain/updater/README.md#run-it).

## How it works

Email capture stores each message under its local year and month. The brief reads those files and selects evidence for the query. The updater works on separate pages. It checks a proposed change, adds the citation and keeps earlier timeline entries. [From source files to a brief](docs/README.md)

## Configuration

The sample needs no accounts or credentials. Each routine's reference lists its settings. The calendar mirror needs a destination calendar and the `gog` command. Its Outlook reader runs on macOS. Publishing needs Git, `rsync` and a chosen remote. Index searches need `gbrain`. If you configure a model command for the updater, it receives the meeting note and matching pages.

## Development

With the virtual environment active, run the fixture tests from the repository root:

```sh
python -m unittest discover tests
```

## License

[MIT](LICENSE)
