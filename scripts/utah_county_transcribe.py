#!/usr/bin/env python3
"""Three-pass county ASR. Inputs, audio and every checkpoint stay in utah-county-radio."""
import argparse
import copy
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time
import urllib.error
from datetime import date, datetime, time as day_time, timedelta, timezone
import utah_county_openmhz as archive
from transcribe_afpd_radio import context_indices

SETTINGS = Path(__file__).with_name('radio-transcription-settings.json')
REQUEST = Path(os.environ.get('COUNTY_TRANSCRIPTION_REQUEST', 'data/collection-requests/utah-county-transcription.json'))
KINDS = {'original', 'filtered', 'context'}
SOURCE_HALT_KEY = 'locks/county-source-audio-halt.json'


class SourceAccessDenied(RuntimeError):
    """Stop the whole county download batch after a source access denial."""


def check_source_access(s3):
    halt, _ = archive.read_json(s3, SOURCE_HALT_KEY)
    if halt and halt.get('blocked'):
        raise SourceAccessDenied('County source downloads paused: '+halt.get('reason', 'access denied'))


def config():
    cfg = json.loads(SETTINGS.read_text())
    return cfg, hashlib.sha256(SETTINGS.read_bytes()).hexdigest()


def save(s3, key, data):
    _, etag = archive.read_json(s3, key)
    return archive.write_json(s3, key, data, etag)


def transcription_identity(day, group):
    """A transcription snapshot may cover a partial/current day on any talkgroup."""
    parsed = date.fromisoformat(day)
    if str(parsed) != day or type(group) is not int or not 1 <= group <= 65535:
        raise ValueError('Unsupported transcription date or talkgroup')
    start = datetime.combine(parsed, day_time(), archive.ZONE)
    end = datetime.combine(parsed+timedelta(days=1), day_time(), archive.ZONE)
    if start > datetime.now(timezone.utc):
        raise ValueError('Future transcription date')
    return start, end, f'dcfems/{group}/{day}'


