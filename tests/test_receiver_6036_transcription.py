"""6036 merged source identity, preservation and R2 verification tests."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import receiver_6036_transcribe as receiver

class Receiver6036Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.day = '2026-07-16'
        self.epoch = 1784246272
        self.call = {'id':'receiver-1','epoch':self.epoch,
            'original_filename':f'dcfems-6036-{self.epoch}.m4a',
            'sha256':'a'*64, 'size_bytes':10, 'transcript':None}
        self.row = {'archive_call_id':'receiver-1', 'normalized_call':self.call}
    def prepare(self, rows, public=None):
        p = self.root / 'records-pending-review/openmhz-metadata/6036' / self.day / 'receiver-metadata.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'date':self.day,'talkgroup':6036,'count':len(rows),'records':rows}))
        if public is not None:
            q = receiver.archive_path(self.root,self.day,6036)/'calls.json'
            q.parent.mkdir(parents=True,exist_ok=True)
            q.write_text(json.dumps({'calls':public}))
            self.public_path = q
    def load(self):
        return receiver.merged_archive(self.root,self.day,object(),'afpd-public-media')
    def test_verified_source_and_no_public_write(self):
        self.prepare([self.row])
        with patch.object(receiver,'read_verified',return_value=b'audio') as verify:
            folder,data = self.load()
        self.assertEqual(data['count'],1)
        self.assertTrue(data['calls'][0]['audio_storage']['verified'])
        verify.assert_called_once()
        self.assertFalse((folder/'calls.json').exists())
    def test_existing_transcript_and_identity_preserved(self):
        old = copy.deepcopy(self.call)
        old.update(transcript='Owner correction',validated=True)
        self.prepare([self.row],[old])
        before = self.public_path.read_bytes()
        with patch.object(receiver,'read_verified',return_value=b'audio'):
            _,data = self.load()
        self.assertEqual(data['count'],1)
        self.assertEqual(data['calls'][0]['transcript'],'Owner correction')
        self.assertTrue(data['calls'][0]['validated'])
        self.assertEqual(before,self.public_path.read_bytes())
    def test_checksum_failure_stops_run(self):
        self.prepare([self.row])
        with patch.object(receiver,'read_verified',side_effect=ValueError('checksum')):
            with self.assertRaises(ValueError):
                self.load()
    def test_missing_object_remains_blocked(self):
        class Missing(Exception):
            response = {'Error':{'Code':'NoSuchKey'}}
        self.prepare([self.row])
        with patch.object(receiver,'read_verified',side_effect=Missing()):
            _,data = self.load()
        self.assertEqual(data['count'],0)
    def test_metadata_without_audio_is_not_transcribed(self):
        row = copy.deepcopy(self.row)
        row['normalized_call'].pop('sha256')
        row['normalized_call'].pop('size_bytes')
        self.prepare([row])
        with patch.object(receiver,'read_verified') as verify:
            _,data = self.load()
        self.assertEqual(data['count'],0)
        verify.assert_not_called()
    def test_wrong_day_rejected(self):
        self.prepare([self.row])
        self.day = '2026-07-18'
        self.prepare([self.row])
        with patch.object(receiver,'read_verified'):
            with self.assertRaises(ValueError):
                self.load()
if __name__ == '__main__':
    unittest.main()
