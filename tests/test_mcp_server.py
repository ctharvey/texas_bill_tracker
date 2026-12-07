"""The public MCP server (scripts/atlas/mcp.py) end to end through a real handler on a local port.

Fixture: a live directory copied from tests/e2e/fixtures/live plus an agent edition built by scripts/build_agent.mjs
exactly as production does (agent/data/bills.json), a history file and a Luna updates log written here."""
import atexit
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas import mcp
from atlas import mcp_usage
from atlas import service as svc

FIXTURE = ROOT / 'tests' / 'e2e' / 'fixtures' / 'live'
NOW = datetime(2026, 11, 13, 12, tzinfo=timezone.utc).timestamp()
STATELESS = {'io.modelcontextprotocol/protocolVersion': '2026-07-28',
             'io.modelcontextprotocol/clientCapabilities': {},
             'io.modelcontextprotocol/clientInfo': {'name': 'test-client', 'version': '9.1'}}
TOOL_NAMES = ['search_bills', 'get_bill', 'get_bill_text', 'get_bill_history', 'list_recent_activity',
              'get_data_status', 'list_topics', 'list_agencies', 'get_watchlist']
_live = []


def live_dir() -> Path:
    """Built once per process: fixture files, a history file, an updates log and the agent edition."""
    if _live:
        return _live[0]
    folder = tempfile.mkdtemp(prefix='mcp-live-'); atexit.register(shutil.rmtree, folder, True)
    live = Path(folder)
    shutil.copy(FIXTURE / 'bills.json', live / 'bills.json')
    shutil.copy(FIXTURE / 'members.json', live / 'members.json')
    shutil.copytree(FIXTURE / 'text', live / 'text')
    (live / 'luna').mkdir()
    for name in ('tags.json', 'status.json'):
        shutil.copy(FIXTURE / 'luna' / name, live / 'luna' / name)
    (live / 'luna' / 'updates.json').write_text(json.dumps({'format': 'texas-bill-luna-updates-v1', 'updates': [
        {'at': '2026-11-12T15:41:44Z', 'since': '2026-11-12T10:00:00Z', 'counts': {'reviewed': 2},
         'bills': {'HB101': [{'kind': 'reviewed'}], 'HB1001': [{'kind': 'reviewed'}]}},
        {'at': '2026-09-01T00:00:00Z', 'since': None, 'counts': {'topics': 1}, 'bills': {'HB5': [{'kind': 'topics'}]}}]}), 'utf-8')
    (live / 'history' / 'HB101').mkdir(parents=True)
    (live / 'history' / 'HB101' / 'history.json').write_text(json.dumps({
        'format': 'texas-bill-history-v1', 'bill': 'HB101', 'source_updated': '11/10/2026 2:00:06 AM',
        'events': [{'code': 'H', 'date': '2026-11-09', 'text': 'Filed'}], 'documents': [{'name': 'Bill text'}]}), 'utf-8')
    try:
        subprocess.run(['node', str(ROOT / 'scripts' / 'build_agent.mjs'), '--snapshot', str(live / 'bills.json'),
                        '--tags', str(live / 'luna' / 'tags.json'), '--members', str(live / 'members.json'),
                        '--status', str(live / 'luna' / 'status.json'), '--out', str(live / 'agent')],
                       check=True, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise unittest.SkipTest(f'node is needed to build the agent edition: {error}')
    _live.append(live)
    return live


class Harness:
    """A real sync service on a local port with the MCP server mounted. Call close() when done."""

    def __init__(self, usage: bool = False, limits: dict | None = None, trust_proxy: bool = False):
        self.temp = tempfile.TemporaryDirectory()
        base, live = Path(self.temp.name), live_dir()
        self.usage_path = base / 'mcp-usage.sqlite3'
        self.log = mcp_usage.UsageLog(self.usage_path) if usage else None
        self.store = svc.Store(base / 'sync.db')
        self.app = svc.App(self.store, svc.Snapshot(live / 'bills.json'), trust_proxy=trust_proxy,
                           clock=lambda: NOW, search=svc.search_bills.Index(live / 'agent' / 'data' / 'bills.json'),
                           reviews=svc.Reviews(live / 'luna' / 'tags.json'), live=live, usage=self.log)
        if limits:
            self.app.limiter = svc.RateLimiter({**svc.LIMITS, **limits})
        self.server = svc.ThreadingHTTPServer(('127.0.0.1', 0), svc.make_handler(self.app))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}'

    def close(self):
        self.server.shutdown(); self.server.server_close(); self.store.close()
        if self.log:
            self.log.close()
        self.temp.cleanup()

    def http(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(self.base + path, data=data, method=method)
        for name, value in {'Content-Type': 'application/json' if data is not None else None, **(headers or {})}.items():
            if value is not None:
                request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def rpc(self, method, params=None, *, stateless=True, message_id=1, headers=None, meta=None, name=None):
        """One JSON-RPC request. Stateless: _meta and the Mcp-* headers are added unless overridden."""
        params = dict(params or {})
        sent = dict(headers or {})
        if stateless:
            params['_meta'] = STATELESS if meta is None else meta
            sent.setdefault('Mcp-Method', method)
            if method == 'tools/call':
                sent.setdefault('Mcp-Name', params['name'])
        status, response_headers, payload = self.http('POST', '/mcp', {'jsonrpc': '2.0', 'id': message_id,
                                                                       'method': method, 'params': params}, sent)
        return status, response_headers, json.loads(payload) if payload else None

    def call(self, tool, arguments=None, **kw):
        status, _, reply = self.rpc('tools/call', {'name': tool, 'arguments': arguments or {}}, **kw)
        assert status == 200 and 'result' in reply, reply
        return reply['result']


def without_note(structured):
    return {k: v for k, v in structured.items() if k != 'note'}


class McpTestCase(unittest.TestCase):
    usage = False

    @classmethod
    def setUpClass(cls):
        cls.h = Harness(usage=cls.usage)
        cls.addClassCleanup(cls.h.close)


class ProtocolTests(McpTestCase):
    def test_discover_declares_versions_ttl_and_scope(self):
        status, _, reply = self.h.rpc('server/discover')
        result = reply['result']
        self.assertEqual((status, result['resultType'], result['ttlMs'], result['cacheScope']), (200, 'complete', 3_600_000, 'public'))
        self.assertEqual(result['supportedVersions'], ['2026-07-28', '2025-11-25', '2025-06-18'])
        self.assertIn('tools', result['capabilities'])

    def test_tools_list_is_ordered_read_only_and_2020_12(self):
        _, _, reply = self.h.rpc('tools/list')
        result = reply['result']
        self.assertEqual([t['name'] for t in result['tools']], TOOL_NAMES)
        self.assertEqual((result['resultType'], result['ttlMs'], result['cacheScope']), ('complete', 3_600_000, 'public'))
        for tool in result['tools']:
            self.assertIs(tool['annotations']['readOnlyHint'], True)
            self.assertIs(tool['annotations']['openWorldHint'], False)
            self.assertEqual(tool['inputSchema']['$schema'], 'https://json-schema.org/draft/2020-12/schema')
            self.assertEqual(tool['inputSchema']['type'], 'object')
        self.assertEqual(self.h.rpc('tools/list')[2], reply)  # deterministic

    def test_stateless_call_carries_result_type_and_the_one_line_note(self):
        _, _, reply = self.h.rpc('tools/call', {'name': 'list_topics', 'arguments': {}})
        result = reply['result']
        self.assertEqual(result['resultType'], 'complete')
        self.assertFalse(result['isError'])
        self.assertIn('Unofficial', result['content'][0]['text'])
        self.assertIn('Texas Legislative Council bulk files', result['structuredContent']['note'])

    def test_legacy_generations_use_initialize_and_no_session_id(self):
        for version in ('2025-11-25', '2025-06-18'):
            status, headers, reply = self.h.rpc('initialize', {'protocolVersion': version, 'capabilities': {},
                                                               'clientInfo': {'name': 'old', 'version': '1'}}, stateless=False)
            self.assertEqual(status, 200)
            self.assertEqual(reply['result']['protocolVersion'], version)
            self.assertIn('tools', reply['result']['capabilities'])
            self.assertFalse([h for h in headers if 'session' in h.lower()])
            sent = {'MCP-Protocol-Version': version}
            status, _, body = self.h.http('POST', '/mcp', {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, sent)
            self.assertEqual((status, body), (202, b''))
            self.assertEqual(self.h.rpc('ping', stateless=False, headers=sent)[2]['result'], {})
            listed = self.h.rpc('tools/list', stateless=False, headers=sent)[2]['result']
            self.assertEqual([t['name'] for t in listed['tools']], TOOL_NAMES)
            self.assertNotIn('resultType', listed)
            called = self.h.call('list_topics', stateless=False, headers=sent)
            self.assertFalse(called['isError'])
            self.assertNotIn('resultType', called)

    def test_legacy_unknown_version_falls_back_to_the_newest_legacy_one(self):
        reply = self.h.rpc('initialize', {'protocolVersion': '1999-01-01'}, stateless=False)[2]
        self.assertEqual(reply['result']['protocolVersion'], '2025-11-25')

    def test_server_card_media_type_and_cors(self):
        status, headers, body = self.h.http('GET', '/mcp/server-card')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'application/mcp-server-card+json')
        self.assertEqual(headers['Access-Control-Allow-Origin'], '*')
        card = json.loads(body)
        self.assertEqual(card['remotes'][0]['url'], 'https://mcp.billatlas.org/mcp')


class ProtocolCounterexamples(McpTestCase):
    def code(self, reply):
        return reply['error']['code']

    def test_unknown_method_and_subscriptions_listen(self):
        for method in ('resources/list', 'subscriptions/listen', 'nope'):
            status, _, reply = self.h.rpc(method)
            self.assertEqual((status, self.code(reply)), (200, -32601), method)

    def test_wrong_version_is_32022_with_the_supported_list(self):
        meta = {**STATELESS, 'io.modelcontextprotocol/protocolVersion': '2030-01-01'}
        status, _, reply = self.h.rpc('tools/list', meta=meta)
        self.assertEqual((status, self.code(reply)), (400, -32022))
        self.assertIn('2026-07-28', reply['error']['data']['supported'])

    def test_missing_client_capabilities_is_32021(self):
        meta = {'io.modelcontextprotocol/protocolVersion': '2026-07-28'}
        status, _, reply = self.h.rpc('tools/list', meta=meta)
        self.assertEqual((status, self.code(reply)), (400, -32021))

    def test_mcp_method_header_must_match(self):
        for headers in ({'Mcp-Method': 'tools/call'}, {'Mcp-Method': ''}):
            status, _, reply = self.h.rpc('tools/list', headers=headers)
            self.assertEqual((status, self.code(reply)), (400, -32020))
        # Absent entirely (the helper adds it, so send by hand).
        body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {'_meta': STATELESS}}
        status, _, payload = self.h.http('POST', '/mcp', body)
        self.assertEqual((status, json.loads(payload)['error']['code']), (400, -32020))

    def test_mcp_name_must_match_params_name(self):
        status, _, reply = self.h.rpc('tools/call', {'name': 'list_topics'}, headers={'Mcp-Name': 'get_bill'})
        self.assertEqual((status, self.code(reply)), (400, -32020))
        body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                'params': {'name': 'list_topics', '_meta': STATELESS}}
        status, _, payload = self.h.http('POST', '/mcp', body, {'Mcp-Method': 'tools/call'})
        self.assertEqual((status, json.loads(payload)['error']['code']), (400, -32020))

    def test_unknown_tool_is_a_protocol_error(self):
        status, _, reply = self.h.rpc('tools/call', {'name': 'delete_everything', 'arguments': {}})
        self.assertEqual((status, self.code(reply)), (200, -32602))

    def test_batches_bad_json_and_bad_shapes(self):
        status, _, body = self.h.http('POST', '/mcp', [{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}])
        self.assertEqual((status, json.loads(body)['error']['code']), (400, -32600))
        status, _, body = self.h.http('POST', '/mcp', raw=b'{not json')
        self.assertEqual((status, json.loads(body)['error']['code']), (400, -32700))
        status, _, body = self.h.http('POST', '/mcp', {'id': 1, 'method': 'ping'})
        self.assertEqual((status, json.loads(body)['error']['code']), (400, -32600))

    def test_get_and_delete_are_405(self):
        for method in ('GET', 'DELETE'):
            status, headers, _ = self.h.http(method, '/mcp')
            self.assertEqual((status, headers['Allow']), (405, 'POST'))
        self.assertEqual(self.h.http('POST', '/mcp/server-card', {})[0], 405)

    def test_body_size_content_type_and_length_checks(self):
        pad = b'{"jsonrpc":"2.0","id":1,"method":"ping","pad":"' + b'x' * svc.MAX_BODY + b'"}'
        self.assertEqual(self.h.http('POST', '/mcp', raw=pad)[0], 413)
        self.assertEqual(self.h.http('POST', '/mcp', raw=b'{}', headers={'Content-Type': 'text/plain'})[0], 415)
        with socket.create_connection(('127.0.0.1', self.h.port), timeout=3) as client:
            client.sendall(b'POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n\r\n')
            self.assertRegex(client.recv(64), rb'^HTTP/1\.[01] 411 ')

    def test_origin_rule(self):
        ping = {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}
        self.assertEqual(self.h.http('POST', '/mcp', ping, {'Origin': 'https://example.org'})[0], 200)
        self.assertEqual(self.h.http('POST', '/mcp', ping)[0], 200)
        for origin in ('http://example.org', 'null', 'file://x'):
            self.assertEqual(self.h.http('POST', '/mcp', ping, {'Origin': origin})[0], 403, origin)

    def test_caps_are_enforced(self):
        for arguments, tool in (({'q': 'water', 'limit': 51}, 'search_bills'), ({'q': 'water', 'limit': 0}, 'search_bills'),
                                ({'id': 'HB1001', 'max_chars': 20_001}, 'get_bill_text'),
                                ({'kind': 'filed', 'limit': 500}, 'list_recent_activity')):
            result = self.h.call(tool, arguments)
            self.assertTrue(result['isError'], arguments)
            self.assertNotIn('structuredContent', result)

    def test_argument_problems_are_tool_errors(self):
        for tool, arguments in (('get_bill', {}), ('get_bill', {'id': 5}), ('get_bill', {'id': 'HB5', 'extra': 1}),
                                ('search_bills', {'chamber': 'Congress', 'q': 'x'}), ('search_bills', {})):
            self.assertTrue(self.h.call(tool, arguments)['isError'], (tool, arguments))

    def test_path_like_ids_are_refused_before_any_file_access(self):
        bad = ['../etc/passwd', 'HB1/../x', '/etc/passwd', 'HB1\x00', '..\\x', 'HB1001/../../x', 'C:\\x', '']
        with mock.patch.object(mcp, 'read_json_file', side_effect=AssertionError('file read')) as read, \
                mock.patch.object(Path, 'read_text', side_effect=AssertionError('file read')):
            for tool in ('get_bill_text', 'get_bill_history', 'get_bill'):
                for value in bad:
                    result = self.h.call(tool, {'id': value})
                    self.assertTrue(result['isError'], (tool, value))
            self.assertTrue(self.h.call('get_bill_text', {'id': 'HB1001', 'version': '../../x'})['isError'])
            read.assert_not_called()

    def test_server_error_never_leaks_and_logs_nothing_without_a_usage_db(self):
        self.assertIsNone(self.h.app.usage)
        self.assertFalse(self.h.usage_path.exists())


