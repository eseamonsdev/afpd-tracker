import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import utah_county_openmhz as archive


class Missing(Exception):
    response = {'Error': {'Code': 'NoSuchKey'}}


class FakeR2:
    def __init__(self):
        self.objects = {}
        self.writes = []

    def head_bucket(self, Bucket):
        if Bucket != archive.BUCKET:
            raise AssertionError('Unexpected bucket')

    def get_paginator(self, operation_name):
        if operation_name != 'list_objects_v2':
            raise AssertionError('Unexpected paginator operation: '+operation_name)
        storage = self

        class ObjectPaginator:
            def paginate(self, Bucket, Prefix='', PaginationConfig=None):
                storage.head_bucket(Bucket)
                size = (PaginationConfig or {}).get('PageSize', 1000)
                if not isinstance(size, int) or size <= 0:
                    raise AssertionError('Invalid paginator page size')
                keys = sorted(k for k in storage.objects if k.startswith(Prefix))
                if not keys:
                    yield {'Contents': []}
                    return
                for start in range(0, len(keys), size):
                    yield {'Contents': [{'Key': k} for k in keys[start:start+size]]}

        return ObjectPaginator()

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise Missing()
        content = self.objects[Key]
        return {'Body': io.BytesIO(content), 'ETag': hashlib.md5(content).hexdigest()}

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None, **kwargs):
        old = self.objects.get(Key)
        if IfMatch and (old is None or hashlib.md5(old).hexdigest() != IfMatch):
            raise AssertionError('Stale metadata overwrite')
        if IfNoneMatch and old is not None:
            raise AssertionError('Existing object overwritten')
        self.objects[Key] = Body
        self.writes.append((Bucket, Key))
        return {'ETag': hashlib.md5(Body).hexdigest()}


def fixture():
    raw = dict(date='2026-11-01', talkgroup=6018, system='dcfems',
               timezone='America/Denver', calls=[{
                   '_id': 'test-call', 'talkgroupNum': 6018,
                   'time': '2026-11-01T09:00:00Z', 'len': 2,
                   'url': 'https://media2.openmhz.com/media/dcfems/6018/dcfems-6018-1793523600.m4a',
                   'srcList': [{'src': 14750139}, {'src': 0}, {'src': 14750139}]}])
    summary = {k: raw[k] for k in ('date', 'talkgroup', 'system', 'timezone')}
    summary.update(status='complete', count=1, olderBoundaryReached=True,
                   newerBoundaryReached=True)
    return raw, summary


