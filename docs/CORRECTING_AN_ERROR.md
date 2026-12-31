# Correcting an error

## Overview error

Do not hand-edit `reports/`. Rebuild only the overview. Replace `09` with the ID of the affected release:

```bash
uap-signal correct-overview 09
```

The command rewrites the overview from the committed per-document records, adds a correction note, writes a new run id, and updates `report_sha256`. Then rebuild the site:

```bash
python dashboard/build.py
```

Commit and push the corrected file in `reports/` and `state/releases.json` to `main`. After Pages finishes, check the live report page.

## Case error

Edit the case JSON, set `reviewed_by` and `reviewed_on` again, and rebuild. After both review fields are set, a citation to a page the report did not examine fails the build.

Commit and push the corrected `cases/<slug>.json` to `main`. After Pages finishes, check the live case page.

## Site display

Reports stay unedited except through the overview command. Rendered pages withhold street addresses and the private names listed in `dashboard/display.py`. That display redaction does not remove those values from the published release JSON in `dashboard/data/` or from the source files. The source link still opens the released file.
