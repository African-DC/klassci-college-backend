"""Un document n'embarque que des images du dossier des téléversements."""

from pathlib import Path

import pytest

from app.services.pdf import _helpers


@pytest.fixture
def dossier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    racine = tmp_path / "uploads"
    (racine / "logos").mkdir(parents=True)
    (racine / "logos" / "ecole.png").write_bytes(b"logo")
    (tmp_path / "secret.png").write_bytes(b"secret")
    (tmp_path / "uploads-autre").mkdir()
    (tmp_path / "uploads-autre" / "x.png").write_bytes(b"secret")
    monkeypatch.setattr(_helpers, "UPLOAD_ROOT", racine)
    return racine


def test_une_image_televersee_est_embarquee(dossier: Path) -> None:
    assert _helpers.image_bytes("/uploads/logos/ecole.png") == (b"logo", "image/png")


def test_un_fichier_hors_du_dossier_est_refuse(dossier: Path) -> None:
    ailleurs = [
        "/uploads/../secret.png",
        "/uploads/../uploads-autre/x.png",
        str(dossier.parent / "secret.png"),
        "../secret.png",
    ]
    assert [_helpers.image_bytes(chemin) for chemin in ailleurs] == [None] * len(ailleurs)


def test_une_image_absente_ne_fait_pas_echouer_le_document(dossier: Path) -> None:
    assert _helpers.image_bytes("/uploads/logos/absente.png") is None
    assert _helpers.image_to_datauri(None) is None
