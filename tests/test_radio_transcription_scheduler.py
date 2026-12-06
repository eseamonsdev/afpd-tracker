import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import schedule_radio_transcription as scheduler
from radio_workflow_request import resolve


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        settings = self.root / 'scripts/radio-transcription-settings.json'
        settings.parent.mkdir()
        settings.write_bytes(scheduler.batches.SETTINGS.read_bytes())
        self.signature = hashlib.sha256(settings.read_bytes()).hexdigest()
        self.calls = []
        for i in range(2):
            name = f'dcfems-6001-{100 + i * 100}.m4a'
            self.calls.append({'original_filename': name, 'epoch': 100 + i * 100,
                'sha256': 'a' * 64, 'size_bytes': 1,
                'audio_storage': {'provider': 'r2', 'verified': True, 'bucket': 'audio',
                    'key': f'openmhz/openmhz-afpd-car-to-car-2026-12-02/{name}',
                    'sha256': 'a' * 64, 'size_bytes': 1}})

    def write(self, path, data):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))

    def plan(self):
        self.write('public/records/openmhz/openmhz-afpd-car-to-car-2026-12-02/calls.json',
                   {'date': '2026-12-02', 'talkgroup': 6001, 'calls': self.calls})
        return scheduler.plan(self.root)

    def test_untouched_day_and_filters(self):
        self.assertEqual(len(self.plan()), 1)
        self.assertEqual(scheduler.plan(self.root, day='2026-12-01'), [])
        self.assertEqual(scheduler.plan(self.root, talkgroup=5922), [])

    def test_one_published_clip_skips_whole_day(self):
        for field in ('transcript', 'original_transcript', 'validated'):
            with self.subTest(field=field):
                self.calls[0][field] = True if field == 'validated' else 'Copy.'
                self.assertEqual(self.plan(), [])
                del self.calls[0][field]

    def test_missing_or_unavailable_audio_does_not_create_job(self):
        for c in self.calls:
            c.pop('audio_storage')
        self.assertEqual(self.plan(), [])
        for c in self.calls:
            c['audio_status'] = 'unavailable'
        self.assertEqual(self.plan(), [])

    def test_one_failed_download_does_not_block_other_available_audio(self):
        self.calls[0].pop('audio_storage')
        self.assertEqual(len(self.plan()), 1)

    def test_complete_passes_skip_and_partial_passes_resume(self):
        clips = {c['original_filename']: {'index': i + 1, 'epoch': c['epoch'],
                 'sha256': c['sha256'], 'passes': {k: {} for k in scheduler.batches.KINDS}}
                 for i, c in enumerate(self.calls)}
        path = 'transcription-work/6001/2026-12-02/batch-001.json'
        data = {'date': '2026-12-02', 'talkgroup': 6001,
                'settings_sha256': self.signature, 'clips': clips}
        self.write(path, data)
        self.assertEqual(self.plan(), [])
        clips[self.calls[1]['original_filename']]['passes'].pop('context')
        self.write(path, data)
        self.assertEqual(len(self.plan()), 1)

    def test_law2_includes_calls_without_afpd_radio_ids(self):
        for call in self.calls:
            storage = call['audio_storage']
            storage['key'] = storage['key'].replace('afpd-car-to-car', 'afpd-law-2')
        self.write('public/records/openmhz/openmhz-afpd-law-2-2026-12-02/calls.json',
                   {'date': '2026-12-02', 'talkgroup': 5922, 'calls': self.calls})
        self.assertEqual(scheduler.plan(self.root), [
            {'day': '2026-12-02', 'talkgroup': '5922', 'selection': 'missing'}])

    def test_reusable_workflow_preserves_full_law2_scope(self):
        jobs = resolve(self.root, 'transcribe', {'GITHUB_EVENT_NAME': 'schedule',
            'INPUT_DAY': '2026-12-02', 'INPUT_TALKGROUP': '5922',
            'INPUT_SELECTION': 'missing', 'INPUT_BRANCH': 'staging'})
        self.assertEqual(jobs[0]['selection'], 'missing')


if __name__ == '__main__':
    unittest.main()
