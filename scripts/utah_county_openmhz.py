#!/usr/bin/env python3
"""Independent Utah County archive. All collected output goes to R2, never Git."""
import argparse
import copy
import hashlib
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BUCKET = 'utah-county-radio'
AUDIO_USER_AGENT = 'afpd-tracker-archive/1.0'
GROUPS = {6012: ('Lone Peak', 'Police Car-to-Car'),
          6018: ('Pleasant Grove', 'Police Car-to-Car')}
ZONE = ZoneInfo('America/Denver')


def identity(day, group):
    parsed = date.fromisoformat(day)
    if (str(parsed) != day or type(group) is not int or not 1 <= group <= 65535):
        raise ValueError('Unsupported date or talkgroup')
    start = datetime.combine(parsed, day_time(), ZONE)
    end = datetime.combine(parsed + timedelta(days=1), day_time(), ZONE)
    if end > datetime.now(timezone.utc):
        raise ValueError('Choose a finished America/Denver date')
    return start, end, f'dcfems/{group}/{day}'


def source_url(url, group, epoch):
    parsed = urllib.parse.urlsplit(url)
    name = f'dcfems-{group}-{epoch}.m4a'
    if (parsed.scheme != 'https' or parsed.netloc not in
            ('media.openmhz.com', 'media2.openmhz.com') or parsed.fragment or
            parsed.path != f'/media/dcfems/{group}/{name}'):
        raise ValueError('Unexpected source audio URL')
    return name


