"""The Python readers of src/taxonomy_lists.js: the same agency register and policy areas the browser imports."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from atlas.extraction import classify_bill  # noqa: E402
from atlas.extraction import extract_bill  # noqa: E402


def lists_file(directory: str, body: str) -> Path:
    path = Path(directory) / "taxonomy_lists.js"
    path.write_bytes(body.encode("utf-8"))  # exactly these line endings (write_text would translate on Windows)
    return path


class TaxonomyListsTests(unittest.TestCase):
    def test_the_real_file_reads(self):
        registry = extract_bill.load_registry()
        self.assertEqual(registry[0]["id"], "all-state-agencies")
        self.assertIn("Data centers", classify_bill.load_policy_tags())

    def test_an_edition_holds_only_the_agencies_added_by_then(self):
        # #25: edition 1 is the list every review before the additions was made with; the latest adds the rest.
        first = [a["id"] for a in extract_bill.load_registry(edition=1)]
        latest = [a["id"] for a in extract_bill.load_registry()]
        self.assertEqual(extract_bill.latest_agency_edition(), 2)
        self.assertEqual(latest[:len(first)], first)
        self.assertIn("uil", latest)
        self.assertNotIn("uil", first)
        self.assertEqual(extract_bill.load_registry(edition=2), extract_bill.load_registry())
        self.assertEqual(extract_bill.load_publish_registry(), extract_bill.load_registry())

    def test_agencies_the_site_leaves_out_stay_in_every_request(self):
        # #33: taking the two chambers out of the list sent to Luna would change every request key and re-review every bill.
        unlisted = extract_bill.load_taxonomy_lists()["agencies_unlisted"]
        self.assertEqual(unlisted, ["senate", "house"])
        for edition in (1, None):
            self.assertLessEqual(set(unlisted), {a["id"] for a in extract_bill.load_registry(edition=edition)})

    def test_bad_added_agencies_are_refused(self):
        bodies = ['"agencies_added":[["tea","Again",2]]',  # already listed
                  '"agencies_added":[["uil","UIL"]]',  # no edition
                  '"agencies_added":[["uil","UIL",1]]']  # edition 1 is `agencies`
        with tempfile.TemporaryDirectory() as directory:
            for added in bodies:
                with self.subTest(added=added):
                    body = ('export default {"agencies":[["all-state-agencies","All"],["tea","TEA"]],'
                            + added + ',"policy_areas":[]};\n')
                    with self.assertRaises(ValueError):
                        extract_bill.load_registry(lists_file(directory, body))

    def test_crlf_checkouts_read_the_same(self):
        text = extract_bill.TAXONOMY_LISTS.read_text("utf-8").replace("\r\n", "\n")
        with tempfile.TemporaryDirectory() as directory:
            path = lists_file(directory, text.replace("\n", "\r\n"))
            self.assertEqual(extract_bill.load_registry(path), extract_bill.load_registry())

    def test_javascript_syntax_is_refused(self):
        bodies = [
            "export const AGENCIES = [['ag', 'Agriculture']];\n",  # not the export default form
            "export default {agencies: [], policy_areas: []};\n",  # unquoted keys
            'export default {"agencies": [["all-state-agencies", "All"],], "policy_areas": []};\n',  # trailing comma
            'export default {"agencies": []};\n',  # missing list
        ]
        with tempfile.TemporaryDirectory() as directory:
            for body in bodies:
                with self.subTest(body=body):
                    with self.assertRaises(ValueError):
                        extract_bill.load_taxonomy_lists(lists_file(directory, body))

    def test_a_duplicate_agency_id_is_refused(self):
        body = ('export default {"agencies": [["all-state-agencies", "All"], ["ag", "Agriculture"], ["ag", "Again"]],'
                ' "policy_areas": []};\n')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                extract_bill.load_registry(lists_file(directory, body))

    def test_a_policy_area_without_a_pattern_is_refused(self):
        body = 'export default {"agencies": [], "policy_areas": [{"name": "Education"}]};\n'
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                classify_bill.load_policy_tags(lists_file(directory, body))


if __name__ == "__main__":
    unittest.main()
