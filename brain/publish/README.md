# Publish

`publish.py` copies a folder into a Git repository, pushes it to the selected
remote and optionally indexes it. The remote receives the folder's contents.

## What it does

`publish.py <source id> [<folder>]`, in this order:

1. Takes the repository lock (`.git/brain-publish.lock`), pulls with
   `--rebase --autostash`, copies the folder into `sources/<id>/` with
   `rsync -a --delete` (leaving out `.git/`, `.obsidian/`, `.DS_Store`), commits
   only that path as `snapshot: <id> <time>`, pushes, and releases the lock.
2. Runs `gbrain sync --repo <repo>/sources/<id> --source <id> --no-pull --no-embed --yes`,
   adding `--no-extract` except for the sources you list in `BRAIN_PUBLISH_EXTRACT`. The lock is not held, so other
   routines do not wait on a slow sync.
3. Takes the lock again and commits any edits the index made to files already
   tracked under `sources/<id>/` (and `.gitignore`), never files it added, then
   pushes.

A push that loses a race rebases onto the remote and pushes once more. The
sources reach the remote in step 1, so a failed index sync loses nothing; the
next run indexes them. A healthy run prints nothing.

It refuses to run when it cannot tell what it is publishing:

| Exit | Meaning |
|---:|---|
| 0 | Published |
| 2 | The folder is missing or empty, or the repository is not a Git checkout |
| 64 | The source id is not in `BRAIN_PUBLISH_SOURCES` |
| 75 | Another run held the lock for 15 minutes (a lock older than 30 minutes is cleared) |
| 124 | The index sync ran past its time limit; its whole process tree was killed |
| other | The failing `git`, `rsync` or `gbrain` exit code, with its last lines on stderr |

`--no-embed` defers embedding. Run `gbrain embed --stale` when you want to embed the new files.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `BRAIN_REPO` | `~/brain` | The sources repository; holds `sources/` and `archive/` |
| `BRAIN_REMOTE` | `origin` | Remote to pull from and push to |
| `BRAIN_BRANCH` | `main` | Branch on that remote |
| `BRAIN_PUBLISH_SOURCES` | none | Comma list of the source ids this machine publishes: `id` reads `$BRAIN_CAPTURE_ROOT/<id>`, `id=folder` reads that folder |
| `BRAIN_CAPTURE_ROOT` | `~/capture` | Where capture routines write, one folder per source |
| `BRAIN_PUBLISH_EXTRACT` | none | Comma list of source ids whose facts gbrain extracts with a model. Leave it empty until something reads those facts; each extracted source costs model calls |
| `BRAIN_PUBLISH_SYNC_TIMEOUT` | `1200` | Seconds before the index sync is killed; `0` for no limit |
| `GBRAIN_BIN` | `gbrain` | The gbrain command |

Give each destination folder one writer.

## Run it

Python 3.11 or later, `git` and `rsync`. The repository must already be cloned
with at least one commit on the remote branch.

```sh
export BRAIN_PUBLISH_SOURCES="chats,calendar,sheets=~/exports/sheets"
python3 brain/publish/publish.py chats
python3 brain/publish/publish.py chats /tmp/chats-backfill   # publish another folder as that source
python3 brain/publish/publish.py calendar --no-index         # before the index is installed
```

## Check it worked

```sh
git -C ~/brain log -1 --format='%s %cr' -- sources/chats    # snapshot or post-sync, minutes ago
git -C ~/brain status --short sources/chats                 # only files the index added, if any
gbrain sources status chats                                 # the index has read it
```

Tests: `python3 -m unittest tests.test_publish` runs it against real Git in a
temporary folder with a stub `gbrain`.
