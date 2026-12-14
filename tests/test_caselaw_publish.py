"""Caselaw publish: validation, atomic publication, withdrawal, pruning, and the CLI."""
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import build_caselaw_index as bci
import purge_cache
import test_caselaw_index as tci
from atlas.caselaw import publish as publisher

NOW = 1_700_000_000.0
LAW_KEYS = ["PE 12.42", "CR 38.22"]
CORPUS_A = "united-states-texas-caselaw"
SHA_A = "f29ae865ae7f5043351600b014db071409dad965"
CORPUS_B = "united-states-texas-appellate-caselaw"
SHA_B = "0b2f1e69d0ddf5e82f14b1408053e5d4b4fd63fb"


def _flip_case_name_byte(bundle_dir):
    """Flip one byte inside a section's case name: parseable JSON, wrong checksum."""
    section = sorted((Path(bundle_dir) / "sections").glob("*.json"))[0]
    data = bytearray(section.read_bytes())
    marker = data.index(b'"case_name":"') + len(b'"case_name":"')
    data[marker] ^= 0x01
    section.write_bytes(bytes(data))
    return section


class PublishCaselawTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.snapshot = tci._make_snapshot(self.base / "snapshot", LAW_KEYS)
        self.live = self.base / "live"
        self.law = self.live / "law"
        self.pub = self.live / "caselaw"
        self.input_dir = self.base / "input"
        self.bundles = self.input_dir / "bundles"
        shutil.copytree(self.snapshot, self.law)
        self.corpus_a = self.base / "corpus-a"
        self.corpus_b = self.base / "corpus-b"
        self.corpus_a.mkdir(parents=True)
        self.corpus_b.mkdir(parents=True)
        self._add_decision(self.corpus_a, "111 S.W.3d 111")
        self._add_decision(self.corpus_b, "999 S.W.3d 999", body="The court affirmed the judgment.")

    def _add_decision(self, corpus_dir, citation, *, body=None):
        corpus_dir = Path(corpus_dir)
        decisions = corpus_dir / "decisions"
        index = len(list(decisions.rglob("*.md"))) if decisions.is_dir() else 0
        prefix = corpus_dir.name
        return tci._write_decision(
            corpus_dir, tci.SUPREME_DIR, 2010, f"{prefix}-{index:02d}.md",
            case_name=f"Case {prefix} {index} v. State",
            body=body if body is not None else tci.PE_12_42_BODY,
            citations=(citation,), decided="2010-05-04")

    def _build(self):
        for corpus_dir in (self.corpus_a, self.corpus_b):
            rels = sorted(path.relative_to(corpus_dir).as_posix()
                          for path in (corpus_dir / "decisions").rglob("*.md"))
            tci._write_corpus_meta(corpus_dir, rels)
        specs = [tci._make_spec(CORPUS_A, self.corpus_a, SHA_A),
                 tci._make_spec(CORPUS_B, self.corpus_b, SHA_B)]
        return bci.build_bundle(specs, self.snapshot, self.bundles, workers=1)

    def _activate(self, release_id):
        (self.input_dir / "active").parent.mkdir(parents=True, exist_ok=True)
        (self.input_dir / "active").write_text(release_id + "\n", encoding="utf-8")

    def _publish(self, now=NOW, **kwargs):
        return publisher.publish(self.input_dir, self.live, now=now, **kwargs)

    def _status(self):
        return json.loads((self.pub / "status.json").read_text(encoding="utf-8"))

    def _index_id(self):
        return json.loads((self.pub / "index.json").read_bytes().decode("utf-8"))["release_id"]

    def _release_names(self):
        releases = self.pub / "releases"
        if not releases.is_dir():
            return []
        return sorted(entry.name for entry in releases.iterdir())

    def _mtimes(self):
        return {path.relative_to(self.pub).as_posix(): path.stat().st_mtime_ns
                for path in sorted(self.pub.rglob("*")) if path.is_file()}

    def test_01_first_publish_is_verbatim_and_second_is_a_noop(self):
        built = self._build()
        self._activate(built.release_id)
        first = self._publish()
        self.assertEqual(first.state, "active")
        self.assertEqual(first.release_id, built.release_id)
        self.assertTrue(first.changed)
        self.assertFalse(first.failure)
        bundle = Path(built.bundle_dir)
        self.assertEqual((self.pub / "index.json").read_bytes(), (bundle / "index.json").read_bytes())
        release_dir = self.pub / "releases" / built.release_id
        published = {path.relative_to(release_dir).as_posix(): path.read_bytes()
                     for path in sorted(release_dir.rglob("*")) if path.is_file()}
        expected = {rel: data for rel, data in tci._bundle_bytes(bundle).items() if rel != "index.json"}
        self.assertEqual(published, expected)
        status = self._status()
        self.assertEqual(status["state"], "active")
        self.assertEqual(status["active_release"], built.release_id)
        self.assertEqual(status["pointer"], built.release_id)
        self.assertIsNone(status["error"])
        self.assertEqual(status["superseded"], {})

        before = self._mtimes()
        second = self._publish(now=NOW + 30)
        self.assertEqual(second.state, "active")
        self.assertFalse(second.changed)
        self.assertFalse(second.failure)
        self.assertEqual(self._mtimes(), before)

    def test_02_replacement_keeps_old_release_until_retention(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish(now=NOW)
        self._add_decision(self.corpus_a, "222 S.W.3d 222")
        second = self._build()
        self.assertNotEqual(second.release_id, first.release_id)
        self._activate(second.release_id)
        replacement = self._publish(now=NOW + 60)
        self.assertEqual(replacement.state, "active")
        self.assertEqual(replacement.release_id, second.release_id)
        self.assertTrue(replacement.changed)
        self.assertEqual(self._index_id(), second.release_id)
        self.assertTrue((self.pub / "releases" / first.release_id).is_dir())
        stamp = dt.datetime.fromtimestamp(NOW + 60, dt.timezone.utc).isoformat()
        status = self._status()
        self.assertEqual(status["superseded"], {first.release_id: stamp})
        self.assertEqual(status["active_release"], second.release_id)

        later = self._publish(now=NOW + 60 + publisher.RETENTION_SECONDS)
        self.assertTrue(later.changed)
        self.assertFalse((self.pub / "releases" / first.release_id).exists())
        self.assertTrue((self.pub / "releases" / second.release_id).is_dir())
        self.assertNotIn(first.release_id, self._status()["superseded"])

    def test_03a_flipped_section_byte_withdraws(self):
        built = self._build()
        _flip_case_name_byte(built.bundle_dir)
        problems = publisher.validate_bundle(built.bundle_dir, built.release_id)
        self.assertTrue(any("sha256" in problem for problem in problems))
        self._activate(built.release_id)
        outcome = self._publish()
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])
        self.assertEqual(self._status()["state"], "error_withdrawn")

    def test_03b_extra_section_file_withdraws(self):
        built = self._build()
        bundle = Path(built.bundle_dir)
        (bundle / "sections" / "ZZ-9.9.json").write_text('{"format": "texas-bill-caselaw-v1"}',
                                                         encoding="utf-8")
        self.assertTrue(publisher.validate_bundle(bundle, built.release_id))
        self._activate(built.release_id)
        outcome = self._publish()
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_03c_wrong_corpus_pin_withdraws(self):
        built = self._build()
        self._activate(built.release_id)
        outcome = self._publish(expected_corpora=(("some-other-corpus", "c" * 40),))
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertTrue(outcome.failure)
        self.assertIn("corpora", outcome.message)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_03d_missing_bundle_withdraws(self):
        self._activate("0123456789abcdef")
        outcome = self._publish()
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertTrue(outcome.failure)
        self.assertIn("index.json", outcome.message)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_03e_malformed_pointer_withdraws(self):
        self._activate("../../law")
        outcome = self._publish()
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertIn("pointer", outcome.message)
        self.assertTrue(self.law.is_dir())
        self.assertEqual(self._release_names(), [])

    def test_04_corrupt_new_bundle_keeps_compatible_public_release(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        self._add_decision(self.corpus_a, "222 S.W.3d 222")
        second = self._build()
        _flip_case_name_byte(second.bundle_dir)
        self._activate(second.release_id)
        outcome = self._publish(now=NOW + 60)
        self.assertEqual(outcome.state, "error_kept")
        self.assertTrue(outcome.failure)
        self.assertEqual(self._index_id(), first.release_id)
        self.assertTrue(publisher.public_intact(self.pub, first.release_id))
        for rel, data in tci._bundle_bytes(Path(first.bundle_dir)).items():
            if rel == "index.json":
                self.assertEqual((self.pub / "index.json").read_bytes(), data)
            else:
                self.assertEqual((self.pub / "releases" / first.release_id / rel).read_bytes(), data)
        status = self._status()
        self.assertEqual(status["state"], "error_kept")
        self.assertEqual(status["error"], outcome.message)
        self.assertEqual(status["active_release"], first.release_id)

    def test_05_corrupt_new_bundle_with_changed_law_withdraws(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        with (self.law / "PE" / "index.json").open("ab") as handle:
            handle.write(b" ")
        self._add_decision(self.corpus_a, "222 S.W.3d 222")
        second = self._build()
        _flip_case_name_byte(second.bundle_dir)
        self._activate(second.release_id)
        outcome = self._publish(now=NOW + 60)
        self.assertEqual(outcome.state, "error_withdrawn")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_06a_law_mismatch_on_a_valid_bundle_publishes_nothing(self):
        built = self._build()
        with (self.law / "CR" / "index.json").open("ab") as handle:
            handle.write(b" ")
        self._activate(built.release_id)
        outcome = self._publish()
        self.assertEqual(outcome.state, "law_mismatch")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_06b_law_change_withdraws_the_public_release(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        with (self.law / "PE" / "index.json").open("ab") as handle:
            handle.write(b" ")
        outcome = self._publish(now=NOW + 60)
        self.assertEqual(outcome.state, "law_mismatch")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])
        self.assertEqual(self._status()["state"], "law_mismatch")

    def test_07_law_change_during_publish_withdraws(self):
        built = self._build()
        self._activate(built.release_id)
        live_sha = publisher.law_sha256(self.law)
        with unittest.mock.patch.object(publisher, "law_sha256",
                                        side_effect=[live_sha, "f" * 64]):
            outcome = self._publish()
        self.assertEqual(outcome.state, "law_mismatch")
        self.assertTrue(outcome.failure)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])

    def test_08_interrupted_publish_leaves_the_old_release_intact(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        self._add_decision(self.corpus_a, "222 S.W.3d 222")
        second = self._build()
        self._activate(second.release_id)
        index_path = self.pub / "index.json"
        real_replace = os.replace

        def failing_replace(src, dst, *args, **kwargs):
            if Path(dst) == index_path:
                raise OSError("simulated crash while swapping the public index")
            return real_replace(src, dst, *args, **kwargs)

        with unittest.mock.patch.object(publisher.os, "replace", side_effect=failing_replace):
            with self.assertRaises(OSError):
                publisher.publish(self.input_dir, self.live, now=NOW + 60)
        self.assertEqual(self._index_id(), first.release_id)
        self.assertTrue(publisher.public_intact(self.pub, first.release_id))

        outcome = self._publish(now=NOW + 120)
        self.assertEqual(outcome.state, "active")
        self.assertEqual(outcome.release_id, second.release_id)
        self.assertEqual(self._index_id(), second.release_id)
        self.assertEqual([name for name in self._release_names() if name.startswith(".staging-")], [])
        self.assertEqual([path.name for path in self.pub.glob(".index-*.tmp")], [])

    def test_09_disable_withdraws_and_leaves_siblings_alone(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        statutes = self.live / "statutes" / "index.json"
        statutes.parent.mkdir(parents=True)
        statutes.write_text('{"statute": true}', encoding="utf-8")
        (self.input_dir / "active").unlink()
        outcome = self._publish(now=NOW + 60)
        self.assertEqual(outcome.state, "disabled")
        self.assertFalse(outcome.failure)
        self.assertTrue(outcome.changed)
        self.assertFalse((self.pub / "index.json").exists())
        self.assertEqual(self._release_names(), [])
        self.assertTrue(statutes.exists())
        self.assertEqual(self._status()["state"], "disabled")

        shutil.rmtree(self.pub)
        untouched = self._publish(now=NOW + 120)
        self.assertEqual(untouched.state, "disabled")
        self.assertFalse(untouched.changed)
        self.assertFalse((self.live / "caselaw").exists())

    def test_10_withdrawal_is_visible_to_the_purge_cache(self):
        first = self._build()
        self._activate(first.release_id)
        self._publish()
        self.assertIn("caselaw/", purge_cache.PATHS)
        before = purge_cache.fingerprint(self.live)
        (self.input_dir / "active").unlink()
        self._publish(now=NOW + 60)
        after = purge_cache.fingerprint(self.live)
        changed = purge_cache.changed(before, after)
        self.assertTrue(changed)
        self.assertTrue(all(path.startswith("caselaw/") for path in changed), changed)
        self.assertIn("caselaw/index.json", changed)
        self.assertTrue(any("/sections/" in path for path in changed), changed)

    def test_11_matches_the_builder_on_the_fixture(self):
        built = self._build()
        bundle = Path(built.bundle_dir)
        index_doc = json.loads((bundle / "index.json").read_text(encoding="utf-8"))
        section_docs = {path.name: json.loads(path.read_text(encoding="utf-8"))
                        for path in sorted((bundle / "sections").glob("*.json"))}
        self.assertEqual(publisher.compute_release_id(index_doc, section_docs),
                         bci.compute_release_id(index_doc, section_docs))
        self.assertEqual(publisher.compute_release_id(index_doc, section_docs), built.release_id)
        pairs = [(code, (self.snapshot / code / "index.json").read_bytes()) for code in publisher.LAW_CODES]
        self.assertEqual(publisher.law_sha256(self.law), bci._snapshot_sha256(pairs))
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(publisher.law_sha256(self.law), manifest["law_snapshot"]["sha256"])

    def test_12_run_for_feeds(self):
        self.assertIsNone(publisher.run_for_feeds(self.input_dir, self.live))
        built = self._build()
        self._activate(built.release_id)
        self.assertEqual(publisher.run_for_feeds(self.input_dir, self.live, now=NOW),
                         f"Caselaw: active {built.release_id}: published")
        self.assertIsNone(publisher.run_for_feeds(self.input_dir, self.live, now=NOW + 1))
        with unittest.mock.patch.object(publisher, "publish", side_effect=OSError("disk full")):
            self.assertEqual(publisher.run_for_feeds(self.input_dir, self.live),
                             "Caselaw: failed: OSError: disk full")

    def test_13_cli(self):
        first = self._build()
        self._add_decision(self.corpus_a, "222 S.W.3d 222")
        second = self._build()
        _flip_case_name_byte(second.bundle_dir)

        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publisher.main(["validate", str(second.bundle_dir)]), 1)
        self.assertIn("problem:", output.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(publisher.main(["validate", str(first.bundle_dir)]), 0)

        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publisher.main(["activate", "--input", str(self.input_dir),
                                             second.release_id]), 1)
        self.assertIn("problem:", output.getvalue())
        self.assertFalse((self.input_dir / "active").exists())

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(publisher.main(["activate", "--input", str(self.input_dir),
                                             first.release_id]), 0)
        self.assertTrue((self.input_dir / "active").exists())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publisher.main(["publish", "--input", str(self.input_dir),
                                             "--live", str(self.live)]), 0)
        self.assertIn(f"Caselaw: active {first.release_id}", output.getvalue())
        self.assertEqual(self._index_id(), first.release_id)


if __name__ == "__main__":
    unittest.main()
