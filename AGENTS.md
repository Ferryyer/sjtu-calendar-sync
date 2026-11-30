# AGENTS.md

## Overview

`sjtu-calendar-sync` is a local-first Python CLI (`scripts/sjtu_calendar_sync.py`) and Agent Skill (`SKILL.md`) for one-way preview-first synchronization from Shanghai Jiao Tong University (SJTU / JAccount) calendar events to iCloud or other CalDAV calendars.

## Commands

- **Help**: `python3 scripts/sjtu_calendar_sync.py --help`
- **Preview (read-only default)**: `python3 scripts/sjtu_calendar_sync.py`
- **Install dev dependencies**: `python3 -m pip install -r requirements-dev.txt`
- **Run tests**: `pytest -q`
- **Validate skill metadata**: `npx skills add . --list`

## Safety Invariants (Never Violate)

- **Preview-first**: Never pass `--apply` or `--delete-stale` unless the user explicitly authorizes writing or deleting after inspecting a fresh preview.
- **Ownership boundary**: Only manage CalDAV events carrying `X-SJTU-CALENDAR-SYNC-ID`; never match or overwrite unmarked personal events by title or timestamp.
- **Secrets**: Never hardcode, echo, log, or commit `CALDAV_APP_PASSWORD`, JAccount cookies, QR payloads, `.env` files, or calendar exports.