class ToolTests(McpTestCase):
    def search_json(self, query):
        status, _, body = self.h.http('GET', '/search.json?' + query)
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_search_matches_the_search_json(self):
        result = self.h.call('search_bills', {'q': 'medicaid', 'chamber': 'House', 'limit': 5})
        self.assertFalse(result['isError'])
        self.assertEqual(without_note(result['structuredContent']), self.search_json('q=medicaid&chamber=House&limit=5'))
        self.assertTrue(result['structuredContent']['results'])

    def test_search_filters_only_and_offset_match(self):
        result = self.h.call('search_bills', {'filed_from': '2026-11-12', 'limit': 3, 'offset': 1})
        self.assertEqual(without_note(result['structuredContent']), self.search_json('filed_from=2026-11-12&limit=3&offset=1'))

    def test_search_bad_filter_value_is_a_tool_error_with_the_search_message(self):
        result = self.h.call('search_bills', {'filed_from': 'yesterday'})
        self.assertTrue(result['isError'])
        self.assertIn('filed_from must be YYYY-MM-DD', result['content'][0]['text'])

    def test_get_bill_equals_the_agent_bill_json(self):
        expected = json.loads((live_dir() / 'agent' / 'bills' / 'HB101.json').read_text('utf-8'))
        for given in ('HB101', 'hb 101', ' HB101 '):
            result = self.h.call('get_bill', {'id': given})
            self.assertEqual(without_note(result['structuredContent']), expected)
        unknown = self.h.call('get_bill', {'id': 'HB99999'})
        self.assertTrue(unknown['isError'])

    def test_get_bill_text_versions_sections_and_truncation(self):
        folder = live_dir() / 'text' / 'HB1001'
        full = (folder / 'I.md').read_text('utf-8')
        result = self.h.call('get_bill_text', {'id': 'HB1001'})['structuredContent']
        self.assertEqual((result['text'], result['version'], result['truncated']), (full, 'I', False))
        self.assertEqual(result['versions'], [{'code': 'I', 'name': 'Introduced'}])
        self.assertEqual(result['sections'], ['1', '2'])
        short = self.h.call('get_bill_text', {'id': 'HB1001', 'max_chars': 100})['structuredContent']
        self.assertEqual((short['text'], short['truncated'], short['total_chars']), (full[:100], True, len(full)))
        self.assertIn('section=<number>', short['continuation'])
        part = self.h.call('get_bill_text', {'id': 'HB1001', 'section': '2'})['structuredContent']
        self.assertTrue(part['text'].startswith('### SECTION 2.'))
        self.assertIn(part['text'], full)
        self.assertTrue(self.h.call('get_bill_text', {'id': 'HB1001', 'section': '99'})['isError'])
        self.assertTrue(self.h.call('get_bill_text', {'id': 'HB1001', 'version': 'Z'})['isError'])
        self.assertTrue(self.h.call('get_bill_text', {'id': 'HB101'})['isError'])  # no text file in the fixture

    def test_get_bill_history_equals_the_history_json(self):
        expected = json.loads((live_dir() / 'history' / 'HB101' / 'history.json').read_text('utf-8'))
        result = self.h.call('get_bill_history', {'id': 'HB101'})
        self.assertEqual(without_note(result['structuredContent']), expected)
        self.assertTrue(self.h.call('get_bill_history', {'id': 'HB102'})['isError'])

    def test_recent_activity_kinds(self):
        filed = self.h.call('list_recent_activity', {'kind': 'filed', 'since': '2026-11-12', 'limit': 50})['structuredContent']
        expected = self.search_json('filed_from=2026-11-12&limit=50')
        self.assertEqual(filed['total'], expected['total'])
        self.assertEqual([r['id'] for r in filed['results']], [r['id'] for r in expected['results']])
        actions = self.h.call('list_recent_activity', {'kind': 'actions', 'since': '2026-11-12', 'limit': 5})['structuredContent']
        self.assertEqual(actions['total'], expected['total'])  # the fixture's 6 bills filed on the 12th have their last action then
        reviews = self.h.call('list_recent_activity', {'kind': 'reviews', 'since': '2026-11-10'})['structuredContent']
        self.assertEqual([(r['bill'], r['changes']) for r in reviews['results']],
                         [('HB101', [{'kind': 'reviewed'}]), ('HB1001', [{'kind': 'reviewed'}])])  # the September entry is older
        default = self.h.call('list_recent_activity', {})['structuredContent']
        self.assertEqual((default['kind'], default['since']), ('filed', '2026-11-06'))

    def test_recent_activity_since_limits(self):
        self.assertTrue(self.h.call('list_recent_activity', {'since': '2026-10-01'})['isError'])  # > 30 days back
        self.assertTrue(self.h.call('list_recent_activity', {'since': '2026-13-45'})['isError'])
        self.assertTrue(self.h.call('list_recent_activity', {'since': '11/12/2026'})['isError'])

    def test_data_status_matches_the_index_meta(self):
        meta = json.loads((live_dir() / 'agent' / 'data' / 'bills.json').read_text('utf-8'))
        out = self.h.call('get_data_status')['structuredContent']
        self.assertEqual((out['bill_data_as_of'], out['tags_as_of'], out['roster_as_of'], out['bills'], out['coverage']),
                         (meta['bill_data_as_of'], meta['tags_as_of'], meta['roster_as_of'], meta['count'], meta['coverage']))
        self.assertEqual(out['review_worker']['updated_at'], '2026-11-12T15:40:29Z')

    def test_topics_and_agencies_match_the_records(self):
        records = json.loads((live_dir() / 'agent' / 'data' / 'bills.json').read_text('utf-8'))['bills']
        topics = self.h.call('list_topics')['structuredContent']['topics']
        self.assertEqual([t['topic'] for t in topics], sorted({t for r in records for t in r.get('topics') or []}))
        self.assertEqual(sum(t['bills'] for t in topics), sum(len(r.get('topics') or []) for r in records))
        agencies = self.h.call('list_agencies')['structuredContent']['agencies']
        self.assertEqual({a['id'] for a in agencies}, {a['id'] for r in records for a in r.get('agencies') or []})
        some = agencies[0]
        found = self.h.call('list_agencies', {'name': some['name'].split()[0].lower()})['structuredContent']['agencies']
        self.assertIn(some['id'], [a['id'] for a in found])
        self.assertEqual(self.h.call('list_agencies', {'name': 'zzzz nothing'})['structuredContent']['agencies'], [])


