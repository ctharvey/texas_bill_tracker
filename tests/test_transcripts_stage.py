"""Published hearing transcripts: paragraph building, page files, index and the launch switch."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync.captions import TRANSCRIPT_FORMAT
from atlas.sync.schedule import LOG_FORMAT
from atlas.sync.transcripts import (
    INDEX_FORMAT,
    PAGE_FORMAT,
    PUBLIC,
    paragraphs,
    publish_transcripts,
    published_vids,
)

SOURCE = "0123456789abcdef"
STAMP = "2027-02-03T00:00:00Z"


def cue(t, end, text):
    return {"t": t, "end": end, "text": text}


def write_transcript(captions, vid, cues=None, timing="exact", duration_ms=1000,
                     collected_at=STAMP, source=SOURCE, include_archive=True, raw=None):
    rec_dir = captions / vid
    rec_dir.mkdir(parents=True, exist_ok=True)
    originals = f"captions-{source}.tar.gz"
    if include_archive:
        (rec_dir / originals).write_bytes(b"archive")
    if raw is not None:
        (rec_dir / "transcript.json").write_text(raw, encoding="utf-8")
        return rec_dir
    if cues is None:
        cues = [cue(0, 1000, "Hello world.")]
    payload = {
        "format": TRANSCRIPT_FORMAT,
        "vid": vid,
        "source": source,
        "originals": originals,
        "collected_at": collected_at,
        "duration_ms": duration_ms,
        "timing": timing,
        "offset_ms": 0,
        "cues": cues,
    }
    (rec_dir / "transcript.json").write_text(json.dumps(payload), encoding="utf-8")
    return rec_dir


def write_log(path, meetings, fmt=LOG_FORMAT):
    payload = {"format": fmt, "meetings": {entry["id"]: entry for entry in meetings}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def make_meeting(meeting_id, date, committee="Finance", chamber="Senate", videos=None,
                 withdrawn=None):
    entry = {"id": meeting_id, "chamber": chamber, "committee": committee, "date": date}
    if withdrawn is not None:
        entry["withdrawn"] = withdrawn
    if videos is not None:
        entry["videos"] = videos
    return entry


def video(vid, part=0, audio_only=False):
    return {"vid": vid, "part": part, "audio_only": audio_only}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ParagraphTests(unittest.TestCase):
    def test_lines_joined_and_single_gt_is_ordinary_text(self):
        cues = [cue(10, 20, "  Hello there. \n\n  A > B  \n")]
        self.assertEqual(paragraphs(cues), [
            {"t": 10, "new": False, "text": "Hello there. A > B"},
        ])

    def test_roll_up_real_case_prints_each_sentence_once(self):
        cues = [
            cue(1492950, 1495070, ">> Cook I, David Cook.\n>> Do solemnly swear."),
            cue(1495070, 1497150, ">> Do solemnly swear.\n>> That I will faithfully execute."),
            cue(1497150, 1499230, ">> That I will faithfully execute.\n>> The duties of the office."),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 1492950, "new": True, "text": "Cook I, David Cook."},
            {"t": 1492950, "new": True, "text": "Do solemnly swear."},
            {"t": 1495070, "new": True, "text": "That I will faithfully execute."},
            {"t": 1497150, "new": True, "text": "The duties of the office."},
        ])

    def test_roll_up_only_within_100_ms_and_repeats_in_one_cue_stay(self):
        cues = [
            cue(0, 1000, "alpha\nbeta"),
            cue(1100, 2000, "beta\ngamma"),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": "alpha beta gamma"},
        ])
        cues = [
            cue(0, 1000, "alpha\nbeta"),
            cue(1101, 2000, "beta\ngamma"),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": "alpha beta beta gamma"},
        ])
        self.assertEqual(paragraphs([cue(0, 1000, "same same same")]), [
            {"t": 0, "new": False, "text": "same same same"},
        ])

    def test_dropped_cue_is_still_previous_with_its_end_and_original_lines(self):
        cues = [
            cue(0, 1000, "alpha"),
            cue(1050, 1500, "alpha"),
            cue(1600, 2000, "alpha"),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": "alpha"},
        ])
        cues = [
            cue(0, 1000, "alpha\nbeta"),
            cue(1000, 2000, "beta\ngamma"),
            cue(2000, 3000, "beta\ngamma"),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": "alpha beta gamma"},
        ])

    def test_markers_start_paragraphs_and_carry_over(self):
        cues = [
            cue(100, 200, ">> First."),
            cue(200, 300, "More first. >> Second."),
            cue(300, 400, ">>"),
            cue(400, 500, "Third."),
            cue(500, 600, ">>> Fourth. A > B."),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 100, "new": True, "text": "First. More first."},
            {"t": 200, "new": True, "text": "Second."},
            {"t": 400, "new": True, "text": "Third."},
            {"t": 500, "new": True, "text": "Fourth. A > B."},
        ])
        cues = [
            cue(0, 10, "End here. >>"),
            cue(20, 30, "Later."),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": "End here."},
            {"t": 20, "new": True, "text": "Later."},
        ])

    def test_gap_break_needs_sentence_end_and_4000_ms(self):
        two = [
            cue(0, 1000, "Hello world."),
            cue(5000, 6000, "Next."),
        ]
        self.assertEqual(paragraphs(two), [
            {"t": 0, "new": False, "text": "Hello world."},
            {"t": 5000, "new": False, "text": "Next."},
        ])
        short = [
            cue(0, 1000, "Hello world."),
            cue(4999, 6000, "Next."),
        ]
        self.assertEqual(paragraphs(short), [
            {"t": 0, "new": False, "text": "Hello world. Next."},
        ])
        not_sentence = [
            cue(0, 1000, "Hello world"),
            cue(6000, 7000, "Next."),
        ]
        self.assertEqual(paragraphs(not_sentence), [
            {"t": 0, "new": False, "text": "Hello world Next."},
        ])

    def test_sentence_end_may_be_followed_by_a_quote(self):
        endings = [
            'He said "yes."',
            "He said 'yes.'",
            "He said \u201cyes.\u201d",
            "He said \u2018yes.\u2019",
        ]
        for ending in endings:
            with self.subTest(ending=ending):
                cues = [cue(0, 1000, ending), cue(5000, 6000, "Next.")]
                self.assertEqual([item["text"] for item in paragraphs(cues)],
                                 [ending, "Next."])
        comma = [cue(0, 1000, "Hello,"), cue(6000, 7000, "Next.")]
        self.assertEqual(paragraphs(comma), [
            {"t": 0, "new": False, "text": "Hello, Next."},
        ])

    def test_soft_break_at_600_characters(self):
        text_600 = "a" * 599 + "."
        text_599 = "a" * 598 + "."
        cues = [cue(0, 1000, text_600), cue(1000, 2000, "More.")]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": text_600},
            {"t": 1000, "new": False, "text": "More."},
        ])
        cues = [cue(0, 1000, text_599), cue(1000, 2000, "More.")]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": text_599 + " More."},
        ])

    def test_hard_break_at_1200_characters(self):
        first = "a" * 700
        cues = [cue(0, 1000, first), cue(1000, 2000, "b" * 500)]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": first},
            {"t": 1000, "new": False, "text": "b" * 500},
        ])
        cues = [cue(0, 1000, first), cue(1000, 2000, "b" * 499)]
        self.assertEqual(paragraphs(cues), [
            {"t": 0, "new": False, "text": first + " " + "b" * 499},
        ])

    def test_paragraph_time_is_the_cue_holding_its_first_words(self):
        cues = [
            cue(100, 200, ">>"),
            cue(5000, 6000, "Start."),
            cue(6000, 7000, ">> Next."),
        ]
        self.assertEqual(paragraphs(cues), [
            {"t": 5000, "new": True, "text": "Start."},
            {"t": 6000, "new": True, "text": "Next."},
        ])

    def test_malformed_cues_raise_value_error(self):
        bad = [
            None, 5, "x", [],
            {},
            {"end": 1, "text": "x"},
            {"t": -1, "end": 1, "text": "x"},
            {"t": True, "end": 1, "text": "x"},
            {"t": 1.5, "end": 2, "text": "x"},
            {"t": "0", "end": 1, "text": "x"},
            {"t": 0, "text": "x"},
            {"t": 0, "end": None, "text": "x"},
            {"t": 0, "end": "1", "text": "x"},
            {"t": 0, "end": True, "text": "x"},
            {"t": 0, "end": -1, "text": "x"},
            {"t": 0, "end": 1},
            {"t": 0, "end": 1, "text": None},
            {"t": 0, "end": 1, "text": 7},
        ]
        for item in bad:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    paragraphs([item])
        with self.assertRaises(ValueError):
            paragraphs(None)


class PublishTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.log = self.tmp / "logs" / "hearings.json"
        self.captions = self.tmp / "captions"
        self.out = self.tmp / "live" / "transcripts"
        self.captions.mkdir(parents=True)

    def run_publish(self, public=True):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = publish_transcripts(self.log, self.captions, self.out, public=public)
        return result, stderr.getvalue()


class PublishContentTests(PublishTestCase):
    def test_publishes_page_and_index(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123", 1, True)])])
        write_transcript(self.captions, "123", cues=[cue(0, 500, "Hello.")],
                         timing="file", duration_ms=0, collected_at="2027-02-03T01:02:03Z")
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(result, {
            "public": True, "listed": 1, "published": 1, "unchanged": 0,
            "removed": 0, "invalid": 0, "vids": ["123"],
        })
        page = read_json(self.out / "123.json")
        self.assertEqual(page, {
            "format": PAGE_FORMAT,
            "vid": "123",
            "meetings": [{"date": "2027-02-03", "committee": "Finance"}],
            "part": 1,
            "audio_only": True,
            "timing": "file",
            "duration_ms": 0,
            "collected_at": "2027-02-03T01:02:03Z",
            "paragraphs": [{"t": 0, "new": False, "text": "Hello."}],
        })
        index = read_json(self.out / "index.json")
        self.assertEqual(index, {
            "format": INDEX_FORMAT,
            "transcripts": [{
                "vid": "123",
                "meetings": [{"date": "2027-02-03", "committee": "Finance"}],
                "part": 1,
                "audio_only": True,
                "duration_ms": 0,
            }],
        })

    def test_meeting_filters_unique_sorted_and_hostile_vids(self):
        hostile = [
            "not a dict", None, 42,
            {"vid": 123}, {"vid": ""}, {"vid": "1234567890"}, {"vid": "12a"},
            {"vid": "\u0661\u0662\u0663"}, {"vid": "123\n"}, {"other": "x"},
        ]
        write_log(self.log, [
            make_meeting("m1", "2027-02-03", "Finance", videos=[
                video("123", 0, True), video("456", 0, False)] + hostile),
            make_meeting("m2", "2027-02-01", "Education", videos=[video("123", 0, True)]),
            make_meeting("m3", "2027-02-04", "Finance", videos=[video("999")],
                         withdrawn=True),
            make_meeting("m4", "2027-02-05", "House", chamber="House",
                         videos=[video("888")]),
            make_meeting("m5", "not-a-date", "Finance", videos=[video("777")]),
            make_meeting("m6", "2027-02-06", "Finance", videos=[video("666")],
                         withdrawn=False),
        ])
        for vid in ("123", "456", "999", "888", "777", "666"):
            write_transcript(self.captions, vid, cues=[cue(0, 10, f"Text {vid}.")])
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(result["published"], 3)
        self.assertEqual(result["listed"], 3)
        self.assertEqual(result["vids"], ["123", "456", "666"])
        self.assertEqual(read_json(self.out / "123.json")["meetings"], [
            {"date": "2027-02-01", "committee": "Education"},
            {"date": "2027-02-03", "committee": "Finance"},
        ])
        self.assertTrue(read_json(self.out / "123.json")["audio_only"])
        self.assertEqual(read_json(self.out / "456.json")["meetings"], [
            {"date": "2027-02-03", "committee": "Finance"},
        ])
        for vid in ("999", "888", "777"):
            self.assertFalse((self.out / f"{vid}.json").exists())

    def test_shared_recording_on_two_notices_and_two_parts_stay_separate(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-01", "Education", videos=[
                video("123", 2, True), video("100", 1), video("101", 2),
                video("102", 1), video("103", 1)]),
            make_meeting("m2", "2027-02-03", "Finance", videos=[
                video("123", 2, True), video("102", 2)]),
        ])
        for vid in ("123", "100", "101", "102", "103"):
            write_transcript(self.captions, vid, cues=[cue(0, 10, f"Text {vid}.")])
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(result["vids"], ["100", "101", "102", "103", "123"])
        shared = read_json(self.out / "123.json")
        self.assertEqual(shared["meetings"], [
            {"date": "2027-02-01", "committee": "Education"},
            {"date": "2027-02-03", "committee": "Finance"},
        ])
        self.assertEqual(shared["part"], 2)
        self.assertTrue(shared["audio_only"])
        self.assertEqual(read_json(self.out / "100.json")["part"], 1)
        self.assertEqual(read_json(self.out / "101.json")["part"], 2)
        self.assertIsNone(read_json(self.out / "102.json")["part"])
        self.assertEqual(read_json(self.out / "103.json")["part"], 1)
        for vid in ("100", "101", "102", "103", "123"):
            self.assertEqual(read_json(self.out / f"{vid}.json")["paragraphs"][0]["text"],
                             f"Text {vid}.")

    def test_replaced_transcript_or_changed_meeting_rewrites_page(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        write_transcript(self.captions, "123", cues=[cue(0, 10, "First.")])
        first, _ = self.run_publish()
        self.assertEqual(first["published"], 1)
        second, _ = self.run_publish()
        self.assertEqual(second["published"], 0)
        self.assertEqual(second["unchanged"], 1)
        page_before = (self.out / "123.json").read_bytes()
        self.assertEqual((self.out / "123.json").read_bytes(), page_before)
        write_transcript(self.captions, "123", cues=[cue(0, 10, "Changed.")],
                         duration_ms=2000, collected_at="2027-02-04T00:00:00Z")
        third, _ = self.run_publish()
        self.assertEqual(third["published"], 1)
        self.assertEqual(third["unchanged"], 0)
        page = read_json(self.out / "123.json")
        self.assertEqual(page["paragraphs"][0]["text"], "Changed.")
        self.assertEqual(page["duration_ms"], 2000)
        write_log(self.log, [make_meeting(
            "m1", "2027-02-05", "Education", videos=[video("123")])])
        fourth, _ = self.run_publish()
        self.assertEqual(fourth["published"], 1)
        self.assertEqual(fourth["unchanged"], 0)
        self.assertEqual(read_json(self.out / "123.json")["meetings"], [
            {"date": "2027-02-05", "committee": "Education"},
        ])

    def test_no_transcript_keeps_published_copy_and_lists_it(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123"), video("456")])])
        write_transcript(self.captions, "123", cues=[cue(0, 10, "Kept.")])
        first, _ = self.run_publish()
        self.assertEqual(first["published"], 1)
        self.assertEqual(first["vids"], ["123"])
        kept = (self.out / "123.json").read_bytes()
        (self.captions / "123" / "transcript.json").unlink()
        second, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(second["published"], 0)
        self.assertEqual(second["invalid"], 0)
        self.assertEqual(second["listed"], 1)
        self.assertEqual(second["vids"], ["123"])
        self.assertEqual((self.out / "123.json").read_bytes(), kept)
        self.assertFalse((self.out / "456.json").exists())
        self.assertEqual([entry["vid"] for entry in
                          read_json(self.out / "index.json")["transcripts"]], ["123"])

    def test_invalid_transcripts_are_counted_kept_and_do_not_block_others(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("101")])])
        write_transcript(self.captions, "101", cues=[cue(0, 10, "Old copy.")])
        first, _ = self.run_publish()
        self.assertEqual(first["published"], 1)
        kept = (self.out / "101.json").read_bytes()
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance",
            videos=[video(vid) for vid in
                    ("100", "101", "102", "103", "104", "105", "106", "107")])])
        write_transcript(self.captions, "100", cues=[cue(0, 10, "Valid one.")])
        write_transcript(self.captions, "101", raw="{not json")
        write_transcript(self.captions, "102", timing="weird")
        write_transcript(self.captions, "103", duration_ms=-5)
        write_transcript(self.captions, "104",
                         cues=[{"t": True, "end": 10, "text": "bad"}])
        write_transcript(self.captions, "105", cues=[])
        write_transcript(self.captions, "107", cues=[cue(0, 10, "Also valid.")])
        result, stderr = self.run_publish()
        self.assertEqual(result["invalid"], 5)
        self.assertEqual(result["published"], 2)
        self.assertEqual(result["listed"], 3)
        self.assertEqual(result["vids"], ["100", "101", "107"])
        lines = stderr.splitlines()
        self.assertEqual(len(lines), 5)
        for vid in ("101", "102", "103", "104", "105"):
            self.assertTrue(any(vid in line for line in lines), vid)
        self.assertEqual((self.out / "101.json").read_bytes(), kept)
        self.assertEqual(read_json(self.out / "100.json")["paragraphs"][0]["text"],
                         "Valid one.")
        self.assertEqual(read_json(self.out / "107.json")["paragraphs"][0]["text"],
                         "Also valid.")
        self.assertFalse((self.out / "106.json").exists())
        self.assertFalse((self.out / "102.json").exists())

    def test_detached_recording_is_deleted_after_index_is_written(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-03", "Finance", videos=[video("123")]),
            make_meeting("m2", "2027-02-04", "Finance", videos=[video("456")]),
        ])
        write_transcript(self.captions, "123", cues=[cue(0, 10, "One.")])
        write_transcript(self.captions, "456", cues=[cue(0, 10, "Two.")])
        first, _ = self.run_publish()
        self.assertEqual(first["vids"], ["123", "456"])
        write_log(self.log, [
            make_meeting("m1", "2027-02-03", "Finance", videos=[video("123")],
                         withdrawn=True),
            make_meeting("m2", "2027-02-04", "Finance", videos=[video("456")]),
        ])
        second, _ = self.run_publish()
        self.assertEqual(second["removed"], 1)
        self.assertEqual(second["published"], 0)
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual(second["listed"], 1)
        self.assertEqual(second["vids"], ["456"])
        self.assertFalse((self.out / "123.json").exists())
        self.assertTrue((self.out / "456.json").exists())
        self.assertEqual([entry["vid"] for entry in
                          read_json(self.out / "index.json")["transcripts"]], ["456"])

    def test_index_order_newest_date_then_committee_part_vid(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-05", "Education",
                         videos=[video("101"), video("102", 2), video("103", 1)]),
            make_meeting("m2", "2027-02-05", "Finance", videos=[video("104")]),
            make_meeting("m3", "2027-02-01", "Finance",
                         videos=[video("105"), video("106")]),
            make_meeting("m4", "2027-02-06", "Energy", videos=[video("106")]),
        ])
        for vid in ("101", "102", "103", "104", "105", "106"):
            write_transcript(self.captions, vid, cues=[cue(0, 10, f"Text {vid}.")])
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        index = read_json(self.out / "index.json")
        self.assertEqual([entry["vid"] for entry in index["transcripts"]],
                         ["106", "101", "103", "102", "104", "105"])
        self.assertEqual(result["vids"], ["101", "102", "103", "104", "105", "106"])
        self.assertEqual(index["transcripts"][0]["meetings"], [
            {"date": "2027-02-01", "committee": "Finance"},
            {"date": "2027-02-06", "committee": "Energy"},
        ])

    def test_index_lists_kept_copies_and_skips_corrupt_ones(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance",
            videos=[video(vid) for vid in ("100", "200", "300", "400")])])
        write_transcript(self.captions, "100", cues=[cue(0, 10, "New.")])
        self.out.mkdir(parents=True)
        kept = {
            "format": PAGE_FORMAT,
            "vid": "200",
            "meetings": [{"date": "2027-01-01", "committee": "Saved"}],
            "part": None,
            "audio_only": True,
            "timing": "exact",
            "duration_ms": 1234,
            "collected_at": STAMP,
            "paragraphs": [{"t": 0, "new": False, "text": "Saved."}],
        }
        (self.out / "200.json").write_text(json.dumps(kept), encoding="utf-8")
        (self.out / "300.json").write_text("not json", encoding="utf-8")
        (self.out / "400.json").write_text(json.dumps({
            "format": "wrong", "vid": "400", "meetings": []}), encoding="utf-8")
        detached = dict(kept, vid="500")
        (self.out / "500.json").write_text(json.dumps(detached), encoding="utf-8")
        before = (self.out / "200.json").read_bytes()
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(result["published"], 1)
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["listed"], 2)
        self.assertEqual(result["vids"], ["100", "200"])
        index = read_json(self.out / "index.json")
        self.assertEqual(index["transcripts"], [
            {"vid": "100", "meetings": [{"date": "2027-02-03", "committee": "Finance"}],
             "part": None, "audio_only": False, "duration_ms": 1000},
            {"vid": "200", "meetings": [{"date": "2027-01-01", "committee": "Saved"}],
             "part": None, "audio_only": True, "duration_ms": 1234},
        ])
        self.assertEqual((self.out / "200.json").read_bytes(), before)
        self.assertTrue((self.out / "300.json").exists())
        self.assertTrue((self.out / "400.json").exists())
        self.assertFalse((self.out / "500.json").exists())

    def test_empty_index_is_still_written(self):
        write_log(self.log, [])
        result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(result["listed"], 0)
        self.assertEqual(result["vids"], [])
        self.assertEqual(read_json(self.out / "index.json"), {
            "format": INDEX_FORMAT, "transcripts": [],
        })
        self.assertTrue(self.out.is_dir())


class SwitchAndFaultTests(PublishTestCase):
    def test_switch_off_removes_only_direct_digits_json_and_reads_nothing(self):
        self.out.mkdir(parents=True)
        (self.out / "index.json").write_text("{}", encoding="utf-8")
        (self.out / "123.json").write_text("{}", encoding="utf-8")
        (self.out / "456.json").write_text("{}", encoding="utf-8")
        (self.out / "1234567890.json").write_text("{}", encoding="utf-8")
        (self.out / "notes.json").write_text("{}", encoding="utf-8")
        (self.out / "123.txt").write_text("keep", encoding="utf-8")
        (self.out / "123.json.tmp").write_text("keep", encoding="utf-8")
        sub = self.out / "sub"
        sub.mkdir()
        (sub / "789.json").write_text("{}", encoding="utf-8")
        folder = self.out / "321.json"
        folder.mkdir()
        (folder / "inside.txt").write_text("keep", encoding="utf-8")
        missing_log = self.tmp / "none" / "hearings.json"
        missing_caps = self.tmp / "none-captions"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = publish_transcripts(missing_log, missing_caps, self.out, public=False)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(result, {
            "public": False, "listed": 0, "published": 0, "unchanged": 0,
            "removed": 3, "invalid": 0, "vids": [],
        })
        self.assertFalse((self.out / "index.json").exists())
        for name in ("123.json", "456.json", "1234567890.json"):
            self.assertFalse((self.out / name).exists())
        for name in ("notes.json", "123.txt", "123.json.tmp"):
            self.assertTrue((self.out / name).exists())
        self.assertTrue((sub / "789.json").exists())
        self.assertTrue(folder.is_dir())
        self.assertTrue((folder / "inside.txt").exists())
        missing_out = self.tmp / "missing-out"
        result = publish_transcripts(missing_log, missing_caps, missing_out, public=False)
        self.assertEqual(result["removed"], 0)
        self.assertFalse(missing_out.exists())

    def test_ships_switched_off_by_default(self):
        self.assertFalse(PUBLIC)
        self.out.mkdir(parents=True)
        (self.out / "index.json").write_text("{}", encoding="utf-8")
        (self.out / "123.json").write_text("{}", encoding="utf-8")
        result = publish_transcripts(self.tmp / "no-log", self.tmp / "no-caps", self.out)
        self.assertEqual(result["removed"], 1)
        self.assertFalse((self.out / "index.json").exists())
        self.assertFalse((self.out / "123.json").exists())

    def test_missing_or_bad_log_raises_and_leaves_published_files_alone(self):
        self.out.mkdir(parents=True)
        page = self.out / "123.json"
        index = self.out / "index.json"
        page.write_text("old page", encoding="utf-8")
        index.write_text("old index", encoding="utf-8")
        cases = [
            None,
            "not json",
            json.dumps({"format": "wrong", "meetings": {}}),
            json.dumps({"format": LOG_FORMAT, "meetings": []}),
        ]
        for contents in cases:
            with self.subTest(contents=contents):
                if contents is None:
                    if self.log.exists():
                        self.log.unlink()
                else:
                    self.log.parent.mkdir(parents=True, exist_ok=True)
                    self.log.write_text(contents, encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    publish_transcripts(self.log, self.captions, self.out, public=True)
                self.assertEqual(page.read_text(encoding="utf-8"), "old page")
                self.assertEqual(index.read_text(encoding="utf-8"), "old index")

    def test_missing_or_unreadable_captions_folder_raises_and_changes_nothing(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        self.out.mkdir(parents=True)
        page = self.out / "123.json"
        index = self.out / "index.json"
        page.write_text("old page", encoding="utf-8")
        index.write_text("old index", encoding="utf-8")
        with self.assertRaises(OSError):
            publish_transcripts(self.log, self.tmp / "missing-captions", self.out,
                                public=True)
        self.assertEqual(page.read_text(encoding="utf-8"), "old page")
        self.assertEqual(index.read_text(encoding="utf-8"), "old index")
        file_caps = self.tmp / "not-a-dir"
        file_caps.write_text("x", encoding="utf-8")
        with self.assertRaises(OSError):
            publish_transcripts(self.log, file_caps, self.out, public=True)
        self.assertEqual(page.read_text(encoding="utf-8"), "old page")

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "POSIX permissions required")
    def test_unreadable_captions_folder_raises_posix(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        write_transcript(self.captions, "123")
        first, _ = self.run_publish()
        self.assertEqual(first["published"], 1)
        page = (self.out / "123.json").read_bytes()
        index = (self.out / "index.json").read_bytes()
        self.addCleanup(os.chmod, self.captions, 0o700)
        os.chmod(self.captions, 0)
        with self.assertRaises(PermissionError):
            publish_transcripts(self.log, self.captions, self.out, public=True)
        self.assertEqual((self.out / "123.json").read_bytes(), page)
        self.assertEqual((self.out / "index.json").read_bytes(), index)
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["123.json", "index.json"])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "POSIX permissions required")
    def test_unreadable_vid_folder_counts_invalid_posix(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("100"), video("200")])])
        write_transcript(self.captions, "100", cues=[cue(0, 10, "Fine.")])
        rec_dir = write_transcript(self.captions, "200", cues=[cue(0, 10, "Hidden.")])
        self.addCleanup(os.chmod, rec_dir, 0o700)
        os.chmod(rec_dir, 0)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = publish_transcripts(self.log, self.captions, self.out, public=True)
        self.assertEqual(result["invalid"], 1)
        self.assertEqual(result["published"], 1)
        self.assertEqual(result["vids"], ["100"])
        self.assertIn("200", stderr.getvalue())
        self.assertFalse((self.out / "200.json").exists())

    @unittest.skipIf(os.name == "nt", "POSIX permission bits required")
    def test_modes_are_0644_and_out_dir_0755_under_restrictive_umask(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        write_transcript(self.captions, "123")
        old_umask = os.umask(0o077)
        try:
            result, _ = self.run_publish()
        finally:
            os.umask(old_umask)
        self.assertEqual(result["published"], 1)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o755)
        page = self.out / "123.json"
        index = self.out / "index.json"
        self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(index.stat().st_mode), 0o644)
        os.chmod(page, 0o600)
        os.chmod(index, 0o600)
        second, _ = self.run_publish()
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual(second["published"], 0)
        self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(index.stat().st_mode), 0o644)


class PublishedVidsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.out = self.tmp / "out"

    def test_published_vids_reads_the_index(self):
        self.assertEqual(published_vids(self.out), set())
        self.out.mkdir()
        (self.out / "index.json").write_text("not json", encoding="utf-8")
        self.assertEqual(published_vids(self.out), set())
        (self.out / "index.json").write_text(json.dumps({
            "format": "wrong", "transcripts": [{"vid": "123"}],
        }), encoding="utf-8")
        self.assertEqual(published_vids(self.out), set())
        (self.out / "index.json").write_text(json.dumps({
            "format": INDEX_FORMAT,
            "transcripts": [{"vid": "123"}, {"vid": "456"}, "bad", {"vid": 7},
                            {"vid": "123"}],
        }), encoding="utf-8")
        self.assertEqual(published_vids(self.out), {"123", "456"})

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "POSIX permissions required")
    def test_published_vids_unreadable_index_is_empty(self):
        self.out.mkdir()
        index = self.out / "index.json"
        index.write_text(json.dumps({"format": INDEX_FORMAT, "transcripts": []}),
                         encoding="utf-8")
        self.addCleanup(os.chmod, index, 0o600)
        os.chmod(index, 0)
        self.assertEqual(published_vids(self.out), set())


if __name__ == "__main__":
    unittest.main()
