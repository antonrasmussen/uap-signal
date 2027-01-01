# Launch check

Do not invite outside readers until all of these are true:

- Two clean weekly digest runs have completed on `main` after digest safety landed.
- All nine overviews pass validation or show a correction note.
- Five reviewed cases are live.
- Unsubscribe works on a real Buttondown issue.
- Operator mail cannot reach the reader audience.
- Link previews work for a case page.
- The issue has been read on a phone.
- A postal address and corrections contact are set.

These items still need a live run or an owner action:

- Merge the stacked pull requests, starting with digest safety, before the next Friday reader issue.
- Supply `POSTAL_ADDRESS`, `CORRECTIONS_CONTACT`, `READER_AUDIENCE`, and `BUTTONDOWN_API_KEY`.
- Create the GitHub environment `reader-approval`, add at least one required reviewer, and confirm that a Reader Issue run waits for approval. If a second reviewer is available, also enable Prevent self-review and disable administrator bypass. Do not enable self-review prevention when the owner is the only reviewer.
- Preview a real email on a phone.
- Confirm unsubscribe on that email.
