#!/usr/bin/env python3
"""Generate TG 6036 receiver drafts without modifying published clip lists."""
import argparse
import concurrent.futures
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime
from zoneinfo import ZoneInfo
import transcribe_radio_batches as batches
from radio_config import archive_path, valid_day
from r2_audio import client_and_bucket, read_verified, object_key
from transcribe_afpd_radio import ROOT, write

def merged_archive(root, day, client, bucket):
    valid_day(day)
    folder = archive_path(root, day, 6036)
    source = root / 'records-pending-review/openmhz-metadata/6036' / day / 'receiver-metadata.json'
    manifest = json.loads(source.read_text())
    if manifest['date'] != day or manifest['talkgroup'] != 6036 or manifest['count'] != len(manifest['records']):
        raise ValueError('Receiver manifest identity/count mismatch')
    public_path = folder / 'calls.json'
    public = json.loads(public_path.read_text()) if public_path.exists() else {'calls': []}
    calls = {c['original_filename']: copy.deepcopy(c) for c in public['calls']}
    metadata_only = 0
    for row in manifest['records']:
        c = copy.deepcopy(row.get('normalized_call'))
        if c is None:
            if row['archive_call_id'] not in {x['id'] for x in public['calls']}:
                raise ValueError('Existing receiver record has no public counterpart')
            continue
        name = c['original_filename']
        if name in calls:
            if calls[name].get('sha256') != c.get('sha256'):
                raise ValueError('Conflicting audio identity')
            continue
        if not c.get('sha256') or not c.get('size_bytes'):
            metadata_only += 1
            continue
        calls[name] = c
    blocked = []
    def verify(c):
        name = c['original_filename']
        if name != f"dcfems-6036-{c['epoch']}.m4a" or datetime.fromtimestamp(c['epoch'], ZoneInfo('America/Denver')).date().isoformat() != day:
            raise ValueError('Receiver filename/date mismatch')
        key = c.get('audio_storage', {}).get('key') or c.get('pending_r2_key') or object_key(folder.name, name)
        if key not in (object_key(folder.name, name), 'records/' + object_key(folder.name, name)):
            raise ValueError('Unexpected R2 key')
        try:
            read_verified(client, bucket, key, c['sha256'], c['size_bytes'])
        except Exception as e:
            if getattr(e, 'response', {}).get('Error', {}).get('Code') in ('NoSuchKey', '404', 'NotFound'):
                blocked.append(name)
                return None
            raise
        c.pop('audio_status', None)
        c['audio_storage'] = {'provider':'r2', 'bucket':bucket, 'key':key,
                             'sha256':c['sha256'], 'size_bytes':c['size_bytes'], 'verified':True}
        return c
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        ready = [c for c in pool.map(verify, calls.values()) if c is not None]
    ready.sort(key=lambda c: (c['epoch'], c['original_filename']))
    print(f'R2 VERIFIED {day}: {len(ready)} recordings; {len(blocked)} missing objects; {metadata_only} metadata-only', flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write(f'{day}: {len(ready)} verified recordings; {len(blocked)} missing objects; {metadata_only} metadata-only.\n')
    return folder, {'date':day, 'talkgroup':6036, 'count':len(ready), 'calls':ready, 'coverage':'unverified'}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--day', required=True)
    p.add_argument('--audio-dir', required=True)
    p.add_argument('--model-dir', required=True)
    args = p.parse_args()
    client, bucket = client_and_bucket()
    folder, data = merged_archive(ROOT, args.day, client, bucket)
    if not data['calls']:
        print('No verified audio available')
        return
    directory = ROOT / 'transcription-work/6036-receiver' / args.day
    identity = {'date':args.day, 'talkgroup':6036, 'records':[
        {k:c[k] for k in ('original_filename','epoch','sha256')} for c in data['calls']]}
    identity_path = directory / 'archive-identity.json'
    if identity_path.exists() and json.loads(identity_path.read_text()) != identity:
        raise ValueError('Receiver archive identity/order changed')
    write(identity_path, identity)
    batches.load_archive = lambda *a, **kw: (folder, data)
    batches.run(SimpleNamespace(date=args.day, talkgroup=6036, target_branch='staging',
        selection='missing', checkpoint_namespace='6036-receiver', batch_size=50,
        audio_dir=args.audio_dir, model_dir=args.model_dir))

if __name__ == '__main__':
    main()
