"""The stale-data alert: checks, state transitions, batching, timeouts and secret-safe errors."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import daily_check as dc  # noqa: E402
import stale_check as sc  # noqa: E402

UTC = timezone.utc
NOW = datetime(2026, 11, 19, 16, 0, tzinfo=UTC)
WEBHOOK = "https://example.invalid/webhook/secret-token"


class FakeResponse:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def getcode(self):
        return self.status

    def read(self):
        return b""


class FakeOpener:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.calls = []

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        result = self.results.pop(0) if self.results else 200
        if isinstance(result, BaseException):
            raise result
        return FakeResponse(result)


def iso(now, hours):
    return (now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def write_live(live, now, *, bill_age=0.5, review_age=0.5, members_age=1.0,
               snapshot_age=0.5, agent_age=0.5, limit_reached_on=None):
    live = Path(live)
    (live / "luna").mkdir(parents=True, exist_ok=True)
    (live / "agent" / "data").mkdir(parents=True, exist_ok=True)
    luna = {"updated_at": iso(now, review_age)}
    if limit_reached_on is not None:
        luna["limit_reached_on"] = limit_reached_on
    files = {
        "sync-status.json": {"checked_at": iso(now, bill_age)},
        "luna/status.json": luna,
        "members.json": {"generated_at": iso(now, members_age)},
        "bills.json": {"generated_at": iso(now, snapshot_age)},
        "agent/data/bills.json": {"bill_data_as_of": iso(now, agent_age)},
    }
    for relative, data in files.items():
        (live / relative).write_text(json.dumps(data), encoding="utf-8")


def systemctl_runner(now, rows=None, raises=None, code=0):
    rows = rows or {}
    default_stamp = int((now - timedelta(minutes=5)).timestamp())

    def run(args, **kwargs):
        if raises is not None:
            raise raises
        unit = args[-1]
        row = rows.get(unit, {"ActiveState": "active", "LastTriggerUSec": f"@{default_stamp}"})
        stdout = "\n".join(f"{key}={value}" for key, value in row.items())
        return subprocess.CompletedProcess(args, code, stdout=stdout, stderr="")

    return run


def request_body(request):
    return json.loads(request.data.decode("utf-8"))


class StaleTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_script(self, *, now=NOW, live=None, state_dir=None, env=None, argv=None,
                   opener=None, systemctl=None, name="case"):
        base = self.root / name
        live = Path(live) if live is not None else base / "live"
        state_dir = Path(state_dir) if state_dir is not None else base / "state"
        opener = opener if opener is not None else FakeOpener()
        systemctl = systemctl if systemctl is not None else systemctl_runner(now)
        env = {"ALERT_WEBHOOK_URL": WEBHOOK} if env is None else env
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sc.main(argv or [], environ=env, now=now, live=live, state_dir=state_dir,
                           opener=opener, systemctl_runner=systemctl)
        return code, out.getvalue(), opener, state_dir / sc.STATE_FILE_NAME

    def fresh(self, name="case", **kwargs):
        base = self.root / name
        live = base / "live"
        write_live(live, NOW, **kwargs)
        return live


class ConstantAndCoverageTests(StaleTestCase):
    def test_limits_match_daily_check(self):
        self.assertEqual(sc.RUN_MAX_AGE_HOURS, dc.RUN_MAX_AGE_HOURS)
        self.assertEqual(sc.MAX_AGE_HOURS["members"], dc.MAX_AGE_HOURS["members"])
        self.assertEqual(sc.AGENT_MAX_LAG_HOURS, dc.AGENT_MAX_LAG_HOURS)
        self.assertEqual(sc.MEMBERS_MAX_AGE_HOURS, 30)

    def test_every_scripts_timer_is_covered(self):
        found = {path.name for path in (ROOT / "scripts").glob("texas-bill-*.timer")}
        found.discard("texas-bill-stale.timer")
        self.assertTrue(found)
        self.assertEqual(found - set(sc.TIMERS), set())
        self.assertIn("texas-bill-atlas-sync-backup.timer", sc.TIMERS)
        self.assertIsNone(sc.TIMERS["texas-bill-review.timer"])

    def test_chicago_day_boundary(self):
        self.assertEqual(sc.chicago_today(datetime(2026, 7, 1, 4, 30, tzinfo=UTC)), "2026-06-30")
        self.assertEqual(sc.chicago_today(datetime(2026, 7, 1, 5, 30, tzinfo=UTC)), "2026-07-01")
        self.assertEqual(sc.chicago_today(datetime(2026, 1, 15, 5, 30, tzinfo=UTC)), "2026-01-14")


class TransitionTests(StaleTestCase):
    def test_alert_once_24h_reminder_and_one_recovery(self):
        live = self.root / "live"
        state_dir = self.root / "state"
        times = [NOW, NOW, NOW + timedelta(hours=23), NOW + timedelta(hours=24),
                 NOW + timedelta(hours=48), NOW + timedelta(hours=49), NOW + timedelta(hours=50)]
        posts = []
        for index, now in enumerate(times):
            if index <= 4:
                write_live(live, now, members_age=31)
            else:
                write_live(live, now)
            opener = FakeOpener()
            code, out, opener, state_path = self.run_script(
                now=now, live=live, state_dir=state_dir, opener=opener, name="run")
            self.assertEqual(code, 0, out)
            posts.append([request_body(request)["content"] for request, _ in opener.calls])
            if index in (0, 3, 4, 5):
                self.assertEqual(len(posts[index]), 1, posts[index])
            else:
                self.assertEqual(posts[index], [], posts[index])
        self.assertIn("Member roster", posts[0][0])
        self.assertIn("Still a problem:", posts[3][0])
        self.assertIn("Still a problem:", posts[4][0])
        self.assertIn("Recovered: members", posts[5][0])
        self.assertEqual(json.loads(state_path.read_text("utf-8"))["members"]["status"], "ok")

    def test_failed_post_then_success_repeats_without_losing(self):
        live = self.fresh(members_age=31)
        state_dir = self.root / "state"
        failure = urllib.error.HTTPError(WEBHOOK, 500, "Server Error", {}, io.BytesIO())
        opener = FakeOpener([failure])
        code, out, opener, state_path = self.run_script(live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 1)
        self.assertIn("HTTPError", out)
        self.assertIn("500", out)
        self.assertNotIn("example.invalid", out)
        self.assertFalse(state_path.exists())

        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(opener.calls), 1)
        self.assertIn("Member roster", request_body(opener.calls[0][0])["content"])
        self.assertTrue(state_path.exists())

        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(opener.calls, [])

    def test_crash_between_post_and_save_repeats_the_message(self):
        live = self.fresh(members_age=31)
        state_dir = self.root / "state"
        opener = FakeOpener()
        with mock.patch.object(sc, "save_state", side_effect=OSError("disk")):
            code, out, opener, state_path = self.run_script(
                live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 1)
        self.assertEqual(len(opener.calls), 1)
        self.assertIn("State save failed: OSError", out)
        self.assertFalse(state_path.exists())

        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(opener.calls), 1)
        self.assertIn("Member roster", request_body(opener.calls[0][0])["content"])
        self.assertEqual([p.name for p in state_dir.iterdir()], ["state.json"])

        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(opener.calls, [])

    def test_corrupt_or_wrong_shaped_state_counts_as_empty(self):
        corruptions = [
            "not json",
            "[]",
            "null",
            '"text"',
            '{"members": "bad"}',
            '{"members": {"status": "problem", "since": "x", "notified_at": "y"}}',
            '{"members": {"status": "ok"}}',
        ]
        for index, text in enumerate(corruptions):
            with self.subTest(text=text):
                live = self.root / f"live{index}"
                state_dir = self.root / f"state{index}"
                state_dir.mkdir()
                write_live(live, NOW, members_age=31)
                (state_dir / "state.json").write_text(text, encoding="utf-8")
                opener = FakeOpener()
                code, out, opener, state_path = self.run_script(
                    live=live, state_dir=state_dir, opener=opener)
                self.assertEqual(code, 0, out)
                self.assertEqual(len(opener.calls), 1)
                state = json.loads(state_path.read_text("utf-8"))
                self.assertEqual(state["members"]["status"], "problem")

    def test_no_webhook_needed_when_healthy_but_fails_when_something_to_say(self):
        live = self.fresh()
        code, out, opener, state_path = self.run_script(live=live, env={})
        self.assertEqual(code, 0)
        self.assertEqual(opener.calls, [])
        self.assertFalse(state_path.exists())

        live = self.fresh(name="stale", members_age=31)
        code, out, opener, state_path = self.run_script(live=live, env={})
        self.assertEqual(code, 1)
        self.assertIn("ALERT_WEBHOOK_URL", out)
        self.assertEqual(opener.calls, [])
        self.assertFalse(state_path.exists())

    def test_dry_run_prints_and_never_posts_or_saves(self):
        live = self.fresh(members_age=31)
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            live=live, argv=["--dry-run"], opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(opener.calls, [])
        self.assertFalse(state_path.exists())
        self.assertIn("Member roster", out)
        self.assertIn("WOULD POST:", out)
        self.assertNotIn("example.invalid", out)

    def test_test_message_posts_one_fixed_line_without_state(self):
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            argv=["--test-message"], opener=opener, name="testmsg")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(opener.calls), 1)
        request, timeout = opener.calls[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, WEBHOOK)
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(headers["user-agent"], sc.USER_AGENT)
        self.assertEqual(timeout, sc.POST_TIMEOUT_SECONDS)
        body = request_body(request)
        self.assertEqual(body["content"], sc.TEST_MESSAGE)
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertFalse(state_path.exists())
        self.assertNotIn("example.invalid", out)

        dry = FakeOpener()
        code, out, dry, state_path = self.run_script(
            argv=["--test-message", "--dry-run"], opener=dry, name="testdry")
        self.assertEqual(code, 0)
        self.assertEqual(dry.calls, [])
        self.assertIn(sc.TEST_MESSAGE, out)
        self.assertFalse(state_path.exists())


class InputProblemTests(StaleTestCase):
    def assert_problem(self, name, mutate, expected_name, expected_text):
        live = self.root / f"live-{name}"
        write_live(live, NOW)
        mutate(live)
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            live=live, state_dir=self.root / f"state-{name}", opener=opener)
        self.assertEqual(code, 0, out)
        self.assertIn(expected_text, out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(len(opener.calls), 1)
        state = json.loads(state_path.read_text("utf-8"))
        self.assertEqual(state[expected_name]["status"], "problem")

    def test_missing_malformed_wrong_types_naive_and_future_values(self):
        future = (NOW + timedelta(hours=1)).isoformat().replace("+00:00", "Z")

        def json_file(relative, value):
            return lambda live: (live / relative).write_text(value, encoding="utf-8")

        def json_obj(relative, value):
            return lambda live: (live / relative).write_text(json.dumps(value), encoding="utf-8")

        def unreadable(relative):
            def mutate(live):
                path = live / relative
                path.unlink()
                path.mkdir()
            return mutate

        cases = [
            ("bill-missing", lambda live: (live / "sync-status.json").unlink(), sc.NAME_BILL_DATA, "Bill data"),
            ("bill-bad", json_file("sync-status.json", "{bad"), sc.NAME_BILL_DATA, "Bill data"),
            ("bill-list", json_file("sync-status.json", "[]"), sc.NAME_BILL_DATA, "Bill data"),
            ("bill-type", json_obj("sync-status.json", {"checked_at": 123}), sc.NAME_BILL_DATA, "not a timestamp"),
            ("bill-naive", json_obj("sync-status.json", {"checked_at": "2026-11-19T15:00:00"}),
             sc.NAME_BILL_DATA, "no time zone"),
            ("bill-future", json_obj("sync-status.json", {"checked_at": future}),
             sc.NAME_BILL_DATA, "future"),
            ("reviews-missing", lambda live: (live / "luna" / "status.json").unlink(),
             sc.NAME_REVIEWS, "AI reviews"),
            ("reviews-type", json_obj("luna/status.json", {"updated_at": True}),
             sc.NAME_REVIEWS, "not a timestamp"),
            ("members-unreadable", unreadable("members.json"), sc.NAME_MEMBERS, "cannot be read"),
            ("members-missing-field", json_obj("members.json", {}), sc.NAME_MEMBERS, "generated_at"),
            ("agent-missing", lambda live: (live / "agent" / "data" / "bills.json").unlink(),
             sc.NAME_AGENT, "Agent edition"),
            ("agent-snapshot-missing", lambda live: (live / "bills.json").unlink(),
             sc.NAME_AGENT, "Bill snapshot"),
            ("agent-bad", json_file("agent/data/bills.json", "nope"), sc.NAME_AGENT, "not valid JSON"),
            ("agent-type", json_obj("agent/data/bills.json", {"bill_data_as_of": 5}),
             sc.NAME_AGENT, "not a timestamp"),
            ("agent-future", json_obj("agent/data/bills.json", {"bill_data_as_of": future}),
             sc.NAME_AGENT, "future"),
        ]
        for name, mutate, expected_name, expected_text in cases:
            with self.subTest(case=name):
                self.assert_problem(name, mutate, expected_name, expected_text)

    def test_timer_inactive_n_a_empty_errors_and_future(self):
        old = int((NOW - timedelta(hours=3)).timestamp())
        cases = [
            ("inactive", {"ActiveState": "inactive", "LastTriggerUSec": f"@{old}"}, None, 0, "not active"),
            ("na", {"ActiveState": "active", "LastTriggerUSec": "n/a"}, None, 0, "n/a"),
            ("empty", {"ActiveState": "active", "LastTriggerUSec": ""}, None, 0, "empty"),
            ("stale", {"ActiveState": "active", "LastTriggerUSec": f"@{old}"}, None, 0, "h ago"),
            ("future", {"ActiveState": "active",
                        "LastTriggerUSec": f"@{int((NOW + timedelta(hours=1)).timestamp())}"},
             None, 0, "future"),
            ("missing-systemctl", {}, FileNotFoundError("systemctl"), 0, "not installed"),
            ("timeout", {}, subprocess.TimeoutExpired(["systemctl"], 4), 0, "timed out"),
            ("exit", {}, None, 1, "status 1"),
        ]
        for name, row, raises, code, expected in cases:
            with self.subTest(case=name):
                live = self.root / f"live-{name}"
                write_live(live, NOW)
                rows = {"texas-bill-atlas.timer": row} if row else {}
                opener = FakeOpener()
                code_out, out, opener, state_path = self.run_script(
                    live=live, state_dir=self.root / f"state-{name}", opener=opener,
                    systemctl=systemctl_runner(NOW, rows=rows, raises=raises, code=code))
                self.assertEqual(code_out, 0, out)
                self.assertIn("texas-bill-atlas.timer", out)
                self.assertIn(expected, out)
                self.assertEqual(len(opener.calls), 1)
                state = json.loads(state_path.read_text("utf-8"))
                self.assertEqual(state["texas-bill-atlas.timer"]["status"], "problem")

    def test_review_timer_is_active_only(self):
        live = self.root / "live"
        write_live(live, NOW)
        rows = {"texas-bill-review.timer": {"ActiveState": "active", "LastTriggerUSec": "n/a"}}
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            live=live, state_dir=self.root / "state", opener=opener,
            systemctl=systemctl_runner(NOW, rows=rows))
        self.assertEqual(code, 0, out)
        self.assertEqual(opener.calls, [])
        self.assertNotIn("PROBLEM", out)

        rows = {"texas-bill-review.timer": {"ActiveState": "failed", "LastTriggerUSec": "n/a"}}
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            live=live, state_dir=self.root / "state2", opener=opener,
            systemctl=systemctl_runner(NOW, rows=rows))
        self.assertEqual(code, 0, out)
        self.assertIn("texas-bill-review.timer", out)
        self.assertIn("not active", out)


class NoticeTests(StaleTestCase):
    def test_pause_notice_is_once_per_chicago_day_and_has_no_recovery(self):
        live = self.root / "live"
        state_dir = self.root / "state"
        boundary = datetime(2026, 7, 1, 4, 30, tzinfo=UTC)  # 2026-06-30 23:30 in Chicago
        write_live(live, boundary, limit_reached_on="2026-06-30")
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            now=boundary, live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 0, out)
        self.assertIn(sc.PAUSED_NOTICE, out)
        self.assertNotIn("PROBLEM", out)
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(request_body(opener.calls[0][0])["content"], sc.PAUSED_NOTICE)

        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            now=boundary, live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(opener.calls, [])

        next_day = datetime(2026, 7, 1, 5, 30, tzinfo=UTC)  # 2026-07-01 00:30 in Chicago
        write_live(live, next_day, limit_reached_on="2026-06-30")
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            now=next_day, live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(opener.calls, [])

        write_live(live, next_day, limit_reached_on="2026-07-01")
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            now=next_day, live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(request_body(opener.calls[0][0])["content"], sc.PAUSED_NOTICE)

        later = next_day + timedelta(days=1)
        write_live(live, later)
        opener = FakeOpener()
        code, out, opener, state_path = self.run_script(
            now=later, live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(opener.calls, [])


class BatchingAndSecretTests(StaleTestCase):
    def test_messages_over_1900_split_and_partial_failure_marks_only_sent(self):
        results = [
            ("check A", False, "A" * 800),
            ("check B", False, "B" * 800),
            ("check C", False, "C" * 800),
            ("check D", False, "D" * 800),
        ]
        live = self.root / "live"
        state_dir = self.root / "state"
        failure = urllib.error.HTTPError(WEBHOOK, 500, "Server Error", {}, io.BytesIO())
        opener = FakeOpener([200, failure])
        with mock.patch.object(sc, "evaluate_checks", return_value=(results, None)):
            code, out, opener, state_path = self.run_script(
                live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 1)
        self.assertEqual(len(opener.calls), 2)
        for request, _ in opener.calls:
            self.assertLessEqual(len(request_body(request)["content"]), 1900)
        state = json.loads(state_path.read_text("utf-8"))
        self.assertEqual(set(state), {"check A", "check B"})

        opener = FakeOpener()
        with mock.patch.object(sc, "evaluate_checks", return_value=(results, None)):
            code, out, opener, state_path = self.run_script(
                live=live, state_dir=state_dir, opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(opener.calls), 1)
        content = request_body(opener.calls[0][0])["content"]
        self.assertIn("C" * 800, content)
        self.assertIn("D" * 800, content)
        self.assertNotIn("A" * 800, content)
        self.assertLessEqual(len(content), 1900)
        state = json.loads(state_path.read_text("utf-8"))
        self.assertEqual(set(state), {"check A", "check B", "check C", "check D"})

    def test_a_single_long_message_is_not_truncated(self):
        results = [("long", False, "x" * 2000), ("small", False, "yyyyy")]
        opener = FakeOpener()
        content = []
        with mock.patch.object(sc, "evaluate_checks", return_value=(results, None)):
            code, out, opener, state_path = self.run_script(
                live=self.root / "live", state_dir=self.root / "state", opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(opener.calls), 2)
        for request, _ in opener.calls:
            body = request_body(request)["content"]
            self.assertLessEqual(len(body), 1900)
            content.append(body)
        self.assertEqual("".join(content).replace("\n", ""), "x" * 2000 + "yyyyy")
        state = json.loads(state_path.read_text("utf-8"))
        self.assertEqual(set(state), {"long", "small"})

    def test_webhook_url_never_appears_in_output(self):
        live = self.fresh(members_age=31)
        state_dir = self.root / "state"
        failures = [
            ("ValueError", ValueError(f"bad url {WEBHOOK}")),
            ("URLError", urllib.error.URLError(f"cannot reach {WEBHOOK}")),
            ("HTTPError", urllib.error.HTTPError(WEBHOOK, 404, "Not Found", {}, io.BytesIO())),
        ]
        for index, (kind, error) in enumerate(failures):
            with self.subTest(kind=kind):
                opener = FakeOpener([error])
                code, out, opener, _ = self.run_script(
                    live=live, state_dir=self.root / f"state{index}", opener=opener)
                self.assertEqual(code, 1)
                self.assertIn(kind, out)
                self.assertNotIn("example.invalid", out)
                self.assertNotIn("secret-token", out)
        # A malformed URL is caught before any network use and prints only the type.
        ok, detail = sc.post_content("http://[::1", "hello")
        self.assertFalse(ok)
        self.assertEqual(detail, "ValueError")
        self.assertNotIn("http://", detail)


if __name__ == "__main__":
    unittest.main()
