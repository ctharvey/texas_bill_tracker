"""Law sections and chapters with no static page, rendered on request by the sync service (law_on_demand.py):
noindex (except the search codes' sections, #60), self canonical, current text, a real 404 for keys not in the law
copy."""
import http.client
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))  # Linux-only lock; unused by these tests.
import check_pages as cp
import deploy_static as deploy
import law_on_demand as lod
from atlas import service as svc
from test_law_context import write_law

SHELL = deploy.shell_page((ROOT / 'index.html').read_text(encoding='utf-8').encode()).decode()
SITE = 'https://billatlas.org/'
STATUTES = {'sections': {'GV 2271.002': {'h': 'PROVISION REQUIRED IN CONTRACT', 'b': [['HB10', 'm']]}},
            'chapters': {'GV 2271': {'h': 'PROHIBITION ON CONTRACTS', 'b': [['SB5', 'r']]}}}


def head(page: str) -> str:
    return page.split('</head>', 1)[0]


def content(page: str) -> str:
    return page.split('<!--content-->', 1)[1].split('<!--/content-->', 1)[0]


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.law = write_law(self.base)
        self.statutes = self.base / 'statutes.json'
        self.statutes.write_text(json.dumps(STATUTES), 'utf-8')
        self.shell = self.base / 'shell.html'
        self.shell.write_text(SHELL, 'utf-8')
        self.pages = lod.LawPages(self.law, self.statutes, self.shell)
        (self.base / 'bills.json').write_text('{"bills": []}', 'utf-8')
        store = svc.Store(self.base / 'sync.db'); self.addCleanup(store.close)
        self.app = svc.App(store, svc.Snapshot(self.base / 'bills.json'), law_pages=self.pages)

    def get(self, path, method='GET', peer='203.0.113.9'):
        try:
            status, headers, body = self.app.handle(method, path, {}, None, peer)
        except svc.Rejected as error:
            return error.status, {}, error.message
        return status, headers, body.decode('utf-8')


def write_versions(law: Path) -> None:
    """Health and Safety Code chapter 491 three times (491, 491.v2, 491.v3, as the live copy keeps chapters separate
    bills enacted with one number) and Alcoholic Beverage Code 43.01 twice in one chapter (#21)."""
    chapters = {
        ('HS', '491'): ('CHAPTER 491. IBOGAINE TREATMENT', [('491.001', 'DEFINITIONS.', 'Ibogaine means a drug.')]),
        ('HS', '491.v2'): ('CHAPTER 491. PATIENT ACCESS TO INVESTIGATIONAL SUN PROTECTION PRODUCTS',
                           [('491.001', 'DEFINITIONS.', 'Sun protection product means a lotion.'),
                            ('491.009', 'RULES.', 'The executive commissioner may adopt rules.')]),
        ('HS', '491.v3'): ('CHAPTER 491. ACCESS TO INDIVIDUALIZED INVESTIGATIONAL TREATMENTS',
                           [('491.001', 'DEFINITIONS.', 'Individualized treatment means a drug made for one patient.')]),
        ('AL', '43'): ('CHAPTER 43. GENERAL PROVISIONS',
                       [('43.01', 'SALES BY PERMITTEE.', 'A permittee may sell wine.'),
                        ('43.01', 'DELIVERY HOURS.', 'A permittee may deliver beer before noon.')]),
    }
    codes = {}
    for (code, number), (heading, sections) in chapters.items():
        (law / code).mkdir(exist_ok=True)
        body = f"# {code}, {heading}\n\n{heading}\n\n" + "".join(
            f"## Sec. {sid}. {title} {text}\n\n" for sid, title, text in sections)
        (law / code / f"{number}.md").write_text(body, "utf-8")
        codes.setdefault(code, {})[number] = {"heading": heading, "file": f"{code}/{number}.md", "sha256": "b" * 64,
                                              "sections": [[sid, f"Sec. {sid}. {title}"] for sid, title, _ in sections]}
    for code, entries in codes.items():
        (law / code / "index.json").write_text(json.dumps({"code": code, "chapters": entries}), "utf-8")
    top = json.loads((law / "index.json").read_text("utf-8"))
    top["codes"].update({"HS": {"name": "Health and Safety Code"}, "AL": {"name": "Alcoholic Beverage Code"}})
    (law / "index.json").write_text(json.dumps(top), "utf-8")