def normalize_call(call, day, group):
    c = copy.deepcopy(call)
    stamp = c.get('timestamp_utc') or c.get('time')
    dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    start, end, prefix = transcription_identity(day, group)
    if dt.tzinfo is None or not start <= dt < end:
        raise ValueError('Call outside requested Mountain day')
    epoch = int(dt.timestamp())
    if c.get('talkgroup', c.get('talkgroupNum', group)) != group:
        raise ValueError('Call talkgroup mismatch')
    url = c.get('media_url', c.get('url'))
    if isinstance(url, str) and url.startswith('r2://'):
        name = c.get('original_filename', '')
        storage = c.get('audio_storage', {})
        key = prefix+'/'+name
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:m4a|wav|mp3|flac|ogg|opus)', name)
                or url != 'r2://'+archive.BUCKET+'/'+key
                or (storage.get('bucket'), storage.get('key'), storage.get('verified')) != (archive.BUCKET, key, True)
                or storage.get('sha256') != c.get('sha256') or storage.get('size_bytes') != c.get('size_bytes')
                or not re.fullmatch(r'[0-9a-f]{64}', c.get('sha256', ''))
                or not isinstance(c.get('size_bytes'), int) or c['size_bytes'] <= 0):
            raise ValueError('Invalid saved R2 audio identity')
    else:
        name = archive.source_url(url, group, epoch)
    cid = c.get('id', c.get('_id'))
    if not isinstance(cid, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', cid):
        raise ValueError('Invalid source call identifier')
    seconds = c.get('displayed_seconds', c.get('len'))
    if not isinstance(seconds, (float, int)) or not 0 <= seconds < 86400:
        raise ValueError('Invalid displayed duration')
    c.update(id=cid, epoch=epoch, talkgroup=group, media_url=url,
             original_filename=name, displayed_seconds=seconds,
             timestamp_mountain=dt.astimezone(archive.ZONE).isoformat(),
             radio_ids=sorted({str(v) for v in (c.get('radio_ids',[]) + [x.get('src') for x in c.get('srcList',[])]) if str(v).isdigit() and int(v)>1}))
    return c


def merge_documents(documents):
    days = {}
    for key, data in documents:
        day, group = data['date'], data['talkgroup']
        if data.get('system') != 'dcfems':
            raise ValueError('Unexpected source system')
        transcription_identity(day, group)
        entry = days.setdefault((day, group), {'date': day, 'talkgroup': group,
            'system': 'dcfems', 'sources': [], 'coverage': 'incomplete', 'calls': {}})
        entry['sources'].append(key)
        if data.get('coverage') == 'complete':
            entry['coverage'] = 'complete'
        for raw in data['calls']:
            c = normalize_call(raw, day, group)
            prior = entry['calls'].get(c['id'])
            if prior and (prior['epoch'], prior['original_filename'], prior['media_url'], prior['displayed_seconds']) != (c['epoch'], c['original_filename'], c['media_url'], c['displayed_seconds']):
                raise ValueError('Conflicting source call identity')
            if not prior or c.get('audio_status') == 'downloaded':
                entry['calls'][c['id']] = c
    for entry in days.values():
        entry['calls'] = sorted(entry['calls'].values(), key=lambda c:(c['epoch'], c['id']))
        # Distinct OpenMHz call IDs can reference the same second/audio URL.
        # Preserve both metadata entries; verified audio objects can be shared.
        entry['count'] = len(entry['calls'])
    return list(days.values())


def split_jobs(days, size=200, one_per_day=False):
    jobs = []
    for data in sorted(days, key=lambda d:(d['date'], d['talkgroup'])):
        step = max(1, len(data['calls'])) if one_per_day else size
        for start in range(0, len(data['calls']), step):
            jobs.append({'part': len(jobs), 'date': data['date'], 'talkgroup': data['talkgroup'],
                         'start': start, 'end': min(start+step, len(data['calls']))})
    if len(jobs) > 256:
        raise ValueError('Request exceeds GitHub matrix limit; split request explicitly')
    return jobs


def select_requested_days(s3, days, request):
    start = request.get('start_date')
    excluded = set(request.get('exclude_talkgroups', []))
    selected = []
    for data in days:
        if request.get('dates') and data['date'] not in request['dates']:
            continue
        if request.get('talkgroups') and data['talkgroup'] not in request['talkgroups']:
            continue
        if (start and data['date'] < start) or data['talkgroup'] in excluded:
            continue
        if request.get('saved_audio_only'):
            calls = []
            for call in data['calls']:
                prefix = transcription_identity(data['date'], data['talkgroup'])[2]
                saved, _ = archive.read_json(s3, prefix+'/audio-metadata/'+call['id']+'.json')
                storage = call.get('audio_storage', {})
                if saved and saved.get('verified') is True:
                    calls.append(call)
                elif (storage.get('verified') is True and storage.get('bucket') == archive.BUCKET
                      and storage.get('key') == prefix+'/'+call['original_filename']
                      and storage.get('sha256') == call.get('sha256')
                      and storage.get('size_bytes') == call.get('size_bytes')):
                    calls.append(call)
            data = dict(data, calls=calls, count=len(calls))
        if data['calls']:
            selected.append(data)
    return selected



def reconcile_saved_passes(s3, root, request):
    """Reconcile the frozen request into separate R2 records; preserve raw ASR."""
    from reconcile_utah_county_snapshot import conservative_text, concerns
    plan, _ = archive.read_json(s3, root+'/plan.json')
    _, signature = config()
    if not plan or plan['bucket'] != archive.BUCKET or plan['settings_sha256'] != signature:
        raise ValueError('Missing or incompatible frozen transcription plan')
    if plan['total_calls'] != request['target_calls']:
        raise ValueError('Frozen plan count differs from reconciliation request')
    pairs = sorted({(j['date'], j['talkgroup']) for j in plan['jobs']})
    if set(pairs) != {(d, g) for d in request['dates'] for g in request['talkgroups']}:
        raise ValueError('Frozen plan scope differs from reconciliation request')
    selected_dates = request.get('reconcile_dates')
    if selected_dates is not None:
        if not selected_dates or not set(selected_dates) <= set(request['dates']):
            raise ValueError('Reconciliation selection is outside frozen scope')
        pairs = [(d, g) for d, g in pairs if d in selected_dates]
    expected_calls = request.get('reconcile_target_calls', plan['total_calls'])
    if not isinstance(expected_calls, int) or expected_calls <= 0:
        raise ValueError('Invalid reconciliation target count')
    pending = []
    seen = set()
    methods = {}
    review = 0
    for day, group in pairs:
        prefix = transcription_identity(day, group)[2]
        data, _ = archive.read_json(s3, f'{root}/inputs/{group}/{day}.json')
        if not data or (data['date'], data['talkgroup'], data['system']) != (day, group, 'dcfems'):
            raise ValueError('Frozen input identity mismatch')
        calls = []
        for raw in sorted(data['calls'], key=lambda v: (v['epoch'], v['id'])):
            call = normalize_call(raw, day, group)
            if call['id'] in seen:
                raise ValueError('Duplicate reconciliation call')
            seen.add(call['id'])
            key = result_key(data, call, signature)
            record, _ = archive.read_json(s3, key)
            validate_result(record, call, signature)
            if not record or set(record.get('passes', {})) != KINDS:
                raise ValueError('Missing transcription pass for '+call['id'])
            aid = record['audio']
            if (aid.get('call_id'), aid.get('epoch'), aid.get('bucket'), aid.get('key'), aid.get('verified')) != (
                    call['id'], call['epoch'], archive.BUCKET, prefix+'/'+call['original_filename'], True):
                raise ValueError('Reconciliation audio identity mismatch')
            if (not re.fullmatch(r'[0-9a-f]{64}', aid.get('sha256', ''))
                    or not isinstance(aid.get('size_bytes'), int) or aid['size_bytes'] <= 0
                    or aid['sha256'] != call.get('sha256') or aid['size_bytes'] != call.get('size_bytes')):
                raise ValueError('Reconciliation audio digest or size mismatch')
            text, method = conservative_text(record['passes'])
            flags = concerns(record)
            if flags and '[' not in text:
                text = '['+text.rstrip('.')+'?]'
            needs_review = bool(flags or '[' in text)
            review += needs_review
            methods[method] = methods.get(method, 0)+1
            calls.append(dict(id=call['id'], epoch=call['epoch'],
                timestamp_mountain=call['timestamp_mountain'],
                original_filename=call['original_filename'], radio_ids=call['radio_ids'],
                transcript=text, original_transcript=text, reconciled=True,
                reconciliation_method=method, confidence_flags=flags, needs_review=needs_review,
                validated=False, human_validated=False, audio_listening_verified=False,
                settings_sha256=signature, audio=aid, source_passes=record['passes'],
                source_checkpoint={'bucket':archive.BUCKET, 'key':key}))
        output = dict(schema_version=1, system='dcfems', talkgroup=group, date=day,
            timezone='America/Denver', count=len(calls), coverage='frozen-request-calls',
            coverage_note='Covers the frozen request; does not establish complete radio reception.',
            method='Conservative automated comparison of three ASR passes. Disagreements are bracketed; no audio listening or human verification.',
            reconciled=True, human_validated=False, source_request=root,
            settings_sha256=signature, calls=calls)
        pending.append((prefix+'/reconciled/'+signature+'/calls.json', output))
    if len(seen) != expected_calls:
        raise ValueError('Reconciliation input count differs from frozen plan')
    outputs = []
    for key, output in pending:
        save(s3, key, output)
        stored, _ = archive.read_json(s3, key)
        if stored != output:
            raise ValueError('Reconciliation output failed read-back verification')
        outputs.append({'key':key, 'count':output['count'],
                        'sha256':hashlib.sha256(json.dumps(output,sort_keys=True).encode()).hexdigest()})
    result = dict(reconciled_calls=len(seen), target_calls=expected_calls,
        needs_audio_review=review, human_verified=0, methods=methods,
        bucket=archive.BUCKET, outputs=outputs, raw_passes_preserved=True,
        verified_by_readback=True, completed_at=datetime.now(timezone.utc).isoformat())
    save(s3, root+'/reconciliation-status.json', result)
    print('County reconciliation: '+json.dumps(result), flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
            f.write('Reconciled '+str(len(seen))+' calls; '+str(review)+' flagged for audio review. All results saved and read back in R2.\n')
    return result


def prepare(s3, root):
    request = json.loads(REQUEST.read_text())
    if request.get('action') == 'reconcile':
        result = reconcile_saved_passes(s3, root, request)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
                f.write('matrix={"include":[]}\nhas_work=false\n')
        return result
    if not request.get('saved_audio_only'):
        check_source_access(s3)
    existing, _ = archive.read_json(s3, root+'/plan.json')
    if existing:
        plan = existing
    else:
        documents = []
        selection = None
        if request.get('call_selection_key'):
            selection, keys = read_call_selection(s3, request)
        elif request.get('dates') and request.get('talkgroups'):
            # Explicit day/group requests use canonical manifests only. Broad
            # investigation snapshots can contain unrelated or mixed groups.
            keys = [transcription_identity(day, group)[2]+'/calls.json'
                    for day in request['dates'] for group in request['talkgroups']]
        else:
            keys = []
            for prefix in ('dcfems/', 'investigations/'):
                for page in s3.get_paginator('list_objects_v2').paginate(Bucket=archive.BUCKET, Prefix=prefix):
                    keys.extend(item['Key'] for item in page.get('Contents', []) if item['Key'].endswith('/calls.json'))
        for key in keys:
            data, _ = archive.read_json(s3, key)
            if data is None:
                if request.get('allow_missing_days') and request.get('saved_audio_only') and selection is None:
                    continue
                raise ValueError('Frozen source metadata is missing: '+key)
            if request.get('skip_unavailable_audio') and request.get('saved_audio_only'):
                data = dict(data, calls=[c for c in data['calls']
                    if c.get('audio_status') != 'unavailable'])
            if selection is not None:
                groups = {}
                for call in data['calls']:
                    expected = selection.get(call.get('id', call.get('_id')))
                    if expected is None:
                        continue
                    day, group, _, _ = expected
                    if data['date'] != day or data.get('talkgroup') not in (None, group):
                        raise ValueError('Source document does not match selected date/talkgroup')
                    groups.setdefault((day, group), []).append(call)
                # Unfiltered snapshots store all talkgroups in one document.
                for (day, group), calls in groups.items():
                    documents.append((key, dict(data, date=day, talkgroup=group,
                                               coverage='selection-only', calls=calls)))
            elif data['calls']:
                documents.append((key, data))
        days = select_requested_days(s3, merge_documents(documents), request)
        if selection is not None:
            validate_call_selection(days, selection)
        if request.get('target_calls') is not None and sum(d['count'] for d in days) != request['target_calls']:
            raise ValueError('Selected call count differs from explicit request; no workers started')
        cfg, signature = config()
        jobs = split_jobs(days, one_per_day=request.get('one_runner_per_day') is True)
        for data in days:
            save(s3, f"{root}/inputs/{data['talkgroup']}/{data['date']}.json", data)
        plan = {'schema_version': 1, 'bucket': archive.BUCKET, 'settings': cfg,
                'settings_sha256': signature, 'jobs': jobs, 'days': len(days),
                'total_calls': sum(d['count'] for d in days),
                'created_at': datetime.now(timezone.utc).isoformat()}
        save(s3, root+'/plan.json', plan)
    _, signature = config()
    if plan['settings_sha256'] != signature:
        raise ValueError('Request settings changed; use a new explicit request')
    matrix = {'include': plan['jobs']}
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            f.write('matrix='+json.dumps(matrix, separators=(',', ':'))+'\n')
            f.write('has_work='+str(bool(plan['jobs'])).lower()+'\n')
    print(json.dumps({'days':plan['days'],'calls':plan['total_calls'],'jobs':len(plan['jobs'])}), flush=True)
    return plan


def read_call_selection(s3, request):
    """Use only the explicitly frozen target IDs; completed drafts stay excluded."""
    queue, _ = archive.read_json(s3, request['call_selection_key'])
    if not queue or queue.get('context_before') != 0 or queue.get('context_after') != 0:
        raise ValueError('Matching-only request requires an explicit zero-context queue')
    selected = {}
    for job in queue['jobs']:
        transcription_identity(job['date'], job['talkgroup'])
        for cid, epoch, seconds in job['calls']:
            if cid in selected:
                raise ValueError('Duplicate selected call ID')
            selected[cid] = (job['date'], job['talkgroup'], epoch, seconds)
    identity = sorted((cid, group, epoch) for cid, (day, group, epoch, seconds) in selected.items())
    digest = hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()
    if digest != request['call_selection_sha256'] or len(selected) != request['target_calls']:
        raise ValueError('Frozen call selection changed')
    keys = queue['metadata_source_keys']
    if not keys or any(not k.startswith(('dcfems/', 'investigations/', 'transcription-runs/')) or not k.endswith('.json') for k in keys):
        raise ValueError('Unexpected metadata source key')
    return selected, keys


def validate_call_selection(days, selected):
    found = {}
    for data in days:
        for call in data['calls']:
            identity = (data['date'], data['talkgroup'], call['epoch'], call['displayed_seconds'])
            if selected.get(call['id']) != identity:
                raise ValueError('Selected call identity does not match source metadata')
            if call['id'] in found:
                raise ValueError('Selected call occurs in multiple source days')
            found[call['id']] = identity
    if set(found) != set(selected):
        raise ValueError(f'{len(set(selected)-set(found))} selected calls lack source metadata; no workers started')


def reserve_download(s3, pause_ms=1000):
    # Atomic reservation paces all county workers together, including 429 cooldowns.
    key = 'locks/county-source-audio-rate.json'
    while True:
        check_source_access(s3)
        state, etag = archive.read_json(s3, key)
        now = time.time()
        wait = (state or {}).get('next_request_at', 0)-now
        if wait > 0:
            time.sleep(min(wait, 30)+random.uniform(.02,.15))
            continue
        try:
            archive.write_json(s3, key, {'next_request_at':now+pause_ms/1000}, etag)
            return
        except Exception as e:
            if getattr(e,'response',{}).get('Error',{}).get('Code') not in ('PreconditionFailed','ConditionalRequestConflict','412'):
                raise
            time.sleep(random.uniform(.1,.5))


def cooldown(s3, seconds):
    key = 'locks/county-source-audio-rate.json'
    for _ in range(50):
        old, etag = archive.read_json(s3, key)
        try:
            archive.write_json(s3, key, {'next_request_at':max(time.time()+seconds,(old or {}).get('next_request_at',0))}, etag)
            return
        except Exception as e:
            if getattr(e,'response',{}).get('Error',{}).get('Code') not in ('PreconditionFailed','ConditionalRequestConflict','412'):
                raise
    raise RuntimeError('Could not save source cooldown')


def audio(s3, call, day, group, folder, *, pause_ms=1000):
    prefix = transcription_identity(day, group)[2]
    key = prefix+'/'+call['original_filename']
    metadata_key = prefix+'/audio-metadata/'+call['id']+'.json'
    saved, _ = archive.read_json(s3, metadata_key)
    if not saved and json.loads(REQUEST.read_text()).get('saved_audio_only'):
        storage = call.get('audio_storage', {})
        if (storage.get('verified') is not True or storage.get('bucket') != archive.BUCKET
                or storage.get('key') != key or storage.get('sha256') != call.get('sha256')
                or storage.get('size_bytes') != call.get('size_bytes')):
            raise ValueError('Requested saved audio is unavailable; source download disabled')
        response = s3.get_object(Bucket=archive.BUCKET, Key=key)
        with response['Body'] as body:
            content = body.read(storage['size_bytes']+1)
        if len(content) != storage['size_bytes'] or hashlib.sha256(content).hexdigest() != storage['sha256']:
            raise ValueError('Stored audio failed checksum verification')
        path = folder/call['original_filename']
        path.write_bytes(content)
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error',
            '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)], timeout=90))
        duration = float(probe['format']['duration'])
        if not any(s.get('codec_type') == 'audio' for s in probe.get('streams', [])) or not 0 < duration < 86400:
            raise ValueError('Invalid saved audio stream or duration')
        saved = {'call_id':call['id'], 'epoch':call['epoch'], 'bucket':archive.BUCKET,
                 'key':key, 'sha256':storage['sha256'], 'size_bytes':storage['size_bytes'],
                 'duration_seconds':duration, 'verified':True}
        save(s3, metadata_key, saved)
    if not saved:
        reserve_download(s3, pause_ms=pause_ms)
        try:
            content, duration = archive.fetch_audio(call, group)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                save(s3, SOURCE_HALT_KEY, {'blocked': True, 'status': e.code,
                    'reason': f'OpenMHz audio returned HTTP {e.code}; review source access before resuming',
                    'updated_at': datetime.now(timezone.utc).isoformat()})
                raise SourceAccessDenied(f'OpenMHz audio returned HTTP {e.code}') from e
            if e.code == 429:
                retry = e.headers.get('Retry-After', '60') if e.headers else '60'
                cooldown(s3, max(60, int(retry) if retry.isdigit() else 60))
            raise
        digest = hashlib.sha256(content).hexdigest()
        try:
            s3.put_object(Bucket=archive.BUCKET, Key=key, Body=content,
                ContentType='audio/mp4', Metadata={'sha256':digest}, IfNoneMatch='*')
        except Exception as e:
            if getattr(e,'response',{}).get('Error',{}).get('Code') not in ('PreconditionFailed','412'):
                raise
        archive.verify_object(s3,key,digest,len(content))
        saved = {'call_id':call['id'],'epoch':call['epoch'],'bucket':archive.BUCKET,'key':key,
                 'sha256':digest,'size_bytes':len(content),'duration_seconds':duration,'verified':True}
        try:
            save(s3, metadata_key, saved)
        except Exception as e:
            if getattr(e,'response',{}).get('Error',{}).get('Code') not in ('PreconditionFailed','ConditionalRequestConflict','412'):
                raise
            other,_=archive.read_json(s3,metadata_key)
            if not other or any(other.get(k)!=saved[k] for k in ('call_id','epoch','key','sha256','size_bytes')):
                raise ValueError('Concurrent audio identity conflict')
            saved=other
    if (saved['call_id'],saved['epoch'],saved['bucket'],saved['key'],saved['verified']) != (call['id'],call['epoch'],archive.BUCKET,key,True):
        raise ValueError('Stored audio identity mismatch')
    path = folder/call['original_filename']
    if not path.exists():
        response = s3.get_object(Bucket=archive.BUCKET,Key=key)
        with response['Body'] as body:content=body.read(saved['size_bytes']+1)
        if len(content)!=saved['size_bytes'] or hashlib.sha256(content).hexdigest()!=saved['sha256']:
            raise ValueError('Stored audio failed checksum verification')
        path.write_bytes(content)
    return path,saved


def result_key(data, call, signature):
    return f"dcfems/{data['talkgroup']}/{data['date']}/transcription/{signature}/{call['id']}.json"


def validate_result(saved, call, signature):
    if saved and (saved.get('call_id'),saved.get('epoch'),saved.get('settings_sha256')) != (call['id'],call['epoch'],signature):
        raise ValueError('Transcript identity/settings mismatch')
    if saved and not set(saved.get('passes',{})) <= KINDS:
        raise ValueError('Unexpected transcription pass')


def asr(model, source, cfg, duration, prompt=None):
    limit=min(cfg['token_limit_max'],max(cfg['token_limit_base'],math.ceil(cfg['token_limit_base']+cfg['token_limit_per_second']*duration)))
    segments,_=model.transcribe(str(source),language=cfg['language'],beam_size=cfg['beam_size'],
        temperature=cfg['temperature'],condition_on_previous_text=cfg['condition_on_previous_text'],
        vad_filter=cfg['vad_filter'],initial_prompt=prompt,max_new_tokens=limit)
    segments=list(segments);tokens=sum(len(s.tokens) for s in segments)
    return {'text':' '.join(s.text.strip() for s in segments).strip(),'prompt':prompt,
        'duration_seconds':duration,'token_limit':limit,'token_count':tokens,'token_cap_reached':tokens>=limit,
        'segments':[{'start':s.start,'end':s.end,'text':s.text,'avg_logprob':s.avg_logprob,
            'no_speech_prob':s.no_speech_prob,'compression_ratio':s.compression_ratio} for s in segments]}


def worker(s3, root, part, model_dir):
    from faster_whisper import WhisperModel
    plan,_=archive.read_json(s3,root+'/plan.json')
    cfg,signature=config()
    if plan['settings_sha256']!=signature or importlib.metadata.version('faster-whisper')!=cfg['engine_version']:
        raise ValueError('Pinned ASR settings/engine mismatch')
    job=plan['jobs'][part]
    if job['part']!=part:raise ValueError('Wrong shard')
    data,_=archive.read_json(s3,f"{root}/inputs/{job['talkgroup']}/{job['date']}.json")
    calls=data['calls'];status_key=f'{root}/shards/{part:03d}.json'
    model=None;cache={};done=0;errors=[]
    def get_model():
        nonlocal model
        if model is None:
            model=WhisperModel(cfg['model'],device=cfg['device'],compute_type=cfg['compute_type'],cpu_threads=cfg['cpu_threads'],download_root=model_dir)
        return model
    def status(state):
        save(s3,status_key,dict(job,state=state,completed=done,target=job['end']-job['start'],errors=errors,
            settings_sha256=signature,updated_at=datetime.now(timezone.utc).isoformat(),reconciled=False))
    status('running')
    try:
        for i in range(job['start'],job['end']):
            call=calls[i];key=result_key(data,call,signature);record,_=archive.read_json(s3,key)
            validate_result(record,call,signature)
            if record and set(record['passes'])==KINDS:
                done+=1;status('running');continue
            with tempfile.TemporaryDirectory(prefix='county-radio-audio-') as tmp:
                folder=Path(tmp)
                try:
                    source,identity=audio(s3,call,data['date'],data['talkgroup'],folder)
                    record=record or {'call_id':call['id'],'epoch':call['epoch'],'index':i+1,'radio_ids':call.get('radio_ids',[str(s['src']) for s in call.get('srcList',[])]),
                        'settings_sha256':signature,'audio':identity,'passes':{},'reconciled':False,'human_validated':False}
                    if record['audio']['sha256']!=identity['sha256']:raise ValueError('Audio changed since checkpoint')
                    for kind in ['original','filtered','context']:
                        if kind in record['passes']:continue
                        prompt=None;current=source
                        if kind=='filtered':
                            current=folder/'filtered.wav'
                            subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(source),'-af',cfg['filter'],'-ar',str(cfg['sample_rate']),'-ac','1',str(current)],check=True,timeout=90)
                        elif kind=='context':
                            previous=[]
                            for j in context_indices(calls,i,cfg):
                                prior=calls[j];prior_record,_=archive.read_json(s3,result_key(data,prior,signature));validate_result(prior_record,prior,signature)
                                if prior_record and 'original' in prior_record['passes']:
                                    text=prior_record['passes']['original']['text']
                                elif prior['id'] in cache:text=cache[prior['id']]
                                else:
                                    path,aid=audio(s3,prior,data['date'],data['talkgroup'],folder)
                                    text=asr(get_model(),path,cfg,aid['duration_seconds'])['text']
                                    cache[prior['id']]=text
                                previous.append(text)
                            prompt=' '.join(t for t in previous if t).strip()[-cfg['context_max_characters']:] or None
                        record['passes'][kind]=asr(get_model(),current,cfg,identity['duration_seconds'],prompt)
                        save(s3,key,record)
                        if kind=='original':cache[call['id']]=record['passes'][kind]['text']
                        print(f"Part {part} call {i+1}/{len(calls)} {kind} checkpointed",flush=True)
                    done+=1
                except Exception as error:
                    errors.append({'call_id':call['id'],'index':i+1,'error':str(error)[:500]})
                    print(f"Part {part} call {i+1}: {type(error).__name__}: {error}",flush=True)
                    if isinstance(error, SourceAccessDenied):
                        raise
            status('running')
            # Context needs only a few preceding originals, not a day-sized cache.
            if len(cache)>20:cache={k:v for k,v in list(cache.items())[-10:]}
    finally:
        status('complete' if done==job['end']-job['start'] else 'incomplete')
    if errors:raise SystemExit('Some clips remain incomplete; existing passes are saved in R2')


