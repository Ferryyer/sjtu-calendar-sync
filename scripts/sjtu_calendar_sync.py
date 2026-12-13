#!/usr/bin/env python3
"""Preview and synchronize SJTU calendar events to a CalDAV calendar.

The module is import-safe: network access and calendar mutations happen only through
``main()``. Preview is the default. Writes require ``--apply``; deletion additionally
requires ``--delete-stale`` and a plan-specific confirmation token.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

APP_NAME = "sjtu-calendar-sync"
SJTU_LOGIN_URL = "https://i.sjtu.edu.cn/jaccountlogin"
SJTU_CALENDAR_URL = "https://calendar.sjtu.edu.cn/api/event/list"
JACCOUNT_HOST = "jaccount.sjtu.edu.cn"
SJTU_HOST = "i.sjtu.edu.cn"
DEFAULT_CALDAV_URL = "https://caldav.icloud.com"
MANAGED_PROPERTY = "X-SJTU-CALENDAR-SYNC-ID"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
REQUEST_TIMEOUT = (10, 30)
CALDAV_TIMEOUT = 30
COOKIE_MAX_AGE_SECONDS = 12 * 60 * 60
SOURCE_ID_KEYS = ("id", "eventId", "eventID", "uuid", "uid")


class SyncError(RuntimeError):
    """A user-facing synchronization failure."""


@dataclass(frozen=True)
class SourceEvent:
    source_id: str
    title: str
    starts_at: date | datetime
    ends_at: date | datetime
    location: str = ""

    @property
    def managed_id(self) -> str:
        return hashlib.sha256(self.source_id.encode("utf-8")).hexdigest()

    @property
    def uid(self) -> str:
        return f"sjtu-{self.managed_id[:32]}@calendar-sync"


@dataclass
class SyncPlan:
    creates: list[SourceEvent] = field(default_factory=list)
    updates: list[tuple[Any, SourceEvent]] = field(default_factory=list)
    unchanged: list[tuple[Any, SourceEvent]] = field(default_factory=list)
    deletes: list[Any] = field(default_factory=list)
    # Each pair identifies the extra resource and the copy retained for the source event.
    duplicates: list[tuple[Any, Any]] = field(default_factory=list)


def normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def normalize_time(value: date | datetime | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=SHANGHAI_TZ)
        return value.astimezone(SHANGHAI_TZ).isoformat()
    return value.isoformat()


def stable_source_id(raw_event: Mapping[str, Any]) -> str:
    """Keep the first populated alias, preserving the exact existing identifier."""
    for key in SOURCE_ID_KEYS:
        value = raw_event.get(key)
        if value is None or value == "":
            continue
        if type(value) is int:
            return str(value)
        if isinstance(value, str) and value == value.strip() and value.isprintable():
            return value
        # Trimming a malformed identifier or skipping to another alias can change ownership.
        raise SyncError(f"SJTU {key} is not a stable identifier. Check the source response.")
    raise SyncError(
        "SJTU event is missing a stable identifier (id, eventId, eventID, uuid or uid)."
    )


def source_all_day(value: Any) -> bool:
    """Never silently turn a malformed date flag into a timed event."""
    if isinstance(value, bool):
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        flag = value.strip().casefold()
        if flag in ("true", "false", "0", "1"):
            return flag in ("true", "1")
    raise SyncError("SJTU event has an ambiguous allDay flag")


def parse_source_event(raw_event: Mapping[str, Any]) -> SourceEvent:
    try:
        starts_at = datetime.strptime(str(raw_event["startTime"]), "%Y-%m-%d %H:%M")
        ends_at = datetime.strptime(str(raw_event["endTime"]), "%Y-%m-%d %H:%M")
    except (KeyError, TypeError, ValueError) as exc:
        raise SyncError("SJTU event has an invalid startTime or endTime") from exc

    all_day = source_all_day(raw_event.get("allDay", False))
    if ends_at < starts_at or (not all_day and ends_at == starts_at):
        raise SyncError("SJTU event has an invalid end time")
    if all_day:
        start_value: date | datetime = starts_at.date()
        end_value: date | datetime = ends_at.date()
        # A later midnight is exclusive. A partial final date occupies that day.
        # Keep the single-day convention when both dates are identical.
        if end_value == start_value or ends_at.hour or ends_at.minute:
            try:
                end_value += timedelta(days=1)
            except OverflowError as exc:
                raise SyncError("SJTU all-day end date is out of range") from exc
    else:
        start_value = starts_at.replace(tzinfo=SHANGHAI_TZ)
        end_value = ends_at.replace(tzinfo=SHANGHAI_TZ)

    return SourceEvent(
        source_id=stable_source_id(raw_event),
        title=normalize_text(raw_event.get("title")) or "Untitled SJTU event",
        starts_at=start_value,
        ends_at=end_value,
        location=normalize_text(raw_event.get("location")),
    )


def _page_count(value: Any) -> int | None:
    """Accept non-negative integer counts, never booleans or truncated fractions."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _no_more_pages(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"false", "0"}
    return value is False or (type(value) is int and value == 0)


