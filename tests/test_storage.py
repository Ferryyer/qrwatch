from __future__ import annotations

import os
from datetime import datetime, timedelta

import pytest

from qrwatch.storage import prune_screenshots, retained_screenshot_path

NOW = datetime(2026, 5, 10, 12)


def _screenshot(path, *, age_hours: float) -> None:
    path.write_bytes(b"png")
    timestamp = (NOW - timedelta(hours=age_hours)).timestamp()
    os.utime(path, (timestamp, timestamp))


def _retained(directory, age_hours, monitor=1):
    path = retained_screenshot_path(
        directory,
        captured_at=NOW - timedelta(hours=age_hours),
        source=f"monitor:{monitor}",
    )
    _screenshot(path, age_hours=age_hours)
    return path


def test_retained_screenshot_path_uses_timestamp_and_source(tmp_path):
    path = retained_screenshot_path(tmp_path, captured_at=NOW, source="monitor:1")

    assert path.parent == tmp_path
    assert path.name == "qrwatch-20260510T120000000000-monitor-1.png"


def test_prune_screenshots_enforces_age_and_count_limits_only_for_managed_files(tmp_path):
    old = _retained(tmp_path, 30)
    middle = _retained(tmp_path, 2, monitor=0)
    newest = _retained(tmp_path, 1, monitor=12)
    unrelated = [
        "manual.png", "qrwatch-notes.png", "qrwatch-20260230T010000000000-monitor-1.png",
        "qrwatch-20260509T010000000000-copy.png", "qrwatch-20260509T010000000000-monitor-2-copy.png",
        "notes.txt",
    ]
    for name in unrelated:
        _screenshot(tmp_path / name, age_hours=30)
    _screenshot(tmp_path / "newer.png", age_hours=0)
    nested = tmp_path / "other"
    nested.mkdir()
    nested_image = _retained(nested, 48)
    folder = tmp_path / "qrwatch-20260510T090000000000-monitor-1.png"
    folder.mkdir()

    summary = prune_screenshots(tmp_path, max_count=1, max_age_days=1, now=NOW)

    assert summary.deleted_count == 2
    assert summary.retained_count == 1
    assert not old.exists()
    assert not middle.exists()
    assert newest.exists()
    assert nested_image.exists()
    assert folder.is_dir()
    for name in [*unrelated, "newer.png"]:
        assert (tmp_path / name).read_bytes() == b"png"


def test_pruning_skips_symlinks_even_with_an_automatic_name(tmp_path):
    target = tmp_path / "manual.png"
    _screenshot(target, age_hours=48)
    link = retained_screenshot_path(tmp_path, captured_at=NOW, source="monitor:1")
    try:
        link.symlink_to(target)
    except OSError as error:
        pytest.skip(f"symlinks unavailable: {error}")

    summary = prune_screenshots(tmp_path, max_count=1, max_age_days=1, now=NOW)

    assert summary.deleted_count == summary.retained_count == 0
    assert link.is_symlink()
    assert target.read_bytes() == b"png"


def test_pruning_uses_modification_time_and_preserves_exact_age_boundary(tmp_path):
    path = _retained(tmp_path, 24)
    expired = _retained(tmp_path, 25)
    renamed = tmp_path / "qrwatch-20200101T000000000000-monitor-1.png"
    path.rename(renamed)
    summary = prune_screenshots(tmp_path, max_count=10, max_age_days=1, now=NOW)
    assert summary.deleted_count == 1
    assert summary.retained_count == 1
    assert not expired.exists()
    assert renamed.exists()
