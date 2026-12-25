"""Meta descriptions: each page's names the page and fits what search results show (Bing flagged short ones)."""
from pathlib import Path
import html
import re
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))  # Linux-only lock; unused here.
from atlas.feeds import site as feeds_site  # noqa: E402
from atlas.feeds import share as feeds_share  # noqa: E402
from atlas.feeds import members as feeds_members  # noqa: E402
from atlas.feeds import site_pages as feeds_site_pages  # noqa: E402
from atlas.feeds.law import pages as feeds_law_pages  # noqa: E402
from atlas.feeds.law import chapters as feeds_law_chapters  # noqa: E402
import deploy_static as deploy  # noqa: E402

MAX = feeds_site.DESCRIPTION_MAX
SHELL = deploy.shell_page((ROOT / 'index.html').read_bytes()).decode()


def description(page):
    return html.unescape(re.search(r'<meta name="description" content="([^"]*)">', page).group(1))


def bill(bill_id, caption, **facts):
    return {'id': bill_id, 'caption': caption, **facts}


class Helpers(unittest.TestCase):
    def test_describe_keeps_the_first_part_and_drops_what_does_not_fit(self):
        self.assertEqual(feeds_site.describe('One.', 'Two.'), 'One. Two.')
        self.assertEqual(feeds_site.describe('a' * 150 + '.', 'Too long to fit.'), 'a' * 150 + '.')
        self.assertLessEqual(len(feeds_site.describe('word ' * 60)), MAX)

    def test_describe_fills_a_short_line_with_a_clipped_fact(self):
        out = feeds_site.describe('Short line.', fill='Filler ' * 40)
        self.assertTrue(out.startswith('Short line. Filler'))
        self.assertLessEqual(len(out), MAX)
        self.assertTrue(out.endswith('…'))
        long = 'x' * 125 + '.'
        self.assertEqual(feeds_site.describe(long, fill='Not needed.'), long)

    def test_first_fit_takes_the_first_candidate_that_fits(self):
        self.assertEqual(feeds_site.first_fit('a' * 200, 'b' * 100, 'c'), 'b' * 100)
        clipped = feeds_site.first_fit('a' * 200, 'b ' * 100)
        self.assertLessEqual(len(clipped), MAX)
        self.assertTrue(clipped.endswith('\u2026'))

    def test_fit_list_lists_as_many_as_fit(self):
        names = [f'HB {n}' for n in range(1000, 1012)]
        out = feeds_site.fit_list(lambda listed: 'x' * 120 + f' {listed}.', names)
        self.assertLessEqual(len(out), MAX)
        self.assertRegex(out, r'and \d+ more\.$')
        self.assertEqual(feeds_site.fit_list(lambda listed: f'Bills: {listed}.', names[:2]), 'Bills: HB 1000, HB 1001.')

    def test_named_clips_the_name_never_the_facts(self):
        rest = 'Facts. ' * 18
        out = feeds_site.named('Penal Code § 1.01', 'A very long section name ' * 5, rest)
        self.assertTrue(out.startswith('Penal Code § 1.01: A very'))
        self.assertTrue(out.endswith(rest.strip()))
        self.assertLessEqual(len(out), MAX)
        self.assertNotIn('….', out)
        self.assertEqual(feeds_site.named('Label', 'Name', 'Rest.'), 'Label: Name. Rest.')


