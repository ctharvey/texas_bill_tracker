import contextlib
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

import fetch_captions  # noqa: E402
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
        self.unknown = []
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
            self.unknown.append(url)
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
    if origin.unknown:
        raise AssertionError(f"no fake response for {origin.unknown[0]}")
    return report, time


def http_error(url, code):
    return urllib.error.HTTPError(url, code, f"HTTP {code}", {}, None)


ABSENT_BODY = (b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code>'
               b'<Message>Access Denied</Message></Error>')


def absent_error(url):
    """The caption host's real reply for a file that does not exist."""
    return urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(ABSENT_BODY))


def firewall_error(url):
    """A 403 from a firewall in front of the site, not the absent-file reply."""
    return urllib.error.HTTPError(url, 403, "Forbidden", {},
                                  io.BytesIO(b"<H1>403 ERROR</H1>Request blocked."))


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
        responses[missing_url] = absent_error(missing_url)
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
        new_responses[first_new] = absent_error(first_new)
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
        self.assertTrue((rec_dir / old_originals).is_file())
        self.assertTrue((rec_dir / new_transcript["originals"]).is_file())
        self.assertFalse(old_parts.exists())
        self.assertFalse(list(rec_dir.glob("parts-*")))

    def test_shorter_list_keeps_older_transcript_whose_archive_is_lost(self):
        short_map = {name: vtt((index * 6006 + 500, index * 6006 + 1500, "abc"))
                     for index, name in enumerate(NAMES)}
        empty_map = {name: b"WEBVTT\n" for name in NAMES}
        for new_map in (short_map, empty_map):
            for lost in ("deleted", "zero bytes"):
                with self.subTest(new="empty" if new_map is empty_map else "short", archive=lost):
                    out = self.out / f"{lost[0]}{len(new_map[NAMES[0]])}"
                    good, _, _, _ = responses_for(
                        VID, version="45132", captions_map=make_captions("line", NAMES))
                    run_collect(FakeOrigin(good), out, self.log, now=T0, vids=[VID])
                    path = out / VID / "transcript.json"
                    good_bytes = path.read_bytes()
                    archive = out / VID / read_json(path)["originals"]
                    if lost == "deleted":
                        archive.unlink()
                    else:
                        archive.write_bytes(b"")

                    worse, _, _, _ = responses_for(VID, version="45133", captions_map=new_map)
                    report, _ = run_collect(FakeOrigin(worse), out, self.log,
                                            now=T0 + timedelta(hours=1), vids=[VID])
                    self.assertEqual(report["kept"], [VID])
                    self.assertEqual(path.read_bytes(), good_bytes)
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=25)))

                    origin = FakeOrigin(worse)
                    report, _ = run_collect(origin, out, self.log,
                                            now=T0 + timedelta(hours=2), vids=[VID])
                    self.assertEqual(origin.caption_calls(), [])
                    self.assertEqual(report["kept"], [])
                    self.assertEqual(path.read_bytes(), good_bytes)

                    report, _ = run_collect(FakeOrigin(good), out, self.log,
                                            now=T0 + timedelta(hours=3), vids=[VID])
                    self.assertEqual(report["complete"], [VID])
                    self.assertGreater(archive.stat().st_size, 0)

    def test_same_list_with_emptied_files_keeps_the_original_archive(self):
        good, _, _, _ = responses_for(VID, version="1")
        other, _, _, _ = responses_for(VID, version="2", captions_map=make_captions("other", NAMES))
        emptied, _, _, _ = responses_for(
            VID, version="1", captions_map={name: b"WEBVTT\n" for name in NAMES})
        for case in ("list came back", "transcript damaged"):
            with self.subTest(case):
                out = self.out / case.split()[0]
                rec_dir = out / VID
                run_collect(FakeOrigin(good), out, self.log, now=T0, vids=[VID])
                original = (rec_dir / read_json(rec_dir / "transcript.json")["originals"]).read_bytes()
                if case == "list came back":
                    run_collect(FakeOrigin(other), out, self.log, now=T0 + timedelta(hours=1), vids=[VID])
                else:
                    (rec_dir / "transcript.json").write_bytes(b"")
                run_collect(FakeOrigin(emptied), out, self.log, now=T0 + timedelta(hours=2), vids=[VID])
                archives = [path.read_bytes() for path in rec_dir.glob("captions-*.tar.gz")]
                self.assertEqual(archives.count(original), 1)
                self.assertEqual(len(archives), 3 if case == "list came back" else 2)

    def test_empty_and_shorter_lists_keep_older_transcript(self):
        good_responses, _, _, _ = responses_for(
            VID, version="45132", captions_map=make_captions("line", NAMES))
        report, _ = run_collect(FakeOrigin(good_responses), self.out, self.log,
                                now=T0, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        good_transcript = read_json(rec_dir / "transcript.json")
        good_bytes = (rec_dir / "transcript.json").read_bytes()
        good_archive = rec_dir / good_transcript["originals"]
        self.assertTrue(good_archive.is_file())
        kept_note = "kept older transcript: new captions are empty or much shorter"

        empty_map = {name: b"WEBVTT\n" for name in NAMES}
        empty_responses, _, _, _ = responses_for(
            VID, version="45133", captions_map=empty_map)
        report, _ = run_collect(FakeOrigin(empty_responses), self.out, self.log,
                                now=T0 + timedelta(hours=1), vids=[VID])
        self.assertEqual(report["kept"], [VID])
        self.assertEqual(report["complete"], [])
        self.assertEqual(report["no_captions"], [])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), good_bytes)
        state = read_json(rec_dir / "state.json")
        empty_source = state["rejected"]
        self.assertIsNotNone(empty_source)
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["note"], kept_note)
        self.assertFalse(state["replacing"])
        self.assertTrue((rec_dir / f"captions-{empty_source}.tar.gz").is_file())
        self.assertTrue(good_archive.is_file())
        self.assertFalse(list(rec_dir.glob("parts-*")))

        origin = FakeOrigin(empty_responses)
        report, _ = run_collect(origin, self.out, self.log,
                                now=T0 + timedelta(hours=2), vids=[VID])
        self.assertEqual(origin.caption_calls(), [])
        self.assertEqual(report["kept"], [])
        self.assertEqual(report["complete"], [])
        self.assertEqual(report["no_captions"], [])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), good_bytes)
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["rejected"], empty_source)
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["note"], kept_note)
        self.assertTrue((rec_dir / f"captions-{empty_source}.tar.gz").is_file())

        half_map = {name: vtt((index * 6006 + 500, index * 6006 + 1500, "abc"))
                    for index, name in enumerate(NAMES)}
        half_responses, _, _, _ = responses_for(
            VID, version="45134", captions_map=half_map)
        report, _ = run_collect(FakeOrigin(half_responses), self.out, self.log,
                                now=T0 + timedelta(hours=3), vids=[VID])
        self.assertEqual(report["kept"], [VID])
        self.assertEqual(report["complete"], [])
        self.assertEqual(report["no_captions"], [])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), good_bytes)
        state = read_json(rec_dir / "state.json")
        half_source = state["rejected"]
        self.assertNotEqual(half_source, empty_source)
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["note"], kept_note)
        self.assertFalse(state["replacing"])
        self.assertTrue((rec_dir / f"captions-{half_source}.tar.gz").is_file())
        self.assertTrue(good_archive.is_file())
        self.assertTrue((rec_dir / f"captions-{empty_source}.tar.gz").is_file())

        fixed_responses, _, _, _ = responses_for(
            VID, version="45135", captions_map=make_captions("fixed", NAMES))
        report, _ = run_collect(FakeOrigin(fixed_responses), self.out, self.log,
                                now=T0 + timedelta(hours=4), vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(report["kept"], [])
        transcript = read_json(rec_dir / "transcript.json")
        self.assertNotEqual(transcript["source"], good_transcript["source"])
        self.assertIn("fixed", transcript["cues"][0]["text"])
        state = read_json(rec_dir / "state.json")
        self.assertIsNone(state["rejected"])
        self.assertFalse(state["replacing"])
        archives = sorted(path.name for path in rec_dir.glob("captions-*.tar.gz"))
        self.assertEqual(archives, sorted([
            good_transcript["originals"],
            f"captions-{empty_source}.tar.gz",
            f"captions-{half_source}.tar.gz",
            transcript["originals"],
        ]))
        self.assertFalse(list(rec_dir.glob("parts-*")))

    def test_first_empty_captions_and_zero_byte_archive(self):
        empty_map = {name: b"WEBVTT\n" for name in NAMES}
        responses, _, _, _ = responses_for(
            VID, version="45132", captions_map=empty_map)
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log,
                                now=T0, vids=[VID])
        self.assertEqual(report["no_captions"], [VID])
        self.assertEqual(report["kept"], [])
        self.assertEqual(report["complete"], [])
        rec_dir = self.out / VID
        self.assertFalse((rec_dir / "transcript.json").exists())
        state = read_json(rec_dir / "state.json")
        rejected = state["rejected"]
        self.assertIsNotNone(rejected)
        self.assertEqual(state["status"], "no_captions")
        self.assertEqual(state["note"], "caption files are empty")
        self.assertFalse(state["replacing"])
        self.assertTrue((rec_dir / f"captions-{rejected}.tar.gz").is_file())
        self.assertFalse(list(rec_dir.glob("parts-*")))

        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log,
                                now=T0 + timedelta(hours=24), vids=[VID])
        self.assertEqual(origin.caption_calls(), [])
        self.assertEqual(report["no_captions"], [])
        self.assertEqual(report["kept"], [])
        self.assertEqual(report["complete"], [])
        self.assertFalse((rec_dir / "transcript.json").exists())
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["rejected"], rejected)
        self.assertEqual(state["status"], "no_captions")
        self.assertEqual(state["note"], "caption files are empty")
        self.assertTrue((rec_dir / f"captions-{rejected}.tar.gz").is_file())

        playlist_raw = (CAPTIONS / "index_4_0.m3u8").read_bytes()
        source = source_for(MASTER, PLAYLIST_URL, playlist_raw)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            log = Path(tmp) / "log.json"
            archive = write_transcript(out, VID, source, T0)
            (out / VID / archive).write_bytes(b"")
            origin = FakeOrigin(fixture_responses())
            report, _ = run_collect(origin, out, log, now=T0, vids=[VID])
            self.assertEqual(report["complete"], [VID])
            self.assertGreater(len(origin.caption_calls()), 0)
            self.assertTrue((out / VID / "transcript.json").is_file())
            state = read_json(out / VID / "state.json")
            self.assertEqual(state["status"], "complete")
            self.assertGreater((out / VID / archive).stat().st_size, 0)

    def test_missing_archive_beside_transcript_collects_again(self):
        playlist_raw = (CAPTIONS / "index_4_0.m3u8").read_bytes()
        source = source_for(MASTER, PLAYLIST_URL, playlist_raw)
        archive = write_transcript(self.out, VID, source, T0)
        (self.out / VID / archive).unlink()
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertEqual(len(origin.caption_calls()), 9)
        self.assertTrue((self.out / VID / archive).is_file())
        self.assertGreater((self.out / VID / archive).stat().st_size, 0)
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["have"], 9)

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
            with contextlib.redirect_stderr(io.StringIO()):
                report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._write_transcript = original
        self.assertEqual(report["failed"], [VID])
        self.assertEqual(report["errors"],
                         [f"{VID}: unexpected error: RuntimeError: crash"])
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
            with contextlib.redirect_stderr(io.StringIO()):
                report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._write_state = original
        self.assertEqual(report["failed"], [VID])
        self.assertEqual(report["errors"],
                         [f"{VID}: unexpected error: RuntimeError: crash"])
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
            with contextlib.redirect_stderr(io.StringIO()):
                report, _ = run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._cleanup_finished = original
        self.assertEqual(report["failed"], [VID])
        self.assertEqual(report["errors"],
                         [f"{VID}: unexpected error: RuntimeError: crash"])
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

    def test_other_source_parts_dropped_only_after_the_list_ends(self):
        rec_dir = self.out / VID
        foreign = rec_dir / "parts-0123456789abcdef"
        foreign.mkdir(parents=True)
        (foreign / NAMES[0]).write_bytes(vtt((500, 1500, "old")))
        open_list = fixture_responses()
        open_list[PLAYLIST_URL] = playlist_bytes(NAMES, ended=False)
        origin = FakeOrigin(open_list)
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["unfinished"], [VID])
        self.assertEqual(origin.caption_calls(), [])
        self.assertEqual(list(rec_dir.glob("parts-*")), [foreign])

        missing_url = BASE + f"/{VID}/45132/" + NAMES[0]
        ended = fixture_responses()
        ended[missing_url] = absent_error(missing_url)
        report2, _ = run_collect(FakeOrigin(ended), self.out, self.log,
                                 now=T0 + timedelta(hours=4), vids=[VID])
        self.assertEqual(report2["missing"], [VID])
        self.assertFalse(foreign.exists())
        self.assertEqual(list(rec_dir.glob("parts-*")), [])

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

    def test_three_absent_masters_in_a_row_do_not_stop_the_run(self):
        vids = ["30001", "30002", "30003", "30004"]
        responses = {}
        for vid in vids:
            more, master_url, _, _ = responses_for(vid)
            responses.update(more)
            responses[master_url] = absent_error(master_url)
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, vids=vids)
        self.assertIsNone(report["stopped"])
        self.assertIsNone(report["blocked"])
        self.assertEqual(report["failed"], vids)
        for vid in vids:
            self.assertEqual(read_json(self.out / vid / "state.json")["failures"], 1)

    def test_403_on_caption_file_with_healthy_vs_blocked_playlist(self):
        caption_url = BASE + f"/{VID}/45132/" + NAMES[0]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            responses = fixture_responses()
            responses[caption_url] = absent_error(caption_url)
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
            responses[caption_url] = absent_error(caption_url)
            origin = FakeOrigin(responses)
            report, _ = run_collect(origin, out, Path(tmp) / "log.json", vids=[VID])
            self.assertTrue(report["blocked"])
            self.assertEqual(report["missing"], [])
            self.assertEqual(report["requests"], 5)
            self.assertEqual(origin.hits(PLAYLIST_URL), 2)
            self.assertTrue((out / "run.json").is_file())
            state = read_json(out / VID / "state.json")
            self.assertEqual(state["status"], "refused")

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

    def test_three_failures_after_a_success_stop_at_the_sixth(self):
        vids = ["1", "2", "3", "4", "5", "6", "7"]
        responses = live_responses("3")
        for vid in ("1", "2", "4", "5", "6", "7"):
            responses[player_url(vid)] = http_error(player_url(vid), 500)
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, vids=vids)
        self.assertEqual(report["failed"], ["1", "2", "4", "5", "6"])
        self.assertEqual(report["unfinished"], ["3"])
        self.assertEqual(report["stopped"], "failures")
        self.assertEqual(report["requests"], 6)
        self.assertEqual(read_json(self.out / "6" / "state.json")["failures"], 1)
        self.assertEqual(origin.hits(player_url("7")), 0)

    def test_stuck_reported_once(self):
        fail = http_error(player_url("1"), 500)
        origin = FakeOrigin({player_url("1"): fail})
        reports = []
        for _ in range(4):
            report, _ = run_collect(origin, self.out, self.log, vids=["1"])
            reports.append(report)
        self.assertEqual([report["stuck"] for report in reports], [[], [], [], ["1"]])
        self.assertEqual(reports[3]["failed"], ["1"])
        self.assertEqual(read_json(self.out / "1" / "state.json")["failures"], 4)

        origin.responses[player_url("1")] = live_responses("1")[player_url("1")]
        report_success, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report_success["unfinished"], ["1"])
        state = read_json(self.out / "1" / "state.json")
        self.assertEqual(state["failures"], 0)
        self.assertIsNone(state["failing_since"])

        origin.responses[player_url("1")] = fail
        for _ in range(4):
            report, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report["stuck"], ["1"])
        report5, _ = run_collect(origin, self.out, self.log, vids=["1"])
        self.assertEqual(report5["stuck"], [])
        self.assertEqual(read_json(self.out / "1" / "state.json")["failures"], 5)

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
        responses[caption_url] = absent_error(caption_url)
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
                        responses[url] = absent_error(url)
                    elif label == "failed":
                        responses[player_url(VID)] = http_error(player_url(VID), 500)
                    origin = FakeOrigin(responses)
                    report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                            now=T0, vids=[VID])
                    state = read_json(out / VID / "state.json")
                    self.assertEqual(state["status"], status)
                    self.assertEqual(state["next_check"], iso(expected))

    def test_old_states_are_not_dropped_for_their_age(self):
        old_no_caps = T0 - timedelta(days=8)
        old_fail = T0 - timedelta(days=15)
        cases = [
            ("no_captions", old_no_caps, {}, T0 + timedelta(hours=24)),
            ("missing_file", old_fail, {BASE + f"/{VID}/45132/" + NAMES[0]:
                                        absent_error(BASE + f"/{VID}/45132/" + NAMES[0])},
             T0 + timedelta(hours=24)),
            ("failed", old_fail, {player_url(VID): http_error(player_url(VID), 500)},
             T0 + timedelta(hours=6)),
        ]
        for label, first, overrides, expected in cases:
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
                    self.assertEqual(state["next_check"], iso(expected))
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

        # the fake source differs from the fixture's, so a replacement is pending and
        # only missing_file gets a wait instead of the closed 14-day window
        recheck_cases = [
            ("failed", {player_url(VID): http_error(player_url(VID), 500)}, None),
            ("no_captions", {MASTER: master_with(None)}, None),
            ("missing_file", {BASE + f"/{VID}/45132/" + NAMES[0]:
                              absent_error(BASE + f"/{VID}/45132/" + NAMES[0])},
             iso(T0 + timedelta(hours=24))),
            ("unfinished", {player_url(VID): player_page(MASTER, live="1")}, None),
        ]
        for label, overrides, expected in recheck_cases:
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
                    self.assertEqual(state["next_check"], expected)

    def test_recheck_waiting_delays_use_collected_at(self):
        recent = T0 - timedelta(days=1)
        cases = [
            ("failed", {player_url(VID): http_error(player_url(VID), 500)},
             T0 + timedelta(hours=6)),
            ("no_captions", {MASTER: master_with(None)},
             T0 + timedelta(hours=24)),
            ("missing_file", {BASE + f"/{VID}/45132/" + NAMES[0]:
                              absent_error(BASE + f"/{VID}/45132/" + NAMES[0])},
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
        responses[caption_url] = absent_error(caption_url)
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
        self.assertEqual(state["status"], "complete")
        self.assertTrue(state["replacing"])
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

    def test_fresh_recordings_are_tried_before_failing_ones(self):
        failing = [str(40000 + index) for index in range(20)]
        healthy = "39000"
        meetings = {f"m{index}": meeting(f"2026-10-{index + 1:02d}", [vid])
                    for index, vid in enumerate(failing)}
        meetings["old"] = meeting("2026-09-01", [healthy])
        write_log(self.log, meetings)
        responses = {}
        for vid in failing:
            responses[player_url(vid)] = http_error(player_url(vid), 500)
        responses.update(responses_for(healthy)[0])
        origin = FakeOrigin(responses)
        collected = None
        for hour in range(24):
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=hour))
            if healthy in report["complete"]:
                collected = hour
                break
        self.assertIsNotNone(collected)
        self.assertEqual(read_json(self.out / healthy / "state.json")["failures"], 0)

        newer = "41000"
        meetings["new"] = meeting("2026-10-21", [newer])
        write_log(self.log, meetings)
        origin.responses.update(responses_for(newer)[0])
        report, _ = run_collect(origin, self.out, self.log, now=T0 + timedelta(hours=24))
        self.assertEqual(report["complete"], [newer])

    def test_live_then_one_failure_then_healthy_is_collected(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        responses = fixture_responses()
        responses[player_url(VID)] = player_page(MASTER, live="1")
        origin = FakeOrigin(responses)
        for step in range(60):
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=6 * step))
        self.assertEqual(report["unfinished"], [VID])

        day15 = T0 + timedelta(days=15)
        origin.responses[player_url(VID)] = http_error(player_url(VID), 500)
        report, _ = run_collect(origin, self.out, self.log, now=day15)
        self.assertEqual(report["failed"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["failures"], 1)
        self.assertEqual(state["failing_since"], iso(day15))
        self.assertEqual(state["next_check"], iso(day15 + timedelta(hours=6)))

        origin.responses.update(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log,
                                now=day15 + timedelta(hours=7))
        self.assertEqual(report["complete"], [VID])
        self.assertTrue((self.out / VID / "transcript.json").is_file())

    def test_partial_then_one_failure_is_still_scheduled(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        origin = FakeOrigin(fixture_responses())
        day15 = T0 + timedelta(days=15)
        for step in range(60):
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=6 * step),
                                    fake_time=FakeTime(), budget=3.5)
        self.assertEqual(report["partial"], [VID])
        self.assertIsNotNone(read_json(self.out / VID / "state.json")["next_check"])
        origin.responses[player_url(VID)] = http_error(player_url(VID), 500)
        report, _ = run_collect(origin, self.out, self.log, now=day15)
        self.assertEqual(report["failed"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["failures"], 1)
        self.assertEqual(state["failing_since"], iso(day15))
        self.assertEqual(state["next_check"], iso(day15 + timedelta(hours=6)))

    def test_always_failing_recording_is_given_up_after_14_days(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        origin = FakeOrigin({player_url(VID): http_error(player_url(VID), 500)})
        gave_up = []
        requests_after = 0
        for step in range(10 * 24 + 1):
            hour = 2 * step
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=hour))
            if report["gave_up"]:
                gave_up.append(hour)
            elif gave_up:
                requests_after += report["requests"]
        self.assertEqual(len(gave_up), 1)
        self.assertGreaterEqual(gave_up[0], 14 * 24)
        self.assertEqual(requests_after, 0)
        state = read_json(self.out / VID / "state.json")
        self.assertIsNone(state["next_check"])
        self.assertGreaterEqual(state["failures"], 5)

    def test_no_captions_after_a_long_live_wait_is_checked_the_next_day(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        responses = fixture_responses()
        responses[player_url(VID)] = player_page(MASTER, live="1")
        origin = FakeOrigin(responses)
        for step in range(32):
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=6 * step))
        self.assertEqual(report["unfinished"], [VID])

        day8 = T0 + timedelta(days=8)
        origin.responses[player_url(VID)] = player_page(MASTER, live="0")
        origin.responses[MASTER] = master_with(None)
        report, _ = run_collect(origin, self.out, self.log, now=day8)
        self.assertEqual(report["no_captions"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["uncaptioned_since"], iso(day8))
        self.assertEqual(state["next_check"], iso(day8 + timedelta(hours=24)))

    def test_replacement_begun_before_day_14_finishes_after_a_failure(self):
        old_responses, _, _, _ = responses_for(VID, version="45132")
        report, _ = run_collect(FakeOrigin(old_responses), self.out, self.log, now=T0,
                                vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        old_source = read_json(rec_dir / "transcript.json")["source"]

        new_responses, _, _, _ = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        day13 = T0 + timedelta(days=14) - timedelta(hours=1)
        report, _ = run_collect(FakeOrigin(new_responses), self.out, self.log, now=day13,
                                fake_time=FakeTime(), budget=5.5, vids=[VID])
        self.assertEqual(report["partial"], [VID])
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertTrue(state["replacing"])

        failing = dict(new_responses)
        failing[player_url(VID)] = http_error(player_url(VID), 500)
        day14 = day13 + timedelta(hours=1)
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        report, _ = run_collect(FakeOrigin(failing), self.out, self.log, now=day14)
        self.assertEqual(report["failed"], [VID])
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["failures"], 1)
        self.assertTrue(state["replacing"])
        self.assertEqual(state["next_check"], iso(day14 + timedelta(hours=6)))

        report, _ = run_collect(FakeOrigin(new_responses), self.out, self.log,
                                now=day14 + timedelta(hours=7))
        self.assertEqual(report["complete"], [VID])
        transcript = read_json(rec_dir / "transcript.json")
        self.assertNotEqual(transcript["source"], old_source)
        self.assertIn("new", transcript["cues"][0]["text"])
        self.assertFalse(read_json(rec_dir / "state.json")["replacing"])

    def test_replacement_finished_after_day_14_gets_next_check(self):
        old_responses, _, _, _ = responses_for(VID, version="45132")
        report, _ = run_collect(FakeOrigin(old_responses), self.out, self.log, now=T0,
                                vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        old_source = read_json(rec_dir / "transcript.json")["source"]

        new_responses, _, _, _ = responses_for(
            VID, version="45133", captions_map=make_captions("new", NAMES))
        day20 = T0 + timedelta(days=20)
        report, _ = run_collect(FakeOrigin(new_responses), self.out, self.log, now=day20,
                                vids=[VID])
        self.assertEqual(report["complete"], [VID])
        transcript = read_json(rec_dir / "transcript.json")
        self.assertNotEqual(transcript["source"], old_source)
        state = read_json(rec_dir / "state.json")
        self.assertFalse(state["replacing"])
        self.assertEqual(state["next_check"], iso(day20 + timedelta(hours=24)))

    def test_recheck_partial_keeps_status_complete(self):
        old_responses, _, _, _ = responses_for(VID, version="45133")
        report, _ = run_collect(FakeOrigin(old_responses), self.out, self.log, now=T0,
                                vids=[VID])
        self.assertEqual(report["complete"], [VID])
        rec_dir = self.out / VID
        old_bytes = (rec_dir / "transcript.json").read_bytes()

        new_responses, _, _, _ = responses_for(
            VID, version="45134", captions_map=make_captions("new", NAMES))
        report, time = run_collect(FakeOrigin(new_responses), self.out, self.log, now=T0,
                                   fake_time=FakeTime(), budget=4.5, vids=[VID])
        self.assertEqual(report["partial"], [VID])
        self.assertEqual((rec_dir / "transcript.json").read_bytes(), old_bytes)
        state = read_json(rec_dir / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertEqual(state["failures"], 0)
        self.assertTrue(state["replacing"])
        self.assertEqual(state["note"], "recheck: partial (budget)")
        self.assertEqual(state["next_check"], iso(T0 + timedelta(seconds=time.value)))

    def test_attempts_that_save_files_never_become_stuck(self):
        prefix = f"{BASE}/{VID}/45132/"
        for index in range(1, 9):
            responses = fixture_responses()
            responses[prefix + NAMES[index]] = urllib.error.URLError("timed out")
            report, _ = run_collect(FakeOrigin(responses), self.out, self.log,
                                    now=T0 + timedelta(hours=index), vids=[VID])
            self.assertEqual(report["failed"], [VID])
            self.assertEqual(report["stuck"], [])
            state = read_json(self.out / VID / "state.json")
            self.assertEqual(state["failures"], 1)
            self.assertEqual(state["failing_since"], iso(T0 + timedelta(hours=index)))
            self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=index + 6)))

    def test_state_without_new_fields_reads_them_as_none(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        old_state = {
            "status": "failed",
            "first_checked": iso(T0 - timedelta(days=10)),
            "checked_at": iso(T0 - timedelta(days=10)),
            "next_check": iso(T0 - timedelta(hours=1)),
            "failures": 2,
            "have": 0,
            "files": 9,
            "note": "player page: HTTP 500",
        }
        wrong = {"failing_since": 17, "uncaptioned_since": [], "replacing": "yes",
                 "rejected": "not-a-source"}
        for extra in ({}, wrong):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out"
                write_state(out, VID, {**old_state, **extra})
                responses = fixture_responses()
                responses[player_url(VID)] = http_error(player_url(VID), 500)
                report, _ = run_collect(FakeOrigin(responses), out, self.log, now=T0)
                self.assertEqual(report["failed"], [VID])
                state = read_json(out / VID / "state.json")
                self.assertEqual(state["failures"], 3)
                self.assertEqual(state["failing_since"], iso(T0))
                self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=24)))
                self.assertIsNone(state["uncaptioned_since"])
                self.assertFalse(state["replacing"])
                self.assertIsNone(state["rejected"])

    def test_absent_master_leaves_the_failure_streak_unchanged(self):
        vids = ["1", "2", "3", "4", "5", "6"]
        responses = {}
        for vid in vids:
            more, master_url, _, _ = responses_for(vid)
            responses.update(more)
        for vid in ("1", "3", "5"):
            responses[player_url(vid)] = http_error(player_url(vid), 500)
        for vid in ("2", "4"):
            master_url = f"{BASE}/{vid}/45132/index.m3u8"
            responses[master_url] = absent_error(master_url)
        responses[player_url("6")] = live_responses("6")[player_url("6")]
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, vids=vids)
        self.assertEqual(report["failed"], ["1", "2", "3", "4", "5"])
        self.assertEqual(report["stopped"], "failures")
        self.assertEqual(origin.hits(player_url("6")), 0)
        for vid in ("2", "4"):
            self.assertEqual(read_json(self.out / vid / "state.json")["failures"], 1)

    def test_firewall_403_on_newest_does_not_stop_older_next_run(self):
        newest, older = "50002", "50001"
        write_log(self.log, {
            "new": meeting("2026-10-08", [newest]),
            "old": meeting("2026-10-01", [older]),
        })
        responses = {**responses_for(newest)[0], **responses_for(older)[0]}
        responses[player_url(newest)] = firewall_error(player_url(newest))
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertTrue(report["blocked"])
        self.assertEqual(report["complete"], [])
        self.assertEqual(origin.hits(player_url(older)), 0)
        self.assertEqual(read_json(self.out / newest / "state.json")["status"], "refused")

        report2, _ = run_collect(origin, self.out, self.log, now=T0 + timedelta(hours=24))
        self.assertIsNone(report2["blocked"])
        self.assertEqual(report2["complete"], [older])
        self.assertEqual(origin.hits(player_url(older)), 1)

    def test_unexpected_error_in_newest_does_not_stop_older(self):
        newest, older = "50012", "50011"
        write_log(self.log, {
            "new": meeting("2026-10-08", [newest]),
            "old": meeting("2026-10-01", [older]),
        })
        responses = {**responses_for(newest)[0], **responses_for(older)[0]}
        origin = FakeOrigin(responses)
        original = captions._part_ok

        def boom(path):
            if newest in Path(path).parts:
                raise PermissionError("denied")
            return original(path)

        captions._part_ok = boom
        try:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                report, _ = run_collect(origin, self.out, self.log, now=T0)
        finally:
            captions._part_ok = original
        self.assertEqual(report["complete"], [older])
        self.assertEqual(report["failed"], [newest])
        self.assertEqual(report["errors"],
                         [f"{newest}: unexpected error: PermissionError: denied"])
        self.assertIn("PermissionError: denied", err.getvalue())
        state = read_json(self.out / newest / "state.json")
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["note"], "unexpected error: PermissionError: denied")
        self.assertEqual(state["failures"], 1)

    def test_unexpected_error_with_unwritable_state_still_tries_older(self):
        newest, older = "50022", "50021"
        responses = {**responses_for(newest)[0], **responses_for(older)[0]}
        origin = FakeOrigin(responses)
        original_part, original_write = captions._part_ok, captions._write_state

        def boom(path):
            if newest in Path(path).parts:
                raise PermissionError("denied")
            return original_part(path)

        def refuse(path, payload):
            if newest in Path(path).parts:
                raise OSError("disk full")
            return original_write(path, payload)

        captions._part_ok = boom
        captions._write_state = refuse
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                report, _ = run_collect(origin, self.out, self.log, now=T0,
                                        vids=[newest, older])
        finally:
            captions._part_ok = original_part
            captions._write_state = original_write
        self.assertEqual(report["complete"], [older])
        self.assertEqual(report["failed"], [newest])
        self.assertEqual(report["errors"],
                         [f"{newest}: unexpected error: PermissionError: denied"])
        self.assertFalse((self.out / newest / "state.json").exists())
        self.assertEqual(read_json(self.out / older / "state.json")["status"], "complete")

    def test_unexpected_error_note_is_capped(self):
        self.assertEqual(len(captions._unexpected_note(ValueError("x" * 500))), 200)

    def test_firewall_403_on_caption_files_blocks_after_one_request(self):
        vids = [f"5100{index}" for index in range(1, 6)]
        responses = {}
        for vid in vids:
            more, _, _, prefix = responses_for(vid)
            responses.update(more)
            for name in NAMES:
                responses[prefix + name] = firewall_error(prefix + name)
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=vids)
        self.assertTrue(report["blocked"])
        self.assertEqual(len(origin.caption_calls()), 1)
        self.assertEqual(report["requests"], 4)
        self.assertEqual(report["refused"], [vids[0]])
        self.assertEqual(read_json(self.out / vids[0] / "state.json")["status"], "refused")

        later = FakeOrigin(responses)
        report2, _ = run_collect(later, self.out, self.log,
                                 now=T0 + timedelta(hours=23), vids=vids)
        self.assertEqual(report2["requests"], 0)
        self.assertEqual(later.calls, [])
        self.assertEqual(report2["skipped_until"], iso(T0 + timedelta(hours=24)))

    def test_429_still_stops_the_run_when_run_json_cannot_be_written(self):
        newest, older = "52002", "52001"
        responses = {**responses_for(newest)[0], **responses_for(older)[0]}
        responses[player_url(newest)] = http_error(player_url(newest), 429)
        origin = FakeOrigin(responses)
        original = captions._write_if_changed

        def refuse(path, payload):
            if Path(path).name == "run.json":
                raise OSError("read-only")
            return original(path, payload)

        captions._write_if_changed = refuse
        try:
            report, _ = run_collect(origin, self.out, self.log, now=T0,
                                    vids=[newest, older])
        finally:
            captions._write_if_changed = original
        self.assertTrue(report["blocked"])
        self.assertEqual(origin.calls, [player_url(newest)])
        self.assertFalse((self.out / "run.json").exists())

    def test_unwritable_out_ends_the_run_before_any_request(self):
        origin = FakeOrigin(fixture_responses())
        original = captions._write_probe

        def refuse(directory):
            raise OSError("read-only")

        captions._write_probe = refuse
        try:
            with self.assertRaises(OSError):
                run_collect(origin, self.out, self.log, vids=[VID])
        finally:
            captions._write_probe = original
        self.assertEqual(origin.calls, [])

    def test_caption_list_changed_on_reread_is_unfinished(self):
        missing_url = BASE + f"/{VID}/45132/" + NAMES[2]
        responses = fixture_responses()
        responses[missing_url] = absent_error(missing_url)
        responses[PLAYLIST_URL] = [responses[PLAYLIST_URL],
                                   playlist_bytes(NAMES[:4], ended=True)]
        origin = FakeOrigin(responses)
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["unfinished"], [VID])
        self.assertEqual(report["missing"], [])
        self.assertIsNone(report["blocked"])
        self.assertEqual(origin.hits(PLAYLIST_URL), 2)
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["status"], "unfinished")
        self.assertEqual(state["note"], "caption list changed")
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=3)))

    def test_caption_list_changed_on_recheck_stays_scheduled(self):
        write_transcript(self.out, VID, "0123456789abcdef", T0 - timedelta(days=20))
        missing_url = BASE + f"/{VID}/45132/" + NAMES[2]
        responses = fixture_responses()
        responses[missing_url] = absent_error(missing_url)
        responses[PLAYLIST_URL] = [responses[PLAYLIST_URL],
                                   playlist_bytes(NAMES[:4], ended=True)]
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, now=T0,
                                vids=[VID])
        self.assertEqual(report["unfinished"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["status"], "complete")
        self.assertIn("caption list changed", state["note"])
        self.assertTrue(state["replacing"])
        self.assertEqual(state["next_check"], iso(T0 + timedelta(hours=3)))
        old_tar = self.out / VID / "captions-0123456789abcdef.tar.gz"
        self.assertTrue(old_tar.is_file())

    def test_run_json_blocked_until_far_ahead_is_treated_as_unreadable(self):
        for until in (T0 + timedelta(hours=24, minutes=6), T0 + timedelta(days=3)):
            with self.subTest(until=iso(until)), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out"
                out.mkdir(parents=True)
                write_json(out / "run.json", {"blocked_until": iso(until),
                                              "blocked_reason": "HTTP 429"})
                origin = FakeOrigin(fixture_responses())
                report, _ = run_collect(origin, out, Path(tmp) / "log.json",
                                        now=T0, vids=[VID])
                self.assertEqual(report["blocked"], "unreadable run.json")
                self.assertEqual(report["requests"], 0)
                self.assertEqual(origin.calls, [])
                run_state = read_json(out / "run.json")
                self.assertEqual(run_state["blocked_until"], iso(T0 + timedelta(hours=24)))

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir(parents=True)
            until = T0 + timedelta(hours=24, minutes=5)
            write_json(out / "run.json", {"blocked_until": iso(until),
                                          "blocked_reason": "HTTP 429"})
            origin = FakeOrigin(fixture_responses())
            report, _ = run_collect(origin, out, Path(tmp) / "log.json", now=T0,
                                    vids=[VID])
            self.assertEqual(report["skipped_until"], iso(until))
            self.assertEqual(origin.calls, [])

    def test_file_names_are_capped_at_100_characters(self):
        master = '#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",URI="{}"\n'
        ok_master = "a" * 95 + ".m3u8"
        self.assertEqual(len(ok_master), 100)
        self.assertEqual(captions.parse_master(master.format(ok_master).encode("utf-8")),
                         ok_master)
        with self.assertRaises(ValueError):
            captions.parse_master(master.format("a" * 96 + ".m3u8").encode("utf-8"))
        ok_caption = "b" * 96 + ".vtt"
        self.assertEqual(len(ok_caption), 100)
        good = f"#EXTM3U\n#EXTINF:6.006,\n{ok_caption}\n".encode("utf-8")
        self.assertEqual(captions.parse_playlist(good)["files"], [ok_caption])
        long_caption = "b" * 97 + ".vtt"
        self.assertEqual(len(long_caption), 101)
        raw = f"#EXTM3U\n#EXTINF:6.006,\n{long_caption}\n".encode("utf-8")
        with self.assertRaises(ValueError):
            captions.parse_playlist(raw)

    def test_cue_hours_need_two_to_four_digits(self):
        for hours in ("1", "10000"):
            raw = f"WEBVTT\n\n{hours}:00:00.000 --> {hours}:00:01.000\nhi\n"
            with self.subTest(hours=hours), self.assertRaises(ValueError):
                captions.parse_vtt(raw.encode("utf-8"))
        for hours in ("10", "100", "1000"):
            raw = f"WEBVTT\n\n{hours}:00:00.000 --> {hours}:00:01.000\nhi\n"
            self.assertEqual(len(captions.parse_vtt(raw.encode("utf-8"))), 1)

    def test_limits_for_caption_size_and_playlist_files(self):
        self.assertEqual(captions.MAX_CAPTION_BYTES, 16 * 1024)
        lines = ["#EXTM3U"]
        for number in range(captions.MAX_PLAYLIST_FILES):
            lines.extend(["#EXTINF:6.006,", f"index_4_0_{number}.vtt"])
        parsed = captions.parse_playlist("\n".join(lines).encode("utf-8"))
        self.assertEqual(len(parsed["files"]), 12000)
        lines.extend(["#EXTINF:6.006,", "index_4_0_12000.vtt"])
        with self.assertRaises(ValueError):
            captions.parse_playlist("\n".join(lines).encode("utf-8"))

    def test_missing_log_is_reported_as_no_log(self):
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(report["no_log"], str(self.log))
        self.assertEqual(report["requests"], 0)
        self.assertEqual(origin.calls, [])

        by_vid, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertIsNone(by_vid["no_log"])

        write_log(self.log, {"m1": meeting("2026-10-07", ["52001"])})
        scheduled, _ = run_collect(FakeOrigin(live_responses("52001")), self.out,
                                   self.log, now=T0)
        self.assertIsNone(scheduled["no_log"])

    def test_hourly_outage_alerts_at_most_thrice_in_72_hours(self):
        vids = [str(60001 + index) for index in range(12)]
        write_log(self.log, {f"m{index}": meeting(f"2026-10-{index + 1:02d}", [vid])
                             for index, vid in enumerate(vids)})
        responses = {player_url(vid): http_error(player_url(vid), 500) for vid in vids}
        origin = FakeOrigin(responses)
        codes = []
        throttled = None
        printed_later = False
        for hour in range(72):
            report, _ = run_collect(origin, self.out, self.log,
                                    now=T0 + timedelta(hours=hour))
            with contextlib.redirect_stdout(io.StringIO()):
                codes.append(fetch_captions._print_summary(report))
            if report["stuck"] and not report["alert"]:
                throttled = throttled or report["stuck"][0]
            if throttled and any(f"{throttled}: stuck" in text
                                 for text in report["notices"]):
                printed_later = True
        self.assertLessEqual(codes.count(1), 3)
        self.assertGreater(codes.count(1), 0)
        self.assertIsNotNone(throttled)
        self.assertTrue(printed_later)

    def test_a_repeating_error_is_pending_once(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        origin = FakeOrigin(fixture_responses())
        original = captions._part_ok

        def boom(path):
            raise PermissionError("denied")

        captions._part_ok = boom
        try:
            for hour in (0, 6, 18):
                with contextlib.redirect_stderr(io.StringIO()):
                    report, _ = run_collect(origin, self.out, self.log,
                                            now=T0 + timedelta(hours=hour))
        finally:
            captions._part_ok = original
        self.assertFalse(report["alert"])
        self.assertEqual(report["notices"], [])
        alerts = read_json(self.out / "alerts.json")
        self.assertEqual(alerts["last_alert"], iso(T0))
        self.assertEqual(len(alerts["pending"]), 1)
        self.assertTrue(alerts["pending"][0].endswith(
            f"{VID}: unexpected error: PermissionError: denied"))

    def test_pending_keeps_the_newest_fifty(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        pending = [f"{iso(T0)} {number}: gave up" for number in range(1, 51)]
        write_json(self.out / "alerts.json", {"last_alert": iso(T0), "pending": pending})
        origin = FakeOrigin(fixture_responses())
        original = captions._part_ok

        def boom(path):
            raise PermissionError("denied")

        captions._part_ok = boom
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                report, _ = run_collect(origin, self.out, self.log,
                                        now=T0 + timedelta(hours=1))
        finally:
            captions._part_ok = original
        self.assertFalse(report["alert"])
        alerts = read_json(self.out / "alerts.json")
        self.assertEqual(len(alerts["pending"]), 50)
        self.assertEqual(alerts["pending"][:49], pending[1:])
        self.assertTrue(alerts["pending"][49].endswith(
            f"{VID}: unexpected error: PermissionError: denied"))

    def test_idle_run_flushes_pending_after_a_day(self):
        pending = [f"{iso(T0 - timedelta(hours=25))} 7: stuck"]
        write_json(self.out / "alerts.json",
                   {"last_alert": iso(T0 - timedelta(hours=24)), "pending": pending})
        origin = FakeOrigin({})
        report, _ = run_collect(origin, self.out, self.log, now=T0)
        self.assertEqual(origin.calls, [])
        self.assertTrue(report["alert"])
        self.assertEqual(report["notices"], pending)
        alerts = read_json(self.out / "alerts.json")
        self.assertEqual(alerts, {"last_alert": iso(T0), "pending": []})

    def test_idle_run_keeps_pending_before_a_day(self):
        pending = [f"{iso(T0)} 7: stuck"]
        write_json(self.out / "alerts.json",
                   {"last_alert": iso(T0 - timedelta(hours=23)), "pending": pending})
        report, _ = run_collect(FakeOrigin({}), self.out, self.log, now=T0)
        self.assertFalse(report["alert"])
        self.assertEqual(report["notices"], [])
        alerts = read_json(self.out / "alerts.json")
        self.assertEqual(alerts["pending"], pending)
        self.assertEqual(alerts["last_alert"], iso(T0 - timedelta(hours=23)))

    def test_block_alerts_at_once_and_flushes_pending(self):
        pending = [f"{iso(T0 - timedelta(hours=1))} 7: stuck"]
        write_json(self.out / "alerts.json",
                   {"last_alert": iso(T0 - timedelta(minutes=30)), "pending": pending})
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        responses = fixture_responses()
        responses[player_url(VID)] = http_error(player_url(VID), 429)
        report, _ = run_collect(FakeOrigin(responses), self.out, self.log, now=T0)
        self.assertTrue(report["blocked"])
        self.assertTrue(report["alert"])
        self.assertEqual(report["notices"][0], pending[0])
        self.assertIn(report["blocked"], "\n".join(report["notices"]))
        alerts = read_json(self.out / "alerts.json")
        self.assertEqual(alerts, {"last_alert": iso(T0), "pending": []})

    def test_skipped_run_leaves_pending_intact(self):
        pending = [f"{iso(T0)} 7: stuck"]
        write_json(self.out / "run.json", {"blocked_until": iso(T0 + timedelta(hours=23)),
                                           "blocked_reason": "HTTP 429"})
        write_json(self.out / "alerts.json", {"last_alert": None, "pending": pending})
        before = (self.out / "alerts.json").read_bytes()
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        report, _ = run_collect(FakeOrigin({}), self.out, self.log, now=T0)
        self.assertEqual(report["skipped_until"], iso(T0 + timedelta(hours=23)))
        self.assertFalse(report["alert"])
        self.assertEqual(report["notices"], [])
        self.assertEqual((self.out / "alerts.json").read_bytes(), before)

    def test_alerts_save_failure_still_alerts(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        responses = fixture_responses()
        responses[player_url(VID)] = http_error(player_url(VID), 429)
        original = captions._write_if_changed

        def refuse(path, payload):
            if Path(path).name == "alerts.json":
                raise OSError("read-only")
            return original(path, payload)

        captions._write_if_changed = refuse
        try:
            report, _ = run_collect(FakeOrigin(responses), self.out, self.log, now=T0)
        finally:
            captions._write_if_changed = original
        self.assertTrue(report["blocked"])
        self.assertTrue(report["alert"])
        self.assertTrue(report["notices"])
        self.assertFalse((self.out / "alerts.json").exists())

    def test_unreadable_alerts_file_reads_as_empty(self):
        cases = [b"not json", b"[]", b'{"last_alert": 5, "pending": "x"}',
                 b'{"last_alert": "nope", "pending": [1, "text"]}']
        for raw in cases:
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out"
                out.mkdir(parents=True)
                (out / "alerts.json").write_bytes(raw)
                log = Path(tmp) / "log.json"
                write_log(log, {"m1": meeting("2026-10-07", [VID])})
                responses = fixture_responses()
                responses[player_url(VID)] = http_error(player_url(VID), 429)
                report, _ = run_collect(FakeOrigin(responses), out, log, now=T0)
                self.assertTrue(report["alert"])
                self.assertEqual(len(report["notices"]), 1)
                self.assertIn(report["blocked"], report["notices"][0])
                alerts = read_json(out / "alerts.json")
                self.assertEqual(alerts, {"last_alert": iso(T0), "pending": []})

    def test_vids_run_never_touches_alerts_file(self):
        origin = FakeOrigin(fixture_responses())
        report, _ = run_collect(origin, self.out, self.log, now=T0, vids=[VID])
        self.assertEqual(report["complete"], [VID])
        self.assertFalse(report["alert"])
        self.assertEqual(report["notices"], [])
        self.assertFalse((self.out / "alerts.json").exists())

        write_json(self.out / "alerts.json",
                   {"last_alert": None, "pending": ["2026-10-09T12:00:00Z 1: stuck"]})
        before = (self.out / "alerts.json").read_bytes()
        failing = fixture_responses()
        failing[player_url(VID)] = http_error(player_url(VID), 500)
        report2, _ = run_collect(FakeOrigin(failing), self.out, self.log, now=T0, vids=[VID])
        self.assertTrue(report2["alert"])
        self.assertEqual(report2["notices"], [])
        self.assertEqual((self.out / "alerts.json").read_bytes(), before)

    def test_cleanup_error_on_a_recording_not_due_is_quiet(self):
        write_transcript(self.out, VID, "0123456789abcdef", T0)
        write_state(self.out, VID, {
            "status": "complete",
            "first_checked": iso(T0),
            "checked_at": iso(T0),
            "next_check": iso(T0 + timedelta(hours=24)),
            "failures": 0,
            "have": 9,
            "files": 9,
            "note": "finished",
        })
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        state_path = self.out / VID / "state.json"
        before = state_path.read_bytes()
        original = captions._cleanup_existing

        def refuse(rec_dir, source, originals):
            raise PermissionError("denied")

        captions._cleanup_existing = refuse
        try:
            report, _ = run_collect(FakeOrigin({}), self.out, self.log, now=T0)
        finally:
            captions._cleanup_existing = original
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["complete"], [])
        self.assertEqual(state_path.read_bytes(), before)

    def test_uncaptioned_streak_restarts_after_a_reached_attempt(self):
        write_log(self.log, {"m1": meeting("2026-10-07", [VID])})
        no_caps = fixture_responses()
        no_caps[MASTER] = master_with(None)
        report, _ = run_collect(FakeOrigin(no_caps), self.out, self.log, now=T0)
        self.assertEqual(report["no_captions"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["uncaptioned_since"], iso(T0))

        missing_url = BASE + f"/{VID}/45132/" + NAMES[2]
        missing = fixture_responses()
        missing[missing_url] = absent_error(missing_url)
        report, _ = run_collect(FakeOrigin(missing), self.out, self.log,
                                now=T0 + timedelta(hours=24))
        self.assertEqual(report["missing"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertIsNone(state["uncaptioned_since"])

        day8 = T0 + timedelta(days=8)
        report, _ = run_collect(FakeOrigin(no_caps), self.out, self.log, now=day8)
        self.assertEqual(report["no_captions"], [VID])
        state = read_json(self.out / VID / "state.json")
        self.assertEqual(state["uncaptioned_since"], iso(day8))
        self.assertEqual(state["next_check"], iso(day8 + timedelta(hours=24)))


if __name__ == "__main__":
    unittest.main()
    unittest.main()
