import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from atlas.sync.captions import (  # noqa: E402
    join_cues,
    parse_master,
    parse_player,
    parse_playlist,
    parse_vtt,
)

CAPTIONS = Path(__file__).resolve().parent / "fixtures" / "senate-captions"
VID = "22859"
BASE = "https://dattbya41tgue.cloudfront.net"
SOURCE = BASE + "/22859/45132/index.m3u8"


def stamp(ms):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def vtt(*cues):
    """Caption file bytes from (start, end, text) cues."""
    body = "".join(f"{stamp(start)} --> {stamp(end)}\n{text}\n\n"
                   for start, end, text in cues)
    return ("WEBVTT\n\n" + body).encode("utf-8")


def caption_file(*cues):
    return parse_vtt(vtt(*cues))


def player_page(data_src, vid=VID, live="0", attrs=""):
    tag = (f'<video {attrs}id="my-video" data-src="{data_src}" data-live="{live}"></video>')
    return f"<!DOCTYPE html><html><body>{tag}</body></html>".encode("utf-8")


class RealCaptions(unittest.TestCase):
    def test_fixture_transcript(self):
        player = parse_player((CAPTIONS / "player-22859.html").read_bytes(), VID)
        self.assertEqual(player, {"master": SOURCE, "live": False})
        self.assertEqual(parse_master((CAPTIONS / "index.m3u8").read_bytes()),
                         "index_4_0.m3u8")
        playlist = parse_playlist((CAPTIONS / "index_4_0.m3u8").read_bytes())
        names = [f"index_4_0_{number}.vtt" for number in range(352, 361)]
        self.assertEqual(playlist, {"files": names, "durations": [6006] * 9, "ended": True})
        files = [parse_vtt((CAPTIONS / name).read_bytes()) for name in names]
        self.assertEqual(files[0], [{"start": 2193933, "end": 2194490,
                                     "text": ">> Will turn her mic on.\n"
                                             "The Senate Committee on Education is now"}])
        joined = join_cues(files, playlist["durations"])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], 2188484)
        cues = joined["cues"]
        self.assertEqual(cues[0]["t"], 5449)
        self.assertEqual(cues[0]["end"], 10129)
        hits = [cue for cue in cues if "Will turn her mic on" in cue["text"]]
        self.assertEqual(len(hits), 1)
        for first, second in zip(cues, cues[1:]):
            self.assertFalse(first["text"] == second["text"] and first["end"] == second["t"])
        for cue in cues:
            self.assertGreaterEqual(cue["t"], 0)
            self.assertGreaterEqual(cue["end"], cue["t"])
            self.assertNotIn("\n\n", cue["text"])


