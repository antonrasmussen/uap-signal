# Adding research

## Books

Edit or add a JSON file in `research/books/`. The filename must match the slug. Keep `reading_status` as `planned` unless a later status is deliberately published. Record a source URL for title, authors, and first publication. Leave the owner's edition unconfirmed until the owner confirms it.

## Papers

Add a JSON file in `research/papers/`. Open the PubMed or DOI record first. Mark `review_status` as `abstract_only` or `full_text_read`.

## Field notes

Drafts stay in the private workspace:

```bash
uap-signal research field-note was-it-responding --title "Was It Responding?"
```

Publish only after the owner rewrites and approves:

```bash
uap-signal research publish was-it-responding --approved-by "Owner"
```

The build fails if a note in `research/notes/` is not marked published with `approved_by` and `approved_on`.

## Claims and connections

```bash
uap-signal research add-claim washington-radar-returns --statement "..." --reported "..." --source doc:DOW-UAP-D216 --locator "PDF p.2" --evidence-type instrumental_observation --lineage lineage:washington-july-1952-air-force
uap-signal research connect --from case:washington-1952 --type references --to doc:DOW-UAP-D265 --rationale "..." --locator "PDF p.117"
uap-signal research validate
uap-signal research build
```

Cite only pages that were examined. Do not invent quotations, page numbers, or editions.
