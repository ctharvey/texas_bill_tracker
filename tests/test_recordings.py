import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync.recordings import (  # noqa: E402
    ARCHIVE_URL,
    LOOK_BACK_DAYS,
    match_recordings,
    parse_archive,
    sync_recordings,
)
from atlas.sync.schedule import LOG_FORMAT, parse_meetings, recent_hearings  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ARCHIVE = FIXTURES / "senate-archive" / "archive-2023-05.html"
MEETINGS = FIXTURES / "tlo-rss" / "meetings-senate-2023-05-18.xml"
NOW = datetime(2023, 5, 22, 15, 0, tzinfo=timezone.utc)
STAMP = "2023-05-22T15:00:00Z"


# Heading as on the live page, 2026-12-28; the Senate's own empty page has not been seen.
EMPTY_ARCHIVE = (b'<html><body><h1 class="pgtitle" id="pgtitle-main">Senate Audio/Video Archive &mdash; '
                 b'90th Session</h1><table class="av-arch"></table></body></html>')


def archive_page(*rows):
    return ("<html><body><table>" + "".join(rows) + "</table></body></html>").encode("utf-8")


def archive_row(day, title, vid, note=""):
    inner = f"<div>{note}</div>" if note else ""
    return (f'<tr><td>{day}</td><td class="av-prog">{title}{inner}</td>'
            f'<td><a href="videoplayer.php?vid={vid}">Play</a></td></tr>')


def meeting(meeting_id, committee, day, chamber="Senate", withdrawn=False, **extra):
    return {"id": meeting_id, "chamber": chamber, "committee": committee, "code": "540",
            "date": day, "time": "9:00 AM", "first_seen": day, "withdrawn": withdrawn, **extra}


def make_log(*meetings, **extra):
    payload = {"format": LOG_FORMAT, "meetings": {m["id"]: dict(m) for m in meetings}}
    payload.update(extra)
    return payload


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class NoFetch:
    def __init__(self):
        self.calls = 0

    def __call__(self, url):
        self.calls += 1
        raise AssertionError("fetch must not be called")


class RecordingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.log = self.dir / "hearings.json"

    def write_log(self, payload):
        self.log.write_text(json.dumps(payload), encoding="utf-8")

    def run_sync(self, fetch, now=NOW):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = sync_recordings(self.log, now=now, fetch=fetch)
        return result, stderr.getvalue()


class FixtureTests(RecordingTestCase):
    def test_fixture_pair_links_all_sixteen_meetings(self):
        rows = parse_archive(ARCHIVE.read_bytes())
        meetings = parse_meetings(MEETINGS.read_bytes(), "Senate")
        self.assertEqual(len(rows), 40)
        self.assertEqual(len(meetings), 16)
        self.write_log(make_log(*meetings))
        result, _ = self.run_sync(lambda url: ARCHIVE.read_bytes())
        self.assertTrue(result["checked"])
        self.assertEqual(result["matched"], 26)
        self.assertEqual(result["ambiguous"], [])
        self.assertEqual(result["unmatched"], [
            "2023-05-22 Senate Committee on Business & Commerce",
            "2023-05-22 Senate Committee on Local Government",
            "2023-05-22 Senate Committee on Jurisprudence",
            "2023-05-22 Senate Committee on Administration",
            "2023-05-22 Senate Committee on Education",
            "2023-05-19 Senate Committee on Administration",
            "2023-05-19 Senate Committee on Education",
        ])
        log = read_json(self.log)["meetings"]
        self.assertEqual(set(log), {m["id"] for m in meetings})
        for entry in log.values():
            self.assertTrue(entry["videos"])
        by_committee = {(entry["committee"], entry["date"]): entry["videos"] for entry in log.values()}
        self.assertEqual(by_committee[("Subcommittee on Higher Education", "2023-05-18")],
                         [{"vid": "19389", "part": 0, "audio_only": True}])
        self.assertEqual(by_committee[("Finance", "2023-05-18")], [
            {"vid": "18985", "part": 1, "audio_only": False},
            {"vid": "18996", "part": 2, "audio_only": True},
        ])
        self.assertEqual(by_committee[("Water, Agriculture & Rural Affairs", "2023-05-19")], [
            {"vid": "19184", "part": 1, "audio_only": False},
            {"vid": "19187", "part": 2, "audio_only": True},
        ])
        self.assertEqual(by_committee[("Health & Human Services", "2023-05-18")],
                         [{"vid": "19049", "part": 0, "audio_only": False}])
        self.assertEqual(by_committee[("Health & Human Services", "2023-05-19")], [
            {"vid": "19030", "part": 1, "audio_only": False},
            {"vid": "19040", "part": 2, "audio_only": True},
        ])


