"""Caselaw index builder: bundle layout, decision merging, eligibility, and failure cleanup."""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_caselaw_index as bci

LAW_CODES = ["AG", "AL", "BC", "BO", "CP", "CR", "ED", "EL", "ES", "FA", "FI", "GV", "HS", "HR",
             "IN", "LA", "LG", "NR", "OC", "PW", "PE", "PR", "SD", "TX", "TN", "UT", "WA", "CN"]

SUPREME_DIR = "supreme-court-of-texas"
SUPREME_COURT = "Supreme Court of Texas"
CCA_DIR = "texas-court-of-criminal-appeals"
CCA_COURT = "Texas Court of Criminal Appeals"

PE_12_42_BODY = "See Tex. Penal Code § 12.42(a)."
PE_19_02_BODY = "Tex. Penal Code § 19.02 applies."
PE_99_99_BODY = "Tex. Penal Code § 99.99 applies."
CR_38_22_BODY = "Tex. Code Crim. Proc. art. 38.22 applies."
CR_42_12_BODY = "Tex. Code Crim. Proc. art. 42.12, § 5(b) applies."
AG_165_022_BODY = "Tex. Agriculture Code § 165.022 applies."
SD_8801_001_BODY = "Texas Special District Local Laws Code § 8801.001 applies."


