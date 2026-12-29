import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fetch_captions  # noqa: E402

OUT = "/tmp/captions-out"


def report(**overrides):
    data = {"complete": [], "partial": [], "missing": [], "failed": [], "refused": [],
            "no_captions": [], "unfinished": [], "kept": [], "errors": [], "gave_up": [],
            "blocked": None, "stopped": None, "skipped_until": None, "stuck": [],
            "no_log": None, "notices": [], "alert": False, "requests": 0}
    data.update(overrides)
    return data


class CaptionsCliTest(unittest.TestCase):

    def run_main(self, argv=None, result=None, error=None):
        argv = ["--out", OUT] if argv is None else argv
        with mock.patch.object(fetch_captions, "collect", return_value=result,
                               side_effect=error) as patch:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = fetch_captions.main(argv)
        return code, out.getvalue(), err.getvalue(), patch

    def test_nothing_to_do(self):
        code, out, _, _ = self.run_main(result=report())
        self.assertEqual(code, 0)
        self.assertIn("captions: nothing to do", out)

    def test_complete(self):
        code, out, _, _ = self.run_main(result=report(complete=["1", "2"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: complete: 1, 2", out.splitlines())

    def test_partial_budget(self):
        code, out, _, _ = self.run_main(result=report(partial=["7"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: partial: 7", out.splitlines())

    def test_no_captions(self):
        code, out, _, _ = self.run_main(result=report(no_captions=["8"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: no_captions: 8", out.splitlines())

    def test_unfinished(self):
        code, out, _, _ = self.run_main(result=report(unfinished=["9"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: unfinished: 9", out.splitlines())

    def test_missing_will_be_retried(self):
        code, out, _, _ = self.run_main(result=report(missing=["3"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: missing: 3", out.splitlines())

    def test_failed_will_be_retried(self):
        code, out, _, _ = self.run_main(result=report(failed=["4"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: failed: 4", out.splitlines())

    def test_busy(self):
        code, out, _, _ = self.run_main(result={"busy": True})
        self.assertEqual(code, 0)
        self.assertIn("captions: busy", out.splitlines())

    def test_skipped_while_blocked(self):
        stamp = "2026-10-11T12:00:00Z"
        code, out, _, _ = self.run_main(result=report(skipped_until=stamp))
        self.assertEqual(code, 0)
        self.assertIn(f"captions: skipped while blocked until {stamp}", out.splitlines())

    def test_newly_blocked(self):
        code, out, _, _ = self.run_main(
            result=report(blocked="HTTP 429 from url", alert=True))
        self.assertEqual(code, 1)
        self.assertIn("captions: blocked: HTTP 429 from url", out.splitlines())

    def test_blocked_without_an_alert(self):
        code, out, _, _ = self.run_main(
            result=report(blocked="HTTP 429 from url", alert=False))
        self.assertEqual(code, 0)
        self.assertIn("captions: blocked: HTTP 429 from url", out.splitlines())

    def test_stopped_by_failures(self):
        code, out, _, _ = self.run_main(result=report(stopped="failures", alert=True))
        self.assertEqual(code, 1)
        self.assertIn("captions: stopped by failures", out.splitlines())

    def test_stopped_without_an_alert(self):
        code, out, _, _ = self.run_main(result=report(stopped="failures"))
        self.assertEqual(code, 0)
        self.assertIn("captions: stopped by failures", out.splitlines())

    def test_stuck(self):
        code, out, _, _ = self.run_main(
            result=report(failed=["5"], stuck=["5"], alert=True))
        self.assertEqual(code, 1)
        self.assertIn("captions: stuck: 5", out.splitlines())

    def test_stuck_without_an_alert(self):
        code, out, _, _ = self.run_main(result=report(failed=["5"], stuck=["5"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: stuck: 5", out.splitlines())

    def test_alert_exits_one(self):
        code, out, _, _ = self.run_main(result=report(failed=["4"], alert=True))
        self.assertEqual(code, 1)
        self.assertIn("captions: failed: 4", out.splitlines())

    def test_notices_are_printed(self):
        notices = ["2026-10-10T12:00:00Z 5: stuck", "stopped by failures"]
        code, out, _, _ = self.run_main(result=report(notices=notices, alert=True))
        self.assertEqual(code, 1)
        for notice in notices:
            self.assertIn(f"captions: notice: {notice}", out.splitlines())

    def test_refused_errors_gave_up_and_kept_lines(self):
        report_data = report(refused=["6"], gave_up=["7"], kept=["8"],
                             errors=["9: unexpected error: OSError: disk full"])
        code, out, _, _ = self.run_main(result=report_data)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("captions: refused: 6", lines)
        self.assertIn("captions: gave_up: 7", lines)
        self.assertIn("captions: kept: 8", lines)
        self.assertIn("captions: errors: 9: unexpected error: OSError: disk full", lines)
        self.assertNotIn("captions: nothing to do", lines)

    def test_no_log_alone_exits_zero(self):
        code, out, _, _ = self.run_main(result=report(no_log="/tmp/90R.json"))
        self.assertEqual(code, 0)
        self.assertIn("captions: no_log: /tmp/90R.json", out.splitlines())
        self.assertNotIn("captions: nothing to do", out.splitlines())

    def test_notices_without_outcomes_still_print(self):
        code, out, _, _ = self.run_main(
            result=report(notices=["2026-10-10T12:00:00Z 5: stuck"]))
        self.assertEqual(code, 0)
        self.assertIn("captions: notice: 2026-10-10T12:00:00Z 5: stuck", out.splitlines())
        self.assertNotIn("captions: nothing to do", out.splitlines())

    def test_runtime_error(self):
        code, _, err, _ = self.run_main(error=RuntimeError("unreadable hearing log"))
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines(), ["captions: unreadable hearing log"])

    def test_os_error(self):
        code, _, err, _ = self.run_main(error=OSError("no space left"))
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines(), ["captions: no space left"])

    def test_other_exception_prints_traceback(self):
        code, _, err, _ = self.run_main(error=ValueError("boom"))
        self.assertEqual(code, 1)
        self.assertIn("Traceback (most recent call last)", err)
        self.assertIn("ValueError: boom", err)

    def test_default_arguments(self):
        _, _, _, patch = self.run_main(result=report())
        patch.assert_called_once_with(
            "/var/www/html/texas-bill-atlas/live/hearings/90R.json", OUT,
            budget_seconds=3000, vids=None)

    def test_repeated_vid(self):
        argv = ["--out", OUT, "--vid", "1", "--vid", "22859"]
        _, _, _, patch = self.run_main(argv=argv, result=report())
        patch.assert_called_once_with(
            fetch_captions.DEFAULT_LOG, OUT, budget_seconds=3000, vids=["1", "22859"])

    def test_minutes_to_seconds(self):
        argv = ["--out", OUT, "--minutes", "1.5"]
        _, _, _, patch = self.run_main(argv=argv, result=report())
        patch.assert_called_once_with(
            fetch_captions.DEFAULT_LOG, OUT, budget_seconds=90.0, vids=None)

    def test_invalid_vid(self):
        for value in ("abc", "1234567890", "12.3", ""):
            with self.subTest(value=value):
                with mock.patch.object(fetch_captions, "collect") as patch:
                    with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                        fetch_captions.main(["--out", OUT, "--vid", value])
                    patch.assert_not_called()

    def test_invalid_minutes(self):
        for value in ("0", "-1", "nan", "inf", "-inf", "abc"):
            with self.subTest(value=value):
                with mock.patch.object(fetch_captions, "collect") as patch:
                    with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                        fetch_captions.main(["--out", OUT, "--minutes", value])
                    patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
