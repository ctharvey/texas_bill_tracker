"""sync_ftp's PARSER_VERSION must change whenever any code that shapes a parsed bill changes, wherever that code lives.

Before the pipeline package, one file held all of it and the version was that file's hash. The parse now also runs
code from atlas/common.py and atlas/sync/, so an edit there must also re-read every history (plan_fetches class 1).
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def version(scripts: Path) -> str:
    done = subprocess.run([sys.executable, "-c", "import sync_ftp; print(sync_ftp.PARSER_VERSION)"], cwd=scripts,
                          capture_output=True, text=True, check=True)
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

    def test_shared_helpers_change_the_version(self):
        common = self.scripts / "atlas" / "common.py"
        common.write_text(common.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        self.assertNotEqual(version(self.scripts), self.base)

    def test_a_sync_module_changes_the_version(self):
        package = self.scripts / "atlas" / "sync"
        package.mkdir(exist_ok=True)
        (package / "extra_module.py").write_text("Y = 2\n", encoding="utf-8")
        self.assertNotEqual(version(self.scripts), self.base)

    def test_the_entry_script_changes_the_version(self):
        entry = self.scripts / "sync_ftp.py"
        entry.write_text(entry.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        self.assertNotEqual(version(self.scripts), self.base)

    def test_other_scripts_do_not(self):
        (self.scripts / "unrelated.py").write_text("X = 2\n", encoding="utf-8")
        feeds = self.scripts / "atlas" / "feeds" / "site.py"
        feeds.write_text(feeds.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        self.assertEqual(version(self.scripts), self.base)


if __name__ == "__main__":
    unittest.main()
