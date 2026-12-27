#!/usr/bin/env python3
"""Build daily manifests from saved metadata and download audio; no collection/ASR."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.error

import utah_county_transcribe as audio_engine
import utah_county_openmhz as archive

REQUEST = Path('data/collection-requests/utah-county-audio-download.json')


def request_rows(request):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,79}', request.get('id', '')):
        raise ValueError('Invalid download request ID')
    pause = request.get('pause_ms', 1000)
    if type(pause) is not int or not 500 <= pause <= 60000:
        raise ValueError('pause_ms must be an integer from 500 to 60000')
    if request.get('retry_failed', False) is not False:
        raise ValueError('Download-only requests do not retry failed audio')
    rows = request.get('requests')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ValueError('Provide one to 32 saved-metadata day requests')
    seen = set()
    for row in rows:
        day, group = row['date'], row['talkgroup']
        archive.identity(day, group)
        if (day, group) in seen:
            raise ValueError('Duplicate day/talkgroup')
        seen.add((day, group))
        sources = row.get('metadata_keys', [])
        if not isinstance(sources, list) or any(
                not isinstance(k, str) or not k.startswith(('dcfems/', 'investigations/'))
                or not k.endswith('/calls.json') or '..' in k for k in sources):
            raise ValueError('Use saved county calls.json source keys')
        expected = row.get('expected_count')
        if expected is not None and (type(expected) is not int or expected <= 0):
            raise ValueError('Expected count must be a positive integer')
    return rows


def prepare_day(s3, row):
    day, group = row['date'], row['talkgroup']
    key = f'dcfems/{group}/{day}/calls.json'
    old, etag = archive.read_json(s3, key)
    sources = list(dict.fromkeys(row.get('metadata_keys', [])))
    documents = []
    for source in sources:
        if source == key:
            continue
        data, _ = archive.read_json(s3, source)
        if data is None:
            raise ValueError('Saved metadata is missing: ' + source)
        documents.append((source, data))
    if old is not None:
        documents.append((key, old))  # Existing download/review fields take precedence.
    calls = {}
    for source, data in documents:
        if data.get('date') != day or data.get('system') != 'dcfems':
            raise ValueError('Source metadata day/system differs')
        if data.get('talkgroup') not in (None, group):
            raise ValueError('Source metadata talkgroup differs')
        for raw in data['calls']:
            if raw.get('talkgroup', raw.get('talkgroupNum')) != group:
                continue
            call = audio_engine.normalize_call(raw, day, group)
            prior = calls.get(call['id'])
            identity = ('epoch', 'original_filename', 'media_url', 'displayed_seconds')
            if prior and any(prior[k] != call[k] for k in identity):
                raise ValueError('Conflicting source call identity')
            calls[call['id']] = {**(prior or {}), **call}
    if not calls:
        raise ValueError('No saved metadata for selected day/talkgroup')
    if row.get('expected_count') is not None and len(calls) != row['expected_count']:
        raise ValueError('Saved call count differs from frozen download request')
    if old is not None:
        data = copy.deepcopy(old)
    else:
        start, end, _ = archive.identity(day, group)
        data = dict(schema_version=1, system='dcfems', date=day, timezone='America/Denver',
                    talkgroup=group, agency=row.get('agency', 'Unidentified'),
                    talkgroup_name=row.get('talkgroup_name', f'Talkgroup {group}'),
                    coverage='incomplete', full_day_coverage=False,
                    coverage_note='Extracted from saved investigation metadata; complete-day coverage is not established.',
                    start_utc=start.astimezone(timezone.utc).isoformat(),
                    end_utc_exclusive=end.astimezone(timezone.utc).isoformat(),
                    collected_at=datetime.now(timezone.utc).isoformat())
    data['metadata_sources'] = sorted(set(data.get('metadata_sources', []) + sources))
    data['calls'] = sorted(calls.values(), key=lambda c: (c['epoch'], c['id']))
    data['count'] = len(data['calls'])
    for call in data['calls']:
        call.setdefault('audio_status', 'pending')
    return key, data, etag


def download_day(s3, key, data, etag, pause_ms=1000):
    errors = []
    try:
        for call in data['calls']:
            if call.get('audio_status') == 'downloaded' and call.get('audio_storage', {}).get('verified') is True:
                continue
            if call.get('audio_status') == 'failed' or call.get('download_error') or call.get('source_attempted_at'):
                errors.append(dict(call_id=call['id'], error='Prior attempt/failure skipped; no retry'))
                continue
            call['source_attempted_at'] = datetime.now(timezone.utc).isoformat()
            etag = archive.write_json(s3, key, data, etag)
            try:
                with tempfile.TemporaryDirectory(prefix='county-download-only-') as tmp:
                    _, saved = audio_engine.audio(s3, call, data['date'], data['talkgroup'], Path(tmp), pause_ms=pause_ms)
                call.update(audio_status='downloaded', audio_downloaded=True,
                            sha256=saved['sha256'], size_bytes=saved['size_bytes'],
                            audio_duration_seconds=saved['duration_seconds'], source_duration_matches=True,
                            audio_storage=dict(provider='r2', bucket=archive.BUCKET,
                                key=saved['key'], sha256=saved['sha256'],
                                size_bytes=saved['size_bytes'], verified=True))
                call.pop('download_error', None)
                print(f"{data['date']} / {data['talkgroup']} / {call['id']}: audio verified", flush=True)
            except Exception as error:
                # Keep partial progress; an access denial or rate limit stops the whole request.
                call['download_error'] = f'{type(error).__name__}: {error}'[:500]
                call.update(audio_status='failed', audio_downloaded=False)
                if 'audio_storage' in call:
                    call['audio_storage']['verified'] = False
                errors.append(dict(call_id=call['id'], error=call['download_error']))
                fatal = isinstance(error, audio_engine.SourceAccessDenied) or (
                    isinstance(error, urllib.error.HTTPError) and error.code == 429)
                if fatal:
                    raise
            finally:
                etag = archive.write_json(s3, key, data, etag)
                time.sleep(pause_ms / 1000)
    finally:
        archive.update_index(s3, data)
    return dict(date=data['date'], talkgroup=data['talkgroup'], count=data['count'],
                downloaded=sum(c.get('audio_status') == 'downloaded' for c in data['calls']),
                errors=errors)


def run(s3, request):
    rows = request_rows(request)
    # Validate the complete frozen scope before changing any manifest.
    plans = [prepare_day(s3, row) for row in rows]
    audio_engine.check_source_access(s3)
    # Reuse only the existing audio verifier/rate limiter, never its ASR worker.
    audio_engine.REQUEST = REQUEST
    saved_plans = []
    for key, data, etag in plans:
        etag = archive.write_json(s3, key, data, etag)
        saved_plans.append((key, data, etag))
    results = []
    for key, data, etag in saved_plans:
        results.append(download_day(s3, key, data, etag, pause_ms=request.get('pause_ms', 1000)))
    summary = dict(days=results, total=sum(r['count'] for r in results),
                   downloaded=sum(r['downloaded'] for r in results), transcription_started=False)
    status_key = f"download-runs/{request['id']}/status.json"
    _, etag = archive.read_json(s3, status_key)
    archive.write_json(s3, status_key, summary, etag)
    print(json.dumps(summary), flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
            output.write(f"Audio-only download: {summary['downloaded']}/{summary['total']} verified recordings across {len(results)} days. No transcription started.\n")
    if summary['downloaded'] != summary['total']:
        raise RuntimeError('Some recordings remain unavailable; successful audio and metadata are saved')
    return summary


if __name__ == '__main__':
    request = json.loads(REQUEST.read_text())
    if request.get('saved_audio_only'):
        raise ValueError('This request downloads source audio; saved_audio_only is not supported')
    run(archive.client(), request)

