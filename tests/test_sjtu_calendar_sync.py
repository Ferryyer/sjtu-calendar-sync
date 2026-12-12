from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar, Event

SCRIPT = Path(__file__).parents[1] / "scripts" / "sjtu_calendar_sync.py"
SPEC = importlib.util.spec_from_file_location("sjtu_calendar_sync_script", SCRIPT)
assert SPEC and SPEC.loader
sync = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sync
SPEC.loader.exec_module(sync)


class FakeResource:
    def __init__(self, component):
        self.component = component

    def get_icalendar_component(self):
        return self.component


class FakeCalendar:
    def __init__(self):
        self.payload = None

    def add_event(self, payload):
        self.payload = payload
        return object()


def event(source_id="course-1", title="Calculus", location="Room 101"):
    tz = ZoneInfo("Asia/Shanghai")
    return sync.SourceEvent(
        source_id=source_id,
        title=title,
        starts_at=datetime(2026, 9, 22, 8, 0, tzinfo=tz),
        ends_at=datetime(2026, 9, 22, 10, 0, tzinfo=tz),
        location=location,
    )


def component_for(source, *, marked=True, title=None):
    component = Event()
    component.add("summary", title or source.title)
    component.add("dtstart", source.starts_at)
    component.add("dtend", source.ends_at)
    component.add("location", source.location)
    if marked:
        component.add(sync.MANAGED_PROPERTY, source.managed_id)
    return component


def test_parse_requires_a_stable_source_id():
    with pytest.raises(sync.SyncError, match="stable identifier"):
        sync.parse_source_event(
            {
                "title": "Calculus",
                "startTime": "2026-09-22 08:00",
                "endTime": "2026-09-22 10:00",
            }
        )


def test_all_day_same_date_gets_exclusive_end_date():
    parsed = sync.parse_source_event(
        {
            "id": "holiday-1",
            "title": "Holiday",
            "startTime": "2026-10-01 00:00",
            "endTime": "2026-10-01 00:00",
            "allDay": True,
        }
    )
    assert parsed.starts_at == date(2026, 10, 1)
    assert parsed.ends_at == date(2026, 10, 2)


def test_uid_is_stable_when_mutable_fields_change():
    original = event()
    changed = event(title="Advanced Calculus", location="Room 202")
    assert original.uid == changed.uid
    assert original.managed_id == changed.managed_id


def test_unmarked_user_event_is_never_adopted():
    source = event()
    personal_event = FakeResource(component_for(source, marked=False))
    plan = sync.build_plan([source], [personal_event])
    assert plan.creates == [source]
    assert plan.updates == []
    assert plan.deletes == []


def test_marked_event_updates_and_stale_managed_event_is_deletable():
    source = event()
    existing = FakeResource(component_for(source, title="Old title"))
    stale_source = event(source_id="old-course")
    stale = FakeResource(component_for(stale_source))
    plan = sync.build_plan([source], [existing, stale])
    assert plan.updates == [(existing, source)]
    assert plan.deletes == [stale]


def test_unchanged_managed_event_is_not_rewritten():
    source = event()
    existing = FakeResource(component_for(source))
    plan = sync.build_plan([source], [existing])
    assert plan.unchanged == [(existing, source)]
    assert plan.creates == []
    assert plan.updates == []


def test_created_icalendar_contains_only_hashed_management_id():
    source = event(source_id="private-source-id")
    target = FakeCalendar()
    sync.create_event(target, source)
    parsed = Calendar.from_ical(target.payload)
    created = next(component for component in parsed.walk() if component.name == "VEVENT")
    assert str(created[sync.MANAGED_PROPERTY]) == source.managed_id
    assert source.source_id not in target.payload


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://i.sjtu.edu.cn/", True),
        ("https://i.sjtu.edu.cn/jaccountlogin", False),
        ("http://i.sjtu.edu.cn/", False),
        ("https://example.com/", False),
    ],
)
def test_authenticated_url_requires_https_portal_not_login(url, expected):
    assert sync.is_authenticated_sjtu_url(url) is expected