class ParseTests(unittest.TestCase):
    def test_parts_notes_and_ignored_rows(self):
        raw = archive_page(
            archive_row("05/18/2023", "Senate Committee on Finance (Part IV)", "10",
                        "Audio only. Video coming soon."),
            archive_row("05/18/2023", "Senate Committee on Finance (Part II)", "9"),
            archive_row("05/18/2023", "Senate Committee on Finance", "8", "Slides posted."),
            archive_row("05/18/2023", "Senate Session (Part I)", "7"),
            '<tr><td>05/18/2023</td><td class="av-prog">Senate Committee on Finance</td></tr>',
            "<tr><td>bad date</td><td class=\"av-prog\">Senate Committee on Finance</td>"
            '<td><a href="videoplayer.php?vid=6">Play</a></td></tr>',
            '<tr><td>05/18/2023</td><td class="other">Senate Committee on Finance</td>'
            '<td><a href="videoplayer.php?vid=5">Play</a></td></tr>',
            '<tr><td>02/31/2023</td><td class="av-prog">Senate Committee on Finance</td>'
            '<td><a href="videoplayer.php?vid=4">Play</a></td></tr>',
        )
        rows = parse_archive(raw)
        self.assertEqual(rows, [
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "10", "part": 4,
             "audio_only": True},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "9", "part": 2,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "8", "part": 0,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Session", "vid": "7", "part": 1, "audio_only": False},
        ])

    def test_html_without_rows_raises(self):
        with self.assertRaises(ValueError):
            parse_archive(b"<html><body><p>No archive entries.</p></body></html>")

    def test_archive_page_without_player_links_is_empty(self):
        self.assertEqual(parse_archive(EMPTY_ARCHIVE), [])

    def test_archive_page_with_unreadable_player_links_raises(self):
        with self.assertRaises(ValueError):
            parse_archive(EMPTY_ARCHIVE + b'<li><a href="videoplayer.php?vid=5">Finance</a></li>')

    def test_entities_are_decoded_and_title_excludes_note(self):
        raw = archive_page(archive_row(
            "05/18/2023",
            "Senate Committee on Water, Agriculture &amp; Rural Affairs",
            "12",
            "Audio only &amp; more",
        ))
        row = parse_archive(raw)[0]
        self.assertEqual(row["title"], "Senate Committee on Water, Agriculture & Rural Affairs")
        self.assertTrue(row["audio_only"])


