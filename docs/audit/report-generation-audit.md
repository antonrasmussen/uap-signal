# UAP Signal report-generation audit

Scope: the `uap-signal` pipeline that turns PURSUE release catalogs into markdown reports and emails.
Method: code reading, the stored SQLite artifacts, and offline replays of the original code (exported read-only from git `HEAD`) on real catalog and OCR text.
Constraints observed: no mail sent, nothing published or deployed, no production data changed or deleted, no live model calls, no secrets recorded.
The `reports/` and `state/` directories and `.uap_signal.db` were read only. Failing artifacts are preserved under `docs/audit/artifacts/`.

Evidence labels used below:

- **Confirmed** = reproduced by running the original code or read directly in stored artifacts.
- **Supported** = follows from the original code, but could not be reproduced end to end here (reason given).
- **Rejected** = tested and ruled out.

## 1. Pipeline map (original behavior)

```text
warufo.com archive table  --(cols[3], 140 chars + "…")-->  Release.raw_text
        |                                                   Release.content_hash = sha256(raw_text)
        v
store.save_releases
        v
pipeline._analyze_items
   |- URL already analyzed?  -> reuse stored row by URL                       (pipeline, cli.check)
   |- else classify (rules)  -> analyzer.summarize_release
   |        |- store.get_analysis_by_hash(content_hash) -> reuse ANY row with the same hash   <-- cross-document reuse
   |        |- content = raw_text[:12000]; prompt; one model call; JSON parse (silent fallback)
   |        '- store.save_analysis
        v
analyzer.synthesize_report  (top 40 by novelty; no glossary)  ->  executive summary / findings
        v
report.render_release_report (templates/report.md.j2)  ->  reports/*.md  ->  email (send_markdown_email)
        v
send-report / backfill: read ANY file on disk and mail it
```

`war_gov.py` (origin PDFs) is the only source that reads document text. It reads the first 25 pages, hides every exception, and falls back to the catalog text (`sources/war_gov.py:28`, `:52`). `war.gov` answers PDF requests with an Akamai 403 block page, so in practice every item reaches the model as catalog text.

## 2. Findings

| ID | Severity | Finding | Status |
|----|----------|---------|--------|
| F1 | Critical | Analyses are reused by a hash of truncated catalog text, across documents | Confirmed |
| F2 | Critical | The model never sees document text; long documents are cut by a prefix | Confirmed |
| F3 | High | Reports claim analysis of documents that were never read | Confirmed |
| F4 | High | Wrong summaries persist once stored (URL shortcut and database rows) | Confirmed |
| F5 | High | A numeric "novelty" score stands in for evidence strength | Confirmed |
| F6 | Medium | OpenAI path drops the system prompt; settings are unrecorded | Confirmed |
| F7 | Medium | A malformed model reply becomes a summary with novelty 5 | Confirmed |
| F8 | Medium | Synthesis has no agency glossary, no ID validation, and sees 40 items | Supported |
| F9 | Medium | Delivery mails any file on disk; no link from report to run | Confirmed |
| F10 | Medium | One item failing aborts the run; no quality gate | Confirmed |
| F11 | Low | Interpretive overreach and unscoped "no evidence" language | Supported |

### F1. Cross-document summary reuse (Critical, Confirmed)

- **Impact:** distinct documents receive another document's summary. This is the cause of every "identical summary" symptom you reported.
- **Mechanism:** the archive table shows 140 characters of the catalog description plus an ellipsis. `warufo.fetch` stores that as `raw_text` and `Release.__post_init__` hashes it. `summarize_release` then returns any stored row with the same hash, regardless of URL or document ID.
  Many catalog descriptions begin with the same boilerplate (for example every Defense Intelligence Reference Document, every AAWSAP administrative record, every CENTCOM video), so their first 140 characters match.
- **Code:** `models.py:53-54` (hash of `raw_text`), `sources/warufo.py:93,111` (truncated description becomes `raw_text`), `store.py:149` (`get_analysis_by_hash`), `analyzer.py:186` (reuse by hash alone).
- **Reproduction:** `docs/audit/artifacts/replay_before.py` runs the original `_analyze_items` on the real catalog entries for 22 documents of Releases 06 to 08, with an offline stand-in model that only echoes the prompt it receives. Result: **22 items, 5 distinct summaries.** The groups match your reports exactly:

  | Group sharing one summary | Your report |
  |---------------------------|-------------|
  | D117, D129, D130, D138, D150, D153 | Release 06, D117–D153 |
  | D155, D189, D190, D191 | Release 07 (Saudi Arabia D155) and Release 08 (D189–D205 reusing D190) |
  | D174, D172 | Release 07 BAASS entries, and D172 itself |
  | D182, D183, D184, D185, D186, D187, D188 | Release 08 D182–D188 (D183 Reid request and D185 DIA assessment included) |
  | PR166, PR168, PR169 | Release 08 PR166/168/169 |

  `docs/audit/artifacts/baseline_release05_replay.json` shows the same defect on the stored database for Release 05: 41 items, 22 distinct summaries, 19 items with no analysis of their own (PR117–PR122/PR134/PR136/PR142/PR149 share one; PR123–PR127 another; FBI D032/D033/D037; D038/D039/D041/D042; DOS D001/D002).
