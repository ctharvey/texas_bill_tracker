"""Approved re-review batches (#17): exactly the listed bills, once, with today's request and never past the limit.
Real main / FlexBoundary / ledger; only the OpenAI SDK is faked. No network, no paid calls."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review_stages_pipeline import (  # noqa: E402
    CLASSIFY, GOOD_CHANGES, QUOTE_H, QUOTE_I, UPDATE, body, classification, classification_result, md_h)
from test_standing_reviews import SECOND, StandingCase, cut, new_area  # noqa: E402
from atlas.review import batches as review_batches  # noqa: E402
import rereview_batches  # noqa: E402

GOOD = {'name': 'b', 'reason': 'Why.', 'limit_usd': 3, 'groups': [{'rule': 'How.', 'bills': ['HB1', 'SB2']}]}


class FileTests(unittest.TestCase):
    def test_a_good_file(self):
        batch = review_batches.parse({**GOOD, 'groups': GOOD['groups'] + [
            {'rule': 'Cut off.', 'bills': ['HB9'], 'more_room': True}]}, 'b')
        self.assertEqual(batch, {'name': 'b', 'limit': 3.0, 'paused': False,
                                 'bills': {'HB1': 0, 'SB2': 0, 'HB9': classification.MAX_FIRST_PASS_RETRIES}})

    def test_unclear_files_are_refused(self):
        group = GOOD['groups'][0]
        for change in ({'limit_usd': None}, {'limit_usd': 0}, {'limit_usd': True}, {'limit_usd': float('nan')},
                       {'limit_usd': review_batches.MAX_LIMIT_USD + 1}, {'reason': ' '}, {'name': 'other'},
                       {'groups': []}, {'groups': [group, group]}, {'groups': [{**group, 'bills': ['HB 1']}]},
                       {'groups': [{**group, 'bills': []}]}, {'paused': 'no'}, {'limit': 3}):
            with self.subTest(change), self.assertRaises(review_batches.BatchError):
                review_batches.parse({**GOOD, **change}, 'b')
        with self.assertRaises(review_batches.BatchError):
            review_batches.parse({k: v for k, v in GOOD.items() if k != 'limit_usd'}, 'b')

    def test_every_batch_in_the_repo_is_valid(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            batches = review_batches.load(review_batches.BATCH_DIR)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(len(batches), len(list(review_batches.BATCH_DIR.glob('*.json'))))

    def test_the_family_law_batch(self):
        data = json.loads((review_batches.BATCH_DIR / '2026-12-family-law.json').read_text('utf-8'))
        batch = review_batches.parse(data, '2026-12-family-law')
        self.assertEqual([len(g['bills']) for g in data['groups']], [129, 60, 7])
        self.assertEqual(batch['limit'], 3)
        self.assertIn('Family law', classification.load_policy_tags())
        self.assertEqual(batch['bills']['HB634'], 0)  # the two bills the issue names
        self.assertEqual(batch['bills']['SB180'], 0)
        self.assertEqual(batch['bills']['HB126'], classification.MAX_FIRST_PASS_RETRIES)


class BatchTests(StandingCase):
    def setUp(self):
        super().setUp()
        self.bills = ['HB%d' % n for n in range(1, 9)]
        self.seed(self.bills)
        self.runs(2)
        self.mark = len(self.sdk.requests)

    def approve(self, *groups, limit=3, name='b', **extra):
        groups = [{'rule': 'How.', **(g if isinstance(g, dict) else {'bills': g})} for g in groups]
        self.batch_dir.mkdir(exist_ok=True)
        (self.batch_dir / (name + '.json')).write_text(json.dumps(
            {'name': name, 'reason': 'Why.', 'limit_usd': limit, 'groups': groups, **extra}), 'utf-8')

    def state(self, name='b'):
        return json.loads((self.cache / 'batches' / (name + '.json')).read_text('utf-8'))

    def states(self, name='b'):
        return {b: e['state'] for b, e in self.state(name)['bills'].items()}

    def sent(self, kind=None):
        return [b for b, name in self.sent_since(self.mark) if kind in (None, name)]

    def tagged(self, bill, text):
        """Today's answer: the new policy area, when the request offers it."""
        result = classification_result(bill, QUOTE_I)
        if 'Made-up area' in text:
            result['policy_tags'] = [{'tag': 'Made-up area', 'explanation': 'Families.', 'evidence': [
                {'span_id': 'P002S001', 'quote': QUOTE_I}]}]
        return body(result)

    def test_only_the_listed_bills_are_redone_once(self):
        self.overrides[CLASSIFY] = self.tagged
        self.approve(['HB3', 'HB5'])
        with new_area():
            out = '\n'.join(self.runs(8))
        self.assertEqual(sorted(self.sent(CLASSIFY)), ['HB3', 'HB5'])
        # Their headline and scope votes follow, because their verified review changed; nobody else's do.
        self.assertEqual(sorted(set(self.sent())), ['HB3', 'HB5'])
        self.assertEqual(self.review('HB3')['result']['policy_tags'][0]['tag'], 'Made-up area')
        self.assertEqual(self.review('HB4')['result']['policy_tags'], [])
        self.assertEqual(self.states(), {'HB3': 'done', 'HB5': 'done'})
        self.assertIn('Batch b: 2 of 2 bills settled', out)
        # Every call made for the batch is booked to it, the later passes' too.
        self.assertEqual(sorted(self.state()['calls'].values()), sorted(self.sent()))

    def test_the_limit_holds_for_every_worker_count_and_new_bills_go_on(self):
        for workers in ('1', '4'):
            with self.subTest(workers):
                name = 'limit' + workers
                usage = {'input_tokens': 9000, 'output_tokens': 40000}  # $0.0105 a call
                self.overrides[CLASSIFY] = lambda bill, text: {**self.tagged(bill, text), 'usage': usage}
                self.approve(self.bills, limit=.09, name=name)
                self.mark = len(self.sdk.requests)
                area = patch.object(classification, 'load_policy_tags', side_effect=lambda *a, **k: ['Taxes', 'W' + workers])
                self.overrides[SECOND] = lambda bill, text: {**body({
                    'headline': 'Head.', 'search_terms': [], 'opposing_terms': [], 'suggestions': [],
                    'all_state_agencies': {'applies': False, 'explanation': 'No.', 'quotes': []}}), 'usage': usage}
                with area:
                    out = '\n'.join(self.runs(6, '--workers', workers))
                redone = [b for b in self.sent(CLASSIFY)]
                self.assertTrue(0 < len(redone) < len(self.bills), redone)
                self.assertIn('no room for another bill this run', out)
                self.assertLessEqual(self.spent(name), .09)
                new = 'HB9' + workers
                self.seed(self.bills + [new])
                self.runs(1, '--workers', workers)
                self.assertIn(new, self.sent(CLASSIFY))
                (self.batch_dir / (name + '.json')).unlink()
                self.seed(self.bills)

    def spent(self, name):
        calls = self.state(name)['calls']
        ledger = json.loads((self.cache / 'budget.json').read_text('utf-8'))
        return sum(row.get('cost') or row.get('reserved') or 0 for rows in ledger.values() for key, row in rows.items()
                   if key in calls)

    def test_a_paused_a_bad_and_a_damaged_batch_send_nothing(self):
        self.approve(['HB1'], paused=True)
        self.approve(['HB2'], name='bad', limit=0)
        self.approve(['HB3'], name='damaged')
        (self.cache / 'batches').mkdir(exist_ok=True)
        (self.cache / 'batches' / 'damaged.json').write_text('{', 'utf-8')
        with new_area():
            out = '\n'.join(self.runs(3))
        self.assertEqual(self.sent(), [])
        self.assertIn('Batch refused - bad: `limit_usd` must be above 0', out)
        self.assertIn('Batch refused - damaged', out)

    def test_a_failed_redo_is_tried_with_more_room_then_leaves_the_old_review(self):
        before = self.review('HB1')
        self.overrides[CLASSIFY] = cut
        self.approve(['HB1'])
        with new_area():
            self.runs(8)
        self.assertEqual(self.sent(), ['HB1'] * 3)
        self.assertEqual(self.review('HB1')['first_pass_request_key'], before['first_pass_request_key'])
        self.assertEqual(self.states(), {'HB1': 'kept_old'})
        self.assertEqual(self.queue()['retry'], [])

    def test_a_group_with_more_room_starts_at_the_largest_answer(self):
        caps, real = [], self.sdk.create

        def create(**kw):
            caps.append(kw['max_output_tokens'])
            return real(**kw)
        self.approve({'bills': ['HB1'], 'more_room': True})
        with patch.object(self.sdk, 'create', side_effect=create):
            self.runs(4)
        self.assertEqual(caps, [36000])  # the same verified review, so no later pass
        self.assertEqual(self.states(), {'HB1': 'done'})

    def test_the_new_review_replaces_one_with_more_quotes_but_not_a_verified_summary(self):
        rich = self.review('HB1')
        rich['validation']['verified_citations'] += [{'claim': 'agencies:%d' % n, 'status': 'resolved'} for n in range(5)]
        (self.cache / 'reviews' / 'HB1.json').write_text(json.dumps(rich), 'utf-8')
        self.overrides[CLASSIFY] = lambda bill, text: (
            self.tagged(bill, text) if bill == 'HB1' else body(classification_result(bill, 'Not in the bill.')))
        self.overrides['targeted_bill_review_v1'] = lambda bill, text: body(
            {'status': 'unresolved', 'answer': 'No.', 'evidence_ids': ['E0001'], 'corrections': []})
        self.approve(['HB1', 'HB2'])
        with new_area():
            self.runs(8)
        self.assertEqual(self.review('HB1')['result']['policy_tags'][0]['tag'], 'Made-up area')
        self.assertEqual(self.review('HB2')['result']['summary']['evidence'][0]['quote'], QUOTE_I)
        self.assertEqual(self.states(), {'HB1': 'done', 'HB2': 'kept_old'})
        self.assertEqual(self.sent(CLASSIFY).count('HB2'), 3)

    def test_a_new_version_settles_the_bills_turn(self):
        self.approve(['HB1'])
        self.put('HB1', 'H', md_h('HB1'))
        with new_area():
            self.runs(4)
        self.assertEqual([n for b, n in self.sent_since(self.mark) if n != SECOND], [UPDATE])
        self.assertEqual(self.states(), {'HB1': 'new_text'})
        self.assertEqual(self.state()['calls'], {})

    def test_a_version_updated_bill_keeps_what_changed(self):
        self.put('HB1', 'H', md_h('HB1'))
        self.runs(2)
        self.mark = len(self.sdk.requests)
        self.approve(['HB1'])
        with new_area():
            self.runs(8)
        self.assertEqual([n for b, n in self.sent_since(self.mark) if n != SECOND], [UPDATE])
        self.assertEqual(len(self.review('HB1')['changes']), len(GOOD_CHANGES))
        self.assertEqual(self.review('HB1')['version_update']['from_code'], 'I')

    def test_a_stopped_run_resumes_the_same_request_and_never_pays_twice(self):
        self.overrides['targeted_bill_review_v1'] = lambda bill, text: RuntimeError('unused')
        self.approve(['HB1'])
        from atlas.review import worker as review_worker
        real = review_worker.run_document

        def stop(*args, **kwargs):
            out = real(*args, **kwargs)
            if kwargs.get('request') and not kwargs.get('replay_of'):
                raise KeyboardInterrupt  # killed after the paid answer, before the review was recorded
            return out
        with new_area(), patch.object(review_worker, 'run_document', side_effect=stop), \
                self.assertRaises(KeyboardInterrupt):
            self.runs(1)
        self.assertEqual(self.sent(CLASSIFY), ['HB1'])
        with patch.object(classification, 'load_policy_tags', side_effect=lambda *a, **k: ['Something else']):
            self.runs(3)
        self.assertEqual(self.sent(CLASSIFY), ['HB1'])
        self.assertEqual(self.states(), {'HB1': 'done'})
        self.assertEqual(len(self.state()['calls']), 1)

    def test_one_bill_run_by_hand_leaves_batches_alone(self):
        self.approve(['HB1', 'HB2'])
        with new_area():
            self.runs(1, '--bill-id', 'HB5')
        self.assertEqual(self.sent(), [])


