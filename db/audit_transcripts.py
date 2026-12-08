"""Read-only comparison of archive JSON and staging D1 transcripts.

Example: python3 db/audit_transcripts.py --start 2026-11-15 --output db/local/audit.json
By default, exports a consistent snapshot of afpd-data-staging using Wrangler.
An existing SQLite snapshot or directory of paginated D1 row arrays can be used
offline. Exit codes: 0 matches, 1 discrepancies, 2 invalid input/export failure.
"""

import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ('transcript', 'original_transcript', 'transcript_validated', 'needs_review')


def compare(rows, root, start, end):
    database = {}
    for row in rows:
        if start <= row['archive_date'] <= end:
            if row['id'] in database:
                raise ValueError(f'Duplicate database clip ID: {row["id"]}')
            database[row['id']] = row
    archives = {}
    days = {}
    for path in sorted((root / 'public/records/openmhz').glob('*/calls.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        if not start <= data['date'] <= end:
            continue
        relative = path.relative_to(root).as_posix()
        day = (data['date'], data['talkgroup'])
        if day in days:
            raise ValueError(f'Duplicate archive day: {day}')
        days[day] = {'date': day[0], 'talkgroup': day[1], 'json_clips': len(data['calls']),
                     'database_clips': 0, 'matching_clips': 0, 'differences': Counter()}
        if data['count'] != len(data['calls']):
            raise ValueError(f'Incorrect archive count: {relative}')
        for number, call in enumerate(data['calls'], 1):
            if call['id'] in archives:
                raise ValueError(f'Duplicate JSON clip ID: {call["id"]}')
            archives[call['id']] = {
                'id': call['id'], 'system': data['system'],
                'talkgroup_number': data['talkgroup'], 'archive_date': data['date'],
                'clip_number': number, 'archive_path': relative,
                'transcript': call.get('transcript'),
                'original_transcript': call.get('original_transcript'),
                'transcript_validated': int(call.get('validated') is True),
                'needs_review': None if call.get('needs_review') is None else int(bool(call['needs_review'])),
            }
    differences = []
    for clip_id in sorted(archives.keys() | database.keys()):
        local, remote = archives.get(clip_id), database.get(clip_id)
        row = local or remote
        key = (row['archive_date'], row['talkgroup_number'])
        summary = days.setdefault(key, {'date': key[0], 'talkgroup': key[1],
            'json_clips': 0, 'database_clips': 0, 'matching_clips': 0, 'differences': Counter()})
        summary['database_clips'] += int(remote is not None)
        changed = {}
        if local is None or remote is None:
            changed['missing_json' if local is None else 'missing_database'] = True
        else:
            for field in ('system', 'talkgroup_number', 'archive_date', 'clip_number', 'archive_path') + FIELDS:
                if local[field] != remote[field]:
                    changed[field] = {'json': local[field], 'database': remote[field]}
        if changed:
            summary['differences'].update(changed.keys())
            differences.append({'id': clip_id, 'date': key[0], 'talkgroup': key[1],
                                'clip_number': row['clip_number'], 'fields': changed})
        else:
            summary['matching_clips'] += 1
    return {'start': start, 'end': end, 'database': 'afpd-data-staging',
            'json_clips': len(archives), 'database_clips': len(database),
            'matching_clips': sum(d['matching_clips'] for d in days.values()),
            'different_clips': len(differences),
            'days': [days[k] for k in sorted(days)], 'differences': differences}


def read_rows(connection, start, end):
    connection.row_factory = sqlite3.Row
    return [dict(row) for row in connection.execute(
        'SELECT * FROM radio_clips WHERE archive_date BETWEEN ? AND ?', (start, end))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', required=True, type=date.fromisoformat)
    parser.add_argument('--end', type=date.fromisoformat,
                        default=datetime.now(ZoneInfo('America/Denver')).date())
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--sqlite', type=Path, help='Existing staging SQLite snapshot')
    source.add_argument('--rows-dir', type=Path, help='Directory containing rows-*.json D1 result arrays')
    args = parser.parse_args()
    if args.start > args.end:
        parser.error('--start must be on or before --end')
    start, end = args.start.isoformat(), args.end.isoformat()
    try:
        if args.rows_dir:
            files = sorted(args.rows_dir.glob('rows-*.json'))
            if not files:
                raise ValueError('No rows-*.json files found')
            rows = [row for path in files for row in json.loads(path.read_text(encoding='utf-8'))]
        elif args.sqlite:
            with sqlite3.connect(args.sqlite.resolve().as_uri() + '?mode=ro', uri=True) as connection:
                rows = read_rows(connection, start, end)
        else:
            with tempfile.TemporaryDirectory() as directory:
                dump = Path(directory) / 'staging.sql'
                subprocess.run([str(ROOT / 'node_modules/.bin/wrangler'), 'd1', 'export',
                    'afpd-data-staging', '--remote', f'--output={dump}', '--skip-confirmation'],
                    cwd=ROOT, check=True)
                with sqlite3.connect(':memory:') as connection:
                    connection.executescript(dump.read_text(encoding='utf-8'))
                    rows = read_rows(connection, start, end)
        report = compare(rows, args.root.resolve(), start, end)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'{start} through {end}: JSON {report["json_clips"]:,}; database {report["database_clips"]:,}; '
              f'matching {report["matching_clips"]:,}; differing/missing {report["different_clips"]:,}')
        for day in report['days']:
            if day['differences']:
                print(f'{day["date"]} TG {day["talkgroup"]}: {dict(day["differences"])}')
        return int(bool(report['differences']))
    except (ValueError, KeyError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(2, f'Audit failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
