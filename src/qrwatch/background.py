"""Background worker lifecycle for QR Watch."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from qrwatch.app import QRWatchApp, RunSummary, notification_warning
from qrwatch.config import validate_wait
from qrwatch.logging import redact_error

LOGGER = logging.getLogger("qrwatch.background")

STATUS_STOPPED = "stopped"
STATUS_RUNNING = "running"
STATUS_PAUSED = "paused"
STATUS_DEGRADED = "degraded"


@dataclass(frozen=True)
class RuntimeFolders:
    log_dir: Path
    screenshot_dir: Path


@dataclass(frozen=True)
class NotificationTotals:
    """In-memory counts for this controller, including manual scans."""

    eligible: int = 0
    accepted: int = 0
    incomplete: int = 0
    suppressed: int = 0


class BackgroundController:
    """Own the long-lived screenshot loop and user-facing lifecycle controls."""

    def __init__(
        self,
        app: QRWatchApp,
        *,
        monitor_index: int | None = None,
        interval_seconds: float | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.app = app
        self.monitor_index = (
            app.config.monitor_index if monitor_index is None else monitor_index
        )
        self.interval_seconds = (
            app.config.interval_seconds
            if interval_seconds is None
            else interval_seconds
        )
        validate_wait(self.interval_seconds, name="interval")
        self.folders = RuntimeFolders(
            log_dir=app.config.log_dir,
            screenshot_dir=app.config.screenshot_dir,
        )
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._status = STATUS_STOPPED
        self._on_change = on_change
        self._totals = NotificationTotals()
        self.last_summary: RunSummary | None = None
        self.last_error: str | None = None

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    @property
    def notification_totals(self) -> NotificationTotals:
        with self._lock:
            return self._totals

    @property
    def is_alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        """Start monitoring if the worker is not already running."""

        if self.is_alive:
            self.resume()
            return

        self._stop_event.clear()
        self._pause_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="qrwatch-background",
            daemon=True,
        )
        self._thread.start()

    def pause(self) -> None:
        """Pause capture and notification work while keeping the process alive."""

        if self.is_alive:
            self._pause_event.set()
            self._set_status(STATUS_PAUSED)
            LOGGER.info("background monitoring paused")

    def resume(self) -> None:
        """Resume monitoring or start it if it is stopped."""

        if not self.is_alive:
            self.start()
            return
        self._pause_event.clear()
        self._set_status(STATUS_RUNNING)
        LOGGER.info("background monitoring resumed")

    def stop(self, *, timeout: float = 5.0) -> None:
        """Request clean shutdown and wait briefly for the worker to exit."""

        self._stop_event.set()
        self._pause_event.clear()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._set_status(STATUS_STOPPED)
        LOGGER.info("background monitoring stopped")

    def capture_now(self) -> RunSummary | None:
        """Run one capture cycle immediately from a UI action."""

        return self._capture("manual capture")

    def _capture(self, label: str) -> RunSummary | None:
        try:
            summary = self.app.capture_once(monitor_index=self.monitor_index)
        except Exception as exc:  # noqa: BLE001 - keep the worker available after a failed cycle
            self.last_error = redact_error(exc, self._secret_values())
            self._set_status(STATUS_DEGRADED)
            LOGGER.error("%s failed error=%s", label, self.last_error)
            return None

        with self._lock:
            self.last_summary = summary
            self.last_error = None
            before = self._totals
            totals = NotificationTotals(
                eligible=before.eligible + summary.notification_events_count,
                accepted=before.accepted + summary.notifications_sent,
                incomplete=before.incomplete + summary.notifications_failed,
                suppressed=before.suppressed + summary.suppressed_events_count,
            )
            self._totals = totals

        if self.status == STATUS_DEGRADED:
            self._set_status(STATUS_RUNNING if self.is_alive else STATUS_STOPPED)
        log_run_summary(summary, prefix=f"{label} completed")
        if summary.notifications_failed:
            LOGGER.warning(
                "%s notifications_failed=%s %s",
                label,
                summary.notifications_failed,
                notification_warning(self.app.config.dedup_window_seconds),
            )
        if totals != before:
            self._refresh()
        return summary

    def run_forever(self) -> int:
        """Run until interrupted by Ctrl+C or an external stop request."""

        self.start()
        try:
            while self.is_alive:
                thread = self._thread
                if thread is None:
                    break
                thread.join(timeout=0.2)
        except KeyboardInterrupt:
            LOGGER.info("shutdown requested by keyboard interrupt")
        finally:
            self.stop()
        return 0

    def _run_loop(self) -> None:
        self._set_status(STATUS_RUNNING)
        if hasattr(self.app, "prune_screenshots"):
            try:
                self.app.prune_screenshots()
            except Exception as exc:  # noqa: BLE001 - cleanup must not stop the worker
                self.last_error = redact_error(exc, self._secret_values())
                self._set_status(STATUS_DEGRADED)
                LOGGER.warning(
                    "screenshot retention cleanup failed error=%s",
                    self.last_error,
                )

        LOGGER.info(
            "background monitoring started provider=%s dry_run=%s "
            "interval_seconds=%s monitor_index=%s log_dir=%s screenshot_dir=%s",
            self.app.config.notifier_provider,
            self.app.config.dry_run,
            self.interval_seconds,
            self.monitor_index,
            self.folders.log_dir,
            self.folders.screenshot_dir,
        )

        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                self._stop_event.wait(0.2)
                continue

            if self.status != STATUS_RUNNING:
                self._set_status(STATUS_RUNNING)

            self._capture("background cycle")
            self._stop_event.wait(self.interval_seconds)

        self._set_status(STATUS_STOPPED)
        LOGGER.info("background monitoring loop exited cleanly")

    def _set_status(self, status: str) -> None:
        with self._lock:
            if status != STATUS_STOPPED and self._pause_event.is_set():
                status = STATUS_PAUSED
            if self._status == status:
                return
            self._status = status
        self._refresh()

    def _refresh(self) -> None:
        # Dynamic menu labels read status and totals. Do not call them under the lock.
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:  # noqa: BLE001 - a UI error must not stop monitoring
                LOGGER.warning("tray status refresh failed")

    def _secret_values(self) -> tuple[str | None, ...]:
        config = self.app.config
        return (
            config.smtp_username,
            config.smtp_password,
            config.notify_from,
            config.notify_to,
        )


def log_run_summary(summary: RunSummary, *, prefix: str) -> None:
    """Log one cycle summary without QR payload contents."""

    LOGGER.info(
        "%s source=%s size=%sx%s qr_detections=%s qr_events=%s "
        "notification_events=%s suppressed_events=%s notifications_sent=%s "
        "notifications_failed=%s",
        prefix,
        summary.capture_source,
        summary.capture_width,
        summary.capture_height,
        summary.qr_detections_count,
        summary.qr_events_count,
        summary.notification_events_count,
        summary.suppressed_events_count,
        summary.notifications_sent,
        summary.notifications_failed,
    )
