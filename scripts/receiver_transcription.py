"""Read-only merged TG 6001 receiver archive for recovery ASR.

Existing published archives and their checkpoints remain untouched. A distinct
checkpoint namespace preserves the original indices when recovered clips fill
gaps in dates that were already collected.
"""
import copy
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from radio_config import archive_path, valid_day
from r2_audio import stored_audio

SELECTION = 'receiver_missing'
NAMESPACE = '6001-receiver'
START = '2026-06-30'
END = '2026-09-30'


def read(path):
    return json.loads(path.read_text())


def archive(root, day):
    valid_day(day)
    if not START <= day <= END:
        raise ValueError('Receiver recovery date outside authorized archive')
    folder = archive_path(root, day, 6001)
    imported_path = Path(root) / 'records-pending-review/openmhz-metadata/car-to-car' / day / 'calls.json'
    imported = read(imported_path)
    public_path = folder / 'calls.json'
    public = read(public_path) if public_path.exists() else None
    for doc in (imported, public):
        if doc is not None and (doc['date'] != day or doc['talkgroup'] != 6001 or doc['count'] != len(doc['calls'])):
            raise ValueError('Unexpected receiver/archive identity')
    calls = {}
    for call in (public or {}).get('calls', []):
        name = call['original_filename']
        if name in calls:
            raise ValueError('Duplicate canonical filename in existing archive')
        calls[name] = copy.deepcopy(call)
    for call in imported['calls']:
        if not stored_audio(call, folder.name):
            continue
        name = call['original_filename']
        existing = calls.get(name)
        if existing is None:
            calls[name] = copy.deepcopy(call)
        elif not stored_audio(existing, folder.name):
            # Never attach different audio to an existing transcript/checkpoint identity.
            if existing.get('sha256') == call['sha256'] or (
                    not existing.get('sha256') and call.get('existing_openmhz_call_id') == existing.get('id')):
                for key in ('sha256', 'size_bytes', 'audio_duration_seconds', 'source_duration_matches', 'audio_storage'):
                    existing[key] = copy.deepcopy(call[key])
                existing.pop('audio_status', None)
        elif existing['sha256'] != call['sha256']:
            print('Conflicting receiver file withheld: ' + name, flush=True)
    # Unavailable audio remains in the source manifest, not in the ASR work set.
    ready = sorted((c for c in calls.values() if stored_audio(c, folder.name)),
                   key=lambda c: c['epoch'])
    for c in ready:
        if (c['original_filename'] != f"dcfems-6001-{c['epoch']}.m4a"
                or datetime.fromtimestamp(c['epoch'], ZoneInfo('America/Denver')).date().isoformat() != day):
            raise ValueError('Receiver file does not match canonical date/epoch')
    data = {'date': day, 'talkgroup': 6001, 'coverage': 'unverified',
            'count': len(ready), 'calls': ready}
    return folder, data, public


def prior_passes(root, day, public, data, signature):
    """Reuse verified existing ASR without altering legacy checkpoint indices."""
    if public is None:
        return {}
    old = public['calls']
    current = {c['original_filename']: (i, c) for i, c in enumerate(data['calls'])}
    result = {}
    for path in sorted((Path(root) / 'transcription-work/6001' / day).glob('batch-*.json')):
        saved = read(path)
        if (saved['date'] != day or saved.get('talkgroup', 6001) != 6001
                or saved['settings_sha256'] != signature):
            continue
        for name, record in saved['clips'].items():
            if name not in current:
                continue
            i, call = current[name]
            j = record.get('index', 0) - 1
            if (not 0 <= j < len(old) or old[j]['original_filename'] != name
                    or record.get('sha256') != call['sha256'] or record.get('epoch') != call['epoch']):
                continue
            passes = record.get('passes', {})
            if not set(passes) <= {'original', 'filtered', 'context'}:
                continue
            record = copy.deepcopy(record)
            record['index'] = i + 1
            # Context is safe to reuse for completed clips only. New context
            # passes use the merged archive's chronological preceding calls.
            if set(passes) != {'original', 'filtered', 'context'}:
                record['passes'].pop('context', None)
            result[name] = record
    return result
