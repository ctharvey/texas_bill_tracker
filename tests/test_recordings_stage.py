"""Recording ids are carried into today.json and the hourly stage records Senate archive links first."""
import contextlib
from datetime import datetime, timezone
import ftplib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sync_ftp
from atlas.sync.recordings import sync_recordings
from atlas.sync.schedule import FEEDS, LOG_FORMAT, TODAY_FORMAT, sync_schedule

NOW = datetime(2027, 2, 2, 15, 0, tzinfo=timezone.utc)
PRIOR_STAMP = "2026-11-01T00:00:00Z"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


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


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def log_meeting(meeting_id, chamber, committee, day, videos=None, withdrawn=False):
    entry = {"id": meeting_id, "chamber": chamber, "committee": committee, "code": "410",
             "date": day, "time": "8:00 AM", "time_note": "", "room": "E1.030",
             "notice_url": "https://capitol.texas.gov/notice.htm",
             "first_seen": day, "withdrawn": withdrawn}
    if videos is not None:
        entry["videos"] = videos
    return entry


def write_log(path, *meetings, **extra):
    payload = {"format": LOG_FORMAT, "meetings": {meeting["id"]: meeting for meeting in meetings}}
    payload.update(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def run_sync(tmp, values, now=NOW, bills=None, histories=None, fetch=None, log_path=None):
    path = tmp / "today.json"
    log = log_path or (tmp / "logs" / "hearings.json")
    pauses = []
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        result = sync_schedule(bills or [], histories or {}, path, log, now=now,
                               fetch=fetch or make_fetch(values), pause=pauses.append)
    return result, path, log, pauses, stderr.getvalue()


class ScheduleTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)


