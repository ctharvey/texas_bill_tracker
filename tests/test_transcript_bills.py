"""Transcript bill links: agenda matching, referral dates, mentions, the bills lookup and the sync wiring."""
import contextlib
import ftplib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync.captions import TRANSCRIPT_FORMAT
from atlas.sync.schedule import LOG_FORMAT
from atlas.sync.transcripts import BILLS_FORMAT, publish_transcripts

import sync_ftp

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


def bill(bill_id, committee="Finance", subcommittee=""):
    entry = {"chamber": "Senate", "name": committee}
    if subcommittee:
        entry["subcommittee"] = subcommittee
    return {"id": bill_id, "committees": [entry]}


def event(code, day, text):
    return {"code": code, "date": day, "text": text}


def scheduled(day, kind="hearing"):
    if kind == "hearing":
        return event("S1", day, "Scheduled for public hearing on . . .")
    return event("S1", day, "Scheduled for formal meeting on . . .")


class PublishTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.log = self.tmp / "logs" / "hearings.json"
        self.captions = self.tmp / "captions"
        self.out = self.tmp / "live" / "transcripts"
        self.captions.mkdir(parents=True)

    def run_publish(self, public=True, **kwargs):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = publish_transcripts(self.log, self.captions, self.out, public=public, **kwargs)
        return result, stderr.getvalue()