def _make_snapshot(base, keys):
    """Write a law snapshot: every code dir gets an index.json, listed keys get one section each."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    chapters_by_code = {code: {} for code in LAW_CODES}
    for key in keys:
        code, number = key.split(" ", 1)
        if code == "CN":
            chapter, _, section = number.partition(".")
        else:
            chapter = number.split(".", 1)[0]
            section = number
        chapters_by_code[code].setdefault(chapter, {"sections": []})["sections"].append(
            [section, f"Sec. {section}."])
    for code in LAW_CODES:
        code_dir = base / code
        code_dir.mkdir(parents=True, exist_ok=True)
        (code_dir / "index.json").write_text(
            json.dumps({"chapters": chapters_by_code[code]}, sort_keys=True), encoding="utf-8")
    return base


def _write_decision(corpus_dir, court_dir, year, filename, *, case_name, body,
                    court=SUPREME_COURT, decided="2010-05-04", citations=("123 S.W.3d 456",),
                    reporter="sw3d", docket="X", text_source=None, raw=None):
    """Write one decision file under decisions/<court-dir>/<year>/ and return its corpus-relative path."""
    corpus_dir = Path(corpus_dir)
    path = corpus_dir / "decisions" / court_dir / str(year) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_bytes(raw)
    else:
        lines = ["---", f'court: "{court}"', f'docket: "{docket}"']
        if decided is not None:
            lines.append(f'decided: "{decided}"')
        lines.append("citations: [" + ", ".join(f'"{citation}"' for citation in citations) + "]")
        lines.append(f'reporter: "{reporter}"')
        if text_source is not None:
            lines.append(f"text_source: {text_source}")
        lines += ["---", ""]
        if case_name is not None:
            lines += [f"# {case_name}", ""]
        lines.append(body)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path.relative_to(corpus_dir).as_posix()


def _write_corpus_meta(corpus_dir, rel_paths, relations=(), dates=(), coverage_n=None):
    """Write corpus.json, decision-relations.tsv, and decision-dates.tsv for a fixture corpus."""
    corpus_dir = Path(corpus_dir)
    corpus_dir.mkdir(parents=True, exist_ok=True)
    count = len(rel_paths) if coverage_n is None else coverage_n
    (corpus_dir / "corpus.json").write_text(
        json.dumps({"coverage": f"{count} published decisions, one file each"}), encoding="utf-8")
    relation_lines = ["path\trelation\ttarget\tnote"]
    relation_lines += [f"{path}\tsame-decision-as\t{target}\tf" for path, target in relations]
    (corpus_dir / "decision-relations.tsv").write_text(
        "\n".join(relation_lines) + "\n", encoding="utf-8")
    date_lines = ["path\tdecided_as_given\tprecision"]
    date_lines += [f"{path}\t{decided}\t{precision}" for path, decided, precision in dates]
    (corpus_dir / "decision-dates.tsv").write_text("\n".join(date_lines) + "\n", encoding="utf-8")


def _make_spec(name, corpus_dir, sha):
    return bci.CorpusSpec(name=name, path=Path(corpus_dir), sha=sha)


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _section_path(bundle_dir, key):
    code, number = key.split(" ", 1)
    return Path(bundle_dir) / "sections" / f"{code}-{number}.json"


def _corpus_report_entry(report, name):
    corpora = report["corpora"]
    if isinstance(corpora, dict):
        return corpora[name]
    for entry in corpora:
        if entry.get("name") == name or entry.get("corpus") == name:
            return entry
    raise AssertionError(f"no report entry for corpus {name!r}")


def _bundle_bytes(bundle_dir):
    bundle_dir = Path(bundle_dir)
    return {path.relative_to(bundle_dir).as_posix(): path.read_bytes()
            for path in sorted(bundle_dir.rglob("*.json"))}


class BuildCaselawIndexTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _build(self, corpora, snapshot, out_dir, **kwargs):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        return bci.build_bundle(corpora, snapshot, out_dir, **kwargs)

    def test_01_transitive_same_decision_as(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        rels = [_write_decision(corpus_dir, SUPREME_DIR, 2010, filename,
                                case_name="Alpha v. State", body=PE_12_42_BODY,
                                citations=("111 S.W.3d 111",), decided="2010-05-04")
                for filename in ("a.md", "b.md", "c.md")]
        _write_corpus_meta(corpus_dir, rels, relations=[(rels[0], rels[1]), (rels[1], rels[2])])
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)
        with self.assertRaises(AttributeError):
            spec.name = "other"

        result = self._build([spec], snapshot, self.base / "out", workers=1)

        bundle = Path(result.bundle_dir)
        index = _load_json(bundle / "index.json")
        self.assertEqual(index["format"], "texas-bill-caselaw-v1")
        self.assertEqual(index["counts"]["PE 12.42"], 1)
        section = _load_json(_section_path(bundle, "PE 12.42"))
        self.assertEqual(section["key"], "PE 12.42")
        self.assertEqual(section["total"], 1)
        self.assertEqual(len(section["decisions"]), 1)
        entry = section["decisions"][0]
        self.assertTrue(entry["url"].startswith(
            "https://github.com/lexifina/caselaw-a/blob/" + "a" * 40 + "/decisions/"))

    def test_02_citation_only_in_noncanonical_copy(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        display = _write_decision(corpus_dir, SUPREME_DIR, 2010, "a.md",
                                  case_name="Display v. State",
                                  body="The court affirmed the judgment.",
                                  citations=("123 S.W.3d 456",), reporter="sw3d",
                                  decided="2010-05-04")
        other = _write_decision(corpus_dir, SUPREME_DIR, 2010, "b.md",
                                case_name="Display v. State", body=PE_12_42_BODY,
                                citations=("99 S.W.2d 99",), reporter="sw2d",
                                decided="2010-05-04")
        _write_corpus_meta(corpus_dir, [display, other], relations=[(display, other)])
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)

        result = self._build([spec], snapshot, self.base / "out", workers=1)

        bundle = Path(result.bundle_dir)
        index = _load_json(bundle / "index.json")
        self.assertEqual(index["counts"]["PE 12.42"], 1)
        section = _load_json(_section_path(bundle, "PE 12.42"))
        self.assertEqual(section["total"], 1)
        self.assertEqual(len(section["decisions"]), 1)

    def test_03_cross_corpus_merge_needs_citation_date_and_h1(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        dir_x = self.base / "corpus-x"
        dir_y = self.base / "corpus-y"
        dir_x.mkdir()
        dir_y.mkdir()
        rels_x = [
            _write_decision(dir_x, SUPREME_DIR, 2010, "x1.md", case_name="Smith v. Jones",
                            body=PE_12_42_BODY, citations=("111 S.W.3d 111",),
                            decided="2010-05-04"),
            _write_decision(dir_x, SUPREME_DIR, 2011, "x2.md", case_name="Doe v. Roe",
                            body=PE_12_42_BODY, citations=("222 S.W.3d 222",),
                            decided="2011-01-01"),
        ]
        rels_y = [
            _write_decision(dir_y, SUPREME_DIR, 2010, "y1.md", case_name="SMITH v Jones",
                            body=PE_12_42_BODY, citations=("111 S.W.3d 111",),
                            decided="2010-05-04"),
            _write_decision(dir_y, SUPREME_DIR, 2012, "y2.md", case_name="Doe v. Roe",
                            body=PE_12_42_BODY, citations=("222 S.W.3d 222",),
                            decided="2012-02-02"),
        ]
        _write_corpus_meta(dir_x, rels_x)
        _write_corpus_meta(dir_y, rels_y)
        corpora = [_make_spec("caselaw-x", dir_x, "a" * 40),
                   _make_spec("caselaw-y", dir_y, "b" * 40)]

        result = self._build(corpora, snapshot, self.base / "out", workers=1)

        bundle = Path(result.bundle_dir)
        index = _load_json(bundle / "index.json")
        section = _load_json(_section_path(bundle, "PE 12.42"))
        # The Smith pair merges across corpora (1); the Doe pair shares a citation
        # but not a date, so it stays two decisions (2). Total is therefore 3.
        self.assertEqual(index["counts"]["PE 12.42"], 3)
        self.assertEqual(section["total"], 3)
        self.assertEqual(len(section["decisions"]), 3)
        citations = [entry["citation"] for entry in section["decisions"]]
        self.assertEqual(citations.count("111 S.W.3d 111"), 1)
        self.assertEqual(citations.count("222 S.W.3d 222"), 2)

    def test_04_head_matter_only_and_undecodable_are_skipped_and_counted(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        good = _write_decision(corpus_dir, SUPREME_DIR, 2010, "good.md",
                               case_name="Good v. State", body=PE_12_42_BODY,
                               citations=("111 S.W.3d 111",), decided="2010-05-04")
        head = _write_decision(corpus_dir, SUPREME_DIR, 2010, "head.md",
                               case_name="Head v. State",
                               body=PE_12_42_BODY + "\n\n## CAP head matter\n\nHead matter only.",
                               citations=("222 S.W.3d 222",), decided="2010-05-04",
                               text_source="cap_head_matter")
        undecodable = _write_decision(
            corpus_dir, SUPREME_DIR, 2010, "bad.md", case_name="Bad v. State",
            body=PE_12_42_BODY, raw=b"\xff\xfeTex. Penal Code \xa7 12.42 applies.\n")
        _write_corpus_meta(corpus_dir, [good, head, undecodable])
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)

        result = self._build([spec], snapshot, self.base / "out", workers=1)

        bundle = Path(result.bundle_dir)
        index = _load_json(bundle / "index.json")
        self.assertEqual(index["counts"]["PE 12.42"], 1)
        section = _load_json(_section_path(bundle, "PE 12.42"))
        self.assertEqual(section["total"], 1)
        report = _load_json(result.report_path)
        entry = _corpus_report_entry(report, "caselaw-a")
        self.assertEqual(entry["head_matter_only"], 1)
        self.assertEqual(entry["undecodable"], 1)

    def test_05_eligible_zero_vs_absent_keys(self):
        snapshot = _make_snapshot(self.base / "snap",
                                  ["PE 12.42", "PE 19.02", "CR 38.22", "SD 8801.001",
                                   "CR 42.12", "AG 165.022"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        specs = [
            ("hit.md", "Hit v. State", PE_12_42_BODY, "111 S.W.3d 111"),
            ("missing.md", "Missing v. State", PE_99_99_BODY, "222 S.W.3d 222"),
            ("sd.md", "District v. State", SD_8801_001_BODY, "333 S.W.3d 333"),
            ("dead.md", "Dead v. State", CR_42_12_BODY, "444 S.W.3d 444"),
            ("dup.md", "Duplicate v. State", AG_165_022_BODY, "555 S.W.3d 555"),
        ]
        rels = [_write_decision(corpus_dir, SUPREME_DIR, 2010, filename, case_name=case_name,
                                body=body, citations=(citation,), decided="2010-05-04")
                for filename, case_name, body, citation in specs]
        _write_corpus_meta(corpus_dir, rels)
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)

        result = self._build([spec], snapshot, self.base / "out", workers=1)

        bundle = Path(result.bundle_dir)
        index = _load_json(bundle / "index.json")
        counts = index["counts"]
        self.assertEqual(counts["PE 12.42"], 1)
        self.assertEqual(counts["PE 19.02"], 0)
        self.assertEqual(counts["CR 38.22"], 0)
        self.assertFalse(_section_path(bundle, "PE 19.02").exists())
        self.assertNotIn("PE 99.99", counts)
        self.assertNotIn("SD 8801.001", counts)
        self.assertNotIn("CR 42.12", counts)
        self.assertNotIn("AG 165.022", counts)
        self.assertFalse(_section_path(bundle, "SD 8801.001").exists())
        self.assertFalse(_section_path(bundle, "PE 99.99").exists())
        self.assertNotIn("memorandum", index)
        self.assertNotIn("memorandum", counts)

    def test_06_capped_list_and_sort_order(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        _write_decision(corpus_dir, SUPREME_DIR, 2015, "gamma.md", case_name="Gamma v. State",
                        body=PE_12_42_BODY, citations=("300 S.W.3d 300",), decided="2015-03-01")
        _write_decision(corpus_dir, SUPREME_DIR, 2012, "alpha.md", case_name="Alpha v. State",
                        body=PE_12_42_BODY, citations=("100 S.W.3d 100",), decided="2012-06-01")
        _write_decision(corpus_dir, SUPREME_DIR, 2012, "beta.md", case_name="Beta v. State",
                        body=PE_12_42_BODY, citations=("200 S.W.3d 200",), decided="2012-06-01")
        _write_decision(corpus_dir, SUPREME_DIR, 2010, "delta.md", case_name="Delta v. State",
                        body=PE_12_42_BODY, citations=("400 S.W.3d 400",), decided="2010-01-01")
        unknown = _write_decision(corpus_dir, SUPREME_DIR, 2010, "omega.md",
                                  case_name="Omega v. State", body=PE_12_42_BODY,
                                  citations=("050 S.W.3d 050",), decided=None)
        rels = ["decisions/supreme-court-of-texas/2015/gamma.md",
                "decisions/supreme-court-of-texas/2012/alpha.md",
                "decisions/supreme-court-of-texas/2012/beta.md",
                "decisions/supreme-court-of-texas/2010/delta.md", unknown]
        _write_corpus_meta(corpus_dir, rels, dates=[(unknown, "", "unknown")])
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)

        capped = self._build([spec], snapshot, self.base / "out-capped", workers=1, list_cap=3)
        capped_section = _load_json(_section_path(capped.bundle_dir, "PE 12.42"))
        self.assertEqual(capped_section["total"], 5)
        self.assertEqual(len(capped_section["decisions"]), 3)
        self.assertEqual([entry["citation"] for entry in capped_section["decisions"]],
                         ["300 S.W.3d 300", "100 S.W.3d 100", "200 S.W.3d 200"])

        full = self._build([spec], snapshot, self.base / "out-full", workers=1, list_cap=100)
        full_section = _load_json(_section_path(full.bundle_dir, "PE 12.42"))
        self.assertEqual(full_section["total"], 5)
        self.assertEqual(len(full_section["decisions"]), 5)
        # Newest first; the 2012 tie breaks deterministically (Alpha before Beta,
        # agreeing on citation, case name, and path order); unknown date is last.
        self.assertEqual([entry["citation"] for entry in full_section["decisions"]],
                         ["300 S.W.3d 300", "100 S.W.3d 100", "200 S.W.3d 200",
                          "400 S.W.3d 400", "050 S.W.3d 050"])
        last = full_section["decisions"][-1]
        self.assertIsNone(last["decided"])
        self.assertEqual(last["precision"], "unknown")
        first = full_section["decisions"][0]
        self.assertEqual(first["case_name"], "Gamma v. State")
        self.assertEqual(first["court"], SUPREME_COURT)
        self.assertEqual(first["decided"], "2015-03-01")
        self.assertEqual(first["precision"], "day")
        self.assertEqual(first["url"],
                         "https://github.com/lexifina/caselaw-a/blob/" + "a" * 40
                         + "/decisions/supreme-court-of-texas/2015/gamma.md")

    def test_07_rebuild_byte_identical_and_release_id(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42", "CR 38.22", "PE 19.02"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        rels = [
            _write_decision(corpus_dir, SUPREME_DIR, 2010, "a.md", case_name="Alpha v. State",
                            body=PE_12_42_BODY, citations=("111 S.W.3d 111",),
                            decided="2010-05-04"),
            _write_decision(corpus_dir, CCA_DIR, 2011, "b.md", case_name="Beta v. State",
                            body=CR_38_22_BODY, citations=("222 S.W.3d 222",),
                            court=CCA_COURT, decided="2011-06-01"),
            _write_decision(corpus_dir, SUPREME_DIR, 2012, "c.md", case_name="Gamma v. State",
                            body=PE_12_42_BODY + " " + CR_38_22_BODY,
                            citations=("333 S.W.3d 333",), decided="2012-07-01"),
        ]
        _write_corpus_meta(corpus_dir, rels)
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)
        out1 = self.base / "out1"
        out2 = self.base / "out2"
        out3 = self.base / "out3"

        result1 = self._build([spec], snapshot, out1, workers=1)
        result2 = self._build([spec], snapshot, out2, workers=1)
        result3 = self._build([spec], snapshot, out3, workers=2)

        self.assertEqual(result2.release_id, result1.release_id)
        self.assertEqual(result3.release_id, result1.release_id)
        bundle1 = Path(result1.bundle_dir)
        self.assertEqual(bundle1, out1 / result1.release_id)
        self.assertEqual(Path(result1.report_path),
                         out1 / f"{result1.release_id}.report.json")
        bytes1 = _bundle_bytes(bundle1)
        self.assertEqual(_bundle_bytes(result2.bundle_dir), bytes1)
        self.assertEqual(_bundle_bytes(result3.bundle_dir), bytes1)

        index_bytes = (bundle1 / "index.json").read_bytes()
        self.assertFalse(index_bytes.endswith(b"\n"))
        self.assertEqual(index_bytes, json.dumps(json.loads(index_bytes), sort_keys=True,
                                                 separators=(",", ":")).encode("utf-8"))
        index_doc = _load_json(bundle1 / "index.json")
        section_docs = {path.name: _load_json(path)
                        for path in sorted((bundle1 / "sections").glob("*.json"))}
        recomputed = bci.compute_release_id(index_doc, section_docs)
        self.assertEqual(recomputed, result1.release_id)
        self.assertEqual(recomputed, index_doc["release_id"])
        self.assertEqual(len(recomputed), 16)
        self.assertTrue(all(char in "0123456789abcdefABCDEF" for char in recomputed))

        markers = (b"timestamp", b"generated_at", b"built_at", b"created_at")
        for rel_path, data in bytes1.items():
            self.assertFalse(data.endswith(b"\n"), rel_path)
            for marker in markers:
                self.assertNotIn(marker, data.lower(), rel_path)
        report_bytes = Path(result1.report_path).read_bytes().lower()
        self.assertTrue(any(marker in report_bytes for marker in markers))

    def test_08_inventory_mismatch(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        rels = [_write_decision(corpus_dir, SUPREME_DIR, 2010, filename,
                                case_name="Alpha v. State", body=PE_12_42_BODY,
                                citations=("111 S.W.3d 111",), decided="2010-05-04")
                for filename in ("a.md", "b.md")]
        _write_corpus_meta(corpus_dir, rels, coverage_n=len(rels) + 1)
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)
        out_dir = self.base / "out"
        out_dir.mkdir()

        self.assertTrue(issubclass(bci.InventoryError, bci.BuildError))
        with self.assertRaises(bci.InventoryError):
            self._build([spec], snapshot, out_dir, workers=1)
        self.assertEqual(os.listdir(out_dir), [])

    def test_09_failed_build_leaves_no_partial_dir(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        rel = _write_decision(corpus_dir, SUPREME_DIR, 2010, "a.md",
                              case_name="Alpha v. State", body=PE_12_42_BODY,
                              citations=("111 S.W.3d 111",), decided="2010-05-04")
        _write_corpus_meta(corpus_dir, [rel])
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)
        out_dir = self.base / "out"
        out_dir.mkdir()

        with unittest.mock.patch.object(bci, "_finalize",
                                        side_effect=OSError("simulated finalize failure")):
            with self.assertRaises(OSError):
                self._build([spec], snapshot, out_dir, workers=1)
        self.assertEqual(os.listdir(out_dir), [])

        result = self._build([spec], snapshot, out_dir, workers=1)
        self.assertTrue(Path(result.bundle_dir).is_dir())
        self.assertTrue((Path(result.bundle_dir) / "index.json").is_file())

    def test_10_limit_paths_marks_partial(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        corpus_dir = self.base / "corpus-a"
        corpus_dir.mkdir()
        rels = [_write_decision(corpus_dir, SUPREME_DIR, 2010, filename,
                                case_name="Alpha v. State", body=PE_12_42_BODY,
                                citations=("111 S.W.3d 111",), decided="2010-05-04")
                for filename in ("a.md", "b.md")]
        # Coverage claims one more file than exists; a limited build must not enforce it.
        _write_corpus_meta(corpus_dir, rels, coverage_n=len(rels) + 1)
        spec = _make_spec("caselaw-a", corpus_dir, "a" * 40)

        result = self._build([spec], snapshot, self.base / "out", workers=1,
                             limit_paths={"caselaw-a": [rels[0]]})

        bundle = Path(result.bundle_dir)
        self.assertTrue(bundle.name.startswith("partial-"))
        index = _load_json(bundle / "index.json")
        self.assertTrue(index["partial"])
        self.assertTrue(index["coverage_label"].startswith("PARTIAL BUILD"))

    def test_11_cli(self):
        snapshot = _make_snapshot(self.base / "snap", ["PE 12.42"])
        good_dir = self.base / "corpus-good"
        good_dir.mkdir()
        good_rel = _write_decision(good_dir, SUPREME_DIR, 2010, "a.md",
                                   case_name="Alpha v. State", body=PE_12_42_BODY,
                                   citations=("111 S.W.3d 111",), decided="2010-05-04")
        _write_corpus_meta(good_dir, [good_rel])
        bad_dir = self.base / "corpus-bad"
        bad_dir.mkdir()
        bad_rel = _write_decision(bad_dir, SUPREME_DIR, 2010, "a.md",
                                  case_name="Alpha v. State", body=PE_12_42_BODY,
                                  citations=("111 S.W.3d 111",), decided="2010-05-04")
        _write_corpus_meta(bad_dir, [bad_rel], coverage_n=2)
        out_good = self.base / "out-good"
        out_bad = self.base / "out-bad"

        rc = bci.main(["--corpus", f"caselaw-good={good_dir}@{'a' * 40}",
                       "--law-snapshot", str(snapshot), "--out-dir", str(out_good)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_good.is_dir())
        self.assertTrue(list(out_good.iterdir()))

        rc_bad = bci.main(["--corpus", f"caselaw-bad={bad_dir}@{'a' * 40}",
                           "--law-snapshot", str(snapshot), "--out-dir", str(out_bad)])
        self.assertNotEqual(rc_bad, 0)


if __name__ == "__main__":
    unittest.main()