def source_response_is_complete(
    data: Mapping[str, Any],
    event_count: int,
    requested_page_size: int,
    *,
    envelope: Mapping[str, Any] | None = None,
) -> bool:
    """Check every reported pagination signal before trusting a single response."""
    if event_count < 1 or requested_page_size < 1:
        return False
    sources = [data] if envelope is None else [data, envelope]
    for source in tuple(sources):
        for block in ("pagination", "pageInfo"):
            if block in source:
                child = source[block]
                if not isinstance(child, Mapping):
                    return False
                sources.append(child)

    end_reported = False
    page_size = requested_page_size
    for source in sources:
        for key in ("total", "totalCount", "recordsTotal"):
            if key in source:
                if _page_count(source[key]) != event_count:
                    return False
                end_reported = True
        for key in ("hasNext", "hasMore", "hasNextPage"):
            if key in source:
                if not _no_more_pages(source[key]):
                    return False
                end_reported = True
        for key in ("hasPrevious", "hasPreviousPage", "hasPrev"):
            if key in source and not _no_more_pages(source[key]):
                return False
        for key in ("totalPages", "pageCount"):
            if key in source:
                if _page_count(source[key]) != 1:
                    return False
                end_reported = True
        for key in ("pageIndex", "offset"):
            if key in source and _page_count(source[key]) != 0:
                return False
        for key in ("currentPage", "pageNum", "pageNumber", "pageNo", "page"):
            if key in source and _page_count(source[key]) not in (0, 1):
                return False
        for key in ("next", "nextPage", "nextCursor", "nextPageToken"):
            if key in source and source[key] not in (None, ""):
                return False
        for key in ("pageSize", "size", "limit"):
            if key in source:
                limit = _page_count(source[key])
                if not limit:
                    return False
                page_size = min(page_size, limit)

    # A short page is useful only in the absence of contradictory evidence.
    return event_count < page_size or (end_reported and event_count == page_size)


def build_http_session() -> Any:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry_policy = Retry(
        total=3,
        connect=3,
        read=3,
        status=3,
        backoff_factor=0.8,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(("GET", "HEAD", "OPTIONS")),
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry_policy))
    return session


def cookie_cache_path() -> Path:
    from platformdirs import user_cache_path

    return Path(user_cache_path(APP_NAME, ensure_exists=True)) / "jaccount.cookies"


def clear_cookie_cache() -> bool:
    path = cookie_cache_path()
    if not path.exists():
        return False
    path.unlink()
    return True


def load_cookie_cache(session: Any) -> bool:
    path = cookie_cache_path()
    if not path.exists():
        return False
    if time.time() - path.stat().st_mtime > COOKIE_MAX_AGE_SECONDS:
        path.unlink(missing_ok=True)
        return False
    if path.stat().st_mode & 0o077:
        raise SyncError(f"Cookie cache permissions are too broad: {path}")

    jar = http.cookiejar.MozillaCookieJar(str(path))
    try:
        jar.load(ignore_discard=True, ignore_expires=False)
    except (OSError, http.cookiejar.LoadError) as exc:
        raise SyncError("Could not read the JAccount cookie cache") from exc
    session.cookies.update(jar)
    return True


