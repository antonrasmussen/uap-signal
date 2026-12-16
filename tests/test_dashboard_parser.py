from pathlib import Path

import pytest

from dashboard.parser import (
    CATALOG_LINE,
    make_anchor,
    parse_catalog_year,
    parse_report,
    validate_newness,
    validate_publisher_counts,
)

ROOT = Path(__file__).resolve().parents[1]
R09 = ROOT / "reports" / "2026-12-11-pursue-release-09-report.md"
R01 = ROOT / "reports" / "2026-05-08-pursue-release-01-report.md"
R03 = ROOT / "reports" / "2026-06-15-pursue-release-03-report.md"
R04 = ROOT / "reports" / "2026-07-31-pursue-release-04-report.md"


def test_catalog_year_rules():
    assert parse_catalog_year("8/1/52") == 1952
    assert parse_catalog_year("October, 2023") == 2023
    assert parse_catalog_year("N/A") is None
    assert parse_catalog_year("1970s") is None


def test_parse_release_09_item_block():
    report = parse_report(R09, "09")
    assert report["coverage"]["total"] == 81
    d214 = next(d for d in report["documents"] if d["listing_label"] == "DOW-UAP-D214")
    assert d214["coverage"] == "partial_text"
    assert d214["catalog_year"] == 1952
    assert len(d214["claims"]) >= 1


def test_catalog_slug_label_release_01():
    report = parse_report(R01, "01")
    slug = next(d for d in report["documents"] if d["listing_label"].startswith("18_100754"))
    assert slug["coverage"] == "catalog_only"
    assert slug["publisher"] == "Department of War"


def test_fbi_uap_d014_repeat():
    r3 = parse_report(R03, "03")
    r4 = parse_report(R04, "04")
    d3 = next(d for d in r3["documents"] if d["listing_label"] == "FBI-UAP-D014")
    d4 = next(d for d in r4["documents"] if d["listing_label"] == "FBI-UAP-D014")
    assert d3["coverage"] == "catalog_only"
    assert d4["coverage"] == "full_text"
    assert "03" in d4["newness"]


def test_catalog_line_also_listed_outside_parens():
    line = (
        "- **FBI-UAP-D014** (Federal Bureau of Investigation; catalog date 10/10/74; Various)"
        "; also listed in release(s) 03: Catalog description only. "
        "([link](https://www.war.gov/example file.pdf))"
    )
    match = CATALOG_LINE.match(line)
    assert match is not None
    label, inner, also_listed, summary, url = match.groups()
    assert label == "FBI-UAP-D014"
    assert "Various" in inner
    assert also_listed.strip() == "03"
    assert summary.startswith("Catalog description only.")
    assert url.endswith("example file.pdf")


def test_anchor_unique():
    used: set[str] = set()
    a = make_anchor("18_100754_ General 1946-7_Vol_2", used)
    b = make_anchor("DOW-UAP-D003", used)
    assert a != b
    assert " " not in a


@pytest.mark.parametrize("path, rid, total", [
    (R01, "01", 158),
    (R09, "09", 81),
])
def test_all_nine_reports_load(path, rid, total):
    report = parse_report(path, rid)
    assert report["coverage"]["total"] == total


def test_unavailable_rows_can_account_for_publisher_shortfall():
    docs = [
        {"publisher": "Department of War"},
        {"publisher": ""},
    ]
    validate_publisher_counts(docs, {"Department of War": 2}, "10")


def test_publisher_excess_still_fails():
    docs = [
        {"publisher": "Department of War"},
        {"publisher": "Department of War"},
    ]
    with pytest.raises(ValueError, match="publisher Department of War"):
        validate_publisher_counts(docs, {"Department of War": 1, "FBI": 1}, "10")


def test_first_listing_allows_later_repeat():
    by_release = {
        "09": [{"listing_label": "DOW-UAP-D999", "release_id": "09", "newness": "first listing"}],
        "10": [{"listing_label": "DOW-UAP-D999", "release_id": "10", "newness": "already listed in release(s) 09"}],
    }
    by_label = {"DOW-UAP-D999": by_release["09"] + by_release["10"]}
    validate_newness(by_release, by_label)


def test_first_listing_rejects_earlier_repeat():
    by_release = {
        "08": [{"listing_label": "DOW-UAP-D999", "release_id": "08", "newness": "already listed in release(s) 09"}],
        "09": [{"listing_label": "DOW-UAP-D999", "release_id": "09", "newness": "first listing"}],
    }
    by_label = {"DOW-UAP-D999": by_release["08"] + by_release["09"]}
    with pytest.raises(ValueError, match="earlier release"):
        validate_newness(by_release, by_label)