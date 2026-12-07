# outerloop

The routines and their command references live under `capture/`, `brain/` and
`handoff/`; the README lists them under Routines. Read a routine's README before
editing it.

## Working rules

- This repository is public. No file names a real person, company, machine,
  account, path or address; public tools such as gbrain are fine. Examples use
  fictional names and reserved example domains. Review every change for private
  names, figures and operating procedures, including anonymized examples.
- Never copy real mail, chats, transcripts, pages or figures into the
  repository, even as test data. Fixtures are made up.
- Docs and code agree. A change to a format a routine reads or writes updates
  [the formats](docs/templates.md) and the routine's README in the same change.
- Settings come from environment variables or a settings file the user names,
  with generic defaults. A routine that writes refuses to run when its target
  is missing or empty rather than guessing.
- A new routine gets tests under `tests/`.

## Validate

- `python3 -m pip install -r requirements.txt`, then
  `python3 -m unittest discover tests` with Python 3.11 or later.
- `git diff --check` before committing.
- Tests prove the code against made-up fixtures only; a routine is proven when
  it runs on real data in a team's own setup, which never happens here.

## Publish

Nothing deploys. Push each change to `main` as one commit; CI's `check` job
(a secret scan and the tests) runs on every push and pull request.
