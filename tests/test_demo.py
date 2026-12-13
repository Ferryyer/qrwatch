"""Offline self-check. All real capture and live notification paths are forbidden."""

import tempfile
from pathlib import Path

import pytest

from qrwatch import cli, packaged
from qrwatch.detectors import QRDetectionError

EXPECTED = """\
QRWatch offline demo
provider=dry-run capture=disabled state=temporary
t=0s detected=1 eligible=1 suppressed=0
t=1s detected=1 eligible=0 suppressed=1
t=300s detected=1 eligible=1 suppressed=0
notifications_sent=0
notifications_failed=0
"""


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("demo tried a live operation")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("QRWATCH_DRY_RUN", "false")
    monkeypatch.setenv("QRWATCH_NOTIFY_PROVIDER", "email")
    monkeypatch.setenv("QRWATCH_SAVE_SCREENSHOTS", "true")
    monkeypatch.setenv("QRWATCH_STATE_PATH", str(tmp_path / "real-state.json"))
    monkeypatch.setenv("QRWATCH_CONFIG_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("qrwatch.cli.load_config", unexpected)
    monkeypatch.setattr("qrwatch.app.capture_screen", unexpected)
    monkeypatch.setattr("qrwatch.app.save_frame_png", unexpected)
    monkeypatch.setattr("qrwatch.app.create_notifier", unexpected)
    monkeypatch.setattr("qrwatch.tray.run_tray", unexpected)
    monkeypatch.setattr("socket.create_connection", unexpected)
    return tmp_path


@pytest.mark.parametrize("entry", [cli.main, packaged.main])
def test_demo_uses_real_decoder_and_disposable_state(
    entry, isolated, monkeypatch, capsys
):
    from qrwatch.detectors import detect_qr_codes
    from qrwatch.state import JsonDeduplicationStore

    seen = []
    paths = []
    save = JsonDeduplicationStore._save

    def detect(image, *, source):
        values = detect_qr_codes(image, source=source)
        seen.extend(d.payload for d in values)
        return values

    def record(store, state):
        save(store, state)
        paths.append(store.path)
        assert store.path.is_relative_to(isolated.resolve())
        assert seen[-1] not in store.path.read_text(encoding="utf-8")

    monkeypatch.setattr("qrwatch.app.detect_qr_codes", detect)
    monkeypatch.setattr(JsonDeduplicationStore, "_save", record)
    for flags in (["--demo"], ["--dry-run", "--demo"]):
        assert entry(flags) == 0
        out, err = capsys.readouterr()
        assert out == EXPECTED
        assert not err
        assert not list(isolated.iterdir())
    assert len(seen) == 6 and len(set(seen)) == 1
    assert seen[0] and seen[0] not in out
    assert len(paths) == 6 and len(set(paths)) == 2


@pytest.mark.parametrize(
    "extra",
    [
        ["--run"],
        ["--tray"],
        ["--no-dry-run"],
        ["--capture-once"],
        ["--once"],
        ["--save-capture", "private.png"],
        ["--state-path", "state.json"],
        ["--config", "settings"],
        ["--save-screenshots"],
        ["--monitor", "0"],
    ],
)
def test_demo_rejects_capture_and_configuration_overrides(extra, isolated, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["--demo", *extra])
    assert error.value.code == 2
    assert "--demo" in capsys.readouterr().err
    assert not list(isolated.iterdir())


def test_demo_does_not_claim_success_on_an_empty_detection(
    isolated, monkeypatch, capsys
):
    monkeypatch.setattr("qrwatch.app.detect_qr_codes", lambda *args, **kwargs: ())
    with pytest.raises(SystemExit) as error:
        cli.main(["--demo"])
    assert error.value.code == 2
    out, err = capsys.readouterr()
    assert not out
    assert "demo" in err.lower()
    assert not list(isolated.iterdir())


def test_demo_cleans_up_after_a_decoder_error(isolated, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise QRDetectionError("detector unavailable")

    monkeypatch.setattr("qrwatch.app.detect_qr_codes", broken)
    with pytest.raises(SystemExit) as error:
        cli.main(["--demo"])
    assert error.value.code == 2
    assert "detector unavailable" in capsys.readouterr().err
    assert not list(isolated.iterdir())


def test_readme_demo_matches_the_cli():
    readme = Path(__file__).resolve().parents[1] / "README.md"
    assert EXPECTED in readme.read_text(encoding="utf-8")
