"""Synthetic events and SMTP doubles only. No screen or network is used."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import numpy as np
import pytest

from qrwatch.app import QRWatchApp
from qrwatch.capture import Frame
from qrwatch.cli import main
from qrwatch.config import load_config
from qrwatch.detectors import QRDetection
from qrwatch.events import QREvent, hash_payload
from qrwatch.notifiers.base import NotificationResult
from qrwatch.notifiers.email import EmailNotifier

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def fake_mailer(*, ssl=True):
    factory = MagicMock()
    client = factory.return_value.__enter__.return_value
    notifier = EmailNotifier(
        provider_name="email",
        smtp_host="mail.invalid",
        smtp_port=465 if ssl else 587,
        smtp_username="sender@example.invalid",
        smtp_password="fixture",
        notify_to="first@example.invalid, second@example.invalid",
        smtp_use_ssl=ssl,
        smtp_ssl_factory=factory,
        smtp_factory=factory,
    )
    return notifier, client


@pytest.mark.parametrize("ssl", [True, False])
@pytest.mark.parametrize("partial", [True, False])
def test_recipient_acceptance_is_checked_without_logging_responses(
    ssl, partial, caplog
):
    notifier, client = fake_mailer(ssl=ssl)
    refused = {"second@example.invalid": (550, b"response-marker")} if partial else {}
    client.send_message.return_value = refused
    event = QREvent("test-marker", hash_payload("test-marker"), "fixture", NOW)
    with caplog.at_level("INFO"):
        result = notifier.notify(event)
    assert client.starttls.call_count == int(not ssl)
    client.send_message.assert_called_once()
    assert result.sent is not partial
    assert result.error == ("RecipientsRefused" if partial else None)
    assert "marker" not in caplog.text
    assert "example.invalid" not in caplog.text
    assert "marker" not in repr(result)


def test_message_construction_failure_is_contained(monkeypatch, caplog):
    notifier, client = fake_mailer()

    def broken_message(self, event):
        raise ValueError(event.payload)

    monkeypatch.setattr(EmailNotifier, "_build_message", broken_message)
    result = notifier.notify(
        QREvent("payload-marker", hash_payload("payload-marker"), "fixture", NOW)
    )
    assert not result.sent
    assert result.error == "ValueError"
    client.send_message.assert_not_called()
    assert "payload-marker" not in caplog.text


@pytest.mark.parametrize("missing_result", [False, True])
def test_incomplete_attempt_does_not_skip_other_codes_or_replay_on_restart(
    tmp_path,
    monkeypatch,
    capsys,
    caplog,
    missing_result,
):
    path = tmp_path / "state.json"
    config = load_config(
        env={"QRWATCH_STATE_PATH": str(path), "QRWATCH_DEDUP_WINDOW_SECONDS": "2.5"}
    )
    clock = NOW
    attempted = []

    def capture(*, monitor_index):
        return Frame(3, 2, "fixture", np.zeros((2, 3, 3), dtype=np.uint8), clock)

    def detect(pixels, *, source):
        return tuple(
            QRDetection(payload=f"raw-marker-{i}", source=source) for i in range(3)
        )

    class FakeNotifier:
        def notify(self, event):
            attempted.append(event.payload_hash)
            if len(attempted) == 1:
                raise RuntimeError(event.payload)
            if missing_result and len(attempted) == 2:
                return None
            return NotificationResult("fake", sent=len(attempted) != 2, dry_run=False)

    monkeypatch.setattr("qrwatch.app.capture_screen", capture)
    monkeypatch.setattr("qrwatch.app.detect_qr_codes", detect)
    monkeypatch.setattr("qrwatch.cli.load_config", lambda **kwargs: config)
    monkeypatch.setattr(
        "qrwatch.cli.QRWatchApp", lambda cfg: QRWatchApp(cfg, notifier=FakeNotifier())
    )

    assert main(["--capture-once"]) == 1
    out, err = capsys.readouterr()
    assert "notifications_failed=2" in out
    assert "notifications_sent=1" in out
    assert "2.5" in err and "no automatic retry" in err.lower()
    assert "raw-marker" not in out + err + caplog.text + path.read_text(
        encoding="utf-8"
    )

    clock += timedelta(milliseconds=2499)
    assert main(["--capture-once"]) == 0
    out, err = capsys.readouterr()
    assert "suppressed_events=3" in out
    assert not err and len(attempted) == 3

    clock += timedelta(milliseconds=1)
    assert main(["--capture-once"]) == 0
    out, err = capsys.readouterr()
    assert "notifications_sent=3" in out
    assert not err and len(attempted) == 6
    assert attempted[:3] == attempted[3:]
