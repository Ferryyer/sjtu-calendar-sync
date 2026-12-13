---
name: sjtu-calendar-sync
description: >-
  Preview and synchronize authenticated Shanghai Jiao Tong University (SJTU / JAccount) calendar events one-way to Apple Calendar / iCloud or any CalDAV calendar with dry-run-first safety and token-gated stale deletion.
  Use when the user wants to preview, sync, clean up, or troubleshoot SJTU course schedules or campus events, including JAccount QR login, preview-first sync with --apply, stale-event cleanup with --delete-stale, and session-cache tasks with --cache-session or --logout.
  触发词：上海交大日程同步、SJTU 课表导入 iCloud 苹果日历、JAccount 扫码登录、日历 CalDAV 单向同步、交大日历预览与清理。
  Do NOT use for Google Calendar OAuth-only APIs, two-way editing of SJTU source schedules, modifying events lacking X-SJTU-CALENDAR-SYNC-ID, or destructive writes without explicit user confirmation.
compatibility: Python 3.11+ with Shanghai time zone data. Live previews also require interactive JAccount QR login and CalDAV credentials.
---

# SJTU Calendar Sync

Run `scripts/sjtu_calendar_sync.py` from this skill directory. The command uses
interactive JAccount QR login and reads CalDAV credentials from the environment or
terminal prompts.

For a walkthrough without accounts, run `python3 scripts/sjtu_calendar_sync.py --demo`
alone. This uses synthetic data. Always obtain a fresh live preview for real changes.
Review the last occupied day of each all-day event and both Shanghai times for timed
events with the user before any write. See [reading dates](README.md#reading-dates--如何核对日期)
for the source convention.

## Safety invariants

- Treat the default invocation as preview-only. Do not add `--apply` unless the user
  asks to write calendar changes.
- Require a fresh preview, verified source completeness, and explicit user authorization
  immediately before deletion. When the preview lists stale events, deletion requires
  `--apply`, `--delete-stale`, and the preview's `--confirm-delete DELETE-N-DIGEST` token.
- Never request, display, log, or save a password, cookie, QR payload, or authentication
  URL in chat. Keep private CalDAV URLs and credential values in the user's terminal.
  Let the user scan the QR code locally and enter secrets in the terminal.
- The tool may update or delete only events carrying its `X-SJTU-CALENDAR-SYNC-ID`
  property. Do not weaken this boundary or adopt unmarked events by title or time.
- Stop the sync on an empty or invalid SJTU feed. Stop any deletion workflow on an
  incomplete feed. Do not bypass the completeness check.

## Preview, confirm, and apply

1. Run `python3 scripts/sjtu_calendar_sync.py` to preview the requested target and date window.
2. Report create, update, unchanged, stale and duplicate counts separately, along with source completeness. For each duplicate, compare the extra and retained fingerprints. Stop on conflicting ownership or target snapshots. A short fingerprint is only a display label.
3. Confirm the user wants creates and updates before rerunning with `--apply`. For stale-event cleanup, first show the exact items and token from a fresh preview, then obtain explicit authorization immediately before deletion.
4. Apply with the same target and window. Use `--apply` for creates and updates. For approved cleanup with deletion candidates, also pass `--delete-stale --confirm-delete DELETE-N-DIGEST` using the full token from that preview. A changed plan or a new hour requires a new preview and approval. Never construct a token from the count.
5. Report the outcome. If a write fails or the preview needs to change, get a fresh preview before proposing another apply.

## Condition-Triggered Reference Routing

Read only the reference matching the active workflow or condition; do not preload all references at startup.

| Runtime state or user task | Next step |
| --- | --- |
| Preview or ordinary apply works with the current setup | Follow the workflow above. |
| Environment setup or dependency loading fails | Read [troubleshooting and authentication](references/troubleshooting-and-auth.md) for isolated setup and CLI help. |
| JAccount QR login or opt-in session caching needs attention, including `--cache-session` or `--logout` | Read [troubleshooting and authentication](references/troubleshooting-and-auth.md) for local login and cache handling. |
| CalDAV authentication or calendar discovery needs an app-specific password, server URL, or calendar name | Read [troubleshooting and authentication](references/troubleshooting-and-auth.md) for credential and target selection. |
| Stale-deletion safety checks block execution | Read [troubleshooting and authentication](references/troubleshooting-and-auth.md) and resolve the failed gate before a fresh preview. |