class RecentHearingsTests(ScheduleTestCase):
    def test_relisted_meeting_keeps_videos_and_top_level_key_survives(self):
        meeting_id = "89R-C4102027020308301"
        old_videos = [{"vid": "321", "part": 0, "audio_only": False}]
        log = self.tmp / "logs" / "hearings.json"
        write_log(log, log_meeting(meeting_id, "Senate", "Finance", "2027-02-03", videos=old_videos),
                  recordings_failing_since="2027-02-01T00:00:00Z")
        values = {"meetings_senate": rss(meeting_xml(
            "Finance", "2/3/2027", "C4102027020308301", "Time: 9:00 AM, Location: E2.000"))}
        result, _, _, _, _ = run_sync(self.tmp, values, log_path=log)
        data = read_json(log)
        entry = data["meetings"][meeting_id]
        self.assertEqual(entry["videos"], old_videos)
        self.assertEqual(entry["time"], "9:00 AM")
        self.assertEqual(entry["room"], "E2.000")
        self.assertEqual(data["recordings_failing_since"], "2027-02-01T00:00:00Z")
        self.assertEqual(result["recent"], [])

    def test_meeting_gone_from_feed_still_in_recent_with_bills(self):
        log = self.tmp / "logs" / "hearings.json"
        videos = [{"vid": "555", "part": 0, "audio_only": False}]
        write_log(log, log_meeting("gone", "Senate", "Finance", "2027-01-31", videos=videos))
        bills = [{"id": "SB1", "committees": [{"chamber": "Senate", "name": "Finance"}]}]
        histories = {"SB1": {"events": [
            {"code": "S100", "date": "2027-01-31", "text": "Scheduled for public hearing"},
        ]}}
        result, path, _, _, _ = run_sync(self.tmp, {}, bills=bills, histories=histories, log_path=log)
        expected = [{
            "chamber": "Senate", "date": "2027-01-31", "committee": "Finance",
            "videos": videos, "bills": [{"id": "SB1", "kind": "hearing"}],
        }]
        self.assertEqual(result["recent"], expected)
        self.assertEqual(read_json(path)["recent"], expected)

    def test_recent_window_boundaries_and_filters(self):
        videos = [{"vid": "777", "part": 0, "audio_only": False}]
        log = self.tmp / "logs" / "hearings.json"
        write_log(log,
                  log_meeting("today", "Senate", "Today", "2027-02-02", videos=videos),
                  log_meeting("seven", "Senate", "Seven", "2027-01-26", videos=videos),
                  log_meeting("eight", "Senate", "Eight", "2027-01-25", videos=videos),
                  log_meeting("tomorrow", "Senate", "Tomorrow", "2027-02-03", videos=videos),
                  log_meeting("withdrawn", "Senate", "Withdrawn", "2027-02-01", videos=videos,
                              withdrawn=True),
                  log_meeting("house", "House", "House One", "2027-02-01", videos=videos),
                  log_meeting("novideo", "Senate", "No Video", "2027-02-01", videos=[]))
        result, path, _, _, _ = run_sync(self.tmp, {}, log_path=log)
        self.assertEqual([(row["date"], row["committee"]) for row in result["recent"]],
                         [("2027-02-02", "Today"), ("2027-01-26", "Seven")])
        self.assertEqual(read_json(path)["recent"], result["recent"])

    def test_same_day_groups_keep_their_own_bills(self):
        log = self.tmp / "logs" / "hearings.json"
        parent_videos = [{"vid": "100", "part": 0, "audio_only": False}]
        sub_videos = [{"vid": "101", "part": 0, "audio_only": False}]
        write_log(log,
                  log_meeting("parent", "Senate", "Finance", "2027-02-01", videos=parent_videos),
                  log_meeting("sub", "Senate", "Finance - S/C on Article III", "2027-02-01",
                              videos=sub_videos),
                  log_meeting("edu", "Senate", "Education", "2027-02-01", videos=[]))
        bills = [
            {"id": "SB1", "committees": [{"chamber": "Senate", "name": "Finance"}]},
            {"id": "SB2", "committees": [{"chamber": "Senate", "name": "Finance",
                                          "subcommittee": "S/C on Article III"}]},
            {"id": "SB3", "committees": [{"chamber": "Senate", "name": "Education"}]},
        ]
        histories = {bill["id"]: {"events": [
            {"code": "S100", "date": "2027-02-01", "text": "Scheduled for public hearing"},
        ]} for bill in bills}
        result, _, _, _, _ = run_sync(self.tmp, {}, bills=bills, histories=histories, log_path=log)
        rows = {row["committee"]: row for row in result["recent"]}
        self.assertEqual(set(rows), {"Finance", "Finance - S/C on Article III"})
        self.assertEqual(rows["Finance"]["videos"], parent_videos)
        self.assertEqual(rows["Finance"]["bills"], [{"id": "SB1", "kind": "hearing"}])
        self.assertEqual(rows["Finance - S/C on Article III"]["videos"], sub_videos)
        self.assertEqual(rows["Finance - S/C on Article III"]["bills"],
                         [{"id": "SB2", "kind": "hearing"}])
        all_bills = [bill["id"] for row in result["recent"] for bill in row["bills"]]
        self.assertEqual(all_bills, ["SB1", "SB2"])

    def test_hostile_and_invalid_vids_are_dropped(self):
        log = self.tmp / "logs" / "hearings.json"
        valid_long = {"vid": "123456789", "part": 0, "audio_only": False}
        valid_first = {"vid": "42", "part": 1, "audio_only": False}
        valid_short = {"vid": "7", "part": 0, "audio_only": True}
        videos = [
            "not a dict", None, 42,
            {"vid": 123}, {"vid": ""}, {"vid": "1234567890"}, {"vid": "12a"},
            {"vid": "\u0661\u0662\u0663"}, {"vid": "123\n"}, {"vid": "42\n"}, {"other": "x"},
            valid_long, valid_first, {"vid": "42", "part": 2, "audio_only": True}, valid_short,
        ]
        write_log(log, log_meeting("hostile", "Senate", "Finance", "2027-02-01", videos=videos))
        result, _, _, _, _ = run_sync(self.tmp, {}, log_path=log)
        self.assertEqual(result["recent"][0]["videos"], [valid_long, valid_first, valid_short])

    def test_corrupt_log_writes_today_with_empty_recent_then_raises(self):
        for contents in ("not json", json.dumps({"format": "wrong", "meetings": {}})):
            with self.subTest(contents=contents[:16]), tempfile.TemporaryDirectory() as directory:
                tmp = Path(directory)
                log = tmp / "logs" / "hearings.json"
                log.parent.mkdir()
                log.write_text(contents, encoding="utf-8")
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    with self.assertRaises(RuntimeError):
                        sync_schedule([], {}, tmp / "today.json", log, now=NOW,
                                      fetch=make_fetch({}), pause=lambda s: None)
                self.assertIn(str(log), stderr.getvalue())
                self.assertEqual(log.read_text(encoding="utf-8"), contents)
                data = read_json(tmp / "today.json")
                self.assertEqual(data["format"], TODAY_FORMAT)
                self.assertEqual(data["recent"], [])

    def test_end_to_end_fixture_meetings_gain_videos_in_recent(self):
        now_meetings = datetime(2023, 5, 18, 15, 0, tzinfo=timezone.utc)
        now_archive = datetime(2023, 5, 22, 15, 0, tzinfo=timezone.utc)
        log = self.tmp / "logs" / "90R.json"
        meetings_feed = (FIXTURES / "tlo-rss" / "meetings-senate-2023-05-18.xml").read_bytes()
        archive = (FIXTURES / "senate-archive" / "archive-2023-05.html").read_bytes()
        run_sync(self.tmp, {"meetings_senate": meetings_feed}, now=now_meetings, log_path=log)
        self.assertEqual(len(read_json(log)["meetings"]), 16)
        synced = sync_recordings(log, now=now_archive, fetch=lambda url: archive)
        self.assertTrue(synced["checked"])
        self.assertEqual(synced["matched"], 26)
        result, path, _, _, _ = run_sync(self.tmp, {}, now=now_archive, log_path=log)
        recent = result["recent"]
        self.assertEqual(len(recent), 16)
        self.assertEqual(read_json(path)["recent"], recent)
        self.assertEqual([row["date"] for row in recent[:1]], ["2023-05-22"])
        self.assertEqual({row["date"] for row in recent}, {"2023-05-18", "2023-05-19", "2023-05-22"})
        self.assertTrue(all(row["videos"] for row in recent))
        finance = next(row for row in recent if row["committee"] == "Finance")
        self.assertEqual([video["vid"] for video in finance["videos"]], ["18985", "18996"])
        sub = next(row for row in recent if row["committee"] == "Subcommittee on Higher Education")
        self.assertEqual(sub["videos"], [{"vid": "19389", "part": 0, "audio_only": True}])


