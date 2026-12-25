"""Answered stays answered (#17): a finished review of the current text is never paid for again, whatever changes in
what we send; only new text, a retry its own answer owes, or a chosen re-review asks Luna. Real main / FlexBoundary /
ledger; only the OpenAI SDK is faked. No network, no paid calls."""
import collections
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review_stages_pipeline import (  # noqa: E402
    CLASSIFY, GOOD_CHANGES, QUOTE_H, QUOTE_I, UPDATE, StagesCase, body, classification, classification_result,
    extraction_extract_bill, md_h, md_i)
from atlas.review import queue as review_queue  # noqa: E402

SECOND = 'texas_bill_second_pass_v1'
TAGS = classification.load_policy_tags
BUILD = classification.build_request


def cut(bill, text):
    return {'model': classification.MODEL, 'service_tier': 'flex', 'status': 'incomplete',
            'incomplete_details': {'reason': 'max_output_tokens'}, 'output': [],
            'usage': {'input_tokens': 10, 'output_tokens': 12000}}


def second_pass(bill, text):
    return body({'headline': 'Head line here.', 'search_terms': ['widget'], 'opposing_terms': [], 'suggestions': [],
                 'all_state_agencies': {'applies': False, 'explanation': 'No.', 'quotes': []}})


def new_area():
    return patch.object(classification, 'load_policy_tags', side_effect=lambda *a, **k: TAGS() + ['Made-up area'])


class StandingCase(StagesCase):
    def setUp(self):
        super().setUp()
        self.overrides[SECOND] = second_pass

    def runs(self, n, *extra):
        return [self.run_main('--suggest-topics', *extra) for _ in range(n)]

    def queue(self):
        return json.loads((self.cache / 'queue.json').read_text('utf-8'))

    def due(self):
        return json.loads((self.live / 'luna' / 'status.json').read_text('utf-8'))['passes']['review']['due']

    def edit(self, bill, change):
        path = self.cache / 'reviews' / (bill + '.json')
        review = json.loads(path.read_text('utf-8'))
        change(review)
        path.write_text(json.dumps(review), 'utf-8')