def report(s3, root):
    if json.loads(REQUEST.read_text()).get('action') == 'reconcile':
        result, _ = archive.read_json(s3, root+'/reconciliation-status.json')
        if not result or not result.get('verified_by_readback'):
            raise ValueError('Missing verified reconciliation report')
        print('County reconciliation: '+json.dumps(result), flush=True)
        return result
    plan,_=archive.read_json(s3,root+'/plan.json');rows=[]
    for job in plan['jobs']:
        state,_=archive.read_json(s3,f"{root}/shards/{job['part']:03d}.json")
        rows.append(state or dict(job,state='not_started',completed=0))
    # This final reporting job holds the county archive/index lock.
    # Update existing canonical manifests only; partial source days stay partial.
    for day,group in sorted({(j['date'],j['talkgroup']) for j in plan['jobs']}):
        if json.loads(REQUEST.read_text()).get('canonical_audio_verified') is True:
            continue  # A verified frozen manifest requires no canonical audio/index rewrite.
        key=f'dcfems/{group}/{day}/calls.json';data,etag=archive.read_json(s3,key)
        if data is None:continue
        changed=False
        for call in data['calls']:
            aid,_=archive.read_json(s3,f'dcfems/{group}/{day}/audio-metadata/{call["id"]}.json')
            if aid and aid.get('verified') is True and aid['epoch']==call['epoch']:
                call.update(audio_status='downloaded',audio_downloaded=True,sha256=aid['sha256'],size_bytes=aid['size_bytes'],audio_duration_seconds=aid['duration_seconds'],source_duration_matches=True,
                    audio_storage={'provider':'r2','bucket':archive.BUCKET,'key':aid['key'],'sha256':aid['sha256'],'size_bytes':aid['size_bytes'],'verified':True})
                changed=True
        if changed:
            archive.write_json(s3,key,data,etag)
            if day < datetime.now(archive.ZONE).date().isoformat() and all(k in data for k in ('agency','talkgroup_name')):
                archive.update_index(s3,data)
    result={'total_calls':plan['total_calls'],'three_pass_clips':sum(r['completed'] for r in rows),
            'shards':rows,'reconciled':False,'audio_bucket':archive.BUCKET,'results_bucket':archive.BUCKET}
    result['consolidation_pending']=True
    save(s3,root+'/status.json',result)
    from consolidate_county_passes import consolidate_run
    consolidated=consolidate_run(s3,root,apply=True)
    result['consolidation_pending']=False
    result['consolidation']=consolidated['counts']
    save(s3,root+'/status.json',result)
    text=f"County three-pass candidates: {result['three_pass_clips']}/{result['total_calls']}; audio and results in {archive.BUCKET}. Reconciliation remains separate."
    print(text)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:f.write(text+'\n')


def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','worker','report']);p.add_argument('--part',type=int);p.add_argument('--model-dir',default=os.environ.get('RUNNER_TEMP','/tmp')+'/county-radio-models');args=p.parse_args()
    request=json.loads(REQUEST.read_text());identifier=request['id']
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,79}',identifier):raise ValueError('Invalid request ID')
    root='transcription-runs/'+identifier;s3=archive.client();s3.head_bucket(Bucket=archive.BUCKET)
    if request.get('source') == 'raspberry-pi' and args.mode == 'prepare':
        from pi_radio_transcribe import prepare as prepare_pi
        return prepare_pi(s3, root, request)
    if args.mode=='prepare':prepare(s3,root)
    elif args.mode=='worker':worker(s3,root,args.part,args.model_dir)
    else:report(s3,root)

if __name__=='__main__':main()



