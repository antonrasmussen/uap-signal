import json

import pytest

from reconstructions import render_plates


def test_incomplete_generation_does_not_replace_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "plates.json"
    manifest.write_text(json.dumps([{"id": "kept-plate"}]), encoding="utf-8")
    monkeypatch.setattr(render_plates, "ROOT", tmp_path)
    monkeypatch.setattr(render_plates, "PLATE_SPECS", [{"id": "kept-plate"}, {"id": "missing-plate"}])

    with pytest.raises(SystemExit, match="refusing to replace plates.json"):
        render_plates.write_manifest([{"id": "kept-plate"}], ["missing-plate"])

    assert json.loads(manifest.read_text(encoding="utf-8")) == [{"id": "kept-plate"}]
