"""Static guide pages: /guide/<slug> from the agent build's list, inside the shell, with the app's own body markup."""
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
from atlas.feeds import guides as g
from atlas.feeds import share as feeds_share
from atlas.feeds import site_pages as feeds_site_pages
from atlas.feeds.sitemaps import sitemap_entries

SITE = 'https://billatlas.org/'
SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
ONE = {'slug': 'data-centers', 'title': 'HB 5 & data centers', 'summary': 'What <b>HB 5</b> would do.',
       'topic': {'slug': 'data-centers', 'name': 'Data centers'}, 'bills': ['HB5', 'SB12'],
       'html': '<p class="guide-topic">Topic: <a class="text-link" href="/topic/data-centers">Data centers</a></p>'}
OTHER = {**ONE, 'slug': 'water', 'title': 'Water bills'}
DATA = {'guides': [ONE, {**ONE, 'slug': '../x'}, {**ONE, 'slug': 'data-centers\n'}, {**ONE, 'slug': 'Bad Slug'},
                   {**ONE, 'slug': 'no-title', 'title': ' '}, {**ONE, 'slug': 'no-topic', 'topic': None},
                   {**ONE, 'slug': 'bad-topic', 'topic': {'slug': 'Data Centers', 'name': 'Data centers'}},
                   {**ONE, 'slug': 'bad-bills', 'bills': ['../x']}, {**ONE, 'slug': 'no-html', 'html': ''}, 'junk']}


class GuidePages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.share, self.changed = Path(tmp.name), []

    def write(self, data=DATA, shell=SHELL):
        return g.write_guide_pages(data, self.share, SITE, shell, self.changed)

    def test_pages_and_sitemap(self):
        paths = self.write()
        self.assertEqual(paths, ['guide/data-centers'])
        self.assertEqual(self.changed, paths)
        page = (self.share / 'guide/data-centers.html').read_text('utf-8')
        for text in ('<title>HB 5 &amp; data centers · Bill Atlas</title>',
                     f'<link rel="canonical" href="{SITE}guide/data-centers">',
                     'data-static-view="guide:data-centers"',
                     '<h1 id="page-title">HB 5 &amp; data centers</h1>',
                     '<p id="page-subtitle">What &lt;b&gt;HB 5&lt;/b&gt; would do.</p>', ONE['html'],
                     '<meta name="page-version" content="', '"@type":"CollectionPage"', '"@type":"BreadcrumbList"',
                     f'"url":"{SITE}bill/HB5"', f'"item":"{SITE}topic/data-centers"',
                     f'"item":"{SITE}guide/data-centers"'):
            self.assertIn(text, page)
        self.assertEqual([p.name for p in (self.share / 'guide').iterdir()], ['data-centers.html'])
        self.assertEqual(cp.main(['--fixtures', str(self.share)]), 0)
        listed = dict(sitemap_entries({'bills': []}, SITE, paths=paths)['groups'])
        self.assertEqual(sorted(listed), sorted(SITE + p for p in paths))

    def test_a_guide_taken_off_the_list_loses_its_page_and_a_missing_list_changes_nothing(self):
        self.write({'guides': [ONE, OTHER]})
        self.assertTrue((self.share / 'guide/water.html').exists())
        self.write({'guides': [ONE]})
        self.assertEqual([p.name for p in (self.share / 'guide').iterdir()], ['data-centers.html'])
        for nothing in (None, {}, {'guides': None}, {'guides': 'nope'}):
            self.assertEqual(self.write(nothing), [])
        self.assertEqual(self.write(shell=None), [])
        self.assertTrue((self.share / 'guide/data-centers.html').exists())
        self.write({'guides': []})
        self.assertEqual(list((self.share / 'guide').iterdir()), [])
        with tempfile.TemporaryDirectory() as tmp:
            fresh = Path(tmp)
            self.assertEqual(g.write_guide_pages({'guides': None}, fresh, SITE, SHELL, []), [])
            self.assertEqual(g.write_guide_pages(DATA, fresh, SITE, None, []), [])
            self.assertEqual(list(fresh.iterdir()), [])


GUIDE = {'slug': 'data-centers', 'title': 'Data <centers> & bills', 'summary': 'What <b>HB 5</b> would do.',
         'topic': {'slug': 'environment-and-water', 'name': 'Environment & water'}, 'bills': ['HB1'], 'html': '<p>Body</p>'}
BILL = {'id': 'HB1', 'caption': 'Relating to water.'}
GROUP_DATA = {'format': feeds_site_pages.SITE_PAGES_FORMAT,
              'topics': [{'slug': 'environment-and-water', 'name': 'Environment & water', 'bills': ['HB1']},
                         {'slug': 'immigration', 'name': 'Immigration', 'bills': []}],
              'agencies': [{'id': 'txdot', 'name': 'Texas Department of Transportation', 'bills': ['HB1']}],
              'guides': [GUIDE]}
GUIDE_LINE = ('<p class="guide-link">Guide: <a href="https://billatlas.org/guide/data-centers">'
              'Data &lt;centers&gt; &amp; bills</a>. What &lt;b&gt;HB 5&lt;/b&gt; would do.</p>')


def content(page: str) -> str:
    return page.split('<!--content-->', 1)[1].split('<!--/content-->', 1)[0]


