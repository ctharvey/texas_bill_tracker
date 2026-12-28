"""Agency list editions (#25): a reviewed text keeps the agency list it was reviewed with, so adding an agency never
makes every bill due for a paid re-review; new bills, new texts and bills chosen with --refresh-agencies get the
latest list. Real main / FlexBoundary / ledger; only the OpenAI SDK is faked. No network, no paid calls."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review_stages_pipeline import CLASSIFY, StagesCase, extraction_extract_bill, md_h  # noqa: E402
from atlas.review import queue as review_queue  # noqa: E402

BILLS = ['HB1', 'HB2', 'HB3']
FIRST = [{'id': 'all-state-agencies', 'name': 'All state agencies'}, {'id': 'tea', 'name': 'Texas Education Agency'}]
ADDED = [{'id': 'uil', 'name': 'University Interscholastic League'}]


def registry(path=None, edition=None):
    return [dict(a) for a in FIRST + (ADDED if edition is None or edition >= 2 else [])]


class AgencyEditionTests(unittest.TestCase):
    def test_a_stored_review_of_the_same_text_keeps_its_edition(self):
        document = {'text_hash': 'same'}
        stored = {'document': {'text_hash': 'same'}}
        with patch.object(extraction_extract_bill, 'latest_agency_edition', return_value=3):
            self.assertEqual(review_queue.agency_edition(document, stored), 1)  # made before editions
            self.assertEqual(review_queue.agency_edition(document, {**stored, 'agency_edition': 2}), 2)
            self.assertEqual(review_queue.agency_edition(document, {**stored, 'agency_edition': 'x'}), 1)
            self.assertEqual(review_queue.agency_edition(document, stored, refresh=True), 3)
            self.assertEqual(review_queue.agency_edition({'text_hash': 'new'}, stored), 3)
            self.assertEqual(review_queue.agency_edition(document, None), 3)


class EditionPipeline(StagesCase):
    def setUp(self):
        super().setUp()
        p = patch.object(extraction_extract_bill, 'load_registry', side_effect=registry)
        p.start(); self.addCleanup(p.stop)
        self.sent_text = {}
        real = self.respond
        self.respond = lambda bill, name, text: (self.sent_text.__setitem__(bill, text), real(bill, name, text))[1]
        self.seed(BILLS)
        # The reviews already on the server were made before the agencies were added, and record no edition.
        with patch.object(extraction_extract_bill, 'latest_agency_edition', return_value=1):
            self.run_main()
        for bill in BILLS:
            review = self.review(bill)
            review.pop('agency_edition', None)
            (self.cache / 'reviews' / (bill + '.json')).write_text(json.dumps(review), 'utf-8')
        self.assertNotIn('Interscholastic', self.sent_text['HB1'])

    def test_adding_an_agency_sends_nothing_for_bills_already_reviewed(self):
        mark = len(self.sdk.requests)
        for _ in range(review_queue.QUIET_ROTATION):
            out = self.run_main()
            self.assertIn('Full review: %d reviewed bills unchanged' % len(BILLS), out)
        self.assertEqual(self.sent_since(mark), [])

    def test_a_chosen_bill_is_reviewed_with_the_latest_list_and_then_stays_quiet(self):
        mark = len(self.sdk.requests)
        self.run_main('--bill-id', 'HB2', '--refresh-agencies')
        self.assertEqual(self.sent_since(mark), [('HB2', CLASSIFY)])
        self.assertIn('Interscholastic', self.sent_text['HB2'])
        self.assertEqual(self.review('HB2')['agency_edition'], 2)
        mark = len(self.sdk.requests)
        for _ in range(review_queue.QUIET_ROTATION):
            self.run_main()
        self.run_main('--bill-id', 'HB2')  # a plain revisit rebuilds the answered request
        self.assertEqual(self.sent_since(mark), [])

    def test_new_bills_and_new_versions_get_the_latest_list(self):
        self.seed(BILLS + ['HB4'])
        self.put('HB1', 'H', md_h('HB1'))
        mark = len(self.sdk.requests)
        self.run_main()
        self.assertEqual(sorted(b for b, _name in self.sent_since(mark)), ['HB1', 'HB4'])
        self.assertIn('Interscholastic', self.sent_text['HB4'])
        self.assertIn('Interscholastic', self.sent_text['HB1'])
        self.assertEqual(self.review('HB4')['agency_edition'], 2)
        self.assertEqual(self.review('HB1')['agency_edition'], 2)

    def test_refresh_needs_the_bills_to_rerun(self):
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            self.run_main('--refresh-agencies')


if __name__ == '__main__':
    unittest.main()
