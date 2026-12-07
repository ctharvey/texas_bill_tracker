"""The MCP usage log: what it keeps, what it refuses to keep, and that it never gets in a caller's way."""
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas import mcp_usage
from atlas import service as svc
import mcp_usage as usage_cli

FORBIDDEN_VALUES = ('203.0.113.9', 'Mozilla/5.0 (X11; Linux)', 'https://evil.example', 'rate-key-abc',
                    'req-123', 'view-key-xyz')


class SanitizeArgsTest(unittest.TestCase):
    def test_free_text_is_only_a_flag(self):
        kept = mcp_usage.sanitize_args('search_bills', {'q': 'election fraud', 'location': 'Austin, TX',
                                                        'limit': 10, 'offset': 0})
        self.assertEqual(kept, {'limit': 10, 'location': True, 'offset': 0, 'q': True})
        self.assertNotIn('election', json.dumps(kept))
        self.assertNotIn('Austin', json.dumps(kept))
        self.assertEqual(mcp_usage.sanitize_args('find_bills_by_place', {'place': 'Travis County'}),
                         {'place': True})
        self.assertEqual(mcp_usage.sanitize_args('list_agencies', {'name': 'Health and Human Services'}),
                         {'name': True})
        self.assertEqual(mcp_usage.sanitize_args('list_legislators', {'name': 'Jane Doe'}), {'name': True})
        self.assertEqual(mcp_usage.sanitize_args('search_bills', {'q': '   '}), {})

    def test_view_key_is_a_marker(self):
        self.assertEqual(mcp_usage.sanitize_args('get_watchlist', {'view_key': 'abc123'}),
                         {'view_key': {'input': 'view_key'}})

    def test_coordinates_are_a_marker_and_never_numbers(self):
        kept = mcp_usage.sanitize_args('find_my_legislators', {'latitude': 30.2672, 'longitude': -97.7431,
                                                               'county': 'Travis', 'house_district': '45'})
        self.assertEqual(kept, {'county': True, 'house_district': 45, 'location': {'input': 'coordinates'}})
        text = json.dumps(kept)
        for number in ('30.2672', '-97.7431', '30', '97'):
            self.assertNotIn(number, text)

    def test_unknown_arguments_and_tools_are_dropped(self):
        self.assertEqual(mcp_usage.sanitize_args('get_bill', {'id': 'HB1', 'ip': '203.0.113.9', 'q': 'x'}),
                         {'id': 'HB1'})
        self.assertEqual(mcp_usage.sanitize_args('get_data_status', {'id': 'HB1'}), {})
        self.assertEqual(mcp_usage.sanitize_args('no_such_tool', {'id': 'HB1'}), {})
        self.assertEqual(mcp_usage.sanitize_args(None, {'id': 'HB1'}), {})
        self.assertEqual(mcp_usage.sanitize_args('get_bill', 'HB1'), {})

    def test_invalid_ids_are_dropped(self):
        for bad in ('../x', 'HB1\x00', 'HB', 'HB123456', 'hb1;drop', 42, None):
            self.assertEqual(mcp_usage.sanitize_args('get_bill', {'id': bad}), {}, bad)
        self.assertEqual(mcp_usage.sanitize_args('get_bill', {'id': ' hb1 '}), {'id': 'HB1'})

    def test_limits_and_offsets_are_kept_and_clamped(self):
        self.assertEqual(mcp_usage.sanitize_args('get_related_bills', {'id': 'SB12', 'limit': 5}),
                         {'id': 'SB12', 'limit': 5})
        self.assertEqual(mcp_usage.sanitize_args('search_bills', {'limit': -3, 'offset': 999999}),
                         {'limit': 0, 'offset': 100000})
        self.assertEqual(mcp_usage.sanitize_args('search_bills', {'limit': True, 'offset': '5'}), {})

    def test_other_tools_keep_their_validated_values(self):
        self.assertEqual(mcp_usage.sanitize_args('get_bill_text', {'id': 'HB1', 'version': '1', 'section': '2.03',
                                                                   'max_chars': 4000}),
                         {'id': 'HB1', 'max_chars': 4000, 'section': '2.03', 'version': '1'})
        self.assertEqual(mcp_usage.sanitize_args('list_recent_activity', {'kind': 'Actions', 'since': '2025-01-02',
                                                                          'limit': 20}),
                         {'kind': 'actions', 'limit': 20, 'since': '2025-01-02'})
        self.assertEqual(mcp_usage.sanitize_args('find_bills_by_statute', {'code': 'gov', 'section': '411.001'}),
                         {'code': 'gov', 'section': '411.001'})
        self.assertEqual(mcp_usage.sanitize_args('get_chapter', {'code': 'gov', 'chapter': '411'}),
                         {'code': 'gov', 'chapter': '411'})
        self.assertEqual(mcp_usage.sanitize_args('get_legislator', {'code': 'A123', 'name': 'Jane Doe'}),
                         {'code': 'A123', 'name': True})
        self.assertEqual(mcp_usage.sanitize_args('list_legislators', {'chamber': 'Senate', 'party': 'Bipartisan'}),
                         {'chamber': 'senate', 'party': 'bipartisan'})
        self.assertEqual(mcp_usage.sanitize_args('search_bills', {'chamber': 'both', 'reviewed': 'maybe',
                                                                  'filed_from': '01/02/2025'}), {})


