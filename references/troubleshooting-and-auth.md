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

If login fails, verify the provider-issued app-specific password and account locally. If the requested calendar is missing or matches more than one calendar, check the display names locally in the calendar app. Choose a nonempty name that matches exactly one destination, then preview again. Discovery stops before searching events when the name is ambiguous. The command does not print the other calendar names. Keep account-specific URLs and credentials in private terminal configuration.

## Stale-deletion gates

- The preview uses the same Shanghai-time window for both queries, starting and ending on the hour. `--days-before` and `--days-after` each default to 30 and must be non-negative. `--page-size` defaults to 200 and must be positive. Keep the target and window fixed between confirmation and apply.
- Empty or malformed feeds abort the sync. A nonempty feed with unverified completeness can be previewed, but a deletion run stops before any writes. The script fetches a single response. It checks the response and its data, including `pagination` and `pageInfo` blocks. All reported totals must equal the row count. A continuation flag, a later page, a nonzero offset, an invalid count or a repeated source ID prevents confirmation. A full page needs an explicit end signal such as an exact total or `hasNext=false`. Without a signal the row count must be below the smallest requested or reported page size. A short response alone cannot reveal silent omissions by the source. If the page limit may have been reached, try a larger `--page-size` and require the fresh preview to show verified completeness before requesting deletion authorization.
- `--delete-stale` requires `--apply`, and `--confirm-delete` requires `--delete-stale`. A complete preview with deletion candidates prints a `DELETE-N-DIGEST` token. Review the specific stale or duplicate managed events and obtain explicit authorization immediately before deletion. Copy the whole token. It covers the account, calendar, hour-aligned window and managed-event plan. If the hour rolls over or a plan changes, preview and obtain approval again even if the count stays the same. Count-only tokens are no longer accepted.
- If any create or update fails, the tool skips deletion. Earlier writes may have succeeded. Run a fresh preview to determine the remaining changes.
