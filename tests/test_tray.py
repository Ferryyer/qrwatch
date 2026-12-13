"""Exercise menu descriptors and worker updates without a desktop or a camera."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest

from qrwatch.app import RunSummary
from qrwatch.background import BackgroundController
from qrwatch.config import load_config
from qrwatch.tray import run_tray


def cycle(*, dry_run=False, eligible=0, accepted=0, failed=0, suppressed=0):
    return RunSummary(
        dry_run=dry_run,
        interval_seconds=60,
        notifier_provider="dry-run" if dry_run else "email",
        credential_sources=(),
        capture_enabled=True,
        notification_events_count=eligible,
        notifications_sent=accepted,
        notifications_failed=failed,
        suppressed_events_count=suppressed,
    )


def fake_app(*summaries, dry_run=False):
    config = replace(
        load_config(env={}),
        interval_seconds=60,
        dry_run=dry_run,
        notifier_provider="dry-run" if dry_run else "email",
        dedup_window_seconds=17.5,
    )
    return Mock(
        spec=["config", "capture_once"],
        config=config,
        capture_once=Mock(side_effect=summaries),
    )


@pytest.mark.parametrize("dry_run", [True, False])
def test_menu_preserves_worker_totals_across_manual_scans_and_pause(
    monkeypatch, dry_run, caplog
):
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    import pystray

    first = cycle(
        dry_run=dry_run, eligible=2, accepted=int(not dry_run), failed=int(not dry_run)
    )
    app = fake_app(
        first,
        cycle(dry_run=dry_run, suppressed=2),
        cycle(dry_run=dry_run),
        dry_run=dry_run,
    )
    monkeypatch.setattr("qrwatch.tray.QRWatchApp", lambda _config: app)
    monkeypatch.setattr("qrwatch.tray.configure_logging", lambda *args, **kwargs: None)
    captured = Event()

    def refresh(icon):
        label = icon.menu.items[1].text
        if "2 eligible" in label or "1 incomplete" in label:
            captured.set()

    def run(icon):
        status, delivery = icon.menu.items[:2]
        controls = {item.text: item for item in icon.menu.items if item.enabled}
        assert not delivery.enabled
        assert "stopped" in status.text
        assert not app.capture_once.called
        controls["Start"](icon)
        try:
            assert captured.wait(3)
            assert "running" in status.text
            assert "0 suppressed" in delivery.text
            next(item for item in icon.menu.items if item.text == "Pause")(icon)
            controls["Capture once"](icon)
            controls["Capture once"](icon)
            assert "paused" in status.text
            assert "2 suppressed" in delivery.text
            if dry_run:
                assert "2 eligible" in delivery.text
                assert "accepted" not in delivery.text
            else:
                assert "1 accepted" in delivery.text
                assert "1 incomplete" in delivery.text
        finally:
            controls["Exit"](icon)
        assert "stopped" in status.text
        assert app.capture_once.call_count == 3

    monkeypatch.setattr(pystray.Icon, "run", run)
    monkeypatch.setattr(pystray.Icon, "update_menu", refresh)
    assert run_tray(app.config) == 0
    if dry_run:
        assert "No automatic retry" not in caplog.text
    else:
        assert "17.5s" in caplog.text
        assert caplog.text.count("No automatic retry") == 1


def test_manual_totals_are_atomic_and_status_can_be_read_during_refresh():
    count = 200
    summary = cycle(eligible=1, accepted=1, suppressed=2)
    app = fake_app(*([summary] * count))
    observed = []

    def refresh():
        observed.append(controller.notification_totals)

    controller = BackgroundController(app, on_change=refresh)
    with ThreadPoolExecutor(max_workers=8) as workers:
        assert (
            list(workers.map(lambda _: controller.capture_now(), range(count)))
            == [summary] * count
        )
    totals = controller.notification_totals
    assert totals.accepted == totals.eligible == count
    assert totals.suppressed == 2 * count
    assert totals.incomplete == 0
    assert len(observed) == count
    assert all(row.suppressed == 2 * row.accepted for row in observed)


def test_empty_scan_and_broken_tray_refresh_do_not_mask_delivery_failures(caplog):
    first = cycle(eligible=1, failed=1)
    app = fake_app(first, cycle())
    refresh = Mock(side_effect=RuntimeError("private-marker"))
    controller = BackgroundController(app, on_change=refresh)
    assert controller.capture_now() == first
    assert controller.capture_now().notification_events_count == 0
    assert controller.notification_totals.incomplete == 1
    assert controller.last_error is None
    refresh.assert_called_once_with()
    assert "17.5s" in caplog.text
    assert "private-marker" not in caplog.text
    assert not controller.is_alive


def test_manual_capture_recovers_after_an_error_without_starting_worker():
    app = fake_app(RuntimeError("detector unavailable"), cycle(eligible=1, accepted=1))
    controller = BackgroundController(app)
    assert controller.capture_now() is None
    assert controller.status == "degraded"
    assert controller.capture_now().notifications_sent == 1
    assert controller.notification_totals.accepted == 1
    assert controller.status == "stopped"
    assert not controller.is_alive


def test_tray_closes_worker_when_backend_exits_without_menu_action(monkeypatch):
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    import pystray

    captured = Event()
    app = fake_app(cycle(dry_run=True, eligible=1), dry_run=True)
    controller = None

    def create_controller(*args, **kwargs):
        nonlocal controller
        controller = BackgroundController(*args, **kwargs)
        return controller

    def refresh(icon):
        if "1 eligible" in icon.menu.items[1].text:
            captured.set()

    def run(icon):
        next(item for item in icon.menu.items if item.text == "Start")(icon)
        assert captured.wait(3)
        raise RuntimeError("backend stopped")

    monkeypatch.setattr("qrwatch.tray.BackgroundController", create_controller)
    monkeypatch.setattr("qrwatch.tray.QRWatchApp", lambda _config: app)
    monkeypatch.setattr("qrwatch.tray.configure_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(pystray.Icon, "run", run)
    monkeypatch.setattr(pystray.Icon, "update_menu", refresh)
    with pytest.raises(RuntimeError, match="backend stopped"):
        run_tray(app.config)
    assert controller.status == "stopped"
    assert not controller.is_alive


@pytest.mark.parametrize("fail", [True, False])
def test_shutdown_does_not_report_stopped_or_accept_more_work_before_exit(fail):
    entered, finish, drained = Event(), Event(), Event()
    app = fake_app(dry_run=True)

    def delayed_capture(*, monitor_index):
        entered.set()
        if not finish.wait(5):
            raise TimeoutError("test did not release capture")
        if fail:
            raise RuntimeError("failed while stopping")
        return cycle(dry_run=True, eligible=1)

    app.capture_once.side_effect = delayed_capture
    observations = []

    def observe():
        observations.append(controller.status)
        if controller.status == "stopped":
            drained.set()

    controller = BackgroundController(app, on_change=observe)
    controller.start()
    try:
        assert entered.wait(3)
        assert controller.stop(timeout=0) is False
        assert controller.is_alive
        assert controller.status == "stopping"
        controller.start()
        controller.resume()
        controller.pause()
        assert controller.status == "stopping"
        assert controller.capture_now() is None
        assert app.capture_once.call_count == 1
        assert not drained.is_set()
    finally:
        finish.set()
        controller.stop(timeout=3)
    assert drained.wait(2)
    assert controller.status == "stopped"
    assert not controller.is_alive
    assert observations[observations.index("stopping") :].count("stopped") == 1
    assert set(observations[observations.index("stopping") :]) == {
        "stopping",
        "stopped",
    }
    assert controller.notification_totals.eligible == (0 if fail else 1)
    assert controller.stop(timeout=0) is True


def test_concurrent_start_and_resume_share_one_worker_and_allow_clean_restart():
    entered, release = Event(), Event()
    app = fake_app(dry_run=True)

    def capture(*, monitor_index):
        entered.set()
        assert release.wait(5)
        return cycle(dry_run=True, eligible=1)

    app.capture_once.side_effect = capture
    controller = BackgroundController(app)
    for attempt in range(2):
        entered.clear()
        release.clear()
        try:
            with ThreadPoolExecutor(max_workers=8) as workers:
                list(
                    workers.map(
                        lambda i: controller.resume() if i % 2 else controller.start(),
                        range(40),
                    )
                )
            assert entered.wait(3)
            assert app.capture_once.call_count == attempt + 1
            assert controller.status == "running"
        finally:
            release.set()
            assert controller.stop(timeout=3)
        assert controller.status == "stopped"
        assert controller.notification_totals.eligible == attempt + 1


def test_stop_in_worker_callback_does_not_join_itself_or_start_a_capture():
    requested = Event()
    outcomes = []
    app = fake_app(dry_run=True)

    def observe():
        if controller.status == "running":
            outcomes.append(controller.stop(timeout=0))
            requested.set()

    controller = BackgroundController(app, on_change=observe)
    controller.start()
    try:
        assert requested.wait(3)
    finally:
        controller.stop(timeout=3)
    assert outcomes == [False]
    assert controller.status == "stopped"
    assert not app.capture_once.called


@pytest.mark.parametrize("broken_menu", [False, True])
def test_slow_tray_exit_finishes_the_active_cycle_before_closing(
    monkeypatch, broken_menu
):
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    import pystray

    entered, release, closed, observed = Event(), Event(), Event(), Event()
    app = fake_app(dry_run=True)
    stops = []

    def capture(*, monitor_index):
        entered.set()
        assert release.wait(5)
        return cycle(dry_run=True, eligible=1)

    def refresh(icon):
        if "stopping" in icon.menu.items[0].text:
            observed.set()
            if broken_menu:
                raise RuntimeError("menu unavailable")

    def close(icon):
        stops.append(icon.menu.items[0].text)
        closed.set()

    def run(icon):
        controls = {item.text: item for item in icon.menu.items if item.enabled}
        controls["Start"](icon)
        try:
            assert entered.wait(3)
            controls["Exit"](icon)
            assert observed.is_set()
            assert not closed.is_set()
            assert "stopping" in icon.menu.items[0].text
            for label in ("Start", "Capture once", "Exit"):
                assert not controls[label].enabled
                controls[label](icon)
            assert app.capture_once.call_count == 1
        finally:
            release.set()
        assert closed.wait(3)
        assert "1 eligible" in icon.menu.items[1].text

    app.capture_once.side_effect = capture
    monkeypatch.setattr("qrwatch.tray.QRWatchApp", lambda config: app)
    monkeypatch.setattr("qrwatch.tray.configure_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(pystray.Icon, "run", run)
    monkeypatch.setattr(pystray.Icon, "update_menu", refresh)
    monkeypatch.setattr(pystray.Icon, "stop", close)
    assert run_tray(app.config) == 0
    assert stops == ["Status: stopped"]


def test_foreground_reports_unconfirmed_shutdown(monkeypatch):
    controller = BackgroundController(fake_app(dry_run=True))
    monkeypatch.setattr(controller, "start", lambda: None)
    monkeypatch.setattr(controller, "stop", lambda: False)
    assert controller.run_forever() == 1
