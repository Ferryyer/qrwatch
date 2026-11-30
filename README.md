# QRWatch

[![skills.sh](https://skills.sh/b/Ferryyer/qrwatch?style=flat-square)](https://skills.sh/Ferryyer/qrwatch)

QRWatch is a local Windows QR detection watcher and Agent Skill. It captures desktop monitors, detects and decodes QR codes with OpenCV, suppresses duplicate alerts within a configurable time window, and dispatches notifications safely.

> **中文简介**：隐私安全的本地 Windows 桌面二维码巡检与提醒工具（基于 `mss` + `OpenCV` + `pystray`），默认启用 `dry-run` 安全模式，仅以 SHA-256 哈希记录去重状态（绝不落盘明文二维码内容），支持单次截屏检测、后台轮询、系统托盘控制、QQ 邮箱 / 标准 SMTP 邮件通知以及 PyInstaller 单目录打包。

## Features

- **Safe by default (`dry-run`)**: Logs redacted metadata without sending external notifications until live delivery is explicitly enabled.
- **Privacy-conscious deduplication**: Stores SHA-256 payload hashes (never raw QR contents) in a local JSON state file so repeated scans are suppressed across restarts.
- **Multiple operating modes**:
  - One-shot check without screen capture
  - One-shot screen capture and QR detection (`--capture-once`, `--save-capture`)
  - Continuous background watcher (`--run`)
  - Windows system tray app (`--tray`)
- **Email notifications**: Built-in SSL/STARTTLS SMTP notifier compatible with QQ Mail (`qq-mail`) and standard SMTP servers (`email`).
- **Optional screenshot retention**: Automatic pruning by maximum file count and age in days.
- **Windows standalone build**: PyInstaller spec and PowerShell build script for `QRWatch.exe`.

## Setup

### Option 1: Conda environment (recommended on Windows)

```powershell
conda env create -f environment.yml
conda activate qrwatch
pip install -e ".[dev]"
```

### Option 2: Python virtual environment (`pip`)

Requires Python 3.11 or newer:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Verify the installation:

```powershell
python -m pytest
```

### Install Companion Agent Skill (Claude Code / Codex / Cursor / Antigravity)

```bash
npx skills add Ferryyer/qrwatch
```

## Usage

### Dry-Run Mode (Default)

By default, `QRWATCH_DRY_RUN=true` and `QRWATCH_NOTIFY_PROVIDER=dry-run`. No external messages are sent, and QR payload contents are never printed or written to disk.

```powershell
# Exercise notifier composition without capturing the screen
python -m qrwatch

# Capture the primary monitor once and print detection/deduplication counts
python -m qrwatch --capture-once

# Capture all monitors (index 0) and save a single PNG frame for inspection
python -m qrwatch --capture-once --monitor 0 --save-capture capture.png
```

### Continuous Background Mode

Run the periodic capture-and-notify loop in the foreground console until stopped with `Ctrl+C`:

```powershell
python -m qrwatch --run
python -m qrwatch --run --interval 15 --monitor 1 --log-level INFO
```

### System Tray Mode

Launch the desktop tray icon in the active Windows user session:

```powershell
python -m qrwatch --tray
```

Tray menu controls:

- **Status**: Shows `stopped`, `running`, `paused`, or `degraded`
- **Start / Pause / Resume**: Control the background capture worker
- **Capture once**: Trigger an immediate capture-and-detect cycle
- **Open logs / Open screenshots / Open settings file**: Open local runtime directories or `config.env`
- **Exit**: Stop the background worker cleanly and close the tray icon

### Enabling Live Email Alerts (QQ Mail / SMTP)

1. Copy `.env.example` to `.env` (or edit `%LOCALAPPDATA%\QRWatch\config.env` when running the packaged app).
2. Set your SMTP credentials and switch off dry-run mode:

```env
QRWATCH_NOTIFY_PROVIDER=qq-mail
QRWATCH_DRY_RUN=false
QRWATCH_SMTP_HOST=smtp.qq.com
QRWATCH_SMTP_PORT=465
QRWATCH_SMTP_USERNAME=your-address@qq.com
QRWATCH_SMTP_PASSWORD=your-local-authorization-code
QRWATCH_NOTIFY_TO=receiver@example.com
```

3. Run with `--config .env`:

```powershell
python -m qrwatch --config .env --capture-once
python -m qrwatch --config .env --tray
```

## Configuration

Configuration is loaded from an optional dotenv-style file (`--config` or `QRWATCH_CONFIG_FILE`) and overridden by process environment variables. Runtime files default to `%LOCALAPPDATA%\QRWatch`.

| Variable | Default | Description |
| --- | --- | --- |
| `QRWATCH_CONFIG_FILE` | *(unset)* | Optional path to a dotenv config file. |
| `QRWATCH_INTERVAL_SECONDS` | `30` | Seconds between background capture cycles. |
| `QRWATCH_MONITOR_INDEX` | `1` | `mss` monitor index (`1` = primary, `0` = all monitors). |
| `QRWATCH_NOTIFY_PROVIDER` | `dry-run` | Notifier provider (`dry-run`, `qq-mail`, `email`). |
| `QRWATCH_DRY_RUN` | `true` | Keep `true` to suppress real network sends. |
| `QRWATCH_CREDENTIAL_SOURCES` | `env` | Comma-separated credential source labels. |
| `QRWATCH_DEDUP_WINDOW_SECONDS` | `300` | Seconds to suppress repeated identical QR payloads. |
| `QRWATCH_STATE_PATH` | `%LOCALAPPDATA%\QRWatch\dedup-state.json` | JSON file storing hashed deduplication state. |
| `QRWATCH_LOG_DIR` | `%LOCALAPPDATA%\QRWatch\logs` | Directory for rotating `qrwatch.log` files. |
| `QRWATCH_LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `QRWATCH_SCREENSHOT_DIR` | `%LOCALAPPDATA%\QRWatch\screenshots` | Directory for retained screenshots. |
| `QRWATCH_SAVE_SCREENSHOTS` | `false` | Retain captured PNGs automatically during runs. |
| `QRWATCH_SCREENSHOT_MAX_COUNT` | `200` | Maximum number of retained screenshots. |
| `QRWATCH_SCREENSHOT_MAX_AGE_DAYS` | `1` | Maximum age (in days) for retained screenshots. |
| `QRWATCH_SMTP_HOST` | `smtp.qq.com` | SMTP server hostname. |
| `QRWATCH_SMTP_PORT` | `465` | SMTP server port. |
| `QRWATCH_SMTP_USE_SSL` | `true` | Use `SMTP_SSL` (`true`) or `STARTTLS` (`false`). |
| `QRWATCH_SMTP_TIMEOUT_SECONDS` | `10` | SMTP connection timeout in seconds. |
| `QRWATCH_SMTP_USERNAME` | *(unset)* | SMTP login username. |
| `QRWATCH_SMTP_PASSWORD` | *(unset)* | SMTP password or authorization code. |
| `QRWATCH_NOTIFY_FROM` | `QRWATCH_SMTP_USERNAME` | Optional `From` header override. |
| `QRWATCH_NOTIFY_TO` | *(unset)* | Recipient email address for alerts. |

## Building the Windows Executable

QRWatch uses PyInstaller to bundle a windowed Windows executable (`dist\QRWatch\QRWatch.exe`) that defaults to tray mode and creates `%LOCALAPPDATA%\QRWatch\config.env` on first launch.

```powershell
# Using the helper script (conda environment "qrwatch")
.\tools\build_windows_executable.ps1

# Or directly with PyInstaller
pip install -e ".[packaging]"
pyinstaller --noconfirm --clean packaging\qrwatch.spec
```

See [docs/PACKAGING.md](docs/PACKAGING.md) and [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) for more details.

## License

[MIT](LICENSE)
