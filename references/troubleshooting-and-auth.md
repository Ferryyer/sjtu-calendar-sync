# Troubleshooting and authentication

Run commands from the skill directory. Keep passwords, cookies, QR images and payloads, authentication URLs, and private server URLs out of chat and shared logs. Use the user's local terminal and share only sanitized errors.

## Environment and dependencies

Use Python 3.11 or newer. If imports fail, install the declared dependencies in an isolated environment and inspect the command's options locally.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/sjtu_calendar_sync.py --help
```

## JAccount QR login and optional cache

The command shows a QR code in a local image window and waits up to 180 seconds for scan confirmation. For `JAccount QR login timed out` or `JAccount QR login channel failed`, check that the local image viewer and JAccount network connection work, then run a fresh preview and scan the new QR code locally. An unexpected redirect host, missing QR session identifier, or incomplete authentication blocks the sync. Check the official login locally and keep redirect and host checks enabled.

Use `--cache-session` only when the user opts in. It enables loading the platform user cache entry `sjtu-calendar-sync/jaccount.cookies` and saving it after a successful QR login with file mode `0600`. The next cache-enabled run removes a file older than 12 hours. If the cache is unreadable or has group or other permissions, use `python3 scripts/sjtu_calendar_sync.py --logout` to remove it and preview again. `--logout` removes only the local cookie file and exits before connecting to SJTU or CalDAV. A normal invocation omits caching.

## CalDAV credentials and calendar discovery

| Setting | How the command selects it |
| --- | --- |
| Username | `--caldav-user`, then `CALDAV_USERNAME`, then an interactive prompt. Prefer the environment variable over a CLI value. |
| App-specific password | `CALDAV_APP_PASSWORD` or a hidden interactive prompt. Without a terminal, set `CALDAV_APP_PASSWORD` and supply the username through either supported setting. |
| Server URL | `--caldav-url`, then `CALDAV_URL`, then `https://caldav.icloud.com`. Obtain a different CalDAV server URL privately from the provider. |
| Calendar name | `--calendar-name`, then `CALDAV_CALENDAR_NAME`, then `SJTU Calendar`. The command discovers calendars through the authenticated principal and matches the display name exactly. |

If login fails, verify the provider-issued app-specific password and account locally. If the requested calendar is missing, inspect the available display names printed by the command and select the exact intended calendar. Keep account-specific URLs and credentials in private terminal configuration.

## Stale-deletion gates

- The preview searches the target in the same date window as the source query. `--days-before` and `--days-after` each default to 30 and must be non-negative. `--page-size` defaults to 200 and must be positive. Keep the target and window fixed between confirmation and apply.
- Empty or malformed feeds abort the sync. A nonempty feed with unverified completeness can be previewed, but a deletion run stops before any writes. The script checks reported totals first, then `hasNext` or `hasMore`. If those fields are absent, it requires the row count to be below the effective page size. The script fetches one response. If the page limit may have been reached, try a larger `--page-size` and require the fresh preview to show verified completeness before requesting deletion authorization.
- `--delete-stale` requires `--apply`, and `--confirm-delete` requires `--delete-stale`. If the plan contains deletion candidates, `--confirm-delete DELETE-N` must match their current count. The token represents the count only. Review the exact stale or duplicate managed events in a fresh preview and obtain explicit authorization immediately before deletion. If the count changes or the token is rejected, preview again and reconfirm the items before retrying.
- If any create or update fails, the tool skips deletion. Earlier writes may have succeeded. Run a fresh preview to determine the remaining changes.
