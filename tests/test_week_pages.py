"""Weekly pages (#65): /week/<Monday>, with the bills filed and moved that week, and live/weeks/ for the app."""
import json
from datetime import date
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))
import check_pages as cp
import deploy_static as deploy
from atlas.feeds import weeks as w
from atlas.feeds.sitemaps import sitemap_entries

SITE = 'https://billatlas.org/'
SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()


def bill(bill_id, filed, *actions):
    return {'id': bill_id, 'caption': f'Relating to {bill_id}.', 'filed_at': filed, 'actions': [t for _d, t in actions],
            'action_dates': [d for d, _t in actions]}


SNAPSHOT = {'generated_at': '2027-01-20T03:00:00Z', 'bills': [
    bill('HB10', '2026-11-09', ('2026-11-09', 'Filed'), ('2027-01-13', 'Referred to Water'), ('2027-01-15', 'Scheduled for public hearing on . . .')),
    bill('SB2', '2027-01-12', ('2027-01-12', 'Received by the Secretary of the Senate'), ('2027-01-12', 'Filed')),
    bill('HB3', '2027-01-17', ('2027-01-17', 'Filed'), ('2027-01-19', 'Coauthor authorized')),
    bill('HB4', '2026-11-10', ('2026-11-10', 'Filed'), ('2027-01-21', 'Referred to Roads'))]}
GROUPS = {'HB10': [('topic', 'water', 'Water'), ('agency', 'twdb', 'Water Board')], 'SB2': [('agency', 'dps', 'DPS')]}


class Weeks(unittest.TestCase):
    def test_labels_match_the_app(self):
        for week, label in json.loads((ROOT / 'tests/fixtures/weeks.json').read_text('utf-8'))['labels']:
            end = date.fromordinal(date.fromisoformat(week).toordinal() + 6).isoformat()
            self.assertEqual(w.week_label(week, end), label)

    def test_a_week_holds_what_was_filed_and_what_moved(self):
        data = w.week_data(SNAPSHOT, {'HB10': 'Water'})
        # Snapshot day in Texas is Jan 19: HB4's action of the 21st is not counted, and "Coauthor authorized" is no move.
        self.assertEqual([d['week'] for d in data], ['2026-11-09', '2027-01-11'])
        first, second = data
        self.assertEqual(first['filed'], [['Water', ['HB10']], ['Other', ['HB4']]])
        self.assertEqual(first['moved'], [])
        self.assertEqual(second['filed'], [['Other', ['HB3', 'SB2']]])
        self.assertEqual(second['moved'], [['Water', [['HB10', 'Scheduled for public hearing on . . .', '2027-01-15']]]])
        self.assertEqual((first['previous'], first['next'], second['open']), (None, '2027-01-11', False))
        self.assertTrue(w.week_data({**SNAPSHOT, 'generated_at': '2027-01-18T05:00:00Z'}, {})[-1]['open'], 'Sunday night in Texas')

    def test_a_long_history_is_read_in_full(self):
        actions = [('2027-03-01', f'Step {i}') for i in range(12)]
        long = {'generated_at': '2027-03-02T12:00:00Z', 'bills': [bill('HB1', '2026-11-09', *actions)]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'HB1'
            folder.mkdir()
            events = [{'code': 'H1', 'date': '2027-02-02', 'text': 'Read first time'}] + [{'code': 'x', 'date': d, 'text': t} for d, t in actions]
            (folder / 'history.json').write_text(json.dumps({'events': events}), encoding='utf-8')
            self.assertEqual([d['week'] for d in w.week_data(long, {}, Path(tmp))], ['2026-11-09', '2027-02-01', '2027-03-01'])
        self.assertEqual([d['week'] for d in w.week_data(long, {})], ['2026-11-09', '2027-03-01'])

    def test_pages_files_and_sitemap(self):
        with tempfile.TemporaryDirectory() as tmp:
            live, share, changed = Path(tmp), Path(tmp) / 'share', []
            (live / 'weeks').mkdir()
            (live / 'weeks/2026-12-07.json').write_text('{}', encoding='utf-8')
            paths = w.write_week_pages(SNAPSHOT, GROUPS, {'HB10': 'Lets towns <share> water'}, live, share, SITE, SHELL, changed)
            self.assertEqual(paths, ['week/2026-11-09', 'week/2027-01-11'])
            self.assertEqual(changed, paths)
            self.assertFalse((live / 'weeks/2026-12-07.json').exists(), 'a week with nothing in it any more')
            index = json.loads((live / 'weeks/index.json').read_text('utf-8'))
            self.assertEqual(index['weeks'][0], ['2027-01-11', '2027-01-17', 2, 1])
            page = (share / 'week/2027-01-11.html').read_text('utf-8')
            for text in ('<h1>Texas bills, Jan 11 to 17, 2027</h1>', '2 bills were filed and 1 moved forward in the Texas Legislature this week',
                         f'<a href="{SITE}bill/HB10">HB 10</a>: Lets towns &lt;share&gt; water <small>Scheduled for public hearing on . . ., Jan 15</small>',
                         'data-static-view="week:2027-01-11"', f'{SITE}week/2026-11-09', f'{SITE}articles'):
                self.assertIn(text, page)
            again = []
            w.write_week_pages(SNAPSHOT, GROUPS, {'HB10': 'Lets towns <share> water'}, live, share, SITE, SHELL, again)
            self.assertEqual(again, [])
            groups = dict(sitemap_entries(SNAPSHOT, SITE, paths=paths)['groups'])
            self.assertIn(f'{SITE}week/2027-01-11', groups)
            self.assertEqual(cp.main(['--fixtures', str(share)]), 0)
            self.assertEqual(w.write_week_pages({'bills': []}, {}, {}, live, share, SITE, SHELL), [])
            self.assertTrue((share / 'week/2027-01-11.html').exists(), 'a broken snapshot removes nothing')

    def test_a_busy_topic_lists_the_rest_by_number(self):
        many = {'generated_at': '2026-11-10T12:00:00Z', 'bills': [bill(f'HB{n}', '2026-11-09', ('2026-11-09', 'Filed')) for n in range(1, 31)]}
        data, = w.week_data(many, {})
        page = w.week_page(data, {b['id']: b for b in many['bills']}, {}, SHELL, SITE)
        self.assertIn('30 bills were filed in the Texas Legislature so far this week, Nov 9 to 15, 2026.', page)
        self.assertIn('<title>Texas bills filed and moved: Nov 9 to 15, 2026 · Bill Atlas</title>', page)
        self.assertIn(f'<p>Also: <a href="{SITE}bill/HB26">HB 26</a>, ', page)
        self.assertNotIn('Relating to HB26.', page)


if __name__ == '__main__':
    unittest.main()
