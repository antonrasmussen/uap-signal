# UAP Signal

`uap-signal` is a Python CLI for finding what is actually new in UAP/UFO releases.

## What it does

- Pulls from Google News RSS and the WARUFO.com PURSUE archive index by default
- Detects new PURSUE batches via warufo `data-release` tags
- Classifies items with rule-based source trust logic
- Uses one LLM provider at a time for page-cited summaries and report synthesis
- Caches results in SQLite (local) and tracks seen releases in committed `state/`
- Generates markdown reports under `reports/` and emails them over SMTP/Resend
- Runs daily on GitHub Actions (heartbeat when quiet; full report when a release drops)
- Sends a weekly news digest

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Env config

Create `.env`:

```env
UAP_SIGNAL_DB=.uap_signal.db
UAP_SIGNAL_PROVIDER=openai
UAP_SIGNAL_MODEL=gpt-4.1-mini
OPENAI_API_KEY=...
# or ANTHROPIC_API_KEY=...

EMAIL_PROVIDER=smtp
EMAIL_FROM=you@gmail.com
EMAIL_TO=you@gmail.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASSWORD=your-gmail-app-password
ALERT_EMAIL_TO=you@gmail.com
```

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for GitHub Actions secrets/variables.

## Commands

```bash
uap-signal check --date 2026-05-08 --max-items 25
uap-signal check --dry-run
uap-signal watch
uap-signal watch --dry-run
uap-signal watch --force-release 05
uap-signal report 05
uap-signal send-report reports/2026-08-07-pursue-release-05-report.md
uap-signal digest
uap-signal issue draft
uap-signal issue approve --date 2027-01-01 --approved-by "Owner"
uap-signal issue send --date 2027-01-01
uap-signal correct-overview 09   # replace 09 with the affected release ID
uap-signal send-test
uap-signal backfill-email
uap-signal sources
uap-signal history --days 14
uap-signal config
```

## Daily automation

GitHub Actions workflows:

- `.github/workflows/daily.yml` — `0 12 * * *` plus Friday evening catch-up; runs `uap-signal watch`, commits new reports/state, emails reports or heartbeat
- `.github/workflows/weekly-digest.yml` — Mondays; runs `uap-signal digest` for the operator
- `.github/workflows/friday-reader-issue.yml` — Fridays at 12:00 UTC; drafts and publishes the reader issue, then stops for approval

Manual backfill of existing reports (5 separate emails):

1. Configure secrets/variables (see DEPLOYMENT.md)
2. Actions → **Daily UAP Signal Watch** → Run workflow → set `backfill=true`

## Dashboard

A static dark-themed site under `dashboard/` publishes the committed PURSUE reports as pre-rendered pages. Case pages, release pages, and document pages stay readable with JavaScript off. Search loads its index only on the search page.

Published site: [https://antonrasmussen.com/uap-signal/](https://antonrasmussen.com/uap-signal/)

The same build also publishes a separate gallery of hypothetical reconstructions at `reconstructions.html`. Those plates are drawn from reported descriptions. They are not recovered photographs, and they stay labeled as reconstructions on the site.

```bash
python dashboard/build.py
cd dashboard && python -m http.server 8766
```

Open `http://127.0.0.1:8766/` locally, or the published URL above. Re-run `python dashboard/build.py` from the repo root after regenerating reports or cases. The build checks internal links, anchors, and reconstruction captions.

Guides: [writing a case](docs/WRITING_A_CASE.md), [sending an issue](docs/SENDING_AN_ISSUE.md), [correcting an error](docs/CORRECTING_AN_ERROR.md), [launch check](docs/LAUNCH.md), [Reading Room](docs/READING_ROOM.md), [research methodology](docs/RESEARCH_METHODOLOGY.md), [adding research](docs/ADDING_RESEARCH.md).

## Notes

- Date semantics are **first seen by us**, not necessarily publisher timestamp.
- `--dry-run` fetches and prints/skips writes depending on the command.
- Classification is split from summarization:
  - Classification: rule-based (`classifier.py`)
  - Summarization: LLM, only where document text was obtained (`analyzer.py`)
  - Report synthesis: LLM (`synthesize_report`)
- `war_gov` source (`https://www.war.gov/ufo`) is registered but currently blocked by Akamai CDN. The `warufo` source indexes the same PURSUE records via the accessible `warufo.com` third-party archive.
- Source failures are reported as CLI warnings so a partial report is not mistaken for a complete fetch.

## Evidence model (what a report entry means)

Each item carries a **coverage** label that says what text the analysis actually saw:

| Coverage | Meaning |
|----------|---------|
| `full_text` | Every text page of the document was supplied to the model. |
| `partial_text` | Long document: pages were selected (head, tail, headings, high-signal pages). Pages not examined are listed in the entry. |
| `catalog_only` | Only the publisher's catalog description was available. No model call is made; the entry repeats the description and says so. |
| `unavailable` | No source text at all. |

How source text is obtained (`documents.py`): origin PDF (validated: a 403, an HTML block page or a non-PDF is a failure, not content) → archive mirror OCR of the same file, matched by document code and title → full catalog description → truncated catalog text. Every attempt, with HTTP status, content type, size and sha256, is recorded on the item.

Rules the pipeline enforces:

- **Results are keyed by document identity and an input fingerprint** (document id, URL, source text hash, coverage, pages supplied, prompt version, provider, model, generation settings). Identical or similar catalog text can never move a summary from one document to another. Rows from older versions have no fingerprint and are never reused.
- **No numeric novelty score.** Coverage, catalog newness (document id already listed in another stored release) and a relevance note are separate labels.
- **Claims cite pages.** Model claims must cite pages that were supplied (PDF page and printed page number). Others are dropped and flagged. Proposals, recorded accounts and findings keep distinct labels. Publication in the archive is not endorsement, and a re-listed document or news item about the same source is not independent corroboration.
- **Quality checks run on every report** (identical summaries for different source text, summaries naming another document, identical source text across documents, wrong agency expansions such as "DoW") and are printed in the report's *Quality Checks* section.
- **Delivery sends the exact rendered report.** Each report ends with a run id. `send-report` and backfill refuse files whose name, title, run id or content digest disagree with state.

Regression suite: `pytest` (the replay suite in `tests/test_replay.py` uses real archive excerpts in `tests/fixtures/replay/` and never touches the network). The audit and before/after comparison are in [docs/audit/](docs/audit/).
