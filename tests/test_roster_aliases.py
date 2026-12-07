"""Suffix aliases ("Ochoa, Jr." -> "Ochoa") in the roster build and in every Python lookup of a bill-listed name."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas import members as sm
from atlas.common import roster_member
from atlas.feeds import members as feeds_members
import daily_check as dc

OCHOA = {'code': 'A4965', 'chamber': 'house', 'display_name': 'Ochoa', 'full_name': 'Oziel Ochoa, Jr.'}
ROSTER = {'members': {'house|Ochoa': OCHOA}, 'aliases': {'house|Ochoa, Jr.': 'house|Ochoa'}}


def tlo(extra):
    rows = [{'chamber': 'house', 'code': f'A{1000 + i}', 'display_name': f'H{i}', 'full_name': f'Ann H{i}', 'role': 'representative'}
            for i in range(140)]
    rows += [{'chamber': 'senate', 'code': f'A{2000 + i}', 'display_name': f'S{i}', 'full_name': f'Bo S{i}', 'role': 'senator'}
             for i in range(25)]
    return rows + extra


class BuildTests(unittest.TestCase):
    def build(self, extra):
        original = sm.tlo_roster
        sm.tlo_roster = lambda fetch: tlo(extra)
        try:
            return sm.build(lambda *a, **k: '')
        finally:
            sm.tlo_roster = original

    def test_build_emits_suffix_aliases_without_adding_members(self):
        out = self.build([dict(OCHOA, role='representative'),
                          {'chamber': 'house', 'code': 'A1', 'display_name': 'Bucy', 'full_name': 'John Bucy III', 'role': 'representative'},
                          {'chamber': 'house', 'code': 'A2', 'display_name': 'Dutton', 'full_name': 'Harold V. Dutton, Jr.', 'role': 'representative'},
                          {'chamber': 'house', 'code': 'A3', 'display_name': 'Plain', 'full_name': 'Pat Plain', 'role': 'representative'}])
        self.assertEqual(out['format'], 'texas-bill-members-v1')
        self.assertEqual(out['aliases'], {'house|Ochoa, Jr.': 'house|Ochoa', 'house|Bucy, III': 'house|Bucy',
                                          'house|Dutton, Jr.': 'house|Dutton'})
        self.assertNotIn('house|Ochoa, Jr.', out['members'])
        self.assertEqual(len(out['members']), 144 + 25 - 1 + 1)

    def test_alias_colliding_with_an_existing_key_is_skipped(self):
        roster = {'house|Ochoa': dict(OCHOA), 'house|Ochoa, Jr.': {'chamber': 'house', 'display_name': 'Ochoa, Jr.', 'full_name': 'Other Ochoa'}}
        self.assertEqual(sm.suffix_aliases(roster), {})

    def test_comma_less_and_roman_suffixes(self):
        roster = {'senate|Doe': {'chamber': 'senate', 'display_name': 'Doe', 'full_name': 'Jo Doe Sr.'},
                  'senate|Roe': {'chamber': 'senate', 'display_name': 'Roe', 'full_name': 'Al Roe, IV'}}
        self.assertEqual(sm.suffix_aliases(roster), {'senate|Doe, Sr.': 'senate|Doe', 'senate|Roe, IV': 'senate|Roe'})


class LookupTests(unittest.TestCase):
    def test_shared_helper_exact_then_alias_then_none(self):
        m, a = ROSTER['members'], ROSTER['aliases']
        self.assertIs(roster_member(m, a, 'house', 'Ochoa, Jr.'), OCHOA)
        self.assertIs(roster_member(m, a, 'house', 'Ochoa'), OCHOA)
        self.assertIsNone(roster_member(m, a, 'senate', 'Ochoa, Jr.'))
        self.assertIsNone(roster_member(m, None, 'house', 'Ochoa, Jr.'))
        self.assertIsNone(roster_member(m, ['bad'], 'house', 'Ochoa, Jr.'))
        self.assertIsNone(roster_member(m, {'house|Ochoa, Jr.': 'house|Missing'}, 'house', 'Ochoa, Jr.'))

    def test_feeds_credit_the_suffixed_name(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'members.json'
            path.write_text(json.dumps(ROSTER), 'utf-8')
            roster = feeds_members.load_roster(path)
            bill = {'id': 'HB1391', 'authors': ['Ochoa, Jr.'], 'coauthors': [], 'sponsors': [], 'cosponsors': []}
            self.assertEqual(feeds_members.member_roles(bill, roster), {'A4965': 'Author'})
            self.assertEqual(feeds_members.bill_member_paths(bill, roster),
                             {('authors', 'Ochoa, Jr.'): 'member/A4965/oziel-ochoa-jr'})
            path.write_text(json.dumps({'members': ROSTER['members']}), 'utf-8')
            self.assertEqual(feeds_members.member_roles(bill, feeds_members.load_roster(path)), {})
            self.assertEqual(feeds_members.member_roles(bill, ROSTER['members']), {})

    def test_daily_check_roster_finding(self):
        bill = {'id': 'HB1391', 'number': 'HB 1391', 'caption': 'c', 'authors': ['Ochoa, Jr.'], 'subjects': ['x (I1)']}
        def roster_fails(name, aliases):
            found = dc.bill_findings(dict(bill, authors=[name]), None, ROSTER['members'], None, None, 'ok', True, True, aliases=aliases)
            return [m for level, m in found if level == 'fail' and 'member roster' in m]
        self.assertEqual(roster_fails('Ochoa, Jr.', ROSTER['aliases']), [])
        self.assertEqual(roster_fails('Ochoa, Jr.', None), ['author not in the member roster: Ochoa, Jr.'])
        self.assertEqual(roster_fails('Nobody', ROSTER['aliases']), ['author not in the member roster: Nobody'])


if __name__ == '__main__':
    unittest.main()