- **Fix:** results are keyed by `(release URL, input fingerprint)` in `analyzer.input_fingerprint` and `store.get_analysis`. The fingerprint covers document identity, URL, title, source text hash, coverage, pages supplied, prompt version, provider, model and generation settings. There is no lookup by text alone. Old rows have no fingerprint and are never reused.
- **Tests:** `test_replay.py::test_root_cause_shared_catalog_prefix_means_identical_hash_before_acquisition`, `::test_identical_text_under_different_document_ids_never_shares_a_summary`, `::test_changed_text_prompt_or_model_do_not_reuse_incompatible_analysis`. Restoring the original cross-URL hash lookup (mutation check) fails four tests.

### F2. Model input never contained document text (Critical, Confirmed)

- **Impact:** summaries describe the catalog blurb, not the document. D172 (538 PDF pages) received a generic summary and misses everything on PDF pages 478, 484 and 485.
- **Mechanism:** `warufo` supplies only the truncated catalog text. The `war_gov` path would read pages 1 to 25 and cut to 12,000 characters (`sources/war_gov.py:28`, `analyzer.py:200`), and that path is blocked by the 403.
  Even if it worked, the proposals on D172 sit at PDF pages 478 to 485, far outside any prefix. The test `test_a_prefix_cut_cannot_see_the_strategic_plan` demonstrates this on the real OCR text (PDF p.484 is printed p.478).
- **Fix (`documents.py`, `longdoc.py`):**
  - Source chain: origin PDF (validated: a 403, an HTML block page, a non-PDF, an unreadable file, or a scan with no text layer is a failure and the chain continues to archive OCR) → archive mirror OCR of the same file, found by document code with a title identity check, and ignoring the archive's own commentary → full catalog description → truncated catalog text. Every attempt is recorded with status, content type, size and sha256.
  - Text is stored with `[[PDF p.N | printed p.M]]` tags. Forged tags in source text are neutralized.
  - Long documents use stratified page selection (head, tail, headings, and pages scored on a weighted lexicon) within a 60,000-character budget. Deterministic key passages are extracted across all pages, with a wording cue (proposal or plan, recorded account, literature review, unclassified statement). Unexamined pages are listed in the report.
- **Verified on D172:** pages 478, 484 and 485 are in the model input; 507 text pages are listed as not examined; the page 484 passages are tagged proposal or plan with printed p.478 (`test_longdoc.py`, and `replay_after.py`).

### F3. Reports claim analysis that did not happen (High, Confirmed)

- **Impact:** Release 05 is headed "Primary Document Analysis" and states **41/41** items analyzed, although all 41 were catalog descriptions after HTTP 403. The same template produces "14/14" for Release 08.
- **Code:** `templates/report.md.j2:28,35`. Retrieval errors never reach the report (`http.py:17-42` raises, `war_gov.py:52` swallows).
- **Evidence:** `docs/audit/artifacts/baseline_release05_render.md` (original template over stored Release 05 data).
- **Fix:** each item has a coverage class (`full_text`, `partial_text`, `catalog_only`, `unavailable`) and a recorded access trail. The heading, the methodology table and the executive summary state counts by class. Catalog-only items get a deterministic entry that says "Catalog description only (document text not examined)" and no model call is made.

### F4. Wrong summaries persist (High, Confirmed)

- `pipeline._analyze_items` and `cli.check` serve any stored row for a known URL (`cli.py:85-99`), and `check` filters known URLs out entirely (`cli.py:71-72`). A wrong row therefore survives every later run.
- **Fix:** both shortcuts are removed. Reuse happens only inside `summarize_release`, on the fingerprint, which covers the exact model input (catalog date, publisher, description, pre-classification and page selection). A catalog-only or unavailable result never replaces a stored document-text analysis for the same URL, and failed results are never stored. `check` runs the same acquisition path as the release report, and `check --new-only` skips only items whose exact input has a valid stored analysis (a dry run acquires source text, network reads only, so it computes the same key as a real run; no model calls). `Store` migrates additively (new columns, `release_membership` table) and leaves old rows untouched.

