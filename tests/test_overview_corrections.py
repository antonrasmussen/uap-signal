"""Overview checks against the known report failures, plus overview-only correction."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from dashboard.parser import parse_report
from uap_signal.correct_overview import correct_overview_file, replace_overview
from uap_signal.overview_check import check_overview, records_from_report_documents
from uap_signal.report import compute_correction_run_id, validate_report_file
from uap_signal.report_records import load_report_records
from uap_signal.state import load_release_state, save_release_state

ROOT = Path(__file__).resolve().parents[1]
REPORTS = {
    "01": ROOT / "reports" / "2026-05-08-pursue-release-01-report.md",
    "07": ROOT / "reports" / "2026-10-23-pursue-release-07-report.md",
    "09": ROOT / "reports" / "2026-12-11-pursue-release-09-report.md",
}

R07_BARE = (
    "DOW-UAP-D155, DOW-UAP-D156, DOW-UAP-D157, DOW-UAP-D158, DOW-UAP-D159, DOW-UAP-D160, "
    "DOW-UAP-D161, DOW-UAP-D162, DOW-UAP-D163, DOW-UAP-D164, DOW-UAP-D177, DOW-UAP-D178, "
    "DOW-UAP-D179, DOW-UAP-D181"
)
R09_RADAR = (
    "Numerous detailed eyewitness accounts from military and civilian observers describing luminous, "
    "fast-moving, and sometimes stationary objects with varying shapes and colors, often corroborated "
    "by radar data (DOW-UAP-D217, DOW-UAP-D218, DOW-UAP-D227, DOW-UAP-D250, DOW-UAP-D261)"
)
R09_D232 = (
    "Multiple coordinated radar and visual sightings over Washington, D.C. and nearby areas in July 1952, "
    "involving objects with unusual flight patterns and colors "
    "(DOW-UAP-D215, DOW-UAP-D216, DOW-UAP-D225, DOW-UAP-D232)"
)
R01_SUBSET = (
    "This PURSUE release report covers a subset of 80 documents out of 158 total items, focusing primarily "
    "on detailed U.S. military mission reports from the Department of War (DoW)."
)
R03_RANGE = (
    "Consistent multi-day observations of luminous orange and red orb-like UAP near a sensitive western "
    "U.S. national security site in October 2023 by federal law enforcement agents (DOW-UAP-D077 to DOW-UAP-D083)"
)


def _records(release_id: str):
    loaded = load_report_records(REPORTS[release_id])
    return loaded["records"], loaded["parsed"]["coverage"]


def test_release_07_bare_id_findings_rejected():
    records, counts = _records("07")
    issues = check_overview(
        executive_summary="This release lists historical reports.",
        key_findings=[R07_BARE],
        records=records,
        counts=counts,
        total=counts["total"],
    )
    assert any(i.code == "overview_not_a_sentence" for i in issues)


def test_release_09_radar_finding_rejected():
    records, counts = _records("09")
    issues = check_overview(
        executive_summary=R09_RADAR,
        key_findings=[R09_RADAR],
        records=records,
        counts=counts,
        total=counts["total"],
    )
    codes = {i.code for i in issues}
    assert "overview_unsupported_term" in codes
    assert "overview_quantifier_without_count" in codes


def test_release_09_d232_july_radar_rejected():
    records, counts = _records("09")
    issues = check_overview(
        executive_summary=R09_D232,
        key_findings=[R09_D232],
        records=records,
        counts=counts,
        total=counts["total"],
    )
    messages = " ".join(i.message for i in issues)
    assert any(i.code in {"overview_date_mismatch", "overview_unsupported_term"} for i in issues)
    assert "DOW-UAP-D232" in messages


def test_release_01_subset_of_80_rejected():
    records, counts = _records("01")
    issues = check_overview(
        executive_summary=R01_SUBSET,
        key_findings=[],
        records=records,
        counts=counts,
        total=counts["total"],
    )
    assert any(i.code == "overview_invented_count" for i in issues)


def test_finding_ranges_rejected():
    records, counts = _records("09")
    issues = check_overview(
        executive_summary="This overview stays with examined records.",
        key_findings=[R03_RANGE],
        records=records,
        counts=counts,
        total=counts["total"],
    )
    assert any(i.code == "overview_range_citation" for i in issues)


def test_quality_fails_when_overview_unchecked():
    records, counts = _records("09")
    issues = check_overview(
        executive_summary="This overview was skipped.",
        key_findings=[],
        records=records,
        counts=counts,
        total=counts["total"],
        overview_checked=False,
    )
    assert any(i.code == "overview_unchecked" for i in issues)


def test_correction_run_id_is_not_compute_run_id():
    previous = "7f43ca2fa717"
    corrected = compute_correction_run_id(previous, "new overview")
    assert corrected != previous
    assert len(corrected) == 12
    # compute_run_id needs items; the correction helper must not hash release/date/items only.
    assert corrected != compute_correction_run_id(previous, "different overview")


def test_correct_overview_rewrites_only_the_overview(tmp_path, settings):
    src = REPORTS["07"]
    original = src.read_text(encoding="utf-8")
    work = tmp_path / "reports"
    work.mkdir()
    report = work / src.name
    report.write_text(original, encoding="utf-8")
    settings.reports_dir = str(work)
    settings.state_dir = str(tmp_path / "state")
    Path(settings.state_dir).mkdir()
    state = load_release_state(ROOT / "state")
    save_release_state(settings.state_dir, state)

    document_marker = "#### DOW-UAP-D155 — Air Intelligence Information Report, Saudi Arabia, 1957"
    quality_marker = "## Quality Checks"
    news_marker = "## News Cycle"
    result = correct_overview_file(report, settings, correction_date=date(2026, 12, 29), use_model=False)
    updated = report.read_text(encoding="utf-8")
    assert "Corrected on 2026-12-29:" in updated
    assert document_marker in updated
    assert original.split(document_marker, 1)[1].split(quality_marker, 1)[0] == updated.split(document_marker, 1)[1].split(quality_marker, 1)[0]
    assert original.split(news_marker, 1)[1] == updated.split(news_marker, 1)[1]
    assert result["run_id"] != "d34cc84b5cc3"
    loaded = load_release_state(settings.state_dir)
    assert loaded.releases["07"].run_id == result["run_id"]
    assert loaded.releases["07"].report_sha256 == hashlib.sha256(updated.encode("utf-8")).hexdigest()
    errors, _warnings = validate_report_file(report, updated, loaded)
    assert errors == []
    parsed = parse_report(report, "07")
    records = records_from_report_documents(parsed["documents"])
    issues = check_overview(
        executive_summary=parsed["executive_summary"],
        key_findings=[f["text"] for f in parsed["key_findings"]],
        records=records,
        counts=parsed["coverage"],
        total=parsed["coverage"]["total"],
    )
    assert not [i for i in issues if i.severity == "error"]
    assert parsed["key_findings"]
    assert all(f["text"][0].isalpha() or f["document_ids"] for f in parsed["key_findings"])


def test_committed_overviews_pass_or_show_a_correction_note():
    for path in sorted((ROOT / "reports").glob("*-pursue-release-*-report.md")):
        text = path.read_text(encoding="utf-8")
        loaded = load_report_records(path)
        parsed = loaded["parsed"]
        issues = [
            i
            for i in check_overview(
                executive_summary=parsed["executive_summary"],
                key_findings=[f["text"] for f in parsed["key_findings"]],
                records=loaded["records"],
                counts=parsed["coverage"],
                total=parsed["coverage"]["total"],
            )
            if i.severity == "error"
        ]
        assert "Corrected on " in text
        assert issues == [], f"{path.name}: {[i.message for i in issues]}"


def test_replace_overview_keeps_computed_coverage_line():
    markdown = REPORTS["09"].read_text(encoding="utf-8")
    updated = replace_overview(
        markdown,
        summary="This corrected summary stays with the examined records.",
        findings=["DOW-UAP-D215 records visual and radar observations near Andrews. DOW-UAP-D215"],
        correction_note="Corrected on 2026-12-29: overview rebuilt.",
        run_id="aaaaaaaaaaaa",
    )
    assert "81 catalog records" in updated
    assert "Corrected on 2026-12-29" in updated
    assert "`aaaaaaaaaaaa`" in updated
    assert "often corroborated by radar data" not in updated
