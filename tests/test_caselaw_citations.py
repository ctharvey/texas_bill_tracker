"""Caselaw matcher: citation forms, D8 eligibility, and section identity (Phase 0 sample cases)."""
import datetime as dt
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from atlas.caselaw import parse as caselaw_parse  # noqa: E402
from atlas.caselaw import recodified as caselaw_recodified  # noqa: E402


def hits(text):
    return caselaw_parse.extract_citations(text)


def eligible(text, decided, keys, precision="day"):
    resolver = caselaw_recodified.IdentityResolver(set(keys))
    out = []
    for h in hits(text):
        r = resolver.resolve(h, decided, precision)
        if r.key:
            out.append(r.key)
    return out


D = dt.date
SNAP = {"PE 12.42", "PE 19.02", "PE 46.05", "PE 46.06", "CR 38.22", "CR 37.071", "CR 42.04a",
        "CN 1.10", "CN 1.27", "GV 508.150", "AG 165.022", "CP 27.001", "CP 27.011"}


class ParseFormTests(unittest.TestCase):
    def test_modern_vtca_penal(self):
        hs = hits("See V.T.C.A. Penal Code, § 12.42(a).")
        self.assertEqual([(h.key, h.form) for h in hs], [("PE 12.42", "explicit")])

    def test_cr_abbrev_and_long_form(self):
        self.assertEqual(hits("Art. 38.22, V.A.C.C.P.")[0].key, "CR 38.22")
        hs = hits("Texas Code of Criminal Procedure Article 37.071, sections 2(b) and 2(e)")
        self.assertEqual(hs[0].key, "CR 37.071")
        self.assertEqual(hs[0].form, "explicit")

    def test_list_splits_and_strips_subsections(self):
        hs = hits("pursuant to V.T.C.A. Penal Code, §§ 15.01(a), 31.03(b)(1), and 31.03(e)(4)(B)")
        self.assertEqual([h.key for h in hs], ["PE 15.01", "PE 31.03"])

    def test_shortform_after_full_cite(self):
        hs = hits("V.T.C.A. Penal Code, § 19.02(a)(2) applies. See § 19.02(a)(2), supra.")
        self.assertEqual([h.form for h in hs], ["explicit", "shortform"])
        self.assertEqual(eligible("V.T.C.A. Penal Code, § 19.02(a)(2) applies. See § 19.02(a)(2), supra.",
                                  D(1984, 2, 8), SNAP), ["PE 19.02"])

    def test_unqualified_vs_qualified(self):
        plain = "mandatory under Penal Code Sec. 12.42 if they found two priors"
        self.assertEqual(hits(plain)[0].form, "unqualified")
        self.assertEqual(eligible(plain, D(1979, 2, 21), SNAP), [])
        qualified = "mandatory under the Texas Penal Code, Section 12.42, if they found two priors"
        self.assertEqual(hits(qualified)[0].form, "explicit")
        self.assertEqual(eligible(qualified, D(1979, 2, 21), SNAP), ["PE 12.42"])

    def test_range_neither_end(self):
        text = "Tex. Civ. Prac. & Rem. Code §§ 27.001-.011 applies"
        hs = hits(text)
        self.assertEqual([(h.form, h.range_ends) for h in hs], [("range", ("27.001", "27.011"))])
        self.assertEqual(eligible(text, D(2017, 6, 30), SNAP), [])

    def test_chapter_only_excluded(self):
        text = "Section 1.03(b), V.A.P.C., Penal Code, applies to Chapter 46, Penal Code, offenses"
        got = eligible(text, D(1979, 4, 11), SNAP | {"PE 1.03"})
        self.assertEqual(got, ["PE 1.03"])
        self.assertTrue(any(h.form == "chapter" for h in hits(text)))

    def test_constitution_forms(self):
        self.assertEqual(hits("Art. I, § 10 of the Texas Constitution")[0].key, "CN 1.10")
        self.assertEqual(hits("Texas Constitution article 1, section 10")[0].key, "CN 1.10")
        self.assertEqual(hits("guaranteed by Article I, Sections 10 and 19 of the Texas Constitution")[0].key,
                         "CN 1.10")
        self.assertEqual([h.key for h in hits("Tex. Const. art. XVI, § 11")], ["CN 16.11"])

    def test_constitution_article_only_dropped(self):
        self.assertEqual([h for h in hits("Tex. Const. art. I protects speech") if h.form == "constitution"], [])

    def test_precode_vernon_forms(self):
        for text, decided in [("Article 802b, Vernon's P.C., defines the offense", D(1952, 11, 12)),
                              ("Art. 663, C. C. P. reading: A verbal charge shall be given", D(1942, 5, 27)),
                              ("Article 64 of the Code of Criminal Procedure provides", D(1942, 5, 27))]:
            hs = hits(text)
            self.assertTrue(hs and all(h.form == "precode" for h in hs), text)
            self.assertEqual(eligible(text, decided, SNAP), [])

    def test_other_jurisdiction_excluded(self):
        self.assertEqual(eligible("illegal wiretap under 18 U.S.C. § 2515", D(1989, 10, 4), SNAP), [])
        self.assertEqual(eligible("Cal. Penal Code § 281 (2017)", D(2019, 1, 1), SNAP | {"PE 25.01"}), [])

    def test_ocr_hyphen_number(self):
        text = "charged on the theory of § 19.-02(a)(3) of the Texas Penal Code"
        self.assertEqual(eligible(text, D(1982, 7, 14), SNAP), ["PE 19.02"])

    def test_letter_suffix_cr_preserved_from_snapshot(self):
        text = "Article 42.04a of the Texas Code of Criminal Procedure"
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP), ["CR 42.04a"])

    def test_trailing_reporter_number_not_a_section(self):
        text = "Tex. Penal Code § 12.42, 365 F.3d 123"
        self.assertEqual(eligible(text, D(1986, 1, 1), SNAP), ["PE 12.42"])

    def test_front_matter_not_matched(self):
        text = ("---\ncourt: \"Texas Court of Criminal Appeals\"\n"
                "cites_cases: [\"Tex. Penal Code Ann. § 46.06\"]\n---\n\n"
                "# X v. State\n\nV.T.C.A. Penal Code, § 19.02 applies.")
        self.assertEqual([h.key for h in hits(text)], ["PE 19.02"])

    def test_bounded_long_list(self):
        nums = ", ".join(f"1.{i:03d}" for i in range(200))
        text = f"Tex. Penal Code §§ {nums} end"
        t0 = time.time()
        hs = hits(text)
        self.assertLess(time.time() - t0, 2.0)
        self.assertLessEqual(len([h for h in hs if h.form == "explicit"]), 41)

    def test_constitution_article_conjuncts(self):
        hs = hits("Tex. Const. art. I, \u00a7 15, art. V, \u00a7 10")
        self.assertEqual([h.key for h in hs], ["CN 1.15", "CN 5.10"])
        hs = hits("Tex. Const. art. I, \u00a7 15 and art. V, \u00a7 10")
        self.assertEqual([h.key for h in hs], ["CN 1.15", "CN 5.10"])
        hs = hits("Tex. Const. art. I, \u00a7 15 and Article 5, Section 10")
        self.assertEqual([h.key for h in hs], ["CN 1.15", "CN 5.10"])

    def test_constitution_same_article_sign_conjunct(self):
        hs = hits("Tex. Const. art. I, \u00a7\u00a7 10, \u00a7 19")
        keys = [h.key for h in hs]
        self.assertIn("CN 1.10", keys)
        self.assertIn("CN 1.19", keys)

    def test_cn2_antecedent_fallback(self):
        hs = hits("The Texas Constitution protects jury trial rights. See Art. I, \u00a7 15.")
        self.assertEqual([h.key for h in hs], ["CN 1.15"])

    def test_historical_constitution_guard(self):
        hs = hits("Tex. Const. of 1845, art. VII, \u00a7 27 provided that the legislature shall act.")
        self.assertNotIn("CN 7.27", [h.key for h in hs])
        hs = hits("Section 27, Article VII, of the Constitution of 1845 provided that the legislature shall act.")
        self.assertNotIn("CN 7.27", [h.key for h in hs])

    def test_long_id_reach(self):
        filler_sentence = "The court considered the procedural history and the arguments presented by the parties at length. "
        filler = filler_sentence * 10
        self.assertGreater(len(filler), 600)
        text = ("Tex. Penal Code \u00a7 19.02 applies to the conduct alleged in the indictment. "
                + filler + "Id. \u00a7 12.42.")
        hs = hits(text)
        self.assertEqual([(h.key, h.form) for h in hs],
                         [("PE 19.02", "explicit"), ("PE 12.42", "explicit")])
        self.assertIn("PE 12.42", eligible(text, D(2020, 1, 1), SNAP))

    def test_truncated_range_end_without_dot(self):
        hs = hits("Tex. Bus. Org. Code \u00a7\u00a7 22.001-409")
        self.assertEqual(hs[0].range_ends, ("22.001", "22.409"))


