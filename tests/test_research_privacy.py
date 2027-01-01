from pathlib import Path

from dashboard.build import main

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"


def test_private_marker_never_reaches_output(tmp_path, monkeypatch):
    marker = "PRIVATE-RESEARCH-MARKER-9f3c"
    private = tmp_path / "private-research"
    private.mkdir()
    (private / "secret.md").write_text(marker, encoding="utf-8")
    monkeypatch.setenv("UAP_RESEARCH_PRIVATE", str(private))
    main()
    for path in DASH.rglob("*"):
        if path.suffix in {".html", ".json", ".js", ".css"}:
            assert marker not in path.read_text(encoding="utf-8")
    public = (ROOT / "research").rglob("*")
    for path in public:
        if path.is_file():
            assert marker not in path.read_text(encoding="utf-8")