class Versions(Fixture):
    """Several laws gave one number to different sections or chapters (#21): every version is shown."""

    def setUp(self):
        super().setUp()
        write_versions(self.law)

    def test_a_section_in_every_version_of_its_chapter_shows_each_with_its_chapter_heading(self):
        status, _headers, page = self.get('/law/HS/491.001')
        self.assertEqual(status, 200)
        body = content(page)
        self.assertIn('<h2>Current law: 3 versions</h2>', body)
        self.assertIn('without saying which version they change', body)
        for name, text in [('Chapter 491: Ibogaine Treatment', 'Ibogaine means a drug.'),
                           ('Chapter 491: Patient Access to Investigational Sun Protection Products',
                            'Sun protection product means a lotion.'),
                           ('Chapter 491: Access to Individualized Investigational Treatments',
                            'Individualized treatment means a drug made for one patient.')]:
            self.assertIn(f'<h3>{name}</h3>', body)
            self.assertIn(text, body)
        self.assertLess(body.index('Ibogaine means'), body.index('Sun protection product'))
        self.assertIn('href="https://billatlas.org/live/law/HS/491.v2.md"', body)

    def test_a_section_only_a_later_version_has_opens_with_its_own_text(self):
        status, _headers, page = self.get('/law/HS/491.009')
        self.assertEqual(status, 200)
        body = content(page)
        self.assertIn('The executive commissioner may adopt rules.', body)
        self.assertIn('<h2>Current law</h2>', body)
        self.assertNotIn('versions', body.split('<h2>Links</h2>')[0].split('<h2>Current law</h2>')[1])

    def test_one_number_twice_in_a_chapter_shows_both_as_versions(self):
        _status, _headers, page = self.get('/law/AL/43.01')
        body = content(page)
        self.assertIn('<h2>Current law: 2 versions</h2>', body)
        self.assertIn('<h3>Version 1</h3>', body)
        self.assertIn('<h3>Version 2</h3>', body)
        first, second = body.split('<h3>Version 2</h3>')
        self.assertIn('A permittee may sell wine.', first)
        self.assertNotIn('before noon', first)
        self.assertIn('A permittee may deliver beer before noon.', second)

    def test_a_chapter_page_lists_every_version_and_its_sections(self):
        _status, _headers, page = self.get('/law/HS/491')
        body = content(page)
        self.assertIn('<h3>Chapter 491 · 3 versions in current law</h3>', body)
        self.assertIn('<h4>Version 1: Ibogaine Treatment</h4>', body)
        self.assertIn('<h4>Version 2: Patient Access to Investigational Sun Protection Products</h4>', body)
        self.assertIn('<h4>Version 3: Access to Individualized Investigational Treatments</h4>', body)
        self.assertIn('<a href="https://billatlas.org/law/HS/491.009">§ 491.009</a>', body)
        self.assertNotIn('<h3>Sections in this chapter</h3>', body)

    def test_version_addresses_stay_internal(self):
        status, _headers, _page = self.get('/law/HS/491.v2')
        self.assertEqual(status, 404)

    def test_a_chapter_with_one_version_is_unchanged(self):
        _status, _headers, page = self.get('/law/GV/403')
        self.assertNotIn('versions in current law', content(page))
        _status, _headers, page = self.get('/law/GV/2271.001')
        self.assertIn('<h2>Current law</h2>', content(page))


