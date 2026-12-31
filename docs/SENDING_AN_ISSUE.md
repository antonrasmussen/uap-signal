# Sending a reader issue

The weekly workflow drafts an issue and stops. It does not send reader mail.

## Draft

Set `POSTAL_ADDRESS` and `CORRECTIONS_CONTACT` before drafting. The draft writes those values into the issue text. A draft created without the postal address cannot be sent later just because the secret is set; draft it again after the address is configured.

```bash
uap-signal issue draft --date 2027-01-04
```

This writes `issues/2027-01-04.json`, the email HTML, and `dashboard/issue/2027-01-04.html`. A quiet week still produces a short case-led issue. The command only writes local files.

Commit and push those issue files to `main`, then wait until Pages publishes `https://antonrasmussen.com/uap-signal/issue/2027-01-04.html`. The Reader Issue workflow checks out `main`, so an uncommitted draft cannot be approved there.

## Approve and send

1. Read the draft against the case pages.
2. Confirm the issue URL returns 200 after Pages deploys.
3. Approve:

```bash
uap-signal issue approve --date 2027-01-04 --approved-by "Your Name"
```

4. Send only after `POSTAL_ADDRESS`, `READER_AUDIENCE`, and `BUTTONDOWN_API_KEY` are set:

```bash
uap-signal issue send --date 2027-01-04
```

Send fails closed if the draft is unapproved, the issue page is missing, the live URL does not return 200, the reader audience is unset or reuses an operator address, the postal address is missing, or the drafted text does not contain the current postal address.

The GitHub workflow **Reader Issue** does the same steps behind the `reader-approval` environment.

Operator digest, heartbeat, reports, and alerts stay on the operator address. They do not go to readers.

Buttondown's pricing page, checked on 2026-12-29, lists the first 100 subscribers as free. Confirm the current price before inviting more readers.
