from pathlib import Path

from dashboard.build import main
from dashboard.check import check_site

ROOT = Path(__file__).resolve().parents[1]


def test_ci_site_build_and_checker():
    main()
    assert check_site(ROOT / "dashboard") == []
    home = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert "UAP Signal" in home
    assert (ROOT / "dashboard" / "case" / "kearney-1957.html").is_file()
