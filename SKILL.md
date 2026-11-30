---
name: sjtu-calendar-sync
description: >-
  Preview and synchronize authenticated Shanghai Jiao Tong University (SJTU / JAccount) calendar events one-way to iCloud or any CalDAV calendar with dry-run-first safety and token-gated stale deletion.
  Use when the user wants to sync SJTU course schedules or campus events to Apple Calendar, iCloud, or CalDAV, preview calendar diffs, clean up JAccount session cache, or troubleshoot SJTU calendar sync.
  触发词：上海交大日程同步、SJTU 课表导入 iCloud 苹果日历、JAccount 日历 CalDAV 单向同步、交大日历预览与清理。
  Do NOT use for unrelated calendar providers or destructive writes without explicit user confirmation.
compatibility: Requires Python 3.11+, interactive terminal QR scan for JAccount login, and CalDAV credentials
---

# SJTU Calendar Sync

Use `scripts/sjtu_calendar_sync.py` from this skill directory. The command opens an
interactive JAccount QR login and reads CalDAV credentials from environment variables
or a hidden password prompt.

## Safety invariants

- Treat the default invocation as preview-only. Do not add `--apply` unless the user
  asks to write calendar changes.
- Never add `--delete-stale` or supply its confirmation token without explicit user
  authorization immediately before deletion. Run a fresh preview first.
- Never request, display, log, or save a password, cookie, QR payload, or authentication
  URL in chat. Let the user scan the QR code and enter secrets in the terminal.
- The tool may update or delete only events carrying its `X-SJTU-CALENDAR-SYNC-ID`
  property. Do not weaken this boundary or adopt unmarked events by title or time.
- Stop on an empty or incomplete SJTU response before deletion. Do not bypass the
  completeness check.

## Workflow

1. Run `python3 scripts/sjtu_calendar_sync.py --help` when setup or options are unclear.
2. If dependencies are missing, install `requirements.txt` in an isolated environment.
3. Run a preview and report the create, update, unchanged, and stale counts.
4. For ordinary synchronization, ask before rerunning with `--apply`.
5. For stale-event deletion, show the exact previewed items and confirmation token, then
   wait for explicit authorization before rerunning with both `--apply` and
   `--delete-stale`.

Use `--logout` to remove the optional local JAccount session cache. The cache is disabled
unless the user passes `--cache-session`.
