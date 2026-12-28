import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from atlas.sync.schedule import FEEDS, fetch_feed, parse_calendars, parse_meetings

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'tlo-rss'
NOTICE = 'https://capitol.texas.gov/tlodocs/89R/schedules/html/C4102025031008001.htm'


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def item_xml(title: str, link: str | None = None, description: str | None = None) -> str:
    parts = [f'<title>{title}</title>']
    if link is not None:
        parts.append(f'<link>{link}</link>')
    if description is not None:
        parts.append(f'<description>{description}</description>')
    return '<item>' + ''.join(parts) + '</item>'


def feed_xml(*items: str) -> bytes:
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
            '<title>Texas Legislature</title>' + ''.join(items) + '</channel></rss>').encode('utf-8')


def meeting(title='Public Health - 3/10/2025', link=NOTICE, description='Time: 8:00 AM, Location: E2.030') -> str:
    return item_xml(title, link, description)


class FeedTableTests(unittest.TestCase):
    def test_four_public_feeds(self):
        self.assertEqual(FEEDS, {
            'meetings_house': 'https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingmeetingshouse',
            'meetings_senate': 'https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingmeetingssenate',
            'calendars_house': 'https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingcalendarshouse',
            'calendars_senate': 'https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingcalendarssenate',
        })


