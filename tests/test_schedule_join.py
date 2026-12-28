import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync import files as files_module  # noqa: E402
from atlas.sync.schedule import (  # noqa: E402
    FEEDS,
    LOG_FORMAT,
    TODAY_FORMAT,
    build_today,
    floor_placements,
    scheduled_bills,
    sync_schedule,
)

NOW = datetime(2027, 2, 2, 15, 0, tzinfo=timezone.utc)
TODAY = "2027-02-02"


def item_xml(title, link, description=""):
    return (f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
            f"<description>{escape(description)}</description></item>")


def rss(*items):
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>'
            + "".join(items) + "</channel></rss>").encode("utf-8")


def placeholder(kind):
    title = "No committee meetings scheduled." if kind == "meetings" else "No calendars are available."
    return rss(f"<item><title>{title}</title></item>")


def meeting_xml(committee, mdy, stem="C4102027020308301", description="Time: 8:00 AM, Location: E1.030"):
    title = f"{committee} - {mdy}"
    link = f"https://capitol.texas.gov/tlodocs/89R/schedules/html/{stem}.htm"
    return item_xml(title, link, description)


def calendar_xml(name, mdy, stem="H120270203"):
    title = f"{name} - {mdy}"
    link = f"https://capitol.texas.gov/tlodocs/89R/calendars/html/{stem}.htm"
    return item_xml(title, link)


def meeting_row(meeting_id, chamber, committee, day, time="8:00 AM", room="E1.030"):
    return {"id": meeting_id, "chamber": chamber, "committee": committee, "code": "410", "date": day,
            "time": time, "time_note": "", "room": room, "notice_url": "https://capitol.texas.gov/notice.htm"}


def make_fetch(values):
    by_name = dict(values)

    def fetch(url):
        name = next(name for name, feed_url in FEEDS.items() if feed_url == url)
        value = by_name.get(name)
        if value is None:
            value = placeholder("meetings" if name.startswith("meetings") else "calendars")
        if isinstance(value, Exception):
            raise value
        return value

    return fetch


def run_sync(tmp, values, now=NOW, bills=None, histories=None, fetch=None, log_path=None):
    path = tmp / "today.json"
    log = log_path or (tmp / "logs" / "hearings.json")
    pauses = []
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        result = sync_schedule(bills or [], histories or {}, path, log, now=now,
                               fetch=fetch or make_fetch(values), pause=pauses.append)
    return result, path, log, pauses, stderr.getvalue()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def previous_today(**extra):
    payload = {
        "format": TODAY_FORMAT,
        "generated_at": "2027-02-01T15:00:00Z",
        "sources": {},
        "feeds": {"meetings": [], "calendars": []},
        "hearings": [],
        "placements": [],
    }
    payload.update(extra)
    return payload


