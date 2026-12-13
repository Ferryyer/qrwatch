---
name: qrwatch
description: >-
  Configure, operate, test, and package QRWatch: a privacy-safe Windows desktop QR-code screen watcher (mss + OpenCV + pystray) with dry-run-by-default execution, SHA-256 payload-hash deduplication, bounded screenshot retention, QQ Mail / SMTP alerts, and PyInstaller QRWatch.exe packaging.
  Use when capturing desktop QR codes (--capture-once, --save-capture, --run, --tray), setting up QRWATCH_* dotenv email alerts, diagnosing capture/OpenCV/SMTP errors mid-run, or building standalone Windows executables.
  触发词：Windows 屏幕二维码监控与识别、QRWatch 桌面托盘扫码提醒、QQ 邮箱/SMTP 二维码变动通知、PyInstaller 打包。
  Do NOT log or persist raw decoded QR payloads, disable dry-run without explicit user configuration, or commit .env files and SMTP authorization codes.
license: MIT
compatibility: Python 3.11+ (mss, numpy, opencv-python, pillow, pystray, python-dotenv); active Windows desktop session required for live tray and screen capture
---

# QRWatch

Operate, configure, verify, and package `QRWatch` (`python -m qrwatch`), a local Windows QR detection watcher that captures desktop monitors (`mss`), decodes QR codes (`OpenCV`), deduplicates alerts via SHA-256 payload hashes, and dispatches optional QQ Mail / SMTP notifications.

## Workflow & Reference Routing

**Anti-eager-read rule:** Match the user's immediate task first and read only the relevant reference section when needed; do not preload `references/` or run `--help` blindly at startup.

| Active task or condition | Action & on-demand reference |
| --- | --- |
| Run an offline demo (`--demo`), dry-run smoke check, single-frame capture (`--capture-once`), continuous loop (`--run`), or tray (`--tray`) | Follow **Core Commands** below (`QRWATCH_DRY_RUN=true` is the safe default). |
| Run automated offline unit tests (`pytest`) | Run `python -m pytest` (uses synthetic fixtures, never captures real screens or sends mail). |
| Configure live QQ Mail / SMTP alerts (`.env` / `QRWATCH_*`), deduplication window, or screenshot pruning | Read [operations-and-packaging.md](references/operations-and-packaging.md#dotenv-and-smtp-configuration). |
| Build standalone `QRWatch.exe` with PyInstaller or troubleshoot Windows tray/capture issues | Read [operations-and-packaging.md](references/operations-and-packaging.md#pyinstaller-windows-packaging-and-troubleshooting). |

## Core Commands

```powershell
# Install editable with test dependencies (Python 3.11+)
pip install -e ".[dev]"
python -m pytest

# Try detection and deduplication first. Isolated from config, capture and mail.
python -m qrwatch --demo

# Check configured startup (no screen capture or network send)
python -m qrwatch

# Single-frame capture on primary monitor (1) or all monitors (0)
python -m qrwatch --capture-once --monitor 1
python -m qrwatch --capture-once --monitor 0 --save-capture capture.png

# Continuous background loop or Windows system tray
python -m qrwatch --run --interval 15 --monitor 1
python -m qrwatch --tray --config .env
```

## CLI Exit-Code & Runtime State Dispatch

| Observed state / output | Meaning & next action |
| --- | --- |
| Exit `0` with `QRWatch offline demo` | A generated QR was decoded at three simulated times, with the middle observation suppressed. No desktop, mail or persistent user state is involved. |
| Exit `0` with `QR Watch started in dry-run mode` | Safe default active (`QRWATCH_DRY_RUN=true` or `--dry-run`); external sends suppressed while `qr_detections` and `suppressed_events` still increment. |
| Exit `0` with `suppressed_events > 0` | A matching code was seen within the configured window. A new detection becomes eligible when that window expires. Use a positive `--dedup-window` value. |
| Exit `1` with `notifications_failed > 0` | A one-shot capture had an incomplete notification. Some recipients may have received mail. Check the provider locally before retrying. Restarting does not reset the saved window. |
| Tray shows incomplete notifications | Check the provider before retrying. The session counts include manual scans and survive pauses. They reset at process exit. A suppressed observation does not confirm an earlier send. |
| Tray status `stopping` | Wait for the active cycle to finish. Another start or manual scan cannot interrupt shutdown. A stalled backend can delay exit. |
| Exit `1` after a foreground stop request | The worker did not finish within the shutdown wait. Check the local provider outcome before retrying. |
| Tray status `degraded` | Inspect the local log for capture or detection errors. Keep screenshots, QR contents and settings private. |
| Exit `2` (`ConfigError`) | Invalid CLI flag, missing required SMTP setting when `QRWATCH_DRY_RUN=false`, or malformed `.env` value; fix the reported variable without echoing secrets in chat. |
| Exit `2` (`CaptureBackendUnavailable` / `DetectorBackendUnavailable`) | Headless/non-desktop session or missing `mss` / `opencv-python` runtime libraries; install `.[dev]` or run capture modes inside an active desktop session. |

## Privacy & Safety Invariants

- **Hash-only persistence**: Keep `dedup-state.json` and logs restricted to SHA-256 payload digests and redacted metadata—never log or save raw decoded QR strings.
- **Secret isolation**: Keep `.env`, `%LOCALAPPDATA%\QRWatch\config.env`, SMTP passwords/QQ authorization codes, and captured `screenshots/` untracked and out of chat output.
