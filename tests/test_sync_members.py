"""Roster matching must be exact on surname and agree on given name; parsing keeps every service stint."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas import members as sm

ROW = '''<tr><th scope="row"><a href="memberDisplay.cfm?memberID=5670&x=1"><img alt="Headshot of Carol Alvarado"> Carol Alvarado</a></td>
<td class="results"></td><td>6</td><td>S<br> H<br></td><td>2018 - 2029<br> 2009 - 2018<br></td>
<td>85th - 90th <br> 81st - 85th <br></td><td>D<br> D<br></td><td>Houston, Harris</td><td>Harris</td></tr>'''


class MatchTests(unittest.TestCase):
    def test_name_variants_that_are_the_same_person(self):
        self.assertTrue(sm.same_person('John Bucy III', 'Bucy', 'John H. Bucy III'))
        self.assertTrue(sm.same_person('Mary E. González', 'González, Mary', 'Mary González'))
        self.assertTrue(sm.same_person('Thresa "Terry" Meza', 'Meza', 'Terry Meza'))
        self.assertTrue(sm.same_person('Vincent Perez', 'Perez, Vincent', 'Vince Perez'))

    def test_different_people_sharing_a_surname_do_not_match(self):
        self.assertFalse(sm.same_person('Vincent Perez', 'Perez, Vincent', 'Mary Ann Perez'))
        self.assertFalse(sm.same_person('Juan Hinojosa', 'Hinojosa, Juan "Chuy"', 'Adam Hinojosa'))
        self.assertFalse(sm.same_person('Juan Hinojosa', 'Hinojosa, Juan "Chuy"', 'Gina Hinojosa'))
        self.assertFalse(sm.same_person('Molly Cook', 'Cook, Molly', 'David Cook'))
        self.assertFalse(sm.same_person('Al Smith', 'Smith', 'Alvin Smithers'))

    def test_compound_surnames_must_match_whole(self):
        self.assertTrue(sm.same_person('Trey Martinez Fischer', 'Martinez Fischer', 'Trey Martinez Fischer'))
        self.assertFalse(sm.same_person('Ana Fischer', 'Fischer', 'Trey Martinez Fischer'))


class ElectTests(unittest.TestCase):
    def test_ballot_names_agree_with_tlo_names(self):
        import json
        data = sm.load_elect(ROOT / 'data' / 'members_elect_2026.json')
        self.assertEqual(sum(k.startswith('house|') for k in data['members']), 41)
        senate = {k: v for k, v in data['members'].items() if k.startswith('senate|')}
        self.assertEqual({k: v['district'] for k, v in senate.items()},
                         {'senate|Ashby': '3', 'senate|Cook, David': '22', 'senate|Paul': '11'})
        self.assertTrue(all(v.get('source') for v in senate.values()))
        self.assertTrue(sm.same_person('David Cook', 'Cook, David', senate['senate|Cook, David']['ballot_name']))
        self.assertFalse(sm.same_person('Molly Cook', 'Cook, Molly', senate['senate|Cook, David']['ballot_name']))
        names = {'Oziel Ochoa, Jr.': 'Ochoa', 'Beth McLaughlin': 'McLaughlin', 'Odus Evbagharu': 'Evbagharu',
                 'Dennis Geesaman': 'Geesaman', 'Tyler Smith': 'Smith'}
        for full, display in names.items():
            self.assertTrue(sm.same_person(full, display, data['members']['house|' + display]['ballot_name']), display)
        self.assertFalse(sm.same_person('Lauren Smith', 'Smith', data['members']['house|Smith']['ballot_name']))
        self.assertTrue(all('party' not in v or v['party'] in ('Democratic', 'Republican') for v in data['members'].values()))

    def test_election_result_places_new_and_chamber_changing_members_only(self):
        elect = {'members': {'senate|Cook, David': {'ballot_name': 'DAVID COOK', 'district': '22', 'party': 'Republican'},
                             'senate|Cook, Molly': {'ballot_name': 'DAVID COOK', 'district': '22', 'party': 'Republican'}}}
        david = {'full_name': 'David Cook', 'display_name': 'Cook, David'}
        house_record = {'stints': [{'chamber': 'house', 'district': '96'}]}
        # A representative elected to the Senate: LRL's district is a House one, so the election result applies.
        self.assertEqual(sm.elect_entry(david, 'senate|Cook, David', house_record, False, elect)['district'], '22')
        # A sitting senator: LRL already places them; the election file is never consulted.
        self.assertIsNone(sm.elect_entry(david, 'senate|Cook, David', {'stints': [{'chamber': 'senate'}]}, True, elect))
        # A different person under the same surname gets nothing.
        molly = {'full_name': 'Molly Cook', 'display_name': 'Cook, Molly'}
        self.assertIsNone(sm.elect_entry(molly, 'senate|Cook, Molly', None, False, elect))
        self.assertIsNone(sm.elect_entry(david, 'senate|Cook, David', None, False, {}))


class ParseTests(unittest.TestCase):
    def test_lrl_row_keeps_each_stint_and_tenure(self):
        [row] = sm.lrl_rows('<tr><th>header</th></tr>' + ROW)
        self.assertEqual(row['lrl_id'], '5670')
        self.assertEqual(row['name'], 'Carol Alvarado')
        self.assertEqual([s['chamber'] for s in row['stints']], ['senate', 'house'])
        self.assertEqual(row['stints'][0]['party'], 'D')
        self.assertEqual(sm.service_years(row['stints']), 18)  # Counted only up to the 90th's 2027 start.

    def test_quoted_nickname_keeps_the_full_name(self):
        row = ROW.replace('alt="Headshot of Carol Alvarado"> Carol Alvarado',
                          'alt="Headshot of Juan "Chuy" Hinojosa">&nbsp;&nbsp; Juan "Chuy" Hinojosa')
        [parsed] = sm.lrl_rows('<tr><th>header</th></tr>' + row)
        self.assertEqual(parsed['name'], 'Juan "Chuy" Hinojosa')
        self.assertTrue(sm.same_person('Juan Hinojosa', 'Hinojosa, Juan "Chuy"', parsed['name']))

    def test_unparseable_years_give_unknown_tenure(self):
        self.assertIsNone(sm.service_years([{'years': 'unknown'}]))


class FetcherRetryTests(unittest.TestCase):
    """One 503 from the LRL ended a whole roster run on 2026-12-06; transient failures are retried."""

    def fetcher(self, outcomes):
        class Response:
            def __init__(self, text): self.text = text
            def __enter__(self): return self
            def __exit__(self, *exc): return False
            def read(self): return self.text.encode()

        calls = []

        class Opener:
            def open(_, request, timeout):
                calls.append(request.full_url)
                outcome = outcomes[len(calls) - 1]
                if isinstance(outcome, Exception):
                    raise outcome
                return Response(outcome)

        fetch = sm.Fetcher(delay=0)
        fetch.opener = Opener()
        return fetch, calls

    def http_error(self, code):
        return sm.urllib.error.HTTPError('https://x/', code, 'err', {}, None)

    def run_fetch(self, outcomes):
        fetch, calls = self.fetcher(outcomes)
        sleeps = []
        original = sm.time.sleep
        sm.time.sleep = sleeps.append
        try:
            return fetch('https://x/'), calls, sleeps
        finally:
            sm.time.sleep = original

    def test_503_then_success_returns_the_page(self):
        text, calls, sleeps = self.run_fetch([self.http_error(503), self.http_error(503), 'ok'])
        self.assertEqual((text, len(calls)), ('ok', 3))
        self.assertEqual([s for s in sleeps if s], list(sm.BACKOFF[:2]))

    def test_dropped_connection_is_retried(self):
        text, calls, _ = self.run_fetch([sm.http.client.RemoteDisconnected('closed'), ConnectionResetError(), 'ok'])
        self.assertEqual((text, len(calls)), ('ok', 3))

    def test_404_is_not_retried(self):
        with self.assertRaises(sm.urllib.error.HTTPError):
            self.run_fetch([self.http_error(404), 'ok'])

    def test_persistent_503_raises_after_all_attempts(self):
        fetch, calls = self.fetcher([self.http_error(503)] * sm.ATTEMPTS)
        original = sm.time.sleep
        sm.time.sleep = lambda s: None
        try:
            with self.assertRaises(sm.urllib.error.HTTPError):
                fetch('https://x/')
        finally:
            sm.time.sleep = original
        self.assertEqual(len(calls), sm.ATTEMPTS)

    def test_lrl_requests_are_spaced_by_the_host_delay(self):
        fetch, calls = self.fetcher(['a', 'b', 'c'])
        sleeps, original_sleep, original_clock = [], sm.time.sleep, sm.time.monotonic
        sm.time.sleep, sm.time.monotonic = sleeps.append, lambda: 100.0
        try:
            fetch(sm.LRL + 'membersearch.cfm?last=A')
            fetch(sm.LRL + 'membersearch.cfm?last=B')
            fetch('https://x/')  # other hosts keep the Fetcher's own delay (0 here)
        finally:
            sm.time.sleep, sm.time.monotonic = original_sleep, original_clock
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [sm.HOST_DELAY['lrl.texas.gov']])


if __name__ == '__main__':
    unittest.main()