def schedule_counts(**overrides):
    counts = {'hearings': [], 'meetings': [], 'calendars': [], 'placements': [],
              'failed': 0, 'stale_feeds': []}
    counts.update(overrides)
    return counts


def recording_counts(**overrides):
    counts = {'checked': True, 'matched': 0, 'unmatched': [], 'ambiguous': [],
              'failed': 0, 'stale': False}
    counts.update(overrides)
    return counts


class RecordingsStageTests(unittest.TestCase):
    def run_main(self, recordings=None, recordings_error=None, schedule_error=None, result=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        out = base / 'live' / 'bills.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        failures_path = base / 'failures'
        snapshot = {'generated_at': PRIOR_STAMP, 'bills': [{'id': 'HB1'}]}
        counts = schedule_counts() if result is None else result
        recordings_counts = recording_counts() if recordings is None else recordings
        events, statuses, printed = [], [], []

        def load(bills, histories, history_dir):
            pass

        def history(*a):
            return {}

        def run_recordings(log_path):
            events.append(('recordings', log_path))
            if recordings_error:
                raise recordings_error
            return recordings_counts

        def run_schedule(bills, histories, path, log_path):
            events.append(('schedule', path, log_path))
            if schedule_error:
                raise schedule_error
            return counts

        def write_status(path, snap, stats, failures):
            statuses.append(list(failures))

        def fake_print(*args, **kwargs):
            printed.append((' '.join(str(arg) for arg in args), kwargs.get('file')))

        argv = ['sync_ftp.py', '--out', str(out), '--failures-file', str(failures_path)]
        stats = {'listed': 20, 'transfer_errors': 0, 'incomplete': False}
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(ftplib, 'FTP'), \
                mock.patch.object(sync_ftp, 'synchronize', lambda *a: (snapshot, stats)), \
                mock.patch.object(sync_ftp, 'load_stored_histories', load), \
                mock.patch.object(sync_ftp, 'sync_history', history), \
                mock.patch.object(sync_ftp, 'sync_texts', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_documents', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_witnesses', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_recordings', run_recordings), \
                mock.patch.object(sync_ftp, 'sync_schedule', run_schedule), \
                mock.patch.object(sync_ftp, 'write_status', write_status), \
                mock.patch('builtins.print', fake_print):
            self.assertEqual(sync_ftp.main(), 0)
        self.assertEqual(json.loads(out.read_text(encoding='utf-8')), snapshot)
        return {'base': base, 'events': events, 'statuses': statuses, 'printed': printed,
                'failures': failures_path.read_text(encoding='utf-8'),
                'recordings_counts': recordings_counts, 'today_path': out.parent / 'today.json'}

    def test_recordings_run_before_schedule_and_get_the_log_path(self):
        r = self.run_main()
        log_path = r['today_path'].parent / 'hearings' / '90R.json'
        self.assertEqual(r['events'], [
            ('recordings', log_path),
            ('schedule', r['today_path'], log_path),
        ])
        self.assertEqual(r['failures'], '')
        self.assertIn(json.dumps({'recordings': r['recordings_counts']}, indent=2),
                      [text for text, _ in r['printed']])

    def test_recordings_error_is_reported_and_schedule_still_runs(self):
        r = self.run_main(recordings_error=RuntimeError('archive down'))
        self.assertEqual([event[0] for event in r['events']], ['recordings', 'schedule'])
        self.assertEqual(r['failures'].splitlines(), ['recordings: archive down'])
        self.assertEqual(r['statuses'], [['recordings: archive down']])
        self.assertIn(('recordings: archive down', sys.stderr), r['printed'])

    def test_stale_recordings_are_reported(self):
        r = self.run_main(recordings=recording_counts(stale=True))
        self.assertEqual(r['failures'].splitlines(),
                         ['recordings: the Senate archive has not answered for a day'])
        self.assertEqual([event[0] for event in r['events']], ['recordings', 'schedule'])

    def test_failures_and_unmatched_are_printed_but_not_stage_failures(self):
        counts = recording_counts(
            failed=1, stale=False,
            unmatched=['2023-05-18 Senate Committee on Finance'],
            ambiguous=['2023-05-19 Senate Committee on Local Government'])
        r = self.run_main(recordings=counts)
        self.assertEqual(r['failures'], '')
        self.assertEqual(r['statuses'], [[]])
        self.assertEqual([event[0] for event in r['events']], ['recordings', 'schedule'])
        self.assertIn(json.dumps({'recordings': counts}, indent=2),
                      [text for text, _ in r['printed']])


if __name__ == "__main__":
    unittest.main()