def save_cookie_cache(session: Any) -> None:
    path = cookie_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix="cookies-", dir=path.parent)
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        temporary_path.chmod(0o600)
        jar = http.cookiejar.MozillaCookieJar(str(temporary_path))
        for cookie in session.cookies:
            jar.set_cookie(cookie)
        jar.save(ignore_discard=True, ignore_expires=True)
        temporary_path.chmod(0o600)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def is_authenticated_sjtu_url(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == SJTU_HOST
        and not parsed.path.rstrip("/").endswith("/jaccountlogin")
    )


def show_qr_and_wait(login_uuid: str, timeout_seconds: int = 180) -> None:
    import qrcode
    from websocket import create_connection

    login_seen = threading.Event()
    monitor_errors: list[Exception] = []
    websocket = create_connection(
        f"wss://{JACCOUNT_HOST}/jaccount/sub/{login_uuid}", timeout=timeout_seconds
    )

    def monitor() -> None:
        try:
            while not login_seen.is_set():
                raw_message = websocket.recv()
                if not raw_message:
                    return
                message = json.loads(raw_message)
                message_type = message.get("type")
                if message_type == "LOGIN":
                    login_seen.set()
                    return
                if message_type == "UPDATE_QR_CODE":
                    payload = message.get("payload") or {}
                    if "ts" not in payload or "sig" not in payload:
                        raise SyncError("JAccount returned an incomplete QR payload")
                    query = urlencode(
                        {"uuid": login_uuid, "ts": payload["ts"], "sig": payload["sig"]}
                    )
                    image = qrcode.make(f"https://{JACCOUNT_HOST}/jaccount/confirmscancode?{query}")
                    image.show()
        except Exception as exc:  # The main thread reports a sanitized failure.
            monitor_errors.append(exc)
            login_seen.set()

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        websocket.send(json.dumps({"type": "UPDATE_QR_CODE"}))
        print("Scan the JAccount QR code in the image window.")
        if not login_seen.wait(timeout_seconds):
            raise SyncError("JAccount QR login timed out")
        if monitor_errors:
            raise SyncError("JAccount QR login channel failed") from monitor_errors[0]
    finally:
        websocket.close()
        thread.join(timeout=2)