class StandingReviewTests(StandingCase):
    def test_a_new_policy_area_sends_nothing_for_any_reviewed_bill_in_any_pass(self):
        bills = ['HB%d' % n for n in range(1, 13)]
        self.seed(bills)
        self.runs(2)
        self.put('HB1', 'H', md_h('HB1'))  # one bill on a version update
        self.runs(2)
        mark = len(self.sdk.requests)
        with new_area():
            self.runs(review_queue.QUIET_ROTATION + 1)
            self.assertEqual(self.due(), 0)
            self.assertEqual(self.sent_since(mark), [])
            self.seed(bills + ['HB13'])  # a new bill gets the new list
            self.put('HB1', 'H', md_h('HB1'))
            self.runs(1)
        self.assertEqual({b for b, _ in self.sent_since(mark)}, {'HB13'})

    def test_an_unusable_headline_answer_is_not_asked_again_for_a_new_area(self):
        self.overrides[SECOND] = lambda bill, text: body({'headline': 'Only this.'})
        self.seed(['HB1', 'HB2'])
        self.runs(2)
        mark = len(self.sdk.requests)
        with new_area():
            self.runs(2)
        self.assertEqual(self.sent_since(mark), [])

    def test_a_change_to_every_part_of_the_request_sends_nothing(self):
        self.first_uncertainties = [{'question': 'Does the sunset apply?', 'affected_claims': ['summary'],
                                     'span_ids': ['P004S001'], 'needed_source': None}]
        self.overrides['targeted_bill_review_v1'] = lambda bill, text: body(
            {'status': 'unresolved', 'answer': 'Not clear.', 'evidence_ids': ['E0001'], 'corrections': []})
        self.seed(['HB1', 'HB2'])
        self.runs(3)
        mark = len(self.sdk.requests)

        def changed(document, registry, attempt=0):
            request = BUILD(document, registry, attempt)
            request['input'][0]['content'][0]['text'] += '\nREVISED PROMPT'
            request['max_output_tokens'] = 24000 * (1 + attempt)
            request['text']['format']['schema']['properties']['summary']['properties']['tone'] = {'type': 'string'}
            request['text']['format']['schema']['properties']['summary']['required'].append('tone')
            return request
        with patch.object(classification, 'build_request', side_effect=changed), new_area(), \
                patch.object(extraction_extract_bill, 'load_registry', return_value=[{'id': 'x', 'name': 'New body'}]), \
                patch.object(classification, 'VALIDATOR_REVISION', classification.VALIDATOR_REVISION + 1):
            self.runs(review_queue.QUIET_ROTATION + 1)
        self.assertEqual(self.sent_since(mark), [])
        review = self.review('HB1')
        self.assertEqual(review['validation']['validator_revision'], classification.VALIDATOR_REVISION + 1)
        self.assertEqual(review['validation']['errors'], [])

    def test_a_missing_saved_request_or_answer_keeps_the_review_and_never_pays(self):
        self.seed(['HB1', 'HB2'])
        self.runs(2)
        keys = {b: self.review(b)['first_pass_request_key'] for b in self.ids}
        (self.cache / 'requests' / (keys['HB1'] + '.json')).unlink()
        (self.cache / 'responses' / (keys['HB2'] + '.json')).unlink()
        before = {b: self.review(b)['result'] for b in self.ids}
        mark = len(self.sdk.requests)
        out = '\n'.join(self.runs(review_queue.QUIET_ROTATION))
        for bill in self.ids:
            self.assertIn(bill + ' keeps its review; its saved request or answer is missing', out)
            self.assertEqual(self.review(bill)['result'], before[bill])
        self.assertEqual(self.sent_since(mark), [])
        self.assertEqual(self.due(), 0)

    def test_a_parser_change_is_not_a_new_text(self):
        self.seed(['HB1'])
        self.runs(2)
        real = extraction_extract_bill.document_from_markdown

        def parsed(*args):
            document = real(*args)
            document['text_hash'] = 'another-parse'
            return document
        mark = len(self.sdk.requests)
        with patch.object(extraction_extract_bill, 'document_from_markdown', side_effect=parsed):
            self.runs(review_queue.QUIET_ROTATION)
        self.assertEqual(self.sent_since(mark), [])

    def test_a_stricter_check_is_reported_and_not_paid_for(self):
        self.seed(['HB1'])
        self.runs(2)
        real, mark = classification.validate_result, len(self.sdk.requests)

        def strict(*args, **kwargs):
            out = real(*args, **kwargs)
            for citation in out['verified_citations']:
                citation['status'] = 'not_found'
            return {**out, 'validator_revision': classification.VALIDATOR_REVISION}
        with patch.object(classification, 'validate_result', side_effect=strict), \
                patch.object(classification, 'VALIDATOR_REVISION', classification.VALIDATOR_REVISION + 1):
            out = '\n'.join(self.runs(4))
        self.assertIn('its summary no longer passes the current checks', out)
        self.assertEqual(self.sent_since(mark), [])

    def test_a_failed_redo_does_not_loop_while_a_finished_review_stands(self):
        # As on the server on 25 Dec 2026: an old review stands, and the redo for a newer request was cut off.
        self.seed(['HB1'])
        self.runs(1)
        queue = self.queue()
        queue['retry'] = ['HB1']
        queue['first_pass_retry'] = {'HB1': {'text_hash': self.review()['document']['text_hash'], 'tried': 1,
                                             'reason': 'incomplete'}}
        (self.cache / 'queue.json').write_text(json.dumps(queue), 'utf-8')
        mark = len(self.sdk.requests)
        self.runs(3)
        self.assertNotIn(CLASSIFY, [name for _b, name in self.sent_since(mark)])
        self.assertEqual(self.queue()['retry'], [])
        self.assertEqual(self.due(), 0)

    def test_an_identical_companions_review_is_kept(self):
        rest = ' '.join('This filler sentence number %d keeps the body long enough.' % n for n in range(8))
        self.ids = ['HB1', 'SB2']
        pair = lambda a, b: {'id': a, 'companions': [{'id': b, 'relation': 'Identical'}]}
        self.snap.write_text(json.dumps({'bills': [pair('HB1', 'SB2'), pair('SB2', 'HB1')]}), 'utf-8')
        for bill, number in (('HB1', 'H.B. No. 1'), ('SB2', 'S.B. No. 2')):
            self.put(bill, 'I', f'# MARKER-{bill} VERSION-I\n\n{number} An Act relating to widgets.\n\n{QUOTE_I}\n\n{rest}\n')
        self.runs(1)
        with new_area():
            self.runs(review_queue.QUIET_ROTATION)
        self.assertEqual([b for b, name in self.sdk.requests if name == CLASSIFY], ['HB1'])
        self.assertEqual(self.review('SB2')['reused_from'], 'HB1')
        self.assertEqual(self.review('SB2')['result']['bill_id'], 'SB2')

    def test_a_cut_off_version_update_is_retried_with_more_room(self):
        self.seed(['HB1'])
        self.runs(1)
        self.put('HB1', 'H', md_h('HB1'))
        caps = []
        real = self.sdk.create

        def create(**kw):
            caps.append((kw['text']['format']['name'], kw['max_output_tokens']))
            return real(**kw)
        done = {**classification_result('HB1', QUOTE_H), 'changes': GOOD_CHANGES}
        self.overrides[UPDATE] = lambda bill, text: body(done) if 'RETRY 1' in text else cut(bill, text)
        with patch.object(self.sdk, 'create', side_effect=create):
            self.runs(4)
        self.assertEqual([cap for name, cap in caps if name == UPDATE], [32000, 44000])
        review = self.review()
        self.assertEqual((review['document']['version'], review['first_pass_attempt']), ('H', 1))
        self.assertEqual([c['verified'] for c in review['changes']], [True] * 3)

    def test_refresh_reviews_only_the_chosen_bill_with_todays_request(self):
        self.seed(['HB1', 'HB2', 'HB3'])
        self.runs(2)
        mark = len(self.sdk.requests)
        with new_area():
            self.runs(1, '--bill-id', 'HB2', '--refresh')
            self.runs(3)
        self.assertEqual(self.sent_since(mark), [('HB2', CLASSIFY)])
        saved = json.loads((self.cache / 'requests' / (self.review('HB2')['first_pass_request_key'] + '.json'))
                           .read_text('utf-8'))
        self.assertIn('Made-up area', json.dumps(saved))


if __name__ == '__main__':
    unittest.main()
