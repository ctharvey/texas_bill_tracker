"""live/bills-app.json: the app's smaller snapshot, its write order and failure handling."""
import copy
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from atlas.sync import app_snapshot as app
import purge_cache
import sync_ftp

SNAPSHOTS = [ROOT / "data" / "bills.json", ROOT / "tests" / "e2e" / "fixtures" / "live" / "bills.json"]


def example_snapshot():
    return {
        "session": "90R", "generated_at": "2026-11-12T00:00:00Z", "data_mode": "official-ftp",
        "coverage_note": "test", "sources": [], "author_profiles": {},
        "bills": [{
            "id": "HB1", "number": "HB 1", "chamber": "House",
            "title": "Relating to water.", "caption": "Relating to water.", "author": "Men\u00e9ndez",
            "authors": ["Men\u00e9ndez"], "coauthors": [], "sponsors": [], "cosponsors": [],
            "subjects": [], "source_path": "/x/HB1.xml", "source_record": "record",
            "source_updated": "11/12/2026 8:00:00 AM",
            "text_versions": [{"code": "I", "name": "Introduced", "html": "ftp://example/HB1I.HTM"}],
        }],
    }


def run_main(out: Path, snapshot: dict, failures_file: Path) -> int:
    stats = {"listed": len(snapshot["bills"]), "transfer_errors": 0, "incomplete": False}
    argv = ["sync_ftp.py", "--out", str(out), "--failures-file", str(failures_file)]
    with mock.patch.object(sys, "argv", argv), mock.patch.object(sync_ftp.ftplib, "FTP"), \
            mock.patch.object(sync_ftp, "synchronize", lambda *a: (snapshot, stats)), \
            mock.patch.object(sync_ftp, "sync_history", lambda *a: {}), \
            mock.patch.object(sync_ftp, "sync_texts", lambda *a: {}), \
            mock.patch.object(sync_ftp, "sync_documents", lambda *a: {}), \
            mock.patch.object(sync_ftp, "sync_witnesses", lambda *a: {}), \
            mock.patch("builtins.print"):
        return sync_ftp.main()


