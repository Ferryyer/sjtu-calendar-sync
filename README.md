# SJTU Calendar Sync

[![skills.sh](https://skills.sh/b/Ferryyer/sjtu-calendar-sync?style=flat-square)](https://skills.sh/Ferryyer/sjtu-calendar-sync)

An unofficial, local-first Python CLI and Agent Skill for previewing Shanghai Jiao Tong University (SJTU / JAccount) calendar events and synchronizing them one way to an iCloud or other CalDAV calendar.

> **中文简介**：面向上海交通大学（SJTU / JAccount）日程与课表的本地优先单向同步工具与 Agent Skill，支持先预览差异（dry-run）再安全同步至 iCloud / Apple 日历或任意 CalDAV 日历，内置私有事件标记隔离与删除确认令牌保护。

The default command is read-only. It does not write calendar events until `--apply` is
provided, and it cannot delete stale events without a fresh plan-specific confirmation.

## Install as an Agent Skill

Install into Claude Code, Codex, Cursor, Antigravity, Gemini CLI, or OpenCode:

```bash
npx skills add Ferryyer/sjtu-calendar-sync
```

## Security notice

If an earlier copy of this script contained an iCloud app-specific password, revoke that
password before using this version. Never put a real password, Cookie, calendar export,
or `.env` file in Git.

This version:

- reads the CalDAV username from `CALDAV_USERNAME` or an interactive prompt;
- reads the app-specific password from `CALDAV_APP_PASSWORD` or a hidden prompt;
- stores no JAccount Cookie unless `--cache-session` is explicitly enabled;
- manages only events containing its private `X-SJTU-CALENDAR-SYNC-ID` property;
- uses a stable source ID instead of mutable title, time, or location fields.

## Setup

Python 3.11 or newer is recommended.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Set credentials in the current terminal without placing them in a tracked file:

```bash
export CALDAV_USERNAME="your-icloud-address"
export CALDAV_APP_PASSWORD="your-app-specific-password"
export CALDAV_CALENDAR_NAME="SJTU Calendar"
```

## Preview and sync

Preview only:

```bash
python scripts/sjtu_calendar_sync.py
```

Apply creates and updates without deletion:

```bash
python scripts/sjtu_calendar_sync.py --apply
```

### When a preview cannot confirm deletion / 预览无法确认删除

If the preview says `Source completeness verified: no`, treat the list of stale events
as provisional. A missing page can hide current events. No deletion confirmation is
generated. Use a narrower date range or a larger page size and review a fresh preview.
A name shared by two CalDAV calendars stops discovery before any calendar is selected.
Choose an exact, unique display name in your calendar app.

如果分页信息相互矛盾、显示还有其他页或返回重复的来源编号，预览会禁用删除确认。
请核对日期范围和页大小，再次预览。若两个目标日历同名，请先在日历应用里确认并选择唯一的显示名称。
脚本不再列出账户里的其他日历名称。

To exercise three incomplete responses locally without signing in, run these checks
from the repository in a development environment.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q -k uncertain_feed
```

The tests use synthetic events, a mocked feed and an in-memory calendar. They check that
the preview shows the following lines and never calls the calendar writer.

```text
  Source completeness verified: no
  Deletion disabled. Review the source range and page size, then preview again.
```

### Confirming stale events / 核对过期日程

Run a fresh preview. If the source is complete and there are deletion candidates, check
each event before copying the **entire** `DELETE-N-DIGEST` value from your terminal.
Only after approving the listed changes, replace the placeholder below.

```bash
python scripts/sjtu_calendar_sync.py \
  --apply \
  --delete-stale \
  --confirm-delete "DELETE-N-DIGEST"
```

The confirmation covers the account, destination calendar, time window and managed
events in the plan. Both queries use Shanghai time rounded down to the hour.
If the hour or the plan changes, run a new preview. Old count-only values are rejected
before any writes. The check compares two snapshots and does not lock the remote calendar.

删除前请重新预览，逐项核对拟删除的日程。仅在来源完整且确有候选项时，终端会显示完整确认码。
确认码绑定账户、目标日历、按上海时间整点对齐的查询窗口和计划内的受管事件。跨整点、日期范围
或事件发生变化后须重新预览，删除数量相同也一样。旧版仅含数量的确认码已停用。

## Optional session cache

Pass `--cache-session` to retain the JAccount session for at most 12 hours in the current
user's cache directory. Cookie domains and secure attributes are preserved. Remove it
with:

```bash
python scripts/sjtu_calendar_sync.py --logout
```

## Limits

- This is an unofficial integration and depends on SJTU web endpoints that may change.
- Deletion is disabled if the source response cannot be shown to be complete.
- The source event payload must expose a stable `id`, `eventId`, `eventID`, `uuid`, or
  `uid` field. The tool refuses to create events from mutable fields alone.

## License

This project is source-available under the
[PolyForm Noncommercial License 1.0.0](LICENSE). Personal study, research, modification,
and noncommercial distribution are permitted; commercial use is not. Because commercial
use is restricted, this project is not OSI-approved open-source software.
