"""Bill-number pages (#59): /bills and /bills/<type>/<start> inside the site shell, their sitemap rows, and the bill
page's trail through its range."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))  # Linux-only lock; unused by these tests.
from atlas.feeds import ranges
from atlas.feeds import share as feeds_share
from atlas.feeds import sitemaps as feeds_sitemaps
import check_pages
import deploy_static as deploy

SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
SNAPSHOT = {'bills': [{'id': f'HB{n}', 'caption': f'Relating to water {n}.', 'last_action_date': f'2026-11-{10 + n % 5}'}
                      for n in (1, 2, 99, 100, 1000, 1001, 1099, 1100)]
            + [{'id': 'SJR5', 'caption': 'Proposing <roads> & bridges.'}, {'id': 'bad', 'caption': 'x'}]}


def content(page: str) -> str:
    return page.split('<!--content-->', 1)[1].split('<!--/content-->', 1)[0]


class Naming(unittest.TestCase):
    def test_the_shared_cases(self):
        cases = json.loads((ROOT / 'tests' / 'fixtures' / 'bill_ranges.json').read_text('utf-8'))['cases']
        for case in cases:
            self.assertEqual(ranges.range_key(case['id']), case['key'], case['id'])
            if case['key']:
                self.assertEqual('/' + ranges.range_path(case['key']), case['path'])
                self.assertEqual(ranges.range_label(case['key']), case['label'])

    def test_ranges_in_type_then_number_order(self):
        self.assertEqual(list(ranges.bill_ranges(SNAPSHOT)), ['HB-1', 'HB-100', 'HB-1000', 'HB-1100', 'SJR-1'])
        self.assertEqual([b['id'] for b in ranges.bill_ranges(SNAPSHOT)['HB-1000']], ['HB1000', 'HB1001', 'HB1099'])


class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.changed = []
        self.paths = ranges.write_range_pages(SNAPSHOT, self.tmp, shell=SHELL, changed=self.changed)
        self.read = lambda rel: (self.tmp / rel).read_text('utf-8')

    def test_paths(self):
        self.assertEqual(self.paths, ['bills', 'bills/hb/1', 'bills/hb/100', 'bills/hb/1000', 'bills/hb/1100', 'bills/sjr/1'])
        self.assertEqual(sorted(self.changed), sorted(self.paths))

    def test_index(self):
        page = self.read('bills.html')
        self.assertIn('data-static-view="page:bills"', page)
        self.assertIn('<link rel="canonical" href="https://billatlas.org/bills">', page)
        body = content(page)
        self.assertIn('<h2 id="hb">House bills (8)</h2>', body)
        self.assertIn('<a href="https://billatlas.org/bills/hb/1000">HB 1000–1099</a> (3)', body)
        self.assertIn('Senate joint resolutions (1)', body)
        self.assertNotIn('Senate bills', body)  # A type with no bills is left out.

    def test_range(self):
        page = self.read('bills/hb/1000.html')
        self.assertIn('data-static-view="range:HB-1000"', page)
        self.assertIn('<title>HB 1000–1099: Texas House bills · Texas Bill Atlas</title>', page)
        body = content(page)
        self.assertIn('3 House bills numbered 1000 to 1099 in the 90th Texas Legislature.', body)
        self.assertLess(body.index('bill/HB1000"'), body.index('bill/HB1001"'))
        self.assertIn('Previous: HB 100–199', body)
        self.assertIn('Next: HB 1100–1199', body)
        self.assertIn('1 Senate joint resolution numbered 1 to 99', content(self.read('bills/sjr/1.html')))
        self.assertIn('Proposing &lt;roads&gt; &amp; bridges.', content(self.read('bills/sjr/1.html')))
        facts = check_pages.inspect(page, 'https://billatlas.org/bills/hb/1000')
        self.assertEqual(facts['failures'], [])
        self.assertEqual(check_pages.fixture_address(self.tmp / 'bills/hb/1000.html', self.tmp, 'https://billatlas.org/'),
                         'https://billatlas.org/bills/hb/1000')
        self.assertEqual(check_pages.fixture_address(self.tmp / 'bills.html', self.tmp, 'https://billatlas.org/'),
                         'https://billatlas.org/bills')

    def test_an_emptied_range_is_removed_and_nothing_written_without_the_shell(self):
        smaller = {'bills': [b for b in SNAPSHOT['bills'] if b['id'] != 'HB1100']}
        ranges.write_range_pages(smaller, self.tmp, shell=SHELL)
        self.assertFalse((self.tmp / 'bills/hb/1100.html').exists())
        self.assertTrue((self.tmp / 'bills/hb/1000.html').exists())
        ranges.write_range_pages({'bills': []}, self.tmp, shell=SHELL)  # A broken snapshot removes nothing.
        self.assertTrue((self.tmp / 'bills/hb/1000.html').exists())
        self.assertEqual(ranges.write_range_pages(SNAPSHOT, self.tmp / 'none'), [])
        self.assertFalse((self.tmp / 'none').exists())

    def test_sitemap_lists_them_with_their_newest_action(self):
        rows = feeds_sitemaps.sitemap_entries(SNAPSHOT, paths=self.paths)['groups']
        self.assertIn(('https://billatlas.org/bills/hb/1000', '2026-11-14'), rows)
        self.assertIn(('https://billatlas.org/bills', '2026-11-14'), rows)


class BillPage(unittest.TestCase):
    def test_trail_and_link_through_the_range_inside_the_shell(self):
        bill = SNAPSHOT['bills'][4]
        page = feeds_share.share_page(bill, shell=SHELL)
        self.assertIn('"name":"Bills by number","item":"https://billatlas.org/bills"', page)
        self.assertIn('"name":"HB 1000–1099","item":"https://billatlas.org/bills/hb/1000"', page)
        self.assertIn('More bills by number: <a href="https://billatlas.org/bills/hb/1000">HB 1000–1099</a>', page)

    def test_standalone_page_keeps_the_explorer_trail(self):
        page = feeds_share.share_page(SNAPSHOT['bills'][4])
        self.assertIn('"name":"Bill explorer"', page)
        self.assertNotIn('bills/hb/1000', page)


if __name__ == '__main__':
    unittest.main()