@pytest.mark.parametrize(
    ("data", "count", "expected"),
    [
        ({"total": 3}, 3, True),
        ({"total": 4}, 3, False),
        ({"hasNext": False}, 200, True),
        ({"hasNext": True}, 199, False),
        ({}, 199, True),
        ({}, 200, False),
        ({"pageSize": 50}, 50, False),
    ],
)
def test_source_completeness_is_conservative(data, count, expected):
    assert sync.source_response_is_complete(data, count, 200) is expected


def test_count_only_confirmation_is_rejected():
    args = sync.parse_args(["--apply", "--delete-stale", "--confirm-delete", "DELETE-1"])
    plan = sync.SyncPlan(deletes=[object(), object()])
    with pytest.raises(sync.SyncError, match="fresh preview"):
        sync.validate_apply_safety(args, plan, source_complete=True)


def test_incomplete_source_blocks_deletion():
    args = sync.parse_args(["--apply", "--delete-stale", "--confirm-delete", "DELETE-1"])
    plan = sync.SyncPlan(deletes=[object()])
    with pytest.raises(sync.SyncError, match="completeness"):
        sync.validate_apply_safety(args, plan, source_complete=False)


def test_cookie_cache_age_constant_is_twelve_hours():
    assert sync.COOKIE_MAX_AGE_SECONDS == int(timedelta(hours=12).total_seconds())


def test_preview_binds_confirmation_to_plan_and_target(monkeypatch, capsys):
    source = event()
    start = source.starts_at - timedelta(days=1)
    end = source.ends_at + timedelta(days=1)
    first = FakeResource(component_for(event(source_id="stale-one")))
    first.url = "one.ics"
    second = FakeResource(component_for(event(source_id="stale-two")))
    second.url = "two.ics"
    target = SimpleNamespace(url="calendar-a", search=Mock(return_value=[first, second]))
    session = Mock()
    client = Mock()
    feed = Mock(return_value=([source], True, start, end))
    monkeypatch.setattr(sync, "build_http_session", lambda: session)
    monkeypatch.setattr(sync, "authenticate_sjtu", Mock())
    monkeypatch.setattr(sync, "fetch_source_events", feed)
    account = Mock(return_value=("demo", ""))
    monkeypatch.setattr(sync, "get_caldav_credentials", account)
    monkeypatch.setattr(sync, "connect_target_calendar", lambda *args: (client, target))
    apply = Mock()
    monkeypatch.setattr(sync, "apply_plan", apply)
    args = sync.parse_args([])

    def preview():
        assert sync.run(args) == 0
        output = capsys.readouterr().out
        return next(
            (line.split()[-1] for line in output.splitlines() if "confirmation token" in line),
            None,
        )

    token = preview()
    assert token and token.startswith("DELETE-2-")
    assert all(value not in token for value in ("Calculus", "demo", "calendar-a", "one.ics"))
    target.search.return_value = [second, first]
    assert preview() == token
    account.return_value = ("other", "")
    assert preview() != token
    account.return_value = ("demo", "")
    target.url = "calendar-b"
    assert preview() != token
    target.url = "calendar-a"
    feed.return_value = ([source], True, start, end + timedelta(days=1))
    assert preview() != token
    feed.return_value = ([event(title="Renamed")], True, start, end)
    assert preview() != token
    target.search.return_value = [first, second, FakeResource(component_for(source))]
    feed.return_value = ([source], True, start, end)
    no_change = preview()
    assert no_change != token
    feed.return_value = ([event(location="Room 202")], True, start, end)
    assert preview() != no_change
    target.search.return_value = [first, second]
    feed.return_value = ([source], False, start, end)
    assert preview() is None
    feed.return_value = ([source], True, start, end)
    first.url = "replacement.ics"
    assert preview() != token
    first.url = "one.ics"
    first.component = component_for(event(source_id="different"))
    assert preview() != token
    apply.assert_not_called()

    # Exercise only the in-memory plan boundary. No network or writes.
    args.apply = args.delete_stale = True
    args.confirm_delete = token
    with pytest.raises(sync.SyncError, match="preview"):
        sync.run(args)
    assert "confirmation token" not in capsys.readouterr().out
    target.search.return_value = []
    with pytest.raises(sync.SyncError, match="preview"):
        sync.run(args)
    target.search.return_value = [first, second]
    first.component = component_for(event(source_id="stale-one"))
    args.confirm_delete = "DELETE-2"
    with pytest.raises(sync.SyncError, match="preview"):
        sync.run(args)
    apply.assert_not_called()
    args.confirm_delete = token
    assert sync.run(args) == 0
    apply.assert_called_once()
    assert session.close.call_count == client.close.call_count == target.search.call_count


