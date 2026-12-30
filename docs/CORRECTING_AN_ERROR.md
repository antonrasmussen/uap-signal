# Correcting an error

## Overview error

Do not hand-edit `reports/`. Rebuild only the overview:

```bash
uap-signal correct-overview 09
```

The command rewrites the overview from the committed per-document records, adds a correction note, writes a new run id, and updates `report_sha256`. Then rebuild the site:

```bash
python dashboard/build.py
```

## Case error

Edit the case JSON, set `reviewed_by` and `reviewed_on` again, and rebuild. A citation to a page the report did not examine fails the build.

## Site display

Reports stay unedited except through the overview command. The site display withholds street addresses and the private names listed in `dashboard/display.py`. The source link still opens the released file.
