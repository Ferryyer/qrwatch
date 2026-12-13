from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from qrwatch.events import QREvent, hash_payload
from qrwatch.state import DeduplicationStateError, JsonDeduplicationStore, _state_lock

BASE_TIME = datetime(2026, 5, 10, 12, tzinfo=UTC)


def _event(payload: str, *, seconds: int = 0) -> QREvent:
    return QREvent(
        payload=payload,
        payload_hash=hash_payload(payload),
        source="monitor:1",
        detected_at=BASE_TIME + timedelta(seconds=seconds),
    )


@contextmanager
def _state_path(name: str) -> Iterator[Path]:
    with TemporaryDirectory() as directory:
        yield Path(directory) / name


def test_json_store_notifies_new_payload_and_suppresses_repeat_inside_window():
    with _state_path("repeat.json") as path:
        store = JsonDeduplicationStore(path, window_seconds=60)

        first = store.filter_events((_event("secret-payload"),))
        second = JsonDeduplicationStore(path, window_seconds=60).filter_events(
            (_event("secret-payload", seconds=10),)
        )

        assert len(first.notification_events) == 1
        assert len(first.suppressed_events) == 0
        assert len(second.notification_events) == 0
        assert len(second.suppressed_events) == 1

        raw_state = path.read_text(encoding="utf-8")
        assert "secret-payload" not in raw_state
        assert hash_payload("secret-payload") in raw_state


def test_json_store_restart_suppresses_recent_payload():
    with _state_path("restart.json") as path:
        first_store = JsonDeduplicationStore(path, window_seconds=60)
        first_store.filter_events((_event("restart-secret"),))

        restarted_store = JsonDeduplicationStore(path, window_seconds=60)
        result = restarted_store.filter_events((_event("restart-secret", seconds=5),))

        assert len(result.notification_events) == 0
        assert len(result.suppressed_events) == 1


def test_json_store_notifies_repeat_after_window_expires():
    with _state_path("expiry.json") as path:
        store = JsonDeduplicationStore(path, window_seconds=60)

        store.filter_events((_event("secret-payload"),))
        result = store.filter_events((_event("secret-payload", seconds=61),))

        assert len(result.notification_events) == 1
        assert len(result.suppressed_events) == 0
        assert result.decisions[0].payload_seen_before is True
        assert result.decisions[0].reason == "deduplication window expired"


def test_json_store_handles_multiple_qr_codes_in_one_frame():
    with _state_path("multiple.json") as path:
        store = JsonDeduplicationStore(path, window_seconds=60)

        result = store.filter_events(
            (
                _event("payload-a"),
                _event("payload-b"),
                _event("payload-a"),
            )
        )

        assert [event.payload for event in result.notification_events] == [
            "payload-a",
            "payload-b",
        ]
        assert [event.payload for event in result.suppressed_events] == ["payload-a"]

        state = json.loads(path.read_text(encoding="utf-8"))
        assert state["entries"][hash_payload("payload-a")]["seen_count"] == 2
        assert state["entries"][hash_payload("payload-b")]["seen_count"] == 1


def test_worker_and_manual_scan_share_one_decision(tmp_path, monkeypatch):
    path = tmp_path / "dedup.json"
    barrier = threading.Barrier(8)
    load = JsonDeduplicationStore._load

    def slow_read(store):
        state = load(store)
        time.sleep(0.02)
        return state

    monkeypatch.setattr(JsonDeduplicationStore, "_load", slow_read)

    def scan(seconds):
        store = JsonDeduplicationStore(path, window_seconds=60)
        barrier.wait(timeout=10)
        return len(
            store.filter_events(
                (_event("example", seconds=seconds),)
            ).notification_events
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(scan, range(8))) == 1
    entry = json.loads(path.read_text(encoding="utf-8"))["entries"][
        hash_payload("example")
    ]
    assert entry["seen_count"] == 8
    assert entry["first_seen_at"] == BASE_TIME.isoformat()
    assert entry["last_seen_at"] == (BASE_TIME + timedelta(seconds=7)).isoformat()


