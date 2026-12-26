#!/usr/bin/env python3
"""Copy uploaded TG5922 recordings through a temporary, authenticated R2 helper.

Writes verified day manifests without changing existing clip numbers or text.
Source archives and any conflicting destination recordings are retained.
"""
import argparse
import collections
import copy
import concurrent.futures
import datetime
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
import uuid
from zoneinfo import ZoneInfo

PREFIX = 'afpd-talkgroup-zips/5922/'
SOURCE = re.compile(r'afpd-talkgroup-zips/5922/\d{1,2}/\d{1,2}/5922-\d+_[\w.-]+-call_\d+\.json')
MOUNTAIN = ZoneInfo('America/Denver')


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp-' + uuid.uuid4().hex)
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


def write_manifest(path, data):
    """Keep one complete call per line, matching the existing receiver archives."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = json.dumps({k:v for k,v in data.items() if k != 'calls'}, ensure_ascii=False, indent=2)
    content = header[:-2] + ',\n  "calls": [\n' + ',\n'.join(
        '    ' + json.dumps(c, ensure_ascii=False, separators=(',', ':')) for c in data['calls']) + '\n  ]\n}\n'
    temp = path.with_suffix(path.suffix + '.tmp-' + uuid.uuid4().hex)
    temp.write_text(content)
    temp.replace(path)


def request(url, token, route, payload):
    body = json.dumps(payload).encode()
    for attempt in range(5):
        req = urllib.request.Request(url + route, data=body, headers={
            'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
            'User-Agent': 'AFPD-5922-Archive-Import/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 4 or (isinstance(exc, urllib.error.HTTPError) and exc.code < 429):
                raise
            time.sleep(min(2 ** attempt, 10))


def inventory(url, token, month, work):
    path = work / f'inventory-{month}.json'
    if path.exists():
        return json.loads(path.read_text())
    rows, cursor, seen = [], None, set()
    while True:
        result = request(url, token, '/list', {'prefix': PREFIX + str(month) + '/', 'cursor': cursor})
        rows.extend(result['objects'])
        if not result['truncated']:
            break
        cursor = result['cursor']
        if not cursor or cursor in seen:
            raise ValueError('R2 inventory pagination stalled')
        seen.add(cursor)
    write_json(path, rows)
    print(json.dumps({'month': month, 'source_objects': len(rows), 'inventory_saved': True}), flush=True)
    return rows


def merge(day, recovered, old=None):
    """Append new calls; retain old identities, order, transcripts and reviews."""
    if old and (old['date'] != day or old['talkgroup'] != 5922 or old['count'] != len(old['calls'])):
        raise ValueError('Invalid existing Law 2 manifest')
    calls = copy.deepcopy((old or {}).get('calls', []))
    by_name = {c['original_filename']: c for c in calls}
    if len(by_name) != len(calls):
        raise ValueError('Duplicate existing filename')
    by_hash = collections.defaultdict(list)
    for previous in calls:
        if previous.get('sha256') and previous.get('audio_storage', {}).get('verified') is True:
            by_hash[previous['sha256']].append(previous)
    stats = collections.Counter(existing_calls=len(calls))
    for c in sorted(recovered, key=lambda c: (c['epoch'], c.get('source_metadata_path') or c['source_audio_key'])):
        stamp = datetime.datetime.fromtimestamp(c['epoch'], MOUNTAIN)
        storage = c.get('audio_storage') or {}
        if (stamp.date().isoformat() != day or c['talkgroup'] != 5922
                or storage.get('verified') is not True or storage.get('sha256') != c['sha256']
                or storage.get('size_bytes') != c['size_bytes']
                or storage.get('key') != f'openmhz/openmhz-afpd-law-2-{day}/' + c['original_filename']):
            raise ValueError('Unverified or inconsistent recovered recording')
        previous = by_name.get(c['original_filename'])
        if previous is None:
            identical = [p for p in by_hash.get(c['sha256'], [])
                         if abs(p['epoch'] - c['epoch']) <= 2 and p.get('size_bytes') == c['size_bytes']]
            if identical:
                previous = min(identical, key=lambda p: abs(p['epoch'] - c['epoch']))
                # Recorder/OpenMHz timestamps can differ by one second. Keep
                # the original identity and audio key, and attach its ZIP source.
                previous['radio_ids'] = list(dict.fromkeys(str(v) for v in (previous.get('radio_ids') or []) + c['radio_ids']))
                seen = {str(v.get('src')) for v in previous.get('srcList', [])}
                previous.setdefault('srcList', []).extend(v for v in c['srcList'] if str(v.get('src')) not in seen)
                reference = {'bucket': 'afpd-private-media', 'metadata_key': c['source_metadata_path'],
                             'audio_key': c['source_audio_key'], 'id': c['id']}
                if reference not in previous.setdefault('receiver_sources', []):
                    previous['receiver_sources'].append(reference)
                stats['duplicate_audio_merged'] += 1
                continue
        if previous:
            if previous.get('sha256') and previous['sha256'] != c['sha256']:
                raise ValueError('Existing manifest hash conflicts with recovered recording')
            previous['audio_storage'] = c['audio_storage']
            for field in ('sha256', 'size_bytes', 'audio_downloaded', 'audio_duration_seconds', 'source_duration_matches'):
                previous[field] = c[field]
            if previous.get('audio_status') == 'unavailable':
                previous.pop('audio_status', None)
                previous.pop('playback_url', None)
            previous['radio_ids'] = list(dict.fromkeys(str(v) for v in (previous.get('radio_ids') or []) + c['radio_ids']))
            source_list = list(previous.get('srcList') or [])
            seen = {str(x.get('src')) for x in source_list}
            for source in c['srcList']:
                if str(source.get('src')) not in seen:
                    source_list.append(source)
                    seen.add(str(source.get('src')))
            previous['srcList'] = source_list
            for field in ('frequency_hz', 'emergency', 'encrypted'):
                if previous.get(field) is None and c.get(field) is not None:
                    previous[field] = c[field]
            previous['radio_metadata_status'] = 'available' if previous['radio_ids'] else previous.get('radio_metadata_status', 'unavailable')
            previous.setdefault('receiver_sources', [])
            reference = {'bucket': 'afpd-private-media', 'metadata_key': c['source_metadata_path'],
                         'audio_key': c['source_audio_key'], 'id': c['id']}
            if reference not in previous['receiver_sources']:
                previous['receiver_sources'].append(reference)
            stats['merged_verified'] += 1
        else:
            calls.append(dict(c))
            by_name[c['original_filename']] = calls[-1]
            by_hash[c['sha256']].append(calls[-1])
            stats['new_verified'] += 1
    if len({c['id'] for c in calls}) != len(calls):
        raise ValueError('Duplicate clip ID')
    if any(not re.fullmatch(r'[\w.-]{1,150}', c['id']) for c in calls):
        raise ValueError('Unsafe clip ID')
    start = datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(), MOUNTAIN)
    end = start + datetime.timedelta(days=1)
    data = {**(old or {}), 'schema_version': 1, 'date': day, 'timezone': 'America/Denver',
            'system': 'dcfems', 'talkgroup': 5922, 'talkgroup_name': 'Law 2 Northeast',
            'start_utc': start.astimezone(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'),
            'end_utc_exclusive': end.astimezone(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'),
            'count': len(calls), 'calls': calls,
            'source_call_count': max((old or {}).get('source_call_count') or 0, len(calls), len(recovered)),
            'coverage': (old or {}).get('coverage', 'unknown'),
            'enableTranscription': (old or {}).get('enableTranscription', False),
            'receiver_coverage_note': 'Supplemented with all available uploaded TG5922 receiver recordings. Source reception and the ongoing upload may be incomplete. Existing clip order is retained; supplemental calls are appended.',
            'receiver_import': {'source_bucket': 'afpd-private-media', 'source_prefix': PREFIX,
                                'verified_source_records': len({c['source_audio_key'] for c in recovered}),
                                'receiver_clips': sum(c['id'].startswith('trunk-recorder-5922-') for c in calls)}}
    if old and old.get('archive_scope') and stats['new_verified']:
        data.setdefault('original_archive_scope', old['archive_scope'])
        data['archive_scope'] = 'Existing archive supplemented with available uploaded Law 2 receiver recordings'
    if not old:
        data['coverage_note'] = 'Receiver archive only; complete daily reception and complete source upload are not independently established.'
        data['collection'] = {'method': 'Trunk Recorder archive import', 'verified_r2_audio_count': len(calls)}
    return data, stats


def prepare_manifests(root, work):
    by_day, outcomes = collections.defaultdict(list), collections.Counter()
    issues = []
    for path in sorted(work.glob('batch-*.json')):
        for row in json.loads(path.read_text())['rows']:
            outcomes[row['status']] += 1
            if row['status'] in ('copied', 'existing'):
                by_day[row['date']].append(row['call'])
            else:
                issues.append(row)
    stats, days = collections.Counter(), {}
    for day, calls in sorted(by_day.items()):
        path = root / f'public/records/openmhz/openmhz-afpd-law-2-{day}/calls.json'
        old = json.loads(path.read_text()) if path.exists() else None
        data, counts = merge(day, calls, old)
        write_manifest(path, data)
        stats.update(counts)
        days[day] = dict(counts)
    available = {(day, c['original_filename']) for day, calls in by_day.items() for c in calls}
    unique_sources = {c['source_audio_key'] for calls in by_day.values() for c in calls}
    receiver_clips = 0
    for day in days:
        data = json.loads((root / f'public/records/openmhz/openmhz-afpd-law-2-{day}/calls.json').read_text())
        receiver_clips += data['receiver_import']['receiver_clips']
    report = {'source_prefix': PREFIX, 'outcomes': dict(outcomes), 'totals': dict(stats), 'days': days,
              'verified_source_audio_files': len(unique_sources), 'verified_canonical_audio_files': len(available),
              'receiver_clips_added': receiver_clips,
              'issues': issues, 'coverage': 'Only files available at the saved inventory snapshot; not a complete reception claim.'}
    write_json(root / 'records-pending-review/receiver-5922-import-summary.json', report)
    print(json.dumps({'manifests_prepared': len(days), 'outcomes': dict(outcomes), 'totals': dict(stats), 'issues': len(issues)}), flush=True)
    return report


def run(args):
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if args.prepare_only:
        return prepare_manifests(args.root.resolve(), work)
    token = json.loads(args.auth.read_text())['token']
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(lambda month: inventory(args.url, token, month, work), (7, 8, 9, 10, 11, 12)):
            rows.extend(result)
    keys = {r['key'] for r in rows}
    sidecars = sorted(k for k in keys if SOURCE.fullmatch(k) and k[:-5] + '.m4a' in keys)
    skipped = sorted(k for k in keys if SOURCE.fullmatch(k) and k[:-5] + '.m4a' not in keys)
    write_json(work / 'snapshot-summary.json', {'objects': len(rows), 'paired_recordings': len(sidecars), 'sidecars_without_audio': skipped,
                                               'audio_without_sidecar': sorted(k for k in keys if k.endswith('.m4a') and k[:-4] + '.json' not in keys)})
    print(json.dumps({'inventory_complete': True, 'objects': len(rows), 'paired_recordings': len(sidecars), 'missing_audio': len(skipped)}), flush=True)
    batches = [sidecars[i:i+40] for i in range(0, len(sidecars), 40)]
    def process(item):
        index, chunk = item
        path = work / f'batch-{index:05d}.json'
        if path.exists():
            result = json.loads(path.read_text())
            if result['source_keys'] != chunk:
                raise ValueError('Inventory changed; use a new work directory')
        else:
            result = request(args.url, token, '/copy', {'keys': chunk})
            if len(result['rows']) != len(chunk):
                raise ValueError('Incomplete transfer response')
            result['source_keys'] = chunk
            write_json(path, result)
        return collections.Counter(row['status'] for row in result['rows'])
    counts = collections.Counter()
    started = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        items = list(enumerate(batches))
        if args.reverse_batches:
            items.reverse()
        futures = {pool.submit(process, item): item[0] for item in items}
        for n, future in enumerate(concurrent.futures.as_completed(futures), 1):
            counts.update(future.result())
            if n % 10 == 0 or n == len(batches):
                print(json.dumps({'batches_done': n, 'batches_total': len(batches), 'records': sum(counts.values()), 'outcomes': dict(counts), 'elapsed_seconds': round(time.monotonic()-started)}), flush=True)
    if args.copy_only:
        return {'outcomes': dict(counts)}
    return prepare_manifests(args.root.resolve(), work)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--auth', type=Path)
    parser.add_argument('--url', default='https://afpd-5922-import-temp.ericseamonsdeveloper.workers.dev')
    parser.add_argument('--workers', type=int, default=12)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--copy-only', action='store_true')
    parser.add_argument('--reverse-batches', action='store_true')
    args = parser.parse_args()
    if not args.prepare_only and not args.auth:
        parser.error('--auth is required for copying')
    report = run(args)
    raise SystemExit(1 if report['outcomes'].get('error') else 0)