def time_window(day, start_hour=0, end_hour=24):
    identity(day, 1)
    if type(start_hour) is not int or type(end_hour) is not int or not 0 <= start_hour < end_hour <= 24:
        raise ValueError('Use increasing whole hours within 0–24')
    parsed = date.fromisoformat(day)
    def boundary(hour):
        local = datetime.combine(parsed + timedelta(days=hour // 24), day_time(hour % 24), ZONE)
        utc = local.astimezone(timezone.utc)
        if utc.astimezone(ZONE).replace(tzinfo=None) != local.replace(tzinfo=None):
            raise ValueError(f'Hour {hour} does not exist on {day} in America/Denver')
        return utc.isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    return dict(startHour=start_hour, endHour=end_hour, startUtc=boundary(start_hour),
                endUtc=boundary(end_hour), fullDay=start_hour == 0 and end_hour == 24)


def metadata_prefix(day, group, window=None):
    prefix = identity(day, group)[2]
    if window is not None:
        if window != time_window(day, window['startHour'], window['endHour']):
            raise ValueError('Invalid collection window')
        if not window['fullDay']:
            prefix += f"/windows/{window['startHour']:02d}-{window['endHour']:02d}"
    return prefix


def normalize(raw, summary, day, group, window=None):
    identity(day, group)
    expected = window or time_window(day)
    metadata_prefix(day, group, expected)
    start = datetime.fromisoformat(expected['startUtc'])
    end = datetime.fromisoformat(expected['endUtc'])
    for data in (raw, summary):
        observed = data.get('collectionWindow')
        if window is None and observed and not observed.get('fullDay'):
            raise ValueError('An hour window cannot be published as a complete day')
        if observed != expected and (observed is not None or not expected['fullDay']):
            raise ValueError('Collection window mismatch')
    for data in (raw, summary):
        if (data.get('date'), data.get('talkgroup'), data.get('system'),
                data.get('timezone')) != (day, group, 'dcfems', 'America/Denver'):
            raise ValueError('Collection identity mismatch')
    if (summary.get('status') != 'complete' or not summary.get('olderBoundaryReached')
            or not summary.get('newerBoundaryReached') or
            summary.get('count') != len(raw['calls'])):
        raise ValueError('Both requested window boundaries must be collected before publication')
    calls, ids = [], set()
    for original in raw['calls']:
        c = copy.deepcopy(original)
        stamp = datetime.fromisoformat(c['time'].replace('Z', '+00:00'))
        if (stamp.tzinfo is None or not start <= stamp < end or
                c['talkgroupNum'] != group or not isinstance(c['_id'], str) or
                not c['_id'] or c['_id'] in ids or
                not isinstance(c.get('len'), (int, float)) or not 0 <= c['len'] < 86400):
            raise ValueError('Invalid, duplicate or out-of-day call')
        ids.add(c['_id'])
        epoch = int(stamp.timestamp())
        name = source_url(c['url'], group, epoch)
        c.update(id=c['_id'], epoch=epoch, original_filename=name,
                 timestamp_utc=stamp.astimezone(timezone.utc).isoformat(),
                 timestamp_mountain=stamp.astimezone(ZONE).isoformat(),
                 displayed_seconds=c['len'], media_url=c['url'],
                 talkgroup=group, radio_ids=sorted({str(s['src']) for s in
                     c.get('srcList', []) if str(s.get('src', '')).isdigit()
                     and int(s['src']) > 1}), audio_status='pending')
        calls.append(c)
    # Accept unidentified IDs without inventing an agency assignment. Known
    # channel labels remain useful, but are not an allowlist for collection.
    agency, channel = GROUPS.get(group, ('Unidentified', f'Talkgroup {group}'))
    return dict(schema_version=1, system='dcfems', date=day,
                timezone='America/Denver', talkgroup=group, agency=agency,
                talkgroup_name=f'{agency} {channel}', coverage='complete' if expected['fullDay'] else 'window-complete',
                collection_window=expected, full_day_coverage=expected['fullDay'],
                coverage_note='Both requested window boundaries reached; does not establish complete radio reception.',
                start_utc=start.astimezone(timezone.utc).isoformat(),
                end_utc_exclusive=end.astimezone(timezone.utc).isoformat(),
                collected_at=summary.get('finishedAt'), count=len(calls),
                calls=sorted(calls, key=lambda c: (c['epoch'], c['id'])))


def client():
    import boto3
    from botocore.config import Config
    endpoint = os.environ['UTAH_COUNTY_R2_ENDPOINT']
    p = urllib.parse.urlsplit(endpoint)
    if (p.scheme != 'https' or not (p.hostname or '').endswith('.r2.cloudflarestorage.com')
            or p.path not in ('', '/') or p.query or p.fragment or p.username or p.password):
        raise ValueError('Expected account-level R2 S3 endpoint')
    return boto3.client('s3', endpoint_url=endpoint, region_name='auto',
                        aws_access_key_id=os.environ['UTAH_COUNTY_R2_ACCESS_KEY_ID'],
                        aws_secret_access_key=os.environ['UTAH_COUNTY_R2_SECRET_ACCESS_KEY'],
                        config=Config(connect_timeout=15, read_timeout=60,
                                      retries={'max_attempts': 3}))


def read_json(s3, key):
    try:
        response = s3.get_object(Bucket=BUCKET, Key=key)
    except Exception as error:
        if getattr(error, 'response', {}).get('Error', {}).get('Code') in ('NoSuchKey', '404', 'NotFound'):
            return None, None
        raise
    with response['Body'] as body:
        return json.load(body), response['ETag']


def write_json(s3, key, data, etag):
    # Reject concurrent replacement instead of losing another run's progress.
    result = s3.put_object(Bucket=BUCKET, Key=key,
                          Body=(json.dumps(data, indent=2, allow_nan=False) + '\n').encode(),
                          ContentType='application/json', CacheControl='no-cache',
                          **({'IfMatch': etag} if etag else {'IfNoneMatch': '*'}))
    return result['ETag']


def merge_metadata(new, old):
    if old is None:
        return new
    if any(old.get(k) != new[k] for k in ('system', 'date', 'talkgroup')):
        raise ValueError('Stored metadata identity differs')
    if old.get('collection_window', time_window(old['date'])) != new.get('collection_window', time_window(new['date'])):
        raise ValueError('Stored metadata window differs')
    previous = {c['id']: c for c in old['calls']}
    if not set(previous) <= {c['id'] for c in new['calls']}:
        raise ValueError('Collection would remove previously archived calls')
    for c in new['calls']:
        prior = previous.get(c['id'])
        if prior:
            if (prior['original_filename'], prior['epoch']) != (c['original_filename'], c['epoch']):
                raise ValueError('Stored call identity changed')
            # Preserve downloads, failures, and any later transcript/review fields.
            for key, value in prior.items():
                if key not in c or key == 'audio_status':
                    c[key] = copy.deepcopy(value)
    return new


def update_index(s3, data):
    index, etag = read_json(s3, 'index.json')
    index = index or {'schema_version': 1, 'system': 'dcfems', 'days': []}
    if index.get('system') != 'dcfems':
        raise ValueError('Unexpected archive index')
    row = {k: data[k] for k in ('date', 'talkgroup', 'agency', 'talkgroup_name', 'count')}
    row.update(metadata_key=metadata_prefix(data['date'], data['talkgroup'], data.get('collection_window'))+'/calls.json',
               collection_window=data.get('collection_window', time_window(data['date'])),
               full_day_coverage=data.get('full_day_coverage', data.get('coverage') == 'complete'),
               downloaded=sum(c.get('audio_status') == 'downloaded' for c in data['calls']),
               failed=sum(c.get('audio_status') == 'failed' for c in data['calls']))
    row['remaining'] = row['count'] - row['downloaded'] - row['failed']
    # Existing day consumers must never mistake a completed slice for a day.
    section = 'days' if row['full_day_coverage'] else 'windows'
    index[section] = [r for r in index.get(section, []) if r.get('metadata_key') != row['metadata_key']] + [row]
    index[section].sort(key=lambda r: (r['date'], r['talkgroup']), reverse=True)
    index['updated_at'] = datetime.now(timezone.utc).isoformat()
    write_json(s3, 'index.json', index, etag)


def verify_object(s3, key, digest, size):
    response = s3.get_object(Bucket=BUCKET, Key=key)
    with response['Body'] as body:
        content = body.read(size + 1)
    if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
        raise ValueError('Stored audio checksum/size mismatch')


def fetch_audio(c, group):
    source_url(c['media_url'], group, c['epoch'])
    # Identify the archive consistently with download_openmhz_manifest.Downloader.
    # Cloudflare can reject urllib's default client signature with error 1010.
    request = urllib.request.Request(c['media_url'], headers={'User-Agent': AUDIO_USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        source_url(response.geturl(), group, c['epoch'])
        content = response.read(32 * 1024 * 1024 + 1)
    if not content or len(content) > 32 * 1024 * 1024:
        raise ValueError('Empty or oversized audio response')
    with tempfile.TemporaryDirectory(prefix='utah-county-audio-') as temp:
        path = Path(temp) / 'clip.m4a'
        path.write_bytes(content)
        probe = json.loads(subprocess.check_output([
            'ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type',
            '-of', 'json', str(path)], timeout=30))
    duration = float(probe['format']['duration'])
    if not any(s.get('codec_type') == 'audio' for s in probe.get('streams', [])) or not 0 < duration < 86400:
        raise ValueError('Response is not valid audio')
    if abs(duration - c['displayed_seconds']) > max(3, c['displayed_seconds'] * .15):
        raise ValueError('Audio duration differs from source metadata')
    return content, duration


def download(s3, key, data, etag, pause_ms):
    group = data['talkgroup']
    prefix = identity(data['date'], group)[2]
    stop = False
    try:
        for i, c in enumerate(data['calls'], 1):
            if source_url(c['media_url'], group, c['epoch']) != c['original_filename']:
                raise ValueError('Audio filename differs from source identity')
            object_key = f"{prefix}/{c['original_filename']}"
            source_url(c['media_url'], group, c['epoch'])
            if c.get('audio_status') == 'downloaded':
                storage = c.get('audio_storage', {})
                if storage.get('verified') is not True:
                    raise ValueError('Saved audio lacks verification')
                if (storage.get('bucket'), storage.get('key'), storage.get('sha256'), storage.get('size_bytes')) != (
                        BUCKET, object_key, c.get('sha256'), c.get('size_bytes')):
                    raise ValueError('Unexpected saved audio identity')
                try:
                    verify_object(s3, object_key, c['sha256'], c['size_bytes'])
                except Exception:
                    c.update(audio_status='failed', audio_downloaded=False,
                             download_error='Stored audio could not be verified')
                    storage['verified'] = False
                    raise
                continue
            try:
                content, duration = fetch_audio(c, group)
            except urllib.error.HTTPError as error:
                c.update(audio_status='pending' if error.code == 429 else 'failed',
                         download_error=f'HTTP {error.code}')
                if error.code == 429:
                    stop = True
                    break
            except (urllib.error.URLError, TimeoutError, ValueError, subprocess.SubprocessError,
                    KeyError, json.JSONDecodeError) as error:
                c.update(audio_status='failed', download_error=type(error).__name__)
            else:
                digest, size = hashlib.sha256(content).hexdigest(), len(content)
                try:
                    s3.put_object(Bucket=BUCKET, Key=object_key, Body=content,
                                  ContentType='audio/mp4', Metadata={'sha256': digest}, IfNoneMatch='*')
                except Exception as error:
                    if getattr(error, 'response', {}).get('Error', {}).get('Code') != 'PreconditionFailed':
                        raise
                verify_object(s3, object_key, digest, size)
                c.update(audio_status='downloaded', audio_downloaded=True,
                         sha256=digest, size_bytes=size, audio_duration_seconds=duration,
                         source_duration_matches=True,
                         audio_storage=dict(provider='r2', bucket=BUCKET, key=object_key,
                                            sha256=digest, size_bytes=size, verified=True))
                c.pop('download_error', None)
            if i % 25 == 0:
                etag = write_json(s3, key, data, etag)
                print(f'{i}/{len(data["calls"])} calls processed', flush=True)
            time.sleep(pause_ms / 1000)
    finally:
        etag = write_json(s3, key, data, etag)
        update_index(s3, data)
    failed = sum(c.get('audio_status') != 'downloaded' for c in data['calls'])
    print(f'{len(data["calls"]) - failed}/{len(data["calls"])} saved; {failed} remaining', flush=True)
    if failed or stop:
        raise SystemExit('Incomplete audio saved in calls.json; rerun manually to resume.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['check', 'metadata', 'download'])
    p.add_argument('--date', required=True)
    p.add_argument('--talkgroup', type=int, required=True,
                   help='OpenMHz talkgroup ID, 1-65535 (unidentified IDs accepted)')
    p.add_argument('--input', type=Path)
    p.add_argument('--summary', type=Path)
    p.add_argument('--pause-ms', type=int, default=1000)
    args = p.parse_args()
    if args.pause_ms < 1000:
        p.error('Download pause must be at least 1000ms')
    prefix = identity(args.date, args.talkgroup)[2]
    s3 = client()
    s3.head_bucket(Bucket=BUCKET)
    if args.mode == 'check':
        return
    key = prefix + '/calls.json'
    old, etag = read_json(s3, key)
    if args.mode == 'metadata':
        if not args.input or not args.summary:
            p.error('Metadata mode needs --input and --summary')
        data = normalize(json.loads(args.input.read_text()), json.loads(args.summary.read_text()),
                         args.date, args.talkgroup)
        data = merge_metadata(data, old)
        write_json(s3, key, data, etag)
        update_index(s3, data)
        print(f'Published {data["count"]} calls to {BUCKET}/{key}')
    else:
        if old is None:
            raise ValueError('No collected calls.json in new bucket')
        if (old.get('date'), old.get('talkgroup'), old.get('system')) != (args.date, args.talkgroup, 'dcfems'):
            raise ValueError('Stored metadata identity mismatch')
        download(s3, key, old, etag, args.pause_ms)


if __name__ == '__main__':
    main()
