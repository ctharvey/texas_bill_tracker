"""Static article pages (#53): /articles and /articles/<slug> from the agent build's list, with the weekly pages."""
import json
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
from atlas.feeds import articles as a
from atlas.feeds.sitemaps import sitemap_entries

SITE = 'https://billatlas.org/'
SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
ONE = {'slug': 'hb5-roads', 'title': 'HB 5 & roads', 'date': '2026-12-11', 'summary': 'What HB 5 would do.', 'bills': ['HB5', 'SB12'],
       'ai': True, 'html': '<p>Text with <a class="text-link" href="/bill/HB5">HB 5</a>.</p>'}
DATA = {'articles': [ONE, {**ONE, 'slug': 'by-a-person', 'title': 'By a person', 'ai': False}, {**ONE, 'slug': '../x'},
                     {**ONE, 'slug': 'no-date', 'date': 'soon'}, {**ONE, 'slug': 'no-bills', 'bills': []}, 'junk']}


class ArticlePages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.live, self.share, self.changed = Path(tmp.name), Path(tmp.name) / 'share', []
        (self.live / 'weeks').mkdir(); self.share.mkdir()
        (self.live / 'weeks/index.json').write_text(json.dumps({'weeks': [['2027-01-11', '2027-01-17', 1200, 3]]}), encoding='utf-8')

    def write(self, data=DATA, shell=SHELL):
        return a.write_article_pages(data, self.live, self.share, SITE, shell, self.changed)

    def test_pages_and_sitemap(self):
        paths = self.write()
        self.assertEqual(paths, ['articles', 'articles/hb5-roads', 'articles/by-a-person'])
        self.assertEqual(self.changed, paths)
        page = (self.share / 'articles/hb5-roads.html').read_text('utf-8')
        for text in ('<title>HB 5 &amp; roads · Bill Atlas</title>', a.AI_NOTE, ONE['html'], 'data-static-view="article:hb5-roads"',
                     f'<link rel="canonical" href="{SITE}articles/hb5-roads">', f'href="{SITE}bill/SB12">SB 12</a>', '"datePublished"'):
            self.assertIn(text, page)
        self.assertNotIn(a.AI_NOTE, (self.share / 'articles/by-a-person.html').read_text('utf-8'))
        index = (self.share / 'articles.html').read_text('utf-8')
        self.assertIn(f'<a href="{SITE}articles/hb5-roads">HB 5 &amp; roads</a> <small>Dec 11, 2026', index)
        self.assertEqual(index.count('Written by AI'), 1)
        self.assertIn(f'<a href="{SITE}week/2027-01-11">Jan 11 to 17, 2027</a> <small>1,200 filed · 3 moved forward</small>', index)
        self.assertEqual(cp.main(['--fixtures', str(self.share)]), 0)
        listed = dict(sitemap_entries({'bills': []}, SITE, paths=paths)['groups'])
        self.assertEqual(sorted(listed), sorted(SITE + p for p in paths))

    def test_an_article_taken_off_the_list_loses_its_page_and_a_missing_list_changes_nothing(self):
        self.write()
        for nothing in (None, {}, {'articles': None}):
            self.assertEqual(self.write(nothing), [])
        self.assertEqual(self.write(shell=None), [])
        self.assertTrue((self.share / 'articles/hb5-roads.html').exists())
        self.write({'articles': [DATA['articles'][1]]})
        self.assertEqual([p.name for p in (self.share / 'articles').iterdir()], ['by-a-person.html'])

    def test_the_words_match_the_app(self):
        view = (ROOT / 'src/features/articles/view.js').read_text('utf-8')
        self.assertIn(a.AI_NOTE, view)
        self.assertIn(a.LIST_DESCRIPTION, (ROOT / 'src/core/routes.js').read_text('utf-8'))


if __name__ == '__main__':
    unittest.main()
