"""The safety stop (#17): even when the rules for what is due are broken, no finished review is paid for again. Each
test breaks one rule on purpose. Real main / FlexBoundary / ledger; only the OpenAI SDK is faked."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review_stages_pipeline import CLASSIFY, QUOTE_I, UPDATE, body, classification_result, md_h  # noqa: E402
from test_standing_reviews import SECOND, StandingCase, new_area  # noqa: E402
from atlas.review import queue as review_queue  # noqa: E402
from atlas.review import questions as review_questions  # noqa: E402
from atlas.review import related_entities, topic_suggestions  # noqa: E402
from atlas.review import worker as review_worker  # noqa: E402

BILLS = ['HB%d' % n for n in range(1, 9)]
ENTITIES = 'texas_bill_related_entities_v1'
QUESTION = 'targeted_bill_review_v1'


class SafetyStopTests(StandingCase):
    def setUp(self):
        super().setUp()
        self.overrides[ENTITIES] = lambda bill, text: body({'entities': []})
        self.overrides[QUESTION] = lambda bill, text: body(
            {'status': 'unresolved', 'answer': 'Not clear.', 'evidence_ids': ['E0001'], 'corrections': []})
        self.seed(BILLS)
        self.runs(2, '--related-entities')
        self.before = {b: self.review(b) for b in self.ids}
        self.mark = len(self.sdk.requests)

    def status(self):
        return json.loads((self.live / 'luna' / 'status.json').read_text('utf-8'))

    def broken(self, *patches, extra=()):
        """Runs with the given rules broken, and checks that nothing was sent, lost or left unreported."""
        self.expect_safety_stop = True
        for p in patches:
            p.start(); self.addCleanup(p.stop)
        rows = len(self.ledger_states())
        out = self.runs(1, '--related-entities', *extra)[0]
        self.assertEqual(self.sent_since(self.mark), [])
        self.assertEqual(len(self.ledger_states()), rows)
        self.assertIn('held paid calls for %d finished reviews' % len(BILLS), out)
        self.assertEqual(self.status()['held_redos'], len(BILLS))
        for bill in BILLS:
            self.assertEqual(self.review(bill)['result'], self.before[bill]['result'])

    def test_every_review_wrongly_due_in_the_first_pass(self):
        never = lambda *a, **k: False
        self.broken(patch.object(review_queue, 'keeps_review', never), patch.object(review_worker, 'keeps_review', never),
                    new_area(), extra=('--workers', '4'))

    def test_version_updates_wrongly_due(self):
        self.expect_safety_stop = False
        for bill in BILLS:
            self.put(bill, 'H', md_h(bill))
        self.runs(3, '--related-entities')
        self.before = {b: self.review(b) for b in BILLS}
        self.assertIn(UPDATE, {name for _b, name in self.sent_since(self.mark)})
        self.mark = len(self.sdk.requests)
        never = lambda *a, **k: False
        self.broken(patch.object(review_queue, 'keeps_review', never), patch.object(review_worker, 'keeps_review', never),
                    new_area())

    def test_every_headline_wrongly_due(self):
        self.broken(patch.object(topic_suggestions, 'due', lambda *a, **k: True), new_area())

    def test_every_entity_scan_wrongly_due(self):
        real = related_entities.build_request

        def changed(bill_id, document):
            request = real(bill_id, document)
            request['input'][0]['content'][0]['text'] += '\nNEW PROMPT'
            return request
        self.broken(patch.object(related_entities, 'due', lambda *a, **k: True),
                    patch.object(related_entities, 'build_request', changed))

    def test_new_questions_wrongly_asked_of_finished_reviews(self):
        def asks(result, document, validation=None):
            return [{'id': 'q1', 'question': 'New?', 'affected_claims': ['summary'], 'span_ids': ['P002S001'],
                     'needed_source': None}]
        real = review_worker.run_document

        def forgets(*args, replay_of=None, **kwargs):
            return real(*args, replay_of={**replay_of, 'questions': None} if replay_of else None, **kwargs)
        self.broken(patch.object(review_worker, 'run_document', forgets),
                    patch.object(review_questions, 'questions_for', asks),
                    patch.object(review_worker, 'quiet_bills', lambda *a, **k: set()))

    def test_new_text_goes_on_while_repeats_are_held(self):
        self.expect_safety_stop = True
        never = lambda *a, **k: False
        self.put('HB1', 'H', md_h('HB1'))
        self.seed(BILLS + ['HB9'])
        self.put('HB1', 'H', md_h('HB1'))
        with patch.object(review_queue, 'keeps_review', never), patch.object(review_worker, 'keeps_review', never), new_area():
            self.runs(1)
        self.assertEqual({b for b, _n in self.sent_since(self.mark)}, {'HB1', 'HB9'})
        self.assertEqual(self.review('HB1')['document']['version'], 'H')

    def test_an_approved_batch_and_a_refresh_are_not_held(self):
        with new_area():
            self.runs(1, '--bill-id', 'HB2', '--refresh')
            self.batch_dir.mkdir()
            (self.batch_dir / 'b.json').write_text(json.dumps({
                'name': 'b', 'reason': 'Why.', 'limit_usd': 3, 'groups': [{'rule': 'How.', 'bills': ['HB3']}]}), 'utf-8')
            self.runs(2)
        self.assertEqual([b for b, name in self.sent_since(self.mark) if name == CLASSIFY], ['HB2', 'HB3'])
        self.assertNotIn('held_redos', self.status())

    def test_a_retry_for_an_unverified_summary_is_not_held(self):
        self.seed(BILLS + ['HB9'])
        self.overrides[CLASSIFY] = lambda bill, text: body(classification_result(
            bill, QUOTE_I if 'RETRY 2' in text else 'Not in the bill.'))
        self.runs(4)
        self.assertEqual([b for b, name in self.sent_since(self.mark) if name == CLASSIFY], ['HB9'] * 3)


if __name__ == '__main__':
    unittest.main()