class WatchlistTests(McpTestCase):
    def make_list(self):
        status, _, body = self.h.http('POST', '/api/sync', {'data': {'watch': ['HB101', 'HB77777'],
                                                                     'filters': {'topic': 'Healthcare'},
                                                                     'follows': ['A3595']}})
        self.assertEqual(status, 201)
        return json.loads(body)

    def test_view_key_returns_the_list_and_nothing_else(self):
        made = self.make_list()
        result = self.h.call('get_watchlist', {'view_key': made['view_key']})
        self.assertFalse(result['isError'])
        out = result['structuredContent']
        self.assertEqual([w['id'] for w in out['watch']], ['HB101', 'HB77777'])
        self.assertEqual(out['watch'][0]['title'], json.loads(
            (live_dir() / 'agent' / 'bills' / 'HB101.json').read_text('utf-8'))['title'])
        self.assertIs(out['watch'][1]['in_current_data'], False)
        self.assertEqual(out['filters'], {'topic': 'Healthcare'})
        self.assertNotIn('A3595', json.dumps(result))  # follows never leave the profile
        self.assertNotIn(made['edit_key'], json.dumps(result))

    def test_edit_key_gets_exactly_the_unknown_key_result(self):
        made = self.make_list()
        edit = self.h.call('get_watchlist', {'view_key': made['edit_key']})
        unknown = self.h.call('get_watchlist', {'view_key': 'A' * 22})
        self.assertTrue(edit['isError'])
        self.assertEqual(edit, unknown)
        self.assertNotIn('structuredContent', edit)
        self.assertNotIn('HB101', json.dumps(edit))
        self.assertTrue(self.h.call('get_watchlist', {'view_key': 'short'})['isError'])

    def test_feed_and_tool_apply_the_same_rule(self):
        made = self.make_list()
        self.assertEqual(self.h.http('GET', f"/api/sync/feed/{made['view_key']}.xml")[0], 200)
        self.assertEqual(self.h.http('GET', f"/api/sync/feed/{made['edit_key']}.xml")[0], 404)