### F5. Numeric novelty as evidence strength (High, Confirmed)

- The prompt (`analyzer.py:16-60`) scores 1 to 10, with the top band described as "Confirmed evidence of non-human technology". Scores are averaged in the report header, ranked into "High signal" and "Top signal" groups, and used to order the synthesis input.
  A score computed from a catalog blurb therefore reads as a measure of evidential weight.
- **Fix:** no numeric score is produced or shown. Reports show three separate labels: coverage, catalog newness (the document ID already appears in another stored release, computed from the `release_membership` table) and a short relevance note. Legitimate repeats keep their release membership but are labelled as re-listings and are not counted as independent evidence (`quality.count_independent_documents`). `novelty_score` stays in the schema only so old rows load.

### F6. OpenAI path drops the system prompt (Medium, Confirmed)

- `_openai_summarize` sends one `input=prompt` and no instructions (`analyzer.py:165-175`), so the background and instructions in `SYSTEM_PROMPT` reach only the Anthropic path. No temperature or generation settings are recorded.
- **Fix:** one `_call_model` for both providers with `instructions=SYSTEM_PROMPT` (OpenAI) or a system block (Anthropic), temperature 0, JSON output, two attempts, and recorded `generation_settings`, `prompt_version` (`2026-11-evidence-v2`), provider and model on every result.

### F7. Silent JSON-parse fallback (Medium, Confirmed)

- A reply that is not valid JSON becomes `summary = text[:300]`, `novelty_score = 5`, `reasoning = "Fallback parse path used."` (`analyzer.py:103-116`). Prose is promoted to a result and a mid-scale score.
- **Fix:** an unparseable reply, or a missing, blank or non-text `summary`, produces a visible failed result with a flag. Failed results are never cached, are reported as `unavailable` coverage (the model examined nothing, even when text was retrieved), and stay eligible for retry in the weekly digest.

### F8. Synthesis (Medium, Supported)

- The synthesis prompt carries no glossary, so "DoW" is expanded from the model's guess ("Department of the Workforce" in Release 06, "Department of the Navy" in Release 08). The correct expansion appears only in `SYSTEM_PROMPT`, and the synthesis call does not send it (`analyzer.py:254-300`).
  The synthesis also sees only `ranked[:40]` by novelty, and nothing checks that cited IDs exist.
- **Status:** the missing glossary and the 40-item cut are confirmed from code. The exact wrong expansions in your emailed reports could not be reproduced because the emailed text for Releases 06 to 08 and the model are unavailable here.
- **Fix:** `quality.AGENCY_GLOSSARY` is put into the synthesis prompt, computed facts (counts, coverage, agencies) are supplied rather than asked for, and the output is validated. Unknown IDs drop the finding, as does a finding with no cited ID or one resting on a document whose text was not examined or that was not shown to the model, wrong expansions are scrubbed to "Department of War (DoW)", and both are listed as warnings (`test_quality.py::test_synthesis_is_validated_against_the_runs_records`).

### F9. Delivery integrity (Medium, Confirmed)

- A fresh `watch` mails the string it rendered. `send-report` and `backfill-email` read whatever file is on disk, with no check that it is the run you intended (`pipeline.py:259-272`). Nothing ties a report to its run.
- **Fix:** each report ends with a deterministic run id. `build_delivery_payload` is built from the same string written to disk. `validate_report_file` checks filename, title, state run id and the content digest recorded at generation before any send, and refuses on mismatch (a report edited after generation is refused even when its run id is intact). Reports written before this change carry no run id and are accepted with a warning.

### F10. Failure isolation and quality gate (Medium, Confirmed)

- `_analyze_items` has no per-item error handling, so one exception ends the whole run. No check compares summaries across items.
- **Fix:** per-item failure isolation (a failed item gets a visible failed record), and `quality.check_items` runs on every report and renders a Quality Checks section. It reports an error for an identical summary on different source text and for a summary that names another document, and a warning for identical source text and near-duplicate summaries.

### F11. Interpretation beyond the evidence (Low, Supported)

- The original prompts and template do not separate accounts from facts, proposals from completed work, or "unidentified" from any origin claim. News findings are written as "no evidence found" without stating the query, window or count.
- **Fix:** the new system prompt requires claim types (administrative, recorded account, proposal, finding, literature review) with page citations. The report states that archive publication is not endorsement and that re-listing or news about the same source is not independent corroboration. News scope (query, number fetched, number analyzed, errors) is printed next to any "no items" statement.
  This part rests on prompt and template wording; model compliance with it needs a live evaluation (section 5).

## 3. Hypotheses rejected