class BillPages(unittest.TestCase):
    def test_number_authors_and_stage_come_first(self):
        page = feeds_share.share_page(bill('HB1285', 'Relating to flood disclosures.', authors=['Smith'],
                                           status='Filed', filed_at='2026-11-12'),
                                      headline='Requires home sellers to disclose more flood and water-related information.')
        self.assertEqual(description(page), 'HB 1285 by Rep. Smith · Filed Nov 12, 2026. AI summary: Requires home sellers '
                                            'to disclose more flood and water-related information.')

    def test_authors_read_naturally(self):
        two = feeds_share.bill_description(bill('SB1', 'c', authors=['A', 'B']), 'Relating to water.')
        many = feeds_share.bill_description(bill('HB1', 'c', authors=['A', 'B', 'C', 'A']), 'Relating to water.')
        self.assertTrue(two.startswith('SB 1 by Sens. A and B.'), two)
        self.assertTrue(many.startswith('HB 1 by Rep. A and 2 others.'), many)

    def test_facts_drop_out_before_the_summary_is_cut(self):
        summary = 'Does something rather specific ' * 4
        out = feeds_share.bill_description(bill('HB2', 'c', authors=['Somebody'], status='Referred to State Affairs'),
                                           'Relating to things.', summary.strip())
        self.assertEqual(out, f'HB 2 by Rep. Somebody. AI summary: {summary.strip()}')

    def test_every_description_fits(self):
        out = feeds_share.bill_description(bill('HB3', 'x', authors=['A'], status='Filed'), 'Relating to ' + 'y ' * 200)
        self.assertLessEqual(len(out), MAX)


class ListAndLawPages(unittest.TestCase):
    def test_sections_one_bill_changes_get_different_descriptions(self):
        a = description(feeds_law_pages.law_page('SD 9086.0306', {'h': 'DISSOLUTION', 'b': [['HB1283', 'r']]},
                                                 'Special District Local Laws Code', None))
        b = description(feeds_law_pages.law_page('SD 9072.107', {'h': 'ELECTIONS', 'b': [['HB1283', 'r']]},
                                                 'Special District Local Laws Code', None))
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith('Special District Local Laws Code § 9086.0306: Dissolution. 1 bill'), a)

    def test_a_new_section_says_so_and_fits(self):
        out = description(feeds_law_pages.law_page('ED 56.454', {'h': 'PERSONS NOT ELIGIBLE', 'b': [['SB38', 'n']]},
                                                   'Education Code', None))
        self.assertEqual(out, 'Education Code § 56.454: Persons Not Eligible. 1 bill in the 90th Legislature would change '
                              'it: SB 38 (adds). A proposed new section, not in current law yet.')

    def test_a_chapter_is_named(self):
        groups = {'whole': [('HB1094', 'r')], 'sections': {}}
        out = description(feeds_law_chapters.law_chapter_page('PE 46', groups, 'WEAPONS'))
        self.assertTrue(out.startswith('Penal Code Chapter 46: Weapons. 1 bill in the 90th Legislature would change it: '
                                       'HB 1094.'), out)
        self.assertLessEqual(len(out), MAX)

    def test_a_member_with_one_bill_gets_its_caption(self):
        out = feeds_members.member_description('Sen. Jane Doe', 'Texas Senate · District 5 · Republican',
                                               [bill('SB293', 'Relating to the regulation of electric utilities.')])
        self.assertEqual(out, 'Sen. Jane Doe, Texas Senate · District 5 · Republican. 1 bill in the 90th Legislature, '
                              'SB 293: Relating to the regulation of electric utilities.')

    def test_a_member_with_many_bills_lists_what_fits(self):
        bills = [bill(f'HB{n}', 'Relating to roads.') for n in range(100, 130)]
        out = feeds_members.member_description('Rep. Someone With A Long Name', 'Texas House · District 120 · Democratic',
                                               bills)
        self.assertLessEqual(len(out), MAX)
        self.assertIn('30 bills in the 90th Legislature: HB 100', out)
        self.assertRegex(out, r'and \d+ more\.$')

    def test_an_agency_with_one_bill_gets_its_caption(self):
        page = feeds_site_pages.group_page('agency', 'banking', 'Texas Department of Banking', ['HB805'],
                                           {'HB805': bill('HB805', 'Relating to a study of banking.')}, SHELL)
        self.assertEqual(description(page), '1 bill in the 90th Texas Legislature could affect the Texas Department of '
                                            'Banking. HB 805: Relating to a study of banking.')


if __name__ == '__main__':
    unittest.main()
