import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import download_saved_county_audio as download
from test_utah_county_openmhz import fixture, FakeR2


class DownloadOnlyTests(unittest.TestCase):
    def setup_source(self):
        raw, _ = fixture()
        s3 = FakeR2()
        source = 'investigations/test/calls.json'
        download.archive.write_json(s3, source, raw, None)
        row = dict(date=raw['date'], talkgroup=raw['talkgroup'], metadata_keys=[source], expected_count=1)
        return s3, raw, row

    def test_extracts_only_requested_group_and_keeps_partial_coverage(self):
        s3, raw, row = self.setup_source()
        other = copy.deepcopy(raw['calls'][0])
        other.update(_id='other', talkgroupNum=6010)
        raw.update(talkgroup=None, calls=raw['calls'] + [other])
        s3.objects[row['metadata_keys'][0]] = json.dumps(raw).encode()
        key, data, _ = download.prepare_day(s3, row)
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['coverage'], 'incomplete')
        self.assertFalse(data['full_day_coverage'])
        self.assertEqual(key, f"dcfems/{row['talkgroup']}/{row['date']}/calls.json")

    def test_preserves_existing_transcripts_reviews_and_saved_audio(self):
        s3, raw, row = self.setup_source()
        key, data, _ = download.prepare_day(s3, row)
        data['calls'][0].update(transcript='Owner correction', validated=True,
                                audio_status='downloaded', sha256='existing')
        download.archive.write_json(s3, key, data, None)
        _, merged, _ = download.prepare_day(s3, row)
        call = merged['calls'][0]
        self.assertEqual(call['transcript'], 'Owner correction')
        self.assertTrue(call['validated'])
        self.assertEqual(call['audio_status'], 'downloaded')
        self.assertEqual(call['sha256'], 'existing')

    def test_frozen_count_and_source_identity_must_match(self):
        s3, raw, row = self.setup_source()
        with self.assertRaises(ValueError):
            download.prepare_day(s3, dict(row, expected_count=2))
        raw['date'] = '2026-11-02'
        s3.objects[row['metadata_keys'][0]] = json.dumps(raw).encode()
        with self.assertRaises(ValueError):
            download.prepare_day(s3, row)

    def test_all_days_validated_before_any_manifest_changes_or_downloads(self):
        s3, _, row = self.setup_source()
        invalid = dict(row, date='2026-11-02')
        request = dict(id='test-audio-only', requests=[row, invalid])
        original_keys = set(s3.objects)
        with patch.object(download.audio_engine, 'audio') as audio:
            with self.assertRaises(ValueError):
                download.run(s3, request)
        audio.assert_not_called()
        self.assertEqual(set(s3.objects), original_keys)

    def test_download_reuses_audio_engine_and_saves_canonical_verified_identity(self):
        s3, _, row = self.setup_source()
        key, data, _ = download.prepare_day(s3, row)
        etag = download.archive.write_json(s3, key, data, None)
        call = data['calls'][0]
        identity = dict(sha256='a'*64, size_bytes=25, duration_seconds=3.0,
                        key=key.rsplit('/', 1)[0] + '/' + call['original_filename'])
        with patch.object(download.audio_engine, 'audio', return_value=(Path('temp'), identity)), \
             patch.object(download.audio_engine, 'worker') as asr:
            result = download.download_day(s3, key, data, etag)
        asr.assert_not_called()
        stored, _ = download.archive.read_json(s3, key)
        self.assertEqual(result['downloaded'], 1)
        self.assertTrue(stored['calls'][0]['audio_storage']['verified'])
        self.assertEqual(stored['calls'][0]['audio_storage']['bucket'], 'utah-county-radio')

    def test_rate_limit_stops_request_and_checkpoints_error(self):
        s3, _, row = self.setup_source()
        key, data, _ = download.prepare_day(s3, row)
        etag = download.archive.write_json(s3, key, data, None)
        error = HTTPError('source', 429, 'Too many requests', {}, None)
        with patch.object(download.audio_engine, 'audio', side_effect=error) as audio:
            with self.assertRaises(HTTPError):
                download.download_day(s3, key, data, etag)
        audio.assert_called_once()
        stored, _ = download.archive.read_json(s3, key)
        self.assertIn('429', stored['calls'][0]['download_error'])
        self.assertFalse(stored['calls'][0]['audio_downloaded'])

    def test_500ms_delay_after_single_failed_attempt_and_no_retry_on_resume(self):
        s3, _, row = self.setup_source()
        key, data, _ = download.prepare_day(s3, row)
        etag = download.archive.write_json(s3, key, data, None)
        with patch.object(download.audio_engine, 'audio', side_effect=OSError('Source unavailable')) as audio, \
             patch.object(download.time, 'sleep') as sleep:
            download.download_day(s3, key, data, etag, pause_ms=500)
            saved, etag = download.archive.read_json(s3, key)
            download.download_day(s3, key, saved, etag, pause_ms=500)
        audio.assert_called_once()
        self.assertEqual(audio.call_args.kwargs['pause_ms'], 500)
        sleep.assert_called_once_with(.5)
        self.assertIn('source_attempted_at', saved['calls'][0])

    def test_saved_audio_and_interrupted_attempt_are_skipped_without_source_request(self):
        for state in [dict(audio_status='downloaded', audio_storage={'verified': True}),
                      dict(source_attempted_at='2026-12-27T00:00:00Z')]:
            s3, _, row = self.setup_source()
            key, data, _ = download.prepare_day(s3, row)
            data['calls'][0].update(state)
            etag = download.archive.write_json(s3, key, data, None)
            with patch.object(download.audio_engine, 'audio') as audio, patch.object(download.time, 'sleep') as sleep:
                download.download_day(s3, key, data, etag, pause_ms=500)
            audio.assert_not_called()
            sleep.assert_not_called()

    def test_delay_validation_and_shared_half_second_reservation(self):
        s3, _, row = self.setup_source()
        request = dict(id='test-no-retry', requests=[row], pause_ms=500, retry_failed=False)
        self.assertEqual(download.request_rows(request), [row])
        for value in [True, -1, 499, '500']:
            with self.assertRaises(ValueError):
                download.request_rows(dict(request, pause_ms=value))
        with self.assertRaises(ValueError):
            download.request_rows(dict(request, retry_failed=True))
        with patch.object(download.audio_engine.time, 'time', return_value=100):
            download.audio_engine.reserve_download(s3, pause_ms=500)
        state, _ = download.archive.read_json(s3, 'locks/county-source-audio-rate.json')
        self.assertEqual(state['next_request_at'], 100.5)

    def test_no_collection_or_asr_dependencies_in_download_workflow(self):
        text = (Path(__file__).parents[1] / '.github/workflows/county-download-audio.yml').read_text()
        self.assertNotIn('faster-whisper', text)
        self.assertNotIn('playwright', text.lower())
        self.assertNotIn('self-hosted', text)
        self.assertIn('scripts/download_saved_county_audio.py', text)


if __name__ == '__main__':
    unittest.main()