def authenticate_sjtu(session: Any, cache_session: bool) -> None:
    if cache_session:
        load_cookie_cache(session)

    response = session.get(SJTU_LOGIN_URL, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    if is_authenticated_sjtu_url(response.url):
        return

    parsed = urlparse(response.url)
    if parsed.scheme != "https" or parsed.hostname != JACCOUNT_HOST:
        raise SyncError("SJTU login redirected to an unexpected host")

    match = re.search(r'uuid:\s*"([^"]+)"', response.text)
    if not match:
        raise SyncError("Could not locate the JAccount QR session identifier")
    login_uuid = match.group(1)
    show_qr_and_wait(login_uuid)

    for attempt in range(5):
        response = session.get(
            f"https://{JACCOUNT_HOST}/jaccount/expresslogin",
            params={"uuid": login_uuid},
            allow_redirects=True,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        if is_authenticated_sjtu_url(response.url):
            if cache_session:
                save_cookie_cache(session)
            return
        time.sleep(2 ** min(attempt, 2))
    raise SyncError("JAccount authentication did not complete")


def sync_window(days_before: int, days_after: int) -> tuple[datetime, datetime]:
    """Return the same nonempty, hour-aligned interval for both calendars."""
    if any(type(value) is not int or value < 0 for value in (days_before, days_after)):
        raise SyncError("Day ranges must be non-negative integers")
    if days_before == days_after == 0:
        raise SyncError("Empty date range. Choose a positive --days-before or --days-after.")
    now = datetime.now(SHANGHAI_TZ).replace(minute=0, second=0, microsecond=0)
    try:
        return now - timedelta(days=days_before), now + timedelta(days=days_after)
    except OverflowError as exc:
        raise SyncError("Date range exceeds the supported calendar dates") from exc


def fetch_source_events(
    session: Any, days_before: int, days_after: int, page_size: int
) -> tuple[list[SourceEvent], bool, datetime, datetime]:
    window_start, window_end = sync_window(days_before, days_after)
    if type(page_size) is not int or page_size < 1:
        raise SyncError("Page size must be a positive integer")
    response = session.get(
        SJTU_CALENDAR_URL,
        params={
            "startDate": window_start.strftime("%Y-%m-%d %H:00:00"),
            "endDate": window_end.strftime("%Y-%m-%d %H:00:00"),
            "weekly": "false",
            "ids": "",
            "pageSize": page_size,
        },
        headers={"Referer": "https://calendar.sjtu.edu.cn/ui/calendar"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise SyncError("SJTU calendar returned invalid JSON") from exc
    data = payload.get("data") if isinstance(payload, Mapping) else None
    raw_events = data.get("events") if isinstance(data, Mapping) else None
    if not isinstance(raw_events, list):
        raise SyncError("SJTU calendar response is missing data.events")
    if not raw_events:
        raise SyncError("SJTU calendar returned zero events; refusing to continue")

    events_by_id: dict[str, SourceEvent] = {}
    for raw_event in raw_events:
        if not isinstance(raw_event, Mapping):
            raise SyncError("SJTU calendar returned a non-object event")
        event = parse_source_event(raw_event)
        existing = events_by_id.get(event.source_id)
        if existing is not None and existing != event:
            raise SyncError("SJTU returned conflicting rows for the same source identifier")
        events_by_id[event.source_id] = event

    # Identical repeats are safe to preview, but may have displaced another event.
    complete = len(events_by_id) == len(raw_events) and source_response_is_complete(
        data, len(raw_events), page_size, envelope=payload
    )
    return list(events_by_id.values()), complete, window_start, window_end


def get_component(resource: Any) -> Any:
    getter = getattr(resource, "get_icalendar_component", None)
    if callable(getter):
        return getter()
    return resource.icalendar_component


def component_text(resource: Any, name: str, default: str = "") -> str:
    value = get_component(resource).get(name)
    return default if value is None else str(value)


def event_interval(component: Any) -> tuple[date | datetime, date | datetime]:
    """Interpret an individual VEVENT without changing its properties (RFC 5545 §3.6.1)."""
    invalid = "Ambiguous managed event time fields. Review the event manually."
    try:
        start = component.decoded("dtstart")
        if not isinstance(start, date):
            raise SyncError(invalid)
        timed = isinstance(start, datetime)
        if "dtend" in component:
            if "duration" in component:
                raise SyncError(invalid)
            end = component.decoded("dtend")
            if not isinstance(end, date) or isinstance(end, datetime) != timed:
                raise SyncError(invalid)
            if timed:
                if (start.tzinfo is None) != (end.tzinfo is None):
                    raise SyncError(invalid)
                if start.tzinfo is not None:
                    if end.astimezone(UTC) <= start.astimezone(UTC):
                        raise SyncError(invalid)
                    return start, end
            if end <= start:
                raise SyncError(invalid)
        elif "duration" in component:
            duration = component.decoded("duration")
            if not isinstance(duration, timedelta) or duration <= timedelta(0):
                raise SyncError(invalid)
            if not timed and (duration.seconds or duration.microseconds):
                raise SyncError(invalid)
            # Apply calendar days first, then elapsed time across any offset transition.
            end = start + timedelta(days=duration.days) if duration.days else start
            elapsed = timedelta(seconds=duration.seconds, microseconds=duration.microseconds)
            if timed and start.tzinfo is not None:
                end = (end.astimezone(UTC) + elapsed).astimezone(start.tzinfo)
            else:
                end += elapsed
        else:
            end = start if timed else start + timedelta(days=1)
        return start, end
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise SyncError(invalid) from exc


def source_matches_resource(source: SourceEvent, resource: Any) -> bool:
    start, end = event_interval(get_component(resource))
    return (
        normalize_text(component_text(resource, "summary")) == source.title
        and normalize_time(start) == normalize_time(source.starts_at)
        and normalize_time(end) == normalize_time(source.ends_at)
        and normalize_text(component_text(resource, "location")) == source.location
        and component_text(resource, MANAGED_PROPERTY) == source.managed_id
    )


def resource_url(resource: Any) -> str:
    return str(getattr(resource, "url", None) or "")


def resource_key(resource: Any) -> tuple[str, str]:
    return resource_url(resource), hashlib.sha256(get_component(resource).to_ical()).hexdigest()


def target_marker(resource: Any, expected_uids: Mapping[str, str]) -> str:
    """A CalDAV write affects the whole resource, including recurrence exceptions."""
    getter = getattr(resource, "get_icalendar_instance", None)
    if callable(getter):
        components = [c for c in getter().subcomponents if c.name != "VTIMEZONE"]
    else:
        components = [get_component(resource)]

    marker = ""
    for component in components:
        value = component.get(MANAGED_PROPERTY)
        if value is not None:
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise SyncError("Invalid or repeated management marker. Review the calendar.")
            recurrence = ("rrule", "rdate", "exdate", "exrule", "recurrence-id")
            if (
                len(components) != 1
                or component.name != "VEVENT"
                or any(key in component for key in recurrence)
            ):
                raise SyncError("Managed event belongs to a series or group. Review it manually.")
            event_interval(component)
            marker = str(value)
        expected = expected_uids.get(str(component.get("uid") or ""))
        if expected and value != expected:
            raise SyncError("A target UID conflicts with event ownership. Review the calendar.")
    return marker


def build_plan(source_events: Sequence[SourceEvent], existing_resources: Iterable[Any]) -> SyncPlan:
    plan = SyncPlan()
    sources: dict[str, SourceEvent] = {}
    for event in source_events:
        if sources.setdefault(event.managed_id, event) != event:
            raise SyncError("Conflicting source events share a management identifier")
    expected_uids = {event.uid: marker for marker, event in sources.items()}
    managed: dict[str, list[Any]] = {}
    seen: dict[str | int, tuple[str, Any]] = {}
    for resource in existing_resources:
        marker = target_marker(resource, expected_uids)

        # A repeated search hit is one object, even if the client wrapped it twice.
        # Never let it appear on both sides of a keep/delete decision.
        key = resource_url(resource) or id(resource)
        if key in seen:
            previous_marker, previous = seen[key]
            if previous_marker != marker or (
                marker and resource_key(previous) != resource_key(resource)
            ):
                raise SyncError("Conflicting copies of one target resource. Preview again.")
            continue
        seen[key] = marker, resource
        if marker:
            group = managed.setdefault(marker, [])
            if group and (not resource_url(group[0]) or not resource_url(resource)):
                raise SyncError("Cannot distinguish duplicate events without resource URLs")
            group.append(resource)

    for marker, event in sources.items():
        matches = managed.get(marker, [])
        if not matches:
            plan.creates.append(event)
            continue
        if len(matches) > 1:
            matches.sort(key=lambda r: (
                not source_matches_resource(event, r),
                component_text(r, "uid") != event.uid,
                resource_url(r),
            ))
        primary, *duplicates = matches
        if source_matches_resource(event, primary):
            plan.unchanged.append((primary, event))
        else:
            plan.updates.append((primary, event))
        plan.deletes.extend(duplicates)
        plan.duplicates.extend((extra, primary) for extra in duplicates)

    for marker, resources in managed.items():
        if marker not in sources:
            plan.deletes.extend(resources)
    return plan


def set_component_property(component: Any, name: str, value: Any) -> None:
    if name in component:
        del component[name]
    if value not in (None, ""):
        component.add(name, value)


def create_event(target_calendar: Any, source: SourceEvent) -> Any:
    from icalendar import Calendar, Event

    calendar_data = Calendar()
    calendar_data.add("prodid", "-//SJTU Calendar Sync//EN")
    calendar_data.add("version", "2.0")
    event_data = Event()
    event_data.add("uid", source.uid)
    event_data.add("dtstamp", datetime.now(UTC))
    event_data.add("summary", source.title)
    event_data.add("dtstart", source.starts_at)
    event_data.add("dtend", source.ends_at)
    if source.location:
        event_data.add("location", source.location)
    event_data.add(MANAGED_PROPERTY, source.managed_id)
    calendar_data.add_component(event_data)
    return target_calendar.add_event(calendar_data.to_ical().decode("utf-8"), no_overwrite=True)


def _update_fields(component: Any, source: SourceEvent) -> None:
    set_component_property(component, "summary", source.title)
    set_component_property(component, "dtstart", source.starts_at)
    # A VEVENT may have either DURATION or DTEND, never both.
    set_component_property(component, "duration", None)
    set_component_property(component, "dtend", source.ends_at)
    set_component_property(component, "location", source.location)
    set_component_property(component, MANAGED_PROPERTY, source.managed_id)


def update_event(resource: Any, source: SourceEvent) -> None:
    editor = getattr(resource, "edit_icalendar_component", None)
    if callable(editor):
        with editor() as component:
            _update_fields(component, source)
    else:
        _update_fields(resource.icalendar_component, source)
    resource.save(no_create=True)


def calendar_display_name(calendar: Any) -> str:
    getter = getattr(calendar, "get_display_name", None)
    value = getter() if callable(getter) else getattr(calendar, "name", None)
    return "" if value is None else str(value)


def connect_target_calendar(url: str, username: str, password: str, name: str) -> tuple[Any, Any]:
    import caldav

    if not name.strip():
        raise SyncError("A nonempty CalDAV calendar name is required.")
    client = caldav.DAVClient(
        url=url,
        username=username,
        password=password,
        timeout=CALDAV_TIMEOUT,
    )
    try:
        principal_getter = getattr(client, "get_principal", None)
        principal = principal_getter() if callable(principal_getter) else client.principal()
        calendars_getter = getattr(principal, "get_calendars", None)
        calendars = calendars_getter() if callable(calendars_getter) else principal.calendars()
        matches = [calendar for calendar in calendars if calendar_display_name(calendar) == name]
        if not matches:
            raise SyncError(
                "CalDAV calendar was not found. Check the exact display name in your calendar app."
            )
        if len(matches) != 1:
            raise SyncError(
                "Multiple CalDAV calendars share that display name. "
                "Select a uniquely named calendar and preview again."
            )
        return client, matches[0]
    except Exception:
        client.close()
        raise


def interval_label(start: date | datetime, end: date | datetime) -> str:
    if isinstance(start, datetime):
        return f"{normalize_time(start)} to {normalize_time(end)}"
    last = end - timedelta(days=1)
    dates = str(start) if start == last else f"{start} through {last}"
    return f"{dates}, all day"


def event_label(source: SourceEvent) -> str:
    return f"{source.title} ({interval_label(source.starts_at, source.ends_at)})"


def deletion_label(resource: Any) -> str:
    summary = normalize_text(component_text(resource, "summary", "Untitled event"))
    interval = interval_label(*event_interval(get_component(resource)))
    # Distinguish equal-looking copies without exposing calendar URLs or raw UIDs.
    fingerprint = hashlib.sha256(json.dumps(resource_key(resource)).encode()).hexdigest()[:10]
    return f"{summary} ({interval}) [{fingerprint}]"


def deletion_confirmation(
    plan: SyncPlan,
    username: str,
    calendar_url: str,
    calendar_name: str,
    window_start: datetime,
    window_end: datetime,
) -> str:
    """Bind the confirmation to this account, calendar, window and managed events."""

    def source_key(event: SourceEvent) -> tuple[str, ...]:
        return (
            event.managed_id,
            event.title,
            normalize_time(event.starts_at),
            normalize_time(event.ends_at),
            event.location,
        )

    snapshot = {
        "target": (username, calendar_url, calendar_name),
        "window": (normalize_time(window_start), normalize_time(window_end)),
        "creates": sorted(source_key(event) for event in plan.creates),
        "updates": sorted((resource_key(r), source_key(e)) for r, e in plan.updates),
        "unchanged": sorted(resource_key(r) for r, _ in plan.unchanged),
        "deletes": sorted(resource_key(r) for r in plan.deletes),
    }
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(payload).hexdigest()[:24]
    return f"DELETE-{len(plan.deletes)}-{digest}"


def print_plan(plan: SyncPlan, source_complete: bool, confirmation: str | None = None) -> None:
    print("\nSync preview")
    print(f"  Create:    {len(plan.creates)}")
    print(f"  Update:    {len(plan.updates)}")
    print(f"  Unchanged: {len(plan.unchanged)}")
    print(f"  Stale/duplicate managed events: {len(plan.deletes)}")
    print(f"    Stale: {len(plan.deletes) - len(plan.duplicates)}")
    print(f"    Duplicate copies: {len(plan.duplicates)}")
    print(f"  Source completeness verified: {'yes' if source_complete else 'no'}")
    if not source_complete:
        print("  Deletion disabled. Review the source range and page size, then preview again.")

    for event in plan.creates:
        print(f"    + {event_label(event)}")
    for _, event in plan.updates:
        print(f"    ~ {event_label(event)}")
    retained = {id(extra): primary for extra, primary in plan.duplicates}
    for resource in plan.deletes:
        primary = retained.get(id(resource))
        if primary is None:
            print(f"    - Stale: {deletion_label(resource)}")
        else:
            print(f"    - Duplicate: {deletion_label(resource)}")
            print(f"      Keep: {deletion_label(primary)}")
    if source_complete and plan.deletes and confirmation:
        print(f"  Deletion confirmation token: {confirmation}")


def validate_apply_safety(
    args: argparse.Namespace,
    plan: SyncPlan,
    source_complete: bool,
    confirmation: str | None = None,
) -> None:
    if not args.apply or not args.delete_stale:
        return
    if not source_complete:
        raise SyncError("Source completeness is not verified; refusing stale-event deletion")
    if plan.deletes or args.confirm_delete is not None:
        if not confirmation or args.confirm_delete != confirmation:
            raise SyncError(
                "Deletion confirmation does not match the current plan. "
                "Run a fresh preview and review the changes. No changes were applied."
            )


def apply_plan(plan: SyncPlan, target_calendar: Any, delete_stale: bool) -> None:
    write_errors: list[str] = []
    for event in plan.creates:
        try:
            create_event(target_calendar, event)
            print(f"Created: {event_label(event)}")
        except Exception as exc:
            write_errors.append(f"create {event.title!r}: {type(exc).__name__}")
    for resource, event in plan.updates:
        try:
            update_event(resource, event)
            print(f"Updated: {event_label(event)}")
        except Exception as exc:
            write_errors.append(f"update {event.title!r}: {type(exc).__name__}")

    if write_errors:
        details = "; ".join(write_errors)
        raise SyncError(f"One or more writes failed; deletion was skipped. {details}")

    if delete_stale:
        for resource in plan.deletes:
            label = deletion_label(resource)
            resource.delete()
            print(f"Deleted: {label}")


def get_caldav_credentials(args: argparse.Namespace) -> tuple[str, str]:
    username = args.caldav_user or os.environ.get("CALDAV_USERNAME", "")
    if not username:
        if not sys.stdin.isatty():
            raise SyncError("Set CALDAV_USERNAME for non-interactive use")
        username = input("CalDAV username: ").strip()
    password = os.environ.get("CALDAV_APP_PASSWORD", "")
    if not password:
        if not sys.stdin.isatty():
            raise SyncError("Set CALDAV_APP_PASSWORD for non-interactive use")
        password = getpass.getpass("CalDAV app-specific password: ")
    if not username or not password:
        raise SyncError("CalDAV username and app-specific password are required")
    return username, password


def demo_preview() -> None:
    """Run the normal parser and planner against built-in events and an empty target."""
    examples = [
        {
            "id": "demo-workshop",
            "title": "Workshop",
            "allDay": True,
            "startTime": "2028-02-28 00:00",
            "endTime": "2028-03-01 23:59",
        },
        {
            "id": "demo-lab",
            "title": "Evening lab",
            "allDay": False,
            "startTime": "2028-03-02 23:30",
            "endTime": "2028-03-03 00:30",
        },
    ]
    sources = [parse_source_event(row) for row in examples]
    print("Offline demo with synthetic events and an empty target.")
    print_plan(build_plan(sources, []), source_complete=True)
    print("No sign-in, cache access or calendar changes.")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Preview or sync SJTU events to a CalDAV calendar. Preview is the default."
    )
    parser.add_argument(
        "--demo", action="store_true", help="Show an offline synthetic preview (use alone)"
    )
    parser.add_argument("--apply", action="store_true", help="Apply creates and updates")
    parser.add_argument(
        "--delete-stale",
        action="store_true",
        help="Delete stale managed events; requires --apply and confirmation",
    )
    parser.add_argument(
        "--confirm-delete",
        metavar="DELETE-N-DIGEST",
        help="Plan-specific deletion token printed by the preview",
    )
    parser.add_argument("--calendar-name")
    parser.add_argument("--caldav-url")
    parser.add_argument("--caldav-user", help="CalDAV username; prefer CALDAV_USERNAME")
    parser.add_argument("--days-before", type=int, default=30)
    parser.add_argument("--days-after", type=int, default=30)
    parser.add_argument("--page-size", type=int, default=200)
    parser.add_argument(
        "--cache-session",
        action="store_true",
        help="Opt in to a 12-hour local JAccount cookie cache",
    )
    parser.add_argument(
        "--logout",
        action="store_true",
        help="Delete the local cookie cache and exit",
    )
    args = parser.parse_args(argv)
    if args.demo:
        if len(sys.argv[1:] if argv is None else argv) != 1:
            parser.error("--demo must be used alone")
        return args
    if args.calendar_name is None:
        args.calendar_name = os.environ.get("CALDAV_CALENDAR_NAME", "SJTU Calendar")
    if args.caldav_url is None:
        args.caldav_url = os.environ.get("CALDAV_URL", DEFAULT_CALDAV_URL)
    if args.delete_stale and not args.apply:
        parser.error("--delete-stale requires --apply")
    if args.confirm_delete and not args.delete_stale:
        parser.error("--confirm-delete requires --delete-stale")
    if args.page_size < 1:
        parser.error("page size must be positive")
    if not args.logout:
        try:
            sync_window(args.days_before, args.days_after)
        except SyncError as exc:
            parser.error(str(exc))
    return args


def run(args: argparse.Namespace) -> int:
    if args.demo:
        demo_preview()
        return 0
    if args.logout:
        message = (
            "Removed local JAccount session cache." if clear_cookie_cache() else "No cache found."
        )
        print(message)
        return 0

    session = build_http_session()
    client = None
    try:
        authenticate_sjtu(session, args.cache_session)
        source_events, source_complete, window_start, window_end = fetch_source_events(
            session, args.days_before, args.days_after, args.page_size
        )
        username, password = get_caldav_credentials(args)
        client, target_calendar = connect_target_calendar(
            args.caldav_url, username, password, args.calendar_name
        )
        existing = target_calendar.search(
            start=window_start,
            end=window_end,
            event=True,
        )
        plan = build_plan(source_events, existing)
        confirmation = None
        if source_complete and plan.deletes and (not args.apply or args.delete_stale):
            confirmation = deletion_confirmation(
                plan,
                username,
                str(getattr(target_calendar, "url", None) or args.caldav_url),
                args.calendar_name,
                window_start,
                window_end,
            )
        print_plan(plan, source_complete, confirmation if not args.apply else None)
        validate_apply_safety(args, plan, source_complete, confirmation)
        if not args.apply:
            print("\nPreview only; no calendar changes were made.")
            return 0
        apply_plan(plan, target_calendar, args.delete_stale)
        print("\nSynchronization completed.")
        return 0
    finally:
        session.close()
        if client is not None:
            client.close()


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(parse_args(argv))
    except KeyboardInterrupt:
        print("\nCancelled; no further changes will be made.", file=sys.stderr)
        return 130
    except SyncError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Unexpected {type(exc).__name__}; secrets were not printed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
