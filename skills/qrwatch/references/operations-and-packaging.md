# Operations, SMTP Configuration & Packaging

## Dotenv and SMTP Configuration

Copy `.env.example` to an untracked `.env` (or `%LOCALAPPDATA%\QRWatch\config.env` for packaged builds). Live delivery requires both a live provider (`qq-mail` or `email`) and `QRWATCH_DRY_RUN=false`:

```env
QRWATCH_NOTIFY_PROVIDER=qq-mail
QRWATCH_DRY_RUN=false
QRWATCH_SMTP_HOST=smtp.qq.com
QRWATCH_SMTP_PORT=465
QRWATCH_SMTP_USE_SSL=true
QRWATCH_SMTP_USERNAME=your-address@qq.com
QRWATCH_SMTP_PASSWORD=your-local-authorization-code
QRWATCH_NOTIFY_TO=receiver@example.com
QRWATCH_INTERVAL_SECONDS=30
QRWATCH_MONITOR_INDEX=1
QRWATCH_DEDUP_WINDOW_SECONDS=300
QRWATCH_SAVE_SCREENSHOTS=false
QRWATCH_SCREENSHOT_MAX_COUNT=200
QRWATCH_SCREENSHOT_MAX_AGE_DAYS=1
```

- **QQ Mail (`qq-mail`)**: Uses `smtp.qq.com:465` (`QRWATCH_SMTP_USE_SSL=true`) with a QQ Mail third-party SMTP authorization code (never your main QQ account password).
- **Generic SMTP (`email`)**: Supports either implicit TLS (`QRWATCH_SMTP_USE_SSL=true`, typically port `465`) or `STARTTLS` (`QRWATCH_SMTP_USE_SSL=false`, typically port `587`).
- **Screenshot pruning** applies only when `QRWATCH_SAVE_SCREENSHOTS=true`. Use a dedicated folder and reserve names like `qrwatch-20260510T120000000000-monitor-1.png` for automatic captures. Only regular files with this name pattern count toward the age and count limits. Disabling automatic saving also stops cleanup. Dry-run can still save images if requested.

## PyInstaller Windows Packaging and Troubleshooting

Build the standalone windowed executable (`dist\QRWatch\QRWatch.exe`), which defaults to `--tray` mode and initializes `%LOCALAPPDATA%\QRWatch\config.env` on first launch:

```powershell
# PowerShell build helper (activates conda env "qrwatch" if used)
.\tools\build_windows_executable.ps1

# Direct PyInstaller invocation from an active Python 3.11+ venv
pip install -e ".[packaging]"
pyinstaller --noconfirm --clean packaging\qrwatch.spec
```

### Common Troubleshooting
- **Blank or black captures on multi-DPI displays**: Test `--monitor 0` (all monitors) vs `--monitor 1` (primary) with `--save-capture test.png` to verify which `mss` monitor index holds the target window, then delete `test.png` after checking.
- **Incomplete notifications** appear in the tray session counts. Check the warning log for the suppression window. A recipient may already have received mail. Avoid retrying blindly.
- **Degraded capture** can indicate a missing monitor or detection error. Use **Open logs** to check locally. Delivery counts are independent of worker status.