class MatchTests(unittest.TestCase):
    def test_serial_comma_and_select_prefix(self):
        rows = [
            {"date": "2023-05-19", "title": "Senate Committee on Water, Agriculture, and Rural Affairs",
             "vid": "1", "part": 0, "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Select Committee on State Affairs",
             "vid": "2", "part": 0, "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Special Committee on State Affairs",
             "vid": "3", "part": 0, "audio_only": False},
        ]
        meetings = [
            meeting("a", "Water, Agriculture & Rural Affairs", "2023-05-19"),
            meeting("b", "Senate State Affairs", "2023-05-18"),
        ]
        videos, report = match_recordings(rows, meetings)
        self.assertEqual(videos, {
            "a": [{"vid": "1", "part": 0, "audio_only": False}],
            "b": [{"vid": "2", "part": 0, "audio_only": False},
                  {"vid": "3", "part": 0, "audio_only": False}],
        })
        self.assertEqual(report, {"matched": 3, "unmatched": [], "ambiguous": []})
        for name in ("Select State Affairs", "Special State Affairs"):  # no "Committee on"
            videos, _ = match_recordings(rows[1:2], [meeting("c", name, "2023-05-18")])
            self.assertEqual(list(videos), ["c"])

    def test_sessions_press_and_joint_hearings_ignored(self):
        rows = [
            {"date": "2023-05-18", "title": "Senate Session", "vid": "1", "part": 1, "audio_only": False},
            {"date": "2023-05-18", "title": "Press Conference", "vid": "2", "part": 0, "audio_only": False},
            {"date": "2023-05-18", "title": "Joint Hearing on School Safety", "vid": "3", "part": 0,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Sunset Advisory Commission", "vid": "4", "part": 0,
             "audio_only": False},
        ]
        meetings = [meeting("a", "Finance", "2023-05-18")]
        videos, report = match_recordings(rows, meetings)
        self.assertEqual(videos, {})
        self.assertEqual(report, {"matched": 0, "unmatched": [], "ambiguous": []})

    def test_subcommittee_never_matches_its_committee(self):
        rows = [
            {"date": "2023-05-18", "title": "Senate Subcommittee on Finance", "vid": "1", "part": 0,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "2", "part": 0,
             "audio_only": False},
        ]
        meetings = [meeting("a", "Finance", "2023-05-18"),
                    meeting("b", "Subcommittee on Finance", "2023-05-18")]
        videos, report = match_recordings(rows, meetings)
        self.assertEqual(videos, {
            "a": [{"vid": "2", "part": 0, "audio_only": False}],
            "b": [{"vid": "1", "part": 0, "audio_only": False}],
        })
        self.assertEqual(report["matched"], 2)

    def test_two_meetings_same_key_share_the_recordings(self):
        rows = [
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "1", "part": 1,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "2", "part": 2,
             "audio_only": False},
        ]
        meetings = [meeting("a", "Finance", "2023-05-18"), meeting("b", "Finance", "2023-05-18")]
        videos, report = match_recordings(rows, meetings)
        shared = [{"vid": "1", "part": 1, "audio_only": False, "shared": True},
                  {"vid": "2", "part": 2, "audio_only": False, "shared": True}]
        self.assertEqual(videos, {"a": shared, "b": shared})
        self.assertEqual(report, {
            "matched": 2,
            "unmatched": [],
            "ambiguous": ["2023-05-18 Senate Committee on Finance"],
        })

    def test_withdrawn_meeting_is_ignored(self):
        rows = [{"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "7", "part": 0,
                 "audio_only": False}]
        meetings = [
            meeting("gone", "Finance", "2023-05-18", withdrawn=True),
            meeting("live", "Finance", "2023-05-18"),
        ]
        videos, report = match_recordings(rows, meetings)
        self.assertEqual(videos, {"live": [{"vid": "7", "part": 0, "audio_only": False}]})
        self.assertEqual(report["matched"], 1)

    def test_s_c_meeting_name_and_house_ignored(self):
        rows = [
            {"date": "2023-05-18", "title": "Senate Subcommittee on Higher Education", "vid": "3",
             "part": 0, "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "4", "part": 0,
             "audio_only": False},
        ]
        meetings = [
            meeting("a", "Education S/C on Higher Education", "2023-05-18"),
            meeting("b", "Finance", "2023-05-18", chamber="House"),
        ]
        videos, report = match_recordings(rows, meetings)
        self.assertEqual(videos, {
            "a": [{"vid": "3", "part": 0, "audio_only": False}],
        })
        self.assertEqual(report["unmatched"], ["2023-05-18 Senate Committee on Finance"])

    def test_videos_dedupe_and_sort(self):
        rows = [
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "20", "part": 2,
             "audio_only": True},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "10", "part": 1,
             "audio_only": False},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "20", "part": 2,
             "audio_only": True},
            {"date": "2023-05-18", "title": "Senate Committee on Finance", "vid": "11", "part": 2,
             "audio_only": False},
        ]
        videos, report = match_recordings(rows, [meeting("a", "Finance", "2023-05-18")])
        self.assertEqual(videos["a"], [
            {"vid": "10", "part": 1, "audio_only": False},
            {"vid": "11", "part": 2, "audio_only": False},
            {"vid": "20", "part": 2, "audio_only": True},
        ])
        self.assertEqual(report["matched"], 3)