class AppSnapshotShapeTests(unittest.TestCase):
    def test_omits_provenance_repeated_caption_and_non_https_links(self):
        snapshot = example_snapshot()
        small = app.app_snapshot(snapshot)
        bill = small["bills"][0]
        for field in ("source_path", "source_record", "source_updated", "caption", "html"):
            self.assertNotIn(field, bill)
        self.assertEqual(bill["text_versions"], [{"code": "I", "name": "Introduced"}])
        for field in ("coauthors", "sponsors", "cosponsors", "subjects"):
            self.assertEqual(bill[field], [])
        self.assertEqual(small["session"], "90R")
        self.assertEqual(small["author_profiles"], {})

    def test_keeps_https_links_and_a_caption_that_differs_from_title(self):
        snapshot = example_snapshot()
        bill = snapshot["bills"][0]
        bill["caption"] = "A different official caption."
        bill["description"] = "Another description."
        bill["text_versions"] = [
            {"code": "I", "name": "Introduced", "html": "https://example/HB1I.HTM"},
            {"code": "H", "name": "Committee Report", "html": "http://example/HB1H.HTM"},
        ]
        small = app.app_snapshot(snapshot)["bills"][0]
        self.assertEqual(small["caption"], "A different official caption.")
        self.assertEqual(small["text_versions"], [
            {"code": "I", "name": "Introduced", "html": "https://example/HB1I.HTM"},
            {"code": "H", "name": "Committee Report"},
        ])

    def test_keeps_caption_when_a_description_would_replace_it(self):
        snapshot = example_snapshot()
        bill = snapshot["bills"][0]
        bill["description"] = "Different from the caption."
        small = app.app_snapshot(snapshot)["bills"][0]
        self.assertEqual(small["caption"], "Relating to water.")

    def test_does_not_mutate_the_snapshot(self):
        snapshot = example_snapshot()
        before = copy.deepcopy(snapshot)
        app.dumps(snapshot)
        self.assertEqual(snapshot, before)

    def test_real_snapshots_shrink_without_breaking_the_bill_order(self):
        for path in SNAPSHOTS:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            before = copy.deepcopy(snapshot)
            small = app.app_snapshot(snapshot)
            self.assertEqual(snapshot, before, path)
            self.assertEqual([b["id"] for b in small["bills"]], [b["id"] for b in snapshot["bills"]])
            for full, slim in zip(snapshot["bills"], small["bills"]):
                for field in ("source_path", "source_record", "source_updated"):
                    if field in full:
                        self.assertNotIn(field, slim)
                if "caption" in full and full["caption"] == full.get("title"):
                    self.assertNotIn("caption", slim)
                for field in ("coauthors", "sponsors", "cosponsors", "subjects"):
                    if full.get(field) == []:
                        self.assertEqual(slim.get(field), [])
                for full_version, slim_version in zip(full.get("text_versions", []), slim.get("text_versions", [])):
                    self.assertEqual("html" in slim_version, str(full_version.get("html", "")).startswith("https://"))
                    if "html" in slim_version:
                        self.assertEqual(slim_version["html"], full_version["html"])
            self.assertEqual(app.dumps(snapshot),
                             json.dumps(small, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.assertNotIn("\n", app.dumps(snapshot)[:-1])


class AppSnapshotWriteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = Path(self.folder.name)
        self.out = self.base / "bills.json"
        self.app = self.base / "bills-app.json"
        self.failures = self.base / "failures"

    def expected_full_bytes(self, snapshot):
        # The bytes today's writer produces (Path.write_text preserves the platform's line endings).
        expected = self.base / "expected.json"
        expected.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return expected.read_bytes()

    def test_writes_bills_app_after_bills_json_and_keeps_bills_bytes_unchanged(self):
        snapshot = example_snapshot()
        self.out.write_text('{"bills": []}\n', encoding="utf-8")
        self.app.write_text('{"old": true}\n', encoding="utf-8")
        self.assertEqual(run_main(self.out, snapshot, self.failures), 0)
        self.assertEqual(self.out.read_bytes(), self.expected_full_bytes(snapshot))
        self.assertEqual(self.app.read_text(encoding="utf-8"), app.dumps(snapshot))

    def test_old_app_is_deleted_before_bills_json_is_replaced(self):
        snapshot = example_snapshot()
        self.out.write_text('{"bills": []}\n', encoding="utf-8")
        self.app.write_text('{"old": true}\n', encoding="utf-8")
        missing = []
        real_replace = os.replace

        def replace(source, target):
            if Path(target) == self.out:
                missing.append(not self.app.exists())
            return real_replace(source, target)

        with mock.patch.object(sync_ftp.os, "replace", replace):
            self.assertEqual(run_main(self.out, snapshot, self.failures), 0)
        self.assertEqual(missing, [True])
        self.assertTrue(self.app.is_file())

    def test_write_failure_removes_old_app_and_records_a_failure(self):
        snapshot = example_snapshot()
        self.out.write_text('{"bills": []}\n', encoding="utf-8")
        self.app.write_text('{"old": true}\n', encoding="utf-8")
        with mock.patch.object(sync_ftp, "write_app_snapshot", side_effect=OSError("disk full")):
            self.assertEqual(run_main(self.out, snapshot, self.failures), 0)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.out.read_bytes(), self.expected_full_bytes(snapshot))
        self.assertEqual(self.failures.read_text(encoding="utf-8").splitlines(), ["bills-app: disk full"])

    def test_serialization_failure_is_a_write_failure(self):
        snapshot = example_snapshot()
        self.out.write_text('{"bills": []}\n', encoding="utf-8")
        self.app.write_text('{"old": true}\n', encoding="utf-8")
        with mock.patch.object(app, "dumps", side_effect=TypeError("not JSON serializable")):
            self.assertEqual(run_main(self.out, snapshot, self.failures), 0)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.out.read_bytes(), self.expected_full_bytes(snapshot))
        self.assertEqual(self.failures.read_text(encoding="utf-8").splitlines(),
                         ["bills-app: not JSON serializable"])

    def test_written_app_matches_the_shared_file_permissions(self):
        reference = self.base / "bills.json"
        reference.write_text("{}", encoding="utf-8")
        if os.name == "posix":
            os.chmod(reference, 0o640)
        target = self.base / "bills-app.json"
        app.write_app_snapshot(target, example_snapshot(), reference)
        self.assertEqual(target.stat().st_uid, reference.stat().st_uid)
        self.assertEqual(target.stat().st_gid, reference.stat().st_gid)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_dumps_does_not_change_the_snapshot(self):
        snapshot = example_snapshot()
        before = copy.deepcopy(snapshot)
        app.write_app_snapshot(self.app, snapshot, self.out)
        self.assertEqual(snapshot, before)


class PurgePathTest(unittest.TestCase):
    def test_bills_app_is_purged_with_the_data_run_files(self):
        self.assertIn("bills-app.json", purge_cache.PATHS)
        self.assertIn("billatlas.org/live/bills-app.json", purge_cache.PREFIXES)


if __name__ == "__main__":
    unittest.main()
