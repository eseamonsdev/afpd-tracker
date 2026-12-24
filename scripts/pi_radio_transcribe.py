#!/usr/bin/env python3
"""Pi M4A input adapter for the existing county three-pass R2 workflow."""
import hashlib
import concurrent.futures
import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import utah_county_openmhz as archive
import utah_county_transcribe as shared

KINDS = ('original', 'filtered', 'context')


def digest(data):
    # JSON transports may round-trip 1.0 as 1; that does not change the manifest.
    def normalize(value):
        if isinstance(value, dict):
            return {k: normalize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [normalize(v) for v in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    return hashlib.sha256(json.dumps(normalize(data), sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode()).hexdigest()


def prefix(day, group):
    if not isinstance(group, int) or not 1 <= group <= 65535:
        raise ValueError('Invalid talkgroup')
    if datetime.strptime(day, '%Y-%m-%d').date().isoformat() != day:
        raise ValueError('Invalid date')
    return f'dcfems/{group}/{day}'


def validate_manifest(data, request, group):
    day = request['dates'][0]
    base = prefix(day, group)
    if (data.get('system'), data.get('source_provider'), data.get('date'), data.get('talkgroup')) != (
            'dcfems', 'raspberry-pi', day, group):
        raise ValueError('Pi manifest identity mismatch')
    if digest(data) != request['manifest_sha256'][str(group)]:
        raise ValueError('Pi manifest changed since request')
    calls = data['calls']
    if data['count'] != len(calls) or len(calls) != request['expected_counts'][str(group)]:
        raise ValueError('Pi manifest count mismatch')
    ids = set()
    names = set()
    for call in calls:
        name = call['original_filename']
        match = re.fullmatch(r'(\d+)-(\d+)\.(\d{3})_(\d+(?:\.\d+)?)-call_(\d+)\.m4a', name)
        if (not match or int(match[1]) != group
                or int(match[2])*1000+int(match[3]) != call['filename_start_time_ms']):
            raise ValueError('M4A filename/capture identity mismatch')
        if datetime.fromtimestamp(call['filename_start_time_ms']/1000,
                ZoneInfo('America/Denver')).date().isoformat() != day:
            raise ValueError('M4A filename is outside the requested date')
        stamp = datetime.fromisoformat(call['timestamp_utc'].replace('Z', '+00:00'))
        if (stamp.tzinfo is None or int(stamp.timestamp()) != call['epoch']
                or stamp.astimezone(ZoneInfo('America/Denver')).date().isoformat() != day):
            raise ValueError('M4A timestamp mismatch')
        storage = call['audio_storage']
        if (storage.get('bucket'), storage.get('key'), storage.get('verified')) != (
                archive.BUCKET, base+'/'+name, True):
            raise ValueError('M4A storage identity mismatch')
        raw_prefix = 'raspberry-pi/utahco/'+day.replace('-', '/')+'/'
        if (call.get('source_audio_key') != raw_prefix+name
                or not re.fullmatch(r'[0-9a-f]{32}', call.get('source_md5', ''))):
            raise ValueError('Raw Pi source identity mismatch')
        if (not re.fullmatch(r'[0-9a-f]{64}', storage.get('sha256', '')) or storage.get('size_bytes', 0) <= 0
                or not 0 < call['audio_duration_seconds'] < 86400):
            raise ValueError('M4A digest/size/duration mismatch')
        playback = call['audio_storage']
        if (call.get('source_audio_key') != raw_prefix+call['original_filename']
                or not re.fullmatch(r'[0-9a-f]{32}', call.get('source_md5', ''))
                or (playback.get('bucket'), playback.get('key'), playback.get('verified')) != (
                    archive.BUCKET, base+'/'+call['original_filename'], True)
                or playback.get('sha256') != call['sha256'] or playback.get('size_bytes') != call['size_bytes']
                or not re.fullmatch(r'[0-9a-f]{64}', call['sha256']) or call['size_bytes'] <= 0):
            raise ValueError('M4A playback identity mismatch')
        if not re.fullmatch(r'pi-[0-9-]+', call['id']) or call['id'] in ids or name in names:
            raise ValueError('Duplicate or invalid Pi call')
        ids.add(call['id'])
        names.add(name)
    if calls != sorted(calls, key=lambda c: (c['start_time_ms'], c['id'])):
        raise ValueError('Pi manifest is not chronological')
    return data


def canonicalize(s3, data):
    """Copy verified M4As into the standard layout; retain raw Pi originals."""
    def head(key):
        try:
            return s3.head_object(Bucket=archive.BUCKET, Key=key)
        except Exception as error:
            if getattr(error, 'response', {}).get('Error', {}).get('Code') in ('NoSuchKey', '404', 'NotFound'):
                return None
            raise

    def copy_format(storage, source_key, md5):
        target = head(storage['key'])
        if target is None:
            source = head(source_key)
            if (source is None or source['ContentLength'] != storage['size_bytes']
                    or source['ETag'].strip('"') != md5):
                raise ValueError('Raw Pi audio differs from frozen inventory')
            s3.copy_object(Bucket=archive.BUCKET, Key=storage['key'],
                CopySource={'Bucket': archive.BUCKET, 'Key': source_key},
                CopySourceIfMatch=source['ETag'], MetadataDirective='REPLACE',
                ContentType='audio/wav' if storage['key'].endswith('.wav') else 'audio/mp4',
                Metadata={'sha256': storage['sha256'], 'source': 'raspberry-pi'})
            target = head(storage['key'])
        if (target is None or target['ContentLength'] != storage['size_bytes']
                or target['ETag'].strip('"') != md5
                or target.get('Metadata', {}).get('sha256') != storage['sha256']):
            raise ValueError('Canonical audio verification failed or existing object conflicts')

    def copy(call):
        storage = call['audio_storage']
        copy_format(storage, call['source_audio_key'], call['source_md5'])
        metadata = dict(call_id=call['id'], epoch=call['epoch'], bucket=archive.BUCKET,
            key=storage['key'], sha256=call['sha256'], size_bytes=call['size_bytes'],
            duration_seconds=call['audio_duration_seconds'], verified=True,
            source_provider='raspberry-pi', source_key=call['source_audio_key'],
            wav_storage=call['wav_storage'])
        key = prefix(data['date'], data['talkgroup'])+'/audio-metadata/'+call['id']+'.json'
        old, _ = archive.read_json(s3, key)
        if old is not None and old != metadata:
            raise ValueError('Canonical audio metadata conflicts')
        if old is None:
            shared.save(s3, key, metadata)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(copy, data['calls']))
    key = prefix(data['date'], data['talkgroup'])+'/calls.json'
    old, _ = archive.read_json(s3, key)
    if old is not None and old != data:
        raise ValueError('Canonical manifest conflicts')
    if old is None:
        shared.save(s3, key, data)


def prepare(s3, root, request):
    if (request.get('saved_audio_only') is not True or request.get('one_runner_per_day') is not True
            or request.get('passes') != list(KINDS) or len(request['dates']) != 1
            or request.get('action') != 'transcribe' or request.get('results_bucket') != archive.BUCKET):
        raise ValueError('Pi request must use saved M4As and three passes, one job per group')
    cfg, signature = shared.config()
    jobs = []
    total = 0
    documents = []
    if request.get('input_prefix') != root+'/source-inputs':
        raise ValueError('Unexpected frozen Pi source prefix')
    for group in sorted(request['talkgroups']):
        key = request['input_prefix']+'/'+str(group)+'.json'
        data, _ = archive.read_json(s3, key)
        if data is None:
            raise ValueError('Missing canonical Pi manifest: '+key)
        validate_manifest(data, request, group)
        documents.append(data)
        jobs.append(dict(part=len(jobs), date=data['date'], talkgroup=group,
                         start=0, end=len(data['calls'])))
        total += len(data['calls'])
    if total != request['target_calls'] or len(jobs) != len(set(request['talkgroups'])):
        raise ValueError('Pi request scope/count mismatch')
    for data in documents:
        canonicalize(s3, data)
    identity = dict(settings_sha256=signature, manifest_sha256=request['manifest_sha256'],
                    jobs=jobs, total_calls=total, source_provider='raspberry-pi')
    previous, _ = archive.read_json(s3, root+'/plan.json')
    if previous is not None and any(previous.get(k) != v for k, v in identity.items()):
        raise ValueError('Existing Pi plan differs; use a new request ID')
    if previous is None:
        for data in documents:
            shared.save(s3, f"{root}/inputs/{data['talkgroup']}/{data['date']}.json", data)
        shared.save(s3, root+'/plan.json', dict(identity, bucket=archive.BUCKET, settings=cfg,
                                               schema_version=1, days=len(jobs)))
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            f.write('matrix='+json.dumps({'include': jobs}, separators=(',', ':'))+'\n')
            f.write('has_work=true\n')
    print(json.dumps({'calls': total, 'jobs': len(jobs), 'audio_format': 'm4a'}), flush=True)