class PlayerTests(unittest.TestCase):
    def test_master_and_live_flag(self):
        self.assertEqual(parse_player(player_page(SOURCE), VID),
                         {"master": SOURCE, "live": False})
        self.assertEqual(parse_player(player_page(SOURCE, live="1"), VID),
                         {"master": SOURCE, "live": True})
        older = BASE + "/22859/index.m3u8"
        self.assertEqual(parse_player(player_page(older, live="1"), VID),
                         {"master": older, "live": True})

    def test_quoted_angles_and_entities(self):
        page = player_page(SOURCE, attrs='title="a > b" data-note="x > y" ')
        self.assertEqual(parse_player(page, VID)["master"], SOURCE)
        escaped = player_page(BASE + "/22859/45132/index&#46;m3u8")
        self.assertEqual(parse_player(escaped, VID)["master"], SOURCE)

    def test_rejects_unusable_sources(self):
        sources = [
            "http://dattbya41tgue.cloudfront.net/22859/45132/index.m3u8",
            "https://evil.example/22859/45132/index.m3u8",
            "https://x.cloudfront.net.evil.com/22859/45132/index.m3u8",
            "https://user@dattbya41tgue.cloudfront.net/22859/45132/index.m3u8",
            "https://dattbya41tgue.cloudfront.net:443/22859/45132/index.m3u8",
            "https://dattbya41tgue.cloudfront.net/22859/45132/index.m3u8?x=1",
            "https://dattbya41tgue.cloudfront.net/22859/45132/index.m3u8#part",
            "https://dattbya41tgue.cloudfront.net/22860/45132/index.m3u8",
            "https://dattbya41tgue.cloudfront.net/22859/../45132/index.m3u8",
            "https://dattbya41tgue.cloudfront.net/22859/45132/",
            "https://dattbya41tgue.cloudfront.net/22859/45132/index.m3u8/more",
            "https://dattbya41tgue.cloudfront.net/22859/45132/index.m3u8 ",
            "",
        ]
        for source in sources:
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    parse_player(player_page(source), VID)

    def test_rejects_bad_ids_and_pages(self):
        with self.assertRaises(ValueError):
            parse_player(player_page(SOURCE), "2285901234")
        with self.assertRaises(ValueError):
            parse_player(player_page(SOURCE), "2285a")
        with self.assertRaises(ValueError):
            parse_player(b"<html><body><p>no player here</p></body></html>", VID)
        with self.assertRaises(ValueError):
            parse_player(b'<video id="my-video" data-live="0"></video>', VID)
        with self.assertRaises(ValueError):
            parse_player(f'<video id="other" data-src="{SOURCE}"></video>'.encode("utf-8"), VID)


