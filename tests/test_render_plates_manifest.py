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


def test_failed_generation_does_not_publish_staged_images(tmp_path, monkeypatch):
    plates = tmp_path / "plates"
    staging = tmp_path / ".plate-staging"
    plates.mkdir()
    staging.mkdir()
    published = plates / "kept-plate.png"
    published.write_bytes(b"old-image")
    (staging / "kept-plate.png").write_bytes(b"new-image")
    (staging / "kept-plate.json").write_text("{}", encoding="utf-8")
    manifest = tmp_path / "plates.json"
    manifest.write_text(json.dumps([{"id": "kept-plate"}]), encoding="utf-8")
    monkeypatch.setattr(render_plates, "ROOT", tmp_path)
    monkeypatch.setattr(render_plates, "PLATES", plates)
    monkeypatch.setattr(render_plates, "STAGING", staging)
    monkeypatch.setattr(render_plates, "PLATE_SPECS", [{"id": "kept-plate"}, {"id": "missing-plate"}])

    with pytest.raises(SystemExit, match="refusing to replace plates.json"):
        render_plates.write_manifest([{"id": "kept-plate"}], ["missing-plate"])

    assert published.read_bytes() == b"old-image"
    assert json.loads(manifest.read_text(encoding="utf-8")) == [{"id": "kept-plate"}]
