import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from atlas.extraction import classify_bill as classification
from atlas.extraction import extract_bill as detailed
from atlas.llm.extraction_cache import ResponseCache


def result():
    evidence = [{"span_id": "P001S001", "quote": "publish maps"}]
    return {"bill_id": "HB1", "summary": {"text": "Requires publication of maps.", "evidence": evidence},
            "policy_tags": [{"tag": "Government operations", "explanation": "Publication duty.",
                             "evidence": evidence}], "agencies": [],
            "all_state_agencies_scope": {"applies": False, "basis": "not_applicable",
                                         "explanation": "No agency-wide scope.", "evidence": []},
            "locations": [], "affected_groups": [], "major_effects": [], "uncertainties": []}


class RequestTests(unittest.TestCase):
    def test_statutory_context_requires_an_explicit_matching_amendment(self):
        for source, expected in (
            ("Subchapter K, Chapter 16, Water Code, is amended by adding sections.", 2),
            ("Section 16.411(a), Water Code, is amended to read as follows.", 2),
            ("See Chapter 16, Water Code, for definitions.", 0),
            ("Chapter 17, Water Code, is amended.", 0),
            ("Chapter 16, Education Code, is amended.", 0),
            ("Chapter 16, Water Code, is repealed.", 0),
        ):
            with self.subTest(source=source):
                doc = detailed.document_from_pages("HB1", "90R", "introduced", [source])
                self.assertEqual(len(classification.load_statutory_context(doc)), expected)

    def test_bill_definition_takes_precedence(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", [
            'Chapter 16, Water Code, is amended. "Board" means a newly created local board.'])
        context = classification.load_statutory_context(doc)
        self.assertEqual([entry["term"] for entry in context], ["Commission"])

    def test_definitions_are_citable_bill_context_and_affect_response_cache(self):
        registry = detailed.load_registry()
        doc = detailed.document_from_pages("HB1", "90R", "introduced", [
            "Chapter 16, Water Code, is amended. The board shall publish maps."])
        context = classification.load_statutory_context(doc)
        first = classification.build_request(doc, registry)
        self.assertIn("D_WA16_BOARD", first["input"][1]["content"][0]["text"])
        self.assertIn("Texas Water Development Board", first["input"][1]["content"][0]["text"])
        changed = copy.deepcopy(context); changed[0]["quote"] += " Changed definition."
        with patch.object(classification, "load_statutory_context", return_value=changed):
            other = classification.build_request(doc, registry)
        self.assertNotEqual(ResponseCache.key(first), ResponseCache.key(other))
        changed = copy.deepcopy(context); changed[0]["verified_on"] = "2026-11-10"
        with patch.object(classification, "load_statutory_context", return_value=changed):
            refreshed = classification.build_request(doc, registry)
        self.assertEqual(ResponseCache.key(first), ResponseCache.key(refreshed))
        no_scope = detailed.document_from_pages("HB2", "90R", "introduced", ["No code amendment."])
        self.assertEqual(first["input"][0], classification.build_request(no_scope, registry)["input"][0])

    def test_exact_quote_relocates_without_changing_text(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", ["First page.", "The board shall act."])
        citation = classification.resolve_quote("board shall act", "P001S001", doc)
        self.assertEqual(citation["status"], "resolved")
        self.assertTrue(citation["location_changed"])
        part = citation["parts"][0]
        self.assertEqual(part["page"], 2)
        self.assertEqual(part["span_ids"], ["P002S001"])
        self.assertEqual(doc["pages"][1][part["start"]:part["end"]], citation["quote"])

    def test_quote_crosses_artificial_span_boundary(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", [
            "Intro " * 95 + "The operator shall publish maps and report water use to the commission annually."])
        first, second = list(doc["spans"].values())[:2]
        quote = doc["pages"][0][first["end"] - 20:second["start"] + 20]
        citation = classification.resolve_quote(quote, "P001S002", doc)
        self.assertEqual(citation["status"], "resolved")
        self.assertEqual(citation["parts"][0]["span_ids"], ["P001S001", "P001S002"])
        self.assertEqual(citation["quote"], quote)

    def test_quote_crosses_pages_with_individual_offsets(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", ["The board shall", "publish maps."])
        citation = classification.resolve_quote("shall publish maps", "P001S001", doc)
        self.assertEqual(citation["status"], "resolved")
        self.assertEqual(len(citation["parts"]), 2)
        self.assertEqual([p["quote"] for p in citation["parts"]], ["shall", "publish maps"])
        for part in citation["parts"]:
            self.assertEqual(doc["pages"][part["page"] - 1][part["start"]:part["end"]], part["quote"])

    def test_repeated_quote_needs_unique_source_context(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", ["shall act; shall act", "shall act"])
        ambiguous = classification.resolve_quote("shall act", "P001S001", doc)
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual(ambiguous["candidate_count"], 3)
        resolved = classification.resolve_quote("shall act", "P002S001", doc)
        self.assertEqual(resolved["method"], "hinted_source_context")
        self.assertEqual(resolved["parts"][0]["page"], 2)
        self.assertEqual(classification.resolve_quote("shall act", "P999S999", doc)["status"], "ambiguous")

    def test_fuzzy_and_missing_quotes_are_not_accepted(self):
        doc = detailed.document_from_pages("HB1", "90R", "introduced", ["The board shall publish maps."])
        for quote in ("The board must publish maps.", "board shall  publish maps", "not in source", "", " "):
            with self.subTest(quote=quote):
                self.assertEqual(classification.resolve_quote(quote, "P001S001", doc)["status"], "not_found")

    def test_luna_uses_full_source_shared_prefix_and_distinct_cache_key(self):
        registry = detailed.load_registry()
        a = detailed.document_from_pages("HB1", "90R", "introduced", ["First page", "Final page"])
        b = detailed.document_from_pages("HB2", "90R", "introduced", ["Another bill"])
        first, second = [classification.build_request(d, registry) for d in (a, b)]
        self.assertEqual(first["model"], "gpt-6-luna")
        self.assertEqual(first["service_tier"], "flex")
        self.assertEqual(first["input"][0], second["input"][0])
        self.assertIn("Final page", first["input"][1]["content"][0]["text"])
        self.assertIn("Data centers", classification.load_policy_tags())
        self.assertNotEqual(ResponseCache.key(first), ResponseCache.key(detailed.build_request(a, registry)))
        changed = classification.build_request({**a, "authors": ["Changed"], "status": "Filed"}, registry)
        self.assertEqual(ResponseCache.key(first), ResponseCache.key(changed))
        self.assertNotIn("obligations", first["text"]["format"]["schema"]["properties"])

    def test_policy_reader_fails_when_declaration_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "taxonomy.js"
            path.write_text("export const POLICY_AREAS = [\n{label:'New syntax'}\n];", encoding="utf-8")
            with self.assertRaises(ValueError): classification.load_policy_tags(path)


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Optional schema dependency")
class ClassificationTests(unittest.TestCase):
    def setUp(self):
        self.doc = detailed.document_from_pages("HB1", "90R", "introduced", ["The commission shall publish maps."])
        self.registry = detailed.load_registry()
        self.schema = classification.build_request(self.doc, self.registry)["text"]["format"]["schema"]

    def validate(self, value):
        return classification.validate_result(value, self.doc, self.registry, self.schema, "f" * 64)

    def test_statutory_identity_has_separate_provenance_and_requires_bill_impact(self):
        self.doc = detailed.document_from_pages("HB1", "90R", "introduced", [
            "Chapter 16, Water Code, is amended. The board shall publish maps."])
        value = result()
        definition = classification.load_statutory_context(self.doc)[0]
        agency = {"registry_id": "twdb", "name": "Texas Water Development Board", "impact": "direct",
                  "explanation": "The defined board must publish maps.", "evidence": [
                      {"span_id": "P001S001", "quote": "The board shall publish maps."},
                      {"span_id": definition["id"], "quote": definition["quote"]}]}
        value["agencies"] = [agency]
        before = copy.deepcopy(value)
        checked = self.validate(value)
        self.assertEqual(checked["errors"], [])
        self.assertEqual(value, before)
        citation = [c for c in checked["verified_citations"] if c["source_type"] == "statutory_definition"][0]
        self.assertEqual(citation["source_url"], definition["source_url"])
        self.assertEqual(citation["section"], "16.001(1)")
        self.assertEqual(checked["evidence_reverse_index"][definition["id"]], ["agencies:0"])
        agency["evidence"].pop(0)
        self.assertTrue(any("requires bill evidence" in error for error in self.validate(value)["errors"]))
        agency["evidence"] = [{"span_id": "P001S001", "quote": "The board shall publish maps."}]
        self.assertTrue(any("requires statutory definition" in error for error in self.validate(value)["errors"]))

    def test_unknown_inapplicable_and_invented_statutory_citations_are_rejected(self):
        value = result()
        evidence = value["summary"]["evidence"][0]
        evidence.update(span_id="D_WA16_BOARD", quote='"Board" means the Texas Water Development Board.')
        self.assertTrue(self.validate(value)["errors"])  # No matching code amendment in this document.
        self.doc = detailed.document_from_pages("HB1", "90R", "introduced", [
            "Chapter 16, Water Code, is amended. The commission shall publish maps."])
        self.assertEqual(self.validate(value)["errors"], [])
        evidence["quote"] = "Invented agency definition"
        self.assertTrue(self.validate(value)["errors"])
        evidence.update(span_id="D_UNKNOWN", quote="publish maps")
        self.assertTrue(self.validate(value)["errors"])  # Cannot fall back to matching bill text.

    def test_excerpts_and_canonical_tags_are_verified(self):
        import jsonschema
        self.assertEqual(self.validate(result())["errors"], [])
        value = result(); value["summary"]["evidence"][0]["quote"] = "invented sentence"
        self.assertTrue(self.validate(value)["errors"])
        value = result(); value["policy_tags"][0]["tag"] = "Invented policy"
        with self.assertRaises(jsonschema.ValidationError): self.validate(value)

    def test_verified_locations_do_not_mutate_model_output(self):
        value = result()
        value["summary"]["evidence"][0]["span_id"] = "P999S999"
        before = copy.deepcopy(value)
        checked = self.validate(value)
        self.assertEqual(value, before)
        self.assertEqual(checked["errors"], [])
        self.assertEqual(checked["verified_citations"][0]["parts"][0]["span_ids"], ["P001S001"])
        self.assertEqual(checked["evidence_reverse_index"]["P001S001"], ["policy_tags:0", "summary"])
        self.assertEqual(checked["citation_counts"]["relocated"], 2)

    def test_scope_is_separate_and_inferences_stay_visible(self):
        value = result()
        value["agencies"] = [{"registry_id": "all-state-agencies", "name": "All state agencies",
                              "impact": "direct", "explanation": "General scope",
                              "evidence": value["summary"]["evidence"]}]
        self.assertTrue(self.validate(value)["errors"])
        value["agencies"][0].update(registry_id=None, name="Board", impact="inferred")
        checked = self.validate(value)
        self.assertEqual(checked["errors"], [])
        self.assertIn("Unresolved agency identity: Board", checked["review_reasons"])
        self.assertIn("Inferred agency impact: Board", checked["review_reasons"])
        value["all_state_agencies_scope"]["applies"] = True
        self.assertTrue(self.validate(value)["errors"])

    def test_distinct_effects_can_share_a_category(self):
        value = result()
        value["major_effects"] = [
            {"effect": "other", "label": label, "explanation": "Distinct organizing effect.",
             "evidence": value["summary"]["evidence"]} for label in ("Disclosure", "Participation")]
        self.assertEqual(self.validate(value)["errors"], [])
        value["major_effects"][1]["label"] = "Disclosure"
        self.assertTrue(self.validate(value)["errors"])

    def test_replay_cost_and_default_preparation(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            prepared = classification.classify(self.doc, self.registry, cache,
                                               sender=lambda _: self.fail("No authorization"))
            self.assertEqual(prepared["action"], "not_submitted")
            raw = {"model": classification.MODEL, "service_tier": "flex", "status": "completed",
                   "output": [{"type": "message", "content": [{"type": "output_text",
                                                               "text": json.dumps(result())}]}],
                   "usage": {"input_tokens": 1000, "output_tokens": 100, "input_tokens_details": {
                       "cached_tokens": 200, "cache_write_tokens": 300,
                       "cache_write_tokens_details": {"ttl_30m_tokens": 100, "ttl_12h_tokens": 200}}}}
            from atlas.llm import flex_boundary  # paid calls go through the run's FlexBoundary (phase 5)
            boundary = flex_boundary.FlexBoundary(cache, None, None)
            first = classification.classify(self.doc, self.registry, cache, execute=True, sender=lambda _: raw,
                                            cache=boundary)
            self.assertEqual(first["errors"], [])
            expected = (500 * .05 + 200 * .005 + 100 * .0625 + 200 * .125 + 100 * .25) / 1e6
            self.assertAlmostEqual(first["new_api_cost_estimate"][0], expected)
            with patch.object(flex_boundary, "_default_openai", side_effect=AssertionError("No provider call")):
                replay = classification.classify(self.doc, self.registry, cache, execute=True, cache=boundary)
            self.assertTrue(replay["cache_hit"])
            self.assertEqual(replay["new_api_cost_estimate"], [0, 0])
            self.assertFalse(replay["publishable"])


if __name__ == "__main__":
    unittest.main()
