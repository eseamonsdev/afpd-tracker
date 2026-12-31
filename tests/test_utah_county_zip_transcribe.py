import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_utah_county_transcribe import county
from test_utah_county_openmhz import FakeR2, fixture


class ZipTranscriptionTests(unittest.TestCase):
    def saved_fixture(self):
        raw, _ = fixture()
        call = county.merge_documents([('source', raw)])[0]['calls'][0]
        content = b'verified saved recording'
        key = 'dcfems/6018/2026-11-01/'+call['original_filename']
        digest = hashlib.sha256(content).hexdigest()
        call.update(media_url='r2://utah-county-radio/'+key, sha256=digest,
            size_bytes=len(content), audio_status='downloaded',
            audio_storage=dict(bucket='utah-county-radio', key=key, verified=True,
                sha256=digest, size_bytes=len(content)))
        s3 = FakeR2(); s3.objects[key] = content
        return s3, dict(raw, calls=[call]), call, key

    def test_prepare_skips_missing_days_and_metadata_only_without_changing_sources(self):
        s3, raw, call, key = self.saved_fixture()
        missing = dict(call, id='missing-audio', audio_status='unavailable')
        for field in ('audio_storage', 'media_url', 'sha256', 'size_bytes'):
            missing.pop(field, None)
        raw['calls'].append(missing)
        manifest = 'dcfems/6018/2026-11-01/calls.json'
        s3.objects[manifest] = json.dumps(raw).encode(); before = s3.objects[manifest]
        req = dict(saved_audio_only=True, allow_missing_days=True, skip_unavailable_audio=True,
            dates=['2026-11-01','2026-11-02'], talkgroups=[6018], target_calls=1,
            one_runner_per_day=True)
        with patch.object(county, 'REQUEST') as request:
            request.read_text.return_value = json.dumps(req)
            plan = county.prepare(s3, 'transcription-runs/zip-test')
        self.assertEqual(plan['total_calls'], 1)
        self.assertEqual(len(plan['jobs']), 1)
        self.assertEqual(s3.objects[manifest], before)
        self.assertEqual(len(raw['calls']), 2)

    def test_saved_audio_probes_duration_and_never_fetches_external_source(self):
        s3, raw, call, key = self.saved_fixture()
        probe = json.dumps(dict(format=dict(duration='2.16'), streams=[dict(codec_type='audio')])).encode()
        before = s3.objects[key]
        with tempfile.TemporaryDirectory() as tmp, patch.object(county, 'REQUEST') as req, \
                patch.object(county.subprocess, 'check_output', return_value=probe), \
                patch.object(county.archive, 'fetch_audio') as fetch:
            req.read_text.return_value = '{"saved_audio_only":true}'
            path, aid = county.audio(s3, call, raw['date'], 6018, Path(tmp))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(aid['duration_seconds'], 2.16)
            fetch.assert_not_called()
        self.assertEqual(s3.objects[key], before)

    def test_saved_audio_digest_mismatch_stops_before_checkpoint_write(self):
        s3, raw, call, key = self.saved_fixture(); s3.objects[key] = b'changed'
        before = copy.deepcopy(s3.objects)
        with tempfile.TemporaryDirectory() as tmp, patch.object(county, 'REQUEST') as req:
            req.read_text.return_value = '{"saved_audio_only":true}'
            with self.assertRaisesRegex(ValueError, 'checksum'):
                county.audio(s3, call, raw['date'], 6018, Path(tmp))
        self.assertEqual(s3.objects, before)
