# Sending a reader issue

The Friday workflow drafts and publishes an issue, then stops. It does not send reader mail. Approve and send only after you have read that draft.

Use either the local commands below or the GitHub workflow **Reader Issue** for a given issue, not both. The local commands do not use the `reader-approval` environment. Only the repository owner may approve and send with those local commands.

## Draft

Set `POSTAL_ADDRESS` and `CORRECTIONS_CONTACT` before drafting. The draft writes those values into the issue text. A draft created without the postal address cannot be sent later just because the secret is set; draft it again after the address is configured.

```bash
uap-signal issue draft --date 2027-01-01
```

This writes `issues/2027-01-01.md`, `issues/2027-01-01.json`, the email HTML in `issues/2027-01-01.html`, and `dashboard/issue/2027-01-01.html`. Approval reads the Markdown file. A quiet week still produces a short case-led issue. The command only writes local files.

Commit and push those issue files to `main`, then wait until Pages publishes `https://antonrasmussen.com/uap-signal/issue/2027-01-01.html`. The Reader Issue workflow checks out `main`, so an uncommitted draft cannot be approved there.

## Approve and send

1. Read the draft against the case pages.
2. Confirm the issue URL returns 200 after Pages deploys.
3. Approve:

```bash
uap-signal issue approve --date 2027-01-01 --approved-by "Your Name"
```

Approval rewrites `issues/2027-01-01.json` and `dashboard/issue/2027-01-01.html`. Commit and push those files to `main`, then wait until the live page shows the approved text. Send checks that live page.

4. Send only after `POSTAL_ADDRESS`, `READER_AUDIENCE`, and `BUTTONDOWN_API_KEY` are set:

```bash
uap-signal issue send --date 2027-01-01
```

Send fails closed if the draft is unapproved, the issue page is missing, the live URL does not return 200, the reader audience is unset or reuses an operator address, the postal address is missing, or the drafted text does not contain the current postal address.

After a local send, commit and push the changed `issues/2027-01-01.*` files and `dashboard/issues.html` to `main`. Do the same if the command fails after contacting Buttondown: `provider_attempted` is what blocks a second send, and it is written only in the local checkout until those files reach `main`.

The GitHub workflow **Reader Issue** does the same steps behind the `reader-approval` environment. That environment pauses the run only when it has a required reviewer.

Operator digest, heartbeat, reports, and alerts stay on the operator address. They do not go to readers.

Buttondown's pricing page, checked on 2026-12-29, lists the first 100 subscribers as free. Confirm the current price before inviting more readers.
