"""The transcript publisher runs in the hourly job and marks published videos in today.json."""
import contextlib
import copy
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
from atlas.sync.schedule import FEEDS, LOG_FORMAT, recent_hearings, sync_schedule
from atlas.sync.transcripts import CAPTIONS_DIR, INDEX_FORMAT

NOW = datetime(2027, 2, 2, 15, 0, tzinfo=timezone.utc)
PRIOR_STAMP = "2026-11-01T00:00:00Z"


def rss(*items):
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>'
            + "".join(items) + "</channel></rss>").encode("utf-8")


def placeholder(kind):
    title = "No committee meetings scheduled." if kind == "meetings" else "No calendars are available."
    return rss(f"<item><title>{escape(title)}</title></item>")


def make_fetch():
    def fetch(url):
        name = next(name for name, feed_url in FEEDS.items() if feed_url == url)
        return placeholder("meetings" if name.startswith("meetings") else "calendars")

    return fetch


def video(vid, part=0, audio_only=False):
    return {"vid": vid, "part": part, "audio_only": audio_only}


def log_meeting(meeting_id, chamber, committee, day, videos=None, withdrawn=False):
    entry = {"id": meeting_id, "chamber": chamber, "committee": committee, "code": "410",
             "date": day, "time": "8:00 AM", "time_note": "", "room": "E1.030",
             "notice_url": "https://capitol.texas.gov/notice.htm",
             "first_seen": day, "withdrawn": withdrawn}
    if videos is not None:
        entry["videos"] = videos
    return entry


def write_log(path, *meetings):
    payload = {"format": LOG_FORMAT, "meetings": {meeting["id"]: meeting for meeting in meetings}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class RecentFlagTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def log_path(self, tmp):
        return tmp / "logs" / "hearings.json"

    def run_sync(self, tmp, transcripts=None):
        path = tmp / "today.json"
        extra = {} if transcripts is None else {"transcripts": transcripts}
        with contextlib.redirect_stderr(io.StringIO()):
            result = sync_schedule([], {}, path, self.log_path(tmp), now=NOW,
                                   fetch=make_fetch(), pause=lambda seconds: None, **extra)
        return result, path

    def test_only_listed_vids_get_the_flag(self):
        write_log(self.log_path(self.tmp), log_meeting(
            "m1", "Senate", "Finance", "2027-02-01", videos=[video("100"), video("200")]))
        result, path = self.run_sync(self.tmp, frozenset({"100"}))
        videos = result["recent"][0]["videos"]
        self.assertEqual(videos, [{"vid": "100", "part": 0, "audio_only": False, "transcript": True},
                                  video("200")])
        self.assertNotIn("transcript", videos[1])
        self.assertEqual(read_json(path)["recent"], result["recent"])

    def test_the_log_never_gains_the_flag(self):
        write_log(self.log_path(self.tmp), log_meeting(
            "m1", "Senate", "Finance", "2027-02-01", videos=[video("100")]))
        first, _ = self.run_sync(self.tmp, frozenset({"100"}))
        self.assertEqual(first["recent"][0]["videos"], [dict(video("100"), transcript=True)])
        self.assertNotIn("transcript", self.log_path(self.tmp).read_text(encoding="utf-8"))
        self.assertEqual(read_json(self.log_path(self.tmp))["meetings"]["m1"]["videos"],
                         [video("100")])
        second, _ = self.run_sync(self.tmp, frozenset({"100"}))
        self.assertEqual(second["recent"], first["recent"])

    def test_recent_hearings_does_not_mutate_the_log_dicts(self):
        entry = log_meeting("m1", "Senate", "Finance", "2027-02-01", videos=[video("100")])
        log = {"m1": entry}
        before = copy.deepcopy(log)
        rows = recent_hearings(log, [], {}, "2027-02-02", transcripts=frozenset({"100"}))
        self.assertEqual(rows[0]["videos"], [dict(video("100"), transcript=True)])
        self.assertEqual(log, before)
        self.assertEqual(recent_hearings(log, [], {}, "2027-02-02")[0]["videos"], [video("100")])

    def test_today_json_is_identical_with_and_without_the_empty_set(self):
        meeting = log_meeting("m1", "Senate", "Finance", "2027-02-01",
                              videos=[video("100"), video("200")])
        write_log(self.log_path(self.tmp), copy.deepcopy(meeting))
        plain, plain_path = self.run_sync(self.tmp)
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory)
            write_log(self.log_path(other), copy.deepcopy(meeting))
            empty, empty_path = self.run_sync(other, frozenset())
            self.assertEqual(empty["recent"], plain["recent"])
            self.assertEqual(empty_path.read_bytes(), plain_path.read_bytes())
            self.assertNotIn(b'"transcript"', plain_path.read_bytes())


def schedule_counts(**overrides):
    counts = {"hearings": [], "meetings": [], "calendars": [], "placements": [],
              "failed": 0, "stale_feeds": []}
    counts.update(overrides)
    return counts


def recording_counts(**overrides):
    counts = {"checked": True, "matched": 0, "unmatched": [], "ambiguous": [],
              "failed": 0, "stale": False}
    counts.update(overrides)
    return counts


def transcript_counts(**overrides):
    counts = {"public": True, "listed": 1, "published": 1, "unchanged": 0, "removed": 0,
              "invalid": 0, "vids": ["123"]}
    counts.update(overrides)
    return counts