class ScheduledBillsTests(unittest.TestCase):
    def test_scheduling_texts_kinds_last_committee_and_cancellations(self):
        bills = [
            {"id": "HB2", "committees": [
                {"chamber": "House", "name": "Elections"},
                {"chamber": "Senate", "name": "State Affairs"},
                {"chamber": "House", "name": "Ways & Means", "subcommittee": "S/C on Article III"},
            ]},
            {"id": "SB10"},
            {"id": "HB10"},
        ]
        histories = {
            "HB2": {"events": [
                {"code": "H100", "date": "2027-02-03", "text": "Scheduled for public hearing on . . ."},
                {"code": "H101", "date": "2027-02-03", "text": "Scheduled for formal meeting on . . ."},
                {"code": "S201", "date": "2027-02-03", "text": "Public hearing continued on . . ."},
                {"code": "X300", "date": "2027-02-03", "text": "Scheduled for public hearing on . . ."},
                {"code": "H400", "date": "2027-01-30", "text": "Scheduled for formal meeting on . . ."},
                {"code": "H500", "date": "2027-02-04", "text": "Scheduled for public hearing on . . ."},
                {"code": "H501", "date": "2027-02-04", "text": "Meeting cancelled"},
                {"code": "H700", "date": "2027-02-05", "text": "Scheduled for public hearing on . . ."},
                {"code": "H701", "date": "2027-02-05", "text": "Scheduled for public hearing on . . ."},
                {"code": "H702", "date": "2027-02-05", "text": "Meeting cancelled"},
                {"code": None, "date": None, "text": None},
            ]},
            "SB10": {"events": [
                {"code": "S1", "date": "2027-02-03", "text": "scheduled for formal meeting"},
            ]},
            "HB99": {"events": [
                {"code": "H1", "date": "2027-02-03", "text": "Scheduled for public hearing"},
            ]},
        }
        rows = scheduled_bills(bills, histories, "2027-02-01")
        self.assertEqual(rows, [
            {"bill": "HB2", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "Ways & Means", "subcommittee": "S/C on Article III"},
            {"bill": "HB2", "chamber": "Senate", "date": "2027-02-03", "kind": "hearing",
             "committee": "State Affairs", "subcommittee": ""},
            {"bill": "SB10", "chamber": "Senate", "date": "2027-02-03", "kind": "meeting",
             "committee": "", "subcommittee": ""},
            {"bill": "HB2", "chamber": "House", "date": "2027-02-05", "kind": "hearing",
             "committee": "Ways & Means", "subcommittee": "S/C on Article III"},
        ])

    def test_cancelled_then_scheduled_again_on_a_later_date(self):
        bills = [{"id": "HB1"}]
        histories = {"HB1": {"events": [
            {"code": "H1", "date": "2027-02-03", "text": "Scheduled for public hearing"},
            {"code": "H1", "date": "2027-02-03", "text": "Meeting cancelled"},
            {"code": "H1", "date": "2027-02-04", "text": "Scheduled for public hearing"},
        ]}}
        rows = scheduled_bills(bills, histories, "2027-02-01")
        self.assertEqual([(row["date"], row["kind"]) for row in rows], [("2027-02-04", "hearing")])


class FloorPlacementsTests(unittest.TestCase):
    def test_matches_extracts_dedupes_and_sorts(self):
        histories = {
            "HB10": {"events": [
                {"code": "H1", "date": "2027-02-03", "text": "Placed on the Daily House Calendar"},
                {"code": "H1", "date": "2027-02-03", "text": "Placed on the Daily House Calendar"},
                {"code": "H2", "date": "2027-02-02", "text": "PLACED ON General State Calendar"},
                {"code": "H3", "date": "2027-01-31", "text": "Placed on General State Calendar"},
                {"code": "H4", "date": "2027-02-03", "text": "Considered in Calendars"},
                {"code": "H5", "date": None, "text": "Placed on Local Calendar"},
            ]},
            "HB2": {"events": [
                {"code": "H1", "date": "2027-02-03", "text": "placed on the House Calendar"},
            ]},
            "SB1": {"events": [
                {"code": "S1", "date": "2027-02-03", "text": "Placed on intent calendar"},
            ]},
            "HB3": {"events": [
                {"code": "X1", "date": "2027-02-04", "text": "Placed on Local Calendar"},
            ]},
        }
        rows = floor_placements(histories, "2027-02-02")
        self.assertEqual(rows, [
            {"bill": "HB10", "chamber": "House", "date": "2027-02-02", "calendar": "General State Calendar"},
            {"bill": "HB2", "chamber": "House", "date": "2027-02-03", "calendar": "House Calendar"},
            {"bill": "HB10", "chamber": "House", "date": "2027-02-03", "calendar": "Daily House Calendar"},
            {"bill": "SB1", "chamber": "Senate", "date": "2027-02-03", "calendar": "intent calendar"},
        ])