class IdentityTests(unittest.TestCase):
    def test_pe46_old_provision_pre94(self):
        text = "V.T.C.A., Penal Code, § 46.06 (Prohibited Weapons), provides in part:"
        self.assertEqual(eligible(text, D(1987, 6, 1), SNAP), [])

    def test_pe46_post94_old_context(self):
        text = "possession of an illegal firearm, Tex. Penal Code Ann. § 46.06"
        self.assertEqual(eligible(text, D(1995, 3, 9), SNAP), [])

    def test_pe46_current_context(self):
        text = "any offense under Section 46.06(a)(1) (unlawful transfer) of the Texas Penal Code"
        self.assertEqual(eligible(text, D(2018, 1, 1), SNAP), ["PE 46.06"])

    def test_pe46_ambiguous_context(self):
        self.assertEqual(eligible("Tex. Penal Code § 46.06", D(2010, 1, 1), SNAP), [])

    def test_simultaneous_duplicate_unknown(self):
        self.assertEqual(eligible("Tex. Agriculture Code § 165.022", D(2020, 1, 1), SNAP), [])

    def test_recodified_dead_family(self):
        self.assertEqual(eligible("Tex. Code Crim. Proc. art. 42.12, § 5(b)", D(1999, 1, 1),
                                  SNAP | {"CR 42.12"}), [])

    def test_now_mapping_wins(self):
        text = "Former Tex. Code Crim. Proc. Art. 42.18, § 8(d)(2)(B) (now Tex. Gov't Code § 508.150(b))"
        self.assertEqual(eligible(text, D(2001, 6, 6), SNAP), ["GV 508.150"])

    def test_pre_code_date_gate(self):
        self.assertEqual(eligible("Texas Penal Code § 46.06", D(1960, 1, 1), SNAP), [])
        self.assertEqual(eligible("Tex. Penal Code § 12.42", D(1970, 1, 1), SNAP), [])

    def test_imprecise_date_straddling_renumber(self):
        text = "Tex. Penal Code § 46.06 (unlawful transfer of a handgun)"
        self.assertEqual(eligible(text, D(1994, 1, 1), SNAP, precision="year"), [])

    def test_not_in_snapshot(self):
        self.assertEqual(eligible("Tex. Penal Code § 99.99", D(2020, 1, 1), SNAP), [])


