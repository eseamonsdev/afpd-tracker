#!/usr/bin/env python3
"""Explicit candidate request; metadata only. Every outcome is checkpointed in R2."""
import json
import os
import re
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path
import utah_county_openmhz as archive

REQUEST = Path(os.environ.get('UTAH_COUNTY_METADATA_REQUEST', 'data/collection-requests/utah-county-candidates.json'))

def combinations(request):
    start, end = date.fromisoformat(request['from']), date.fromisoformat(request['through'])
    groups = request['talkgroups']
    if start > end or (end-start).days > 30 or len(groups) > 50 or len(set(groups)) != len(groups):
        raise ValueError('Invalid or excessive candidate request')
    for group in groups:
        for offset in range((end-start).days+1):
            day = str(start+timedelta(days=offset))
            archive.identity(day, group)
            yield day, group


def main():
    request = json.loads(REQUEST.read_text())
    # Validate the complete request before performing any work.
    targets = list(combinations(request))
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', request['id']):
        raise ValueError('Unexpected request identifier')
    s3 = archive.client()
    s3.head_bucket(Bucket=archive.BUCKET)
    root = 'investigations/' + request['id']
    results = []
    for day, group in targets:
        key = f'dcfems/{group}/{day}/calls.json'
        old, _ = archive.read_json(s3, key)
        if old and old.get('coverage') == 'complete':
            result = {'date': day, 'talkgroup': group, 'status': 'complete', 'count': len(old['calls']), 'metadata_key': key, 'reused': True}
        else:
            result = {'date': day, 'talkgroup': group, 'status': 'incomplete'}
            with tempfile.TemporaryDirectory(prefix='utah-county-candidate-') as tmp:
                try:
                    subprocess.run(['node', 'scripts/openmhz-browser-test/collect-openmhz.cjs',
                        '--date='+day, '--talkgroup='+str(group), '--system=dcfems',
                        '--timezone=America/Denver', '--first-call-timeout-ms=10000',
                        '--pagination-timeout-ms=15000', '--output='+tmp], check=True, timeout=360)
                    subprocess.run(['python3', 'scripts/utah_county_openmhz.py', 'metadata',
                        '--date', day, '--talkgroup', str(group), '--input', f'{tmp}/{day}/calls.json',
                        '--summary', f'{tmp}/{day}/summary.json'], check=True, timeout=90)
                    raw = json.loads(Path(tmp, day, 'calls.json').read_text())
                    result.update(status='complete', count=len(raw['calls']), metadata_key=key)
                except (subprocess.SubprocessError, OSError, ValueError) as error:
                    result['error'] = str(error)
                # Keep partial source evidence separate from verified day manifests.
                for name in ('calls.json', 'summary.json', 'network-diagnostics.json'):
                    source = Path(tmp, day, name)
                    if source.exists():
                        audit_key = f'{root}/{group}/{day}/{name}'
                        prior, etag = archive.read_json(s3, audit_key)
                        archive.write_json(s3, audit_key, json.loads(source.read_text()), etag)
                        if name == 'calls.json':
                            result['observed_count'] = len(json.loads(source.read_text())['calls'])
                            result['audit_metadata_key'] = audit_key
        results.append(result)
        report = {'request': request, 'results': results, 'finished': len(results) == len(targets), 'audio_downloaded': False}
        _, etag = archive.read_json(s3, root+'/status.json')
        archive.write_json(s3, root+'/status.json', report, etag)
        print(json.dumps(result), flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
            output.write('Metadata-only candidate search. Full checkpoints: `'+root+'/status.json` in R2.\n\n')
            output.write('| Talkgroup | Date | Status | Calls |\n|---|---|---|---|\n')
            for row in results:
                output.write(f"| {row['talkgroup']} | {row['date']} | {row['status']} | {row.get('count', row.get('observed_count', 'unknown'))} |\n")
    if any(r['status'] != 'complete' for r in results):
        raise SystemExit('Some days could not establish both boundaries; partial evidence retained separately in R2.')

if __name__ == '__main__':
    main()
