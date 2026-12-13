"""Deduplication state and persistence."""

from __future__ import annotations

import errno
import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from qrwatch.events import QREvent, hash_payload

if os.name == "nt":
    import msvcrt
else:
    import fcntl

STATE_VERSION = 1
LOCK_TIMEOUT_SECONDS = 5
ENTRY_FIELDS = {"first_seen_at", "last_seen_at", "last_notified_at", "seen_count"}


@dataclass(frozen=True)
class DeduplicationDecision:
    event: QREvent
    payload_seen_before: bool
    should_notify: bool
    reason: str


@dataclass(frozen=True)
class DeduplicationResult:
    decisions: tuple[DeduplicationDecision, ...]

    @property
    def notification_events(self) -> tuple[QREvent, ...]:
        return tuple(
            decision.event for decision in self.decisions if decision.should_notify
        )

    @property
    def suppressed_events(self) -> tuple[QREvent, ...]:
        return tuple(
            decision.event for decision in self.decisions if not decision.should_notify
        )


class DeduplicationStateError(RuntimeError):
    """Raised when deduplication state cannot be loaded or saved."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise DeduplicationStateError("duplicate key in deduplication state")
    return data


@contextmanager
def _state_lock(path: Path) -> Iterator[None]:
    # The JSON file is replaced on commit. Keep one stable lock file for all
    # writers, including other processes and the tray's on-demand scans.
    lock_path = path.with_name(path.name + ".lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
    except OSError as exc:
        raise DeduplicationStateError("cannot open deduplication state lock") from exc

    with handle:
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise DeduplicationStateError(
                        "cannot lock deduplication state"
                    ) from exc
                if time.monotonic() >= deadline:
                    raise DeduplicationStateError(
                        "deduplication state is busy"
                    ) from exc
                time.sleep(0.02)
        # Closing this handle releases the OS lock on success and failure.
        yield


def _replace_state(temporary: Path, destination: Path) -> None:
    # A Windows reader can briefly prevent replacement even though the writer
    # lock is held. Keep that lock and the original, already-flushed bytes.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            temporary.replace(destination)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(delay)
    temporary.replace(destination)


class JsonDeduplicationStore:
    """Small JSON store keyed by QR payload hash."""

    def __init__(self, path: str | Path, *, window_seconds: float) -> None:
        if window_seconds <= 0:
            raise ValueError("deduplication window must be greater than zero seconds")
        self.path = Path(path).resolve()
        self.window = timedelta(seconds=window_seconds)

    def filter_events(self, events: tuple[QREvent, ...]) -> DeduplicationResult:
        """Return per-event notify/suppress decisions and persist updated state."""

        if not events:
            return DeduplicationResult(decisions=())
        if any(event.payload_hash != hash_payload(event.payload) for event in events):
            raise DeduplicationStateError("event payload hash mismatch")

        with _state_lock(self.path):
            return self._update(events)

    def _update(self, events: tuple[QREvent, ...]) -> DeduplicationResult:
        state = self._load()
        entries = state["entries"]
        decisions: list[DeduplicationDecision] = []

        for event in events:
            payload_hash = event.payload_hash
            existing = entries.get(payload_hash)
            payload_seen_before = existing is not None
            detected_at = _ensure_aware_utc(event.detected_at)
            should_notify = self._should_notify(existing, detected_at)
            reason = _decision_reason(payload_seen_before, should_notify)

            entries[payload_hash] = self._updated_entry(
                existing,
                detected_at,
                should_notify=should_notify,
            )
            decisions.append(
                DeduplicationDecision(
                    event=event,
                    payload_seen_before=payload_seen_before,
                    should_notify=should_notify,
                    reason=reason,
                )
            )

        self._save(state)
        return DeduplicationResult(decisions=tuple(decisions))

    def _should_notify(
        self, entry: dict[str, Any] | None, detected_at: datetime
    ) -> bool:
        if entry is None or entry["last_notified_at"] is None:
            return True
        last_notified_at = _parse_datetime(entry["last_notified_at"])
        return detected_at - last_notified_at >= self.window

    def _updated_entry(
        self,
        entry: dict[str, Any] | None,
        detected_at: datetime,
        *,
        should_notify: bool,
    ) -> dict[str, Any]:
        first_seen_at = last_seen_at = detected_at
        if entry is not None:
            first_seen_at = min(_parse_datetime(entry["first_seen_at"]), detected_at)
            last_seen_at = max(_parse_datetime(entry["last_seen_at"]), detected_at)
        return {
            "first_seen_at": _format_datetime(first_seen_at),
            "last_seen_at": _format_datetime(last_seen_at),
            "last_notified_at": (
                _format_datetime(detected_at)
                if should_notify or entry is None
                else entry["last_notified_at"]
            ),
            "seen_count": entry["seen_count"] + 1 if entry is not None else 1,
        }

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(
                self.path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object
            )
        except FileNotFoundError:
            return {"version": STATE_VERSION, "entries": {}}
        except (OSError, ValueError) as exc:
            raise DeduplicationStateError("failed to load deduplication state") from exc

        if not isinstance(data, dict) or set(data) != {"version", "entries"}:
            raise DeduplicationStateError("invalid deduplication state structure")
        if type(data["version"]) is not int or data["version"] != STATE_VERSION:
            raise DeduplicationStateError("unsupported deduplication state version")
        if not isinstance(data["entries"], dict):
            raise DeduplicationStateError(
                "deduplication state entries must be an object"
            )
        for key, entry in data["entries"].items():
            if (
                not re.fullmatch("[0-9a-f]{64}", key)
                or not isinstance(entry, dict)
                or set(entry) != ENTRY_FIELDS
                or type(entry["seen_count"]) is not int
                or entry["seen_count"] < 1
            ):
                raise DeduplicationStateError("invalid deduplication state entry")
            _parse_datetime(entry["first_seen_at"])
            _parse_datetime(entry["last_seen_at"])
            if entry["last_notified_at"] is not None:
                _parse_datetime(entry["last_notified_at"])
        return data

    def _save(self, state: dict[str, Any]) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                json.dump(state, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            _replace_state(temporary, self.path)
            temporary = None
        except OSError as exc:
            raise DeduplicationStateError("failed to save deduplication state") from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as exc:
                    raise DeduplicationStateError("cannot remove incomplete deduplication state") from exc


def _decision_reason(payload_seen_before: bool, should_notify: bool) -> str:
    if should_notify and payload_seen_before:
        return "deduplication window expired"
    if should_notify:
        return "new payload"
    return "suppressed inside deduplication window"


def _parse_datetime(value: Any) -> datetime:
    try:
        return _ensure_aware_utc(datetime.fromisoformat(value))
    except (TypeError, ValueError, OverflowError):
        raise DeduplicationStateError("invalid deduplication timestamp") from None


def _ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_datetime(value: datetime) -> str:
    return _ensure_aware_utc(value).isoformat()
