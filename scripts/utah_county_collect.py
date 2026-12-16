#!/usr/bin/env python3
"""One collection entry point: all/one talkgroup, hour windows, optional audio."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import utah_county_openmhz as archive
import utah_county_unfiltered_inventory as inventory


def make_request(day, scope, talkgroup, window='full-day', start_hour=None, end_hour=None):
    if scope not in ('single-talkgroup', 'all-talkgroups'):
        raise ValueError('Invalid collection scope')
    target = None if scope == 'all-talkgroups' else int(talkgroup)
    archive.identity(day, target if target is not None else 1)
    request = dict(id=f'openmhz-collection-{target if target is not None else "all"}-{day}',
                   date=day, system='dcfems', talkgroup=target, window=window)
    for key, value in [('start_hour', start_hour), ('end_hour', end_hour)]:
        if value is not None and value != '':
            request[key] = value
    resolved = inventory.collection_window(request)
    if resolved != archive.time_window(day, resolved['startHour'], resolved['endHour']):
        raise ValueError('Collection window validation differs')
    template = json.loads(Path('data/collection-requests/utah-county-unfiltered-dec9.json').read_text())
    request.update(known_county_groups=template['known_county_groups'], watch_radio_ids=template['watch_radio_ids'])
    return request


def manifest_key(request):
    window = inventory.collection_window(request)
    scope = 'all' if request['talkgroup'] is None else str(request['talkgroup'])
    return f"collections/{scope}/{request['date']}/hours-{window['startHour']:02d}-{window['endHour']:02d}/manifest.json"


def publish_collected(s3, request, report):
    """Publish each selected group only after both source-window boundaries pass."""
    raw, _ = archive.read_json(s3, report['run_prefix']+'/calls.json')
    summary = report.get('collection_summary')
    if raw is None or not summary or summary.get('count') != len(raw['calls']):
        raise ValueError('Missing or inconsistent source collection')
    verified = inventory.summarize(raw, request, summary)
    window = inventory.collection_window(request)
    if verified['coverage'] != 'complete' or report.get('collection_window') != window:
        raise ValueError('Collection did not complete the requested window')
    groups = defaultdict(list)
    for call in raw['calls']:
        groups[call['talkgroupNum']].append(call)
    if request['talkgroup'] is not None:
        groups.setdefault(request['talkgroup'], [])
    rows = []
    for group, calls in sorted(groups.items()):
        group_raw = {**raw, 'talkgroup': group, 'calls': calls}
        group_summary = {**summary, 'talkgroup': group, 'count': len(calls)}
        data = archive.normalize(group_raw, group_summary, request['date'], group, window=window)
        key = archive.metadata_prefix(request['date'], group, window)+'/calls.json'
        old, etag = archive.read_json(s3, key)
        data = archive.merge_metadata(data, old)
        archive.write_json(s3, key, data, etag)
        archive.update_index(s3, data)
        rows.append(dict(talkgroup=group, count=data['count'], metadata_key=key))
    manifest = dict(schema_version=1, request=request, collection_window=window,
                    coverage='complete', full_day_coverage=window['fullDay'],
                    source_run_prefix=report['run_prefix'], groups=rows,
                    total_calls=sum(row['count'] for row in rows),
                    updated_at=datetime.now(timezone.utc).isoformat())
    key = manifest_key(request)
    _, etag = archive.read_json(s3, key)
    archive.write_json(s3, key, manifest, etag)
    print(f"Saved {manifest['total_calls']} calls across {len(rows)} talkgroups; manifest: {key}", flush=True)
    return manifest


def download_saved(s3, request, pause_ms=1000):
    """Resume verified audio downloads for exactly this scope and time window."""
    if pause_ms < 1000:
        raise ValueError('Download pause must be at least 1000ms')
    manifest, _ = archive.read_json(s3, manifest_key(request))
    window = inventory.collection_window(request)
    if manifest is None:
        # Preserve the original single-group download-only path for archives
        # collected before this combined workflow created collection manifests.
        if request['talkgroup'] is None:
            raise ValueError('No saved collection manifest for this window')
        group = request['talkgroup']
        manifest = {'coverage':'complete', 'collection_window':window,
                    'groups':[{'talkgroup':group, 'metadata_key':archive.metadata_prefix(request['date'],group,window)+'/calls.json'}]}
    if manifest.get('coverage') != 'complete' or manifest.get('collection_window') != window:
        raise ValueError('Stored collection window is incomplete or differs')
    targets = []
    for row in manifest['groups']:
        group = row['talkgroup']
        if request['talkgroup'] is not None and group != request['talkgroup']:
            raise ValueError('Stored talkgroup differs')
        key = archive.metadata_prefix(request['date'], group, window)+'/calls.json'
        if row['metadata_key'] != key:
            raise ValueError('Unexpected stored metadata path')
        data, etag = archive.read_json(s3, key)
        if data is None or (data.get('date'),data.get('talkgroup'),data.get('system')) != (request['date'],group,'dcfems'):
            raise ValueError('No matching saved metadata')
        expected_coverage = 'complete' if window['fullDay'] else 'window-complete'
        if data.get('coverage') != expected_coverage or data.get('collection_window',archive.time_window(request['date'])) != window:
            raise ValueError('Saved metadata is not complete for this window')
        targets.append((key,data,etag))
    for key,data,etag in targets:
        print(f"Downloading TG {data['talkgroup']}: {len(data['calls'])} calls",flush=True)
        archive.download(s3,key,data,etag,pause_ms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['check','metadata-only','collect-and-download','download-only'],required=True)
    parser.add_argument('--date',required=True)
    parser.add_argument('--scope',choices=['single-talkgroup','all-talkgroups'],default='single-talkgroup')
    parser.add_argument('--talkgroup',default='6018')
    parser.add_argument('--window',choices=['full-day','first-half','second-half'],default='full-day')
    parser.add_argument('--start-hour',default=None)
    parser.add_argument('--end-hour',default=None)
    parser.add_argument('--pause-ms',type=int,default=1000)
    args = parser.parse_args()
    if args.pause_ms < 1000:
        parser.error('Download pause must be at least 1000ms')
    request = make_request(args.date,args.scope,args.talkgroup,args.window,args.start_hour,args.end_hour)
    s3 = archive.client()
    s3.head_bucket(Bucket=archive.BUCKET)
    if args.mode == 'check':
        return
    if args.mode in ('metadata-only','collect-and-download'):
        report = inventory.main(request)
        publish_collected(s3,request,report)
    if args.mode in ('collect-and-download','download-only'):
        download_saved(s3,request,args.pause_ms)


if __name__ == '__main__':
    main()