class FixtureTests(unittest.TestCase):
    def test_house_meetings_2023_fixture(self):
        rows = parse_meetings(fixture('meetings-house-2023-03-27.xml'), 'House')
        self.assertEqual(len(rows), 34)
        self.assertEqual(rows[0], {
            'id': '88R-C4102023032708001', 'chamber': 'House', 'committee': 'Public Health', 'code': '410',
            'date': '2023-03-27', 'time': '8:00 AM', 'time_note': '', 'room': 'E2.036',
            'notice_url': 'https://capitol.texas.gov/tlodocs/88R/schedules/html/C4102023032708001.htm'})
        self.assertEqual(rows[-1], {
            'id': '88R-C2602023033010301', 'chamber': 'House', 'committee': 'Environmental Regulation',
            'code': '260', 'date': '2023-03-30', 'time': '10:30 AM',
            'time_note': 'or upon final adjourn./recess or bill referral if permission granted', 'room': 'E2.030',
            'notice_url': 'https://capitol.texas.gov/tlodocs/88R/schedules/html/C2602023033010301.htm'})

    def test_house_meetings_2025_fixture(self):
        rows = parse_meetings(fixture('meetings-house-2025-03-06.xml'), 'House')
        self.assertEqual(len(rows), 15)
        self.assertEqual(rows[0], {
            'id': '89R-C0122025030608001', 'chamber': 'House', 'committee': 'Appropriations - S/C on Article III',
            'code': '012', 'date': '2025-03-06', 'time': '8:00 AM', 'time_note': '', 'room': 'JHR 131',
            'notice_url': 'https://capitol.texas.gov/tlodocs/89R/schedules/html/C0122025030608001.htm'})
        self.assertEqual(rows[-1], {
            'id': '89R-C4002025031108001', 'chamber': 'House', 'committee': 'Public Education', 'code': '400',
            'date': '2025-03-11', 'time': '8:00 AM', 'time_note': '', 'room': 'JHR 140',
            'notice_url': 'https://capitol.texas.gov/tlodocs/89R/schedules/html/C4002025031108001.htm'})

    def test_senate_meetings_fixture(self):
        rows = parse_meetings(fixture('meetings-senate-2023-05-18.xml'), 'Senate')
        self.assertEqual(len(rows), 16)
        self.assertEqual(rows[0], {
            'id': '88R-C5172023051808301', 'chamber': 'Senate', 'committee': 'Border Security', 'code': '517',
            'date': '2023-05-18', 'time': '8:30 AM', 'time_note': '', 'room': 'E1.016 (Hearing Room)',
            'notice_url': 'https://capitol.texas.gov/tlodocs/88R/schedules/html/C5172023051808301.htm'})
        self.assertEqual(rows[-1], {
            'id': '88R-C5722023052208001', 'chamber': 'Senate', 'committee': 'Nominations', 'code': '572',
            'date': '2023-05-22', 'time': '8:00 AM', 'time_note': '', 'room': 'E1.016 (Hearing Room)',
            'notice_url': 'https://capitol.texas.gov/tlodocs/88R/schedules/html/C5722023052208001.htm'})

    def test_house_calendars_fixture(self):
        rows = parse_calendars(fixture('calendars-house-2023-05-18.xml'), 'House')
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0], {'chamber': 'House', 'name': 'Daily House Calendar', 'date': '2023-05-18',
                                   'url': 'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230518.htm'})
        self.assertEqual(rows[-1], {'chamber': 'House', 'name': 'Daily House Calendar', 'date': '2023-05-20',
                                    'url': 'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230520.htm'})

    def test_senate_calendars_fixture(self):
        rows = parse_calendars(fixture('calendars-senate-2023-05-18.xml'), 'Senate')
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0], {'chamber': 'Senate', 'name': 'Notice of Intent', 'date': '2023-05-18',
                                   'url': 'https://capitol.texas.gov/tlodocs/88R/calendars/html/S120230518.htm'})
        self.assertEqual(rows[-1], {'chamber': 'Senate', 'name': 'Regular Order of Business', 'date': '2023-05-19',
                                    'url': 'https://capitol.texas.gov/tlodocs/88R/calendars/html/S520230519.htm'})

    def test_empty_feeds_are_empty_results(self):
        self.assertEqual(parse_meetings(fixture('meetings-house-empty.xml'), 'House'), [])
        self.assertEqual(parse_calendars(fixture('calendars-senate-empty.xml'), 'Senate'), [])

    def test_room_with_a_comma(self):
        rows = parse_meetings(fixture('meetings-house-2025-03-06.xml'), 'House')
        self.assertEqual((rows[1]['committee'], rows[1]['room']),
                         ('Appropriations - S/C on Articles VI, VII, & VIII', 'Agricultural Museum, 1W.14'))
        self.assertEqual(rows[1]['time'], '8:00 AM')
        self.assertEqual(rows[1]['time_note'], '')
        rows = parse_meetings(fixture('meetings-house-2023-03-27.xml'), 'House')
        self.assertEqual(rows[4]['room'], 'Agricultural Museum, 1W.14')
        self.assertEqual(rows[4]['time'], '1:30 PM')

    def test_time_note(self):
        rows = parse_meetings(fixture('meetings-house-2023-03-27.xml'), 'House')
        self.assertEqual((rows[5]['time'], rows[5]['time_note'], rows[5]['room']),
                         ('2:30 PM', 'or upon final adjourn./recess or bill referral if permission granted',
                          'Agricultural Museum, 1W.14'))
        rows = parse_meetings(fixture('meetings-senate-2023-05-18.xml'), 'Senate')
        self.assertEqual((rows[5]['committee'], rows[5]['time'], rows[5]['time_note']),
                         ('Subcommittee on Higher Education', '11:00 AM', 'or upon recess'))

    def test_subcommittee_title_keeps_dashes(self):
        rows = parse_meetings(feed_xml(item_xml(
            'Appropriations - S/C on Article III - 3/6/2025', NOTICE,
            'Time: 8:00 AM, Location: JHR 131')), 'House')
        self.assertEqual((rows[0]['committee'], rows[0]['date'], rows[0]['id']),
                         ('Appropriations - S/C on Article III', '2025-03-06', '89R-C4102025031008001'))


