"""Local screenshot storage and retention helpers."""

from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from qrwatch.config import checked_duration, validate_screenshot_count

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
TIMESTAMP_FORMAT = "%Y%m%dT%H%M%S%f"
RETAINED_NAME = re.compile(r"qrwatch-([0-9]{8}T[0-9]{12})-monitor-(?:0|[1-9][0-9]*)\.png")


@dataclass(frozen=True)
class ScreenshotRetentionSummary:
    deleted_count: int
    retained_count: int


def retained_screenshot_path(
    screenshot_dir: str | Path,
    *,
    captured_at: datetime,
    source: str,
) -> Path:
    """Return a deterministic local screenshot path for a captured frame."""

    if captured_at.tzinfo is None:
        timestamp = captured_at.strftime(TIMESTAMP_FORMAT)
    else:
        timestamp = captured_at.astimezone().strftime(TIMESTAMP_FORMAT)
    safe_source = "".join(
        character if character.isalnum() else "-"
        for character in source.lower()
    ).strip("-")
    suffix = f"-{safe_source}" if safe_source else ""
    return Path(screenshot_dir) / f"qrwatch-{timestamp}{suffix}.png"


def _is_automatic_name(name: str) -> bool:
    match = RETAINED_NAME.fullmatch(name)
    if match is None:
        return False
    try:
        datetime.strptime(match[1], TIMESTAMP_FORMAT)
    except ValueError:
        return False
    return True


def prune_screenshots(
    screenshot_dir: str | Path,
    *,
    max_count: int,
    max_age_days: float,
    now: datetime | None = None,
) -> ScreenshotRetentionSummary:
    """Apply age and count limits only to automatically named monitor PNGs."""

    validate_screenshot_count(max_count)
    age = checked_duration(max_age_days, name="screenshot max age", unit="days")

    directory = Path(screenshot_dir)
    if not directory.exists():
        return ScreenshotRetentionSummary(deleted_count=0, retained_count=0)

    deleted = 0
    # Compare integer timestamps so a file exactly on the boundary survives.
    # Subtract the age outside datetime, since it can extend before year one.
    elapsed = (now or datetime.now(UTC)).astimezone(UTC) - EPOCH
    cutoff_ns = (elapsed // timedelta.resolution - age // timedelta.resolution) * 1_000
    retained: list[tuple[int, Path]] = []

    for path in directory.glob("qrwatch-*.png"):
        if not _is_automatic_name(path.name):
            continue
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            continue
        if info.st_mtime_ns < cutoff_ns:
            path.unlink()
            deleted += 1
        else:
            retained.append((info.st_mtime_ns, path))

    retained.sort(reverse=True)
    for _, path in retained[max_count:]:
        path.unlink()
        deleted += 1

    return ScreenshotRetentionSummary(
        deleted_count=deleted,
        retained_count=min(len(retained), max_count),
    )
