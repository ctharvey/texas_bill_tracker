"""County pages (#63): /counties and /county/<slug>, with the bills that name a county or reach it by population and
its legislators; counties no bill names or reaches are noindex and left out of the sitemap."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))
import check_pages as cp
import deploy_static as deploy
from atlas.feeds import counties as c

SITE = 'https://billatlas.org/'
SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
TABLES = {'format': 'texas-bill-districts-v1',
          'counties': {'Harris': {'house': {'134': 0.04, '133': 0.05}, 'senate': {'15': 0.2}},
                       'Fort Bend': {'house': {'26': 1.0}, 'senate': {'18': 0.6}},
                       'Loving': {'house': {'81': 1.0}, 'senate': {'31': 1.0}}},
          'places': {'Pasadena': {'counties': ['Harris'], 'cdp': False}, 'Austin': {'counties': ['Travis'], 'cdp': False}}}
ROSTER = {'house|Lee': {'chamber': 'house', 'code': 'A1001', 'full_name': 'Ann Lee', 'display_name': 'Lee', 'district': '133'},
          'house|Diaz': {'chamber': 'house', 'code': 'A1002', 'full_name': 'Bo Diaz', 'display_name': 'Diaz', 'district': '134'},
          'senate|Ng': {'chamber': 'senate', 'code': 'A1003', 'full_name': 'Cy Ng', 'display_name': 'Ng', 'district': '15'},
          'house|Old': {'chamber': 'house', 'display_name': 'Old', 'district': '26'}}
SNAPSHOT = {'bills': [
    {'id': 'HB1', 'caption': 'Relating to a hospital district in Fort Bend County.', 'last_action_date': '2026-11-20'},
    {'id': 'HB2', 'caption': 'Relating to flood control.', 'last_action_date': '2026-11-22'},
    {'id': 'SB3', 'caption': 'Relating to certain counties.', 'last_action_date': '2026-11-10'},
    {'id': 'HB4', 'caption': 'Relating to the City of Austin.', 'last_action_date': '2026-11-01'}]}
REVIEWS = {'HB2': {'locations': [{'name': 'City of Pasadena', 'kind': 'named_place'},
                                 {'name': 'Harris County, Texas', 'kind': 'named_place'},
                                 {'name': 'Texas', 'kind': 'statewide'}]}}
BRACKETS = {'format': 'texas-bill-brackets-v1',
            'places': {'48201': ['Harris County', 4731145], '48157': ['Fort Bend County', 822779],
                       '48301': ['Loving County', 64]},
            'bills': {'SB3': {'c': [{'s': 'new', 'k': 'county', 't': 'a county with a population of more than four million',
                                     'p': ['48201']},
                                    {'s': 'existing', 'k': 'county', 't': 'population of less than 100', 'p': ['48301']},
                                    {'s': 'new', 'k': 'county', 't': 'population of 800,000', 'p': ['48157'], 'rel': 'near'},
                                    {'s': 'changed', 'k': 'county', 't': 'population of 1,000', 'p': ['48301'], 'census': 2010},
                                    {'s': 'new', 'k': 'county', 't': 'population of more than 10', 'p': None, 'n': 250}]},
                      'HB9': {'c': [{'s': 'new', 'k': 'county', 't': 'population of 5', 'p': ['48201']}]}}}


class Slugs(unittest.TestCase):
    def test_slugs_match_the_app(self):
        for name, slug in json.loads((ROOT / 'tests/fixtures/counties.json').read_text('utf-8'))['slugs']:
            self.assertEqual(c.county_slug(name), slug, name)
            self.assertEqual(c.county_path(name), f'county/{slug}')

    def test_the_real_tables_load_and_every_county_has_a_distinct_slug(self):
        tables = c.load_tables(c.default_tables())
        self.assertEqual(len(tables['counties']), 254)
        self.assertEqual(len({c.county_slug(n) for n in tables['counties']}), 254)
        self.assertIsNone(c.load_tables(None))
        self.assertIsNone(c.load_tables(ROOT / 'missing.json'))

    def test_the_data_run_finds_the_tables_from_the_code_the_server_unpacks(self):
        # texas-bill-data unpacks scripts/ and data/census only; the tables come from the published release.
        with tempfile.TemporaryDirectory() as tmp:
            code, current, live = Path(tmp) / 'code', Path(tmp) / 'current', Path(tmp) / 'live'
            shutil.copytree(ROOT / 'scripts', code / 'scripts', ignore=shutil.ignore_patterns('__pycache__', 'og_art'))
            shutil.copytree(ROOT / 'data/census', code / 'data/census')
            (current / 'data/geo').mkdir(parents=True)
            shutil.copy(ROOT / 'data/geo/districts.json', current / 'data/geo/districts.json')
            (current / 'shell.html').write_text(SHELL, encoding='utf-8')
            live.mkdir()
            (live / 'bills.json').write_text(json.dumps(SNAPSHOT), encoding='utf-8')
            run = subprocess.run([sys.executable, str(code / 'scripts/build_feeds.py'), '--snapshot', str(live / 'bills.json'),
                                  '--out', str(live / 'feeds'), '--shell', str(current / 'shell.html'), '--no-indexnow'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(len(list((live / 'share/county').glob('*.html'))), 254)
            self.assertIn(f'{SITE}county/fort-bend', (live / 'sitemaps/groups.xml').read_text(encoding='utf-8'))
            (current / 'data/geo/districts.json').unlink()
            run = subprocess.run(run.args, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('District tables missing', run.stderr)


class Matching(unittest.TestCase):
    def test_review_places_cities_and_captions_name_counties(self):
        self.assertEqual(c.named_counties(SNAPSHOT['bills'][1], REVIEWS['HB2'], TABLES),
                         {'Harris': ['Names Pasadena', 'Names Harris County']})
        self.assertEqual(c.named_counties(SNAPSHOT['bills'][0], None, TABLES), {'Fort Bend': ['Names Fort Bend County']})
        self.assertEqual(c.named_counties(SNAPSHOT['bills'][3], None, TABLES), {})  # A city outside the tables' counties.

    def test_only_the_bills_own_listed_county_limits_count(self):
        hits = c.bracket_counties(BRACKETS, c.census_county_names(BRACKETS))
        self.assertEqual(hits, {'Harris': {'SB3': 'more than four million', 'HB9': '5'}})

    def test_members_by_chamber_largest_share_first_coded_only(self):
        members = c.county_members('Harris', TABLES, ROSTER)
        self.assertEqual([(m['code'], s) for m, s in members], [('A1001', 0.05), ('A1002', 0.04), ('A1003', 0.2)])
        self.assertEqual(c.county_members('Fort Bend', TABLES, ROSTER), [])

    def test_county_data_skips_bills_not_in_the_snapshot(self):
        data = c.county_data(SNAPSHOT, REVIEWS, TABLES, BRACKETS)
        self.assertEqual([b['id'] for b, _t in data['Harris']['brackets']], ['SB3'])
        self.assertEqual([b['id'] for b, _r in data['Harris']['named']], ['HB2'])
        self.assertFalse(c.indexed(data['Loving']))


class Pages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.share = Path(tmp.name)
        self.changed = []
        self.paths = c.write_county_pages(SNAPSHOT, REVIEWS, ROSTER, TABLES, BRACKETS, self.share, SITE, SHELL, self.changed)

    def page(self, rel):
        return (self.share / f'{rel}.html').read_text('utf-8')

    def test_every_county_is_written_but_only_the_reached_ones_are_listed(self):
        self.assertEqual(self.paths, ['counties', 'county/fort-bend', 'county/harris'])
        self.assertTrue((self.share / 'county/loving.html').exists())
        self.assertEqual(sorted(self.changed), ['counties', 'county/fort-bend', 'county/harris'])

    def test_a_county_page_lists_its_bills_and_members_and_passes_the_crawl_checker(self):
        page = self.page('county/harris')
        self.assertIn('<link rel="canonical" href="https://billatlas.org/county/harris">', page)
        self.assertIn('data-static-view="county:harris"', page)
        self.assertNotIn('name="robots"', page.split('</head>')[0])
        self.assertIn('href="https://billatlas.org/bill/HB2">HB 2</a>', page)
        self.assertIn('<small>Names Pasadena</small>', page)
        self.assertIn('Counties with a population of more than four million', page)
        self.assertIn('href="https://billatlas.org/member/A1001/ann-lee">Ann Lee</a>, House District 133 (part: 5% of the county)', page)
        found = cp.inspect(page, SITE + 'county/harris')
        self.assertEqual(found['failures'], [])
        self.assertEqual(set(found['jsonld']), {'CollectionPage', 'BreadcrumbList'})

    def test_a_county_no_bill_reaches_is_noindex(self):
        page = self.page('county/loving')
        self.assertIn('<meta name="robots" content="noindex, follow">', page)
        self.assertIn('No bill names Loving County or a city in it yet.', page)

    def test_the_index_links_every_county_with_its_count(self):
        page = self.page('counties')
        self.assertIn('data-static-view="page:counties"', page)
        self.assertIn('<a href="https://billatlas.org/county/harris">Harris County</a> (2 bills)', page)
        self.assertIn('<a href="https://billatlas.org/county/loving">Loving County</a></li>', page)
        self.assertEqual(cp.inspect(page, SITE + 'counties')['failures'], [])

    def test_nothing_without_the_shell_the_tables_or_bills(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(c.write_county_pages(SNAPSHOT, REVIEWS, ROSTER, TABLES, BRACKETS, Path(other), SITE, None), [])
            self.assertEqual(c.write_county_pages(SNAPSHOT, REVIEWS, ROSTER, None, BRACKETS, Path(other), SITE, SHELL), [])
            self.assertEqual(c.write_county_pages({'bills': []}, REVIEWS, ROSTER, TABLES, BRACKETS, Path(other), SITE, SHELL), [])
            self.assertEqual(list(Path(other).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
