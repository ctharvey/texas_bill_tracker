"""The hearing schedule runs only when its path is known, and its failures never stop a snapshot."""
import ftplib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sync_ftp

PRIOR_STAMP = '2026-11-01T00:00:00Z'


def schedule_counts(**overrides):
    counts = {'hearings': [], 'meetings': [], 'calendars': [], 'placements': [],
              'failed': 0, 'stale_feeds': []}
    counts.update(overrides)
    return counts


class ScheduleStage(unittest.TestCase):
    def run_main(self, folder='data', today_rel=None, result=None, schedule_error=None,
                 history_error=None, load_error=None):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        out = base / folder / 'bills.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        failures_path = base / 'failures'
        today_path = base / today_rel if today_rel else None
        snapshot = {'generated_at': PRIOR_STAMP, 'bills': [{'id': 'HB1'}]}
        counts = schedule_counts() if result is None else result
        loaded, calls, statuses = [], [], []

        def load(bills, histories, history_dir):
            if load_error:
                raise load_error
            loaded.append(histories)

        def history(*a):
            if history_error:
                raise history_error
            return {}

        def run_schedule(bills, histories, path, log_path):
            calls.append((bills, histories, path, log_path))
            if schedule_error:
                raise schedule_error
            return counts

        def write_status(path, snap, stats, failures):
            statuses.append(list(failures))

        argv = ['sync_ftp.py', '--out', str(out), '--failures-file', str(failures_path)]
        if today_path is not None:
            argv += ['--today', str(today_path)]
        stats = {'listed': 20, 'transfer_errors': 0, 'incomplete': False}
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(ftplib, 'FTP'), \
                mock.patch.object(sync_ftp, 'synchronize', lambda *a: (snapshot, stats)), \
                mock.patch.object(sync_ftp, 'load_stored_histories', load), \
                mock.patch.object(sync_ftp, 'sync_history', history), \
                mock.patch.object(sync_ftp, 'sync_texts', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_documents', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_witnesses', lambda *a: {}), \
                mock.patch.object(sync_ftp, 'sync_schedule', run_schedule), \
                mock.patch.object(sync_ftp, 'write_status', write_status), \
                mock.patch('builtins.print'):
            self.assertEqual(sync_ftp.main(), 0)
        self.assertEqual(json.loads(out.read_text(encoding='utf-8')), snapshot)
        return {'base': base, 'calls': calls, 'loaded': loaded, 'statuses': statuses,
                'failures': failures_path.read_text(encoding='utf-8')}

    def test_non_live_folder_without_today_skips_the_stage(self):
        r = self.run_main(folder='data')
        self.assertEqual(r['calls'], [])
        self.assertEqual(r['failures'], '')

    def test_live_folder_writes_today_json_and_hearing_log(self):
        r = self.run_main(folder='live')
        live = r['base'] / 'live'
        self.assertEqual(len(r['calls']), 1)
        bills, histories, path, log_path = r['calls'][0]
        self.assertEqual(bills, [{'id': 'HB1'}])
        self.assertIs(histories, r['loaded'][0])
        self.assertEqual(path, live / 'today.json')
        self.assertEqual(log_path, live / 'hearings' / '90R.json')

    def test_explicit_today_in_non_live_folder(self):
        r = self.run_main(folder='data', today_rel='custom/today.json')
        self.assertEqual(r['calls'][0][2], r['base'] / 'custom' / 'today.json')

    def test_explicit_today_wins_in_live_folder(self):
        r = self.run_main(folder='live', today_rel='custom/today.json')
        self.assertEqual(r['calls'][0][2], r['base'] / 'custom' / 'today.json')

    def test_schedule_error_is_listed(self):
        r = self.run_main(folder='live', schedule_error=RuntimeError('boom'))
        self.assertEqual(r['failures'].splitlines(), ['schedule: boom'])

    def test_failed_feeds_without_stale_feeds_leave_failures_empty(self):
        r = self.run_main(folder='live', result=schedule_counts(failed=1))
        self.assertEqual(r['failures'], '')

    def test_stale_feed_is_listed(self):
        r = self.run_main(folder='live', result=schedule_counts(stale_feeds=['meetings_house']))
        self.assertEqual(r['failures'].splitlines(), ['schedule: meetings_house has not answered for a day'])

    def test_unloaded_histories_skip_the_schedule(self):
        r = self.run_main(folder='live', load_error=OSError('disk full'))
        self.assertEqual(r['calls'], [])
        self.assertEqual(r['failures'].splitlines(),
                         ['history: disk full', 'schedule: skipped, stored histories not loaded'])

    def test_history_error_after_a_good_load_still_runs_the_schedule(self):
        r = self.run_main(folder='live', history_error=RuntimeError('bad history'))
        self.assertEqual(len(r['calls']), 1)
        self.assertEqual(r['failures'].splitlines(), ['history: bad history'])

    def test_schedule_failure_reaches_write_status(self):
        r = self.run_main(folder='live', schedule_error=RuntimeError('boom'))
        self.assertEqual(len(r['statuses']), 1)
        self.assertIn('schedule: boom', r['statuses'][0])


if __name__ == '__main__':
    unittest.main()
