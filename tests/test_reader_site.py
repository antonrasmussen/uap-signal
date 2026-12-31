from pathlib import Path

from dashboard.build import main
from dashboard.check import check_site
from dashboard.display import pages_line, redact_display

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"


def test_pages_line_never_invents_total():
    assert pages_line({"pages_examined": 36, "coverage": "partial_text"}) == "Read 36 pages."
    assert pages_line({"pages_examined": 36, "total_pages": 538, "coverage": "partial_text"}) == "Read 36 of 538 pages."


def test_display_withholds_first_private_names_and_addresses():
    d192 = redact_display("Reinhold Oscar Schmidt reported a craft.", "DOW-UAP-D192")
    assert "Schmidt" not in d192
    d245 = redact_display("Observation from 10707 Amburst Avenue, Silver Springs Md.", "DOW-UAP-D245")
    assert "10707" not in d245
    roswell = redact_display("sitting on their porch at 105 South Penn.", "NARA-UAP-D002")
    assert "105 South Penn" not in roswell
    assert "3961 Langley Court" not in redact_display("Residence at 3961 Langley Court.")
    assert "1429 Bellaire Place" not in redact_display("Residence at 1429 Bellaire Place.")
    assert redact_display("1953 investigation led by Dr. Example") == "1953 investigation led by Dr. Example"
    assert redact_display("30 p.m. Guest speaker will be Dr. Smith") == "30 p.m. Guest speaker will be Dr. Smith"
    assert redact_display("20 NM SE of AVE") == "20 NM SE of AVE"


def test_reader_site_is_prerendered_and_checked():
    main()
    home = (DASH / "index.html").read_text(encoding="utf-8")
    assert "The ship on stilts" in home
    assert "chart.js" not in home.lower()
    case = (DASH / "case" / "kearney-1957.html").read_text(encoding="utf-8")
    assert "Explained by investigators" in case
    assert "document/dow-uap-d192.html" in case
    release = (DASH / "release-09.html").read_text(encoding="utf-8")
    assert 'id="dow-uap-d215"' in release
    assert "Summary" in release
    document = (DASH / "document" / "dow-uap-d192.html").read_text(encoding="utf-8")
    assert "Schmidt" not in document
    assert "Read 10 pages." in document
    d245 = (DASH / "document" / "dow-uap-d245.html").read_text(encoding="utf-8")
    assert "10707 Amburst" not in d245
    d237 = (DASH / "document" / "dow-uap-d237.html").read_text(encoding="utf-8")
    assert "3961 Langley Court" not in d237
    d249 = (DASH / "document" / "dow-uap-d249.html").read_text(encoding="utf-8")
    assert "1429 Bellaire Place" not in d249
    d021 = (DASH / "document" / "cia-uap-d021.html").read_text(encoding="utf-8")
    assert "1953 investigation led by Dr" in d021
    d003 = (DASH / "document" / "doe-uap-d003.html").read_text(encoding="utf-8")
    assert "Guest speaker will be Dr" in d003
    d012 = (DASH / "document" / "faa-uap-d012.html").read_text(encoding="utf-8")
    assert "20 NM SE of AVE" in d012
    search = (DASH / "data" / "search.json").read_text(encoding="utf-8")
    assert "FBI-UAP-D014" in search
    import json
    rows = {row["id"]: row for row in json.loads(search)}
    assert rows["FBI-UAP-D014"]["summary"]
    assert "O'Connor" not in d245
    gallery = (DASH / "reconstructions.html").read_text(encoding="utf-8")
    assert "Hypothetical reconstruction" in gallery
    case_bytes = (DASH / "case" / "kearney-1957.html").stat().st_size + (DASH / "assets" / "theme.css").stat().st_size
    assert case_bytes < 500_000
    assert check_site(DASH) == []