class P2RegressionTests(unittest.TestCase):
    """Phase 1 review P2 findings: Id. binding, (now) binding, CN jurisdiction/range, per-copy eval."""

    def test_id_blocked_by_intervening_federal(self):
        text = "Tex. Penal Code § 12.42 applies. We also consider 18 U.S.C. § 924. Id. § 25.01 speaks separately."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}), ["PE 12.42"])

    def test_leading_id_no_inheritance(self):
        text = "Id. § 25.01 applies. Tex. Penal Code § 12.42 follows."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}), ["PE 12.42"])

    def test_valid_texas_id_continuation_preserved(self):
        text = "Tex. Penal Code § 12.42 applies. Id. § 25.01 speaks separately."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}),
                         ["PE 12.42", "PE 25.01"])

    def test_now_mapping_bound_to_source_citation_only(self):
        text = ("Tex. Code Crim. Proc. art. 42.18 (now Tex. Gov't Code § 508.150(b)). "
                "Tex. Penal Code § 12.42 applies.")
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CR 42.18"}),
                         ["GV 508.150", "PE 12.42"])

    def test_us_constitution_controls_over_texas_antecedent(self):
        text = ("The Texas Constitution is at issue. Article I, § 8 of the United States "
                "Constitution gives Congress power.")
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CN 1.8"}), [])
        self.assertEqual([h.key for h in hits("Tex. Const. art. I, § 10 protects speech")], ["CN 1.10"])
        ante = "The Texas Constitution protects jury trial rights. See Art. I, § 15."
        self.assertEqual([h.key for h in hits(ante)], ["CN 1.15"])

    def test_cn_through_range_and_dash_range_neither_end(self):
        for text in ("Tex. Const. art. I, §§ 10 through 19.", "Tex. Const. art. I, §§ 10-19."):
            hs = hits(text)
            self.assertEqual([(h.form, h.range_ends) for h in hs], [("range", ("1.10", "1.19"))], text)
            self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CN 1.19"}), [], text)

    def test_cn_mixed_list_range_standalone_item_eligible(self):
        text = "Tex. Const. art. I, §§ 10, 19 through 25."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CN 1.19", "CN 1.25"}), ["CN 1.10"])
        self.assertEqual([h.key for h in hits("Tex. Const. art. I, §§ 10, 19.")],
                         ["CN 1.10", "CN 1.19"])

    def test_per_copy_extraction_no_boundary_inheritance(self):
        copies = ["The State charged appellant under Tex. Penal Code § 12.42.",
                  "Id. § 25.01 applies."]
        resolver = caselaw_recodified.IdentityResolver(SNAP | {"PE 25.01"})
        keys = {resolver.resolve(h, D(2020, 1, 1)).key
                for h in caselaw_parse.extract_citations_from_copies(copies)}
        self.assertEqual(keys - {None}, {"PE 12.42"})