class ReportTests(StandingCase):
    def report(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rereview_batches.main([*argv, '--batches', str(self.batch_dir)])
        return code, out.getvalue()

    def files(self):
        return {p: p.read_bytes() for p in sorted(self.cache.rglob('*')) if p.is_file()}

    def setUp(self):
        super().setUp()
        self.seed(['HB1', 'HB2'])
        self.runs(2)
        self.batch_dir.mkdir()
        (self.batch_dir / 'b.json').write_text(json.dumps(GOOD), 'utf-8')

    def test_preview_counts_and_prices_from_public_data_alone(self):
        code, out = self.report('preview', 'b', '--live', str(self.live))
        self.assertEqual(code, 0)
        self.assertIn('Total: 1 of 2 reviewed bills. Usual cost about $0.01', out)
        self.assertIn('Not reviewed yet, so not redone (1): SB2', out)
        self.assertNotIn('not readable', out)
        (self.batch_dir / 'b.json').write_text(json.dumps({**GOOD, 'limit_usd': None}), 'utf-8')
        self.assertEqual(self.report('preview', 'b', '--live', str(self.live))[0], 1)

    def test_check_reads_the_cache_and_changes_nothing(self):
        (self.cache / 'requests' / (self.review('HB2')['first_pass_request_key'] + '.json')).unlink()
        before = self.files()
        with new_area():
            code, out = self.report('check', '--cache-dir', str(self.cache))
        self.assertEqual((code, self.files()), (0, before))
        self.assertIn('2 finished reviews', out)
        self.assertIn('missing: 1 - kept as they are, never sent again: HB2', out)
        self.assertIn('Made without a current policy area: Made-up area 1', out)
        self.assertIn('Batch b: open 2; $0.0000 of $3.00 spent', out)


class ChargeTests(StandingCase):
    def test_a_call_that_would_pass_the_limit_is_refused_before_it_is_sent(self):
        from atlas.llm import flex_boundary
        from atlas.llm.extraction_cache import BatchLimit
        boundary = flex_boundary.FlexBoundary(self.cache, None, None, openai_factory=lambda: self.sdk)
        batch = review_batches.parse(GOOD, 'b')
        boundary.batches = review_batches.Batches([batch], self.cache, boundary)
        request = classification.build_request(
            extraction_document('HB1'), [{'id': 'x', 'name': 'X'}])
        self.assertTrue(boundary.batches.begin('b', 'HB1', request, 'k'))
        batch['limit'] = .000001
        with boundary.for_bill('HB1'), self.assertRaises(BatchLimit):
            boundary.execute(request, lambda: boundary.send(request))
        self.assertEqual(self.sdk.requests, [])
        self.assertEqual(self.ledger_states(), [])


def extraction_document(bill):
    from atlas.extraction import extract_bill
    return extract_bill.document_from_pages(bill, '90R', 'introduced', ['The board shall publish maps.'])


if __name__ == '__main__':
    unittest.main()
