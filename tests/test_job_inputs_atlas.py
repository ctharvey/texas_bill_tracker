"""Each server job reruns when any scripts/atlas module its entry scripts import changes (deploy_static.JOB_INPUTS).

Code moved out of an entry script into scripts/atlas/ is still that job's code: an edit there must leave the job's
refresh marker, as an edit to the entry script did before the move.
"""
import ast
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
import deploy_static as deploy  # noqa: E402

# The Python entry scripts each job's unit starts (scripts/texas-bill-<job>.service ExecStart lines).
ENTRIES = {"data": ["sync_ftp.py", "build_feeds.py"], "members": ["sync_members.py"], "law": ["sync_law.py"]}


def atlas_imports(entry: Path) -> set[str]:
    """Repository paths of every scripts/atlas module reachable from entry through imports of scripts modules."""
    seen, todo, found = set(), [entry], set()
    while todo:
        path = todo.pop()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                parts = name.split(".")
                for target in (SCRIPTS.joinpath(*parts).with_suffix(".py"), SCRIPTS.joinpath(*parts, "__init__.py")):
                    if target.exists():
                        todo.append(target)
                        if parts[0] == "atlas":
                            found.add(target.relative_to(ROOT).as_posix())
    return found


def script_imports(entry: Path) -> set[str]:
    """Repository paths of every scripts module (top level or atlas) reachable from entry, entry included."""
    seen, todo = set(), [entry]
    while todo:
        path = todo.pop()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                parts = name.split(".")
                for i in range(1, len(parts) + 1):
                    for target in (SCRIPTS.joinpath(*parts[:i]).with_suffix(".py"),
                                   SCRIPTS.joinpath(*parts[:i], "__init__.py")):
                        if target.exists():
                            todo.append(target)
    return {p.relative_to(ROOT).as_posix() for p in seen}


class JobInputsCoverAtlasTest(unittest.TestCase):
    def test_every_imported_atlas_module_reruns_its_job(self):
        for job, entries in ENTRIES.items():
            for entry in entries:
                for module in sorted(atlas_imports(SCRIPTS / entry)):
                    with self.subTest(job=job, module=module):
                        self.assertIn(job, deploy.jobs_for([module]))

    def test_every_imported_scripts_module_reruns_its_job(self):
        # Not only atlas: the data job also loads pages.py, page_head.py and law_context.py, which JOB_INPUTS missed.
        for job, entries in ENTRIES.items():
            for entry in entries:
                for module in sorted(script_imports(SCRIPTS / entry)):
                    with self.subTest(job=job, module=module):
                        self.assertIn(job, deploy.jobs_for([module]))

    def test_the_members_job_imports_atlas_now(self):
        # Guards the check itself: sync_members.py is a shim over atlas/members.py, so it must find that module.
        self.assertIn("scripts/atlas/members.py", atlas_imports(SCRIPTS / "sync_members.py"))


if __name__ == "__main__":
    unittest.main()