class MasterTests(unittest.TestCase):
    def test_english_track_with_quoted_comma(self):
        raw = (b"#EXTM3U\n"
               b'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English, US",'
               b'LANGUAGE="en",URI="index_4_0.m3u8"\n')
        self.assertEqual(parse_master(raw), "index_4_0.m3u8")

    def test_english_region(self):
        raw = (b"#EXTM3U\n"
               b'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",LANGUAGE="en-US",'
               b'URI="index_4_0.m3u8"\n')
        self.assertEqual(parse_master(raw), "index_4_0.m3u8")

    def test_no_english_track(self):
        raw = (b"#EXTM3U\n"
               b'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",LANGUAGE="en",URI="audio.m3u8"\n'
               b'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Spanish, Latin",'
               b'LANGUAGE="es",URI="index_5_0.m3u8"\n'
               b'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",LANGUAGE="eng",'
               b'URI="index_6_0.m3u8"\n')
        self.assertIsNone(parse_master(raw))
        self.assertIsNone(parse_master(b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex_1.m3u8\n"))

    def test_rejects_unusable_masters(self):
        cases = [
            b'index_4_0.m3u8\n',
            b'#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",URI="index_4_0.m3u8"\n',
            b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en"\n',
            b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",URI=""\n',
            b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",'
            b'URI="https://dattbya41tgue.cloudfront.net/22859/index_4_0.m3u8"\n',
            b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",URI="../index_4_0.m3u8"\n',
            b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,LANGUAGE="en",URI="sub/index_4_0.m3u8"\n',
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_master(raw)


class PlaylistTests(unittest.TestCase):
    def test_lists_files_and_durations(self):
        raw = (b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n"
               b"#EXT-X-PROGRAM-DATE-TIME:2026-10-07T09:00:00.000-05:00\n"
               b"#EXTINF:6.006,\nindex_4_0_352.vtt\n"
               b"#EXTINF:0.001,some title\nindex_4_0_353.vtt\n")
        self.assertEqual(parse_playlist(raw),
                         {"files": ["index_4_0_352.vtt", "index_4_0_353.vtt"],
                          "durations": [6006, 1], "ended": False})

    def test_empty_playlist(self):
        self.assertEqual(parse_playlist(b"#EXTM3U\n"),
                         {"files": [], "durations": [], "ended": False})

    def test_rejects_bad_names(self):
        names = ["../x.vtt", "https://dattbya41tgue.cloudfront.net/x.vtt", "/x.vtt",
                 "index_4_0_352.VTT", "index_4_0_352.vtt?x=1", "index_4_0_352.mp4",
                 "index..vtt", "index_4_0_352.vtt#frag"]
        for name in names:
            raw = f"#EXTM3U\n#EXTINF:6.006,\n{name}\n".encode("utf-8")
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    parse_playlist(raw)

    def test_rejects_bad_structure(self):
        cases = [
            b"index_4_0_352.vtt\n",
            b"#EXTM3U\nindex_4_0_352.vtt\n",
            b"#EXTM3U\n#EXTINF:6.006,\nindex_4_0_352.vtt\n"
            b"#EXTINF:6.006,\nindex_4_0_352.vtt\n",
            b"#EXTM3U\n#EXTINF:6.006,\n#EXTINF:6.006,\nindex_4_0_352.vtt\n",
            b"#EXTM3U\n#EXTINF:6.006,\n",
            b"#EXTM3U\n#EXTINF:6.006,\n#EXT-X-ENDLIST\n",
            b"#EXTM3U\n#EXT-X-ENDLIST\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_playlist(raw)

    def test_rejects_bad_durations(self):
        values = ["nan", "NaN", "inf", "-inf", "Infinity", "-1", "0", "0.0004",
                  "abc", "", "6.006x", "1e1000000x"]
        for value in values:
            raw = f"#EXTM3U\n#EXTINF:{value},\nindex_4_0_352.vtt\n".encode("utf-8")
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_playlist(raw)

    def test_rejects_exponent_durations(self):
        for value in ["1e1000000", "1e3", "1E3"]:
            raw = f"#EXTM3U\n#EXTINF:{value},\nindex_4_0_352.vtt\n".encode("utf-8")
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_playlist(raw)

    def test_rejects_unknown_layouts(self):
        tags = ["#EXT-X-DISCONTINUITY", "#EXT-X-BYTERANGE:100@0", "#EXT-X-GAP",
                "#EXT-X-KEY:METHOD=NONE", '#EXT-X-MAP:URI="init.mp4"']
        for tag in tags:
            raw = f"#EXTM3U\n{tag}\n#EXTINF:6.006,\nindex_4_0_352.vtt\n".encode("utf-8")
            with self.subTest(tag=tag):
                with self.assertRaises(ValueError):
                    parse_playlist(raw)

    def test_file_limit(self):
        lines = ["#EXTM3U"]
        for number in range(12000):
            lines.append("#EXTINF:6.006,")
            lines.append(f"index_4_0_{number}.vtt")
        parsed = parse_playlist("\n".join(lines).encode("utf-8"))
        self.assertEqual(len(parsed["files"]), 12000)
        lines.extend(["#EXTINF:6.006,", "index_4_0_12000.vtt"])
        with self.assertRaises(ValueError):
            parse_playlist("\n".join(lines).encode("utf-8"))


class VttTests(unittest.TestCase):
    def test_entities_and_tags(self):
        cues = caption_file((0, 1000, "&gt;&gt; A &amp; B"), (1000, 2000, ">> <i>Yes</i>"))
        self.assertEqual([cue["text"] for cue in cues], [">> A & B", ">> Yes"])

    def test_only_whitelisted_tags_removed(self):
        cues = caption_file(
            (0, 1000, "<v.first.loud Speaker Name>Hello</v> <c.yellow>there</c>"),
            (1000, 2000, "<00:00:01.000>a <video> b &lt;i&gt; c <3"),
            (2000, 3000, "<lang en>ruby</lang> <ruby>base<rt>note</rt></ruby>"),
            (3000, 4000, "<b>bold</b> <u>under</u> <i>it</i>"),
        )
        self.assertEqual([cue["text"] for cue in cues],
                         ["Hello there", "a <video> b <i> c <3", "ruby basenote",
                          "bold under it"])

    def test_bom_crlf_layout(self):
        raw = (b"\xef\xbb\xbfWEBVTT - captions\r\n"
               b"X-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:180000\r\n\r\n"
               b"NOTE this is a comment\r\n"
               b"00:00:01.000 --> nonsense\r\n\r\n"
               b"STYLE\r\n"
               b"::cue { color: white }\r\n\r\n"
               b"cue-id-1\r\n"
               b"00:00:01.000 --> 00:00:02.000 line:90% line-align:end\r\n"
               b"  first line  \r\n"
               b"  second line\r\n\r\n")
        self.assertEqual(parse_vtt(raw),
                         [{"start": 1000, "end": 2000, "text": "first line\nsecond line"}])

    def test_timestamp_forms(self):
        raw = (b"WEBVTT\n\n"
               b"36:33.933 --> 36:34.490\nshort\n\n"
               b"100:00:00.000 --> 100:00:01.500\nlong\n")
        self.assertEqual([(cue["start"], cue["end"]) for cue in parse_vtt(raw)],
                         [(2193933, 2194490), (360000000, 360001500)])

    def test_empty_cues_dropped(self):
        raw = (b"WEBVTT\n\n"
               b"00:00:01.000 --> 00:00:02.000\n<i></i>\n\n"
               b"00:00:02.000 --> 00:00:03.000\n\n"
               b"00:00:03.000 --> 00:00:03.000\nsame time\n")
        self.assertEqual(parse_vtt(raw), [{"start": 3000, "end": 3000, "text": "same time"}])
        self.assertEqual(parse_vtt(b"WEBVTT\n"), [])

    def test_cue_right_after_header(self):
        raw = b"WEBVTT\n00:00:01.000 --> 00:00:02.000\nkept\n"
        self.assertEqual(parse_vtt(raw), [{"start": 1000, "end": 2000, "text": "kept"}])

    def test_arrow_in_cue_text(self):
        cues = caption_file((0, 1000, "I think we-->> No"))
        self.assertEqual([cue["text"] for cue in cues], ["I think we-->> No"])

    def test_arrow_in_cue_text_right_after_header(self):
        raw = b"WEBVTT\n00:00:01.000 --> 00:00:02.000\nI think we-->> No\n"
        self.assertEqual(parse_vtt(raw),
                         [{"start": 1000, "end": 2000, "text": "I think we-->> No"}])

    def test_cues_without_blank_line_between(self):
        raw = (b"WEBVTT\n\n"
               b"00:00:01.000 --> 00:00:02.000\nfirst\n"
               b"00:00:03.000 --> 00:00:04.000\nsecond\n")
        self.assertEqual([(cue["start"], cue["end"], cue["text"]) for cue in parse_vtt(raw)],
                         [(1000, 2000, "first"), (3000, 4000, "second")])

    def test_bad_timing_line_after_cue(self):
        raw = (b"WEBVTT\n\n"
               b"00:00:01.000 --> 00:00:02.000\nfirst\n"
               b"00:00:03.000 --> banana\n")
        with self.assertRaises(ValueError):
            parse_vtt(raw)

    def test_whitespace_only_line_inside_cue_keeps_text(self):
        raw = (b"WEBVTT\n\n"
               b"00:00:01.000 --> 00:00:02.000\n"
               b" \n"
               b"hello\n\n"
               b"00:00:03.000 --> 00:00:04.000\n"
               b"first\n"
               b"\xc2\xa0\n"
               b"second\n")
        self.assertEqual(parse_vtt(raw), [
            {"start": 1000, "end": 2000, "text": "hello"},
            {"start": 3000, "end": 4000, "text": "first\nsecond"},
        ])

    def test_whitespace_only_separator_keeps_cues(self):
        raw = (b"WEBVTT\n\n"
               b"00:00:01.000 --> 00:00:02.000\nfirst\n"
               b" \n"
               b"\n"
               b"cue-2\n"
               b"00:00:03.000 --> 00:00:04.000\nsecond\n"
               b"\xc2\xa0\n"
               b"00:00:05.000 --> 00:00:06.000\nthird\n"
               b" \n"
               b"\n"
               b"NOTE a comment\n"
               b" \n"
               b"NOTE another comment\n\n"
               b"00:00:07.000 --> 00:00:08.000\nfourth\n")
        self.assertEqual([(cue["start"], cue["end"], cue["text"]) for cue in parse_vtt(raw)],
                         [(1000, 2000, "first"), (3000, 4000, "second"),
                          (5000, 6000, "third"), (7000, 8000, "fourth")])

    def test_whitespace_only_lines_never_hide_a_cue(self):
        cases = [
            b"WEBVTT\n\nNOTE a comment\n \n00:00:01.000 --> 00:00:02.000\nlost\n",
            b"WEBVTT\n\nSTYLE\n::cue { color: white }\n \n"
            b"00:00:01.000 --> 00:00:02.000\nlost\n",
            b"WEBVTT\n\nNOTE\n\nNOTE a comment\n\xc2\xa0\n"
            b"00:00:01.000 --> 00:00:02.000\nlost\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_vtt(raw)

    def test_whitespace_only_blocks_do_not_crash(self):
        self.assertEqual(parse_vtt(b"WEBVTT\n\n \n\n\n\xc2\xa0\n"), [])
        self.assertEqual(parse_vtt(b"WEBVTT\n \n\n00:00:01.000 --> 00:00:02.000\nkept\n"),
                         [{"start": 1000, "end": 2000, "text": "kept"}])

    def test_leading_blank_line_before_webvtt(self):
        cases = [
            b"\n\nWEBVTT\n",
            b"\nWEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi\n",
            b"\xef\xbb\xbf\nWEBVTT\n",
            b"   \nWEBVTT\n",
            b"\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_vtt(raw)

    def test_rejects_unusable_files(self):
        cases = [
            b"",
            b"not a caption file\n",
            b"WEBVTTX\n\n00:00:01.000 --> 00:00:02.000\nhi\n",
            b"WEBVTT\n\n00:00:01.000 --> later\nhi\n",
            b"WEBVTT\n\n00:00:01.000 --> banana\nhi\n",
            b"WEBVTT\n\n00:00:01 --> 00:00:02.000\nhi\n",
            b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi\n\n"
            b"00:00:09.000 --> 00:00:08.000\nbye\n",
            b"WEBVTT\n\n\xff\xfe\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_vtt(raw)


class JoinTests(unittest.TestCase):
    def test_float_noise_stays_exact(self):
        durations = [6006] * 250
        offset = 500000
        files = []
        pos = 0
        for number, duration in enumerate(durations):
            files.append(vtt((pos + offset, pos + duration + offset, f"line {number}")))
            pos += duration
        joined = join_cues([parse_vtt(raw) for raw in files], durations)
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], offset)
        self.assertEqual([cue["t"] for cue in joined["cues"]],
                         [6006 * number for number in range(250)])
        self.assertEqual([cue["end"] for cue in joined["cues"]],
                         [6006 * number + 6006 for number in range(250)])

    def test_repeated_line_inside_one_file(self):
        joined = join_cues([caption_file((0, 500, "Yes."), (500, 900, "Yes."))], [1000])
        self.assertEqual([cue["text"] for cue in joined["cues"]], ["Yes.", "Yes."])

    def test_repeated_line_away_from_boundary(self):
        files = [caption_file((1000, 1400, "Yes.")), caption_file((2200, 2500, "Yes."))]
        joined = join_cues(files, [1000, 1000])
        self.assertEqual([cue["text"] for cue in joined["cues"]], ["Yes.", "Yes."])

    def test_repeated_line_at_the_boundary_with_a_gap_stays_separate(self):
        files = [caption_file((1000, 2000, "Same.")), caption_file((2003, 2600, "Same."))]
        joined = join_cues(files, [1000, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], 1000)
        self.assertEqual(joined["cues"], [
            {"t": 0, "end": 1000, "text": "Same."},
            {"t": 1003, "end": 1600, "text": "Same."},
        ])

    def test_repeated_line_at_the_boundary_with_a_two_ms_gap_joins(self):
        files = [caption_file((1000, 2000, "Same.")), caption_file((2002, 2600, "Same."))]
        joined = join_cues(files, [1000, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], 1000)
        self.assertEqual(joined["cues"], [{"t": 0, "end": 1600, "text": "Same."}])

    def test_repeated_line_touching_across_an_empty_file_stays_separate(self):
        files = [caption_file((0, 1000, "Same.")), [], caption_file((1000, 1500, "Same."))]
        joined = join_cues(files, [1000, 1, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], -1)
        self.assertEqual(joined["cues"], [
            {"t": 1, "end": 1001, "text": "Same."},
            {"t": 1001, "end": 1501, "text": "Same."},
        ])

    def test_clock_far_from_the_file_boundary_still_joins_without_exact_timing(self):
        files = [caption_file((0, 1500, "Same.")), caption_file((1500, 2500, "Same."))]
        joined = join_cues(files, [1000, 1000])
        self.assertEqual(joined["timing"], "file")
        self.assertIsNone(joined["offset_ms"])
        self.assertEqual(joined["cues"], [{"t": 0, "end": 2000, "text": "Same."}])

    def test_three_file_cue_joins_into_one(self):
        offset = 5000
        files = [caption_file((offset + start, offset + end, "Same line."))
                 for start, end in ((0, 1000), (1000, 2000), (2000, 2600))]
        joined = join_cues(files, [1000, 1000, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], offset)
        self.assertEqual(joined["cues"], [{"t": 0, "end": 2600, "text": "Same line."}])

    def test_empty_file_breaks_a_run(self):
        offset = 5000
        files = [caption_file((offset, offset + 1000, "Same line.")), [],
                 caption_file((offset + 2000, offset + 2600, "Same line."))]
        joined = join_cues(files, [1000, 1000, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], offset)
        self.assertEqual([cue["text"] for cue in joined["cues"]], ["Same line.", "Same line."])
        self.assertEqual([cue["t"] for cue in joined["cues"]], [0, 2000])

    def test_inconsistent_clocks_place_files_by_duration(self):
        files = [caption_file((100, 300, "A"), (300, 1000, "T")),
                 caption_file((1000, 2000, "T")),
                 caption_file((5000, 6000, "Z"))]
        joined = join_cues(files, [1000, 1000, 1000])
        self.assertEqual(joined["timing"], "file")
        self.assertIsNone(joined["offset_ms"])
        self.assertEqual(joined["cues"], [
            {"t": 0, "end": 1000, "text": "A"},
            {"t": 0, "end": 2000, "text": "T"},
            {"t": 2000, "end": 3000, "text": "Z"},
        ])

    def test_approximate_clock_uses_the_middle(self):
        files = [caption_file((10000, 11000, "First.")), caption_file((16000, 17000, "Second."))]
        joined = join_cues(files, [6000, 6000])
        self.assertEqual(joined["timing"], "approximate")
        self.assertEqual(joined["offset_ms"], 7500)
        self.assertEqual(joined["cues"], [
            {"t": 2500, "end": 3500, "text": "First."},
            {"t": 8500, "end": 9500, "text": "Second."},
        ])

    def test_negative_video_time_is_clamped(self):
        files = [caption_file((0, 1040, "A")), caption_file((1000, 1400, "B"))]
        joined = join_cues(files, [1000, 1000])
        self.assertEqual(joined["timing"], "exact")
        self.assertEqual(joined["offset_ms"], 20)
        self.assertEqual(joined["cues"], [
            {"t": 0, "end": 1020, "text": "A"},
            {"t": 980, "end": 1380, "text": "B"},
        ])

    def test_no_cues(self):
        self.assertEqual(join_cues([[], []], [6006, 6006]),
                         {"timing": "exact", "offset_ms": None, "cues": []})
        self.assertEqual(join_cues([], []), {"timing": "exact", "offset_ms": None, "cues": []})


if __name__ == "__main__":
    unittest.main()