class BuildTodayTests(unittest.TestCase):
    def test_ampersand_matches_and_two_meetings_one_day(self):
        meetings = [
            meeting_row("m2", "House", "Ways & Means", "2027-02-03", "1:00 PM"),
            meeting_row("m1", "House", "Ways and Means", "2027-02-03", "12:30 PM"),
        ]
        bill_rows = [
            {"bill": "HB10", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "Ways and Means", "subcommittee": ""},
            {"bill": "HB2", "chamber": "House", "date": "2027-02-03", "kind": "meeting",
             "committee": "Ways & Means", "subcommittee": ""},
        ]
        groups = build_today(meetings, bill_rows, {}, TODAY)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["committee"], "Ways & Means")
        self.assertEqual([meeting["id"] for meeting in group["meetings"]], ["m1", "m2"])
        self.assertEqual(set(group["meetings"][0]),
                         {"id", "code", "time", "time_note", "room", "notice_url"})
        self.assertEqual([(bill["id"], bill["kind"], bill["posted"]) for bill in group["bills"]], [
            ("HB2", "meeting", TODAY),
            ("HB10", "hearing", TODAY),
        ])

    def test_subcommittee_match_fallback_and_plain_committee_not_subcommittee(self):
        meetings = [
            meeting_row("a1", "House", "Appropriations - S/C on Article III", "2027-02-03", "8:00 AM"),
            meeting_row("a2", "House", "Appropriations", "2027-02-04", "9:00 AM"),
            meeting_row("h1", "House", "Subcommittee on Higher Education", "2027-02-05", "10:00 AM"),
            meeting_row("f1", "House", "Finance", "2027-02-06", "11:00 AM"),
        ]
        bill_rows = [
            {"bill": "HB1", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "Appropriations", "subcommittee": "Article III"},
            {"bill": "HB2", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "Appropriations", "subcommittee": "S/C on Article III"},
            {"bill": "HB3", "chamber": "House", "date": "2027-02-04", "kind": "hearing",
             "committee": "Appropriations", "subcommittee": "Article IV"},
            {"bill": "HB4", "chamber": "House", "date": "2027-02-05", "kind": "hearing",
             "committee": "Education", "subcommittee": "Higher Education"},
            {"bill": "HB5", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "Appropriations", "subcommittee": ""},
        ]
        groups = build_today(meetings, bill_rows, {}, TODAY)
        by_meeting = {group["meetings"][0]["id"]: group for group in groups if group["meetings"]}
        self.assertEqual([bill["id"] for bill in by_meeting["a1"]["bills"]], ["HB1", "HB2"])
        self.assertEqual([bill["id"] for bill in by_meeting["a2"]["bills"]], ["HB3"])
        self.assertEqual([bill["id"] for bill in by_meeting["h1"]["bills"]], ["HB4"])
        self.assertEqual(by_meeting["f1"]["bills"], [])
        plain = [group for group in groups if group["committee"] == "Appropriations"
                 and group["date"] == "2027-02-03"]
        self.assertEqual(len(plain), 1)
        self.assertEqual(plain[0]["meetings"], [])
        self.assertEqual([bill["id"] for bill in plain[0]["bills"]], ["HB5"])

    def test_meeting_without_bills_sorted_by_clock_time_and_no_time_last(self):
        meetings = [
            meeting_row("late", "House", "Zeta", "2027-02-03", "1:00 PM"),
            meeting_row("noon", "House", "Alpha", "2027-02-03", "12:30 PM"),
            meeting_row("ten", "House", "Beta", "2027-02-03", "10:00 AM"),
            meeting_row("nine", "House", "Gamma", "2027-02-03", "9:00 AM"),
            meeting_row("none", "House", "Delta", "2027-02-03", ""),
        ]
        groups = build_today(meetings, [], {}, TODAY)
        self.assertEqual([group["committee"] for group in groups],
                         ["Gamma", "Beta", "Alpha", "Zeta", "Delta"])
        self.assertTrue(all(group["bills"] == [] for group in groups))

    def test_bill_without_meeting_no_committee_and_posted_carried_over(self):
        bill_rows = [
            {"bill": "HB10", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "New Committee", "subcommittee": ""},
            {"bill": "HB2", "chamber": "House", "date": "2027-02-03", "kind": "meeting",
             "committee": "New Committee", "subcommittee": ""},
            {"bill": "SB1", "chamber": "House", "date": "2027-02-03", "kind": "hearing",
             "committee": "", "subcommittee": ""},
        ]
        previous_posted = {("HB2", "House", "2027-02-03"): "2027-01-20"}
        groups = build_today([], bill_rows, previous_posted, TODAY)
        self.assertEqual([(group["committee"], group["meetings"]) for group in groups],
                         [("", []), ("New Committee", [])])
        self.assertEqual([(bill["id"], bill["posted"]) for bill in groups[1]["bills"]],
                         [("HB2", "2027-01-20"), ("HB10", TODAY)])
        self.assertEqual([bill["id"] for bill in groups[0]["bills"]], ["SB1"])


