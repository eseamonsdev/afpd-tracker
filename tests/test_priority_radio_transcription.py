import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import priority_radio_transcription as priority


class PriorityTests(unittest.TestCase):
    def env(self, **changes):
        return dict(DAY='2026-09-08', TALKGROUP='5922', PRIORITY_ARCHIVE='auto',
                    SELECTION='missing', RUNNER_TEMP='/tmp/priority', **changes)

    def test_auto_routes_project_groups_and_other_county_groups(self):
        for group, archive in [('5922', 'project'), ('6001', 'project'),
                               ('6036', 'project'), ('6010', 'county'), ('5923', 'county')]:
            env = self.env()
            env['TALKGROUP'] = group
            self.assertEqual(priority.inputs(env)[2], archive)

    def test_county_override_can_select_separate_law2_archive(self):
        env = self.env()
        env['PRIORITY_ARCHIVE'] = 'county'
        self.assertEqual(priority.inputs(env)[2], 'county')

    def test_rejects_injection_noncanonical_and_out_of_scope_inputs(self):
        for key, value in [('DAY', '2026-09-08; echo x'), ('DAY', '2999-01-01'),
                           ('TALKGROUP', '05922'), ('TALKGROUP', '65536'),
                           ('TALKGROUP', '6010;echo x'), ('TALKGROUP', '-1'),
                           ('PRIORITY_ARCHIVE', 'other'), ('SELECTION', 'receiver_missing')]:
            env = self.env()
            env[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                priority.inputs(env)
        env = self.env()
        env.update(TALKGROUP='6010', PRIORITY_ARCHIVE='project')
        with self.assertRaises(ValueError):
            priority.inputs(env)

    def test_law2_selections_require_project_law2(self):
        for group, archive in [('6010', 'auto'), ('5922', 'county'), ('6001', 'project')]:
            env = self.env()
            env.update(TALKGROUP=group, PRIORITY_ARCHIVE=archive, SELECTION='afpd_missing')
            with self.assertRaises(ValueError):
                priority.inputs(env)

    def test_project_uses_existing_engine_and_resume_selection(self):
        with patch.object(priority.subprocess, 'run') as command:
            priority.run(self.env(), '/models')
        args = command.call_args.args[0]
        self.assertEqual(args[:3], [sys.executable, '-u', 'scripts/transcribe_radio_batches.py'])
        self.assertEqual(args[args.index('--selection') + 1], 'missing')
        self.assertEqual(args[args.index('--target-branch') + 1], 'staging')
        self.assertEqual(args[args.index('--talkgroup') + 1], '5922')
        self.assertEqual(args[args.index('--date') + 1], '2026-09-08')
        command.assert_called_once()
        self.assertTrue(command.call_args.kwargs['check'])

    def test_county_request_is_one_day_saved_audio_only_and_no_canonical_rewrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            request = Path(tmp) / 'county.json'
            env = self.env(GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2')
            env['TALKGROUP'] = '6010'
            with patch.object(priority, 'REQUEST', request):
                priority.prepare(env)
            data = json.loads(request.read_text())
            self.assertEqual(data['dates'], ['2026-09-08'])
            self.assertEqual(data['talkgroups'], [6010])
            self.assertEqual(data['id'], 'priority-6010-2026-09-08-123-2')
            self.assertTrue(data['saved_audio_only'])
            self.assertTrue(data['one_runner_per_day'])
            self.assertTrue(data['canonical_audio_verified'])

    def test_county_executes_one_existing_worker(self):
        county = SimpleNamespace(prepare=Mock(return_value={'jobs': [dict(date='2026-09-08', talkgroup=6010, part=0)]}), worker=Mock())
        client = object()
        env = self.env()
        env['TALKGROUP'] = '6010'
        with patch.object(priority, 'county_context', return_value=(county, client, 'root')):
            priority.run(env, '/models')
        county.worker.assert_called_once_with(client, 'root', 0, '/models')

    def test_county_rejects_wrong_or_multiple_jobs_before_worker(self):
        for jobs in [[], [dict(date='2026-09-08', talkgroup=5923, part=0)],
                     [dict(date='2026-09-08', talkgroup=6010, part=0)] * 2]:
            county = SimpleNamespace(prepare=Mock(return_value={'jobs': jobs}), worker=Mock())
            env = self.env()
            env['TALKGROUP'] = '6010'
            with patch.object(priority, 'county_context', return_value=(county, object(), 'root')):
                with self.assertRaises(ValueError):
                    priority.run(env, '/models')
            county.worker.assert_not_called()

    def test_project_failure_propagates_and_existing_passes_are_not_deleted(self):
        error = priority.subprocess.CalledProcessError(1, 'transcribe')
        with patch.object(priority.subprocess, 'run', side_effect=error):
            with self.assertRaises(priority.subprocess.CalledProcessError):
                priority.run(self.env(), '/models')

    def test_workflow_has_one_job_and_compatible_writer_locks(self):
        import yaml
        path = Path(__file__).parents[1] / '.github/workflows/radio-priority-transcribe.yml'
        workflow = yaml.safe_load(path.read_text())
        self.assertEqual(list(workflow['jobs']), ['transcribe'])
        job = workflow['jobs']['transcribe']
        self.assertNotIn('strategy', job)
        self.assertNotIn('needs', job)
        self.assertFalse(job['concurrency']['cancel-in-progress'])
        self.assertIn('utah-county-three-pass-transcription', job['concurrency']['group'])
        self.assertIn('radio-transcription-staging-', job['concurrency']['group'])
        self.assertEqual(job['steps'][0]['with']['ref'], 'staging')
        self.assertEqual(list(workflow['on']), ['workflow_dispatch'])


if __name__ == '__main__':
    unittest.main()
