"""Configuration errors must precede capture, delivery and any retention changes."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import TIMEOUT_MAX
from types import SimpleNamespace

import pytest

from qrwatch.app import QRWatchApp
from qrwatch.background import BackgroundController
from qrwatch.cli import main
from qrwatch.config import ConfigError, load_config
from qrwatch.notifiers.email import EmailNotifier
from qrwatch.state import JsonDeduplicationStore
from qrwatch.storage import prune_screenshots, retained_screenshot_path

DURATIONS = [
    ("interval_seconds", "interval"),
    ("dedup_window_seconds", "deduplication window"),
    ("screenshot_max_age_days", "screenshot max age"),
    ("smtp_timeout_seconds", "SMTP timeout"),
]


@pytest.mark.parametrize("field,label", DURATIONS)
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e500", "1e-50", "1e250"])
def test_env_and_direct_config_reject_unusable_durations(field, label, value):
    with pytest.raises(ConfigError, match=label):
        load_config(env={"QRWATCH_" + field.upper(): value})

    config = replace(load_config(env={}), **{field: float(value)})
    with pytest.raises(ConfigError, match=label):
        config.validated()
    with pytest.raises(ConfigError, match=label):
        QRWatchApp(config)


@pytest.mark.parametrize(
    "option,label",
    [
        ("--interval", "interval"),
        ("--dedup-window", "deduplication window"),
        ("--screenshot-max-age-days", "screenshot max age"),
    ],
)
@pytest.mark.parametrize("value", ["NaN", "inf", "1e-50", "1e250"])
def test_cli_fails_before_composing_the_app(option, label, value, capsys, monkeypatch):
    monkeypatch.setattr(
        "qrwatch.cli.QRWatchApp", lambda config: pytest.fail("app created")
    )
    with pytest.raises(SystemExit) as exc:
        main([f"{option}={value}"])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert label in captured.err
    assert "Traceback" not in captured.err


def test_retention_error_uses_days_and_does_not_echo_the_setting(tmp_path, capsys):
    config = tmp_path / "settings.env"
    config.write_text(
        "QRWATCH_SCREENSHOT_MAX_AGE_DAYS=invalid-example\n", encoding="utf-8"
    )
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(config)])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    message = error.splitlines()[-1]
    assert "screenshot max age" in message and "days" in message
    assert "invalid-example" not in error


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1e-50, 1e250])
def test_invalid_window_cannot_create_a_store_or_a_worker(tmp_path, value):
    with pytest.raises(ValueError, match="deduplication window"):
        JsonDeduplicationStore(tmp_path / "state.json", window_seconds=value)
    app = SimpleNamespace(config=load_config(env={}))
    with pytest.raises(ValueError, match="interval"):
        BackgroundController(app, interval_seconds=value)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1e-50, 1e250])
def test_invalid_retention_cannot_prune_a_managed_file(tmp_path, value):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    file = retained_screenshot_path(tmp_path, captured_at=now, source="monitor:1")
    file.write_bytes(b"synthetic")
    os.utime(file, (now.timestamp(), now.timestamp()))
    with pytest.raises(ValueError, match="screenshot max age"):
        prune_screenshots(
            tmp_path, max_count=1, max_age_days=value, now=now + timedelta(days=2)
        )
    assert file.read_bytes() == b"synthetic"


def test_supported_fractional_values_and_platform_timeout_limit(tmp_path):
    config = load_config(
        env={
            "QRWATCH_INTERVAL_SECONDS": "0.01",
            "QRWATCH_DEDUP_WINDOW_SECONDS": "0.000001",
            "QRWATCH_SCREENSHOT_MAX_AGE_DAYS": "0.5",
            "QRWATCH_SMTP_TIMEOUT_SECONDS": "0.125",
        }
    )
    assert config.interval_seconds == 0.01
    assert config.smtp_timeout_seconds == 0.125
    assert config.screenshot_max_age_days == 0.5
    store = JsonDeduplicationStore(
        tmp_path / "state.json", window_seconds=config.dedup_window_seconds
    )
    assert store.window == timedelta.resolution
    for field in ("interval_seconds", "smtp_timeout_seconds"):
        with pytest.raises(ConfigError):
            replace(config, **{field: TIMEOUT_MAX + 1}).validated()


def test_retention_keeps_the_exact_microsecond_boundary(tmp_path):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    now = start + timedelta(microseconds=3)
    file = retained_screenshot_path(tmp_path, captured_at=start, source="monitor:1")
    file.write_bytes(b"synthetic")
    boundary = int(start.timestamp()) * 1_000_000_000 + 2_000
    os.utime(file, ns=(boundary, boundary))
    if file.stat().st_mtime_ns != boundary:
        pytest.skip("filesystem cannot represent a microsecond timestamp")
    result = prune_screenshots(
        tmp_path, max_count=1, max_age_days=1e-6 / 86400, now=now
    )
    assert result.deleted_count == 0
    assert file.read_bytes() == b"synthetic"


def test_long_retention_cannot_underflow_the_calendar(tmp_path):
    result = prune_screenshots(tmp_path, max_count=5, max_age_days=999_999_999)
    assert result.deleted_count == result.retained_count == 0


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1e-50, TIMEOUT_MAX + 1])
def test_invalid_timeout_is_rejected_without_connecting(value):
    with pytest.raises(ConfigError, match="SMTP timeout"):
        EmailNotifier(
            "email", "example.invalid", 465, "", "", "", smtp_timeout_seconds=value
        )


@pytest.mark.parametrize("count", [True, 1.5, float("nan"), 0])
def test_invalid_count_is_rejected_before_age_cleanup(tmp_path, count):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    file = retained_screenshot_path(tmp_path, captured_at=now, source="monitor:1")
    file.write_bytes(b"synthetic")
    os.utime(file, (now.timestamp(), now.timestamp()))
    with pytest.raises(ConfigError, match="screenshot max count"):
        prune_screenshots(
            tmp_path, max_count=count, max_age_days=1, now=now + timedelta(days=2)
        )
    assert file.read_bytes() == b"synthetic"
