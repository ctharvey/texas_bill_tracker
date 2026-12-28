"""Today's hearings and floor calendars: the sections drawn from live/today.json (clock frozen at Nov 12, 2026).

The capture has no schedule, so every test serves its own live/today.json (or a 404). The day's rows are the six
filed bills of Nov 12; the hearing sections look ahead and sit outside the day's topic filter.
"""

import json
from urllib.parse import urlsplit

from playwright.sync_api import expect

TODAY = "2026-11-12"
NOTICE = "https://capitol.texas.gov/tlodocs/90R/schedules/html/C00001.HTM"
CALENDAR = "https://capitol.texas.gov/tlodocs/90R/calendars/html/H00001F.HTM"
WATCH_KEY = "tx-bill-atlas-watch-90r"
LONG_COMMITTEE = "House Committee on Public Education, Higher Education and Workforce Investment"
LONG_ROOM = "Extension Hearing Room E2.014, State Capitol Complex"


def schedule(hearings=(), placements=(), calendars=(), stale_meetings=None):
    """A live/today.json document with the capture's sources and the given hearing groups, calendars and placements."""
    def source(stale=None):
        return {"checked_at": "2026-11-12T14:00:00Z", "stale_since": stale}
    return {
        "format": "texas-bill-today-v1",
        "generated_at": "2026-11-12T14:28:53Z",
        "sources": {
            "meetings_house": source(stale_meetings),
            "meetings_senate": source(),
            "calendars_house": source(),
            "calendars_senate": source(),
        },
        "feeds": {"meetings": [], "calendars": list(calendars)},
        "hearings": list(hearings),
        "placements": list(placements),
    }


def serve_schedule(device, data):
    """Serve `data` as live/today.json; everything else stays the frozen capture."""
    device.context.route("**/live/today.json", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(data)))


def seeded(device_factory, site, items):
    """A device whose browser storage already holds `items` (as test_home.py seeds a starred bill)."""
    origin = site.base.rstrip("/")
    return device_factory(storage={"cookies": [], "origins": [
        {"origin": origin, "localStorage": [{"name": k, "value": json.dumps(v)} for k, v in items.items()]}]})


def test_hearings_list_today_and_a_later_day(device):
    serve_schedule(device, schedule(hearings=[
        {"date": TODAY, "chamber": "House", "committee": "Public Education",
         "meetings": [{"time": "8:00 AM", "room": "E2.014", "time_note": "Room change possible", "notice_url": NOTICE}],
         "bills": [{"id": "HB1083", "posted": "2026-11-11"}]},
        {"date": "2026-11-13", "chamber": "Senate", "committee": "State Affairs",
         "meetings": [{"time": "9:00 AM", "room": "E1.028", "time_note": "", "notice_url": ""}],
         "bills": [{"id": "HB1082", "posted": "2026-11-12", "kind": "meeting"}]},
    ]))
    page = device.open("#today")
    expect(page.locator(".today-hearings h2")).to_have_text("Hearings and committee meetings")
    days = page.locator(".today-hearings .hearings-day")
    expect(days).to_have_count(2)
    today = days.nth(0)
    expect(today.locator("h3")).to_have_text("Today, Nov 12, 2026")
    entry = today.locator(".hearing-entry")
    expect(entry).to_have_count(1)
    expect(entry.locator("h4")).to_have_text("8:00 AM House Public Education")
    line = entry.locator(".hearing-meetings li")
    expect(line).to_have_count(1)
    expect(line).to_contain_text("E2.014")
    expect(line).to_contain_text("Room change possible")
    notice = line.locator("a.text-link")
    expect(notice).to_have_text("Notice")
    expect(notice).to_have_attribute("href", NOTICE)
    expect(notice).to_have_attribute("target", "_blank")
    expect(notice).to_have_attribute("aria-label", "Notice for House Public Education, Nov 12, 2026, 8:00 AM")
    row = entry.locator(".bill-row")
    expect(row).to_have_count(1)
    expect(row.locator(".bill-number")).to_have_text("HB 1083")
    expect(row.locator(".row-action")).to_have_text("Public hearing")
    later = days.nth(1)
    later.locator("summary").click()
    expect(later.locator("summary h3")).to_have_text("Nov 13, 2026")
    expect(later.locator("summary span")).to_have_text("1 committee")
    later_entry = later.locator(".hearing-entry")
    expect(later_entry.locator("h4")).to_have_text("9:00 AM Senate State Affairs")
    expect(later_entry.locator(".hearing-meetings li")).to_have_text("E1.028")
    expect(later_entry.locator(".bill-row .bill-number")).to_have_text("HB 1082")
    expect(later_entry.locator(".bill-row .row-action")).to_have_text("Formal meeting")


