"""Run the normal detector and deduplication path on one synthetic code."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from qrwatch.app import QRWatchApp
from qrwatch.capture import Frame
from qrwatch.config import DEFAULT_DEDUP_WINDOW_SECONDS, AppConfig
from qrwatch.detectors import DetectorBackendUnavailable, QRDetectionError
from qrwatch.notifiers import DryRunNotifier


def _demo_pixels() -> np.ndarray:
    try:
        import cv2
    except ImportError as exc:
        raise DetectorBackendUnavailable("The demo requires opencv-python") from exc

    try:
        modules = cv2.QRCodeEncoder_create().encode("qrwatch:offline-demo-v1")
        # Add white space and scale by whole pixels to keep module edges sharp.
        padded = np.pad(modules, 4, constant_values=255)
        gray = padded.repeat(8, axis=0).repeat(8, axis=1)
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    except (AttributeError, cv2.error) as exc:
        raise QRDetectionError(
            "Cannot create the demo code. Check opencv-python."
        ) from exc


def run_demo() -> str:
    """Return a verified trace with simulated timestamps, without reading user settings."""
    pixels = _demo_pixels()
    height, width = pixels.shape[:2]
    start = datetime(2026, 1, 1, tzinfo=UTC)
    lines = [
        "QRWatch offline demo",
        "provider=dry-run capture=disabled state=temporary",
    ]
    sent = failed = 0

    with TemporaryDirectory(prefix="qrwatch-demo-") as directory:
        root = Path(directory)
        config = AppConfig(
            dry_run=True,
            notifier_provider="dry-run",
            save_screenshots=False,
            state_path=root / "state.json",
            log_dir=root / "logs",
            screenshot_dir=root / "screenshots",
        )
        app = QRWatchApp(config, notifier=DryRunNotifier())
        for seconds, eligible in ((0, 1), (1, 0), (DEFAULT_DEDUP_WINDOW_SECONDS, 1)):
            frame = Frame(
                width=width,
                height=height,
                source="demo",
                pixels=pixels,
                captured_at=start + timedelta(seconds=seconds),
            )
            result = app.process_frame(frame)
            if (
                result.qr_detections_count != 1
                or result.notification_events_count != eligible
                or result.suppressed_events_count != 1 - eligible
                or result.notifications_sent
                or result.notifications_failed
            ):
                raise QRDetectionError(f"Unexpected demo result at {seconds:g}s")
            lines.append(
                f"t={seconds:g}s detected={result.qr_detections_count} "
                f"eligible={result.notification_events_count} suppressed={result.suppressed_events_count}"
            )
            sent += result.notifications_sent
            failed += result.notifications_failed

    lines.extend([f"notifications_sent={sent}", f"notifications_failed={failed}"])
    return "\n".join(lines)