class UaProductTest(unittest.TestCase):
    def test_first_token_only(self):
        self.assertEqual(mcp_usage.ua_product('python-httpx/0.28.1 extra'), 'python-httpx/0.28.1')
        self.assertEqual(mcp_usage.ua_product('Mozilla/5.0 (X11; Linux)'), 'Mozilla/5.0')
        self.assertEqual(mcp_usage.ua_product('curl/8.5.0,foo'), 'curl/8.5.0')
        self.assertEqual(mcp_usage.ua_product('a' * 100), 'a' * 40)
        self.assertEqual(mcp_usage.ua_product('bad\x00agent/1.0'), 'badagent/1.0')

    def test_missing_or_empty(self):
        for value in (None, '', '   ', 42, b'curl/8'):
            self.assertEqual(mcp_usage.ua_product(value), '', value)


class UsageLogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = self.folder / 'usage.db'
        self.now = time.time()
        self.clock = lambda: self.now

    def row(self, **extra):
        row = {'method': 'tools/call', 'tool': 'get_bill', 'protocol': '2025-06-18', 'client_name': 'claude-ai',
               'client_version': '1.0.0', 'ua_product': 'python-httpx/0.28.1', 'outcome': 'ok', 'error_code': '',
               'duration_ms': 12, 'result_bytes': 345, 'args': {'id': 'HB1'}}
        row.update(extra)
        return row

    def rows(self, log):
        return log.db.execute(f"SELECT {', '.join(mcp_usage.COLUMNS)} FROM calls ORDER BY rowid").fetchall()

    def test_one_row_with_the_expected_columns(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock)
        self.addCleanup(log.close)
        self.assertTrue(log.enabled)
        self.assertTrue(log.record(self.row()))
        self.assertTrue(log.flush(5.0))
        self.assertEqual(self.rows(log), [(int(self.now), 'tools/call', 'get_bill', '2025-06-18', 'claude-ai',
                                           '1.0.0', 'python-httpx/0.28.1', 'ok', '', 12, 345, '{"id":"HB1"}')])

    def test_extra_keys_are_never_stored(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock)
        self.addCleanup(log.close)
        row = self.row(ip='203.0.113.9', user_agent='Mozilla/5.0 (X11; Linux)', origin='https://evil.example',
                       rate_key='rate-key-abc', request_id='req-123', view_key='view-key-xyz')
        self.assertTrue(log.record(row))
        self.assertTrue(log.flush(5.0))
        names = [info[1] for info in log.db.execute('PRAGMA table_info(calls)')]
        self.assertEqual(names, list(mcp_usage.COLUMNS))
        for forbidden in ('ip', 'user_agent', 'origin', 'request_id', 'key', 'view_key', 'rate_key'):
            self.assertNotIn(forbidden, names)
        stored = self.rows(log)
        self.assertEqual(len(stored), 1)
        for values in stored:
            for value in values:
                for forbidden in FORBIDDEN_VALUES:
                    self.assertNotIn(forbidden, str(value))

    def test_bad_values_are_coerced(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock)
        self.addCleanup(log.close)
        self.assertTrue(log.record({'method': 42, 'tool': 'get_bill\x00', 'outcome': 'weird',
                                    'duration_ms': 'slow', 'result_bytes': None, 'args': 'not a dict'}))
        self.assertTrue(log.flush(5.0))
        self.assertEqual(self.rows(log), [(int(self.now), '', 'get_bill', '', '', '', '', 'server_error', '',
                                           0, 0, '{}')])

    def test_a_full_queue_drops_and_counts_without_blocking(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock, queue_size=1)
        self.addCleanup(log.close)
        started = time.monotonic()
        with log.lock:  # The writer cannot write while the test holds the connection lock.
            results = [log.record(self.row()) for _ in range(5)]
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIn(False, results)
        self.assertGreaterEqual(log.dropped, 1)
        self.assertTrue(log.flush(5.0))
        self.assertEqual(len(self.rows(log)) + log.dropped, 5)

    def test_a_writer_failure_is_counted_and_the_thread_survives(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock)
        self.addCleanup(log.close)
        log.db = FlakyConnection(log.db)
        self.assertTrue(log.record(self.row(tool='get_bill')))
        self.assertTrue(log.flush(5.0))
        self.assertGreaterEqual(log.errors, 1)
        self.assertTrue(log.thread.is_alive())
        self.assertTrue(log.record(self.row(tool='get_bill_text')))
        self.assertTrue(log.flush(5.0))
        self.assertEqual([row[2] for row in self.rows(log)], ['get_bill_text'])

    def test_rows_past_retention_are_pruned(self):
        log = mcp_usage.UsageLog(self.db, clock=self.clock, prune_every=10 ** 9)
        self.addCleanup(log.close)
        self.assertTrue(log.record(self.row()))
        self.assertTrue(log.flush(5.0))
        self.now += 91 * 86400
        self.assertTrue(log.record(self.row()))
        self.assertTrue(log.flush(5.0))
        self.assertEqual(log.prune_now(), 1)
        self.assertEqual(len(self.rows(log)), 1)

    def test_an_unopenable_path_disables_the_log(self):
        folder = self.folder / 'a-directory'
        folder.mkdir()
        log = mcp_usage.UsageLog(folder, clock=self.clock)
        self.addCleanup(log.close)
        self.assertFalse(log.enabled)
        self.assertFalse(log.record(self.row()))
        self.assertFalse(log.flush(0.1))
        self.assertEqual(log.prune_now(), 0)
        log.close()
        log.close()

    def test_no_file_is_created_until_a_log_is_constructed(self):
        self.assertEqual(list(self.folder.iterdir()), [])
        log = mcp_usage.UsageLog(self.db, clock=self.clock)
        self.addCleanup(log.close)
        self.assertTrue(self.db.exists())


