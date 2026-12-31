import json
import shutil
from pathlib import Path

import pytest

from dashboard.build import attach_anchors, report_paths
from dashboard.cases import (
    CaseError,
    contains_street_address,
    publish_cases,
    reviewed_cases,
    validate_case,
)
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
        assert "document/" in page
        assert "https://www.war.gov/" in page or "warufo.com" in page
    assert "PDF p." in page


def test_street_check_covers_published_fields_and_dotted_suffix():
    docs = _documents()
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    case["hook"] = case["hook"] + " Meet at 123 Main St."
    with pytest.raises(CaseError, match="street address"):
        validate_case(case, docs)
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    case["evidence"][0]["statement"] = "The witness lived at 123 Main Street."
    with pytest.raises(CaseError, match="street address"):
        validate_case(case, docs)
    assert not contains_street_address("about 3 miles from the road")
    assert not contains_street_address("20 minutes along the lane")
    assert contains_street_address("123 main street")


def test_boolean_page_cite_fails_validation():
    docs = _documents()
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    case["evidence"][0]["pages"] = [True]
    with pytest.raises(CaseError, match="not an integer"):
        validate_case(case, docs)


def test_duplicate_listing_uses_examined_copy():
    docs = [
        {
            "listing_label": "FBI-UAP-D014",
            "release_id": "03",
            "coverage": "catalog_only",
            "pages_examined_pages": [],
            "pages_examined": 0,
            "source_url": "https://example.test/early.pdf",
            "anchor": "early",
        },
        {
            "listing_label": "FBI-UAP-D014",
            "release_id": "04",
            "coverage": "full_text",
            "pages_examined_pages": [1, 2, 3, 4, 5],
            "pages_examined": 5,
            "source_url": "https://example.test/later.pdf",
            "anchor": "later",
        },
    ]
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    case["status_citation"] = {"document_id": "FBI-UAP-D014", "pages": [1]}
    case["evidence"] = [
        {
            "statement": "The later listing was examined.",
            "document_id": "FBI-UAP-D014",
            "pages": [2],
            "claim_type": "finding",
        }
    ]
    case["release_ids"] = ["04"]
    validate_case(case, docs)
    from dashboard.cases import render_case_html

    page = render_case_html(case, docs)
    assert "document/fbi-uap-d014.html" in page
    assert "later.pdf#page=1" in page


def test_unsafe_source_url_is_not_linked():
    docs = _documents()
    case = json.loads((CASES / "kearney-1957.json").read_text(encoding="utf-8"))
    from dashboard.cases import render_case_html

    poisoned = []
    for doc in docs:
        row = dict(doc)
        if row["listing_label"] == "DOW-UAP-D192":
            row["source_url"] = "javascript:alert(1)"
        poisoned.append(row)
    page = render_case_html(case, poisoned)
    assert "javascript:" not in page
    assert "PDF p.10" in page


def test_unpublished_related_case_fails(tmp_path):
    docs = _documents()
    cases_dir = tmp_path / "cases"
    shutil.copytree(CASES, cases_dir)
    case = json.loads((cases_dir / "kearney-1957.json").read_text(encoding="utf-8"))
    case["related_cases"] = ["missing-case"]
    (cases_dir / "kearney-1957.json").write_text(json.dumps(case), encoding="utf-8")
    with pytest.raises(CaseError, match="related case"):
        reviewed_cases(cases_dir, docs)