class SyncScheduleTests(unittest.TestCase):
    def test_reads_four_feeds_pauses_between_and_writes_today_and_log(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            values = {
                "meetings_house": rss(meeting_xml("Public Education", "2/3/2027")),
                "calendars_house": rss(calendar_xml("Daily House Calendar", "2/3/2027")),
            }
            bills = [{"id": "HB1", "committees": [{"chamber": "House", "name": "Public Education"}]}]
            histories = {"HB1": {"events": [
                {"code": "H100", "date": "2027-02-03", "text": "Scheduled for public hearing"},
                {"code": "H101", "date": "2027-02-03", "text": "Placed on Daily House Calendar"},
            ]}}
            result, path, log, pauses, stderr = run_sync(tmp, values, bills=bills, histories=histories)
            self.assertEqual(pauses, [1, 1, 1])
            self.assertEqual(stderr, "")
            self.assertEqual(result["failed"], 0)
            self.assertEqual(result["stale_feeds"], [])
            data = read_json(path)
            self.assertEqual(data["format"], TODAY_FORMAT)
            self.assertEqual(data["generated_at"], "2027-02-02T15:00:00Z")
            self.assertEqual(set(data["sources"]), set(FEEDS))
            for source in data["sources"].values():
                self.assertEqual(source, {"checked_at": "2027-02-02T15:00:00Z", "stale_since": None})
            self.assertEqual([row["id"] for row in data["feeds"]["meetings"]], ["89R-C4102027020308301"])
            self.assertEqual([row["name"] for row in data["feeds"]["calendars"]], ["Daily House Calendar"])
            self.assertEqual(data["placements"], [
                {"bill": "HB1", "chamber": "House", "date": "2027-02-03", "calendar": "Daily House Calendar"},
            ])
            self.assertEqual([bill["id"] for bill in data["hearings"][0]["bills"]], ["HB1"])
            self.assertTrue(log.is_file())
            log_data = read_json(log)
            self.assertEqual(log_data["format"], LOG_FORMAT)
            entry = log_data["meetings"]["89R-C4102027020308301"]
            self.assertEqual(entry["first_seen"], TODAY)
            self.assertFalse(entry["withdrawn"])
            self.assertEqual(entry["chamber"], "House")
            self.assertEqual(result["meetings"], data["feeds"]["meetings"])
            self.assertEqual(result["calendars"], data["feeds"]["calendars"])
            self.assertEqual(result["hearings"], data["hearings"])

    def test_failed_feed_keeps_rows_and_first_stale_since_then_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            house = rss(meeting_xml("Public Education", "2/5/2027", "C4102027020508001"))
            calendar = rss(calendar_xml("House Calendar", "2/5/2027"))
            first = NOW
            second = NOW + timedelta(hours=1)
            third = NOW + timedelta(hours=2)
            fourth = NOW + timedelta(hours=3)
            result1, path1, log, _, _ = run_sync(tmp, {
                "meetings_house": house, "calendars_house": calendar,
            }, now=first)
            self.assertEqual(result1["failed"], 0)
            run2, _, _, _, err2 = run_sync(tmp, {
                "meetings_house": OSError("house down"),
                "calendars_house": rss(calendar_xml("New Calendar", "2/6/2027")),
            }, now=second)
            self.assertEqual(run2["failed"], 1)
            self.assertIn("house down", err2)
            self.assertEqual([row["id"] for row in run2["meetings"]], ["89R-C4102027020508001"])
            self.assertEqual([row["name"] for row in run2["calendars"]], ["New Calendar"])
            data2 = read_json(path1)
            self.assertEqual(data2["sources"]["meetings_house"], {
                "checked_at": "2027-02-02T15:00:00Z", "stale_since": "2027-02-02T16:00:00Z",
            })
            for name in ("meetings_senate", "calendars_house", "calendars_senate"):
                self.assertEqual(data2["sources"][name]["checked_at"], "2027-02-02T16:00:00Z")
                self.assertIsNone(data2["sources"][name]["stale_since"])
            self.assertFalse(read_json(log)["meetings"]["89R-C4102027020508001"]["withdrawn"])
            run3, _, _, _, _ = run_sync(tmp, {
                "meetings_house": OSError("still down"),
            }, now=third)
            self.assertEqual(run3["failed"], 1)
            self.assertEqual(run3["stale_feeds"], [])
            data3 = read_json(path1)
            self.assertEqual(data3["sources"]["meetings_house"]["stale_since"], "2027-02-02T16:00:00Z")
            self.assertEqual(data3["sources"]["meetings_house"]["checked_at"], "2027-02-02T15:00:00Z")
            self.assertEqual(data3["sources"]["meetings_senate"]["checked_at"], "2027-02-02T17:00:00Z")
            moved = rss(meeting_xml("Public Education", "2/5/2027", "C4102027020508001",
                                    "Time: 9:00 AM, Location: E2.000"))
            run4, _, _, _, _ = run_sync(tmp, {"meetings_house": moved}, now=fourth)
            self.assertEqual(run4["failed"], 0)
            data4 = read_json(path1)
            self.assertEqual(data4["sources"]["meetings_house"], {
                "checked_at": "2027-02-02T18:00:00Z", "stale_since": None,
            })
            entry = read_json(log)["meetings"]["89R-C4102027020508001"]
            self.assertEqual(entry["first_seen"], TODAY)
            self.assertEqual(entry["time"], "9:00 AM")
            self.assertEqual(entry["room"], "E2.000")

    def test_stale_feeds_only_from_24_hours(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            old = "2027-02-01T15:00:00Z"
            nearly = "2027-02-01T16:00:00Z"
            payload = previous_today(sources={
                "meetings_house": {"checked_at": "old", "stale_since": old},
                "meetings_senate": {"checked_at": "old", "stale_since": nearly},
                "calendars_house": {"checked_at": "old", "stale_since": "2027-01-30T00:00:00Z"},
                "calendars_senate": {"checked_at": "old", "stale_since": "2027-01-30T00:00:00Z"},
            })
            (tmp / "today.json").write_text(json.dumps(payload), encoding="utf-8")
            result, path, _, _, _ = run_sync(tmp, {
                "meetings_house": OSError("down"),
                "meetings_senate": OSError("down"),
                "calendars_senate": OSError("down"),
            }, now=NOW)
            self.assertEqual(result["failed"], 3)
            self.assertEqual(result["stale_feeds"], ["calendars_senate", "meetings_house"])
            sources = read_json(path)["sources"]
            self.assertEqual(sources["meetings_house"]["stale_since"], old)
            self.assertEqual(sources["calendars_senate"]["stale_since"], "2027-01-30T00:00:00Z")
            self.assertIsNone(sources["calendars_house"]["stale_since"])
            self.assertEqual(sources["calendars_house"]["checked_at"], "2027-02-02T15:00:00Z")

    def test_posted_carried_over_from_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            previous = previous_today(hearings=[{
                "chamber": "House", "date": "2027-02-03", "committee": "New Committee", "meetings": [],
                "bills": [{"id": "HB1", "kind": "hearing", "posted": "2027-01-30"}],
            }])
            (tmp / "today.json").write_text(json.dumps(previous), encoding="utf-8")
            bills = [{"id": "HB1"}, {"id": "HB2"}]
            histories = {
                "HB1": {"events": [{"code": "H1", "date": "2027-02-03", "text": "Scheduled for public hearing"}]},
                "HB2": {"events": [{"code": "H1", "date": "2027-02-03", "text": "Scheduled for public hearing"}]},
            }
            result, _, _, _, _ = run_sync(tmp, {}, bills=bills, histories=histories)
            bills_out = result["hearings"][0]["bills"]
            self.assertEqual([(bill["id"], bill["posted"]) for bill in bills_out], [
                ("HB1", "2027-01-30"), ("HB2", TODAY),
            ])

    def test_yesterday_kept_and_older_dropped_including_carried_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            previous = previous_today(feeds={
                "meetings": [
                    meeting_row("keep", "House", "", "2027-02-01"),
                    meeting_row("drop", "House", "", "2027-01-31"),
                ],
                "calendars": [
                    {"chamber": "House", "name": "Keep", "date": "2027-02-01", "url": "https://capitol.texas.gov/keep"},
                    {"chamber": "House", "name": "Drop", "date": "2027-01-31", "url": "https://capitol.texas.gov/drop"},
                ],
            })
            (tmp / "today.json").write_text(json.dumps(previous), encoding="utf-8")
            bills = [{"id": "HB1"}, {"id": "HB2"}, {"id": "HB3"}]
            histories = {
                "HB1": {"events": [{"code": "H1", "date": "2027-02-01", "text": "Scheduled for public hearing"}]},
                "HB2": {"events": [{"code": "H1", "date": "2027-01-31", "text": "Scheduled for public hearing"}]},
                "HB3": {"events": [{"code": "H1", "date": "2027-02-02", "text": "Scheduled for public hearing"}]},
                "HB4": {"events": [{"code": "H1", "date": "2027-02-01", "text": "Placed on House Calendar"}]},
                "HB5": {"events": [{"code": "H1", "date": "2027-01-31", "text": "Placed on House Calendar"}]},
            }
            result, _, _, _, _ = run_sync(tmp, {
                "meetings_house": OSError("down"),
                "calendars_house": OSError("down"),
            }, bills=bills, histories=histories)
            self.assertEqual([row["id"] for row in result["meetings"]], ["keep"])
            self.assertEqual([row["name"] for row in result["calendars"]], ["Keep"])
            self.assertEqual(sorted({bill["id"] for group in result["hearings"] for bill in group["bills"]}),
                             ["HB1", "HB3"])
            self.assertEqual([row["bill"] for row in result["placements"]], ["HB4"])

    def test_now_in_utc_counts_as_previous_chicago_day(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            log = tmp / "hearings.json"
            seeded = {"format": LOG_FORMAT, "meetings": {
                "future": {"id": "future", "chamber": "House", "date": "2027-02-02",
                           "first_seen": "2027-01-25", "withdrawn": False},
                "today": {"id": "today", "chamber": "House", "date": "2027-02-01",
                          "first_seen": "2027-01-25", "withdrawn": False},
            }}
            log.write_text(json.dumps(seeded), encoding="utf-8")
            now = datetime(2027, 2, 2, 4, 30, tzinfo=timezone.utc)
            values = {"meetings_house": rss(
                meeting_xml("Public Education", "1/31/2027", "C4102027013108001"),
                meeting_xml("Public Education", "1/30/2027", "C4102027013008001"),
            )}
            result, path, _, _, _ = run_sync(tmp, values, now=now, log_path=log)
            self.assertEqual([row["date"] for row in result["meetings"]], ["2027-01-31"])
            data = read_json(path)
            self.assertEqual(data["generated_at"], "2027-02-02T04:30:00Z")
            log_data = read_json(log)["meetings"]
            self.assertEqual(log_data["89R-C4102027013108001"]["first_seen"], "2027-02-01")
            self.assertTrue(log_data["future"]["withdrawn"])
            self.assertFalse(log_data["today"]["withdrawn"])

    def test_corrupt_previous_today_is_a_clean_start(self):
        for contents in ("{broken", json.dumps({"format": "other", "feeds": {
                "meetings": [{"chamber": "House", "date": "2027-02-03"}]}})):
            with self.subTest(contents=contents[:10]), tempfile.TemporaryDirectory() as directory:
                tmp = Path(directory)
                (tmp / "today.json").write_text(contents, encoding="utf-8")
                result, path, _, _, _ = run_sync(tmp, {"meetings_house": OSError("down")})
                data = read_json(path)
                self.assertEqual(data["format"], TODAY_FORMAT)
                self.assertEqual(data["feeds"]["meetings"], [])
                self.assertEqual(result["failed"], 1)
                self.assertIsNone(data["sources"]["meetings_house"]["checked_at"])
                self.assertEqual(data["sources"]["meetings_house"]["stale_since"], "2027-02-02T15:00:00Z")

    def test_corrupt_log_is_untouched_and_raises_after_today_written(self):
        corrupt = [
            "not json",
            json.dumps({"format": "wrong", "meetings": {}}),
            json.dumps({"format": LOG_FORMAT, "meetings": []}),
        ]
        for contents in corrupt:
            with self.subTest(contents=contents[:16]), tempfile.TemporaryDirectory() as directory:
                tmp = Path(directory)
                log = tmp / "logs" / "hearings.json"
                log.parent.mkdir()
                log.write_text(contents, encoding="utf-8")
                with self.assertRaises(RuntimeError) as caught:
                    run_sync(tmp, {}, log_path=log)
                self.assertIn(str(log), str(caught.exception))
                self.assertEqual(log.read_text(encoding="utf-8"), contents)
                self.assertTrue((tmp / "today.json").is_file())
                self.assertEqual(read_json(tmp / "today.json")["format"], TODAY_FORMAT)

    def test_log_unchanged_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            values = {"meetings_house": rss(
                meeting_xml("Public Education", "2/5/2027", "C4102027020508001"))}
            with mock.patch("atlas.sync.files._atomic_write",
                            wraps=files_module._atomic_write) as atomic:
                _, _, log, _, _ = run_sync(tmp, values, now=NOW)
                self.assertEqual(atomic.call_count, 1)
                first = log.read_bytes()
                _, _, _, _, _ = run_sync(tmp, values, now=NOW + timedelta(days=1))
                self.assertEqual(atomic.call_count, 1)
                self.assertEqual(log.read_bytes(), first)

    def test_withdrawn_then_listed_again_updates_row_and_keeps_first_seen(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            log = tmp / "hearings.json"
            meeting_id = "89R-C4102027020508001"
            seeded = {"format": LOG_FORMAT, "meetings": {
                meeting_id: {"id": meeting_id, "chamber": "House", "committee": "Public Education",
                             "code": "410", "date": "2027-02-05", "time": "8:00 AM", "time_note": "",
                             "room": "E1.030", "notice_url": "https://capitol.texas.gov/notice.htm",
                             "first_seen": "2027-01-30", "withdrawn": False},
            }}
            log.write_text(json.dumps(seeded), encoding="utf-8")
            run_sync(tmp, {}, now=NOW, log_path=log)
            entry = read_json(log)["meetings"][meeting_id]
            self.assertTrue(entry["withdrawn"])
            self.assertEqual(entry["first_seen"], "2027-01-30")
            changed = rss(meeting_xml("Public Education", "2/5/2027", "C4102027020508001",
                                      "Time: 9:00 AM, Location: E2.010"))
            run_sync(tmp, {"meetings_house": changed}, now=NOW, log_path=log)
            entry = read_json(log)["meetings"][meeting_id]
            self.assertFalse(entry["withdrawn"])
            self.assertEqual(entry["first_seen"], "2027-01-30")
            self.assertEqual(entry["time"], "9:00 AM")
            self.assertEqual(entry["room"], "E2.010")

    def test_failed_feed_withdraws_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            log = tmp / "hearings.json"
            seeded = {"format": LOG_FORMAT, "meetings": {
                "future": {"id": "future", "chamber": "House", "date": "2027-02-05",
                           "first_seen": "2027-01-30", "withdrawn": False},
            }}
            log.write_text(json.dumps(seeded), encoding="utf-8")
            run_sync(tmp, {"meetings_house": OSError("down")}, now=NOW, log_path=log)
            self.assertFalse(read_json(log)["meetings"]["future"]["withdrawn"])

    def test_empty_feed_only_withdraws_its_own_chamber(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            log = tmp / "hearings.json"
            seeded = {"format": LOG_FORMAT, "meetings": {
                "house": {"id": "house", "chamber": "House", "date": "2027-02-05",
                          "first_seen": "2027-01-30", "withdrawn": False},
                "senate": {"id": "senate", "chamber": "Senate", "date": "2027-02-05",
                           "first_seen": "2027-01-30", "withdrawn": False},
            }}
            log.write_text(json.dumps(seeded), encoding="utf-8")
            run_sync(tmp, {"meetings_senate": OSError("down")}, now=NOW, log_path=log)
            entries = read_json(log)["meetings"]
            self.assertTrue(entries["house"]["withdrawn"])
            self.assertFalse(entries["senate"]["withdrawn"])

    def test_todays_meeting_is_not_withdrawn(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            log = tmp / "hearings.json"
            seeded = {"format": LOG_FORMAT, "meetings": {
                "today": {"id": "today", "chamber": "House", "date": TODAY,
                          "first_seen": "2027-01-30", "withdrawn": False},
            }}
            log.write_text(json.dumps(seeded), encoding="utf-8")
            run_sync(tmp, {}, now=NOW, log_path=log)
            self.assertFalse(read_json(log)["meetings"]["today"]["withdrawn"])


if __name__ == "__main__":
    unittest.main()