class MeetingFieldTests(unittest.TestCase):
    def test_time_text_without_a_clock(self):
        rows = parse_meetings(feed_xml(meeting(
            description='Time: 30 minutes after adjournment, Location: E2.030')), 'House')
        self.assertEqual((rows[0]['time'], rows[0]['time_note'], rows[0]['room']),
                         ('', '30 minutes after adjournment', 'E2.030'))

    def test_clock_is_normalised(self):
        rows = parse_meetings(feed_xml(meeting(description='Time: 08:05 am, Location: E2.030')), 'House')
        self.assertEqual((rows[0]['time'], rows[0]['time_note']), ('8:05 AM', ''))

    def test_http_link_on_the_host_is_upgraded(self):
        rows = parse_meetings(feed_xml(meeting(
            link='http://capitol.texas.gov/tlodocs/89R/schedules/html/C4102025031008001.htm')), 'House')
        self.assertEqual(rows[0]['notice_url'], NOTICE)
        rows = parse_calendars(feed_xml(item_xml(
            'Daily House Calendar - 5/18/2023',
            'http://capitol.texas.gov/tlodocs/88R/calendars/html/H120230518.htm')), 'House')
        self.assertEqual(rows[0]['url'], 'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230518.htm')

    def test_bad_chamber_rejected(self):
        with self.assertRaises(ValueError):
            parse_meetings(feed_xml(meeting()), 'house')


class BadDocumentTests(unittest.TestCase):
    def test_malformed_xml_raises(self):
        for raw in (b'<rss><channel><item>', b'not xml at all', b''):
            with self.assertRaises(ValueError):
                parse_meetings(raw, 'House')
            with self.assertRaises(ValueError):
                parse_calendars(raw, 'House')

    def test_html_page_raises(self):
        html = b'<!DOCTYPE html>\n<html><head><title>Error</title></head><body>Service unavailable</body></html>'
        with self.assertRaises(ValueError):
            parse_meetings(html, 'House')
        with self.assertRaises(ValueError):
            parse_calendars(html, 'House')

    def test_zero_item_rss_raises(self):
        with self.assertRaises(ValueError):
            parse_meetings(b'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>',
                           'House')
        with self.assertRaises(ValueError):
            parse_calendars(b'<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>', 'Senate')

    def test_dtd_raises_before_parsing(self):
        doctype = ('<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "y">]><rss version="2.0"><channel>'
                   + meeting() + '</channel></rss>').encode('utf-8')
        entity = feed_xml(meeting()).replace(b'<rss', b'<!ENTITY x "y"><rss', 1)
        for raw in (doctype, entity):
            with self.assertRaises(ValueError):
                parse_meetings(raw, 'House')
            with self.assertRaises(ValueError):
                parse_calendars(raw, 'House')

    def test_all_bad_items_raise(self):
        raw = feed_xml(meeting(link='https://evil.example/tlodocs/89R/schedules/html/C4102025031008001.htm'),
                       meeting(title='Public Health'))
        with self.assertRaises(ValueError):
            parse_meetings(raw, 'House')
        with self.assertRaises(ValueError):
            parse_calendars(feed_xml(item_xml('No date here', 'https://capitol.texas.gov/x.htm')), 'House')


class BadItemTests(unittest.TestCase):
    def test_one_bad_item_is_skipped(self):
        raw = feed_xml(meeting(title='Public Health'), meeting(), meeting(title='Ways &amp; Means - 3/12/2025'))
        rows = parse_meetings(raw, 'House')
        self.assertEqual([row['committee'] for row in rows], ['Public Health', 'Ways & Means'])

    def test_unusable_meeting_links_are_skipped(self):
        links = [
            'https://evil.example/tlodocs/89R/schedules/html/C4102025031008001.htm',
            'https://www.capitol.texas.gov/tlodocs/89R/schedules/html/C4102025031008001.htm',
            'https://capitol.texas.gov.evil.example/tlodocs/89R/schedules/html/C4102025031008001.htm',
            'ftp://capitol.texas.gov/tlodocs/89R/schedules/html/C4102025031008001.htm',
            '/tlodocs/89R/schedules/html/C4102025031008001.htm',
            'https://capitol.texas.gov/Committees/MeetingsUpcoming.aspx?Chamber=H',
            '',
        ]
        for link in links:
            with self.subTest(link=link):
                raw = feed_xml(meeting(link=link), meeting())
                self.assertEqual([row['id'] for row in parse_meetings(raw, 'House')], ['89R-C4102025031008001'])

    def test_item_without_a_date_is_skipped(self):
        raw = feed_xml(meeting(), meeting(title='Public Health - 13/45/2025'),
                       meeting(title='Public Health - 3/11/2025'))
        self.assertEqual([row['date'] for row in parse_meetings(raw, 'House')], ['2025-03-10', '2025-03-11'])

    def test_calendar_item_on_another_host_is_skipped(self):
        raw = feed_xml(item_xml('Daily House Calendar - 5/18/2023', 'https://example.com/tlodocs/H120230518.htm'),
                       item_xml('Daily House Calendar - 5/19/2023',
                                'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230519.htm'),
                       item_xml('Daily House Calendar', 'https://capitol.texas.gov/tlodocs/H120230520.htm'))
        rows = parse_calendars(raw, 'House')
        self.assertEqual([(row['date'], row['url']) for row in rows],
                         [('2023-05-19', 'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230519.htm')])


