"""scripts/agency_rerun_candidates.py: which stored reviews name a body added after their agency list edition."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import agency_rerun_candidates as rerun  # noqa: E402


def review(agencies, edition=None):
    out = {"result": {"agencies": agencies}}
    if edition is not None:
        out["agency_edition"] = edition
    return out


class CandidateTests(unittest.TestCase):
    def test_lists_reviews_naming_a_later_body_without_an_id(self):
        uil = {"name": "University Interscholastic League", "registry_id": None}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "reviews"
            folder.mkdir()
            for bill, body in {"HB1": review([uil]),  # made before editions
                               "HB2": review([uil], edition=2),  # already reviewed with the body listed
                               "HB3": review([{**uil, "registry_id": "uil"}]),  # placed already
                               "HB4": review([{"name": "Texas Redistricting Commission", "registry_id": "null"}]),
                               "HB5": review([{"name": "Lower Colorado River Authority", "registry_id": "null"},
                                              {"name": "Texas Education Agency", "registry_id": None}]),
                               "notes": review([uil])}.items():
                (folder / (bill + ".json")).write_text(json.dumps(body), "utf-8")
            self.assertEqual(rerun.candidates(Path(directory)), {
                "HB1": ["University Interscholastic League"], "HB5": ["Lower Colorado River Authority"]})
            out = io.StringIO()
            with patch.object(sys, "argv", ["x", "--cache-dir", directory]), contextlib.redirect_stdout(out):
                rerun.main()
            self.assertEqual(out.getvalue().splitlines()[-2:], ["2 bills", "--bill-id HB1 --bill-id HB5"])


if __name__ == "__main__":
    unittest.main()