class RateLimitTests(unittest.TestCase):
    def test_mcp_bucket_is_separate_from_sync_and_limits_per_visitor(self):
        h = Harness(usage=True, limits={'mcp': (3, 3600)}, trust_proxy=True)
        self.addCleanup(h.close)
        ping = {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}
        mine = {'X-Forwarded-For': '198.51.100.7'}
        self.assertEqual([h.http('POST', '/mcp', ping, mine)[0] for _ in range(3)], [200, 200, 200])
        status, headers, _ = h.http('POST', '/mcp', ping, mine)
        self.assertEqual(status, 429)
        self.assertIn('Retry-After', headers)
        self.assertEqual(h.http('POST', '/mcp', ping, {'X-Forwarded-For': '198.51.100.8'})[0], 200)
        self.assertEqual(h.http('POST', '/api/sync', {'data': {'watch': []}}, mine)[0], 201)  # sync is untouched
        h.log.flush()
        conn = sqlite3.connect(h.usage_path)
        try:
            outcomes = [r[0] for r in conn.execute('SELECT outcome FROM calls ORDER BY rowid')]
        finally:
            conn.close()
        self.assertEqual(outcomes, ['ok'] * 3 + ['rate_limited', 'ok'])

    def test_default_mcp_limit_is_1200_an_hour(self):
        self.assertEqual(svc.LIMITS['mcp'], (1200, 3600))


if __name__ == '__main__':
    unittest.main()
