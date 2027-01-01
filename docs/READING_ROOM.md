# Reading Room

The Reading Room is an exploratory research section. It does not change case findings, coverage labels, or source citations.

## Local preview

```bash
python dashboard/build.py
cd dashboard && python -m http.server 8766
```

Open `http://127.0.0.1:8766/reading-room.html`.

## What is public

Public research records live in `research/`. The build writes Reading Room pages under `dashboard/`. Drafts and private reading notes live in `private-research/`, which git ignores. The build never opens that folder.

## Commands

```bash
uap-signal research validate
uap-signal research build
uap-signal research reading-note --book the-report-on-unidentified-flying-objects --chapter 12
uap-signal research progress --book the-report-on-unidentified-flying-objects --status reading
```

Private progress does not change the public reading status. Public books stay Planned until a later status is published.