class SectionPages(Fixture):
    def test_an_untouched_section_has_its_own_head_and_current_text(self):
        status, headers, page = self.get('/law/GV/2271.001')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        self.assertEqual(headers['X-Robots-Tag'], 'noindex, follow')
        self.assertEqual(headers['Cache-Control'], 'no-cache')
        self.assertIn('<title>Texas Government Code § 2271.001: Definitions · Bill Atlas</title>', head(page))
        self.assertIn('<link rel="canonical" href="https://billatlas.org/law/GV/2271.001">', head(page))
        self.assertIn('<meta name="robots" content="noindex, follow">', head(page))
        self.assertIn('<section id="dynamic-content" data-static-view="law:GV 2271.001"', page)
        body = content(page)
        self.assertIn('No bill in the 90th Legislature changes this section yet', body)
        self.assertIn('<h2>Current law</h2>', body)
        self.assertIn('Boycott Israel', body)
        self.assertIn('<a href="https://billatlas.org/law/GV/2271">', body)  # Its chapter, rendered on request too.
        self.assertNotIn('<ul>\n\n</ul>', body)
        description = re.search(r'<meta name="description" content="([^"]*)"', page)[1]
        self.assertTrue(description.startswith('Government Code § 2271.001: Definitions. Its current text.'), description)

    def test_a_section_in_the_statute_index_lists_its_bills(self):
        # Between the index update and the data run writing its page, the on-demand page says the same thing.
        status, _headers, page = self.get('/law/GV/2271.002')
        self.assertEqual(status, 200)
        self.assertIn('/bill/HB10', content(page))
        self.assertIn('1 bill in the 90th Legislature would change this section', content(page))

    def test_the_page_passes_the_crawl_checker_rules_it_is_held_to(self):
        _status, _headers, page = self.get('/law/GV/2271.002')
        found = cp.inspect(page, SITE + 'law/GV/2271.002')
        self.assertEqual(found['failures'], [])
        self.assertEqual(found['canonical'], SITE + 'law/GV/2271.002')
        self.assertIn('noindex', found['robots'])

    def test_links_a_feed_only_when_a_bill_changes_the_section(self):
        # Crawlers followed the link on every section's page: half of one day's requests were 404s for missing feeds.
        _status, _headers, page = self.get('/law/GV/2271.001')
        self.assertNotIn('feeds/law/', page)
        self.assertNotIn('RSS feed', page)
        _status, _headers, page = self.get('/law/GV/2271.002')
        self.assertIn('href="https://billatlas.org/live/feeds/law/GV-2271.002.xml"', head(page))
        self.assertIn('href="https://billatlas.org/live/feeds/law/GV-2271.002.xml"', content(page))


class ChapterPages(Fixture):
    def test_links_a_feed_only_when_a_bill_changes_the_chapter(self):
        _status, _headers, page = self.get('/law/GV/403')
        self.assertNotIn('feeds/law/', page)
        self.assertNotIn('RSS feed', page)
        _status, _headers, page = self.get('/law/GV/2271')
        self.assertIn('href="https://billatlas.org/live/feeds/law/GV-2271.xml"', head(page))
        self.assertIn('href="https://billatlas.org/live/feeds/law/GV-2271.xml"', content(page))

    def test_an_untouched_chapter_lists_every_section(self):
        status, headers, page = self.get('/law/GV/403')
        self.assertEqual(status, 200)
        self.assertEqual(headers['X-Robots-Tag'], 'noindex, follow')
        self.assertIn('<link rel="canonical" href="https://billatlas.org/law/GV/403">', head(page))
        self.assertIn('<meta name="robots" content="noindex, follow">', head(page))
        self.assertIn('data-static-view="chapter:GV 403"', page)
        body = content(page)
        self.assertIn('No bill in the 90th Legislature changes this chapter yet', body)
        self.assertIn('<h3>Sections in this chapter</h3>', body)
        self.assertIn('<a href="https://billatlas.org/law/GV/403.606">§ 403.606</a>: CERTAIN PERSONS INELIGIBLE', body)

    def test_a_chapter_in_the_statute_index_lists_its_bills(self):
        _status, _headers, page = self.get('/law/GV/2271')
        self.assertIn('Bills that change the whole chapter', content(page))
        self.assertIn('/bill/SB5', content(page))
        self.assertIn('<a href="https://billatlas.org/law/GV/2271.002">', content(page))


