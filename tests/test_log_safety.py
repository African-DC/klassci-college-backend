"""Une valeur saisie ne peut pas fabriquer une seconde ligne dans le journal."""

import logging

import pytest

from app.core.log_safety import log_safe
from app.services import email_service


@pytest.mark.parametrize(
    ("brute", "attendu"),
    [
        ("Dupont", "Dupont"),
        ("ligne\nforgee", "ligne\\nforgee"),
        ("ligne\rforgee", "ligne\\rforgee"),
        ("ligne\r\nforgee", "ligne\\r\\nforgee"),
        ("a\r\nb\nc\rd", "a\\r\\nb\\nc\\rd"),
    ],
)
def test_log_safe_escapes_line_breaks(brute: str, attendu: str) -> None:
    assert log_safe(brute) == attendu


def test_log_safe_accepts_any_value_and_returns_text() -> None:
    assert log_safe(42) == "42"
    assert log_safe(None) == "None"


def test_send_email_without_smtp_logs_one_line_for_crlf_recipient(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(email_service, "_is_configured", lambda: False)

    with caplog.at_level(logging.WARNING, logger="app.services.email_service"):
        envoye = email_service.send_email(
            "eleve@exemple.ci\r\nINFO entree forgee", "Sujet", "<p>x</p>"
        )

    assert envoye is False
    avertissements = [r.getMessage() for r in caplog.records if "SMTP" in r.getMessage()]
    assert len(avertissements) == 1
    assert "\n" not in avertissements[0]
    assert "\r" not in avertissements[0]