class SyncTests(RecordingTestCase):
    def test_missing_log_is_unchecked_and_not_fetched(self):
        fetch = NoFetch()
        result, _ = self.run_sync(fetch)
        self.assertEqual(result, {"checked": False, "matched": 0, "unmatched": [], "ambiguous": [],
                                  "failed": 0, "stale": False})
        self.assertEqual(fetch.calls, 0)
        self.assertFalse(self.log.exists())

    def test_no_fetch_for_future_house_old_or_withdrawn_meetings(self):
        old_day = (NOW.astimezone(timezone.utc).date() - timedelta(days=LOOK_BACK_DAYS + 1)).isoformat()
        cases = [
            make_log(meeting("f", "Finance", "2023-06-01")),
            make_log(meeting("h", "Finance", "2023-05-22", chamber="House")),
            make_log(meeting("o", "Finance", old_day)),
            make_log(meeting("w", "Finance", "2023-05-22", withdrawn=True)),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.write_log(payload)
                before = self.log.read_bytes()
                fetch = NoFetch()
                result, _ = self.run_sync(fetch)
                self.assertFalse(result["checked"])
                self.assertEqual(fetch.calls, 0)
                self.assertEqual(self.log.read_bytes(), before)

    def test_no_fetch_in_window_drops_leftover_failure_stamp(self):
        payload = make_log(meeting("h", "Finance", "2023-05-22", chamber="House"),
                           recordings_failing_since=STAMP, other={"kept": True})
        self.write_log(payload)
        fetch = NoFetch()
        result, _ = self.run_sync(fetch)
        self.assertFalse(result["checked"])
        self.assertEqual(fetch.calls, 0)
        log = read_json(self.log)
        self.assertNotIn("recordings_failing_since", log)
        self.assertEqual(log["other"], {"kept": True})

    def test_failure_keeps_videos_stamps_once_and_goes_stale(self):
        old_videos = [{"vid": "111", "part": 0, "audio_only": False}]
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22", videos=old_videos),
                                other="keep me"))

        def boom(url):
            self.assertEqual(url, ARCHIVE_URL)
            raise RuntimeError("archive down")

        first, err = self.run_sync(boom)
        self.assertEqual(first["failed"], 1)
        self.assertIn("archive down", err)
        log = read_json(self.log)
        self.assertEqual(log["meetings"]["a"]["videos"], old_videos)
        self.assertEqual(log["recordings_failing_since"], STAMP)
        self.assertEqual(log["other"], "keep me")

        later, _ = self.run_sync(boom, now=NOW + timedelta(hours=5))
        self.assertFalse(later["stale"])
        self.assertEqual(read_json(self.log)["recordings_failing_since"], STAMP)

        almost, _ = self.run_sync(boom, now=NOW + timedelta(hours=23))
        self.assertFalse(almost["stale"])
        stale, _ = self.run_sync(boom, now=NOW + timedelta(hours=24))
        self.assertTrue(stale["stale"])
        self.assertEqual(read_json(self.log)["recordings_failing_since"], STAMP)

    def test_parse_failure_is_failed_and_recovery_clears_stamp(self):
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22")))
        bad, _ = self.run_sync(lambda url: b"<html><body>no rows</body></html>")
        self.assertEqual(bad["failed"], 1)
        self.assertEqual(read_json(self.log)["recordings_failing_since"], STAMP)

        page = archive_page(archive_row("05/22/2023", "Senate Committee on Finance", "321"))
        good, _ = self.run_sync(lambda url: page, now=NOW + timedelta(hours=25))
        self.assertEqual(good["failed"], 0)
        self.assertTrue(good["checked"])
        self.assertFalse(good["stale"])
        log = read_json(self.log)
        self.assertNotIn("recordings_failing_since", log)
        self.assertEqual(log["meetings"]["a"]["videos"],
                         [{"vid": "321", "part": 0, "audio_only": False}])

    def test_empty_archive_is_not_a_failure_before_any_match(self):
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22"), recordings_failing_since=STAMP))
        result, _ = self.run_sync(lambda url: EMPTY_ARCHIVE, now=NOW + timedelta(hours=25))
        self.assertTrue(result["checked"])
        self.assertEqual(result["failed"], 0)
        self.assertFalse(result["stale"])
        self.assertNotIn("recordings_failing_since", read_json(self.log))

    def test_empty_archive_after_a_match_is_a_failure_and_keeps_links(self):
        videos = [{"vid": "9", "part": 0, "audio_only": False}]
        self.write_log(make_log(meeting("old", "Finance", "2023-03-01", videos=videos),
                                meeting("a", "Finance", "2023-05-22")))
        result, _ = self.run_sync(lambda url: EMPTY_ARCHIVE)
        self.assertEqual(result["failed"], 1)
        log = read_json(self.log)
        self.assertEqual(log["recordings_failing_since"], STAMP)
        self.assertEqual(log["meetings"]["old"]["videos"], videos)

    def test_second_notice_added_or_withdrawn_updates_shared(self):
        page = archive_page(archive_row("05/22/2023", "Senate Committee on Finance", "321"))
        own = [{"vid": "321", "part": 0, "audio_only": False}]
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22", videos=own),
                                meeting("b", "Finance", "2023-05-22")))
        self.run_sync(lambda url: page)
        log = read_json(self.log)
        for meeting_id in ("a", "b"):
            self.assertEqual(log["meetings"][meeting_id]["videos"], [{**own[0], "shared": True}])
        recent = recent_hearings(log["meetings"], [], {}, "2023-05-22")
        self.assertEqual([[video["vid"] for video in group["videos"]] for group in recent], [["321"]])

        log["meetings"]["b"]["withdrawn"] = True
        self.write_log(log)
        self.run_sync(lambda url: page)
        self.assertEqual(read_json(self.log)["meetings"]["a"]["videos"], own)

    def test_success_with_no_match_keeps_old_videos(self):
        old_videos = [{"vid": "111", "part": 0, "audio_only": False}]
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22", videos=old_videos)))
        page = archive_page(archive_row("05/22/2023", "Senate Committee on Education", "222"))
        result, _ = self.run_sync(lambda url: page)
        self.assertTrue(result["checked"])
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["unmatched"], ["2023-05-22 Senate Committee on Education"])
        self.assertEqual(read_json(self.log)["meetings"]["a"]["videos"], old_videos)

    def test_changed_vid_replaces_old_videos_and_window_filters(self):
        old_videos = [{"vid": "111", "part": 1, "audio_only": False}]
        self.write_log(make_log(
            meeting("a", "Finance", "2023-05-22", videos=old_videos),
            meeting("b", "Finance", "2023-05-01", videos=old_videos),
        ))
        page = archive_page(
            archive_row("05/22/2023", "Senate Committee on Finance", "222"),
            archive_row("05/01/2023", "Senate Committee on Finance", "333"),
            archive_row("05/22/2023", "Senate Committee on Finance", "444"),
        )
        result, _ = self.run_sync(lambda url: page)
        self.assertEqual(result["matched"], 2)
        log = read_json(self.log)
        self.assertEqual(log["meetings"]["a"]["videos"], [
            {"vid": "222", "part": 0, "audio_only": False},
            {"vid": "444", "part": 0, "audio_only": False},
        ])
        self.assertEqual(log["meetings"]["b"]["videos"], old_videos)

    def test_unreadable_log_raises_and_stays_identical(self):
        raw = b'{"not": "a hearing log"}'
        self.log.write_bytes(raw)
        fetch = NoFetch()
        with self.assertRaises(RuntimeError):
            sync_recordings(self.log, now=NOW, fetch=fetch)
        self.assertEqual(self.log.read_bytes(), raw)
        self.assertEqual(fetch.calls, 0)

    def test_hostile_title_never_reaches_log(self):
        self.write_log(make_log(meeting("a", "Finance", "2023-05-22")))
        page = archive_page(
            archive_row("05/22/2023", "Senate Committee on Finance<img src=x onerror=alert(1)>", "55"),
            archive_row("05/22/2023", "Senate Session <script>alert(2)</script>", "56"),
            archive_row("05/22/2023", "Senate Committee on Education", "57",
                        "<script>alert(3)</script>"),
        )
        result, _ = self.run_sync(lambda url: page)
        self.assertEqual(result["matched"], 1)
        text = self.log.read_text(encoding="utf-8")
        for hostile in ("onerror", "alert", "script", "image", "Senate Committee", "Senate Session"):
            self.assertNotIn(hostile, text)
        self.assertEqual(read_json(self.log)["meetings"]["a"]["videos"],
                         [{"vid": "55", "part": 0, "audio_only": False}])


if __name__ == "__main__":
    unittest.main()
