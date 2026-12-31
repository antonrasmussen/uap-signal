# Writing a case file

Case files live in `cases/<slug>.json`. The site publishes a case only when `reviewed_by` and `reviewed_on` are set.

## Required fields

- `slug`, `title`, `hook`, `date_of_event`, `place`, `release_ids`
- `status`: `explained_by_investigators`, `explanation_proposed`, `still_open`, or `not_enough_information`
- `status_citation`: a document ID and PDF pages the report says were examined
- `what_was_reported`, `what_investigators_concluded`, `what_is_still_open`, `where_accounts_disagree`
- `evidence`: each row needs a statement, document ID, examined PDF pages, and claim type
- `privacy_notes`

The story before the evidence section must be 150 to 300 words. Expand acronyms on first use.

## Rules

- Status follows the file's conclusion, with a page cite.
- Unidentified is not a finding of extraterrestrial origin.
- Officials acting in their role and public figures may be named. Everyone else is "a witness" or "a government employee".
- No street addresses.
- Hold a case if the scans have not been checked and the files disagree.

See `cases/POLICY.md`. Rebuild with `python dashboard/build.py`. Citation checks run only after both `reviewed_by` and `reviewed_on` are set. After that, a bad page cite fails the build.
