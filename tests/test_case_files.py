import json
import shutil
from pathlib import Path

import pytest

from dashboard.build import attach_anchors, report_paths
from dashboard.cases import CaseError, publish_cases, reviewed_cases, validate_case
from dashboard.parser import parse_examined_pages, parse_report

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"


def _documents():
    docs = []
    for path in report_paths():
        release_id = path.name.split("release-")[1][:2]
        report = parse_report(path, release_id)
        used: set[str] = set()
        attach_anchors(report["documents"], used)
        docs.extend(report["documents"])
    return docs


def test_parse_examined_pages_reads_ranges_and_skips_page_s_token():
    line = (
        "25 page(s) with text supplied to the analysis "
        "(1-4, 6-8, 11); text pages not examined: 5, 9-10"
    )
    assert parse_examined_pages(line) == [1, 2, 3, 4, 6, 7, 8, 11]


def test_five_reviewed_cases_validate():
    docs = _documents()
    published = reviewed_cases(CASES, docs)
    assert [case["slug"] for case in published] == [
        "gemini-4",
        "kearney-1957",
        "puerto-rico-1964",
        "washington-1952",
        "white-sands-1957",
    ]


def test_bad_page_cite_fails_validation():
    docs = _documents()
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    case["evidence"][0]["pages"] = [99]
    with pytest.raises(CaseError, match="PDF p.99"):
        validate_case(case, docs)


def test_unreviewed_json_is_absent_from_the_site(tmp_path):
    docs = _documents()
    cases_dir = tmp_path / "cases"
    shutil.copytree(CASES, cases_dir)
    draft = json.loads((cases_dir / "kearney-1957.json").read_text(encoding="utf-8"))
    draft["slug"] = "draft-only"
    draft["reviewed_by"] = ""
    draft["reviewed_on"] = ""
    (cases_dir / "draft-only.json").write_text(json.dumps(draft), encoding="utf-8")

    dash = tmp_path / "dashboard"
    (dash / "data").mkdir(parents=True)
    published = publish_cases(cases_dir, dash, docs)
    slugs = {case["slug"] for case in published}
    assert "draft-only" not in slugs
    assert not (dash / "case" / "draft-only.html").exists()
    html = (dash / "case" / "kearney-1957.html").read_text(encoding="utf-8")
    assert "The ship on stilts" in html
    assert "Explained by investigators" in html
    assert "<script" not in html
    assert "Reinhold" not in html
    assert "Schmidt" not in html


def test_case_pages_render_without_javascript():
    docs = _documents()
    published = reviewed_cases(CASES, docs)
    assert len(published) == 5
    from dashboard.cases import render_case_html

    for case in published:
        page = render_case_html(case, docs)
        assert case["title"] in page
        assert "Evidence" in page
        assert "What was reported" in page
        assert "<script" not in page
        assert "https://www.war.gov/" in page or "warufo.com" in page
