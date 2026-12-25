"""Status badges (#61): live/badge/<ID>.svg per bill, labelled like the bill page's "Most recent action", and the
"Embed or cite this bill" section on the share page."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas.feeds import badges as b
from atlas.feeds.share import share_body

SITE = 'https://billatlas.org/'
SVG = '{http://www.w3.org/2000/svg}'


class ActionTypes(unittest.TestCase):
    def test_matches_the_shared_fixture(self):
        cases = json.loads((ROOT / 'tests' / 'fixtures' / 'last_actions.json').read_text('utf-8'))['cases']
        for case in cases:
            with self.subTest(case['last_action']):
                self.assertEqual(b.action_type(case['last_action'])[0], case['key'])

    def test_every_type_has_a_colour(self):
        for key, _label, _pattern in b.ACTION_TYPES:
            self.assertIn(key, b.STAGE_COLOR)


class BadgeSvg(unittest.TestCase):
    def test_valid_svg_with_number_label_and_name(self):
        root = ET.fromstring(b.badge_svg('HB1001', 'Referred to committee', 'referred'))
        self.assertEqual(root.tag, f'{SVG}svg')
        self.assertEqual(root.get('height'), '20')
        self.assertEqual(root.get('aria-label'), 'HB 1001: Referred to committee')
        texts = [t.text for t in root.iter(f'{SVG}text')]
        self.assertEqual(texts, ['HB 1001', 'Referred to committee'])

    def test_no_script_link_or_external_reference(self):
        svg = b.badge_svg('SJR9', 'Signed or effective', 'law')
        for needle in ('<script', 'href', 'xlink', 'url(', '<image', '<foreignObject', 'on'+'load'):
            self.assertNotIn(needle, svg)

    def test_width_grows_with_the_label(self):
        short = int(ET.fromstring(b.badge_svg('HB1', 'Filed', 'filed')).get('width'))
        long = int(ET.fromstring(b.badge_svg('HB1', 'Filed with Secretary of State', 'secretary')).get('width'))
        self.assertGreater(long, short + 100)


class WriteBadges(unittest.TestCase):
    def test_writes_rewrites_and_removes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'badge'
            snap = {'bills': [{'id': 'HB1', 'last_action': '11/09/2026 H Filed'},
                              {'id': 'SB2', 'last_action': '2/10/2027 S Referred to Finance'},
                              {'id': '../x', 'last_action': 'Filed'}]}
            self.assertEqual(b.write_badges(snap, out), (2, 0, 0))
            self.assertEqual(sorted(p.name for p in out.iterdir()), ['HB1.svg', 'SB2.svg'])
            self.assertIn('Referred to committee', (out / 'SB2.svg').read_text('utf-8'))
            self.assertEqual(b.write_badges(snap, out), (0, 2, 0))
            (out / 'notes.txt').write_text('kept', 'utf-8')
            snap['bills'] = [{'id': 'HB1', 'last_action': '4/03/2027 H Passed'}]
            self.assertEqual(b.write_badges(snap, out), (1, 0, 1))
            self.assertEqual(sorted(p.name for p in out.iterdir()), ['HB1.svg', 'notes.txt'])
            self.assertIn('Passed chamber', (out / 'HB1.svg').read_text('utf-8'))

    def test_empty_snapshot_keeps_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / 'HB1.svg').write_text('<svg/>', 'utf-8')
            self.assertEqual(b.write_badges({'bills': []}, out), (0, 0, 0))
            self.assertTrue((out / 'HB1.svg').exists())


class Embed(unittest.TestCase):
    def test_snippets(self):
        s = b.embed_snippets('HB1', 'Relating to  the state budget.', SITE)
        self.assertEqual(s['html'], '<a href="https://billatlas.org/bill/HB1"><img src="https://billatlas.org/live/badge/'
                                    'HB1.svg" alt="HB 1 status on Texas Bill Atlas" height="20"></a>')
        self.assertEqual(s['markdown'], '[![HB 1 status on Texas Bill Atlas](https://billatlas.org/live/badge/HB1.svg)]'
                                        '(https://billatlas.org/bill/HB1)')
        self.assertEqual(s['citation'], 'HB 1, Relating to the state budget, 90th Texas Legislature, Regular Session '
                                        '(2027). Texas Bill Atlas, https://billatlas.org/bill/HB1.')

    def test_share_page_section_is_escaped(self):
        body = share_body({'id': 'HB1', 'caption': 'Relating to <taxes> & "fees".'}, SITE, None, None, in_app=True)
        self.assertIn('<h2>Embed or cite this bill</h2>', body)
        self.assertIn('<img src="https://billatlas.org/live/badge/HB1.svg"', body)
        self.assertIn('&lt;a href=&quot;https://billatlas.org/bill/HB1&quot;&gt;', body)
        self.assertNotIn('<taxes>', body)
        self.assertIn('Relating to &lt;taxes&gt; &amp; &quot;fees&quot;', body)

    def test_no_caption(self):
        body = share_body({'id': 'HB2'}, SITE, None, None)
        self.assertIn('HB 2, 90th Texas Legislature', body)


if __name__ == '__main__':
    unittest.main()