class LowerCaseSuffix(Fixture):
    """The copy stores two Code of Criminal Procedure articles with a lower-case letter ("42.04a"); keys and addresses
    are upper case (#22)."""

    def setUp(self):
        super().setUp()
        (self.law / 'CR').mkdir()
        heading = 'CHAPTER 42. JUDGMENT AND SENTENCE'
        arts = [('42.04', 'RESTRICTIONS ON PROBATION.', 'Old article forty-two point oh four.'),
                ('42.04a', 'ISSUANCE OF MANDATE; JUDGMENTS FINAL.', 'The mandate issues when the judgment is final.')]
        (self.law / 'CR' / '42.md').write_text(f'# Code of Criminal Procedure, {heading}\n\n' + ''.join(
            f'## Art. {n}. {t} {x}\n\n' for n, t, x in arts), 'utf-8')
        (self.law / 'CR' / 'index.json').write_text(json.dumps({'code': 'CR', 'chapters': {'42': {
            'heading': heading, 'file': 'CR/42.md', 'sha256': 'b' * 64,
            'sections': [[n, f'Art. {n}. {t}'] for n, t, _ in arts]}}}), 'utf-8')
        top = self.law / 'index.json'
        index = json.loads(top.read_text('utf-8'))
        index['codes']['CR'] = {'name': 'Code of Criminal Procedure'}
        top.write_text(json.dumps(index), 'utf-8')

    def test_the_article_opens_at_its_upper_case_address_with_its_own_text(self):
        status, _headers, page = self.get('/law/CR/42.04A')
        self.assertEqual(status, 200)
        self.assertIn('<link rel="canonical" href="https://billatlas.org/law/CR/42.04A">', head(page))
        self.assertIn('The mandate issues when the judgment is final.', content(page))
        self.assertNotIn('Old article forty-two', content(page))
        status, headers, _page = self.get('/law/CR/42.04a')
        self.assertEqual((status, headers['Location']), (301, '/law/CR/42.04A'))

    def test_the_chapter_links_it_at_the_upper_case_address(self):
        _status, _headers, page = self.get('/law/CR/42')
        self.assertIn('<a href="https://billatlas.org/law/CR/42.04A">', content(page))
        self.assertIn('<a href="https://billatlas.org/law/CR/42.04">', content(page))

    def test_the_law_copy_finds_it_without_case_and_gives_the_stored_id(self):
        law = lod.LawCopy(self.law)
        chapter, entry = law.section_chapter('CR', '42.04A')
        self.assertEqual((chapter, law.section_id(entry, '42.04A')), ('42', '42.04a'))
        self.assertEqual(law.section_id(entry, '42.04'), '42.04')
        self.assertIsNone(law.section_id(entry, '42.05'))


