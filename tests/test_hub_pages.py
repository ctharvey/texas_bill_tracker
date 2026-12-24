"""The agencies, explorer and review pages (#56): real static pages inside the site shell instead of the bare shell,
which named the home page as their canonical. /agencies is indexed and links every agency page; /explorer and
/review are not indexed but name their own address."""
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))  # Linux-only lock; unused by these tests.
from atlas.feeds import site_pages
from atlas.feeds import sitemaps
import check_pages
import deploy_static as deploy

SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
SNAPSHOT = {'bills': [{'id': f'HB{n}', 'caption': f'Relating to water {n}.'} for n in range(1, 6)] + [{'id': 'SB2'}]}
DATA = {'format': 'texas-bill-atlas-site-pages-v1', 'topics': [
    {'slug': 'environment-and-water', 'name': 'Environment & water', 'bills': ['HB5', 'HB4', 'HB3', 'HB9999']},
    {'slug': 'immigration', 'name': 'Immigration', 'bills': []},
], 'agencies': [
    {'id': 'tceq', 'name': 'Texas Commission on Environmental Quality', 'bills': ['HB5', 'HB4']},
    {'id': 'txdot', 'name': 'Texas Department of Transportation', 'bills': ['SB2', 'HB1', 'HB2', 'HB9999']},
    {'id': 'gone', 'name': 'Only unknown bills', 'bills': ['HB9999']},
    {'id': 'Bad Id', 'name': 'Bad', 'bills': ['SB2']},
]}


def content(page: str) -> str:
    return page.split('<!--content-->', 1)[1].split('<!--/content-->', 1)[0]


def head(page: str) -> str:
    return page.split('<!--head-->', 1)[1].split('<!--/head-->', 1)[0]


class HubPages(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.changed = []
        self.paths = site_pages.write_hub_pages(DATA, SNAPSHOT, self.tmp, shell=SHELL, changed=self.changed)
        self.read = lambda rel: (self.tmp / rel).read_text('utf-8')

    def test_three_pages_only_agencies_listed_and_submitted(self):
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ['agencies.html', 'explorer.html', 'review.html'])
        self.assertEqual(self.paths, ['agencies'])
        self.assertEqual(self.changed, ['agencies'])

    def test_each_names_itself_not_the_home_page(self):
        for name, view in (('agencies', 'agencies'), ('explorer', 'all'), ('review', 'review')):
            page = self.read(f'{name}.html')
            self.assertIn(f'<link rel="canonical" href="https://billatlas.org/{name}">', page, name)
            self.assertNotIn('<link rel="canonical" href="https://billatlas.org/">', page, name)
            self.assertIn(f'data-static-view="page:{view}"', page, name)
            self.assertEqual(head(page).count('<title>'), 1, name)
            self.assertNotIn('90th Legislature</title>', head(page), name)  # Not the shell's home title.
            self.assertIn(f'<meta name="description" content="{site_pages.HUB_DESCRIPTIONS[name]}">', page, name)

    def test_agencies_is_indexed_and_links_every_agency_page(self):
        page = self.read('agencies.html')
        self.assertNotIn('name="robots"', page)
        self.assertIn('<title>Texas state agencies · Texas Bill Atlas</title>', page)
        body = content(page)
        self.assertIn('2 Texas state agencies could be affected by bills in the 90th Texas Legislature.', body)
        # Most bills first; only bills in the snapshot count; an agency with none of them and a bad id are left out.
        self.assertIn('<a href="https://billatlas.org/agency/txdot">Texas Department of Transportation</a>: 3 bills', body)
        self.assertIn('<a href="https://billatlas.org/agency/tceq">Texas Commission on Environmental Quality</a>: 2 bills', body)
        self.assertLess(body.index('agency/txdot'), body.index('agency/tceq'))
        self.assertNotIn('agency/gone', body)
        self.assertNotIn('Bad Id', body)
        self.assertIn('not confirmed legal obligations', body)
        ld = check_pages.ld_types([b.split('>', 1)[1].split('</script>', 1)[0]
                                  for b in head(page).split('<script type="application/ld+json"')[1:]])
        self.assertEqual(sorted(ld), ['BreadcrumbList', 'CollectionPage'])
        self.assertEqual(sorted(ld), sorted(check_pages.expected_ld('https://billatlas.org/agencies')))

    def test_explorer_is_noindex_follow_with_topic_links(self):
        page = self.read('explorer.html')
        self.assertIn('<meta name="robots" content="noindex, follow">', page)
        body = content(page)
        self.assertIn('Search and filter all 6 bills filed in the 90th Texas Legislature', body)
        self.assertIn('<a href="https://billatlas.org/topic/environment-and-water">Environment &amp; water</a>: 3 bills', body)
        self.assertIn('<a href="https://billatlas.org/topic/immigration">Immigration</a>: 0 bills', body)
        for path in ('today', 'agencies', 'law'):
            self.assertIn(f'href="https://billatlas.org/{path}"', body, path)

    def test_review_is_noindex_follow(self):
        page = self.read('review.html')
        self.assertIn('<meta name="robots" content="noindex, follow">', page)
        self.assertIn('<title>Full-text review · Texas Bill Atlas</title>', page)
        self.assertIn('href="https://billatlas.org/about/method"', content(page))

    def test_missing_input(self):
        other = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other)
        self.assertEqual(site_pages.write_hub_pages(DATA, SNAPSHOT, other, shell=None), [])
        self.assertEqual(list(other.iterdir()), [])
        # Without the agent's lists only the review page, which needs none, is written; nothing is removed.
        self.assertEqual(site_pages.write_hub_pages(None, SNAPSHOT, self.tmp, shell=SHELL), [])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ['agencies.html', 'explorer.html', 'review.html'])

    def test_sitemap_puts_agencies_with_the_pages(self):
        rows = sitemaps.sitemap_entries(SNAPSHOT, paths=self.paths, pages_data=DATA)
        self.assertIn(('https://billatlas.org/agencies', None), rows['pages'])
        listed = [loc for r in rows.values() for loc, _d in r]
        self.assertNotIn('https://billatlas.org/explorer', listed)
        self.assertNotIn('https://billatlas.org/review', listed)

    def test_descriptions_are_the_apps(self):
        routes = (ROOT / 'src/core/routes.js').read_text('utf-8')
        for name, text in site_pages.HUB_DESCRIPTIONS.items():
            self.assertIn(f"description: '{text}'", routes, name)

    def test_checker_addresses(self):
        root = Path('/share')
        for name in ('agencies', 'explorer', 'review'):
            self.assertEqual(check_pages.fixture_address(root / f'{name}.html', root, check_pages.SITE),
                             f'https://billatlas.org/{name}')


if __name__ == '__main__':
    unittest.main()