def test_source_and_target_windows_use_the_same_hour():
    session = Mock()
    session.get.return_value.json.return_value = {
        "data": {
            "events": [
                {"id": "demo", "startTime": "2026-09-22 08:00", "endTime": "2026-09-22 10:00"}
            ]
        }
    }
    _, _, start, end = sync.fetch_source_events(session, 2, 3, 100)
    params = session.get.call_args.kwargs["params"]
    assert start == datetime.fromisoformat(params["startDate"]).replace(tzinfo=sync.SHANGHAI_TZ)
    assert end == datetime.fromisoformat(params["endDate"]).replace(tzinfo=sync.SHANGHAI_TZ)


@pytest.mark.parametrize(
    "data",
    [
        {"total": 3, "hasMore": True},
        {"total": 3, "totalCount": 4},
        {"total": 3, "recordsTotal": 2},
        {"total": 2},
        {"total": 3.1},
        {"total": True},
        {"totalCount": -1},
        {"total": 3, "hasNext": "1"},
        {"hasNext": False, "hasMore": True},
        {"hasMore": None},
        {"hasNext": "unknown"},
        {"hasNext": 0.0},
        {"pageSize": 200, "limit": 3},
        {"size": "3.5"},
        {"pageSize": 0},
        {"pageSize": 2, "hasMore": False},
        {"pagination": {"totalPages": 2}},
        {"pageInfo": {"hasPreviousPage": True, "hasNextPage": False}},
        {"pageInfo": None},
        {"offset": 10},
        {"pageNum": 2},
        {"pageIndex": 1},
        {"nextPageToken": "more"},
        {"nextCursor": "more", "hasNext": False},
    ],
)
def test_incomplete_or_contradictory_pagination_is_not_trusted(data):
    assert sync.source_response_is_complete(data, 3, 200) is False


@pytest.mark.parametrize(
    "data",
    [
        {"total": " 3 ", "recordsTotal": 3, "totalCount": "3"},
        {"hasMore": " False ", "hasNext": 0},
        {"size": 3, "total": 3, "hasMore": "0"},
        {"pagination": {"totalPages": "1", "offset": 0}},
        {"pageInfo": {"hasNextPage": False, "hasPreviousPage": False}},
    ],
)
def test_complete_full_page_requires_consistent_end_signals(data):
    assert sync.source_response_is_complete(data, 3, 3) is True


def test_size_or_missing_evidence_cannot_prove_an_empty_or_oversized_page():
    assert sync.source_response_is_complete({"total": 0}, 0, 200) is False
    assert sync.source_response_is_complete({"total": 4}, 4, 3) is False
    assert sync.source_response_is_complete({"size": 3}, 3, 200) is False