class Addresses(Fixture):
    def test_keys_not_in_the_law_copy_are_a_real_404(self):
        for path in ('/law/GV/999.99', '/law/GV/2271.999', '/law/GV/999', '/law/ZZ/1.01', '/law/GV/1.' + '1' * 20,
                     '/law/GV/abc', '/law/GV'):
            status, headers, page = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertEqual(headers['X-Robots-Tag'], 'noindex', path)
            self.assertIn('Not in our copy of Texas law', page, path)

    def test_other_spellings_redirect_to_the_canonical_address_after_the_key_is_found(self):
        self.assertEqual(self.get('/law/gv/2271.001')[:2][0], 301)
        self.assertEqual(self.get('/law/gv/2271.001')[1]['Location'], '/law/GV/2271.001')
        self.assertEqual(self.get('/law/GV/403/')[1]['Location'], '/law/GV/403')
        self.assertEqual(self.get('/law/gv/999.99')[0], 404)  # Never a redirect to a page that does not exist.

    def test_a_query_string_is_ignored(self):
        self.assertEqual(self.get('/law/GV/403?utm_source=x')[0], 200)

    def test_only_get_and_head(self):
        self.assertEqual(self.get('/law/GV/403', 'HEAD')[0], 200)
        self.assertEqual(self.get('/law/GV/403', 'POST')[0], 405)

    def test_unavailable_without_the_shell_or_the_law_copy(self):
        self.shell.unlink()
        self.assertEqual(self.get('/law/GV/403')[0], 503)
        self.shell.write_text(SHELL, 'utf-8')
        pages = lod.LawPages(self.base / 'missing', None, self.shell)
        store = svc.Store(self.base / 'other.db'); self.addCleanup(store.close)
        app = svc.App(store, svc.Snapshot(self.base / 'bills.json'), law_pages=pages)
        with self.assertRaises(svc.Rejected) as caught:
            app.handle('GET', '/law/GV/403', {}, None, '203.0.113.9')
        self.assertEqual(caught.exception.status, 503)

    def test_works_without_a_statute_index(self):
        pages = lod.LawPages(self.law, None, self.shell)
        self.assertEqual(pages.render('/law/GV/403.606')[0], 200)

    def test_a_refreshed_law_copy_is_read_again(self):
        self.assertEqual(self.get('/law/GV/2271.003')[0], 404)
        index = json.loads((self.law / 'GV' / 'index.json').read_text('utf-8'))
        index['chapters']['2271']['sections'].append(['2271.003', 'Sec. 2271.003. NEW.'])
        (self.law / 'GV' / 'index.json').write_text(json.dumps(index), 'utf-8')
        top = self.law / 'index.json'
        top.write_text(top.read_text('utf-8') + ' ', 'utf-8')
        import os
        stat = top.stat()
        os.utime(top, (stat.st_atime, stat.st_mtime + 5))
        self.assertEqual(self.get('/law/GV/2271.003')[0], 200)

    def test_law_pages_have_their_own_rate_limit(self):
        self.app.limiter = svc.RateLimiter({**svc.LIMITS, 'law': (2, 3600)})
        self.assertEqual(self.get('/law/GV/403')[0], 200)
        self.assertEqual(self.get('/law/GV/403')[0], 200)
        self.assertEqual(self.get('/law/GV/403')[0], 429)
        self.assertEqual(self.get('/law/GV/403', peer='198.51.100.7')[0], 200)

    def test_law_limit_lets_a_crawler_read_a_page_a_second(self):
        limiter, start = svc.RateLimiter(), 1_000_000.0
        for second in range(3600):
            limiter.check('203.0.113.9', 'law', start + second)
        with self.assertRaises(svc.Rejected):
            limiter.check('203.0.113.9', 'law', start + 3599.5)
        limiter.check('203.0.113.9', 'law', start + 3600)

    def test_without_law_pages_the_service_does_not_answer_law_addresses(self):
        store = svc.Store(self.base / 'plain.db'); self.addCleanup(store.close)
        app = svc.App(store, svc.Snapshot(self.base / 'bills.json'))
        with self.assertRaises(svc.Rejected) as caught:
            app.handle('GET', '/law/GV/403', {}, None, '203.0.113.9')
        self.assertEqual(caught.exception.status, 404)