class V5BindingTests(unittest.TestCase):
    """Authority binding pass: directional Id., per-item spans, CN attachment, former markers."""

    def test_id_does_not_borrow_later_code_same_sentence(self):
        text = "Id. § 25.01 was cited, Tex. Penal Code § 12.42 applies."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}), ["PE 12.42"])

    def test_id_no_inheritance_across_long_prose(self):
        filler = "The parties discussed the procedural history of the case at length. "
        text = "Tex. Penal Code § 12.42 applies. " + filler * 45 + "Id. § 25.01 speaks separately."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}), ["PE 12.42"])

    def test_id_of_the_bridge_preserved(self):
        text = "Tex. Penal Code § 12.42 applies. Id. § 25.01 of the Penal Code speaks separately."
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}),
                         ["PE 12.42", "PE 25.01"])

    def test_mixed_list_range_per_item_spans(self):
        text = "Tex. Penal Code §§ 12.42, 25.01 through 25.03, and 29.02 apply."
        hs = hits(text)
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 29.02"}), ["PE 12.42", "PE 29.02"])
        ranges = [h for h in hs if h.form == "range"]
        self.assertEqual([h.range_ends for h in ranges], [("25.01", "25.03")])
        standalone = [h for h in hs if h.form == "explicit"]
        self.assertTrue(all(h.end <= ranges[0].start or h.start >= ranges[0].end for h in standalone))

    def test_now_attached_per_item_not_neighbor(self):
        text = ("Tex. Penal Code §§ 12.42 (now Tex. Gov't Code § 508.150(b)), 25.01 applies.")
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"PE 25.01"}),
                         ["GV 508.150", "PE 25.01"])

    def test_cn_us_attached_controls_over_texas_elsewhere(self):
        text = ("The Texas Constitution is at issue, but Article I, § 8 of the United States "
                "Constitution gives Congress power.")
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CN 1.8"}), [])

    def test_cn_et_seq_is_range_neither_end(self):
        hs = hits("Tex. Const. art. I, §§ 10 et seq.")
        self.assertEqual([(h.form, h.range_ends) for h in hs], [("range", ("1.10", "1.10"))])
        self.assertEqual(eligible("Tex. Const. art. I, §§ 10 et seq.", D(2020, 1, 1), SNAP), [])

    def test_former_marker_carried_to_resolver(self):
        self.assertEqual(eligible("former Tex. Penal Code § 12.42 governed this conduct.",
                                  D(2020, 1, 1), SNAP), [])
        text = ("Former Tex. Code Crim. Proc. Art. 42.18, § 8(d)(2)(B) "
                "(now Tex. Gov't Code § 508.150(b)) applies.")
        self.assertEqual(eligible(text, D(2020, 1, 1), SNAP | {"CR 42.18"}), ["GV 508.150"])


