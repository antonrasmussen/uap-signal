# Before/after replay comparison

Everything below is produced by scripts in `docs/audit/artifacts/` and can be re-run offline:

```bash
git archive HEAD | tar -x -C /tmp/uapaudit/old          # original code, read-only export
PYTHONPATH=/tmp/uapaudit/old/src .venv/bin/python docs/audit/artifacts/replay_before.py
.venv/bin/python docs/audit/artifacts/replay_after.py
.venv/bin/python docs/audit/artifacts/replay_metrics.py
```

**Inputs.** Real catalog entries and real archive OCR text for 22 documents from Releases 06 to 08 (`tests/fixtures/replay/archive_excerpts.json`). The original code is fed what its `warufo` source actually stored: the 140-character catalog text. The revised code runs the new acquisition chain against a fake network that serves the archive catalog and mirror pages from the fixtures and answers origin PDFs with a 403 block page.
D172 is padded to its real 538 pages with synthetic filler. Only PDF pages 1–4, 470–491 and 537–538 are real text.
Items with no page text in the fixtures stay catalog-only, and the report says so.

**Stand-ins (labelled in each script).** No API key was available, so no live model ran. Before and after both use deterministic offline stand-ins that echo the first sentence of the source they are given. Differences in the tables below come from what the pipeline feeds the model and how it attributes results. They say nothing about the quality of real model prose.

## 1. Headline numbers

| Measure | Before (original code) | After (revised code) |
|---------|-----------------------|----------------------|
| Items replayed (Releases 06–08 subset) | 22 | 22 |
| Distinct summaries | **5** | **22** |
| Items sharing a summary with another document | **22 of 22** | **0** |
| Summaries that name a different document's ID | **17** | **0** |
| Items whose document text reached the model | 0 | 12 of 22 (6 of 14 in Release 08; 5 full text, 1 partial) |
| Release 08 report says | "**14/14** Release 08 items" analyzed | "5 full text, 1 partial text, 8 catalog description only, 0 unavailable" |
| Numeric novelty scores shown | 14 | 0 |
| Model claims without a page citation | not applicable (no claims) | 0 of 13 |
| Claims citing a page that was not supplied | not applicable | 0 of 13 |
| Heading ID differs from link ID | 0 | 0 |
| Items with source access status in the report | 0 | 14 of 14 |
| Quality Checks in the report | none | present; none triggered on this run |

The original code reproduces every collision group you reported:

| Shared summary (before) | Documents |
|-------------------------|-----------|
| D117's | D117, D129, D130, D138, D150, D153 |
| D155's | D155, D189, D190, D191 |
| D174's | D174, D172 |
| D182's | D182, D183, D184, D185, D186, D187, D188 |
| PR166's | PR166, PR168, PR169 |

## 2. Rendered sections, Release 08

### D183 and D185 (Reid request vs DIA assessment)

**Before** (`replay_before_release08.md`):

```markdown
#### DOW-UAP-D183-Correspondence from Senator Harry Reid, June 2009
- **Agency:** DoW | **Novelty:** 6/10
- DOW-UAP-D182, AAWSAP Statement of Work, August 2008: This document is an administrative or programmatic record related to the Advanced Aerospace Weapon System Applications Program (AAWSAP), a D…

#### DOW-UAP-D185, Review of AAWSAP Special Access Program Request, November 2009
- **Agency:** DoW | **Novelty:** 6/10
- DOW-UAP-D182, AAWSAP Statement of Work, August 2008: This document is an administrative or programmatic record related to the Advanced Aerospace Weapon System Applications Program (AAWSAP), a D…
```

