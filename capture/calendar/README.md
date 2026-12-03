# Calendar mirror

Copies iCalendar events to a Google calendar, including individual occurrences
of recurring meetings. The destination receives the event details and guest
list, so choose a calendar whose readers may see them.

## Input and output

**Input:** the source calendar as iCalendar, from one of:

| `source.kind` | Reads |
|---|---|
| `outlook` | Outlook for Mac over AppleScript (`osascript`): the calendar named `calendar_name` on the account `account` |
| `ics` | A `.ics` file, or every `.ics` file in a folder, at `path` |
| `command` | The standard output of `command`, a list such as `["my-export", "--ics"]` |

**Output:** one Google event per occurrence inside the window, written through
`gog`, a command-line tool for Google Calendar. Each copy carries:

- the title, times, location and body; the location is the meeting's join link
  (Teams, Zoom or Meet) when the body has one
- the guest list as text at the top of the body, never as Google attendees, so
  nobody is invited
- private properties: the marker (`calmirror=source` by default) and the source
  event's identity, so an edit updates the same Google event

Events on the target calendar without the marker are never touched.

## Settings

Copy `config.example.json`, edit it, and point `CALENDAR_MIRROR_CONFIG` (or
`--config`) at it. The default path is `~/.config/calendar-mirror/config.json`.

| Key | Default | Means |
|---|---|---|
| `source` | `{"kind": "ics", "path": "~/calendar-export"}` | Where to read, as above |
| `target.calendar_id` | required | The Google calendar to write |
| `target.calendar_summary` | required | Its expected name; the run stops if it differs |
| `target.account` | empty | The Google account gog signs in as |
| `target.client` | empty | gog's OAuth client name, if you keep several |
| `target.gog` | `gog` | The gog command, or its full path |
| `target.gog_home` | empty | A separate gog home for this job |
| `target.keyring_password_file` | empty | A file holding gog's file-keyring password, for jobs with no login keychain |
| `marker_key`, `marker_value` | `calmirror`, `source` | The private property that marks managed copies |
| `timezone` | the system's | IANA zone for times written without one |
| `timezone_aliases` | `{}` | Extra `TZID` names to IANA zones, such as `{"Head Office": "Europe/London"}` |
| `window_back_days`, `window_forward_days` | `1`, `60` | The window that is expanded and reconciled |
| `state_dir` | `~/.local/state/calendar-mirror` | Holds the lock file |

It needs Python 3.11 or later and one third-party package,
[python-dateutil](https://pypi.org/project/python-dateutil/), for recurrence
rules: `python3 -m pip install --user python-dateutil`.

## Run it

```sh
export CALENDAR_MIRROR_CONFIG=~/.config/calendar-mirror/config.json
capture/calendar/calendar-mirror --dry-run   # prints every create, update and delete
capture/calendar/calendar-mirror
```

A run that changes nothing prints nothing; one that
does prints one line with the counts.

## Safety checks

Each of these stops the run before any write:

- the source gave no events, an event is missing its UID, start or end marker,
  or a recurrence rule or time zone cannot be read (printed as `UNMIRRORED`):
  a partial read must not look like cancelled meetings
- the target calendar is missing or has a different name
- a managed copy has attendees or its own recurrence
- two Google copies claim one source occurrence, or an unkeyed copy matches more
  than one meeting
- another run holds the lock

Creates and updates run before deletes, and every write passes
`--send-updates none`.

## How it reads the source

- **Recurring meetings are expanded here.** Outlook's scripting interface
  returns a recurring meeting only at its first date, so the reader asks for
  every recurring master and expands it with python-dateutil inside the window.
  A moved occurrence (`RECURRENCE-ID`) replaces its slot, and `EXDATE`s are
  dropped.
- **A local `UNTIL`** on a zoned series is converted to UTC, as the standard
  requires; some servers write it in local time.
- **Reminders are skipped.** A `VALARM` block's own `DESCRIPTION` would
  otherwise overwrite the meeting's body.
- **Long bodies are cut** to Google's 8,192 characters. A long guest list is
  shortened to 25 names and a count first, and the join link is taken from the
  full body, so a cut copy still joins.
- **A meeting moved and re-sent** for the same slot is mirrored once: of two
  entries with the same title and times, the more recently edited wins.
- **An edit keeps the Google ID.** Each copy is keyed by the source UID and
  original start; a copy made before keys existed is adopted by exact title,
  start, end and all-day state.

## Check that it worked

- `--dry-run` right after a run prints `operations=0`.
- The occurrences it reports equal the meetings in the source calendar for the
  window.
- A failed run exits non-zero; alert on that.

Tests: `python3 -m unittest tests.test_calendar_mirror` from the repository root.