class PublishContentTests(PublishTestCase):
    def test_posted_bills_sorted_with_first_times_and_unspoken_null(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill("SB2"), bill("SB1")]
        histories = {
            "SB2": {"events": [scheduled("2027-02-03")]},
            "SB1": {"events": [scheduled("2027-02-03")]},
        }
        write_transcript(self.captions, "123", cues=[
            cue(0, 1000, "SB 1 is posted."),
            cue(2000, 3000, ">> Nothing else here."),
        ])
        result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance", "first": 0},
            {"id": "SB2", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance", "first": None},
        ])
        self.assertEqual(page["mentions"], [[0, 0, 4, "SB1"]])
        self.assertEqual(set(result), {"public", "listed", "published", "unchanged",
                                       "removed", "invalid", "vids"})

    def test_spoken_bill_not_posted_gets_no_link(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [scheduled("2027-02-03")]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "We now take up SB 2.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance", "first": None},
        ])
        self.assertNotIn("mentions", page)

    def test_re_referred_bill_stays_with_old_hearing_not_new_committee_same_day(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-03", "Finance", videos=[video("123")]),
            make_meeting("m2", "2027-02-03", "Education", videos=[video("456")]),
        ])
        bills = [bill("SB1", "Education")]
        histories = {"SB1": {"events": [
            event("S1", "2027-01-01", "Referred to Finance"),
            scheduled("2027-02-03"),
            event("S2", "2027-02-04", "Re-referred to Education"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        write_transcript(self.captions, "456", cues=[cue(0, 1000, "Hello.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        old = read_json(self.out / "123.json")
        new = read_json(self.out / "456.json")
        self.assertEqual(old["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance", "first": 0},
        ])
        self.assertNotIn("bills", new)
        self.assertNotIn("mentions", new)

    def test_no_referral_event_falls_back_to_latest_committee(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Education", videos=[video("123")])])
        bills = [bill("SB1", "Education")]
        histories = {"SB1": {"events": [
            scheduled("2027-02-03"),
            event("S2", "2027-02-04", "Referred to Finance"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"][0]["committee"], "Education")

    def test_subcommittee_and_committee_referral_names_ignored(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill("SB1", "Education")]
        histories = {"SB1": {"events": [
            event("S1", "2027-01-01", "Referred to Finance"),
            event("S2", "2027-01-02", "Referred to subcommittee on Education"),
            event("S3", "2027-01-03", "Referred to committee on Finance"),
            scheduled("2027-02-03"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"][0]["committee"], "Finance")

    def test_same_date_later_referral_event_wins(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-03", "Finance", videos=[video("123")]),
            make_meeting("m2", "2027-02-03", "Education", videos=[video("456")]),
        ])
        bills = [bill("SB1", "Finance")]
        histories = {"SB1": {"events": [
            event("S1", "2027-02-01", "Referred to Finance"),
            event("S2", "2027-02-01", "Referred to Education"),
            scheduled("2027-02-03"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "Hello.")])
        write_transcript(self.captions, "456", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        self.assertNotIn("bills", read_json(self.out / "123.json"))
        self.assertEqual(read_json(self.out / "456.json")["bills"][0]["committee"], "Education")

    def test_cancelled_hearing_has_no_bills_or_mentions(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [
            scheduled("2027-02-03"),
            event("S2", "2027-02-03", "Meeting cancelled"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertNotIn("bills", page)
        self.assertNotIn("mentions", page)

    def test_withdrawn_notice_is_not_published(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")], withdrawn=True)])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [scheduled("2027-02-03")]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        self.assertEqual(result["vids"], [])
        self.assertFalse((self.out / "123.json").exists())

    def test_two_notices_sharing_one_recording_union_bills(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-01", "Finance", videos=[video("123")]),
            make_meeting("m2", "2027-02-03", "Education", videos=[video("123")]),
        ])
        bills = [bill("SB1", "Finance"), bill("SB2", "Education")]
        histories = {
            "SB1": {"events": [scheduled("2027-02-01")]},
            "SB2": {"events": [scheduled("2027-02-03")]},
        }
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1 and SB 2.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["meetings"], [
            {"date": "2027-02-01", "committee": "Finance"},
            {"date": "2027-02-03", "committee": "Education"},
        ])
        self.assertEqual(page["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-01",
             "committee": "Finance", "first": 0},
            {"id": "SB2", "kind": "hearing", "date": "2027-02-03",
             "committee": "Education", "first": 0},
        ])
        self.assertEqual(page["mentions"], [
            [0, 0, 4, "SB1"], [0, 9, 13, "SB2"]])

    def test_same_bill_twice_for_recording_earliest_date_wins(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-01", "Finance", videos=[video("123")]),
            make_meeting("m2", "2027-02-03", "Finance", videos=[video("123")]),
        ])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [
            scheduled("2027-02-01", "meeting"),
            scheduled("2027-02-03", "hearing"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-01",
             "committee": "Finance", "first": 0},
        ])

    def test_two_part_recording_gets_same_bills_and_own_mentions(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance",
            videos=[video("123", 1), video("124", 2)])])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [scheduled("2027-02-03")]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        write_transcript(self.captions, "124", cues=[cue(0, 1000, "Hello.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        first = read_json(self.out / "123.json")
        second = read_json(self.out / "124.json")
        self.assertEqual([entry["id"] for entry in first["bills"]], ["SB1"])
        self.assertEqual([entry["id"] for entry in second["bills"]], ["SB1"])
        self.assertEqual(first["bills"][0]["first"], 0)
        self.assertIsNone(second["bills"][0]["first"])
        self.assertIn("mentions", first)
        self.assertNotIn("mentions", second)

    def test_formal_meeting_kind(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [scheduled("2027-02-03", "meeting")]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"][0]["kind"], "meeting")

    def test_subcommittee_match_keeps_subcommittee_when_referral_matches(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Appropriations - S/C on Article III",
            videos=[video("123")])])
        bills = [bill("SB1", "Appropriations", "S/C on Article III")]
        histories = {"SB1": {"events": [
            event("S1", "2027-01-01", "Referred to Appropriations"),
            scheduled("2027-02-03"),
        ]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        page = read_json(self.out / "123.json")
        self.assertEqual(page["bills"], [
            {"id": "SB1", "kind": "hearing", "date": "2027-02-03",
             "committee": "Appropriations - S/C on Article III", "first": 0},
        ])


class MentionTests(PublishTestCase):
    def publish_text(self, text, bill_ids, cues=None):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        bills = [bill(bill_id) for bill_id in bill_ids]
        histories = {
            bill_id: {"events": [scheduled("2027-02-03")]} for bill_id in bill_ids}
        write_transcript(self.captions, "123", cues=cues or [cue(0, 1000, text)])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        return read_json(self.out / "123.json")

    def test_every_prefix_and_number_form(self):
        forms = [
            ("SB 1", "SB1"), ("S.B. 2", "SB2"), ("S. B. 3", "SB3"),
            ("Senate Bill four", "SB4"), ("Senate Bill No. 5", "SB5"),
            ("Senate Bill Number six", "SB6"),
            ("HB 7", "HB7"), ("H.B. 8", "HB8"), ("H. B. 9", "HB9"),
            ("House Bill ten", "HB10"), ("House Bill No. 11", "HB11"),
            ("House Bill Number twelve", "HB12"),
            ("SJR 13", "SJR13"), ("S.J.R. 14", "SJR14"), ("S. J. R. 15", "SJR15"),
            ("Senate Joint Resolution sixteen", "SJR16"),
            ("HJR 17", "HJR17"), ("House Joint Resolution eighteen", "HJR18"),
            ("SCR 19", "SCR19"), ("Senate Concurrent Resolution twenty", "SCR20"),
            ("HCR 21", "HCR21"), ("House Concurrent Resolution twenty-two", "HCR22"),
            ("SR 23", "SR23"), ("Senate Resolution twenty-four", "SR24"),
            ("HR 25", "HR25"), ("House Resolution twenty-six", "HR26"),
            ("S.C.R. 27", "SCR27"), ("S. R. 28", "SR28"),
            ("H.C.R. 29", "HCR29"), ("H. R. 30", "HR30"),
            ("SB 1,234", "SB1234"), ("S. B. 1,000", "SB1000"),
            ("SB thirty", "SB30"), ("SJR forty-five", "SJR45"),
            ("SB ninety-nine", "SB99"),
        ]
        cues = [cue(index * 1000, index * 1000 + 900, f">> {text}")
                for index, (text, _bill_id) in enumerate(forms)]
        page = self.publish_text("", [bill_id for _text, bill_id in forms], cues=cues)
        found = {entry[0]: entry[3] for entry in page.get("mentions", [])}
        self.assertEqual(found, {index: bill_id for index, (_text, bill_id) in enumerate(forms)})

    def test_rejections_and_special_acceptances(self):
        cases = [
            ("SB 120", ["SB12"], []),
            ("SB 120", ["SB12", "SB120"], ["SB120"]),
            ("SB 12", ["SB12", "SB120"], ["SB12"]),
            ("SB 12.", ["SB12"], ["SB12"]),
            ("SB 12.5", ["SB12"], []),
            ("SB 12-3", ["SB12"], []),
            ("SB 12 two", ["SB12"], []),
            ("SB twelve hundred", ["SB12"], []),
            ("SB twelve thousand", ["SB12"], []),
            ("House Bill two hundred", ["HB2"], []),
            ("House Bill six", ["HB6"], ["HB6"]),
            ("Senate Bill twenty one", ["SB20", "SB21"], ["SB21"]),
            ("Senate Bill twenty one", ["SB20"], []),
            ("Senate Bill twenty-one", ["SB20", "SB21"], ["SB21"]),
            ("SB 12 from the 89th Legislature", ["SB12"], []),
            ("SB 12, 89th session", ["SB12"], []),
            ("SB 12, eighty-ninth legislature", ["SB12"], []),
            ("SB 12 from 89th session", ["SB12"], []),
            ("SB 12 of the 89th Legislature", ["SB12"], []),
            ("SB 12 in the 89th Legislature", ["SB12"], []),
            ("SB 12, the 89th Legislature", ["SB12"], []),
            ("SB 12, last session", ["SB12"], []),
            ("SB 12 from the last session", ["SB12"], []),
            ("SB 12 from the 90th Legislature", ["SB12"], ["SB12"]),
            ("SB 12, 90th session", ["SB12"], ["SB12"]),
            ("SB 12. 90th Legislature", ["SB12"], ["SB12"]),
            ("SB 12, 89th Legislature SB 13", ["SB12", "SB13"], ["SB13"]),
            ("SB 12 and SB 13", ["SB12", "SB13"], ["SB12", "SB13"]),
        ]
        for text, bill_ids, expected in cases:
            with self.subTest(text=text, bill_ids=bill_ids):
                page = self.publish_text(text, bill_ids)
                self.assertEqual([entry[3] for entry in page.get("mentions", [])], expected)

    def test_oh_and_zero_continuations_give_no_link(self):
        cases = [
            ("Senate Bill one oh five", ["SB1", "SB15"]),
            ("Senate Bill one zero five", ["SB1", "SB15", "SB105"]),
            ("Senate Bill one O five", ["SB1", "SB15"]),
        ]
        for text, bill_ids in cases:
            with self.subTest(text=text):
                page = self.publish_text(text, bill_ids)
                self.assertNotIn("mentions", page)

    def test_number_split_across_paragraphs_gives_no_link(self):
        cases = [
            ("Senate Bill twenty", "one of the members asked.", ["SB20", "SB21"]),
            ("Senate Bill one", "hundred members voted.", ["SB1", "SB100"]),
        ]
        for first, second, bill_ids in cases:
            with self.subTest(first=first, second=second):
                page = self.publish_text("", bill_ids, cues=[
                    cue(0, 1000, first),
                    cue(2000, 3000, ">> " + second),
                ])
                self.assertNotIn("mentions", page)

    def test_period_ends_mention_before_next_paragraph(self):
        page = self.publish_text("", ["SB20"], cues=[
            cue(0, 1000, "Senate Bill twenty."),
            cue(2000, 3000, ">> One of the members asked."),
        ])
        self.assertEqual([(entry[0], entry[3]) for entry in page["mentions"]], [(0, "SB20")])

    def test_utf16_offsets_with_emoji_before_mention(self):
        text = "Hi \U0001F600 SB 1 and S.B. 2."
        page = self.publish_text(text, ["SB1", "SB2"])
        self.assertEqual(page["mentions"], [
            [0, 6, 10, "SB1"],
            [0, 15, 21, "SB2"],
        ])


class BillsFileTests(PublishTestCase):
    def publish_basic(self, bills=None, histories=None, **kwargs):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        if bills is None:
            bills = [bill("SB1")]
        if histories is None:
            histories = {"SB1": {"events": [scheduled("2027-02-03")]}}
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        return self.run_publish(bills=bills, histories=histories, **kwargs)

    def test_bills_lookup_rows_sorted_and_complete(self):
        write_log(self.log, [
            make_meeting("m1", "2027-02-01", "Finance",
                         videos=[video("100", 1, True), video("101")]),
            make_meeting("m2", "2027-02-03", "Finance", videos=[video("200", 2)]),
        ])
        bills = [bill("SB1")]
        histories = {"SB1": {"events": [
            scheduled("2027-02-01"),
            scheduled("2027-02-03"),
        ]}}
        write_transcript(self.captions, "100", cues=[cue(0, 1000, "Nothing.")])
        write_transcript(self.captions, "101", cues=[cue(0, 1000, "Nothing.")],
                         timing="file", duration_ms=0)
        write_transcript(self.captions, "200", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish(bills=bills, histories=histories)
        self.assertEqual(stderr, "")
        payload = read_json(self.out / "bills.json")
        self.assertEqual(payload["format"], BILLS_FORMAT)
        self.assertEqual(payload["bills"]["SB1"], [
            {"vid": "200", "date": "2027-02-03", "committee": "Finance",
             "part": 2, "audio_only": False, "timing": "exact", "first": 0},
            {"vid": "101", "date": "2027-02-01", "committee": "Finance",
             "part": None, "audio_only": False, "timing": "file", "first": None},
            {"vid": "100", "date": "2027-02-01", "committee": "Finance",
             "part": 1, "audio_only": True, "timing": "exact", "first": None},
        ])

    def test_malformed_page_bills_and_mentions_are_ignored(self):
        result, stderr = self.publish_basic()
        self.assertEqual(stderr, "")
        self.assertEqual(result["published"], 1)
        page_path = self.out / "123.json"
        page = read_json(page_path)
        page["bills"] = page["bills"] + [
            "not a dict", 7, {"id": 9},
            {"id": "SB9", "kind": "hearing", "date": "2027-02-03",
             "committee": 7, "first": None},
            {"id": "SB8", "kind": "wrong", "date": "2027-02-03",
             "committee": "Finance", "first": None},
            {"id": "SB7", "kind": "hearing", "date": "bad",
             "committee": "Finance", "first": None},
            {"id": "SB6", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance"},
            {"id": "SB5", "kind": "hearing", "date": "2027-02-03",
             "committee": "Finance", "first": "bad"},
        ]
        page["mentions"] = "not a list"
        page_path.write_text(json.dumps(page), encoding="utf-8")
        _result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        payload = read_json(self.out / "bills.json")
        self.assertEqual(sorted(payload["bills"]), ["SB1"])

    def test_page_kept_after_failed_read_stays_in_bills_json(self):
        result, stderr = self.publish_basic()
        self.assertEqual(stderr, "")
        self.assertEqual(result["published"], 1)
        kept = (self.out / "123.json").read_bytes()
        write_transcript(self.captions, "123", raw="{not json")
        second, stderr = self.run_publish(
            bills=[bill("SB1")],
            histories={"SB1": {"events": [scheduled("2027-02-03")]}})
        self.assertEqual(second["invalid"], 1)
        self.assertEqual((self.out / "123.json").read_bytes(), kept)
        self.assertTrue(stderr.splitlines())
        payload = read_json(self.out / "bills.json")
        self.assertEqual(payload["bills"]["SB1"], [{
            "vid": "123", "date": "2027-02-03", "committee": "Finance",
            "part": None, "audio_only": False, "timing": "exact", "first": 0,
        }])

    def test_second_run_unchanged(self):
        first, stderr = self.publish_basic()
        self.assertEqual(stderr, "")
        self.assertEqual(first["published"], 1)
        page_bytes = (self.out / "123.json").read_bytes()
        bills_bytes = (self.out / "bills.json").read_bytes()
        second, stderr = self.run_publish(
            bills=[bill("SB1")],
            histories={"SB1": {"events": [scheduled("2027-02-03")]}})
        self.assertEqual(stderr, "")
        self.assertEqual(second["published"], 0)
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual((self.out / "123.json").read_bytes(), page_bytes)
        self.assertEqual((self.out / "bills.json").read_bytes(), bills_bytes)

    def test_switch_off_removes_bills_json_without_counting_it_removed(self):
        result, stderr = self.publish_basic()
        self.assertEqual(stderr, "")
        self.assertTrue((self.out / "bills.json").is_file())
        switched = self.run_publish(public=False)
        self.assertEqual(switched[1], "")
        self.assertFalse((self.out / "bills.json").exists())
        self.assertFalse((self.out / "index.json").exists())
        self.assertFalse((self.out / "123.json").exists())
        self.assertEqual(switched[0]["removed"], 1)

    def test_bad_bill_input_pages_without_bills_one_stderr_line(self):
        for bills, histories in (({}, {}), ([], [])):
            with self.subTest(bills=bills, histories=histories):
                write_log(self.log, [make_meeting(
                    "m1", "2027-02-03", "Finance", videos=[video("123")])])
                write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
                result, stderr = self.run_publish(bills=bills, histories=histories)
                self.assertEqual(result["invalid"], 0)
                self.assertEqual(len(stderr.splitlines()), 1)
                page = read_json(self.out / "123.json")
                self.assertNotIn("bills", page)
                self.assertNotIn("mentions", page)

    def test_no_bill_input_keeps_links_and_rebuilds_existing_lookup(self):
        first, stderr = self.publish_basic()
        self.assertEqual(stderr, "")
        self.assertEqual(first["published"], 1)
        page_bytes = (self.out / "123.json").read_bytes()
        bills_bytes = (self.out / "bills.json").read_bytes()
        second, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual((self.out / "123.json").read_bytes(), page_bytes)
        self.assertEqual((self.out / "bills.json").read_bytes(), bills_bytes)
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "Changed text.")])
        third, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(third["published"], 1)
        page = read_json(self.out / "123.json")
        self.assertNotIn("bills", page)
        self.assertNotIn("mentions", page)
        self.assertEqual(read_json(self.out / "bills.json"),
                         {"format": BILLS_FORMAT, "bills": {}})

    def test_no_bill_input_never_creates_bills_json(self):
        write_log(self.log, [make_meeting(
            "m1", "2027-02-03", "Finance", videos=[video("123")])])
        write_transcript(self.captions, "123", cues=[cue(0, 1000, "SB 1.")])
        _result, stderr = self.run_publish()
        self.assertEqual(stderr, "")
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["123.json", "index.json"])


def transcript_counts(**overrides):
    counts = {"public": True, "listed": 1, "published": 1, "unchanged": 0,
              "removed": 0, "invalid": 0, "vids": ["123"]}
    counts.update(overrides)
    return counts


class SyncFtpTests(unittest.TestCase):
    def run_main(self, public, load_error=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        out = base / "live" / "bills.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        failures_path = base / "failures"
        snapshot = {"generated_at": STAMP, "bills": [{"id": "HB1"}]}
        calls = []

        def load(bills, histories, history_dir):
            if load_error:
                raise load_error
            histories["HB1"] = {"events": []}

        def run_publish(*args, **kwargs):
            calls.append((args, kwargs))
            return transcript_counts()

        def run_schedule(bills, histories, path, log_path, transcripts=None):
            return {"hearings": [], "meetings": [], "calendars": [], "placements": [],
                    "failed": 0, "stale_feeds": []}

        argv = ["sync_ftp.py", "--out", str(out), "--failures-file", str(failures_path)]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(ftplib, "FTP"), \
                mock.patch.object(sync_ftp, "synchronize", lambda *a: (snapshot, {"listed": 1})), \
                mock.patch.object(sync_ftp, "load_stored_histories", load), \
                mock.patch.object(sync_ftp, "sync_history", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_texts", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_documents", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_witnesses", lambda *a: {}), \
                mock.patch.object(sync_ftp, "sync_recordings",
                                  lambda *a: {"checked": True, "matched": 0, "unmatched": [],
                                              "ambiguous": [], "failed": 0, "stale": False}), \
                mock.patch.object(sync_ftp, "publish_transcripts", run_publish), \
                mock.patch.object(sync_ftp, "sync_schedule", run_schedule), \
                mock.patch.object(sync_ftp, "write_status", lambda *a: None), \
                mock.patch.object(sync_ftp.transcripts, "PUBLIC", public), \
                mock.patch.object(sync_ftp, "published_vids", lambda *a: set()), \
                mock.patch("builtins.print"):
            self.assertEqual(sync_ftp.main(), 0)
        return calls, snapshot

    def test_public_passes_bills_and_histories_when_loaded(self):
        calls, snapshot = self.run_main(True)
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(len(args), 3)
        self.assertEqual(kwargs["public"], True)
        self.assertEqual(kwargs["bills"], snapshot["bills"])
        self.assertEqual(kwargs["histories"], {"HB1": {"events": []}})
        self.assertEqual(set(kwargs), {"public", "bills", "histories"})

    def test_public_passes_neither_when_histories_not_loaded(self):
        calls, _snapshot = self.run_main(True, load_error=OSError("disk full"))
        self.assertEqual(len(calls), 1)
        _args, kwargs = calls[0]
        self.assertEqual(kwargs, {"public": True})

    def test_public_off_calls_exactly_as_before(self):
        calls, _snapshot = self.run_main(False)
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(len(args), 3)
        self.assertEqual(kwargs, {})


if __name__ == "__main__":
    unittest.main()
