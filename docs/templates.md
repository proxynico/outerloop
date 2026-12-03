# File formats

## Email and calendar inputs

[Email capture](../capture/email/README.md#input-and-output) accepts JSON or a
marked-up text export. It stores each message as Markdown with an `email_id`.
[Calendar mirror](../capture/calendar/README.md#input-and-output) reads iCalendar
and identifies a recurring event by its UID and occurrence.

## A page

This fictional project page can be saved as `projects/Garden Atlas.md` in the
folder given to the updater. It requires the three headings shown here.

```markdown
---
type: project
aliases: [Atlas]
---

# Garden Atlas

> A map of the school garden.

## Now
- **Map:** The first sketch includes the herb beds. [Source: [[2026-04-03 Garden sketch]]]

## Open Threads

## Timeline
- **2026-04-03** | The class chose the herb beds for its first sketch. [Source: [[2026-04-03 Garden sketch]]]
```

## A nightly-updater proposal

Given a note named `2026-04-10 Garden review.md`, this proposal adds a dated
entry to the page above. The updater supplies the citation.

```json
{"entities": [{
  "entity": "Garden Atlas",
  "state": [],
  "threads": [],
  "timeline": ["The class added the pond to the next edition of its garden map."]
}]}
```

The [updater reference](../brain/updater/README.md) covers the other operations,
accepted source types and checks.

## A context pack and dossier

Both [brief commands](../handoff/dossier/README.md#input-and-output) use JSON
format version 2. Email evidence has an `email_id`, and index hits identify the
source and page. Read the source status alongside the evidence. An unreadable
folder gives an unknown match count, while a successful search can return zero.
