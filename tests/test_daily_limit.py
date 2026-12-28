"""Daily spending limit behavior: a normal pause, no exit 2, no lost work and no replaced review."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_review_stages_pipeline import (  # noqa: E402
    StagesCase, CLASSIFY, FISCAL, QUOTE_I, REAL_BOUNDARY, body, classification_result
)
from test_flex_boundary import Err  # noqa: E402
from atlas.llm import flex_boundary  # noqa: E402
from atlas.llm import extraction_cache as ec  # noqa: E402
from atlas.extraction import classify_bill as classification  # noqa: E402
from atlas.review import audit as review_audit  # noqa: E402
from atlas.review import documents as review_documents  # noqa: E402
from atlas.review import questions as review_questions  # noqa: E402
from atlas.review import stages as review_stages  # noqa: E402
from atlas.review import topic_suggestions  # noqa: E402
from atlas.review import worker as review_worker  # noqa: E402
from cth_flex.cost import reservation_usd  # noqa: E402
SUGGEST = 'texas_bill_second_pass_v1'
ENTITIES = 'texas_bill_related_entities_v1'
AUDIT = 'texas_bill_review_audit_v1'
FISCAL_QUOTE = 'The cost to the state is estimated at one million dollars.'
QUESTION = {'question': 'Does the sunset apply?', 'affected_claims': ['summary'],
            'span_ids': ['P004S001'], 'needed_source': None}


class Reply:
    def __init__(self, payload):
        self.payload = payload

    def model_dump(self, mode='json'):
        return self.payload


class TinySDK:
    """Minimal fake sender for boundary-level tests."""
    def __init__(self, script=()):
        self.script, self.calls, self.responses = list(script), [], self

    def with_options(self, **kwargs):
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0) if self.script else body({})
        if isinstance(item, BaseException):
            raise item
        return Reply(item)


class DailyLimitCase(StagesCase):
    def setUp(self):
        super().setUp()
        self.first_uncertainties = []
        self.true_vote = None

    def respond(self, bill, name, text):
        if name == CLASSIFY:
            return body(classification_result(bill, QUOTE_I, self.first_uncertainties))
        if name == SUGGEST:
            applies = self.true_vote == 2 and 'RUN: 2' in text
            return body({'headline': 'Headline', 'search_terms': ['widgets'], 'opposing_terms': [],
                         'suggestions': [], 'all_state_agencies': {
                             'applies': applies, 'explanation': 'Applies.' if applies else '',
                             'quotes': [QUOTE_I] if applies else []}})
        if name == FISCAL:
            quote = re.search(r'The cost to the state is estimated at \w+ million dollars\.', text)[0]
            return body({'bill_id': bill, 'fiscal_summary': {
                'text': 'Costs.', 'evidence': [{'doc_id': 'F1', 'quote': quote}]},
                'agencies': [], 'disagreements': [], 'no_fiscal_implication': False})
        if name == ENTITIES:
            return body({'entities': []})
        if name == AUDIT:
            return body({'verdict': 'agree', 'issues': []})
        raise RuntimeError('unexpected request kind ' + name)

    def run_main(self, *extra, stages=False, day=None):
        argv = ['review_pipeline.py', '--cache-dir', str(self.cache), '--snapshot', str(self.snap),
                '--execute', '--transport', 'flex', '--publish-tags', str(self.tags),
                '--input', 'markdown']
        if stages:
            argv.append('--stages')

        def make(cache_dir, daily, run):
            boundary = REAL_BOUNDARY(cache_dir, daily, run, openai_factory=lambda: self.sdk,
                                     sleep=lambda seconds: None, log=lambda text: None)
            if day is not None:
                boundary.spend.day = lambda: day
            return boundary

        out = io.StringIO()
        with patch.object(sys, 'argv', argv + list(extra)), \
                patch.object(flex_boundary, 'FlexBoundary', side_effect=make), \
                contextlib.redirect_stdout(out):
            review_worker.main()
        self.assertEqual('SAFETY STOP' in out.getvalue(), self.expect_safety_stop, out.getvalue())
        return out.getvalue()

    def status(self):
        return json.loads((self.live / 'luna' / 'status.json').read_text('utf-8'))

    def review_path(self, bill='HB1'):
        return self.cache / 'reviews' / (bill + '.json')

    def stored_reviews(self, bills):
        return {b: (self.review_path(b).read_bytes() if self.review_path(b).exists() else None) for b in bills}

    def ledger_rows(self):
        path = self.cache / 'budget.json'
        ledger = json.loads(path.read_text('utf-8')) if path.exists() else {}
        return [row for day in ledger.values() for row in day.values()]

    def call_cost(self):
        return flex_boundary_rates_cost(body({}))

    def assert_no_pending(self):
        self.assertNotIn('pending', [row.get('state') for row in self.ledger_rows()])

    def assert_no_amounts(self, status):
        self.assertNotIn('$', json.dumps(status))

        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    self.assertFalse(any(word in key.lower() for word in ('cost', 'spent', 'usd', 'amount', 'dollar')))
                    self.assertNotIsInstance(item, float)
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(status)

    def assert_limit_status(self, day=None):
        status = self.status()
        self.assertIn('limit_reached_on', status)
        if day is not None:
            self.assertEqual(status['limit_reached_on'], day)
        else:
            self.assertRegex(status['limit_reached_on'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertFalse(status['running'])
        self.assert_no_amounts(status)
        self.assert_no_pending()
        return status


def flex_boundary_rates_cost(response):
    import cth_flex
    return cth_flex.cost_usd(cth_flex.usage_from_response(response), flex_boundary.LUNA_RATES)


class PhaseLimitTests(DailyLimitCase):
    def test_first_pass_limit_pauses_normally(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.seed(['HB1', 'HB2'])
                out = self.run_main('--workers', str(workers), '--daily-budget', '0.0001', '--run-budget', '0.0001')
                self.assertEqual(self.sdk.requests, [])
                self.assertFalse(self.review_path('HB1').exists())
                self.assertFalse(self.review_path('HB2').exists())
                self.assert_limit_status()
                self.assertIn('BudgetExceeded', out)
                path = self.cache / 'queue.json'
                queue = json.loads(path.read_text('utf-8')) if path.exists() else {}
                self.assertEqual(queue.get('seen', []), [])

    def test_question_limit_keeps_stored_reviews(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.first_uncertainties = [dict(QUESTION)]
                self.seed(['HB1', 'HB2'])
                self.run_main()
                before = self.stored_reviews(['HB1', 'HB2'])
                self.assertIsNotNone(before['HB1'])
                mark = len(self.sdk.requests)
                out = self.run_main('--workers', str(workers), '--daily-budget', '0.0005', '--run-budget', '0.0005')
                self.assertEqual(self.sdk.requests[mark:], [])
                self.assert_limit_status()
                self.assertIn('BudgetExceeded', out)
                self.assertIn('during review questions', out)
                queue = json.loads((self.cache / 'queue.json').read_text('utf-8'))
                self.assertTrue({'HB1', 'HB2'} <= set(queue.get('retry', [])))

    def test_fiscal_check_limit_keeps_stored_reviews(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.seed(['HB1', 'HB2'])
                for bill in ('HB1', 'HB2'):
                    self.put_fiscal(bill, 'I', f'# Fiscal Note MARKER-{bill}\n\n{FISCAL_QUOTE}\n')
                self.run_main(stages=True)
                for bill in ('HB1', 'HB2'):
                    self.assertEqual(self.sdk.requests.count((bill, FISCAL)), 0)  # a first pass does no fiscal check
                    self.assertTrue(self.review_path(bill).exists())
                    self.assertFalse((self.cache / 'fiscal' / (bill + '.json')).exists())
                before = self.stored_reviews(['HB1', 'HB2'])
                mark = len(self.sdk.requests)
                out = self.run_main('--workers', str(workers), '--daily-budget', '0.0005', '--run-budget', '0.0005',
                                    stages=True)
                self.assertEqual(self.sdk.requests[mark:], [])
                self.assertEqual(self.stored_reviews(['HB1', 'HB2']), before)
                self.assert_limit_status()
                self.assertIn('BudgetExceeded (fiscal check)', out)
                queue = json.loads((self.cache / 'queue.json').read_text('utf-8'))
                refused = {'HB1', 'HB2'} & set(queue.get('retry', []))
                self.assertTrue(refused)
                for bill in ('HB1', 'HB2'):
                    self.assertFalse((self.cache / 'fiscal' / (bill + '.json')).exists())
                self.run_main(stages=True, day='2026-11-10')
                for bill in refused:
                    self.assertTrue((self.cache / 'fiscal' / (bill + '.json')).exists())
                for bill in ('HB1', 'HB2'):
                    self.assertTrue(self.review_path(bill).exists())
                    self.assertIn('result', json.loads(self.review_path(bill).read_text('utf-8')))
                queue = json.loads((self.cache / 'queue.json').read_text('utf-8'))
                self.assertEqual(queue.get('retry'), [])

    def test_stored_review_kept_when_fiscal_check_limit_hits_retry(self):
        self.first_uncertainties = [dict(QUESTION)]
        self.seed(['HB1'])
        self.put_fiscal('HB1', 'I', f'# Fiscal Note MARKER-HB1\n\n{FISCAL_QUOTE}\n')
        self.run_main(stages=True)
        stored = self.stored_reviews(['HB1'])
        bundle = self.review()
        document = review_documents.load_markdown_document('HB1', self.text, 'I')
        question_request = review_questions.resolution_request(
            bundle['questions'][0], bundle['result'], document, [], 'medium', [], None)
        docs = review_stages.load_fiscal_documents('HB1', self.hist, 'I')
        fiscal_request = review_stages.build_fiscal_request(bundle, docs, [])
        q_hold = reservation_usd(question_request, flex_boundary.LUNA_RATES)
        f_hold = reservation_usd(fiscal_request, flex_boundary.LUNA_RATES)
        self.assertLess(q_hold, f_hold)
        limit = (q_hold + f_hold) / 2

        def respond(bill, name, text):
            if name == 'targeted_bill_review_v1':
                return body({'status': 'unresolved', 'answer': 'No.', 'evidence_ids': ['E0001'],
                             'corrections': []})
            return DailyLimitCase.respond(self, bill, name, text)

        with patch.object(self, 'respond', respond):
            out = self.run_main('--daily-budget', str(limit), '--run-budget', str(limit), stages=True)
        self.assertIn('BudgetExceeded (fiscal check)', out)
        self.assertEqual(self.stored_reviews(['HB1']), stored)
        self.assertFalse((self.cache / 'fiscal' / 'HB1.json').exists())
        queue = json.loads((self.cache / 'queue.json').read_text('utf-8'))
        self.assertIn('HB1', queue.get('retry', []))

    def test_entities_limit_ends_the_pass(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.seed(['HB1', 'HB2'])
                self.run_main()
                before = self.stored_reviews(['HB1', 'HB2'])
                mark = len(self.sdk.requests)
                out = self.run_main('--workers', str(workers), '--related-entities',
                                    '--daily-budget', '0.0005', '--run-budget', '0.0005')
                self.assertEqual(self.sdk.requests[mark:], [])
                self.assertEqual(self.stored_reviews(['HB1', 'HB2']), before)
                self.assert_limit_status()
                self.assertIn('Related entities stopped:', out)
                self.assertIn('BudgetExceeded', out)
                self.assertFalse((self.cache / 'entities' / 'HB1.json').exists())

    def test_topic_suggestion_limit_ends_the_pass(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.seed(['HB1', 'HB2'])
                self.run_main()
                before = self.stored_reviews(['HB1', 'HB2'])
                mark = len(self.sdk.requests)
                out = self.run_main('--workers', str(workers), '--suggest-topics',
                                    '--daily-budget', '0.0005', '--run-budget', '0.0005')
                self.assertEqual(self.sdk.requests[mark:], [])
                self.assertEqual(self.stored_reviews(['HB1', 'HB2']), before)
                self.assert_limit_status()
                self.assertIn('Topic suggestions stopped:', out)
                self.assertIn('BudgetExceeded', out)
                self.assertFalse((self.cache / 'suggestions' / 'HB1.json').exists())

    def test_audit_limit_ends_the_pass(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                self.seed(['HB1', 'HB2'])
                self.run_main()
                before = self.stored_reviews(['HB1', 'HB2'])
                mark = len(self.sdk.requests)
                with patch.object(review_audit, 'SAMPLE_PER_MILLE', 1000):
                    out = self.run_main('--workers', str(workers), '--audit-sample',
                                        '--daily-budget', '0.0005', '--run-budget', '0.0005')
                self.assertEqual(self.sdk.requests[mark:], [])
                self.assertEqual(self.stored_reviews(['HB1', 'HB2']), before)
                self.assert_limit_status()
                self.assertIn('Review audit stopped:', out)
                self.assertIn('BudgetExceeded', out)
                self.assertFalse((self.cache / 'audit' / 'HB1.json').exists())


class TopicVoteLimitTests(DailyLimitCase):
    def vote_setup(self, true_vote=None):
        self.true_vote = true_vote
        self.seed(['HB1'])
        self.run_main()
        bundle = json.loads(self.review_path().read_text('utf-8'))
        request = topic_suggestions.build_request(bundle, classification.load_policy_tags())
        hold1 = reservation_usd(request, flex_boundary.LUNA_RATES)
        hold2 = reservation_usd(topic_suggestions.repeat_vote(request, 2), flex_boundary.LUNA_RATES)
        return bundle, hold1, hold2, self.call_cost()

    def test_vote_two_limit_keeps_vote_one(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                _, _hold1, hold2, cost = self.vote_setup()
                limit = hold2 + cost / 2
                out = self.run_main('--workers', str(workers), '--suggest-topics',
                                    '--daily-budget', str(limit), '--run-budget', str(limit),
                                    day='2026-11-09')
                self.assert_limit_status('2026-11-09')
                self.assertIn('Topic suggestions stopped:', out)
                record = json.loads((self.cache / 'suggestions' / 'HB1.json').read_text('utf-8'))
                self.assertEqual(set(record['votes']), {'1'})
                self.assertEqual(len(self.sdk.requests), 2)  # classify + vote 1

    def test_vote_three_limit_keeps_votes_one_and_two(self):
        for workers in (1, 2):
            with self.subTest(workers=workers):
                self.setUp()
                _, _hold1, hold2, cost = self.vote_setup(true_vote=2)
                limit = hold2 + cost * 1.5
                out = self.run_main('--workers', str(workers), '--suggest-topics',
                                    '--daily-budget', str(limit), '--run-budget', str(limit),
                                    day='2026-11-09')
                self.assert_limit_status('2026-11-09')
                self.assertIn('Topic suggestions stopped:', out)
                record = json.loads((self.cache / 'suggestions' / 'HB1.json').read_text('utf-8'))
                self.assertEqual(set(record['votes']), {'1', '2'})
                self.assertEqual(len(self.sdk.requests), 3)  # classify + votes 1 and 2

    def test_second_run_same_day_exits_zero_and_next_day_proceeds(self):
        _, _hold1, hold2, cost = self.vote_setup()
        limit = hold2 + cost / 2
        args = ('--suggest-topics', '--daily-budget', str(limit), '--run-budget', str(limit))
        self.run_main(*args, day='2026-11-09')
        self.assert_limit_status('2026-11-09')
        mark = len(self.sdk.requests)
        self.run_main(*args, day='2026-11-09')
        self.assertEqual(self.sdk.requests[mark:], [])  # the same Chicago day still refuses
        self.assert_limit_status('2026-11-09')
        out = self.run_main(*args, day='2026-11-10')
        status = self.status()
        self.assertNotIn('limit_reached_on', status)
        self.assertFalse(status['running'])
        self.assert_no_amounts(status)
        self.assert_no_pending()
        record = json.loads((self.cache / 'suggestions' / 'HB1.json').read_text('utf-8'))
        self.assertEqual(set(record['votes']), {'1', '2'})  # queued vote 2 was done next day
        self.assertEqual(self.sdk.requests[mark:], [('HB1', SUGGEST)])
        self.assertIn('Topic suggestions checked for 1 bills', out)


class LatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name)

    def boundary(self, sdk, daily, run):
        return flex_boundary.FlexBoundary(self.cache, daily, run, openai_factory=lambda: sdk,
                                          sleep=lambda seconds: None, log=lambda text: None)

    def test_refused_large_request_latches_a_smaller_one(self):
        sdk = TinySDK()
        boundary = self.boundary(sdk, 0.002, 0.002)
        large = {'model': classification.MODEL, 'service_tier': 'flex', 'store': False,
                 'max_output_tokens': 10000, 'input': 'large'}
        small = {'model': classification.MODEL, 'service_tier': 'flex', 'store': False,
                 'max_output_tokens': 100, 'input': 'small'}
        request_send = lambda request: boundary.execute(request, lambda: boundary.send(request))
        with self.assertRaises(ec.BudgetExceeded):
            request_send(large)
        self.assertIsNotNone(boundary.limit_hit_on)
        with self.assertRaises(ec.BudgetExceeded):
            request_send(small)
        self.assertEqual(sdk.calls, [])
        ledger = json.loads((self.cache / 'budget.json').read_text('utf-8')) \
            if (self.cache / 'budget.json').exists() else {}
        self.assertNotIn('pending', [row.get('state') for rows in ledger.values() for row in rows.values()])

    def _fresh(self, sdk):
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name)
        return self.boundary(sdk, .1, .1)

    def test_non_budget_refusals_never_set_limit_hit_on(self):
        class FakeBatch:
            def charge(self, *args):
                return False

            def uncharge(self, key):
                raise AssertionError('nothing was charged')

        class FakeRedo:
            def holds(self, *args):
                return True

        request = {'model': classification.MODEL, 'service_tier': 'flex', 'store': False,
                   'max_output_tokens': 100, 'input': 'marker'}
        cases = (
            ('BatchLimit', lambda b, sdk: setattr(b, 'batches', FakeBatch()), ec.BatchLimit),
            ('RedoHeld', lambda b, sdk: setattr(b, 'redo_stop', FakeRedo()), ec.RedoHeld),
            ('LongContext', lambda b, sdk: setattr(b.spend, 'max_request_bytes', 1), ec.LongContext),
            ('CapacityUnavailable', lambda b, sdk: sdk.script.extend([Err(429, 'flex_unavailable')] * 3),
             ec.CapacityUnavailable),
        )
        for name, arrange, expected in cases:
            with self.subTest(name):
                sdk = TinySDK()
                boundary = self._fresh(sdk)
                arrange(boundary, sdk)
                with self.assertRaises(expected):
                    boundary.execute(request, lambda: boundary.send(request))
                self.assertIsNone(boundary.limit_hit_on)
                self.assertEqual(sdk.calls, [] if name != 'CapacityUnavailable' else sdk.calls)

    def test_cache_hits_still_work_after_the_latch(self):
        sdk = TinySDK()
        boundary = self.boundary(sdk, .0005, .0005)
        request = {'model': classification.MODEL, 'service_tier': 'flex', 'store': False,
                   'max_output_tokens': 100, 'input': 'cached'}
        boundary.cache.directory.mkdir(parents=True, exist_ok=True)
        key = boundary.key(request)
        (boundary.cache.directory / (key + '.json')).write_text(json.dumps({
            'cache_format': 1, 'request_key': key, 'state': 'returned', 'response': body({}),
            'returned_at': 1}), 'utf-8')
        refused = {'model': classification.MODEL, 'service_tier': 'flex', 'store': False,
                   'max_output_tokens': 10000, 'input': 'large'}
        with self.assertRaises(ec.BudgetExceeded):
            boundary.execute(refused, lambda: boundary.send(refused))
        cached = boundary.execute(request, lambda: boundary.send(request))
        self.assertTrue(cached.cache_hit)
        self.assertEqual(sdk.calls, [])


class StatusTests(DailyLimitCase):
    def test_status_has_no_amounts(self):
        self.seed(['HB1'])
        self.run_main('--daily-budget', '0.0001', '--run-budget', '0.0001')
        status = self.status()
        self.assertIn('limit_reached_on', status)
        self.assert_no_amounts(status)
        text = (self.live / 'luna' / 'status.json').read_text('utf-8')
        for word in ('"cost', '"spent', '"usd', '"limit_usd'):
            self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