- **Async reordering or result misalignment:** the analysis loop is synchronous and joins by object. Covered by `test_shuffled_order_retry_and_one_failure_do_not_misassign_neighbours`.
- **Anthropic prompt caching leaking content between items:** the cache block holds only the system prompt.
- **Shared loop variable in the pipeline:** none found, and the shuffled-order test passes.
- **Delivery sending a different report from the one generated by `watch`:** `watch` mails the rendered string. The delivery risk is limited to `send-report` and backfill (F9).

## 4. How each reported symptom maps to a cause

| Symptom | Cause |
|---------|-------|
| Release 06 D117–D153 identical | F1 |
| Release 07 BAASS and Saudi D155 reuse | F1 (and F4 across releases) |
| Release 08 D182–D188, D189–D205, PR166/168/169 reuse | F1 |
| D183 request vs D185 assessment merged | F1, then F2 prevents them being told apart even without the cache |
| "DoW" expanded wrongly | F8 |
| D172 generic summary, novelty 3/10, late sections missing | F2, F5 |
| Release 05 labelled primary analysis | F3 |
| Accounts as facts, proposals as activity, endorsement, corroboration, novelty as strength, unscoped "no evidence" | F5, F11 |

## 5. Limits and unresolved items

- **Live model quality is not evaluated.** No API key was available. All replays use offline stand-ins that are labelled in each script. They show which text reaches the model, how results are attributed and how reports are labelled. They do not show how well a real model summarizes it, or whether it follows the claim-type rules.
  Run one bounded live pass (suggested: Release 08, `temperature 0`, recorded settings) before trusting prose quality.
- **Production artifacts for Releases 06 to 08** (emailed text, production database) are not in this repository. Their collision groups are reproduced from real catalog inputs, not read from those artifacts.
- **No OCR engine.** A scanned PDF with no archive OCR stays `unavailable` or `catalog_only`.
- **Documents with identical truncated catalog text and no page text** remain indistinguishable. They are disclosed as warnings, not hidden.
- **Agency authorship** (for example the issuing office within DoW) is not extracted. The report labels the catalog bucket ("Published by (catalog bucket)").
- **PDF validation** is tested against a synthetic generated PDF, not a real war.gov file, which cannot currently be fetched.
- **Unrelated deprecation:** `release_watch.iso_now` uses `datetime.utcnow` (warning only; not changed).

## 6. Operational recommendations

**Regression detection**

- `pytest` already runs in CI (`.github/workflows/ci.yml`). The replay suite is offline and fast (about 1 second). Keep it as a required check.
- Treat any *error* in a report's Quality Checks section as a hold. The report is still written, but do not send it until a person has looked. Warnings (identical source text, catalog-only items) are expected for catalog-only runs.
- Compare run ids and coverage counts between a dry run and the scheduled run before enabling mail on a new release.

**Cache invalidation**

- No deletion is required. Existing `analyses` rows have no input fingerprint and are never reused, so every item is re-analyzed on the next run. `.uap_signal.db` can stay as is.
- A change to the prompt version, model, provider, generation settings, source text, coverage or pages supplied changes the fingerprint and forces a new analysis. Bump `PROMPT_VERSION` in `analyzer.py` whenever the prompt changes.
- Failed results are not cached.

**Reports to regenerate (explicit later action; nothing was regenerated here)**

| Report | Action |
|--------|--------|
| Release 06, 07, 08 | Regenerate. The collision groups above affect these directly. |
| Release 05 | Regenerate. 19 of 41 items borrowed a sibling's summary, and the heading overstated the analysis. |
| Releases 01 to 04 | Check with a dry run (`uap-signal watch --dry-run --force-release NN`) and read the Quality Checks section before deciding. The written reports show no repeated summaries among the entries they render (13, 4, 7 and 6 entries), but they render a subset of the release (Release 04 states 40/40 analyzed) and Release 05 shows the same pattern: 7 rendered entries while 19 of its 41 items had borrowed summaries. The local database holds only Release 05 and news items, so Releases 01 to 04 could not be audited at item level. They used the same hash cache, and they carry the same "Primary Document Analysis" heading and count claim. |
| All reports before this change | They carry no run id. `send-report` will accept them with a warning. Regenerated reports end with one. |

**Regeneration procedure (when you decide to do it)**

1. `uap-signal watch --dry-run --force-release 08` (outbound mail disabled) and read the Quality Checks section.
2. Run once with a live model on a bounded set, record `prompt_version`, provider, model and generation settings (they are stored on every result).
3. Review the D172 entry for pages 478, 484 and 485 and check the claim types by eye.
4. Only then use `send-report`, which validates the file against state.

**Deployment note:** the daily workflow commits `state/`. The new `run_id` and `report_sha256` fields in `state/` are additive and old state files load unchanged.
