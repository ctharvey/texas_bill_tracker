"""Runs the real daily backup script with stand-ins for runuser and borg: a failed step must not stop retention."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "sync" / "backup" / "texas-bill-atlas-sync-backup"
BASH = shutil.which("bash")
RETENTION = ["local prune", "borg prune", "borg compact"]

# Called as: runuser -u texas-bill-atlas -- python3 SCRIPT <command> --dir DIR ...
RUNUSER = r"""#!/usr/bin/env bash
echo "local $6" >> "$CALLS"
[ "$FAIL" != "local $6" ] || exit 1
[ "$6" != backup ] || { echo x > "$8/sync-20261212T041500Z.sqlite3"
    echo "backup: $8/sync-20261212T041500Z.sqlite3 (2 bytes) integrity=ok rows=1 live_rows=1"; }
"""
BORG = r"""#!/usr/bin/env bash
echo "borg $1" >> "$CALLS"
[ "$FAIL" != "borg $1" ]
"""

pytestmark = pytest.mark.skipif(not BASH, reason="bash is not installed")


def run_job(tmp_path, fail="", app=True):
    """(exit code, steps called, whether success was recorded) for one run with the named step failing."""
    for folder in ("bin", "backups", "app/scripts"):
        (tmp_path / folder).mkdir(parents=True)
    if app:
        (tmp_path / "app/scripts/sync_backup.py").touch()
    root = tmp_path.as_posix()
    (tmp_path / "sync.env").write_text(f"SYNC_APP={root}/app\n", "utf-8", newline="\n")
    text = SCRIPT.read_text("utf-8")
    for name, value in (("SYNC_ENV", "sync.env"), ("BACKUP_DIR", "backups"), ("LAST_SUCCESS", "last-success")):
        [line] = [line for line in text.splitlines() if line.startswith(f"{name}=")]
        text = text.replace(line, f'{name}="{root}/{value}"')
    (tmp_path / "job").write_text(text, "utf-8", newline="\n")
    for name, body in (("runuser", RUNUSER), ("borg", BORG)):
        (tmp_path / "bin" / name).write_text(body, "utf-8", newline="\n")
        (tmp_path / "bin" / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAIL": fail,
           "CALLS": f"{root}/calls"}
    done = subprocess.run([BASH, f"{root}/job"], env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, (tmp_path / "calls").read_text("utf-8").splitlines(), (tmp_path / "last-success").exists()


def test_the_unit_reports_a_failed_run():
    unit = SCRIPT.with_name(f"{SCRIPT.name}.service").read_text("utf-8")
    assert "OnFailure=texas-bill-alert@%n.service" in unit.split("[Service]")[0].splitlines()


def test_a_good_run_backs_up_prunes_and_records_success(tmp_path):
    assert run_job(tmp_path) == (0, ["local backup", "local prune", "borg create", "borg prune", "borg compact"], True)


@pytest.mark.parametrize("step", ["local backup", "local prune", "borg create"])
def test_old_copies_are_deleted_at_both_ends_after_a_failed_step(tmp_path, step):
    code, calls, recorded = run_job(tmp_path, fail=step)
    assert code == 1 and not recorded
    assert [call for call in calls if call in RETENTION] == RETENTION
    assert ("borg create" in calls) == (step != "local backup")  # Nothing is sent without a checked snapshot.


@pytest.mark.parametrize("step", ["borg prune", "borg compact"])
def test_failed_off_site_retention_is_reported(tmp_path, step):
    code, _, recorded = run_job(tmp_path, fail=step)
    assert code == 1 and not recorded


def test_a_missing_release_is_reported_and_off_site_copies_still_expire(tmp_path):
    code, calls, recorded = run_job(tmp_path, app=False, fail="local backup")
    assert code == 1 and not recorded
    assert "borg prune" in calls and "borg create" not in calls


def test_compact_leaves_no_deleted_data_behind():
    """Borg's default threshold keeps a segment file until 10% of it is deleted data."""
    assert "borg compact --threshold 0 " in JOB.read_text(encoding="utf-8")