def _record_batch(path: Path) -> int:
    result = JsonDeduplicationStore(path, window_seconds=60).filter_events(
        (_event("shared"), _event("shared"))
    )
    return len(result.notification_events)


def test_independent_processes_keep_all_observations(tmp_path):
    path = tmp_path / "subfolder" / "state.json"
    with ProcessPoolExecutor(
        max_workers=4, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        assert sum(pool.map(_record_batch, [path] * 12)) == 1
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["entries"][hash_payload("shared")]["seen_count"] == 24
    assert path.with_name("state.json.lock").read_bytes() == b""


def _hold_lock(path, ready):
    with _state_lock(path):
        ready.set()
        time.sleep(60)


def test_busy_store_times_out_and_recovers_after_interrupted_process(
    tmp_path, monkeypatch
):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    store.filter_events((_event("sample"),))
    before = path.read_bytes()
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    writer = ctx.Process(target=_hold_lock, args=(path, ready))
    writer.start()
    try:
        assert ready.wait(timeout=15)
        with monkeypatch.context() as patch:
            patch.setattr("qrwatch.state.LOCK_TIMEOUT_SECONDS", 0.05)
            with pytest.raises(DeduplicationStateError, match="busy"):
                store.filter_events((_event("sample"),))
        assert path.read_bytes() == before
    finally:
        writer.terminate()
        writer.join(timeout=10)
    assert not writer.is_alive()
    assert store.filter_events((_event("sample"),)).suppressed_events


@pytest.mark.parametrize("operation", ["fsync", "replace"])
def test_interrupted_write_preserves_previous_state_and_releases_lock(
    tmp_path, monkeypatch, operation
):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    store.filter_events((_event("first"),))
    original = path.read_bytes()

    def fail(*_args):
        raise OSError("test interruption")

    with monkeypatch.context() as patch:
        patch.setattr(os, operation, fail)
        with pytest.raises(DeduplicationStateError):
            store.filter_events((_event("second"),))
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))
    assert store.filter_events((_event("first"),)).suppressed_events
    assert store.filter_events((_event("second"),)).notification_events


def test_out_of_order_and_naive_utc_events_preserve_the_notification_window(tmp_path):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    first = _event("sample", seconds=10)
    old = replace(first, detected_at=BASE_TIME.replace(tzinfo=None))
    decisions = store.filter_events(
        (first, old, _event("sample", seconds=69))
    ).decisions
    assert [d.should_notify for d in decisions] == [True, False, False]
    entry = json.loads(path.read_text(encoding="utf-8"))["entries"][first.payload_hash]
    assert entry["first_seen_at"] == BASE_TIME.isoformat()
    assert entry["last_notified_at"] == first.detected_at.isoformat()
    assert store.filter_events((_event("sample", seconds=70),)).notification_events


def test_empty_batch_creates_no_files(tmp_path):
    path = tmp_path / "missing" / "state.json"
    assert (
        not JsonDeduplicationStore(path, window_seconds=60).filter_events(()).decisions
    )
    assert not path.parent.exists()