class V6RomanOcrTests(unittest.TestCase):
    CN = SNAP | {"CN 1.15", "CN 1.35", "CN 3.35", "CN 1.8", "CN 5.8"}

    def keys(self, text):
        return eligible(text, D(2020, 1, 1), self.CN)

    def test_ocr_ill_is_article_iii(self):
        text = "Tex. Const, art. Ill, sec. 35"
        self.assertEqual(self.keys(text), ["CN 3.35"])

    def test_ocr_ill_never_yields_article_one(self):
        for text in ("Tex. Const, art. Ill, sec. 35", "Tex. Const. art. Ill, § 35"):
            for h in hits(text):
                self.assertFalse((h.number or "").startswith("1."), (text, h))
            self.assertFalse([k for k in self.keys(text) if k.startswith("CN 1.")])

    def test_ocr_il_is_article_ii(self):
        hs = hits("Tex. Const. art. Il, § 9")
        self.assertEqual([h.number for h in hs], ["2.9"])

    def test_unmapped_ocr_article_y_emits_nothing(self):
        text = "Tex. Const. art. I, § 15 and art. Y, §§ 8 and 10"
        self.assertEqual(self.keys(text), ["CN 1.15"])
        self.assertEqual([h.number for h in hits(text) if h.code == "CN"], ["1.15"])

    def test_token_followed_by_letter_not_truncated(self):
        for text in ("Tex. Const. art. Ixl, § 8", "Tex. Const. art. Vth, § 8"):
            self.assertEqual([h for h in hits(text) if h.code == "CN"], [])
            self.assertEqual(self.keys(text), [])

    def test_clean_numerals_unchanged(self):
        self.assertEqual(self.keys("Tex. Const. art. I, § 15"), ["CN 1.15"])
        self.assertEqual([h.number for h in hits("Tex. Const. art. III, § 35")], ["3.35"])
        self.assertEqual([h.number for h in hits("Tex. Const. art. XVI, § 50(a)(5)")], ["16.50"])
        self.assertEqual([h.number for h in hits("Tex. Const. art. V, § 8")], ["5.8"])


class V6GoldAlignTests(unittest.TestCase):
    KEYS = SNAP | {"BC 3.102", "BC 3.104", "BC 9.505", "BC 9.620", "BC 9.701", "BC 9.601",
                   "FA 154.128", "FA 154.123", "PE 19.03"}

    def keys(self, text):
        return eligible(text, D(2020, 1, 1), self.KEYS)

    # A / G2: quote fallback only while the quotation is open at the ref
    def test_closed_quotation_does_not_qualify_later_section(self):
        text = ("Under the Texas Business and Commerce Code, “‘instrument’ means a "
                "negotiable instrument.” § 3.102(a)(5) (1967). To be negotiable, the writing "
                "must be signed. § 3.104(a) (1967).")
        self.assertNotIn("BC 3.104", self.keys(text))
        for h in hits(text):
            if h.number == "3.104":
                self.assertFalse(h.qualified)

    def test_open_quotation_still_qualifies(self):
        text = ("Tex. Penal Code Ann. § 19.03 provides: “(a) A person commits an offense if he "
                "commits murder as defined under Section 19.02(a)(1) of this code and ...”")
        self.assertIn("PE 19.02", eligible(text, D(2020, 1, 1), self.KEYS | {"PE 19.02"}))

    def test_open_quotation_fallback_branch(self):
        text = ("The Texas Penal Code reads. “(a) A person commits an offense. "
                "He violates Section 19.02(a)(1) of this code.")
        for h in hits(text):
            if h.number == "19.02":
                self.assertEqual(h.code, "PE")

    # B / G4: lowercase OCR tex. starts a sentence
    def test_lowercase_tex_is_sentence_boundary(self):
        text = ("These factors are mentioned in Section 154.128 which addresses support. "
                "tex.Fam.Code Ann. § 154.123.")
        self.assertEqual(self.keys(text), ["FA 154.123"])
        lo, hi = caselaw_parse._sentence_bounds(text, text.index("154.128"), text.index("154.128") + 7)
        self.assertNotIn("tex.", text[lo:hi])

    # C / G5: U.C.C. references are never qualified
    def test_ucc_not_qualified_even_with_earlier_texas_cite(self):
        text = ("Tex. Bus. & Com.Code Ann. § 9.620 applies, then the 1998 U.C.C. § 9.505 is not "
                "applicable, but the 2001 U.C.C. would be applicable (§§ 9.701, 9.601 et seq.).")
        keys = self.keys(text)
        self.assertNotIn("BC 9.505", keys)
        self.assertNotIn("BC 9.701", keys)
        self.assertNotIn("BC 9.601", keys)
        for h in hits(text):
            if h.number in ("9.505", "9.701"):
                self.assertEqual(h.form, "other")

    def test_ucc_alone_in_sentence_after_texas_cite_in_prior_sentence(self):
        text = "Tex. Bus. & Com. Code Ann. § 9.620 governs. The 1998 U.C.C. § 9.505 is not applicable."
        self.assertNotIn("BC 9.505", self.keys(text))

    def test_texas_bus_com_alone_still_emits(self):
        self.assertEqual(self.keys("Tex. Bus. & Com. Code Ann. § 9.620"), ["BC 9.620"])


if __name__ == "__main__":
    unittest.main()
