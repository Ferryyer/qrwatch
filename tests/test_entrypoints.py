"""Run documented commands outside pytest's in-process import path."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("from_checkout", [True, False], ids=["checkout", "outside"])
def test_module_defaults_to_no_capture_or_sends(tmp_path, from_checkout):
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("QRWATCH_") and key != "PYTHONPATH"
    }
    env["LOCALAPPDATA"] = str(tmp_path / "runtime")
    result = subprocess.run(
        [sys.executable, "-m", "qrwatch"],
        cwd=ROOT if from_checkout else tmp_path,
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert "provider=dry-run" in lines
    assert "capture=disabled" in lines
    assert "notifications_sent=0" in lines
    assert "notifications_failed=0" in lines
    assert not (tmp_path / "runtime").exists()


def test_checkout_imports_installed_package():
    result = subprocess.run(
        [sys.executable, "-c", "from qrwatch import __version__; from qrwatch.cli import main"],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