class SyncStageTests(unittest.TestCase):
    def run_main(self, counts=None, error=None, captions=False, published=()):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        out = base / "live" / "bills.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        failures_path = base / "failures"
        captions_dir = base / "captions" if captions else None
        snapshot = {"generated_at": PRIOR_STAMP, "bills": [{"id": "HB1"}]}
        published_counts = transcript_counts() if counts is None else counts
        transcripts_dir = out.parent / "transcripts"
        if published:
            transcripts_dir.mkdir(parents=True, exist_ok=True)
            (transcripts_dir / "index.json").write_text(json.dumps({
                "format": INDEX_FORMAT,
                "transcripts": [{"vid": vid} for vid in published],
            }), encoding="utf-8")
        events, statuses, printed, passed = [], [], [], []

        def load(bills, histories, history_dir):
            pass

        def history(*args):
            return {}

        def run_recordings(log_path):
            events.append(("recordings", log_path))
            return recording_counts()

        def run_transcripts(log_path, captions_arg, out_dir):
            events.append(("transcripts", log_path, captions_arg, out_dir))
            if error:
                raise error
            return published_counts

        def run_schedule(bills, histories, path, log_path, transcripts=None):
            passed.append(transcripts)
            events.append(("schedule", path, log_path))
            return schedule_counts()

        def write_status(path, snap, stats, failures):
            statuses.append(list(failures))

        def fake_print(*args, **kwargs):
            printed.append((" ".join(str(arg) for arg in args), kwargs.get("file")))

        argv = ["sync_ftp.py", "--out", str(out), "--failures-file", str(failures_path)]
        if captions_dir is not None:
            argv += ["--captions-dir", str(captions_dir)]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(ftplib, "FTP"), \
                mock.patch.object(sync_ftp, "synchronize", lambda *a: (snapshot, {"listed": 20})), \
                mock.patch.object(sync_ftp, "load_stored_histories", load), \
                mock.patch.object(sync_ftp, "sync_history", history), \
                mock.patch.object(sync_ftp, "sync_texts", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_documents", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_witnesses", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_recordings", run_recordings), \
                mock.patch.object(sync_ftp, "publish_transcripts", run_transcripts), \
                mock.patch.object(sync_ftp, "sync_schedule", run_schedule), \
                mock.patch.object(sync_ftp, "write_status", write_status), \
                mock.patch("builtins.print", fake_print):
            self.assertEqual(sync_ftp.main(), 0)
        self.assertEqual(read_json(out), snapshot)
        return {"base": base, "captions": captions_dir, "events": events, "statuses": statuses,
                "printed": printed, "passed": passed,
                "failures": failures_path.read_text(encoding="utf-8")}

    def test_stage_runs_between_recordings_and_schedule_with_its_paths(self):
        r = self.run_main()
        live = r["base"] / "live"
        log_path = live / "hearings" / "90R.json"
        self.assertEqual(r["events"], [
            ("recordings", log_path),
            ("transcripts", log_path, CAPTIONS_DIR, live / "transcripts"),
            ("schedule", live / "today.json", log_path),
        ])
        self.assertEqual(r["failures"], "")
        self.assertEqual(r["statuses"], [[]])

    def test_captions_dir_option_is_passed_on(self):
        r = self.run_main(captions=True)
        self.assertEqual(r["events"][1],
                         ("transcripts", r["base"] / "live" / "hearings" / "90R.json",
                          r["captions"], r["base"] / "live" / "transcripts"))

    def test_counts_are_printed_without_the_vids(self):
        counts = transcript_counts(listed=2, published=1, unchanged=1, vids=["123", "456"])
        r = self.run_main(counts=counts)
        expected = {"public": True, "listed": 2, "published": 1, "unchanged": 1,
                    "removed": 0, "invalid": 0}
        self.assertIn(json.dumps({"transcripts": expected}, indent=2),
                      [text for text, _ in r["printed"]])
        self.assertNotIn("vids", "\n".join(text for text, _ in r["printed"]))
        self.assertEqual(r["failures"], "")

    def test_published_vids_are_passed_to_the_schedule(self):
        r = self.run_main(counts=transcript_counts(vids=["123", "456"]))
        self.assertEqual(r["passed"], [{"123", "456"}])

    def test_invalid_transcripts_add_a_failure_line_and_keep_the_vids(self):
        r = self.run_main(counts=transcript_counts(invalid=2))
        self.assertEqual(r["failures"].splitlines(), ["transcripts: 2 invalid"])
        self.assertEqual(r["statuses"], [["transcripts: 2 invalid"]])
        self.assertEqual(r["passed"], [{"123"}])
        self.assertEqual([event[0] for event in r["events"]],
                         ["recordings", "transcripts", "schedule"])

    def test_exception_is_reported_and_the_published_index_marks_videos(self):
        r = self.run_main(error=RuntimeError("hearing log unreadable"),
                          published=("123", "456"))
        self.assertEqual(r["failures"].splitlines(), ["transcripts: hearing log unreadable"])
        self.assertIn(("transcripts: hearing log unreadable", sys.stderr), r["printed"])
        self.assertEqual([event[0] for event in r["events"]],
                         ["recordings", "transcripts", "schedule"])
        self.assertEqual(r["passed"], [{"123", "456"}])
        self.assertFalse(any(text.startswith("{\n  \"transcripts\"") for text, _ in r["printed"]))

    def test_exception_without_a_published_index_passes_nothing(self):
        r = self.run_main(error=RuntimeError("captions folder unreadable"))
        self.assertEqual(r["failures"].splitlines(), ["transcripts: captions folder unreadable"])
        self.assertEqual([event[0] for event in r["events"]],
                         ["recordings", "transcripts", "schedule"])
        self.assertFalse(r["passed"][0])


if __name__ == "__main__":
    unittest.main()