@pytest.mark.parametrize("scenario", ["conflict", "envelope", "duplicate"])
def test_uncertain_feed_previews_without_confirmation_or_writes(scenario, monkeypatch, capsys):
    row = {"id": "demo", "startTime": "2026-09-22 08:00", "endTime": "2026-09-22 10:00"}
    data = {"events": [row], "total": 1}
    payload = {"data": data}
    if scenario == "conflict":
        data["hasNext"] = True
    elif scenario == "envelope":
        payload["pagination"] = {"hasMore": True}
    else:
        data.update(events=[row, dict(row)], total=2)
    session = Mock()
    session.get.return_value.json.return_value = payload
    stale = FakeResource(component_for(event(source_id="stale")))
    target = Mock()
    target.search.return_value = [stale]
    client = Mock()
    monkeypatch.setattr(sync, "build_http_session", lambda: session)
    monkeypatch.setattr(sync, "authenticate_sjtu", Mock())
    monkeypatch.setattr(sync, "get_caldav_credentials", lambda args: ("", ""))
    monkeypatch.setattr(sync, "connect_target_calendar", lambda *args: (client, target))
    confirmation = Mock()
    write = Mock()
    monkeypatch.setattr(sync, "deletion_confirmation", confirmation)
    monkeypatch.setattr(sync, "apply_plan", write)
    assert sync.run(sync.parse_args([])) == 0
    output = capsys.readouterr().out
    assert "Create:    1" in output
    assert "Stale/duplicate managed events: 1" in output
    assert "Source completeness verified: no" in output
    assert "Deletion disabled" in output
    assert "confirmation token" not in output
    confirmation.assert_not_called()
    write.assert_not_called()
    target.add_event.assert_not_called()
    client.close.assert_called_once_with()
    session.close.assert_called_once_with()


def fake_caldav(monkeypatch, calendars):
    client = Mock()
    client.get_principal.return_value.get_calendars.return_value = iter(calendars)
    monkeypatch.setitem(sys.modules, "caldav", SimpleNamespace(DAVClient=lambda **kw: client))
    return client


@pytest.mark.parametrize("names", [("Demo", "Demo"), ("Demo", "Other", "Demo"), ("Other",)])
def test_discovery_requires_one_exact_target_and_closes_on_error(monkeypatch, names):
    calendars = [SimpleNamespace(name=name, search=Mock()) for name in names]
    client = fake_caldav(monkeypatch, calendars)
    message = "Multiple" if len(names) > 1 else "not found"
    with pytest.raises(sync.SyncError, match=message) as error:
        sync.connect_target_calendar("https://example.invalid", "", "", "Demo")
    assert "Other" not in str(error.value)
    for calendar in calendars:
        calendar.search.assert_not_called()
    client.close.assert_called_once_with()


def test_discovery_evaluates_each_name_once_and_returns_the_unique_match(monkeypatch):
    target = SimpleNamespace(get_display_name=Mock(return_value="Demo"))
    other = SimpleNamespace(get_display_name=Mock(return_value="demo"))
    client = fake_caldav(monkeypatch, [target, other])
    result = sync.connect_target_calendar("https://example.invalid", "", "", "Demo")
    assert result == (client, target)
    target.get_display_name.assert_called_once_with()
    other.get_display_name.assert_called_once_with()
    client.close.assert_not_called()


def test_missing_display_name_is_not_the_literal_string_none(monkeypatch):
    unnamed = SimpleNamespace(get_display_name=lambda: None)
    client = fake_caldav(monkeypatch, [unnamed])
    with pytest.raises(sync.SyncError, match="not found"):
        sync.connect_target_calendar("https://example.invalid", "", "", "None")
    client.close.assert_called_once_with()


def test_blank_destination_cannot_select_an_unnamed_calendar(monkeypatch):
    factory = Mock()
    monkeypatch.setitem(sys.modules, "caldav", SimpleNamespace(DAVClient=factory))
    with pytest.raises(sync.SyncError, match="nonempty"):
        sync.connect_target_calendar("https://example.invalid", "", "", "  ")
    factory.assert_not_called()
