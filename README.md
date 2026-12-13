# QRWatch

[![skills.sh](https://skills.sh/b/Ferryyer/qrwatch?style=flat-square)](https://skills.sh/Ferryyer/qrwatch)

QRWatch is a local Windows QR detection watcher and Agent Skill. It captures desktop monitors, detects and decodes QR codes with OpenCV, suppresses duplicate alerts within a configurable time window, and dispatches notifications safely.

> **中文简介**：隐私安全的本地 Windows 桌面二维码巡检与提醒工具（基于 `mss` + `OpenCV` + `pystray`），默认启用 `dry-run` 安全模式，仅以 SHA-256 哈希记录去重状态（绝不落盘明文二维码内容），支持单次截屏检测、后台轮询、系统托盘控制、QQ 邮箱 / 标准 SMTP 邮件通知以及 PyInstaller 单目录打包。

## First run · 首次运行

Try QR detection and duplicate suppression without sharing your screen, reading your settings or sending mail. From the repository root in a Python 3.11+ virtual environment, run the following commands.

在项目根目录用 Python 3.11+ 虚拟环境运行。示例在内存中生成二维码，用 OpenCV 识别三次，临时去重记录在结束时清理。不读取个人配置、不截屏、不发邮件。

```powershell
python -m pip install -e .
python -m qrwatch --demo
```

```text
QRWatch offline demo
provider=dry-run capture=disabled state=temporary
t=0s detected=1 eligible=1 suppressed=0
t=1s detected=1 eligible=0 suppressed=1
t=300s detected=1 eligible=1 suppressed=0
notifications_sent=0
notifications_failed=0
```

Time is simulated. The repeat at one second is suppressed. At 300 seconds a new scan becomes eligible again. The demo runs on its own or with `--dry-run`. Other options are rejected. Once dependencies are installed, the demo works offline without a desktop.

这里使用模拟时间，无需等待五分钟。第二次识别被抑制，到达 300 秒边界时再次获得提醒资格。安装依赖后可以离线运行。示例可单独运行或搭配 `--dry-run`，其他参数会报错。

Use `python -m qrwatch` without arguments to check the configured provider and startup settings without taking a screenshot.

The installed `qrwatch` command also works from any folder. If a script used the former `python qrwatch.py` launcher, switch it to `python -m qrwatch`.

## Features

- **Safe by default (`dry-run`)**: Logs redacted metadata without sending external notifications until live delivery is explicitly enabled.
- **Privacy-conscious deduplication**: Stores SHA-256 payload hashes (never raw QR contents) in a local JSON state file so repeated scans are suppressed across restarts.
- **Multiple operating modes**:
  - Local demo with one synthetic QR code and disposable state
  - One-shot check without screen capture
  - One-shot screen capture and QR detection (`--capture-once`, `--save-capture`)
  - Continuous background watcher (`--run`)
  - Windows system tray app (`--tray`)
- **Email notifications**: Built-in SSL/STARTTLS SMTP notifier compatible with QQ Mail (`qq-mail`) and standard SMTP servers (`email`).
- **Optional screenshot retention**: Limit automatically saved monitor screenshots by file count and age.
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

By default, `QRWATCH_DRY_RUN=true` and `QRWATCH_NOTIFY_PROVIDER=dry-run`. No external messages are sent. Logs and deduplication state exclude the decoded QR text. A screenshot saved with `--save-capture` or automatic retention can still show the original code.

```powershell
# Exercise notifier composition without capturing the screen
python -m qrwatch

# Capture the primary monitor once and print detection/deduplication counts
python -m qrwatch --capture-once

# Capture all monitors (index 0) and save a single PNG frame for inspection
python -m qrwatch --capture-once --monitor 0 --save-capture capture.png
```

### Shared deduplication state / 多实例去重

Use the same local `QRWATCH_STATE_PATH` for scans that should share a suppression window. QRWatch locks an empty `.lock` file next to the JSON while reading and replacing it. Leave the lock file in place, including between restarts. Lock ownership ends when the file handle closes. A busy writer can delay another scan for up to five seconds. On Windows, if access to the final replacement is denied, the writer can retry that operation up to five times with 310 ms of scheduled waits in total. This never starts a new notification attempt. An invalid file stops the affected cycle and stays untouched. Inspect it locally or restore a known good copy with all writers stopped.

Only hashes, times and observation counts are saved in the version 1 entries. A notification decision is recorded before delivery, so a send failure can still suppress a repeat during the window. The count records observations and does not confirm receipt.

需要共用去重窗口的实例请使用同一份本地状态文件。相邻的空 `.lock` 文件用于协调写入，程序退出后仍会保留。Windows 替换文件遇到访问或共享冲突时，只重试替换操作，最多额外五次，计划等待合计 310 毫秒。检测到文件损坏或等待锁超时，本次处理会停止，原记录不会被清空。暂停所有写入后再检查文件或恢复备份。去重记录在发送前写入，发送失败时窗口内的重复提醒仍可能被抑制。

### When a notification fails / 通知失败

A one-shot capture now exits with **1** if any notification is incomplete. It still prints the counts on stdout and a warning on stderr. Check scripts that previously assumed exit 0. An ordinary dry run or a scan with only suppressed matches still exits with 0.

- `notifications_sent` counts messages accepted for every recipient by the SMTP server. Acceptance does not guarantee inbox delivery.
- `notifications_failed` includes partial refusals and missing confirmations. Other codes in the same frame are still attempted. Some recipients may already have received mail.
- QRWatch never replays the failed message. A fresh detection at or after the configured window can trigger another attempt. Check the provider before manually retrying. Restarting with the same state file keeps the original window.

单次捕获只要有通知未获完整确认，退出码就从 0 改为 **1**。标准输出保留计数，标准错误给出提示。请检查依赖原退出码的脚本，尤其是自动重试逻辑。SMTP 接受不保证到达收件箱。部分拒收或超时后，部分收件人仍可能收到邮件。程序会继续处理同一帧的其他码。窗口到期后重新检测到相同内容才有机会再次提醒，重启不会清除同一状态文件的记录。

### Continuous Background Mode

Run the periodic capture-and-notify loop in the foreground console until stopped with `Ctrl+C`:

```powershell
python -m qrwatch --run
python -m qrwatch --run --interval 15 --monitor 1 --log-level INFO
```

A normal foreground shutdown exits with code 0. If the current cycle has not finished within the five-second shutdown wait, the foreground command reports an unconfirmed stop and exits with code 1. An in-flight notification may already have reached its provider. Check before retrying.

前台模式收到停止请求时会等待当前任务结束。五秒内未能确认停止时返回 1。通知可能已被服务端接收，重试前请先核对。

### System Tray Mode

Launch the desktop tray icon in the active Windows user session:

```powershell
python -m qrwatch --tray
```

The first two rows show the worker status and counts since this tray process started.
In dry-run mode, **eligible** counts alerts that passed deduplication. In live mode,
**accepted** and **incomplete** show the outcomes of the notification attempts.
**Suppressed** counts repeat observations in either mode. The counts include manual
captures, survive pauses and reset on exit. They are kept in memory only.

托盘前两行显示监控状态和本次启动以来的通知计数。试运行显示通过去重的提醒数，正式模式显示已完整接受和未完整确认的数量。
重复观察被抑制的次数单独统计。手动捕获也计入，暂停或下一轮没有新码都不会清零。退出后计数清空，原有去重文件保留。
通知失败时，后台会在警告日志中提示去重窗口。通知结果和捕获状态分别显示。

Tray controls

- **Status** shows `stopped`, `running`, `paused`, `degraded` or `stopping`
- **Start / Pause / Resume**: Control the background capture worker
- **Capture once**: Trigger an immediate capture-and-detect cycle
- **Open logs / Open screenshots / Open settings file**: Open local runtime directories or `config.env`
- **Exit** stops new captures and closes the tray after the current cycle finishes.

During **stopping**, the tray waits for an active capture or notification to return. It does not start another cycle. A stalled backend can delay exit. Pausing still allows an explicit **Capture once**. Restarting a stopped controller retains its session counts.

选择退出后，托盘显示 `stopping`，等待当前操作返回，不再接受新的巡检或手动捕获。若底层操作卡住，退出也会延迟。暂停期间仍可单次手动捕获。同一进程内重启后台任务会保留通知计数。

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

### Timing limits · 时间设置

Use positive, finite durations. Fractional values such as `0.25` seconds and `0.5` days are valid. The capture interval and SMTP timeout accept one microsecond through the platform's [threading timeout limit](https://docs.python.org/3/library/threading.html#threading.TIMEOUT_MAX). Actual scheduling precision depends on the OS. The repeat window and retention age must fit a positive Python `timedelta` after rounding. The CLI rejects invalid settings with exit code 2 before monitoring or cleanup starts.

间隔和邮件超时按秒填写，截图保留期按天填写。使用有限正数。重复提醒窗口与保留期按微秒舍入后必须仍大于零。截图恰好达到保留时长时不会因超龄被清理，数量上限仍独立生效。配置无效时命令行返回 2，不启动巡检和清理。

### Screenshot cleanup · 截图清理

Use a dedicated screenshot folder. With automatic saving enabled, QRWatch checks this folder at background startup and after each automatic save. Only regular files matching its monitor naming pattern, such as `qrwatch-20260510T120000000000-monitor-1.png`, count toward the limits. Cleanup uses modification time. Keep this name format reserved for automatic captures. Other PNGs, symbolic links and nested files are skipped.

关闭自动保存也会停止自动清理，已有截图会留在原处。启用后，后台启动和每次自动保存时会按文件修改时间清理超龄或超量的截图。请使用专用目录，手动保存时避开上面的自动命名格式。截图可能包含敏感内容，`dry-run` 只限制通知发送。

Turning off automatic saving also stops cleanup and leaves existing files in place. Dry-run suppresses notification delivery. Saved images can still contain sensitive content.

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