class SearchCodes(Fixture):
    """Sections of the most-searched codes are indexable even when no bill changes them (#60); their chapters and every
    other code stay noindex."""

    def setUp(self):
        super().setUp()
        (self.law / 'PE').mkdir()
        heading = 'CHAPTER 49. INTOXICATION AND ALCOHOLIC BEVERAGE OFFENSES'
        (self.law / 'PE' / '49.md').write_text(
            f'# Penal Code, {heading}\n\n## Sec. 49.04. DRIVING WHILE INTOXICATED. A person commits an offense if '
            'the person is intoxicated while operating a motor vehicle in a public place.\n\n', 'utf-8')
        (self.law / 'PE' / 'index.json').write_text(json.dumps({'code': 'PE', 'chapters': {'49': {
            'heading': heading, 'file': 'PE/49.md', 'sha256': 'c' * 64,
            'sections': [['49.04', 'Sec. 49.04. DRIVING WHILE INTOXICATED.']]}}}), 'utf-8')
        top = self.law / 'index.json'
        index = json.loads(top.read_text('utf-8'))
        index['codes']['PE'] = {'name': 'Penal Code'}
        top.write_text(json.dumps(index), 'utf-8')

    def test_the_search_codes_start_with_the_most_searched(self):
        self.assertEqual(lod.feeds_statutes_parse.SEARCH_CODES, ('PE', 'FA', 'TN', 'PR'))
        self.assertIsNone(lod.section_robots('PE'))
        self.assertEqual(lod.section_robots('GV'), 'noindex, follow')

    def test_a_penal_code_section_no_bill_changes_is_indexable(self):
        status, headers, page = self.get('/law/PE/49.04')
        self.assertEqual(status, 200)
        self.assertNotIn('X-Robots-Tag', headers)
        self.assertNotIn('name="robots"', head(page))
        self.assertIn('<link rel="canonical" href="https://billatlas.org/law/PE/49.04">', head(page))
        self.assertIn('A person commits an offense if the person is intoxicated', content(page))
        self.assertIn('No bill in the 90th Legislature changes this section yet', content(page))

    def test_it_passes_the_crawl_checker_as_an_indexable_page(self):
        _status, _headers, page = self.get('/law/PE/49.04')
        found = cp.inspect(page, SITE + 'law/PE/49.04')
        self.assertEqual(found['failures'], [])
        self.assertNotIn('noindex', found['robots'] or '')

    def test_its_chapter_and_other_codes_stay_noindex(self):
        status, headers, page = self.get('/law/PE/49')
        self.assertEqual((status, headers['X-Robots-Tag']), (200, 'noindex, follow'))
        self.assertIn('<meta name="robots" content="noindex, follow">', head(page))
        self.assertEqual(self.get('/law/GV/2271.001')[1]['X-Robots-Tag'], 'noindex, follow')

    def test_a_redirect_and_a_404_are_unchanged(self):
        self.assertEqual(self.get('/law/pe/49.04')[1]['Location'], '/law/PE/49.04')
        status, headers, _page = self.get('/law/PE/49.99')
        self.assertEqual((status, headers['X-Robots-Tag']), (404, 'noindex'))


class OverHttp(Fixture):
    """The handler's own header merge and HEAD handling."""

    def setUp(self):
        super().setUp()
        self.server = svc.Server(('127.0.0.1', 0), svc.make_handler(self.app))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path)
        response = conn.getresponse()
        return response, response.read()

    def test_get_keeps_the_page_cache_header_and_head_sends_no_body(self):
        response, body = self.request('GET', '/law/GV/403')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader('Cache-Control'), 'no-cache')
        self.assertEqual(response.getheader('X-Robots-Tag'), 'noindex, follow')
        self.assertEqual(int(response.getheader('Content-Length')), len(body))
        response, body = self.request('HEAD', '/law/GV/403')
        self.assertEqual(response.status, 200)
        self.assertEqual(body, b'')
        self.assertGreater(int(response.getheader('Content-Length')), 0)

    def test_sync_answers_stay_no_store(self):
        response, _body = self.request('GET', '/api/sync/health')
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')


if __name__ == '__main__':
    unittest.main()