def test_group_without_meetings_says_time_and_room_not_posted(device):
    serve_schedule(device, schedule(hearings=[
        {"date": TODAY, "chamber": "House", "committee": "Ways and Means",
         "bills": [{"id": "HB1082", "posted": "2026-11-11"}]},
    ]))
    page = device.open("#today")
    entry = page.locator(".today-hearings .hearing-entry")
    expect(entry).to_have_count(1)
    expect(entry.locator("h4")).to_have_text("House Ways and Means")
    expect(entry.locator(".hearing-empty")).to_have_text("Time and room not posted yet.")
    expect(entry.locator(".hearing-meetings")).to_have_count(0)
    expect(entry.locator(".bill-row .bill-number")).to_have_text("HB 1082")


def test_a_group_shows_five_bills_and_the_rest_behind_more_bills(device):
    ids = ("HB1082", "HB1083", "HB1084", "HB1085", "HB1086", "HB1087", "HB1011")
    serve_schedule(device, schedule(hearings=[
        {"date": TODAY, "chamber": "House", "committee": "Public Education",
         "meetings": [{"time": "8:00 AM", "room": "E2.014", "time_note": "", "notice_url": ""}],
         "bills": [{"id": i, "posted": "2026-11-11"} for i in ids]},
    ]))
    page = device.open("#today")
    entry = page.locator(".today-hearings .hearing-entry")
    expect(entry.locator(".bill-row:visible")).to_have_count(5)
    expect(entry.locator(".bill-row .bill-number").first).to_have_text("HB 1082")
    more = entry.locator("details.hearings-more")
    expect(more.locator("summary")).to_have_text("2 more bills")
    expect(more.locator(".bill-row:visible")).to_have_count(0)
    more.locator("summary").click()
    expect(entry.locator(".bill-row:visible")).to_have_count(7)
    expect(more.locator(".bill-row .bill-number")).to_have_text(["HB 1087", "HB 1011"])


def test_floor_calendars_show_the_official_link_and_placed_bills(device):
    serve_schedule(device, schedule(
        calendars=[{"date": TODAY, "chamber": "House", "name": "House Daily Calendar", "url": CALENDAR}],
        placements=[{"date": TODAY, "chamber": "House", "bill": "HB1085", "calendar": "House Daily Calendar"}]))
    page = device.open("#today")
    section = page.locator(".today-calendars")
    expect(section.locator("h2")).to_have_text("Floor calendars")
    day = section.locator(".calendars-day")
    expect(day.locator("h3")).to_have_text("Today, Nov 12, 2026")
    entry = day.locator(".calendar-entry")
    expect(entry.locator("h4")).to_have_text("House")
    link = entry.locator(".calendar-links a.text-link")
    expect(link).to_have_text("House Daily Calendar")
    expect(link).to_have_attribute("href", CALENDAR)
    expect(link).to_have_attribute("target", "_blank")
    row = entry.locator(".bill-row")
    expect(row).to_have_count(1)
    expect(row.locator(".bill-number")).to_have_text("HB 1085")
    expect(row.locator(".row-action")).to_have_text("On the House Daily Calendar")


def test_a_stale_meetings_source_says_the_official_feed_is_not_answering(device):
    serve_schedule(device, schedule(stale_meetings="2026-11-11T12:00:00Z"))
    page = device.open("#today")
    section = page.locator(".today-hearings")
    expect(section.locator("h2")).to_have_text("Hearings and committee meetings")
    expect(section.locator(".today-stale")).to_have_text(
        "Times and rooms were last updated before Nov 11, 2026; the official feed is not answering.")
    expect(section.locator(".hearings-day")).to_have_count(0)
    expect(page.locator(".today-calendars")).to_have_count(0)


