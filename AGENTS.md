# AGENTS.md

## Overview

`qrwatch` is a privacy-safe Python 3.11+ Windows desktop QR-code watcher (`src/qrwatch/`), system tray app (`pystray`), and PyInstaller packaging setup (`packaging/qrwatch.spec`), paired with an Agent Skill (`skills/qrwatch/SKILL.md`).

## Verification Commands

- **Install editable dev environment**: `python3 -m pip install -e ".[dev]"`
- **Run unit test suite**: `python3 -m pytest`
- **Dry-run CLI check**: `python3 -m qrwatch`
- **Validate Agent Skill discovery**: `npx skills add . --list`

## Hard Invariants

- **Dry-run by default**: Keep `QRWATCH_DRY_RUN=true` and `QRWATCH_NOTIFY_PROVIDER=dry-run` unless the user explicitly configures live notifications.
- **Zero raw QR payload logging**: Persist only SHA-256 payload hashes in `dedup-state.json` and redacted metadata in logs.
- **Secret hygiene**: Never commit `.env`, SMTP passwords/QQ authorization codes, runtime logs, or captured screenshots.
