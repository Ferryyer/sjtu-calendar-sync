# SJTU Calendar Sync

[![skills.sh](https://skills.sh/b/Ferryyer/sjtu-calendar-sync?style=flat-square)](https://skills.sh/Ferryyer/sjtu-calendar-sync)

An unofficial, local-first Python CLI and Agent Skill for previewing Shanghai Jiao Tong University (SJTU / JAccount) calendar events and synchronizing them one way to an iCloud or other CalDAV calendar.

> **中文简介**：面向上海交通大学（SJTU / JAccount）日程与课表的本地优先单向同步工具与 Agent Skill，支持先预览差异（dry-run）再安全同步至 iCloud / Apple 日历或任意 CalDAV 日历，内置私有事件标记隔离与删除确认令牌保护。

The default command is read-only. It does not write calendar events until `--apply` is
provided, and it cannot delete stale events without a fresh plan-specific confirmation.

## Try a 30-second offline preview · 离线体验

Run this from the project directory with Python 3.11+ and the `Asia/Shanghai` time zone
available. If the system lacks time zone data, install `tzdata` in your Python environment.
Use `--demo` on its own. It uses two built-in examples and an empty destination.

```bash
python3 scripts/sjtu_calendar_sync.py --demo
```

```text
    + Workshop (2028-02-28 through 2028-03-01, all day)
    + Evening lab (2028-03-02T23:30:00+08:00 to 2028-03-03T00:30:00+08:00)
```

在项目目录运行上面的命令即可看跨闰日的全天活动和跨午夜的定时活动。示例不联网、不登录、
不读写会话缓存和日历。示例结果不能用于确认实际同步。真实预览需要按下文安装依赖并登录。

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

### Reviewing duplicate copies / 核对重复副本

A repeated search hit for the same CalDAV resource counts once. When distinct managed events
share a source marker, the preview prefers the copy with matching title, location and times.
The generated UID and then the resource URL break ties. The preview lists the extra copy next
to the retained copy. Short fingerprints distinguish similar entries without printing their
UIDs or calendar URLs.

If one address has conflicting data, the ownership marker is malformed, or an unmarked event
already holds the intended UID, the tool stops before writing. It also stops for a marked
recurring series or a marked resource containing multiple events. A change would affect the
entire resource, including any exceptions. Review these cases manually.
The client requests create-only and update-only writes. Server support varies, so always
check a fresh preview.

同一地址的相同搜索结果只算一次。不同地址的受管副本会优先保留标题、地点、时间均与来源一致的
一份。并列时先看同步工具生成的 UID，再按资源地址排序。预览用短摘要区分副本，分别列出
过期事件、重复副本和对应保留项。发现同一地址内容冲突、标记异常或 UID 归属冲突时会停止。
带标记的周期日程和含多个事件的资源也需手动核对，避免影响整组日程及例外。
只有明确核对过的受管项目才可进入删除流程。

Run the in-memory duplicate tests without signing in. 以下测试仅使用内存样例。

```sh
python -m pytest -q -k "duplicate or ownership or unmarked"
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

### Source identity and time windows · 来源标识与查询区间

The first populated field in `id`, `eventId`, `eventID`, `uuid`, `uid` supplies the identity. Integers (including zero) and printable strings without surrounding whitespace keep their exact spelling. An empty string or null can fall through to the next field. An invalid populated field stops the run before CalDAV access. The tool never trims an ID or substitutes a different ID to repair it.

若同一标识对应不同日程，或标识是布尔值、小数、对象、列表、空白或含控制字符的文本，本轮停止。错误信息不包含原始标识。请核对来源后重新预览，不要手动改写受管标记。

The search starts at the current Shanghai hour minus `--days-before` and ends at that hour plus `--days-after`. Either distance may be zero. At least one must be positive. Empty and out-of-range windows are rejected before login. 查询以当前上海时间的整点为基准，前后天数可单侧为零，两侧同时为零会形成空区间。

### Reading dates · 如何核对日期

A timed event shows both endpoints in Shanghai time. An all-day preview shows the **last
occupied day**. The [iCalendar end date](https://www.rfc-editor.org/rfc/rfc5545.html#section-3.6.1)
is exclusive. The table shows the local interpretation of the source feed for an all-day
event starting on February 28, 2028. An omitted `allDay` flag means timed. A supplied flag
must be a boolean, integer 0 or 1, or their string equivalents.

| Source end (Shanghai) | Dates shown in the preview | CalDAV `DTEND` |
| --- | --- | --- |
| Feb 28 at 00:00 or 23:59 | Feb 28 | Feb 29 |
| Mar 1 at 00:00 | Feb 28 through Feb 29 | Mar 1 |
| Mar 1 at 00:01 or 23:59 | Feb 28 through Mar 1 | Mar 2 |

Check these assumptions against the original schedule before approving a write. Older
versions could omit a partial final day. An equivalent positive `DURATION` or an implicit
one-day date needs no rewrite. Conflicting end fields on a managed event stop planning.

这里采用本地约定。全天日程起止同日算一天，跨日且恰好在零点结束时不含结束日，
跨日后仍有活动则包含最后一天。旧版可能少算最后一天，升级后请先预览并与原课表核对。
定时日程按上海时间显示起止时分。缺失 `allDay` 按定时处理，值只接受布尔值、
整数 0 或 1 及相应字符串。起止时间倒序或标记含糊时，请先核实来源。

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
