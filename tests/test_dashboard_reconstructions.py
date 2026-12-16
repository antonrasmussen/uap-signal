import json
from pathlib import Path

from dashboard.build import publish_reconstructions

ROOT = Path(__file__).resolve().parents[1]


def test_publish_reconstructions_writes_gallery_payload(tmp_path, monkeypatch):
    plates = [
        {
            "id": "sample-plate",
            "title": "Sample plate",
            "family": "discs_and_spheres",
            "documents": ["DOW-UAP-D191"],
            "quote": "A white oval.",
            "assessment": "Unresolved.",
            "inferred": "Length is a witness estimate.",
            "label": "Hypothetical reconstruction of a reported description.",
        }
    ]
    recon = tmp_path / "reconstructions"
    plate_dir = recon / "plates"
    plate_dir.mkdir(parents=True)
    (recon / "plates.json").write_text(json.dumps(plates), encoding="utf-8")
    (plate_dir / "sample-plate.png").write_bytes(b"png")

    dash = tmp_path / "dashboard"
    data = dash / "data"
    data.mkdir(parents=True)

    monkeypatch.setattr("dashboard.build.RECON", recon)
    monkeypatch.setattr("dashboard.build.PLATES_JSON", recon / "plates.json")
    monkeypatch.setattr("dashboard.build.PLATE_DIR", plate_dir)
    monkeypatch.setattr("dashboard.build.DASH", dash)
    monkeypatch.setattr("dashboard.build.DATA", data)

    count = publish_reconstructions(
        [{"listing_label": "DOW-UAP-D191", "release_id": "08", "anchor": "dow-uap-d191"}]
    )
    assert count == 1
    payload = json.loads((data / "reconstructions.json").read_text(encoding="utf-8"))
    assert payload["plates"][0]["links"][0]["href"] == "release-08.html#dow-uap-d191"
    assert (dash / "reconstructions" / "plates" / "sample-plate.png").is_file()
    assert "not recovered photographs" in payload["notice"]


def test_committed_plates_have_images():
    plates = json.loads((ROOT / "reconstructions" / "plates.json").read_text(encoding="utf-8"))
    assert len(plates) == 34
    for plate in plates:
        assert (ROOT / "reconstructions" / "plates" / f"{plate['id']}.png").is_file()
        assert (ROOT / "reconstructions" / "plates" / f"{plate['id']}.json").is_file()
