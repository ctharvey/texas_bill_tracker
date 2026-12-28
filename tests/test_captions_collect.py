import hashlib
import http.client
import io
import json
import sys
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync import captions  # noqa: E402
from atlas.sync.schedule import LOG_FORMAT  # noqa: E402

CAPTIONS = Path(__file__).resolve().parent / "fixtures" / "senate-captions"
VID = "22859"
BASE = "https://dattbya41tgue.cloudfront.net"
MASTER = BASE + "/22859/45132/index.m3u8"
PLAYLIST_URL = BASE + "/22859/45132/index_4_0.m3u8"
NAMES = [f"index_4_0_{number}.vtt" for number in range(352, 361)]
T0 = datetime(2026, 10, 10, 12, 0, 0, tzinfo=timezone.utc)


def iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def player_url(vid):
    return f"https://senate.texas.gov/videoplayer.php?vid={vid}&lang=en"


def stamp(ms):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def vtt(*cues):
    body = "".join(f"{stamp(start)} --> {stamp(end)}\n{text}\n\n"
                   for start, end, text in cues)
    return ("WEBVTT\n\n" + body).encode("utf-8")


def make_captions(prefix, names, duration=6006):
    files = {}
    for index, name in enumerate(names):
        start = index * duration + 500
        files[name] = vtt((start, start + 1000, f"{prefix} {index}"))
    return files


def playlist_bytes(names, ended=True):
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:6"]
    for name in names:
        lines.extend(["#EXTINF:6.006,", name])
    if ended:
        lines.append("#EXT-X-ENDLIST")
    return ("\n".join(lines) + "\n").encode("utf-8")


def master_with(subtitle="index_4_0.m3u8"):
    if subtitle is None:
        return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex_1.m3u8\n"
    return (b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",'
            b'LANGUAGE="en",URI="' + subtitle.encode("utf-8") + b'"\n')


def player_page(master, live="0"):
    return (f'<!DOCTYPE html><html><body><video id="my-video" '
            f'data-src="{master}" data-live="{live}"></video></body></html>').encode("utf-8")


def source_for(master, playlist_url, playlist_raw):
    text = f"{master}\n{playlist_url}\n".encode("utf-8")
    return hashlib.sha256(text + playlist_raw).hexdigest()[:16]


def fixture_responses():
    responses = {
        player_url(VID): (CAPTIONS / "player-22859.html").read_bytes(),
        MASTER: (CAPTIONS / "index.m3u8").read_bytes(),
        PLAYLIST_URL: (CAPTIONS / "index_4_0.m3u8").read_bytes(),
    }
    prefix = BASE + f"/{VID}/45132/"
    for name in NAMES:
        responses[prefix + name] = (CAPTIONS / name).read_bytes()
    return responses


def responses_for(vid, version="45132", names=None, playlist_name="index_4_0.m3u8",
                  master=None, playlist=None, captions_map=None, live="0",
                  playlist_ended=True):
    names = list(NAMES if names is None else names)
    prefix = f"{BASE}/{vid}/{version}/" if version else f"{BASE}/{vid}/"
    master_url = prefix + "index.m3u8"
    playlist_url = prefix + playlist_name
    if master is None:
        master = master_with(playlist_name)
    if playlist is None:
        playlist = playlist_bytes(names, ended=playlist_ended)
    if captions_map is None:
        captions_map = make_captions("line", names)
    player = player_page(master_url, live=live)
    responses = {
        player_url(vid): player,
        master_url: master,
        playlist_url: playlist,
    }
    for name, data in captions_map.items():
        responses[prefix + name] = data
    return responses, master_url, playlist_url, prefix


def live_responses(vid):
    master_url = f"{BASE}/{vid}/45132/index.m3u8"
    return {player_url(vid): player_page(master_url, live="1")}


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_log(path, meetings):
    write_json(path, {"format": LOG_FORMAT, "meetings": meetings})


def meeting(day, vids, chamber="Senate", withdrawn=False):
    return {"chamber": chamber, "date": day, "withdrawn": withdrawn,
            "videos": [{"vid": vid} for vid in vids]}


def write_state(out, vid, state):
    write_json(Path(out) / vid / "state.json", state)


def write_transcript(out, vid, source, collected_at, master=MASTER):
    rec_dir = Path(out) / vid
    rec_dir.mkdir(parents=True, exist_ok=True)
    originals = f"captions-{source}.tar.gz"
    (rec_dir / originals).write_bytes(b"tar-bytes")
    payload = {
        "format": "texas-bill-captions-v1",
        "vid": vid,
        "source": source,
        "master": master,
        "originals": originals,
        "collected_at": iso(collected_at),
        "files": 0,
        "duration_ms": 0,
        "timing": "exact",
        "offset_ms": None,
        "cues": [],
    }
    write_json(rec_dir / "transcript.json", payload)
    return originals


class FakeTime:
    def __init__(self, advance_sleep=True, start=0.0):
        self.value = float(start)
        self.advance_sleep = advance_sleep
        self.sleeps = []

    def clock(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if self.advance_sleep:
            self.value += seconds


def fixed_time():
    return FakeTime(advance_sleep=False)


class FakeOrigin:
    def __init__(self, responses, time=None):
        self.responses = dict(responses)
        self.calls = []
        self.start_times = []
        self.time = time
        self._counts = {}

    def fetch(self, url, limit):
        if self.time is not None:
            self.start_times.append(self.time.clock())
        self.calls.append(url)
        index = self._counts.get(url, 0)
        self._counts[url] = index + 1
        spec = self.responses.get(url)
        if isinstance(spec, list):
            choice = spec[min(index, len(spec) - 1)] if spec else None
        else:
            choice = spec
        if callable(choice) and not isinstance(choice, (bytes, bytearray)):
            choice = choice(url, index, limit)
        if choice is None:
            raise KeyError(f"no fake response for {url}")
        if isinstance(choice, BaseException):
            raise choice
        if not isinstance(choice, bytes):
            choice = bytes(choice)
        if len(choice) > limit:
            raise ValueError(f"fake body over {limit} at {url}")
        return choice

    def caption_calls(self):
        return [url for url in self.calls if url.endswith(".vtt")]

    def hits(self, url):
        return sum(1 for called in self.calls if called == url)


def run_collect(origin, out, log_path, now=None, fake_time=None,
                budget=3000, vids=None):
    time = fake_time if fake_time is not None else fixed_time()
    report = captions.collect(
        log_path,
        out,
        now=now or T0,
        fetch=origin.fetch,
        sleep=time.sleep,
        clock=time.clock,
        budget_seconds=budget,
        vids=vids,
    )
    return report, time


def http_error(url, code):
    return urllib.error.HTTPError(url, code, f"HTTP {code}", {}, None)


ABSENT_BODY = (b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code>'
               b'<Message>Access Denied</Message></Error>')


def absent_error(url):
    """The caption host's real reply for a file that does not exist."""
    return urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(ABSENT_BODY))


class CollectTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"
        self.log = self.tmp / "log.json"

    def test_real_fixture_end_to_end(self):
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(report["partial"], [])
        self.assertEqual(report["failed"], [])
        self.assertEqual(report["blocked"], None)
        self.assertEqual(report["stopped"], None)
        self.assertEqual(report["requests"], 12)

        rec_dir = self.out / VID
        transcript = read_json(rec_dir / "transcript.json")
        playlist_raw = (CAPTIONS / "index_4_0.m3u8").read_bytes()
        expected_source = source_for(MASTER, PLAYLIST_URL, playlist_raw)
        self.assertEqual(transcript["format"], "texas-bill-captions-v1")
        self.assertEqual(transcript["vid"], VID)
        self.assertEqual(transcript["source"], expected_source)
        self.assertEqual(transcript["master"], MASTER)
        self.assertEqual(transcript["originals"], f"captions-{expected_source}.tar.gz")
        self.assertEqual(transcript["files"], 9)
        self.assertEqual(transcript["duration_ms"], 9 * 6006)
        self.assertEqual(transcript["timing"], "exact")
        self.assertEqual(transcript["offset_ms"], 2188484)
        self.assertEqual(transcript["cues"][0]["t"], 5449)
        self.assertIn("Will turn her mic on", transcript["cues"][0]["text"])

        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["failures"], 0)
        self.assertEqual(state["have"], 9)
        self.assertEqual(state["files"], 9)
        self.assertEqual(state["first_checked"], iso(T0))
        self.assertEqual(state["checked_at"], iso(T0))
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=24)))
        self.assertFalse(list(rec_dir.glob("parts-*")))

        archive = rec_dir / transcript["originals"]
        data = archive.read_bytes()
        self.assertEqual(data[4:8], b"\x00\x00\x00\x00")
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            self.assertEqual([m.name for m in members],
                             NAMES + ["index_4_0.m3u8"])
            for member in members:
                self.assertEqual(member.mtime, 0)
            for member in members[:9]:
                raw = tar.extractfile(member).read()
                self.assertEqual(raw, (CAPTIONS / member.name).read_bytes())
            self.assertEqual(tar.extractfile(members[-1]).read(), playlist_raw)

    def test_budget_stops_half_way_and_resumes_without_refetching_parts(self):
        time = FakeTime()
        origin = FakeOrigin(fixture_responses())
        report, time = run_collect(origin, self.out, self.log, now=T0,
                                   fake_time=time, budget=5.5, vids=[VID])
        self.assertEqual(report["partial"], [VID])
        self.assertEqual(report["complete"], [])
        self.assertEqual(report["requests"], 5)
        self.assertEqual(origin.caption_calls(),
                         [BASE + f"/{VID}/45132/" + NAMES[0],
                          BASE + f"/{VID}/45132/" + NAMES[1]])
        rec_dir = self.out / VID
        self.assertFalse((rec_dir / "transcript.json").exists())
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "partial")
        self.assertEqual(state["have"], 2)
        self.assertEqual(state["files"], 9)
        self.assertEqual(state["next_check"], iso(T0 + timedelta(seconds=6)))
        parts = sorted(path.name for path in rec_dir.glob("parts-*/*.vtt"))
        self.assertEqual(parts, NAMES[:2])

        later = T0 + timedelta(seconds=10)
        origin2 = FakeOrigin(fixture_responses())
        report2, _ = run_collect(origin2, self.out, self.log, now=later, vids=[VID])
        self.assertEqual(report2["complete"], [VID])
        self.assertEqual(origin2.caption_calls(),
                         [BASE + f"/{VID}/45132/" + name for name in NAMES[2:]])
        transcript = read_json(rec_dir / "transcript.json")
        self.assertEqual(transcript["files"], 9)

    def test_budget_runs_out_twice_then_finishes(self):
        origin1 = FakeOrigin(fixture_responses())
        report1, _ = run_collect(origin1, self.out, self.log, now=T0,
                                 fake_time=FakeTime(), budget=4.5, vids=[VID])
        self.assertEqual(report1["partial"], [VID])
        self.assertEqual(origin1.caption_calls(),
                         [BASE + f"/{VID}/45132/" + NAMES[0]])

        origin2 = FakeOrigin(fixture_responses())
        report2, _ = run_collect(origin2, self.out, self.log,
                                 now=T0 + timedelta(seconds=10),
                                 fake_time=FakeTime(), budget=6.5, vids=[VID])
        self.assertEqual(report2["partial"], [VID])
        self.assertEqual(origin2.caption_calls(),
                         [BASE + f"/{VID}/45132/" + name for name in NAMES[1:4]])
        state2 = read_json(self.out / VID / "state.json")
        self.assertEqual(state2["status"], "partial")
        self.assertEqual(state2["have"], 4)

        origin3 = FakeOrigin(fixture_responses())
        report3, _ = run_collect(origin3, self.out, self.log,
                                 now=T0 + timedelta(seconds=30), vids=[VID])
        self.assertEqual(report3["complete"], [VID])
        self.assertEqual(origin3.caption_calls(),
                         [BASE + f"/{VID}/45132/" + name for name in NAMES[4:]])
        all_names = [url.rsplit("/", 1)[-1] for origin in (origin1, origin2, origin3)
                     for url in origin.caption_calls()]
        self.assertEqual(all_names, NAMES)

    def test_missing_caption_file_stays_incomplete_then_completes(self):
        responses = fixture_responses()
        missing_url = BASE + f"/{VID}/45132/" + NAMES[2]
        responses[missing_url] = http_error(missing_url, 403)
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["missing"], [VID])
        self.assertEqual(report["complete"], [])
        rec_dir = self.out / VID
        self.assertFalse((rec_dir / "transcript.json").exists())
        self.assertFalse(list(rec_dir.glob("captions-*.tar.gz")))
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "missing_file")
        self.assertEqual(state["failures"], 1)
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=24)))
        self.assertEqual(origin.hits(PLAYLIST_URL), 2)
        self.assertEqual(origin.hits(missing_url), 1)

        origin2 = FakeOrigin(fixture_responses())
        report2, _ = run_collect(origin2, self.out, self.log,
                                 now=T0 + timedelta(hours=25))
        self.assertEqual(report2["complete"], [VID])
        self.assertTrue((rec_dir / "transcript.json").exists())
        state2 = read_json(rec_dir / "state.json")
        self.assertEqual(state2["status"], "complete")
        self.assertEqual(state2["failures"], 0)
        self.assertEqual(state2["first_checked"], iso(T0))

    def test_corrupt_part_on_disk_is_fetched_again(self):
        playlist_raw = (CAPTIONS / "index_4_0.m3u8").read_bytes()
        source = source_for(MASTER, PLAYLIST_URL, playlist_raw)
        parts = self.out / VID / f"parts-{source}"
        parts.mkdir(parents=True)
        for name in NAMES:
            data = (CAPTIONS / name).read_bytes()
            if name == NAMES[3]:
                data = b"not a caption file\n"
            (parts / name).write_bytes(data)
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(origin.caption_calls(), [BASE + f"/{VID}/45132/" + NAMES[3]])
        self.assertEqual(report["requests"], 4)
        transcript = read_json(self.out / VID / "transcript.json")
        self.assertEqual(transcript["files"], 9)

    def test_two_vids_with_same_file_names_stay_separate(self):
        responses1, master1, _, _ = responses_for(
            "1001", captions_map=make_captions("vid1001", NAMES))
        responses2, master2, _, _ = responses_for(
            "1002", captions_map=make_captions("vid1002", NAMES))
        responses1.update(responses2)
        origin = FakeOrigin(responses1)
        report, _ = run_collect(origin, self.out, self.log, vids=["1001", "1002"])
        self.assertEqual(report["complete"], ["1001", "1002"])
        one = read_json(self.out / "1001" / "transcript.json")
        two = read_json(self.out / "1002" / "transcript.json")
        self.assertNotEqual(one["source"], two["source"])
        self.assertEqual(one["master"], master1)
        self.assertEqual(two["master"], master2)
        self.assertIn("1001", one["cues"][0]["text"])
        self.assertIn("1002", two["cues"][0]["text"])
        self.assertTrue((self.out / "1001" / one["originals"]).is_file())
        self.assertTrue((self.out / "1002" / two["originals"]).is_file())

    def test_shared_vid_in_two_meetings_collected_once(self):
        write_log(self.log, {
            "m1": meeting("2026-10-07", [VID]),
            "m2": meeting("2026-10-07", [VID]),
        })
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(origin.hits(player_url(VID)), 1)
        self.assertEqual(len(origin.caption_calls()), 9)

    def test_replaced_recording_keeps_old_transcript_until_new_finishes(self):
        old_responses, old_master, old_playlist_url, old_prefix = responses_for(
            VID, version="45132", captions_map=make_captions("old", NAMES))
        old_origin = FakeOrigin(old_responses)
        report, _ = run_collect(old_origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        old_transcript = read_json(rec_dir / "transcript.json")
        old_source = old_transcript["source"]
        old_originals = old_transcript["originals"]
        old_bytes = (rec_dir / "transcript.json").read_bytes()
        self.assertIn("old", old_transcript["cues"][0]["text"])
        self.assertTrue((rec_dir / old_originals).is_file())

        old_parts = rec_dir / f"parts-{old_source}"
        old_parts.mkdir(parents=True, exist_ok=True)
        for name, data in make_captions("stale", NAMES).items():
            (old_parts / name).write_bytes(data)

        new_responses, new_master, new_playlist_url, new_prefix = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        first_new = new_prefix + NAMES[0]
        new_responses[first_new] = http_error(first_new, 403)
        new_missing_origin = FakeOrigin(new_responses)
        report_missing, _ = run_collect(new_missing_origin, self.out, self.log,
                                        now=T0, vids=[VID])
        self.assertEqual(report_missing["missing"], [VID])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), old_bytes)
        self.assertTrue((rec_dir / old_originals).is_file())
        self.assertFalse(old_parts.exists())

        old_parts.mkdir(parents=True, exist_ok=True)
        for name, data in make_captions("stale", NAMES).items():
            (old_parts / name).write_bytes(data)
        healthy_new, _, _, _ = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        new_origin = FakeOrigin(healthy_new)
        original_fetch = new_origin.fetch

        def guarded_fetch(url, limit):
            if url.startswith(new_prefix):
                if (rec_dir / "transcript.json").read_bytes() != old_bytes:
                    raise AssertionError("old transcript changed before new one finished")
                if not (rec_dir / old_originals).is_file():
                    raise AssertionError("old archive disappeared too early")
            return original_fetch(url, limit)

        new_origin.fetch = guarded_fetch
        report_new, _ = run_collect(new_origin, self.out, self.log,
                                    now=T0, vids=[VID])
        self.assertEqual(report_new["complete"], [VID])
        self.assertEqual(len(new_origin.caption_calls()), 9)
        self.assertTrue(all(url.startswith(new_prefix)
                            for url in new_origin.caption_calls()))
        new_transcript = read_json(rec_dir / "transcript.json")
        self.assertNotEqual(new_transcript["source"], old_source)
        self.assertIn("new", new_transcript["cues"][0]["text"])
        self.assertFalse((rec_dir / old_originals).exists())
        self.assertTrue((rec_dir / new_transcript["originals"]).is_file())
        self.assertFalse(old_parts.exists())
        self.assertFalse(list(rec_dir.glob("parts-*")))

    def test_recheck_failure_keeps_old_transcript(self):
        origin = FakeOrigin(fixture_responses())
        run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        rec_dir = self.out / VID
        old_bytes = (rec_dir / "transcript.json").read_bytes()
        transcript = read_json(rec_dir / "transcript.json")
        old_tar = rec_dir / transcript["originals"]
        failing = fixture_responses()
        failing[player_url(VID)] = http_error(player_url(VID), 500)
        report, _ = run_collect(FakeOrigin(failing), self.out, self.log,
                                now=T0, vids=[VID])
        self.assertEqual(report["failed"], [VID])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), old_bytes)
        self.assertTrue(old_tar.is_file())
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["failures"], 1)
        self.assertIn("recheck", state["note"])
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=6)))

    def test_recheck_no_captions_keeps_old_transcript(self):
        origin = FakeOrigin(fixture_responses())
        run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        rec_dir = self.out / VID
        old_bytes = (rec_dir / "transcript.json").read_bytes()
        no_caps = fixture_responses()
        no_caps[MASTER] = master_with(None)
        report, _ = run_collect(FakeOrigin(no_caps), self.out, self.log,
                                now=T0, vids=[VID])
        self.assertEqual(report["no_captions"], [VID])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), old_bytes)
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["failures"], 0)
        self.assertIn("recheck", state["note"])
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=24)))

    def test_crash_between_tar_and_transcript_heals(self):
        origin = FakeOrigin(fixture_responses())
        original = captions._write_transcript

        def boom(*args, **kwargs):
            raise RuntimeError("crash")

        captions._write_transcript = boom
        try:
            with self.assertRaises(RuntimeError):
                run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._write_transcript = original
        rec_dir = self.out / VID
        self.assertTrue(list(rec_dir.glob("captions-*.tar.gz")))
        self.assertFalse((rec_dir / "transcript.json").exists())
        self.assertTrue(list(rec_dir.glob("parts-*/*.vtt")))

        origin.calls.clear()
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(origin.caption_calls(), [])
        self.assertTrue((rec_dir / "transcript.json").exists())

    def test_crash_between_transcript_and_state_heals(self):
        origin = FakeOrigin(fixture_responses())
        original = captions._write_state

        def boom(*args, **kwargs):
            raise RuntimeError("crash")

        captions._write_state = boom
        try:
            with self.assertRaises(RuntimeError):
                run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._write_state = original
        rec_dir = self.out / VID
        self.assertTrue((rec_dir / "transcript.json").exists())
        self.assertFalse((rec_dir / "state.json").exists())
        transcript_bytes = (rec_dir / "transcript.json").read_bytes()
        self.assertTrue(list(rec_dir.glob("parts-*/*.vtt")))

        origin.calls.clear()
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["complete"], [])
        self.assertEqual(origin.caption_calls(), [])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), transcript_bytes)
        self.assertEqual(read_json(rec_dir / "state.json")["status"], "complete")
        self.assertFalse(list(rec_dir.glob("parts-*")))

    def test_crash_between_state_and_deletion_heals(self):
        origin = FakeOrigin(fixture_responses())
        original = captions._cleanup_finished

        def boom(*args, **kwargs):
            raise RuntimeError("crash")

        captions._cleanup_finished = boom
        try:
            with self.assertRaises(RuntimeError):
                run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._cleanup_finished = original
        rec_dir = self.out / VID
        self.assertTrue((rec_dir / "transcript.json").exists())
        self.assertTrue(list(rec_dir.glob("parts-*/*.vtt")))
        transcript_bytes = (rec_dir / "transcript.json").read_bytes()

        origin.calls.clear()
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["complete"], [])
        self.assertEqual(origin.caption_calls(), [])
        self.assertEqual(origin.calls, [])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), transcript_bytes)
        self.assertFalse(list(rec_dir.glob("parts-*")))

    def test_no_captions_result(self):
        responses = fixture_responses()
        responses[MASTER] = master_with(None)
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["no_captions"], [VID])
        self.assertEqual(report["requests"], 2)
        self.assertEqual(origin.hits(PLAYLIST_URL), 0)
        rec_dir = self.out / VID
        self.assertFalse((rec_dir / "transcript.json").exists())
        self.assertFalse(list(rec_dir.glob("parts-*")))
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "no_captions")
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=24)))

    def test_live_recording_stops_after_player(self):
        responses = fixture_responses()
        responses[player_url(VID)] = player_page(MASTER, live="1")
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["unfinished"], [VID])
        self.assertEqual(report["requests"], 1)
        self.assertEqual(origin.calls, [player_url(VID)])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["status"], "unfinished")
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=3)))

    def test_playlist_without_endlist_downloads_no_parts(self):
        responses = fixture_responses()
        responses[PLAYLIST_URL] = playlist_bytes(NAMES, ended=False)
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report["unfinished"], [VID])
        self.assertEqual(report["requests"], 3)
        self.assertEqual(origin.caption_calls(), [])
        rec_dir = self.out / VID
        self.assertFalse((rec_dir / "transcript.json").exists())
        self.assertFalse(list(rec_dir.glob("parts-*")))
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "unfinished")
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=3)))

    def test_429_blocks_on_each_request_kind(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        cases = [
            ("player", player_url(VID), 1),
            ("master", MASTER, 2),
            ("playlist", PLAYLIST_URL, 3),
            ("caption", caption_url, 4),
        ]
        for label, url, expected in cases:
            with self.subTest(kind=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    responses = fixture_responses()
                    responses[url] = http_error(url, 429)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            vids=[VID])
                    self.assertTrue(report["blocked"])
                    self.assertEqual(report["requests"], expected)
                    run_state = read_json(out / "run.json")
                    self.assertEqual(run_state["blocked_until"],
                                     iso(T0 + timedelta(hours=24)))
                    self.assertTrue(run_state["blocked_reason"])

    def test_403_blocks_on_player_master_and_playlist(self):
        cases = [
            ("player", player_url(VID), 1),
            ("master", MASTER, 2),
            ("playlist", PLAYLIST_URL, 3),
        ]
        for label, url, expected in cases:
            with self.subTest(kind=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    responses = fixture_responses()
                    responses[url] = http_error(url, 403)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            vids=[VID])
                    self.assertTrue(report["blocked"])
                    self.assertEqual(report["requests"], expected)
                    self.assertTrue((out / "run.json").is_file())

    def test_absent_master_or_playlist_fails_only_that_recording(self):
        for label, index in (("master", 1), ("playlist", 2)):
            with self.subTest(kind=label), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out"
                bad = responses_for("30001")
                responses = {**bad[0], **responses_for("30002")[0]}
                responses[bad[index]] = absent_error(bad[index])
                origin = FakeOrigin(responses)
                report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                        vids=["30001", "30002"])
                self.assertIsNone(report["blocked"])
                self.assertEqual(report["complete"], ["30002"])
                self.assertFalse((out / "run.json").exists())
                state = read_json(out / "30001" / "state.json")
                self.assertEqual(state["status"], "failed")
                self.assertIn("not there yet", state["note"])
                self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=6)))

    def test_absent_playlist_on_rerequest_is_not_a_block(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        responses = fixture_responses()
        responses[PLAYLIST_URL] = [responses[PLAYLIST_URL], absent_error(PLAYLIST_URL)]
        responses[caption_url] = absent_error(caption_url)
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, vids=[VID])
        self.assertIsNone(report["blocked"])
        self.assertFalse((self.out / "run.json").exists())
        self.assertEqual(read_json(self.out / VID / "state.json")["status"], "failed")

    def test_absent_body_on_player_page_still_blocks(self):
        responses = fixture_responses()
        responses[player_url(VID)] = absent_error(player_url(VID))
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, vids=[VID])
        self.assertTrue(report["blocked"])
        self.assertTrue((self.out / "run.json").is_file())

    def test_other_403_body_or_429_from_caption_host_still_blocks(self):
        errors = {
            "waf": urllib.error.HTTPError(MASTER, 403, "Forbidden", {},
                                          io.BytesIO(b"<H1>403 ERROR</H1>Request blocked.")),
            "429": urllib.error.HTTPError(MASTER, 429, "Slow", {}, io.BytesIO(ABSENT_BODY)),
        }
        for label, error in errors.items():
            with self.subTest(kind=label), tempfile.TemporaryDirectory() as tmp:
                responses = fixture_responses()
                responses[MASTER] = error
                report, _ = run_collect(FakeOrigin(responses), Path(tmp) / "out",
                                        Path(tmp) / "log.json", vids=[VID])
                self.assertTrue(report["blocked"])

    def test_three_absent_masters_in_a_row_stop_the_run(self):
        vids = ["30001", "30002", "30003", "30004"]
        responses = {}
        for vid in vids:
            more, master_url, _, _ = responses_for(vid)
            responses.update(more)
            responses[master_url] = absent_error(master_url)
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, vids=vids)
        self.assertEqual(report["stopped"], "failures")
        self.assertIsNone(report["blocked"])
        self.assertFalse((self.out / "30004").exists())

    def test_403_on_caption_file_with_healthy_vs_blocked_playlist(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            responses = fixture_responses()
            responses[caption_url] = http_error(caption_url, 403)
            origin = FakeOrigin(responses)
            report, _ = run_collect(origin, out, Path(tmp) / "log.json", vids=[VID])
            self.assertEqual(report["missing"], [VID])
            self.assertIsNone(report["blocked"])
            self.assertEqual(report["requests"], 5)
            self.assertEqual(origin.hits(PLAYLIST_URL), 2)
            self.assertFalse((out / "run.json").exists())
            state = read_json(out / VID / "state.json")
            self.assertEqual(state["status"], "missing_file")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            responses = fixture_responses()
            playlist_raw = responses[PLAYLIST_URL]
            responses[PLAYLIST_URL] = [playlist_raw, http_error(PLAYLIST_URL, 403)]
            responses[caption_url] = http_error(caption_url, 403)
            origin = FakeOrigin(responses)
            report, _ = run_collect(origin, out, Path(tmp) / "log.json", vids=[VID])
            self.assertTrue(report["blocked"])
            self.assertEqual(report["missing"], [])
            self.assertEqual(report["requests"], 5)
            self.assertEqual(origin.hits(PLAYLIST_URL), 2)
            self.assertTrue((out / "run.json").is_file())
            self.assertFalse((out / VID / "state.json").exists())

    def test_block_survives_new_process_and_ends_after_24h(self):
        responses = fixture_responses()
        responses[player_url(VID)] = http_error(player_url(VID), 429)
        report1, _ = run_collect(FakeOrigin(responses), self.out, self.log,
                                 now=T0, vids=[VID])
        self.assertTrue(report1["blocked"])

        healthy = FakeOrigin(fixture_responses())
        report2, _ = run_collect(healthy, self.out, self.log,
                                 now=T0 + timedelta(hours=23), vids=[VID])
        self.assertEqual(report2["skipped_until"], iso(T0 + timedelta(hours=24)))
        self.assertIsNone(report2["blocked"])
        self.assertEqual(report2["requests"], 0)
        self.assertEqual(healthy.calls, [])

        report3, _ = run_collect(healthy, self.out, self.log,
                                 now=T0 + timedelta(hours=24), vids=[VID])
        self.assertEqual(report3["complete"], [VID])
        self.assertEqual(report3["requests"], 12)

    def test_block_late_in_run_lasts_24h_from_that_moment(self):
        responses = fixture_responses()
        second = "22860"
        responses.update(live_responses(second))
        responses[player_url(second)] = http_error(player_url(second), 429)
        time = FakeTime()
        origin = FakeOrigin(responses, time=time)
        report, time = run_collect(origin, self.out, self.log, now=T0,
                                   fake_time=time, vids=[VID, second])
        self.assertEqual(report["complete"], [VID])
        self.assertTrue(report["blocked"])
        self.assertEqual(report["requests"], 13)
        self.assertEqual(time.value, 13.0)
        run_state = read_json(self.out / "run.json")
        expected = T0 + timedelta(seconds=13) + timedelta(hours=24)
        self.assertEqual(run_state["blocked_until"], iso(expected))

    def test_malformed_run_json_blocks_and_rewrites(self):
        cases = [b"not json", b"[]", b'{"blocked_until": "nope"}',
                 b'{"blocked_reason": "x"}', b'{"blocked_until": 123}']
        for raw in cases:
            with self.subTest(raw=raw):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    out.mkdir(parents=True)
                    (out / "run.json").write_bytes(raw)
                    origin = FakeOrigin(fixture_responses())
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            vids=[VID])
                    self.assertTrue(report["blocked"])
                    self.assertEqual(report["requests"], 0)
                    self.assertEqual(origin.calls, [])
                    run_state = read_json(out / "run.json")
                    self.assertEqual(run_state["blocked_until"],
                                     iso(T0 + timedelta(hours=24)))
                    self.assertTrue(run_state["blocked_reason"])

    def test_three_failures_stop_and_a_success_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            responses = {}
            for vid in ("1", "2", "3", "4"):
                responses[player_url(vid)] = http_error(player_url(vid), 500)
            responses.update(live_responses("4"))
            origin = FakeOrigin(responses)
            report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                    vids=["1", "2", "3", "4"])
            self.assertEqual(report["failed"], ["1", "2", "3"])
            self.assertEqual(report["stopped"], "failures")
            self.assertEqual(report["requests"], 3)
            self.assertEqual(origin.hits(player_url("4")), 0)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            responses = {
                player_url("1"): http_error(player_url("1"), 500),
                player_url("3"): http_error(player_url("3"), 500),
            }
            for vid in ("2", "4", "5"):
                responses[player_url(vid)] = live_responses(vid)[player_url(vid)]
            origin = FakeOrigin(responses)
            report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                    vids=["1", "2", "3", "4", "5"])
            self.assertEqual(report["failed"], ["1", "3"])
            self.assertEqual(report["unfinished"], ["2", "4", "5"])
            self.assertIsNone(report["stopped"])
            self.assertEqual(report["requests"], 5)
            self.assertEqual(read_json(out / "3" / "state.json")["failures"], 1)

    def test_stuck_reported_once(self):
        fail = http_error(player_url("1"), 500)
        origin = FakeOrigin({player_url("1"): fail})
        failures = []
        for _ in range(3):
            report, _ = run_collect(origin, self.out, self.log, vids=["1"])
            failures.append(report)
        self.assertEqual(failures[0]["stuck"], [])
        self.assertEqual(failures[1]["stuck"], [])
        self.assertEqual(failures[2]["stuck"], ["1"])
        self.assertEqual(failures[2]["failed"], ["1"])
        self.assertEqual(read_json(self.out / "1" / "state.json")["failures"], 3)

        origin.responses[player_url("1")] = live_responses("1")[player_url("1")]
        report_success, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report_success["unfinished"], ["1"])
        self.assertEqual(read_json(self.out / "1" / "state.json")["failures"], 0)

        origin.responses[player_url("1")] = fail
        for _ in range(3):
            report, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report["stuck"], ["1"])
        report4, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report4["stuck"], [])
        self.assertEqual(read_json(self.out / "1" / "state.json")["failures"], 4)

    def test_lock_held_returns_busy_with_no_requests(self):
        origin = FakeOrigin(fixture_responses())
        time = fixed_time()
        with captions._lock(self.out):
            report = captions.collect(self.log, self.out, now=T0, fetch=origin.fetch,
                                      sleep=time.sleep, clock=time.clock, vids=[VID])
            self.assertEqual(report, {"busy": True})
            self.assertEqual(origin.calls, [])
        self.assertTrue((self.out / "lock").exists())
        report2, _ = run_collect(origin, self.out, self.log, vids=[VID])
        self.assertEqual(report2["complete"], [VID])

    def test_request_starts_are_at_least_one_second_apart(self):
        responses = fixture_responses()
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        responses[caption_url] = http_error(caption_url, 403)
        second = "22860"
        responses.update(live_responses(second))
        time = FakeTime()
        origin = FakeOrigin(responses, time=time)
        report, time = run_collect(origin, self.out, self.log, now=T0,
                                   fake_time=time, vids=[VID, second])
        self.assertEqual(report["missing"], [VID])
        self.assertEqual(report["unfinished"], [second])
        self.assertEqual(len(origin.start_times), 6)
        self.assertGreaterEqual(origin.start_times[0], 1.0)
        for first, second_start in zip(origin.start_times, origin.start_times[1:]):
            self.assertGreaterEqual(second_start - first, 1.0)
        self.assertEqual(origin.hits(PLAYLIST_URL), 2)

    def test_redirect_refused_by_real_opener_handler(self):
        opener = captions._opener()
        handlers = [handler for handler in opener.handlers
                    if isinstance(handler, urllib.request.HTTPRedirectHandler)]
        self.assertEqual(len(handlers), 1)
        request = urllib.request.Request("https://senate.texas.gov/videoplayer.php")
        self.assertIsNone(handlers[0].redirect_request(
            request, None, 302, "Found", {}, "https://evil.example/elsewhere"))

    def test_fetch_size_cap_with_patched_opener(self):
        class FakeResponse:
            def __init__(self, data):
                self.data = data

            def read(self, size=-1):
                if size < 0:
                    return self.data
                return self.data[:size]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeOpener:
            def __init__(self, data):
                self.data = data
                self.requests = []

            def open(self, request, timeout=None):
                self.requests.append((request, timeout))
                return FakeResponse(self.data)

        url = "https://senate.texas.gov/videoplayer.php?vid=22859&lang=en"
        original = captions._opener
        opener = FakeOpener(b"x" * 101)
        captions._opener = lambda: opener
        try:
            with self.assertRaises(ValueError):
                captions.fetch(url, 100)
            opener.data = b"x" * 100
            self.assertEqual(captions.fetch(url, 100), b"x" * 100)
            request, timeout = opener.requests[-1]
            self.assertEqual(request.get_header("User-agent"), captions.USER_AGENT)
            self.assertEqual(timeout, 30)
            count = len(opener.requests)
            with self.assertRaises(ValueError):
                captions.fetch("http://senate.texas.gov/x", 100)
            with self.assertRaises(ValueError):
                captions.fetch("https://evil.example/x", 100)
            self.assertEqual(len(opener.requests), count)
        finally:
            captions._opener = original

    def test_cut_off_body_is_refused(self):
        class FakeSocket:
            def __init__(self, raw):
                self.raw = raw

            def makefile(self, *args, **kwargs):
                return io.BytesIO(self.raw)

        class FakeOpener:
            def __init__(self, raw):
                self.raw = raw

            def open(self, request, timeout=None):
                response = http.client.HTTPResponse(FakeSocket(self.raw))
                response.begin()
                return response

        url = "https://senate.texas.gov/x"
        original = captions._opener
        opener = FakeOpener(b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\nWEBVTT\n")
        captions._opener = lambda: opener
        try:
            with self.assertRaises(ValueError):
                captions.fetch(url, 100)
            opener.raw = b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\nWEBVTT\n"
            self.assertEqual(captions.fetch(url, 100), b"WEBVTT\n")
        finally:
            captions._opener = original

    def test_failed_kinds_do_not_block(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        cases = [
            ("404 player", {player_url(VID): http_error(player_url(VID), 404)}),
            ("500 player", {player_url(VID): http_error(player_url(VID), 500)}),
            ("timeout", {player_url(VID): urllib.error.URLError("timed out")}),
            ("redirect", {player_url(VID): http_error(player_url(VID), 302)}),
            ("bad player", {player_url(VID): b"<html>no player</html>"}),
            ("over size", {player_url(VID): ValueError("too large")}),
            ("404 playlist", {PLAYLIST_URL: http_error(PLAYLIST_URL, 404)}),
            ("bad caption", {caption_url: b"not a caption file"}),
            ("over size caption", {caption_url: ValueError("too large")}),
        ]
        for label, overrides in cases:
            with self.subTest(kind=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    responses = fixture_responses()
                    responses.update(overrides)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            vids=[VID])
                    self.assertEqual(report["failed"], [VID])
                    self.assertIsNone(report["blocked"])
                    self.assertFalse((out / "run.json").exists())
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["status"], "failed")
                    self.assertEqual(state["next_check"],
                                     iso(T0 + timedelta(hours=6)))

    def test_waiting_times_for_each_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            time = FakeTime()
            origin = FakeOrigin(fixture_responses())
            report, time = run_collect(origin, out, Path(tmp) / "log.json",
                                       now=T0, fake_time=time, budget=4.5, vids=[VID])
            self.assertEqual(report["partial"], [VID])
            state = read_json(out / VID / "state.json")
            self.assertEqual(state["status"], "partial")
            self.assertEqual(state["next_check"],
                             iso(T0 + timedelta(seconds=time.value)))

        cases = [
            ("live", "unfinished", T0 + timedelta(hours=3), None),
            ("no_captions", "no_captions", T0 + timedelta(hours=24), None),
            ("complete", "complete", T0 + timedelta(hours=24), None),
            ("missing_file", "missing_file", T0 + timedelta(hours=24), None),
            ("failed", "failed", T0 + timedelta(hours=6), None),
        ]
        for label, status, expected, _unused in cases:
            with self.subTest(result=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    responses = fixture_responses()
                    if label == "live":
                        responses[player_url(VID)] = player_page(MASTER, live="1")
                    elif label == "no_captions":
                        responses[MASTER] = master_with(None)
                    elif label == "missing_file":
                        url = BASE + f"/{VID}/45132/" + NAMES[0]
                        responses[url] = http_error(url, 403)
                    elif label == "failed":
                        responses[player_url(VID)] = http_error(player_url(VID), 500)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            now=T0, vids=[VID])
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["status"], status)
                    self.assertEqual(state["next_check"], iso(expected))

    def test_never_waiting_rows(self):
        old_no_caps = T0 - timedelta(days=8)
        old_fail = T0 - timedelta(days=15)
        cases = [
            ("no_captions", old_no_caps, {}),
            ("missing_file", old_fail, {BASE + f"/{VID}/45132/" + NAMES[0]:
                                        http_error(BASE + f"/{VID}/45132/" + NAMES[0], 403)}),
            ("failed", old_fail, {player_url(VID): http_error(player_url(VID), 500)}),
        ]
        for label, first, overrides in cases:
            with self.subTest(result=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    write_state(out, VID, {
                        "status": label,
                        "first_checked": iso(first),
                        "checked_at": iso(first),
                        "next_check": None,
                        "failures": 0,
                        "have": 0,
                        "files": 0,
                        "note": "",
                    })
                    responses = fixture_responses()
                    if label == "no_captions":
                        responses[MASTER] = master_with(None)
                    responses.update(overrides)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            now=T0, vids=[VID])
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["first_checked"], iso(first))
                    self.assertIsNone(state["next_check"])
                    self.assertIsNotNone(report)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            playlist_raw = (CAPTIONS / "index_4_0.m3u8").read_bytes()
            source = source_for(MASTER, PLAYLIST_URL, playlist_raw)
            write_transcript(out, VID, source, old_fail)
            report, _ = run_collect(FakeOrigin(fixture_responses()), out,
                                    Path(tmp) / "log.json", now=T0, vids=[VID])
            self.assertEqual(report["complete"], [])
            state = read_json(out / VID / "state.json")
            self.assertEqual(state["status"], "complete")
            self.assertIsNone(state["next_check"])

        recheck_cases = [
            ("failed", {player_url(VID): http_error(player_url(VID), 500)}),
            ("no_captions", {MASTER: master_with(None)}),
            ("missing_file", {BASE + f"/{VID}/45132/" + NAMES[0]:
                              http_error(BASE + f"/{VID}/45132/" + NAMES[0], 403)}),
            ("unfinished", {player_url(VID): player_page(MASTER, live="1")}),
        ]
        for label, overrides in recheck_cases:
            with self.subTest(recheck=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    write_transcript(out, VID, "0123456789abcdef", old_fail)
                    responses = fixture_responses()
                    responses.update(overrides)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            now=T0, vids=[VID])
                    self.assertEqual(len(report["failed"]) + len(report["no_captions"])
                                     + len(report["missing"]) + len(report["unfinished"]), 1)
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["status"], "complete")
                    self.assertIsNone(state["next_check"])

    def test_recheck_waiting_delays_use_collected_at(self):
        recent = T0 - timedelta(days=1)
        cases = [
            ("failed", {player_url(VID): http_error(player_url(VID), 500)},
             T0 + timedelta(hours=6)),
            ("no_captions", {MASTER: master_with(None)},
             T0 + timedelta(hours=24)),
            ("missing_file", {BASE + f"/{VID}/45132/" + NAMES[0]:
                              http_error(BASE + f"/{VID}/45132/" + NAMES[0], 403)},
             T0 + timedelta(hours=24)),
            ("unfinished", {player_url(VID): player_page(MASTER, live="1")},
             T0 + timedelta(hours=3)),
        ]
        for label, overrides, expected in cases:
            with self.subTest(result=label):
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp) / "out"
                    write_transcript(out, VID, "0123456789abcdef", recent)
                    responses = fixture_responses()
                    responses.update(overrides)
                    origin = FakeOrigin(responses)
                    run_collect(origin, out, Path(tmp) / "log.json",
                                now=T0, vids=[VID])
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["status"], "complete")
                    self.assertEqual(state["next_check"], iso(expected))

    def test_vids_override_ignores_wait_but_not_block(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        write_state(self.out, VID, {
            "status": "unfinished",
            "first_checked": iso(T0 - timedelta(days=1)),
            "checked_at": iso(T0 - timedelta(days=1)),
            "next_check": None,
            "failures": 0,
            "have": 0,
            "files": 0,
            "note": "",
        })
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["requests"], 0)
        self.assertEqual(origin.calls, [])
        self.assertFalse((self.out / VID / "transcript.json").exists())

        report2, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report2["complete"], [VID])

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir(parents=True)
            write_json(out / "run.json", {
                "blocked_until": iso(T0 + timedelta(hours=24)),
                "blocked_reason": "HTTP 429",
            })
            blocked_origin = FakeOrigin(fixture_responses())
            report3, _ = run_collect(blocked_origin, out, Path(tmp) / "log.json",
                                     now=T0, vids=[VID])
            self.assertEqual(report3["skipped_until"], iso(T0 + timedelta(hours=24)))
            self.assertEqual(report3["requests"], 0)
            self.assertEqual(blocked_origin.calls, [])

    def test_withdrawn_and_house_meetings_ignored_in_order(self):
        write_log(self.log, {
            "a": meeting("2026-10-01", ["444"]),
            "b": meeting("2026-10-05", ["111"]),
            "c": meeting("2026-10-05", ["555"]),
            "d": meeting("2026-10-09", ["222"], withdrawn=True),
            "e": meeting("2026-10-09", ["333"], chamber="House"),
        })
        responses = {}
        for vid in ("444", "111", "555", "222", "333"):
            responses.update(live_responses(vid))
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        requested = [url.split("vid=")[1].split("&")[0] for url in origin.calls]
        self.assertEqual(requested, ["555", "111", "444"])
        self.assertEqual(report["unfinished"], ["555", "111", "444"])

    def test_state_complete_without_transcript_checked_now(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        write_state(self.out, VID, {
            "status": "complete",
            "first_checked": iso(T0 - timedelta(days=30)),
            "checked_at": iso(T0 - timedelta(days=30)),
            "next_check": None,
            "failures": 0,
            "have": 9,
            "files": 9,
            "note": "finished",
        })
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["complete"], [VID])
        self.assertTrue((self.out / VID / "transcript.json").exists())

    def test_missing_log_means_no_candidates(self):
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log)
        self.assertEqual(report["requests"], 0)
        self.assertEqual(origin.calls, [])
        self.assertEqual(report["complete"], [])

    def test_malformed_log_raises(self):
        self.log.write_bytes(b"not json")
        origin = FakeOrigin(fixture_responses())
        with self.assertRaises(RuntimeError):
            run_collect(origin, self.out, self.log)
        self.assertEqual(origin.calls, [])

    def test_429_on_playlist_rerequest_blocks(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        responses = fixture_responses()
        playlist_raw = responses[PLAYLIST_URL]
        responses[PLAYLIST_URL] = [playlist_raw, http_error(PLAYLIST_URL, 429)]
        responses[caption_url] = http_error(caption_url, 403)
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertTrue(report["blocked"])
        self.assertEqual(report["missing"], [])
        self.assertTrue((self.out / "run.json").is_file())
        self.assertEqual(report["requests"], 5)

    def test_recheck_budget_stop_resumes_replacement_next_run(self):
        old_responses, _, _, _ = responses_for(VID, version="45132")
        first_origin = FakeOrigin(old_responses)
        report, _ = run_collect(first_origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        old_bytes = (rec_dir / "transcript.json").read_bytes()
        old_transcript = read_json(rec_dir / "transcript.json")
        old_source = old_transcript["source"]
        old_tar = rec_dir / old_transcript["originals"]
        self.assertTrue(old_tar.is_file())

        new_responses, _, _, new_prefix = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        second_origin = FakeOrigin(new_responses)
        report2, _ = run_collect(second_origin, self.out, self.log, now=T0,
                                 fake_time=FakeTime(), budget=4.5, vids=[VID])
        self.assertEqual(report2["partial"], [VID])
        self.assertEqual(second_origin.caption_calls(), [new_prefix + NAMES[0]])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), old_bytes)
        self.assertTrue(old_tar.is_file())
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "partial")
        self.assertIsNotNone(state["next_check"])

        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        next_check = datetime.fromisoformat(state["next_check"].replace("Z", "+00:00"))
        later = next_check + timedelta(seconds=5)
        third_responses, _, _, _ = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        third_origin = FakeOrigin(third_responses)
        report3, _ = run_collect(third_origin, self.out, self.log, now=later)
        self.assertEqual(report3["complete"], [VID])
        self.assertEqual(third_origin.caption_calls(),
                         [new_prefix + name for name in NAMES[1:]])
        fetched = second_origin.caption_calls() + third_origin.caption_calls()
        self.assertEqual([url[len(new_prefix):] for url in fetched], NAMES)
        transcript = read_json(rec_dir / "transcript.json")
        self.assertNotEqual(transcript["source"], old_source)
        self.assertIn("new", transcript["cues"][0]["text"])


if __name__ == "__main__":
    unittest.main()