class GuideLinks(unittest.TestCase):
    def html_files(self, folder):
        return {str(p.relative_to(folder)): p.read_bytes() for p in Path(folder).rglob('*.html')}

    def test_guide_entries_and_bill_guides_skip_a_malformed_list(self):
        for guides in (5, None, 'nope', {'slug': 'data-centers'}):
            self.assertEqual(g.guide_entries({'guides': guides}), [])
        self.assertEqual(feeds_site_pages.guide_entries(GROUP_DATA), [GUIDE])
        self.assertEqual(g.bill_guides({'guides': [GUIDE]}), {'HB1': [('data-centers', 'Data <centers> & bills')]})
        self.assertEqual(g.bill_guides({'guides': 5}), {})

    def test_a_listed_bill_links_its_guide_and_an_unlisted_bill_does_not(self):
        snap = {'bills': [BILL]}
        line = '<p class="guide-link">Part of the guide <a href="https://billatlas.org/guide/data-centers">Data &lt;centers&gt; &amp; bills</a></p>'
        page = feeds_share.share_page(BILL, SITE, shell=SHELL, guides=[('data-centers', 'Data <centers> & bills')])
        self.assertIn(line, page)
        self.assertNotIn('Part of the guide', feeds_share.share_page(BILL, SITE, shell=SHELL, guides=[]))
        for guides in (None, {}):
            self.assertNotIn('Part of the guide', feeds_share.share_page(
                BILL, SITE, shell=SHELL, guides=guides and guides.get(BILL['id'])))
        with tempfile.TemporaryDirectory() as folder:
            feeds_share.write_share_pages(snap, Path(folder), shell=SHELL,
                                          guides={'HB1': [('data-centers', 'Data <centers> & bills')]})
            self.assertIn(line, (Path(folder) / 'HB1.html').read_text('utf-8'))
        with tempfile.TemporaryDirectory() as folder:
            feeds_share.write_share_pages(snap, Path(folder), shell=SHELL,
                                          guides={'HB9': [('data-centers', 'Data <centers> & bills')]})
            self.assertNotIn('Part of the guide', (Path(folder) / 'HB1.html').read_text('utf-8'))

    def test_static_bill_output_without_guides_is_unchanged(self):
        args = (BILL, SITE, None, None, True, None, None, None)
        plain = feeds_share.share_body(*args)
        self.assertEqual(feeds_share.share_body(*args, guides=None), plain)
        self.assertEqual(feeds_share.share_body(*args, guides=[]), plain)
        self.assertEqual(feeds_share.share_page(BILL, SITE, shell=SHELL, guides=None),
                         feeds_share.share_page(BILL, SITE, shell=SHELL))
        with tempfile.TemporaryDirectory() as root:
            folders = [Path(root) / name for name in ('omitted', 'none', 'other')]
            feeds_share.write_share_pages({'bills': [BILL]}, folders[0], shell=SHELL)
            feeds_share.write_share_pages({'bills': [BILL]}, folders[1], shell=SHELL, guides=None)
            feeds_share.write_share_pages({'bills': [BILL]}, folders[2], shell=SHELL,
                                          guides={'HB9': [('data-centers', 'Data <centers> & bills')]})
            self.assertEqual(self.html_files(folders[0]), self.html_files(folders[1]))
            self.assertEqual(self.html_files(folders[0]), self.html_files(folders[2]))

    def test_a_topic_page_links_its_guide_and_no_other_page_does(self):
        with tempfile.TemporaryDirectory() as folder:
            feeds_site_pages.write_group_pages(GROUP_DATA, {'bills': [BILL]}, Path(folder), shell=SHELL)
            env = content((Path(folder) / 'topic/environment-and-water.html').read_text('utf-8'))
            self.assertIn(GUIDE_LINE, env)
            self.assertLess(env.index('<h1>Environment &amp; water</h1>'), env.index(GUIDE_LINE))
            self.assertLess(env.index(GUIDE_LINE), env.index('<h2>'))
            for path in ('topic/immigration.html', 'agency/txdot.html'):
                body = content((Path(folder) / path).read_text('utf-8'))
                self.assertNotIn('class="guide-link"', body, path)
                self.assertNotIn('/guide/', body, path)

    def test_group_page_and_write_output_without_a_matching_guide_are_unchanged(self):
        args = ('topic', 'immigration', 'Immigration', [], {})
        self.assertEqual(feeds_site_pages.group_page(*args, SHELL, SITE, guides=[GUIDE]),
                         feeds_site_pages.group_page(*args, SHELL))
        agency = ('agency', 'txdot', 'Texas Department of Transportation', ['HB1'], {'HB1': BILL})
        self.assertEqual(feeds_site_pages.group_page(*agency, SHELL, SITE, guides=[GUIDE]),
                         feeds_site_pages.group_page(*agency, SHELL))
        topic = ('topic', 'environment-and-water', 'Environment & water', ['HB1'], {'HB1': BILL})
        self.assertIn(GUIDE_LINE, feeds_site_pages.group_page(*topic, SHELL, SITE, guides=[GUIDE]))
        self.assertNotIn('guide-link', feeds_site_pages.group_page(*topic, SHELL))
        no_guides = {k: v for k, v in GROUP_DATA.items() if k != 'guides'}
        outputs = []
        for data in (no_guides, {**no_guides, 'guides': []}, {**no_guides, 'guides': 5}):
            with tempfile.TemporaryDirectory() as folder:
                feeds_site_pages.write_group_pages(data, {'bills': [BILL]}, Path(folder), shell=SHELL)
                outputs.append(self.html_files(folder))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])


if __name__ == '__main__':
    unittest.main()
