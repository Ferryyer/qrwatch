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
STATUS_STOPPING = "stopping"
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
        """Start one worker, or resume it unless it is already shutting down."""

        with self._lock:
            if self.is_alive:
                if self._stop_event.is_set():
                    return
                self._pause_event.clear()
                changed = self._status != STATUS_RUNNING
                self._status = STATUS_RUNNING
            else:
                self._stop_event.clear()
                self._pause_event.clear()
                self._thread = threading.Thread(
                    target=self._run_loop,
                    name="qrwatch-background",
                    daemon=True,
                )
                self._thread.start()
                return
        if changed:
            self._refresh()
            LOGGER.info("background monitoring resumed")

    def pause(self) -> None:
        """Pause automatic captures without cancelling the current cycle."""

        with self._lock:
            if not self.is_alive or self._stop_event.is_set():
                return
            self._pause_event.set()
            changed = self._status != STATUS_PAUSED
            self._status = STATUS_PAUSED
        if changed:
            self._refresh()
            LOGGER.info("background monitoring paused")

    def resume(self) -> None:
        self.start()

    def stop(self, *, timeout: float | None = 5.0) -> bool:
        """Request shutdown. False means the worker has not yet exited."""

        with self._lock:
            thread = self._thread
            active = thread is not None and thread.is_alive()
            first_request = not self._stop_event.is_set()
            self._stop_event.set()
            self._pause_event.clear()
            previous = self._status
            if not active:
                self._status = STATUS_STOPPED
            elif first_request:
                self._status = STATUS_STOPPING
            changed = previous != self._status
        if changed:
            self._refresh()

        if not active:
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout=timeout)
        if thread.is_alive():
            LOGGER.warning("background monitoring still stopping")
            return False
        return True

    def capture_now(self) -> RunSummary | None:
        """Allow manual capture while paused, but never while stopping."""

        if self.status == STATUS_STOPPING:
            return None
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
            while self.is_alive and not self._stop_event.wait(0.2):
                pass
        except KeyboardInterrupt:
            LOGGER.info("shutdown requested by keyboard interrupt")
        finally:
            stopped = self.stop()
        return 0 if stopped else 1

    def _run_loop(self) -> None:
        try:
            self._monitor()
        finally:
            self._stop_event.set()
            self._set_status(STATUS_STOPPED)
            LOGGER.info("background monitoring stopped")

    def _monitor(self) -> None:
        self._set_status(STATUS_RUNNING)
        if self._stop_event.is_set():
            return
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

            if self._stop_event.is_set() or self._pause_event.is_set():
                continue
            self._capture("background cycle")
            self._stop_event.wait(self.interval_seconds)

    def _set_status(self, status: str) -> None:
        with self._lock:
            if status != STATUS_STOPPED and self._stop_event.is_set() and self.is_alive:
                status = STATUS_STOPPING
            elif status != STATUS_STOPPED and self._pause_event.is_set():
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