def test_existing_v1_state_preserves_an_offset_and_a_pending_first_notification(
    tmp_path,
):
    path = tmp_path / "state.json"
    event = _event("sample")
    state = {
        "version": 1,
        "entries": {
            event.payload_hash: {
                "seen_count": 1,
                "first_seen_at": "2026-05-10T19:59:50+08:00",
                "last_seen_at": "2026-05-10T19:59:50+08:00",
                "last_notified_at": None,
            }
        },
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    store = JsonDeduplicationStore(path, window_seconds=60)
    assert store.filter_events((event,)).notification_events == (event,)
    entry = json.loads(path.read_text(encoding="utf-8"))["entries"][event.payload_hash]
    assert entry["first_seen_at"] == (BASE_TIME - timedelta(seconds=10)).isoformat()
    assert entry["last_seen_at"] == entry["last_notified_at"] == BASE_TIME.isoformat()
    assert entry["seen_count"] == 2


@pytest.mark.parametrize(
    "original", [b"{", b"\xff", b'{"version":1,"entries":{},"entries":{}}']
)
def test_truncated_or_ambiguous_state_is_left_in_place(tmp_path, original):
    path = tmp_path / "state.json"
    path.write_bytes(original)
    with pytest.raises(DeduplicationStateError):
        JsonDeduplicationStore(path, window_seconds=60).filter_events(
            (_event("sample"),)
        )
    assert path.read_bytes() == original


def test_invalid_payload_hash_is_never_written_or_logged(tmp_path):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    for key in ("raw-marker", "a" * 64):
        with pytest.raises(DeduplicationStateError) as error:
            store.filter_events((replace(_event("raw-marker"), payload_hash=key),))
        assert "raw-marker" not in str(error.value)
        assert not path.exists()


def test_malformed_state_never_rewrites_or_exposes_input(tmp_path):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    store.filter_events((_event("sample"),))
    valid = json.loads(path.read_text(encoding="utf-8"))
    key = hash_payload("sample")
    entry = valid["entries"][key]
    for invalid in (
        {"version": "raw-marker", "entries": {}},
        {"version": 1, "entries": {"raw-marker": entry}},
        {"version": 1, "entries": {key: []}},
        {"version": 1, "entries": {key: dict(entry, last_notified_at="raw-marker")}},
        {"version": 1, "entries": {key: dict(entry, seen_count="raw-marker")}},
        {"version": 1, "entries": {key: dict(entry, payload="raw-marker")}},
    ):
        original = json.dumps(invalid).encode()
        path.write_bytes(original)
        with pytest.raises(DeduplicationStateError) as error:
            store.filter_events((_event("different"),))
        assert "raw-marker" not in str(error.value)
        assert path.read_bytes() == original


@pytest.mark.parametrize("winerror", [5, 32])
def test_temporary_windows_denial_retries_only_the_same_replace(
    tmp_path, monkeypatch, winerror
):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    event = _event("sample")
    store.filter_events((event,))
    sources = []
    original = os.replace

    def busy(source, target):
        sources.append(source)
        if len(sources) <= 2:
            error = PermissionError("temporarily busy")
            error.winerror = winerror
            raise error
        return original(source, target)

    monkeypatch.setattr(os, "replace", busy)
    assert store.filter_events((event,)).suppressed_events
    assert len(sources) == 3 and len(set(sources)) == 1
    assert (
        json.loads(path.read_text(encoding="utf-8"))["entries"][event.payload_hash][
            "seen_count"
        ]
        == 2
    )
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize(
    ("winerror", "attempts"), [(5, 6), (32, 6), (None, 1), (87, 1)]
)
def test_persistent_denial_leaves_the_previous_decision_intact(
    tmp_path, monkeypatch, winerror, attempts
):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    store.filter_events((_event("first"),))
    original = path.read_bytes()
    calls = []
    waits = []

    def denied(source, target):
        calls.append(source)
        error = PermissionError("access denied")
        error.winerror = winerror
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", denied)
        patch.setattr(time, "sleep", waits.append)
        with pytest.raises(DeduplicationStateError, match="failed to save"):
            store.filter_events((_event("second"),))
    assert len(calls) == attempts
    assert len(waits) == attempts - 1
    assert sum(waits) <= 0.32
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))
    assert store.filter_events((_event("second"),)).notification_events


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing semantics")
def test_windows_reader_closing_after_replace_denial(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    store = JsonDeduplicationStore(path, window_seconds=60)
    event = _event("sample")
    store.filter_events((event,))
    original = os.replace

    with path.open("rb") as reader:

        def replace_then_release_reader(source, target):
            try:
                return original(source, target)
            finally:
                reader.close()

        monkeypatch.setattr(os, "replace", replace_then_release_reader)
        assert store.filter_events((event,)).suppressed_events

    entry = json.loads(path.read_text(encoding="utf-8"))["entries"][event.payload_hash]
    assert entry["seen_count"] == 2
    assert not list(tmp_path.glob("*.tmp"))
