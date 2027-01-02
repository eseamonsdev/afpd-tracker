import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
import wave
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import pi_radio_transcribe as pi
from test_utah_county_openmhz import FakeR2, Missing


class PiR2(FakeR2):
    def __init__(self):
        super().__init__()
        self.metadata = {}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise Missing()
        b = self.objects[Key]
        return dict(ContentLength=len(b), ETag=hashlib.md5(b).hexdigest(),
                    Metadata=self.metadata.get(Key, {}))

    def copy_object(self, Bucket, Key, CopySource, CopySourceIfMatch,
                    MetadataDirective, ContentType, Metadata):
        source = self.objects[CopySource['Key']]
        if hashlib.md5(source).hexdigest() != CopySourceIfMatch.strip('"'):
            raise AssertionError('Source changed')
        self.objects[Key] = source
        self.metadata[Key] = Metadata


class PiTranscriptionTests(unittest.TestCase):
    def test_manifest_hash_survives_integral_float_json_round_trip(self):
        self.assertEqual(pi.digest({'duration': 1.0, 'nested': [2.0, 2.25]}),
                         pi.digest({'duration': 1, 'nested': [2, 2.25]}))

    def test_current_partial_day_saved_audio_is_accepted_generically(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        day = now.astimezone(pi.archive.ZONE).date().isoformat()
        start, end, base = pi.shared.transcription_identity(day, 2261)
        self.assertLessEqual(start, now)
        self.assertGreater(end, now)
        call = dict(id='saved-test', epoch=int(now.timestamp()), timestamp_utc=now.isoformat(),
            original_filename='receiver-test.m4a', displayed_seconds=1.0, sha256='1'*64,
            size_bytes=10, media_url='r2://'+pi.archive.BUCKET+'/'+base+'/receiver-test.m4a',
            audio_storage=dict(bucket=pi.archive.BUCKET, key=base+'/receiver-test.m4a',
                               verified=True, sha256='1'*64, size_bytes=10))
        doc = dict(system='dcfems', date=day, talkgroup=2261, coverage='partial', calls=[call])
        days = pi.shared.merge_documents([('snapshot', doc)])
        self.assertEqual(days[0]['count'], 1)
        self.assertNotEqual(days[0]['coverage'], 'complete')
        call['audio_storage']['verified'] = False
        with self.assertRaisesRegex(ValueError, 'Invalid saved R2'):
            pi.shared.normalize_call(call, day, 2261)

    def test_future_transcription_date_still_rejected(self):
        tomorrow = (datetime.now(pi.archive.ZONE).date()+timedelta(days=1)).isoformat()
        with self.assertRaisesRegex(ValueError, 'Future'):
            pi.shared.transcription_identity(tomorrow, 2261)

    def fixture(self, groups=(2261, 2923)):
        s3 = PiR2()
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b'\x00\x00'*1600)
        audio = buffer.getvalue()
        sha = hashlib.sha256(audio).hexdigest()
        md5 = hashlib.md5(audio).hexdigest()
        root = 'transcription-runs/pi-test'
        request = dict(id='pi-test', source='raspberry-pi', input_prefix=root+'/source-inputs',
            dates=['2026-12-24'], talkgroups=list(groups), expected_counts={}, manifest_sha256={},
            target_calls=2*len(groups), saved_audio_only=True, one_runner_per_day=True,
            passes=list(pi.KINDS), action='transcribe', results_bucket=pi.archive.BUCKET)
        docs = {}
        for group in groups:
            calls = []
            for i in range(2):
                epoch = int(datetime(2026, 12, 24, 9, 0, i*5, tzinfo=timezone.utc).timestamp())
                name = f'{group}-{epoch}.123_773281250.0-call_{i}.wav'
                source = 'raspberry-pi/utahco/2026/12/24/'+name
                key = pi.prefix('2026-12-24', group)+'/'+name
                s3.objects[source] = audio
                calls.append(dict(id=f'pi-{group}-{epoch}123-{i}', epoch=epoch,
                    start_time_ms=epoch*1000+123, filename_start_time_ms=epoch*1000+123,
                    timestamp_utc=datetime.fromtimestamp(epoch+.123, timezone.utc).isoformat(),
                    original_filename=name, source_audio_key=source, source_md5=md5,
                    sha256=sha, size_bytes=len(audio), audio_duration_seconds=.1, radio_ids=['14590038'],
                    audio_storage=dict(provider='r2', bucket=pi.archive.BUCKET, key=key,
                                       sha256=sha, size_bytes=len(audio), verified=True)))
            for c in calls:
                c['wav_filename'] = c['original_filename']
                c['wav_storage'] = c['audio_storage']
                c['source_wav_key'] = c['source_audio_key']
                c['wav_source_md5'] = c['source_md5']
                c['wav_duration_seconds'] = .1
                c['original_filename'] = c['wav_filename'][:-4]+'.m4a'
                c['source_audio_key'] = c['source_wav_key'][:-4]+'.m4a'
                compressed = b'compressed-playback-copy'
                s3.objects[c['source_audio_key']] = compressed
                c['source_md5'] = hashlib.md5(compressed).hexdigest()
                c['sha256'] = hashlib.sha256(compressed).hexdigest()
                c['size_bytes'] = len(compressed)
                c['audio_storage'] = dict(provider='r2', bucket=pi.archive.BUCKET,
                    key=pi.prefix('2026-12-24', group)+'/'+c['original_filename'],
                    sha256=c['sha256'], size_bytes=c['size_bytes'], verified=True)
            doc = dict(system='dcfems', source_provider='raspberry-pi', date='2026-12-24',
                       talkgroup=group, count=len(calls), calls=calls)
            request['manifest_sha256'][str(group)] = pi.digest(doc)
            request['expected_counts'][str(group)] = len(calls)
            docs[group] = doc
            pi.shared.save(s3, root+'/source-inputs/'+str(group)+'.json', doc)
        return s3, root, request, docs

    def test_prepare_copies_m4as_and_creates_one_worker_per_talkgroup(self):
        s3, root, request, docs = self.fixture()
        pi.prepare(s3, root, request)
        plan, _ = pi.archive.read_json(s3, root+'/plan.json')
        self.assertEqual(plan['total_calls'], 4)
        self.assertEqual([j['talkgroup'] for j in plan['jobs']], [2261, 2923])
        self.assertTrue(all(j['start'] == 0 and j['end'] == 2 for j in plan['jobs']))
        for doc in docs.values():
            for c in doc['calls']:
                self.assertEqual(s3.objects[c['source_audio_key']], s3.objects[c['audio_storage']['key']])
                self.assertIn(c['source_wav_key'], s3.objects)
                self.assertNotIn(c['wav_storage']['key'], s3.objects)
        pi.prepare(s3, root, request)  # An identical retry preserves the frozen plan.

    def test_manifest_tamper_is_rejected_before_canonical_writes(self):
        s3, root, request, docs = self.fixture()
        docs[2261]['calls'][0]['radio_ids'] = ['999']
        pi.shared.save(s3, root+'/source-inputs/2261.json', docs[2261])
        with self.assertRaisesRegex(ValueError, 'changed'):
            pi.prepare(s3, root, request)
        self.assertFalse(any(k.startswith('dcfems/') for k in s3.objects))

    def test_changed_source_m4a_is_rejected(self):
        s3, root, request, docs = self.fixture()
        s3.objects[docs[2261]['calls'][0]['source_audio_key']] = b'changed'
        with self.assertRaisesRegex(ValueError, 'differs'):
            pi.prepare(s3, root, request)

    def test_three_passes_context_and_resume_without_duplicate_work(self):
        s3, root, request, docs = self.fixture(groups=(2261,))
        pi.prepare(s3, root, request)
        fake = types.SimpleNamespace(WhisperModel=lambda *a, **kw: object())
        seen = []
        def asr(model, source, cfg, duration, prompt=None):
            seen.append((Path(source).name, prompt))
            return {'text': 'heard '+Path(source).name}
        with patch.dict(sys.modules, {'faster_whisper': fake}), \
                patch.object(pi.shared.importlib.metadata, 'version', return_value='1.2.1'), \
                patch.object(pi.shared, 'asr', side_effect=asr), \
                patch.object(pi.shared.subprocess, 'run'):
            pi.shared.worker(s3, root, 0, '/tmp/pi-model-test')
            self.assertEqual(len(seen), 6)
            self.assertEqual(sum(name == 'filtered.wav' for name, _ in seen), 2)
            self.assertEqual(sum(name.endswith('.m4a') for name, _ in seen), 4)
            self.assertTrue(seen[-1][1])
            pi.shared.worker(s3, root, 0, '/tmp/pi-model-test')
            self.assertEqual(len(seen), 6)
            cfg, signature = pi.shared.config()
            key = pi.shared.result_key(docs[2261], docs[2261]['calls'][0], signature)
            record, _ = pi.archive.read_json(s3, key)
            record['passes'] = {'original': record['passes']['original']}
            pi.shared.save(s3, key, record)
            pi.shared.worker(s3, root, 0, '/tmp/pi-model-test')
            self.assertEqual(len(seen), 8)
        pi.shared.report(s3, root)
        status, _ = pi.archive.read_json(s3, root+'/status.json')
        self.assertFalse(status['consolidation_pending'])
        self.assertEqual(status['consolidation']['complete'], 2)
        self.assertEqual(status['consolidation']['updated'], 2)
        canonical, _ = pi.archive.read_json(s3, 'dcfems/2261/2026-12-24/calls.json')
        for call in canonical['calls']:
            self.assertTrue(call['transcript_passes_complete'])
            self.assertEqual(set(call['transcript_passes']), set(pi.KINDS))


if __name__ == '__main__':
    unittest.main()
