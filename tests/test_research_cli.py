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
