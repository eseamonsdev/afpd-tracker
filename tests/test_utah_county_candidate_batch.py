import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import utah_county_candidate_batch as batch

class CandidateBatchTests(unittest.TestCase):
    def test_full_scope_and_no_afpd_archive_groups(self):
        request = json.loads(batch.REQUEST.read_text())
        targets = list(batch.combinations(request))
        self.assertEqual(len(targets), 102)
        self.assertFalse({5922, 6001, 6036} & {g for _, g in targets})
        self.assertEqual(targets[0], ('2026-12-08', 6002))
        self.assertEqual(targets[-1], ('2026-12-13', 6023))

    def test_rejects_invalid_group_and_unfinished_day(self):
        for group, day in [(0, '2026-12-08'), (6002, '2099-01-01')]:
            with self.assertRaises(ValueError):
                list(batch.combinations({'from': day, 'through': day, 'talkgroups': [group]}))

    def test_incomplete_source_is_not_published_as_complete(self):
        request = {'id': 'afpd-candidates-2026-12-14', 'from': '2026-12-08', 'through': '2026-12-08', 'talkgroups': [6002]}
        saved = {}
        def collect(command, **kwargs):
            output = next(s.split('=', 1)[1] for s in command if s.startswith('--output='))
            day = Path(output, request['from']); day.mkdir()
            (day/'calls.json').write_text(json.dumps({'calls': [{'_id': 'observed'}]}))
            (day/'summary.json').write_text(json.dumps({'status': 'incomplete'}))
            raise subprocess.CalledProcessError(1, command)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'request.json'); path.write_text(json.dumps(request))
            with patch.object(batch, 'REQUEST', path), patch.object(batch.archive, 'client'), patch.object(batch.archive, 'read_json', return_value=(None, None)), patch.object(batch.archive, 'write_json', side_effect=lambda s,k,d,e: saved.update({k:d})), patch.object(batch.subprocess, 'run', side_effect=collect) as run:
                with self.assertRaises(SystemExit): batch.main()
        self.assertEqual(run.call_count, 1)
        command = run.call_args.args[0]
        self.assertIn('--first-call-timeout-ms=10000', command)
        self.assertIn('--pagination-timeout-ms=15000', command)
        self.assertFalse(any(k.startswith('dcfems/') for k in saved))
        report = saved['investigations/afpd-candidates-2026-12-14/status.json']
        self.assertTrue(report['finished'])
        self.assertEqual(report['results'][0]['status'], 'incomplete')
        self.assertEqual(report['results'][0]['observed_count'], 1)

if __name__ == '__main__': unittest.main()
