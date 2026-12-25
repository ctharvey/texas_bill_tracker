"""District pages (#39): /districts and /district/<chamber>/<n>, with who represents the district, the counties it
covers and their bills; a district with no member is noindex and left out of the sitemap."""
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
from atlas.feeds import districts as d
from atlas.feeds.counties import load_tables, default_tables
from atlas.feeds.sitemaps import sitemap_entries

SITE = 'https://billatlas.org/'
SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
TABLES = {'format': 'texas-bill-districts-v1', 'counties': {},
          'districts': {'house': {'6': {'counties': {'Smith': 0.4, 'Gregg': 1.0}}}, 'senate': {'1': {'counties': {'Bowie': 1.0}}}}}
ROSTER = {'house|Doe': {'chamber': 'house', 'code': 'A1001', 'full_name': 'Jane Doe', 'display_name': 'Doe', 'district': '6',
                        'party': 'Republican', 'service': [{'chamber': 'house', 'district': '6', 'years': '2019 - 2027'},
                                                           {'chamber': 'house', 'district': '6', 'years': '2021 - 2023'}]},
          'senate|Ray': {'chamber': 'senate', 'code': 'A1002', 'full_name': 'Al Ray', 'display_name': 'Ray', 'district': '1',
                         'party': 'Democratic', 'party_basis': 'election', 'service': []},
          'house|Old': {'chamber': 'house', 'display_name': 'Old', 'district': '7'}}
SNAPSHOT = {'bills': [
    {'id': 'HB1', 'caption': 'Relating to roads.', 'authors': 'Doe', 'last_action_date': '2026-11-20'},
    {'id': 'HB2', 'caption': 'Relating to water.', 'coauthors': 'Doe', 'last_action_date': '2026-11-22'},
    {'id': 'SB3', 'caption': 'Relating to schools.', 'authors': 'Ray', 'last_action_date': '2026-11-10'}]}


class Helpers(unittest.TestCase):
    def test_paths_and_labels(self):
        self.assertEqual(d.district_path('house', '6'), 'district/house/6')
        self.assertEqual(d.district_label('senate', 31), 'Texas Senate District 31')

    def test_members_coded_only_and_counties_whole_first(self):
        self.assertEqual([m['code'] for m in d.district_members(ROSTER, 'house', 6)], ['A1001'])
        self.assertEqual(d.district_members(ROSTER, 'house', 7), [])
        self.assertEqual(d.district_counties(TABLES, 'house', 6), [('Gregg', 1.0), ('Smith', 0.4)])
        self.assertEqual(d.district_counties(None, 'house', 6), [])
        self.assertEqual(d.first_year(ROSTER['house|Doe']), 2019)
        self.assertIsNone(d.first_year(ROSTER['senate|Ray']))

    def test_the_real_tables_cover_every_district(self):
        tables = load_tables(default_tables())
        for chamber, (_name, count) in d.CHAMBERS.items():
            for n in range(1, count + 1):
                self.assertTrue(d.district_counties(tables, chamber, n), f'{chamber} {n}')


class Pages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.share = Path(tmp.name)
        self.changed = []
        self.paths = d.write_district_pages(SNAPSHOT, ROSTER, TABLES, self.share, SITE, SHELL, self.changed)

    def page(self, rel):
        return (self.share / f'{rel}.html').read_text('utf-8')

    def test_every_district_is_written_but_only_those_with_a_member_are_listed(self):
        self.assertEqual(self.paths, ['districts', 'district/house/6', 'district/senate/1'])
        self.assertEqual(len(list((self.share / 'district/house').iterdir())), 150)
        self.assertEqual(len(list((self.share / 'district/senate').iterdir())), 31)
        self.assertEqual(sorted(self.changed), ['district/house/6', 'district/senate/1', 'districts'])

    def test_a_district_page_names_its_member_counties_and_bills_and_passes_the_crawl_checker(self):
        page = self.page('district/house/6')
        self.assertIn('<link rel="canonical" href="https://billatlas.org/district/house/6">', page)
        self.assertIn('data-static-view="district:house-6"', page)
        self.assertNotIn('name="robots"', page.split('</head>')[0])
        self.assertIn('Texas House District 6 is represented by Rep. Jane Doe (Republican)', page)
        self.assertIn('Republican · In the Legislature since 2019.', page)
        self.assertIn('href="https://billatlas.org/member/A1001/jane-doe">Their member page</a>', page)
        self.assertIn('href="https://billatlas.org/county/smith">Smith County</a> <small>(part: 40% of the county)</small>', page)
        # Newest action first, with the role.
        self.assertLess(page.index('bill/HB2"'), page.index('bill/HB1"'))
        self.assertIn('<small>Coauthor</small>', page)
        found = cp.inspect(page, SITE + 'district/house/6')
        self.assertEqual(found['failures'], [])
        self.assertEqual(set(found['jsonld']), {'CollectionPage', 'BreadcrumbList'})

    def test_a_member_elect_on_the_ballot_party(self):
        page = self.page('district/senate/1')
        self.assertIn('Democratic (2026 ballot, unofficial) · Member-elect.', page)

    def test_a_district_with_no_member_is_noindex(self):
        page = self.page('district/house/7')
        self.assertIn('<meta name="robots" content="noindex, follow">', page)
        self.assertIn('No member is listed for Texas House District 7 yet.', page)

    def test_the_index_links_every_district_with_its_member(self):
        page = self.page('districts')
        self.assertIn('data-static-view="page:districts"', page)
        self.assertIn('<a href="https://billatlas.org/district/house/6">District 6</a>: Jane Doe</li>', page)
        self.assertIn('<a href="https://billatlas.org/district/house/7">District 7</a></li>', page)
        self.assertEqual(cp.inspect(page, SITE + 'districts')['failures'], [])

    def test_district_pages_go_in_the_groups_sitemap(self):
        rows = sitemap_entries({'bills': []}, SITE, paths=self.paths)
        self.assertEqual(sorted(u for u, _ in rows['groups']),
                         [SITE + 'district/house/6', SITE + 'district/senate/1', SITE + 'districts'])

    def test_check_pages_serves_the_fixture_addresses(self):
        self.assertEqual(cp.fixture_address(self.share / 'district/house/6.html', self.share, SITE), SITE + 'district/house/6')
        self.assertEqual(cp.fixture_address(self.share / 'districts.html', self.share, SITE), SITE + 'districts')

    def test_nothing_without_the_shell_or_a_roster(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(d.write_district_pages(SNAPSHOT, ROSTER, TABLES, Path(other), SITE, None), [])
            self.assertEqual(d.write_district_pages(SNAPSHOT, {}, TABLES, Path(other), SITE, SHELL), [])
            self.assertEqual(list(Path(other).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
