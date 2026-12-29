#!/usr/bin/env python3
"""Resolve validated, independent date/talkgroup/branch jobs for Actions."""
import argparse
import json
import hashlib
import os
from pathlib import Path
import re
import subprocess

from receiver_transcription import SELECTION, START, END
from radio_config import DEFAULT_PAUSE_MS, valid_branch, valid_day, valid_talkgroup, valid_pause_ms

REQUEST_FILES = {'audio': 'records-pending-review/openmhz-audio-request.json',
                 'transcribe': 'records-pending-review/openmhz-transcription-request.json'}


def requests(payload, default_branch='staging'):
    defaults = {k: payload[k] for k in ('talkgroup', 'target_branch', 'mode', 'proof', 'selection', 'pause_ms') if k in payload}
    rows = payload.get('requests')
    if rows is None:
        rows = [{'day': d} for d in payload['days']] if 'days' in payload else [payload]
    bulk_law2 = str(payload.get('talkgroup')) == '5922' and payload.get('selection') == 'missing'
    limit = 256 if bulk_law2 else 93 if payload.get('selection') == SELECTION else 32
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError(f'Provide one to {limit} date requests')
    result = []
    for entry in rows:
        row = {**defaults, **entry}
        mode = row.get('mode') or 'download'
        if mode not in ('download', 'recover'):
            raise ValueError('Audio mode must be download or recover')
        proof = row.get('proof') or ''
        if proof and not re.fullmatch(r'records-pending-review/openmhz-queues/[\w.-]+\.json', proof):
            raise ValueError('Proof must name a JSON file in the queue directory')
        result.append({'day': valid_day(row.get('day') or row.get('date')),
                       'talkgroup': valid_talkgroup(row.get('talkgroup', 6001)),
                       'target_branch': valid_branch(row.get('target_branch') or default_branch),
                       'mode': mode, 'proof': proof,
                       'pause_ms': valid_pause_ms(row.get('pause_ms', DEFAULT_PAUSE_MS))})
        if bulk_law2 and (result[-1]['talkgroup'] != 5922 or row.get('selection') != 'missing'):
            raise ValueError('Extended Law 2 queue must contain only missing Law 2 transcription')
        if limit > 32 and not bulk_law2 and row.get('selection') != SELECTION:
            raise ValueError('Extended queue is restricted to receiver recovery')
        if 'selection' in row:
            if row['selection'] not in ('all', 'afpd_missing', 'dispatch_missing', 'missing', SELECTION):
                raise ValueError('Unknown transcription selection')
            if row['selection'] == 'afpd_missing' and result[-1]['talkgroup'] != 5922:
                raise ValueError('AFPD selection requires Law 2')
            if row['selection'] == 'dispatch_missing' and result[-1]['talkgroup'] != 5922:
                raise ValueError('Dispatch selection requires Law 2')
            if row['selection'] == SELECTION and (result[-1]['talkgroup'] != 6001 or not START <= result[-1]['day'] <= END):
                raise ValueError('Receiver recovery is restricted to TG 6001 archive dates')
            result[-1]['selection'] = row['selection']
    if len({(r['day'], r['talkgroup'], r['target_branch']) for r in result}) != len(result):
        raise ValueError('Duplicate radio jobs in request')
    return result


def changed_paths(root, event):
    before = event.get('before', '')
    if re.fullmatch(r'[0-9a-f]{40}', before) and before != '0' * 40:
        cmd = ['git', 'diff', '--name-only', before, 'HEAD']
    else:
        cmd = ['git', 'show', '--pretty=format:', '--name-only', 'HEAD']
    return subprocess.check_output(cmd, cwd=root, text=True).splitlines()


def resolve(root, kind, env):
    # A reusable workflow inherits the caller's event name, including push.
    if env.get('INPUT_DAY') or env.get('GITHUB_EVENT_NAME') != 'push':
        return requests({'day': env.get('INPUT_DAY'), 'talkgroup': env.get('INPUT_TALKGROUP') or 6001,
                         'target_branch': env.get('INPUT_BRANCH') or 'staging',
                         'mode': env.get('INPUT_MODE') or 'download', 'proof': env.get('INPUT_PROOF') or '',
                         'pause_ms': env.get('INPUT_PAUSE_MS') or DEFAULT_PAUSE_MS,
                         **({'selection': env['INPUT_SELECTION']} if env.get('INPUT_SELECTION') else {})})
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    changed = changed_paths(root, event)
    request_file = REQUEST_FILES[kind]
    if request_file in changed and (root / request_file).is_file():
        return requests(json.loads((root / request_file).read_text()), env['GITHUB_REF_NAME'])
    result = []
    if kind == 'audio':
        for name in changed:
            if re.fullmatch(r'records-pending-review/openmhz-manifests/[\w.-]+\.json', name) and (root / name).is_file():
                data = json.loads((root / name).read_text())
                result.extend(requests({'day': data['date'], 'talkgroup': data['talkgroup']}, env['GITHUB_REF_NAME']))
    return list({(r['day'], r['talkgroup'], r['target_branch']): r for r in result}.values())


def filter_receiver_queue(root, rows):
    # Only recovered dates with ready, unfinished audio consume runner slots.
    import receiver_transcription as receiver
    import transcribe_radio_batches as batches
    settings = root / 'scripts/radio-transcription-settings.json'
    cfg = json.loads(settings.read_text())
    signature = hashlib.sha256(settings.read_bytes()).hexdigest()
    queue = []
    total = 0
    for row in sorted(rows, key=lambda r: r['day']):
        day = row['day']
        folder, data, public = receiver.archive(root, day)
        clips = receiver.prior_passes(root, day, public, data, signature)
        clips.update(batches.restore(root / 'transcription-work' / receiver.NAMESPACE / day, data, signature))
        ready, blocked = batches.available_targets(folder.name, data, batches.selected_indices(data, SELECTION), cfg, clips)
        count = sum(not batches.completed(clips.get(data['calls'][i]['original_filename'], {})) for i in ready)
        print(f'{day}: {count} remaining verified clips; {len(blocked)} blocked', flush=True)
        if count:
            queue.append(row)
            total += count
    print(f'RECEIVER QUEUE: {len(queue)} dates, {total} remaining clips', flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(f'Receiver queue: {len(queue)} dates, {total} remaining verified clips. Reconciliation remains separate.\n')
    return queue


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('kind', choices=REQUEST_FILES)
    a = p.parse_args()
    rows = resolve(Path.cwd(), a.kind, os.environ)
    if any(r.get('selection') == SELECTION for r in rows):
        if a.kind != 'transcribe' or not all(r.get('selection') == SELECTION for r in rows):
            raise ValueError('Receiver queue must be a standalone transcription request')
        rows = filter_receiver_queue(Path.cwd(), rows)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('matrix=' + json.dumps({'include': rows}, separators=(',', ':')) + '\n')
        output.write('max_parallel=' + str(len(rows) if a.kind == 'transcribe' and rows and all(r.get('selection') == SELECTION for r in rows) else 15) + '\n')
        output.write('has_work=' + str(bool(rows)).lower() + '\n')
    print(json.dumps(rows, indent=2))