**After** (`replay_after_release08.md`; the summary prose is the stand-in's first-sentence echo):

```markdown
#### DOW-UAP-D183 — Correspondence from Senator Harry Reid, June 2009
- **Document ID:** DOW-UAP-D183 | **Published by (catalog bucket):** Department of War | **Coverage:** full text
- **Source access:** archive mirror ocr; status text extracted; original file: blocked http 403 (HTTP 403)
- **Pages examined:** 4 page(s) with text supplied to the analysis (1-4)
- **Summary:** DOW-UAP-D183: per the supplied text, HARRY REID NEVADA MAJORITY LEADER United States Senate WASHINGTON.
- **Attributed claims (page-cited):**
  - [administrative] HARRY REID NEVADA MAJORITY LEADER United States Senate WASHINGTON. (PDF p.1)

#### DOW-UAP-D185 — Review of AAWSAP Special Access Program Request, November 2009
- **Document ID:** DOW-UAP-D185 | **Published by (catalog bucket):** Department of War | **Coverage:** full text
- **Source access:** archive mirror ocr; status text extracted; original file: blocked http 403 (HTTP 403)
- **Pages examined:** 3 page(s) with text supplied to the analysis (1-3)
- **Summary:** DOW-UAP-D185: per the supplied text, UNCLASSIFIED/4949- DEFENSE INTELLIGENCE AGENCY WASHINGTON, D.C.
```

D183 and D185 now come from their own pages (the test `test_d182_d183_d185_keep_their_separate_subjects_and_positions` also asserts that D183's prompt holds the Reid letter without DIA's finding, and that D185's prompt holds the finding without D182's solicitation text).

### D172 (BAASS Ten-Month Report, 538 PDF pages)

**Before:**

```markdown
#### DOW-UAP-D172, BAASS Ten-Month Report, July 2009
- **Agency:** DoW | **Novelty:** 6/10
- DOW-UAP-D174, Utah Ranch Investigation Report, April 2010: This document is an administrative, programmatic, or contractor-produced record related to the Advanced Aerospace Weapon System Applications…
```

(D174's summary under D172's heading. The original code read 0 pages of the report.)

**After** (excerpt, same file; claims line is from the stand-in, the key passages are deterministic extractions):

```markdown
#### DOW-UAP-D172 — BAASS Ten-Month Report, July 2009
- **Document ID:** DOW-UAP-D172 | ... | **Coverage:** partial text
- **Pages examined:** 26 page(s) with text supplied to the analysis (3, 5-6, 470-478, 480-481, 483-491, 534-536); text pages not examined: 7-469, 479, 482, 492-533
- **Attributed claims (page-cited):**
  - [proposal] The plan proposes deploying psychics on the ranch. (PDF p.484)
- **Key passages found in the text (page-referenced; the cue describes wording, not truth):**
  - PDF p.478 (printed p.472) [proposal or plan]: “SECTION 3 BAASS STRATEGIC PLAN FOR 2010 (1) Utah Ranch Consciousness Research Initiative ...”
  - PDF p.483 (printed p.477) [unclassified statement]: “... Remote Viewing Program Of significance with regard to potential application of RV talents to BAASS requirements ...”
  - PDF p.484 (printed p.478) [proposal or plan]: “... it is recommended that negotiation toward the establishment of such a program be pursued. ... Psychics and Sensitives Given that the ranch is a possible laboratory ...”
  - PDF p.484 (printed p.478) [proposal or plan]: “Only previously calibrated intuitives, sensitives and psychics will be installed on the property.”
- **Limits:** pages with text not examined by the model: 7-469, 479, 482, 492-533; text is machine OCR from the archive; the scan is the record; 5 of 538 pages have no extractable text: 1-2, 4, 537-538
```

The three late sections you named:

| PDF page | Before | After |
|----------|--------|-------|
| 478 (Utah Ranch Consciousness Research Initiative) | not read | in model input; key passage cited (proposal or plan) |
| 484 (printed 478; remote viewing program, psychics and sensitives) | not read | in model input; key passage cited twice; claim cited, typed `proposal` |
| 485 | not read | in model input; no key passage matched |

The proposal status is explicit: the passages describe a plan and a recommendation, not completed activity.
The entry also states that 507 text pages were not examined and that coverage is partial.

### Catalog-only items

Items whose text could not be obtained (for example D184, D186, D187, D189, D191, PR166, PR168 and PR169 in this replay) are rendered under their own heading, "Catalog description only — document text NOT examined (8)". Each entry repeats the publisher's description with the access trail (`catalog full description; status blocked http 403; original file: blocked http 403`) and no model call is made.
PR166, PR168 and PR169 now show their own descriptions (20, 54 and 13 seconds of footage, 2020, 2026 and 2023) instead of one shared description.

## 3. Replay scenarios and the tests that cover them

| # | Scenario | Test(s) |
|---|----------|---------|
| 1 | Different technical papers (D117 vs D150) | `test_replay.py::test_d117_and_d150_receive_distinct_source_supported_summaries`, `::test_root_cause_shared_catalog_prefix_means_identical_hash_before_acquisition` |
| 2 | D182 / D183 / D185 positions | `test_replay.py::test_d182_d183_d185_keep_their_separate_subjects_and_positions` |
| 3 | D172 late sections, page references, proposal status | `test_longdoc.py` (all 8), `::test_pipeline_gives_the_model_late_pages_and_labels_coverage_partial`, `::test_rendered_report_shows_late_findings_with_pdf_and_printed_pages` |
| 4 | Retrieval failure: 403, HTML block page, missing extraction | `test_documents.py` (13 tests, including `test_heading_and_counts_reflect_retrieval_failure`) |
| 5 | Shuffled order, retries, one failed item | `test_replay.py::test_shuffled_order_retry_and_one_failure_do_not_misassign_neighbours`, `::test_a_result_cannot_be_attached_to_a_different_document` |
| 6 | Cache hit vs materially changed inputs | `test_replay.py::test_unchanged_inputs_reuse_valid_results`, `::test_changed_text_prompt_or_model_do_not_reuse_incompatible_analysis`, `::test_identical_text_under_different_document_ids_never_shares_a_summary`, `::test_rows_from_the_old_schema_are_never_reused_and_the_database_migrates` |
| 7 | Legitimate duplicates keep membership, are not independent evidence | `test_replay.py::test_re_released_document_keeps_membership_without_counting_as_independent`, `::test_news_coverage_is_labelled_secondary_not_corroboration` |
| 8 | Report and delivery consistency | `test_replay.py::test_delivery_payload_is_the_run_that_was_rendered_and_recorded`, `::test_stale_or_foreign_report_files_are_refused`, `::test_legacy_reports_without_run_ids_are_still_sendable_with_a_warning` |
| 9 | Generalization (D188, other catalog-prefix IDs, geographic reports, Release 05 data) | `test_replay.py::test_d188_does_not_inherit_the_statement_of_work_summary`, `::test_other_ids_with_the_same_catalog_prefix_are_told_apart_by_their_full_descriptions`, `::test_geographically_distinct_reports_stay_distinct`, `::test_release_05_regression_no_item_borrows_a_siblings_summary` |
| – | Agency glossary, quality checks, synthesis validation | `test_quality.py` (8 tests) |

Suite status: 96 tests pass, `ruff check .` passes. A mutation check (reinstating the original cross-URL, text-only cache lookup) fails 4 of them (`test_heading_and_counts_reflect_retrieval_failure`, `test_changed_text_prompt_or_model_do_not_reuse_incompatible_analysis`, `test_identical_text_under_different_document_ids_never_shares_a_summary`, `test_release_05_regression_no_item_borrows_a_siblings_summary`), so the replay set detects the original defect.

## 4. Quality summary and how each measure was taken

| Measure | Before | After | How it was measured |
|---------|--------|-------|---------------------|
| **Attribution errors** (a summary that belongs to another document) | 22 of 22 replayed items share a summary; 17 summaries name another document's ID | 0 and 0 | `replay_metrics.py`: group items by identical summary text; scan each summary for document IDs other than its own. Release 05, from the stored database: 19 of 41 items had no analysis of their own (`baseline_release05_replay.json`). |
| **Source coverage** | Not recorded. Release 08 reported as 14/14 analyzed; Release 05 as 41/41; 0 items had document text | Release 08: 5 full, 1 partial, 8 catalog-only, 0 unavailable; every item lists its access trail | `coverage` and `access` fields on each result, counted in `replay_after.json`. |
| **Unsupported claims** | Not measurable: no claim records, no page references | 13 claims, 0 without a page, 0 citing a page that was not supplied. Claims that cite unsupplied pages are dropped and flagged. | Mechanical check in `replay_metrics.py` over `claims[].pages` against `examined_pages`; the drop rule is tested in `test_claims_citing_pages_never_supplied_are_dropped_and_flagged`. Claims in this replay come from the stand-in, so the figure shows the validation path works. It does not measure a real model's claims. |
| **Metadata consistency** | Heading ID matches link ID in 14 of 14 (the headings were right and the text under them was wrong) | 14 of 14; report, run id, file name and state agree; delivery refuses a mismatch | Regex check of rendered `####` headings against their source links; `validate_report_file` tests. Agency expansions are checked by `quality.find_bad_expansions` (tested on the two reported wrong expansions); the original wrong expansions could not be reproduced without the model and the emailed text. |
| **Missed findings** (D172 pages 478, 484, 485) | 0 of 3 pages examined | 3 of 3 in the model input; 2 of 3 with a cited key passage (478, 484); 1 of 3 with a cited claim (484, from the stand-in) | Page numbers checked against `examined_pages`, `passages[].pdf_page` and `claims[].pages` for D172 in `replay_after.json`. Page 485 contributes text to the input but no deterministic passage matched; the model could cite it. A live run will show whether it does. |

## 5. What this comparison does not show

- Summary prose quality, claim-type accuracy and instruction-following by a real model. Run one bounded live pass and review D172 by eye.
- Behavior on a real, fetchable war.gov PDF (the origin path is tested with a synthetic PDF and the 403 response shape that war.gov returns).
- Reports for Releases 06 to 08 as actually emailed. Those artifacts are not in this repository. The failures above are reproduced from the real catalog inputs.
