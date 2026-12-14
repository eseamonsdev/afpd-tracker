"""Collect source-exposed 6036 metadata after its last saved call; no audio."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo


def stamp(call):
    return int(datetime.fromisoformat(call['time'].replace('Z', '+00:00')).timestamp() * 1000)


def traverse(direction, lower, upper, fetch):
    cursor = lower - 1 if direction == 'newer' else upper
    found, batches = {}, []
    for _ in range(200):
        data, url = fetch(direction, cursor)
        calls = data.get('calls')
        if not isinstance(calls, list):
            raise ValueError('Source response has no calls array')
        batches.append({'url': url, 'received_at_utc': datetime.now(timezone.utc).isoformat(), 'response': data})
        if not calls:
            return found, batches
        times = []
        for call in calls:
            if call.get('talkgroupNum') != 6036 or not call.get('_id'):
                raise ValueError('Unexpected call identity or talkgroup')
            t = stamp(call)
            times.append(t)
            if lower <= t <= upper:
                found[call['_id']] = call
        if direction == 'newer':
            if max(times) >= upper:
                return found, batches
            next_cursor = max(times) - 1
            if next_cursor <= cursor:
                # The overlap may contain only the previous final second.
                # Query strictly after it before declaring source exhaustion.
                next_cursor = max(times)
                if next_cursor <= cursor:
                    raise ValueError('Newer pagination stalled')
        else:
            if min(times) <= lower:
                return found, batches
            next_cursor = min(times) + 1
            if next_cursor >= cursor:
                next_cursor = min(times)
                if next_cursor >= cursor:
                    raise ValueError('Older pagination stalled')
        cursor = next_cursor
    raise ValueError('Source pagination exceeded its request cap')


def collect(root):
    base = root / 'records-pending-review/openmhz-metadata/6036'
    saved = {}
    for path in base.glob('*/calls.json'):
        data = json.loads(path.read_text())
        for call in data.get('calls', []):
            raw_time = call.get('time') or call.get('source_api_time') or call.get('timestamp_utc')
            saved[call.get('_id') or call['id']] = {**call, 'time': raw_time}
    if not saved:
        raise ValueError('No preserved 6036 anchor found')
    anchor = max(saved.values(), key=stamp)
    lower = stamp(anchor)
    cutoff = datetime.now(timezone.utc)
    upper = int(cutoff.timestamp() * 1000)
    report = {'schema_version': 1, 'system': 'dcfems', 'talkgroup': 6036,
              'timezone': 'America/Denver', 'previous_last_call_id': anchor.get('_id') or anchor['id'],
              'previous_last_call_utc': anchor['time'], 'checked_through_utc': cutoff.isoformat(),
              'audio_downloaded': False, 'status': 'incomplete', 'calls': [], 'batches': []}
    destination = base / ('collection-' + cutoff.date().isoformat() + '.json')

    def save():
        destination.write_text(json.dumps(report, indent=2) + '\n')

    def fetch(direction, cursor):
        url = 'https://api.openmhz.com/dcfems/calls/' + direction + '?' + urlencode(
            {'time': cursor, 'filter-type': 'talkgroup', 'filter-code': 6036})
        time.sleep(2)
        with urlopen(url, timeout=45) as response:
            data = json.load(response)
        report['batches'].append({'url': url, 'received_at_utc': datetime.now(timezone.utc).isoformat(), 'response': data})
        save()
        print(json.dumps({'direction': direction, 'calls': len(data.get('calls', [])), 'cursor': cursor}), flush=True)
        return data, url

    try:
        forward, _ = traverse('newer', lower, upper, fetch)
        report['calls'] = sorted([c for c in forward.values() if c['_id'] not in saved], key=lambda c: (stamp(c), c['_id']))
        save()
        backward, _ = traverse('older', lower, upper, fetch)
        if set(forward) != set(backward):
            raise ValueError('Forward and backward source listings disagree')
        if (anchor.get('_id') or anchor['id']) not in backward:
            raise ValueError('Backward listing did not recover the saved anchor')
        report.update(status='source_listing_checked', new_call_count=len(report['calls']),
                      source_direction_agreement=True, anchor_recovered=True,
                      coverage_note='Both API directions agree through the fixed cutoff. This establishes source-exposed metadata only, not complete radio reception.')
        counts = {}
        for call in report['calls']:
            day = datetime.fromtimestamp(stamp(call) / 1000, timezone.utc).astimezone(ZoneInfo('America/Denver')).date().isoformat()
            counts[day] = counts.get(day, 0) + 1
        report['new_calls_by_mountain_date'] = counts
        save()
        print(json.dumps({k: v for k, v in report.items() if k not in ['calls', 'batches']}), flush=True)
    except Exception as error:
        report['error'] = str(error)
        save()
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    collect(parser.parse_args().root.resolve())