class FlakyConnection:
    """Delegates to the real connection but fails the first call insert, as a locked or damaged file would."""

    def __init__(self, conn):
        self.conn, self.failures = conn, 1

    def execute(self, sql, *params):
        if self.failures and sql.startswith('INSERT INTO calls'):
            self.failures -= 1
            raise sqlite3.OperationalError('database is locked')
        return self.conn.execute(sql, *params)

    def executemany(self, sql, params):
        return self.conn.executemany(sql, params)

    def close(self):
        self.conn.close()


class SummaryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'usage.db'
        self.now = time.time()
        log = mcp_usage.UsageLog(self.db, clock=lambda: self.now)
        for row in (
                {'tool': 'get_bill', 'client_name': 'claude-ai', 'ua_product': 'python-httpx/0.28.1',
                 'outcome': 'ok', 'duration_ms': 10, 'args': {'id': 'HB1'}},
                {'tool': 'get_bill', 'client_name': '', 'ua_product': 'python-httpx/0.28.1', 'outcome': 'ok',
                 'duration_ms': 20, 'args': {'id': 'HB2'}},
                {'tool': 'search_bills', 'client_name': '', 'ua_product': '', 'outcome': 'tool_error',
                 'error_code': 'bad_query', 'duration_ms': 30, 'args': {'q': True, 'limit': 10}},
                {'tool': 'search_bills', 'client_name': 'cursor', 'ua_product': 'cursor/1.0', 'outcome': 'ok',
                 'duration_ms': 40, 'args': {'q': True, 'offset': 0}}):
            self.assertTrue(log.record({'method': 'tools/call', 'protocol': '2025-06-18', **row}))
        self.assertTrue(log.flush(5.0))
        log.close()
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT OR REPLACE INTO counters (name, value) VALUES ('dropped', 3)")
        conn.commit()
        conn.close()

    def report(self):
        conn = sqlite3.connect(f"file:{self.db.as_posix()}?mode=ro", uri=True)
        try:
            return usage_cli.summary(conn, 1, now=self.now + 10)
        finally:
            conn.close()

    def test_summary_reports_calls_clients_durations_and_outcomes(self):
        text = self.report()
        self.assertIn('calls: 4', text)
        self.assertIn('get_bill  2', text)
        self.assertIn('search_bills  2', text)
        self.assertIn('claude-ai  1', text)
        self.assertIn('python-httpx/0.28.1  1', text)
        self.assertIn('(unknown)  1', text)
        self.assertIn('get_bill  10 / 20', text)
        self.assertIn('search_bills  30 / 40', text)
        self.assertIn('ok  3', text)
        self.assertIn('tool_error  1', text)
        self.assertIn('bad_query  1', text)
        self.assertIn('q=true  2', text)
        self.assertNotIn('limit=10', text)
        self.assertNotIn('offset=0', text)
        self.assertIn('HB1  1', text)
        self.assertIn('dropped  3', text)
        self.assertIn('errors  0', text)

    def test_main_prints_the_report_and_fails_on_a_missing_file(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(usage_cli.main([str(self.db)]), 0)
        self.assertIn('calls per tool', out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(usage_cli.main([str(self.db.parent / 'missing.db')]), 1)
        self.assertIn('no usage log', err.getvalue())



class KnownValuesTest(unittest.TestCase):
    KNOWN = {'topic': {'healthcare'}, 'agency': {'tea'}}

    def test_unknown_topic_agency_and_party_are_only_flags(self):
        kept = mcp_usage.sanitize_args('search_bills', {'topic': 'Jane Doe 555-1234', 'agency': 'my neighbor',
                                                        'party': 'whatever'}, self.KNOWN)
        self.assertEqual(kept, {'agency': True, 'party': True, 'topic': True})
        self.assertNotIn('Jane', json.dumps(kept))
        self.assertEqual(mcp_usage.sanitize_args('search_bills', {'topic': 'Healthcare'}), {'topic': True})  # no `known`
        self.assertEqual(mcp_usage.sanitize_args('list_legislators', {'party': 'whatever'}), {'party': True})

    def test_known_values_are_kept(self):
        kept = mcp_usage.sanitize_args('search_bills', {'topic': 'Healthcare', 'agency': 'TEA', 'party': 'Republican'},
                                       self.KNOWN)
        self.assertEqual(kept, {'agency': 'tea', 'party': 'republican', 'topic': 'healthcare'})

    def test_county_is_free_text(self):
        self.assertEqual(mcp_usage.sanitize_args('find_my_legislators', {'county': 'Travis'}), {'county': True})


class UsageLogHttpTests(unittest.TestCase):
    """The log through the real handler: one row per call, and no identifying value in any column."""

    SECRETS = ['203.0.113.77', '198.51.100.9', '2001:db8:1:2', 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36',
              'https://evil.example', 'https://referrer.example/page?x=1', 'req-abc-123', 'edit-key-secret',
              '30.2672', '-97.7431']

    def setUp(self):
        from test_mcp_server import Harness
        self.h = Harness(usage=True, trust_proxy=True)
        self.addCleanup(self.h.close)

    def rows(self):
        self.assertTrue(self.h.log.flush())
        conn = sqlite3.connect(self.h.usage_path)
        self.addCleanup(conn.close)
        names = [c[1] for c in conn.execute('PRAGMA table_info(calls)')]
        return names, [dict(zip(names, row)) for row in conn.execute('SELECT * FROM calls ORDER BY rowid')]

    def test_a_call_with_every_identifying_header_stores_none_of_them(self):
        made = json.loads(self.h.http('POST', '/api/sync', {'data': {'watch': ['HB101']}})[2])
        headers = {'X-Forwarded-For': '203.0.113.77, 198.51.100.9', 'X-Real-IP': '2001:db8:1:2::5',
                   'User-Agent': self.SECRETS[3], 'Origin': 'https://evil.example',
                   'Referer': 'https://referrer.example/page?x=1', 'X-Request-Id': 'req-abc-123',
                   'Cookie': 'session=edit-key-secret', 'Authorization': 'Bearer edit-key-secret',
                   'Mcp-Session-Id': 'edit-key-secret'}
        self.h.call('get_watchlist', {'view_key': made['view_key']}, headers=headers)
        self.h.call('get_watchlist', {'view_key': made['edit_key']}, headers=headers)
        self.h.call('search_bills', {'q': 'x', 'latitude': 30.2672, 'longitude': -97.7431}, headers=headers)
        self.h.call('search_bills', {'q': 'private search words', 'location': 'Austin', 'limit': 2}, headers=headers)
        names, rows = self.rows()
        self.assertEqual(names, ['ts', 'method', 'tool', 'protocol', 'client_name', 'client_version', 'ua_product',
                                 'outcome', 'error_code', 'duration_ms', 'result_bytes', 'args'])
        self.assertEqual(len(rows), 4)
        forbidden = self.SECRETS + [made['view_key'], made['edit_key'], 'private search words', 'Austin', 'Cookie',
                                    'Bearer', 'AppleWebKit', 'X11', 'x86_64']
        for row in rows:
            for column, value in row.items():
                for secret in forbidden:
                    self.assertNotIn(secret, str(value), (column, secret))
        self.assertEqual([r['ua_product'] for r in rows], ['Mozilla/5.0'] * 4)
        self.assertEqual(rows[0]['args'], '{"view_key":{"input":"view_key"}}')
        self.assertEqual(rows[3]['args'], '{"limit":2,"location":true,"q":true}')
        self.assertEqual((rows[0]['method'], rows[0]['tool'], rows[0]['protocol'], rows[0]['client_name'],
                          rows[0]['client_version'], rows[0]['outcome']),
                         ('tools/call', 'get_watchlist', '2026-07-28', 'test-client', '9.1', 'ok'))
        self.assertEqual((rows[1]['outcome'], rows[2]['outcome']), ('tool_error', 'tool_error'))  # the extra coordinates arguments fail validation
        self.assertGreater(rows[0]['result_bytes'], 0)

    def test_topic_and_agency_are_kept_only_when_the_index_knows_them(self):
        self.h.call('search_bills', {'topic': 'Healthcare', 'agency': 'hhsc', 'party': 'democratic', 'limit': 1})
        self.h.call('search_bills', {'topic': 'Jane Doe 555-1234', 'agency': 'my neighbor', 'party': 'whatever', 'limit': 1})
        _, rows = self.rows()
        self.assertEqual(rows[0]['args'], '{"agency":"hhsc","limit":1,"party":"democratic","topic":"healthcare"}')
        self.assertEqual(rows[1]['args'], '{"agency":true,"limit":1,"party":true,"topic":true}')

    def test_unknown_arguments_are_dropped_and_names_are_bounded(self):
        info = {'name': 'n' * 500, 'version': '1'}
        meta = {**__import__('test_mcp_server').STATELESS, 'io.modelcontextprotocol/clientInfo': info}
        self.h.call('get_bill', {'id': 'HB101', 'secret': 'edit-key-secret'}, meta=meta)
        _, rows = self.rows()
        self.assertEqual(rows[0]['args'], '{"id":"HB101"}')  # the call failed validation; the unknown key is not kept
        self.assertNotIn('secret', str(rows[0]))
        self.assertLessEqual(len(rows[0]['client_name']), 80)
        self.h.call('get_bill', {'id': 'HB101'})
        self.assertEqual(self.rows()[1][1]['args'], '{"id":"HB101"}')

    def test_protocol_errors_rate_limits_and_notifications_are_logged_without_content(self):
        self.h.http('GET', '/mcp', headers={'User-Agent': 'curl/8.0 (secret)'})
        self.h.http('POST', '/mcp', raw=b'{}', headers={'Content-Type': 'text/plain'})
        self.h.http('POST', '/mcp', {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, {'Origin': 'http://evil.example'})
        self.h.http('POST', '/mcp', raw=b'x' * (svc.MAX_BODY + 10))
        self.h.http('POST', '/mcp', {'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        self.h.rpc('nope/method')
        _, rows = self.rows()
        self.assertEqual([(r['outcome'], r['error_code']) for r in rows],
                         [('protocol_error', '405'), ('protocol_error', '415'), ('protocol_error', '403'),
                          ('protocol_error', '413'), ('ok', ''), ('protocol_error', '-32601')])
        self.assertEqual(rows[4]['method'], 'notifications/initialized')
        self.assertEqual(rows[0]['ua_product'], 'curl/8.0')
        self.assertEqual(rows[5]['method'], '(unknown)')
        for row in rows:
            self.assertNotIn('evil', str(row))
            self.assertNotIn('secret', str(row))

    def test_a_dead_usage_log_never_fails_a_request(self):
        with mock.patch.object(self.h.log, 'record', side_effect=RuntimeError('disk gone')):
            self.assertFalse(self.h.call('list_topics')['isError'])

    def test_full_queue_drops_without_delaying_the_response(self):
        log = self.h.log
        with log.lock:  # The writer cannot write; the queue fills.
            started = time.perf_counter()
            for _ in range(1100):
                self.assertEqual(self.h.rpc('ping')[0], 200)
            took = time.perf_counter() - started
        self.assertLess(took, 30)
        self.assertGreater(log.dropped, 0)
        log.flush(10)
        _, rows = self.rows()
        self.assertLessEqual(len(rows), 1100)
        self.assertEqual(len(rows) + log.dropped, 1100)

    def test_the_lists_store_lock_is_never_taken_by_the_writer(self):
        with self.h.store.lock:  # A lists write is in progress: usage rows still land.
            self.h.call('list_topics')
            self.assertTrue(self.h.log.flush())
        self.assertEqual(len(self.rows()[1]), 1)
        self.assertNotEqual(self.h.usage_path, Path(self.h.temp.name) / 'sync.db')

    def test_without_a_usage_db_no_file_is_created(self):
        from test_mcp_server import Harness
        plain = Harness(usage=False)
        self.addCleanup(plain.close)
        plain.call('list_topics')
        self.assertIsNone(plain.app.usage)
        self.assertEqual([p.name for p in Path(plain.temp.name).iterdir() if 'usage' in p.name], [])


if __name__ == '__main__':
    unittest.main()
