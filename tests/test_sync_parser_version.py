"""sync_ftp's PARSER_VERSION must change whenever code that shapes a parsed bill changes, wherever that code lives,
and only then (#34): any other edit used to re-read all ~1,600 histories (about 15 minutes instead of about 75 s).

The version hashes parse_bill_xml, pop_history and everything of ours they reach (atlas/sync/parser_version.py).
"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from atlas.sync import parser_version as pv  # noqa: E402


def version(scripts: Path, seed: str = "0") -> str:
    done = subprocess.run([sys.executable, "-c", "import sync_ftp; print(sync_ftp.PARSER_VERSION)"], cwd=scripts,
                          capture_output=True, text=True, check=True, env={"PYTHONHASHSEED": seed, "PATH": ""})
    return done.stdout.strip()


class ParserVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.scripts = self.tmp / "scripts"
        self.scripts.mkdir()
        shutil.copy2(SCRIPTS / "sync_ftp.py", self.scripts)
        (self.scripts / "unrelated.py").write_text("X = 1\n", encoding="utf-8")
        shutil.copytree(SCRIPTS / "atlas", self.scripts / "atlas",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.base = version(self.scripts)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, relative: str, old: str, new: str):
        path = self.scripts / relative
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def append(self, relative: str, extra: str):
        path = self.scripts / relative
        path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")

    # Edits that change how a history becomes a record.
    def test_a_parse_function_changes_the_version(self):
        self.edit("atlas/sync/parse.py", '"source_record": "Texas Legislative Council bulk FTP bill history"',
                  '"source_record": "Texas Legislative Council bulk FTP bill history (edited)"')
        self.assertNotEqual(version(self.scripts), self.base)

    def test_a_helper_the_parse_calls_changes_the_version(self):
        self.edit("atlas/sync/parse.py", "def normalize_date(text: str) -> str:",
                  "def normalize_date(text: str) -> str:\n    text = text.strip()")
        self.assertNotEqual(version(self.scripts), self.base)

    def test_a_constant_in_another_module_the_parse_reads_changes_the_version(self):
        self.edit("atlas/sync/ftp.py", "XML_SIZE_LIMIT = 2_000_000", "XML_SIZE_LIMIT = 3_000_000")
        self.assertNotEqual(version(self.scripts), self.base)

    def test_a_new_helper_is_covered_once_the_parse_calls_it(self):
        (self.scripts / "atlas" / "sync" / "common_extra.py").write_text("def tidy(value):\n    return value.strip()\n", encoding="utf-8")
        self.assertEqual(version(self.scripts), self.base)
        self.edit("atlas/sync/parse.py", "from atlas.sync.ftp import", "from atlas.sync.common_extra import tidy\nfrom atlas.sync.ftp import")
        self.edit("atlas/sync/parse.py", '"title": caption,', '"title": tidy(caption),')
        with_helper = version(self.scripts)
        self.assertNotEqual(with_helper, self.base)
        self.edit("atlas/sync/common_extra.py", "return value.strip()", "return value.strip().rstrip('.')")
        self.assertNotEqual(version(self.scripts), with_helper)

    def test_the_history_split_changes_the_version(self):
        self.edit("atlas/sync/history.py", '"source_updated": bill.get("source_updated")}',
                  '"source_updated": bill.get("source_updated"), "extra": 1}')
        self.assertNotEqual(version(self.scripts), self.base)

    # Edits that don't: these used to re-read every history.
    def test_the_entry_script_does_not(self):
        self.append("sync_ftp.py", "\n# edited\n")
        self.assertEqual(version(self.scripts), self.base)

    def test_the_text_download_does_not(self):
        self.append("atlas/sync/texts.py", "\n\ndef unrelated_helper():\n    return 1\n")
        self.edit("atlas/sync/texts.py", "TEXT_RECHECK_RUNS = 24", "TEXT_RECHECK_RUNS = 12")
        self.assertEqual(version(self.scripts), self.base)

    def test_other_sync_code_and_shared_helpers_do_not(self):
        self.append("atlas/common.py", "\n# edited\n")
        self.append("atlas/sync/snapshot.py", "\n# edited\n")
        self.edit("atlas/sync/snapshot.py", "MAX_RECONNECTS = 3", "MAX_RECONNECTS = 4")
        (self.scripts / "atlas" / "sync" / "extra_module.py").write_text("Y = 2\n", encoding="utf-8")
        self.assertEqual(version(self.scripts), self.base)

    def test_comments_and_blank_lines_between_parse_functions_do_not(self):
        self.edit("atlas/sync/parse.py", "def parse_events(", "# a note between functions\n\n\ndef parse_events(")
        self.assertEqual(version(self.scripts), self.base)

    def test_other_scripts_do_not(self):
        (self.scripts / "unrelated.py").write_text("X = 2\n", encoding="utf-8")
        feeds = self.scripts / "atlas" / "feeds" / "site.py"
        feeds.write_text(feeds.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        self.assertEqual(version(self.scripts), self.base)

    def test_the_same_in_every_process(self):
        self.assertEqual(version(self.scripts, seed="1"), self.base)
        self.assertEqual(version(self.scripts, seed="12345"), self.base)


class CoveredSetTest(unittest.TestCase):
    """The functions the issue named, and what they read, are all in the hash."""

    def test_covers_the_parse_functions_and_their_helpers(self):
        covered = pv.covered(pv.roots())
        for name in ("parse_bill_number", "parse_bill_xml", "parse_events", "parse_documents", "parse_text_versions",
                     "parse_subjects", "parse_companions", "normalize_date", "infer_status", "possible_stage_files",
                     "COMPANION", "SUBJECT_CODE", "XML_SIZE_LIMIT", "BILL_RE"):
            self.assertIn(f"atlas.sync.parse.{name}", covered)
        self.assertIn("atlas.sync.history.pop_history", covered)

    def test_leaves_out_code_a_read_does_not_run(self):
        covered = pv.covered(pv.roots())
        for name in covered:
            self.assertFalse(name.startswith(("atlas.sync.snapshot.", "atlas.sync.texts.", "atlas.common.")), name)
        self.assertNotIn("atlas.sync.history.sync_history", covered)

    def test_every_function_of_parse_py_the_parse_reaches_is_covered(self):
        # Guard against a helper called in a way the name walk can't see: every function in parse.py that
        # parse_bill_xml's source mentions by name must be in the hash.
        from atlas.sync import parse
        covered = pv.covered(pv.roots())
        source = Path(parse.__file__).read_text(encoding="utf-8")
        body = source[source.index("def parse_bill_xml"):]
        body = body[:body.index("\n\n\n")]
        for name, value in vars(parse).items():
            if callable(value) and getattr(value, "__module__", None) == parse.__name__ \
                    and re.search(rf"\b{re.escape(name)}\(", body):
                self.assertIn(f"atlas.sync.parse.{name}", covered)

    def test_unstable_values_fail_loudly(self):
        self.assertEqual(pv.canonical({"b", "a"}), pv.canonical({"a", "b"}))
        with self.assertRaises(pv.UnhashableConstant):
            pv.canonical(object())


if __name__ == "__main__":
    unittest.main()
