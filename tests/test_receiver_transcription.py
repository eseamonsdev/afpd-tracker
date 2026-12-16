import copy
from datetime import date, timedelta, datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

import receiver_transcription as receiver
import transcribe_radio_batches as batches
from radio_config import archive_path
from radio_workflow_request import requests

DAY = '2026-09-12'
EPOCH = int(datetime(2026, 9, 12, 12, tzinfo=ZoneInfo('America/Denver')).timestamp())


def clip(i, digest='a', **extra):
    epoch = EPOCH + i
    name = f'dcfems-6001-{epoch}.m4a'
    return {'id': str(epoch), 'epoch': epoch, 'original_filename': name,
            'sha256': digest * 64, 'size_bytes': 10, 'audio_duration_seconds': 1,
            'source_duration_matches': True, 'audio_storage': {
                'provider': 'r2', 'verified': True, 'bucket': 'afpd-public-media',
                'key': f'openmhz/openmhz-afpd-car-to-car-{DAY}/{name}',
                'sha256': digest * 64, 'size_bytes': 10}, **extra}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def doc(calls):
    return {'date': DAY, 'talkgroup': 6001, 'count': len(calls), 'calls': calls}


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.public = archive_path(self.root, DAY, 6001) / 'calls.json'
        self.imported = self.root / 'records-pending-review/openmhz-metadata/car-to-car' / DAY / 'calls.json'

    def test_merge_skips_unverified_and_preserves_existing(self):
        old = clip(2, transcript='already done', validated=True)
        new = clip(1)
        duplicate = clip(1, 'b')
        duplicate.pop('audio_storage')
        missing = clip(3)
        missing.pop('audio_storage')
        write(self.public, doc([old]))
        write(self.imported, doc([new, duplicate, copy.deepcopy(old), missing]))
        before = self.public.read_bytes()
        _, data, public = receiver.archive(self.root, DAY)
        self.assertEqual([c['epoch'] for c in data['calls']], [EPOCH+1, EPOCH+2])
        self.assertEqual(batches.selected_indices(data, receiver.SELECTION), [0])
        self.assertEqual(self.public.read_bytes(), before)
        self.assertEqual(public['calls'], [old])

    def test_ready_without_existing_public_archive(self):
        write(self.imported, doc([clip(1), clip(2)]))
        _, data, public = receiver.archive(self.root, DAY)
        self.assertIsNone(public)
        self.assertEqual(batches.selected_indices(data, receiver.SELECTION), [0, 1])

    def test_existing_passes_remap_only_after_matching_digest_and_epoch(self):
        old, later = clip(2), clip(3)
        write(self.public, doc([old, later]))
        write(self.imported, doc([clip(1), old, later]))
        _, data, public = receiver.archive(self.root, DAY)
        checkpoint = {'date': DAY, 'talkgroup': 6001, 'settings_sha256': 'sig',
                      'clips': {old['original_filename']: {
                          'index': 1, 'sha256': old['sha256'], 'epoch': old['epoch'],
                          'passes': {kind: {'text': ''} for kind in batches.KINDS}},
                          later['original_filename']: {
                          'index': 2, 'sha256': 'wrong', 'epoch': later['epoch'],
                          'passes': {'original': {'text': ''}}}}}
        path = self.root / 'transcription-work/6001' / DAY / 'batch-001.json'
        write(path, checkpoint)
        reused = receiver.prior_passes(self.root, DAY, public, data, 'sig')
        self.assertEqual(reused[old['original_filename']]['index'], 2)
        self.assertTrue(batches.completed(reused[old['original_filename']]))
        self.assertNotIn(later['original_filename'], reused)
        self.assertEqual(json.loads(path.read_text()), checkpoint)

    def test_extended_queue_is_scoped(self):
        days = [(date.fromisoformat(receiver.START)+timedelta(days=i)).isoformat() for i in range(93)]
        payload = {'days': days, 'talkgroup': 6001, 'selection': receiver.SELECTION}
        rows = requests(payload)
        self.assertEqual([r['day'] for r in rows], days)
        with self.assertRaises(ValueError):
            requests(dict(payload, talkgroup=5922))
        with self.assertRaises(ValueError):
            requests(dict(payload, selection='missing'))
        with self.assertRaises(ValueError):
            requests({'day': '2026-10-01', 'selection': receiver.SELECTION})
        with self.assertRaises(ValueError):
            requests({'selection': receiver.SELECTION, 'requests': [
                {'day': DAY, 'selection': 'all'}]})

    def test_existing_verified_audio_wins_over_conflicting_receiver(self):
        old = clip(2, 'a')
        collision = clip(2, 'b')
        write(self.public, doc([old]))
        write(self.imported, doc([collision]))
        _, data, _ = receiver.archive(self.root, DAY)
        self.assertEqual(data['calls'], [old])


if __name__ == '__main__':
    unittest.main()
