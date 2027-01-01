from pathlib import Path

from typer.testing import CliRunner

from uap_signal import research_cli
from uap_signal.cli import app

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def test_validate_command():
    result = runner.invoke(app, ["research", "validate"])
    assert result.exit_code == 0, result.output
    assert "research=ok" in result.output


def test_private_write_refuses_dashboard():
    target = ROOT / "dashboard" / "secret.md"
    try:
        research_cli.ensure_private_path(target)
        raised = False
    except Exception:
        raised = True
    assert raised


def test_progress_writes_only_to_temp_private_workspace(tmp_path, monkeypatch):
    private = tmp_path / "private"
    monkeypatch.setenv("UAP_RESEARCH_PRIVATE", str(private))
    monkeypatch.setattr(research_cli, "_git_ignores", lambda path: True)
    result = runner.invoke(
        app,
        ["research", "progress", "--book", "the-report-on-unidentified-flying-objects", "--status", "reading"],
    )
    assert result.exit_code == 0, result.output
    progress = private / "progress.json"
    assert progress.is_file()
    assert "reading" in progress.read_text(encoding="utf-8")
    real = ROOT / "private-research" / "progress.json"
    assert not real.exists()


def test_unsafe_slug_is_rejected_before_write(tmp_path, monkeypatch):
    private = tmp_path / "private"
    monkeypatch.setenv("UAP_RESEARCH_PRIVATE", str(private))
    monkeypatch.setattr(research_cli, "_git_ignores", lambda path: True)
    commands = [
        ["research", "add-book", "../escape-book", "--title", "X", "--author", "Y", "--phase", "1", "--order", "1"],
        ["research", "add-paper", "../escape-paper", "--title", "X", "--year", "2020", "--journal", "J"],
        [
            "research",
            "add-claim",
            "../escape-claim",
            "--statement",
            "X",
            "--reported",
            "Y",
            "--source",
            "doc:DOW-UAP-D216",
            "--locator",
            "PDF p.2",
            "--evidence-type",
            "primary_government_record",
            "--lineage",
            "lineage:washington-july-1952-air-force",
        ],
        ["research", "field-note", "../escape-note", "--title", "X"],
        ["research", "reading-note", "--book", "../escape-book"],
        ["research", "publish", "../escape-note", "--approved-by", "Owner"],
    ]
    for args in commands:
        result = runner.invoke(app, args)
        assert result.exit_code != 0, args
    assert not (ROOT / "research" / "escape-book.json").exists()
    assert not (ROOT / "escape-book.json").exists()
    assert not (ROOT / "research" / "books" / "escape-book.json").exists()
    assert not (ROOT / "research" / "papers" / "escape-paper.json").exists()
    assert not (ROOT / "research" / "observations" / "escape-claim.json").exists()
    assert not (private / "drafts" / "escape-note.md").exists()
    assert not (ROOT / "research" / "notes" / "escape-note.json").exists()


def test_same_day_reading_notes_do_not_overwrite(tmp_path, monkeypatch):
    private = tmp_path / "private"
    monkeypatch.setenv("UAP_RESEARCH_PRIVATE", str(private))
    monkeypatch.setattr(research_cli, "_git_ignores", lambda path: True)
    first = runner.invoke(
        app,
        ["research", "reading-note", "--book", "the-report-on-unidentified-flying-objects", "--chapter", "12"],
    )
    second = runner.invoke(
        app,
        ["research", "reading-note", "--book", "the-report-on-unidentified-flying-objects", "--chapter", "13"],
    )
    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    notes = sorted((private / "reading-notes").glob("the-report-on-unidentified-flying-objects-*.md"))
    assert len(notes) == 2
    texts = [path.read_text(encoding="utf-8") for path in notes]
    assert any("12" in text for text in texts)
    assert any("13" in text for text in texts)