class FakeResponse:
    def __init__(self, body: bytes):
        self.body = body
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return self.body[:size] if size >= 0 else self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FetchFeedTests(unittest.TestCase):
    def setUp(self):
        self.response = FakeResponse(b'<rss version="2.0"><channel></channel></rss>')
        patcher = mock.patch('atlas.sync.schedule.urllib.request.urlopen', return_value=self.response)
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)

    def test_size_limit(self):
        body = fetch_feed(FEEDS['meetings_house'])
        self.assertEqual(body, self.response.body)
        self.assertEqual(self.response.read_sizes, [2 * 1024 * 1024 + 1])
        self.assertEqual(self.urlopen.call_count, 1)

    def test_exactly_two_megabytes_is_accepted(self):
        self.response.body = b'x' * (2 * 1024 * 1024)
        self.assertEqual(len(fetch_feed(FEEDS['meetings_house'])), 2 * 1024 * 1024)

    def test_over_two_megabytes_raises_once(self):
        self.response.body = b'x' * (2 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError):
            fetch_feed(FEEDS['meetings_house'])
        self.assertEqual(self.urlopen.call_count, 1)
        self.assertEqual(self.response.read_sizes, [2 * 1024 * 1024 + 1])

    def test_user_agent_and_timeout(self):
        url = FEEDS['calendars_senate']
        fetch_feed(url)
        request, = self.urlopen.call_args.args
        self.assertEqual(request.full_url, url)
        self.assertEqual(request.headers, {'User-agent': 'TexasBillAtlas/1.0 (+https://billatlas.org)'})
        self.assertEqual(self.urlopen.call_args.kwargs['timeout'], 20)


class ParserFixTests(unittest.TestCase):
    def test_malformed_link_is_skipped(self):
        for link in ('https://[bad', 'http://[bad'):
            with self.subTest(link=link):
                raw = feed_xml(meeting(link=link), meeting())
                self.assertEqual([row['id'] for row in parse_meetings(raw, 'House')],
                                 ['89R-C4102025031008001'])
        raw = feed_xml(item_xml('Daily House Calendar - 5/18/2023', 'https://[bad'),
                       item_xml('Daily House Calendar - 5/19/2023',
                                'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230519.htm'))
        self.assertEqual([row['date'] for row in parse_calendars(raw, 'House')], ['2023-05-19'])

    def test_placeholder_next_to_real_items_does_not_blank_feed(self):
        raw = feed_xml(item_xml('No committee meetings scheduled.'), meeting())
        self.assertEqual([row['committee'] for row in parse_meetings(raw, 'House')], ['Public Health'])
        raw = feed_xml(item_xml('No calendars are available.'),
                       item_xml('Daily House Calendar - 5/18/2023',
                                'https://capitol.texas.gov/tlodocs/88R/calendars/html/H120230518.htm'))
        self.assertEqual([row['name'] for row in parse_calendars(raw, 'House')], ['Daily House Calendar'])


if __name__ == '__main__':
    unittest.main()
    unittest.main()