class UtahCountyArchiveTests(unittest.TestCase):
    def normalized(self):
        raw, summary = fixture()
        return archive.normalize(raw, summary, raw['date'], raw['talkgroup'])

    def test_fake_r2_paginator_filters_prefix_and_lists_every_page(self):
        s3 = FakeR2()
        s3.objects.update({'a/2': b'2', 'b/1': b'3', 'a/1': b'1'})
        paginator = s3.get_paginator('list_objects_v2')
        pages = list(paginator.paginate(Bucket=archive.BUCKET, Prefix='a/',
                                       PaginationConfig={'PageSize': 1}))
        self.assertEqual(pages, [{'Contents': [{'Key': 'a/1'}]},
                                 {'Contents': [{'Key': 'a/2'}]}])
        self.assertEqual(list(paginator.paginate(Bucket=archive.BUCKET, Prefix='missing/')),
                         [{'Contents': []}])
        with self.assertRaises(AssertionError):
            s3.get_paginator('unsupported')
        with self.assertRaises(AssertionError):
            list(paginator.paginate(Bucket='wrong-bucket'))

    def test_audio_request_identifies_archive_and_preserves_source_url(self):
        call = self.normalized()['calls'][0]
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = call['media_url']
        response.read.return_value = b'original audio'
        probe = json.dumps({'streams': [{'codec_type': 'audio'}], 'format': {'duration': '2.1'}}).encode()
        with patch.object(archive.urllib.request, 'urlopen', return_value=response) as open_url, \
                patch.object(archive.subprocess, 'check_output', return_value=probe):
            self.assertEqual(archive.fetch_audio(call, 6018), (b'original audio', 2.1))
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, call['media_url'])
        self.assertEqual(request.get_header('User-agent'), 'afpd-tracker-archive/1.0')
        self.assertEqual(open_url.call_args.kwargs['timeout'], 60)

    def test_audio_denial_is_not_retried_or_sent_to_another_host(self):
        call = self.normalized()['calls'][0]
        error = HTTPError(call['media_url'], 403, 'Forbidden', {}, None)
        with patch.object(archive.urllib.request, 'urlopen', side_effect=error) as open_url:
            with self.assertRaises(HTTPError):
                archive.fetch_audio(call, 6018)
        self.assertEqual(open_url.call_count, 1)

    def test_dst_boundaries_and_identity(self):
        data = self.normalized()
        self.assertEqual(data['start_utc'], '2026-11-01T06:00:00+00:00')
        self.assertEqual(data['end_utc_exclusive'], '2026-11-02T07:00:00+00:00')
        self.assertEqual(data['calls'][0]['radio_ids'], ['14750139'])
        self.assertEqual(data['calls'][0]['original_filename'], 'dcfems-6018-1793523600.m4a')

    def test_incomplete_or_wrong_channel_not_published(self):
        raw, summary = fixture()
        summary['olderBoundaryReached'] = False
        with self.assertRaises(ValueError):
            archive.normalize(raw, summary, raw['date'], 6018)
        summary['olderBoundaryReached'] = True
        raw['calls'][0]['talkgroupNum'] = 6001
        with self.assertRaises(ValueError):
            archive.normalize(raw, summary, raw['date'], 6018)
        for group in (0, -1, 65536, True, '6001', 6018.0):
            with self.subTest(group=group), self.assertRaises(ValueError):
                archive.identity('2026-11-01', group)

    def test_additional_and_unidentified_groups_preserve_ids_and_paths(self):
        for group in (1, 5922, 6001, 6002, 6036, 6227, 65535):
            with self.subTest(group=group):
                raw, summary = fixture()
                raw['talkgroup'] = summary['talkgroup'] = group
                call = raw['calls'][0]
                call['talkgroupNum'] = group
                call['url'] = call['url'].replace('6018', str(group))
                data = archive.normalize(raw, summary, raw['date'], group)
                self.assertEqual(data['talkgroup_name'], f'Unidentified Talkgroup {group}')
                self.assertEqual(data['calls'][0]['radio_ids'], ['14750139'])
                self.assertEqual(data['calls'][0]['original_filename'], f'dcfems-{group}-1793523600.m4a')
                self.assertEqual(archive.identity(raw['date'], group)[2], f'dcfems/{group}/2026-11-01')

    def test_metadata_command_saves_new_group_without_fetching_audio(self):
        raw, summary = fixture()
        raw['talkgroup'] = summary['talkgroup'] = 6002
        raw['calls'][0]['talkgroupNum'] = 6002
        raw['calls'][0]['url'] = raw['calls'][0]['url'].replace('6018', '6002')
        s3 = FakeR2()
        with tempfile.TemporaryDirectory() as temp:
            source, report = Path(temp) / 'calls.json', Path(temp) / 'summary.json'
            source.write_text(json.dumps(raw))
            report.write_text(json.dumps(summary))
            argv = ['archive', 'metadata', '--date', raw['date'], '--talkgroup', '6002',
                    '--input', str(source), '--summary', str(report)]
            with patch.object(sys, 'argv', argv), patch.object(archive, 'client', return_value=s3), \
                    patch.object(archive, 'fetch_audio', side_effect=AssertionError('No audio')), \
                    patch.object(archive, 'download', side_effect=AssertionError('No downloads')):
                archive.main()
        self.assertEqual(set(s3.objects), {'dcfems/6002/2026-11-01/calls.json', 'index.json'})
        saved = json.loads(s3.objects['dcfems/6002/2026-11-01/calls.json'])
        self.assertEqual(saved['calls'][0]['audio_status'], 'pending')

    def test_source_url_and_day_boundary_rejected(self):
        raw, summary = fixture()
        raw['calls'][0]['url'] = 'https://example.com/clip.m4a'
        with self.assertRaises(ValueError):
            archive.normalize(raw, summary, raw['date'], 6018)
        raw, summary = fixture()
        raw['calls'][0]['time'] = '2026-11-02T07:00:00Z'
        with self.assertRaises(ValueError):
            archive.normalize(raw, summary, raw['date'], 6018)

    def test_recollection_preserves_progress_and_rejects_removal(self):
        old = self.normalized()
        old['calls'][0].update(audio_status='downloaded', transcript='Reviewed text', sha256='abc')
        merged = archive.merge_metadata(self.normalized(), old)
        self.assertEqual(merged['calls'][0]['transcript'], 'Reviewed text')
        self.assertEqual(merged['calls'][0]['audio_status'], 'downloaded')
        new = self.normalized()
        new['calls'] = []
        with self.assertRaises(ValueError):
            archive.merge_metadata(new, old)

    def test_audio_written_verified_and_rerun_skips_source(self):
        s3, data = FakeR2(), self.normalized()
        key = 'dcfems/6018/2026-11-01/calls.json'
        etag = archive.write_json(s3, key, data, None)
        with patch.object(archive, 'fetch_audio', return_value=(b'validated audio', 2.1)) as fetch:
            with patch.object(archive.time, 'sleep'):
                archive.download(s3, key, data, etag, 1000)
            self.assertEqual(fetch.call_count, 1)
        saved, etag = archive.read_json(s3, key)
        with patch.object(archive, 'fetch_audio', side_effect=AssertionError('Must not redownload')):
            archive.download(s3, key, saved, etag, 1000)
        self.assertTrue(all(bucket == 'utah-county-radio' for bucket, _ in s3.writes))
        self.assertEqual(json.loads(s3.objects['index.json'])['days'][0]['downloaded'], 1)

    def test_rate_limit_saves_pending_work_and_stops(self):
        s3, data = FakeR2(), self.normalized()
        second = copy.deepcopy(data['calls'][0])
        second['id'] = 'second'
        data['calls'].append(second)
        data['count'] = 2
        key = 'dcfems/6018/2026-11-01/calls.json'
        etag = archive.write_json(s3, key, data, None)
        error = HTTPError(data['calls'][0]['media_url'], 429, 'Too many requests', {}, None)
        with patch.object(archive, 'fetch_audio', side_effect=error) as fetch:
            with self.assertRaises(SystemExit):
                archive.download(s3, key, data, etag, 1000)
            self.assertEqual(fetch.call_count, 1)
        saved, _ = archive.read_json(s3, key)
        self.assertEqual(saved['calls'][0]['audio_status'], 'pending')
        self.assertEqual(saved['calls'][0]['download_error'], 'HTTP 429')

    def test_corrupt_existing_object_fails_without_source_download(self):
        s3, data = FakeR2(), self.normalized()
        c = data['calls'][0]
        object_key = 'dcfems/6018/2026-11-01/' + c['original_filename']
        c.update(audio_status='downloaded', sha256=hashlib.sha256(b'right').hexdigest(), size_bytes=5)
        c['audio_storage'] = dict(bucket=archive.BUCKET, key=object_key, sha256=c['sha256'], size_bytes=5, verified=True)
        s3.objects[object_key] = b'wrong'
        key = 'dcfems/6018/2026-11-01/calls.json'
        etag = archive.write_json(s3, key, data, None)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            archive.download(s3, key, data, etag, 1000)
        self.assertEqual(json.loads(s3.objects['index.json'])['days'][0]['failed'], 1)


if __name__ == '__main__':
    unittest.main()

