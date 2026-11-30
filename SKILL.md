---
name: sjtu-calendar-sync
description: >-
  Preview and sync Shanghai Jiao Tong University (SJTU, 上海交大课表/日程) events one way to Apple/iCloud or CalDAV calendars (iCloud 日历同步). Use whenever the user wants to preview, sync, clean up, or troubleshoot SJTU schedule events, including JAccount 扫码登录, preview-first sync with --apply, stale-event cleanup with --delete-stale, and session-cache tasks with --cache-session or --logout. Do not use for Google Calendar OAuth-only APIs, two-way editing of SJTU source schedules, or modifying events lacking X-SJTU-CALENDAR-SYNC-ID.
---

# SJTU Calendar Sync

Run `scripts/sjtu_calendar_sync.py` from this skill directory. The command uses
interactive JAccount QR login and reads CalDAV credentials from the environment or
terminal prompts.

## Safety invariants

- Treat the default invocation as preview-only. Do not add `--apply` unless the user
  asks to write calendar changes.
- Require a fresh preview, verified source completeness, and explicit user authorization
  immediately before deletion. When the preview lists stale events, deletion requires
  `--apply`, `--delete-stale`, and the preview's `--confirm-delete DELETE-N` token.
- Never request, display, log, or save a password, cookie, QR payload, or authentication
  URL in chat. Keep private CalDAV URLs and credential values in the user's terminal.
  Let the user scan the QR code locally and enter secrets in the terminal.
- The tool may update or delete only events carrying its `X-SJTU-CALENDAR-SYNC-ID`
  property. Do not weaken this boundary or adopt unmarked events by title or time.
- Stop the sync on an empty or invalid SJTU feed. Stop any deletion workflow on an
  incomplete feed. Do not bypass the completeness check.

## Preview, confirm, and apply

1. Run `python3 scripts/sjtu_calendar_sync.py` to preview the requested target and date window.
2. Report create, update, unchanged, and stale/duplicate managed-event counts and whether source completeness was verified.
3. Confirm the user wants creates and updates before rerunning with `--apply`. For stale-event cleanup, first show the exact items and token from a fresh preview, then obtain explicit authorization immediately before deletion.
4. Apply with the same target and window. Use `--apply` for creates and updates. For approved cleanup with deletion candidates, also pass `--delete-stale --confirm-delete DELETE-N` using the confirmed token.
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