def test_without_the_schedule_neither_section_shows(device):
    device.context.route("**/live/today.json", lambda route: route.fulfill(status=404, body=""))
    page = device.open("#today")
    expect(page.locator(".today-hearings")).to_have_count(0)
    expect(page.locator(".today-calendars")).to_have_count(0)
    expect(page.locator("#today-hearings-heading")).to_have_count(0)
    expect(page.locator("#today-calendars-heading")).to_have_count(0)
    expect(page.locator(".section-head h2")).to_have_text("Nov 12, 2026")
    expect(page.locator(".today-group .bill-row")).to_have_count(6)


def test_a_topic_chip_filters_the_day_but_not_the_hearings(device):
    serve_schedule(device, schedule(hearings=[
        {"date": TODAY, "chamber": "House", "committee": "Public Education",
         "meetings": [{"time": "8:00 AM", "room": "E2.014", "time_note": "", "notice_url": ""}],
         "bills": [{"id": "HB1085", "posted": "2026-11-11"}]},
    ]))
    page = device.open("#today")
    expect(page.locator(".today-group .bill-row")).to_have_count(6)
    expect(page.locator(".today-hearings .bill-row")).to_have_count(1)
    page.locator(".topic-chip", has_text="Criminal justice").click()
    expect(page.locator(".today-group .bill-row")).to_have_count(2)
    expect(page.locator(".section-head .subtitle")).to_have_text("2 bills with recorded action")
    expect(page.locator(".today-hearings h2")).to_have_text("Hearings and committee meetings")
    hearing_row = page.locator(".today-hearings .bill-row")
    expect(hearing_row).to_have_count(1)
    expect(hearing_row).to_have_attribute("data-bill-id", "HB1085")
    expect(hearing_row.locator(".bill-number")).to_have_text("HB 1085")


def test_home_shows_upcoming_hearings_and_a_newly_scheduled_starred_bill(device_factory, site):
    device = seeded(device_factory, site, {WATCH_KEY: ["HB1083"]})
    serve_schedule(device, schedule(hearings=[
        {"date": TODAY, "chamber": "House", "committee": "Public Education",
         "meetings": [{"time": "8:00 AM", "room": "E2.014", "time_note": "", "notice_url": NOTICE}],
         "bills": [{"id": "HB1083", "posted": "2026-11-11"}, {"id": "HB1085", "posted": "2026-11-11"}]},
    ]))
    page = device.open("#home")
    upcoming = page.locator(".home-card", has_text="Upcoming hearings")
    expect(upcoming.locator("h2")).to_contain_text("Upcoming hearings")
    expect(upcoming.locator('[data-bill-id="HB1083"] .compact-note')).to_have_text(
        "Hearing Nov 12, 8:00 AM, House Public Education")
    link = upcoming.locator("a.home-more")
    expect(link).to_have_text("Hearings by day \u2192")
    assert link.get_attribute("href") == "/today"
    yours = page.locator(".home-card").first
    expect(yours.locator("h2")).to_contain_text("Latest on your bills")
    expect(yours.locator('[data-bill-id="HB1083"] .compact-note')).to_have_text(
        "Hearing set for Nov 12, 8:00 AM, House Public Education")
    link.click()
    expect(page.locator("#page-title")).to_contain_text("Today at the Lege.")
    assert urlsplit(page.url).path == "/today"
    expect(page.locator(".today-hearings h2")).to_have_text("Hearings and committee meetings")


def test_phone_width_has_no_sideways_scroll(device, viewport):
    serve_schedule(device, schedule(
        hearings=[{"date": TODAY, "chamber": "House", "committee": LONG_COMMITTEE,
                   "meetings": [{"time": "8:00 AM", "room": LONG_ROOM, "time_note": "", "notice_url": NOTICE}],
                   "bills": [{"id": "HB1082", "posted": "2026-11-11"}, {"id": "HB1083", "posted": "2026-11-11"}]}],
        calendars=[{"date": TODAY, "chamber": "House", "name": "House Daily Calendar", "url": CALENDAR}],
        placements=[{"date": TODAY, "chamber": "House", "bill": "HB1085", "calendar": "House Daily Calendar"}]))
    page = device.open("#today")
    expect(page.locator(".today-hearings")).to_be_visible()
    if viewport != "phone":
        return
    widths = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert widths[0] <= widths[1], f"sideways scroll at phone width: {widths}"
