#!/usr/bin/env python3
"""Inspect/import the user-provided December county ZIP without changing its bytes."""
import collections
import argparse
import concurrent.futures
import copy
import hashlib
import io
import json
import math
import os
import pathlib
import re
import sqlite3
import stat
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BUCKET = 'utah-county-radio'
ZIP_KEY = 'utah-county-site-month-zips/12.zip'
ZIP_SIZE = 16698175948
ZIP_ETAG = 'd398ff01c7dee9cc1796ffae7a905079-3185'
REPORT_KEY = 'utah-county-site-month-zips/12-import-inspection.json'
REPORT_ROOT = 'utah-county-site-month-zips/12-import-days'
MEMBER = re.compile(r'12/(\d{1,2})/(\d+)-(\d+(?:\.\d+)?)_([0-9.]+)-call_(\d+)\.(json|m4a|wav)')
ZONE = ZoneInfo('America/Denver')


class S3ZipReader(io.RawIOBase):
    """Seekable, bounded-memory reader with an LRU range cache."""
    def __init__(self, client, size, block_size=8*1024*1024):
        self.client, self.size, self.block_size = client, size, block_size
        self.position = 0
        self.cache = collections.OrderedDict()
        self.bytes_fetched = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        pos = offset if whence == 0 else self.position+offset if whence == 1 else self.size+offset if whence == 2 else -1
        if pos < 0:
            raise ValueError('Invalid ZIP seek')
        self.position = pos
        return pos

    def read(self, n=-1):
        n = max(0, self.size-self.position) if n is None or n < 0 else min(n, max(0, self.size-self.position))
        parts = []
        while n:
            block = self.position // self.block_size
            if block not in self.cache:
                start = block*self.block_size
                end = min(start+self.block_size, self.size)-1
                response = self.client.get_object(Bucket=BUCKET, Key=ZIP_KEY,
                    IfMatch='"'+ZIP_ETAG+'"', Range=f'bytes={start}-{end}')
                with response['Body'] as body:
                    content = body.read()
                if len(content) != end-start+1:
                    raise ValueError('Incomplete ZIP range response')
                self.bytes_fetched += len(content)
                self.cache[block] = content
                while len(self.cache) > 3:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(block)
            content = self.cache[block]
            offset = self.position % self.block_size
            take = min(n, len(content)-offset)
            if take <= 0:
                raise ValueError('Invalid ZIP range boundary')
            parts.append(content[offset:offset+take])
            self.position += take
            n -= take
        return b''.join(parts)


def validate_entries(entries):
    names = set()
    for entry in entries:
        path = pathlib.PurePosixPath(entry.filename)
        if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                or '\x00' in entry.filename or entry.filename in names
                or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.flag_bits & 1):
            raise ValueError('Unsafe, duplicate, encrypted, or symlink ZIP member: '+entry.filename)
        names.add(entry.filename)


def client():
    import boto3
    from botocore.config import Config
    return boto3.client('s3', endpoint_url=os.environ['UTAH_COUNTY_R2_ENDPOINT'],
        aws_access_key_id=os.environ['UTAH_COUNTY_R2_ACCESS_KEY_ID'],
        aws_secret_access_key=os.environ['UTAH_COUNTY_R2_SECRET_ACCESS_KEY'],
        region_name='auto', config=Config(connect_timeout=20, read_timeout=120,
            retries={'max_attempts':10,'mode':'standard'}, max_pool_connections=64))


def now():
    return datetime.now(timezone.utc).isoformat()


def error_code(error):
    return str(getattr(error, 'response', {}).get('Error', {}).get('Code', ''))


def read_json(s3, key):
    try:
        r = s3.get_object(Bucket=BUCKET, Key=key)
    except Exception as e:
        if error_code(e) in ('404', 'NoSuchKey', 'NotFound'):
            return None, None
        raise
    with r['Body'] as body:
        return json.load(body), r['ETag']


def put_json(s3, key, data, etag=None, conditional=False):
    payload = (json.dumps(data, separators=(',', ':'), ensure_ascii=False, allow_nan=False)+'\n').encode()
    kw = ({'IfMatch':etag} if etag else {'IfNoneMatch':'*'}) if conditional else {}
    r = s3.put_object(Bucket=BUCKET, Key=key, Body=payload,
        ContentType='application/json', CacheControl='no-cache', **kw)
    check, check_etag = read_json(s3, key)
    if check != data:
        if conditional and check_etag != r['ETag'] and isinstance(data.get('calls'),list):
            observed={str(c.get('id',c.get('_id'))):c for c in check.get('calls',[])}
            if not all(observed.get(str(c.get('id',c.get('_id'))))==c for c in data['calls']):
                raise ValueError('Concurrent JSON update did not preserve records: '+key)
        else:
            raise ValueError('JSON readback differs: '+key)
    return r['ETag']


def checked_zip(s3):
    h = s3.head_object(Bucket=BUCKET, Key=ZIP_KEY)
    if h['ContentLength'] != ZIP_SIZE or h['ETag'].strip('"') != ZIP_ETAG:
        raise ValueError('Source ZIP identity changed')
    return zipfile.ZipFile(S3ZipReader(s3, ZIP_SIZE))


def parse_member(name):
    m = MEMBER.fullmatch(name)
    if not m:
        raise ValueError('Unexpected archive member: '+name)
    raw_day, group, stamp, freq, number, ext = m.groups()
    group, epoch = int(group), int(float(stamp))
    dt = datetime.fromtimestamp(epoch, timezone.utc)
    if not 1 <= int(raw_day) <= 31 or not 1 <= group <= 65535 or not datetime(2026,11,30,tzinfo=timezone.utc)<=dt<datetime(2027,1,2,tzinfo=timezone.utc):
        raise ValueError('Archive identity outside December 2026: '+name)
    return dict(raw_day=str(int(raw_day)), talkgroup=group, epoch=epoch,
        day=dt.astimezone(ZONE).date().isoformat(), stem=name.rsplit('.',1)[0],
        original_filename=name.rsplit('/',1)[1], extension=ext)


def prepare_import(s3):
    with checked_zip(s3) as z:
        entries=z.infolist()
        validate_entries(entries)
        days={}
        for entry in entries:
            if entry.is_dir():
                continue
            info=parse_member(entry.filename)
            row=days.setdefault(info['raw_day'],collections.Counter())
            row[info['extension']]+=1
            row['uncompressed_bytes']+=entry.file_size
        report=dict(source_key=ZIP_KEY,source_etag=ZIP_ETAG,source_size=ZIP_SIZE,
            days={k:dict(v) for k,v in days.items()},state='planned',updated_at=now())
    put_json(s3,'utah-county-site-month-zips/12-import-plan.json',report)
    matrix={'day':sorted(days,key=int)}
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        f.write('matrix='+json.dumps(matrix,separators=(',',':'))+'\n')
    print(json.dumps({'planned_days':len(days),'json':sum(x.get('json',0) for x in days.values()),
        'audio':sum(x.get('m4a',0) for x in days.values()),'wav_excluded':sum(x.get('wav',0) for x in days.values())}))


def content_digest(s3,key):
    r=s3.get_object(Bucket=BUCKET,Key=key)
    sha=hashlib.sha256();size=0
    with r['Body'] as body:
        for part in iter(lambda:body.read(1024*1024),b''):
            sha.update(part);size+=len(part)
    return sha.hexdigest(),size


def upload_audio(s3,info,audio):
    sha=hashlib.sha256(audio).hexdigest();size=len(audio)
    original=info['original_filename']
    key=f"dcfems/{info['talkgroup']}/{info['day']}/{original}"
    conflict=False;created=False
    for attempt in range(2):
        try:
            s3.put_object(Bucket=BUCKET,Key=key,Body=audio,IfNoneMatch='*',
                ContentType='audio/mp4',Metadata={'sha256':sha,'source-archive-etag':ZIP_ETAG})
            created=True
        except Exception as e:
            if error_code(e) not in ('412','PreconditionFailed','ConditionalRequestConflict','409'):
                raise
        observed,observed_size=content_digest(s3,key)
        if (observed,observed_size)==(sha,size):
            return dict(provider='r2',bucket=BUCKET,key=key,sha256=sha,size_bytes=size,
                verified=True,created=created,conflict_preserved=conflict,
                valid_m4a_header=len(audio)>=12 and audio[4:8]==b'ftyp')
        if attempt:
            raise ValueError('Existing alternate audio differs: '+key)
        conflict=True
        key=f"dcfems/{info['talkgroup']}/{info['day']}/{original[:-4]}-{sha[:16]}.m4a"
    raise AssertionError('Audio upload did not finish')


def record_from_metadata(info,raw,raw_sha):
    if raw.get('talkgroup') != info['talkgroup'] or raw.get('short_name','dcfems') != 'dcfems':
        raise ValueError('JSON/filename talkgroup mismatch: '+info['stem'])
    c=copy.deepcopy(raw)
    duration=raw.get('call_length',0)
    if not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<0:
        duration=0;c['source_duration_invalid']=True
    c.update(id='jason-'+hashlib.sha256(info['stem'].encode()).hexdigest()[:24],
        epoch=info['epoch'],timestamp_utc=datetime.fromtimestamp(info['epoch'],timezone.utc).isoformat(),
        timestamp_mountain=datetime.fromtimestamp(info['epoch'],ZONE).isoformat(),
        talkgroup=info['talkgroup'],original_filename=info['original_filename'][:-5]+'.m4a',
        displayed_seconds=duration,
        radio_ids=sorted({str(x['src']) for x in raw.get('srcList',[]) if str(x.get('src','')).isdigit() and int(x['src'])>1}),
        source_metadata_member=info['stem']+'.json',source_metadata_sha256=raw_sha,
        source_archive=ZIP_KEY,source_provider='Jason trunk-recorder archive')
    return c


def merge_day(s3,group,day,new_calls):
    key=f'dcfems/{group}/{day}/calls.json'
    for attempt in range(12):
        old,etag=read_json(s3,key)
        if old and (old.get('system'),old.get('talkgroup'),old.get('date'))!=('dcfems',group,day):
            raise ValueError('Stored daily identity differs: '+key)
        out=copy.deepcopy(old) if old else dict(schema_version=1,system='dcfems',talkgroup=group,
            date=day,timezone='America/Denver',agency='Unidentified',talkgroup_name=f'Talkgroup {group}',
            coverage='source-archive-import',full_day_coverage=False,
            coverage_note='All available records from the provided monthly ZIP; not proof of complete reception.',calls=[])
        by={str(c.get('id',c.get('_id'))):c for c in out['calls']}
        before=len(by)
        for c in new_calls:
            prior=by.get(c['id'])
            if prior:
                if prior.get('sha256') and c.get('sha256') and prior['sha256']!=c['sha256']:
                    c=dict(c,id=c['id']+'-'+c['sha256'][:12]);prior=by.get(c['id'])
                if prior:
                    # Keep all existing transcripts, review flags, notes and source records.
                    merged=copy.deepcopy(c);merged.update(prior);c=merged
            by[c['id']]=c
        # Pull existing completed text into the main daily manifest, matched strictly by call ID.
        prefix=f'dcfems/{group}/{day}/reconciled/'
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET,Prefix=prefix):
            for obj in page.get('Contents',[]):
                if obj['Key'].endswith('/calls.json'):
                    reviewed,_=read_json(s3,obj['Key'])
                    for result in reviewed.get('calls',[]):
                        cid=str(result.get('id',result.get('_id')))
                        if cid in by and not by[cid].get('transcript') and result.get('transcript'):
                            for field in ('transcript','original_transcript','note','notes','needs_review','validated',
                                'human_validated','audio_listening_verified','reconciled','reconciliation_method',
                                'confidence_flags','ai_contextually_reviewed'):
                                if field in result and field not in by[cid]:
                                    by[cid][field]=copy.deepcopy(result[field])
                            by[cid]['transcript']=result['transcript']
        out['calls']=sorted(by.values(),key=lambda c:(c.get('epoch',0),str(c.get('id',c.get('_id')))))
        out['count']=len(out['calls'])
        out['metadata_sources']=list(dict.fromkeys([*out.get('metadata_sources',[]),ZIP_KEY]))
        out['updated_at']=now()
        try:
            put_json(s3,key,out,etag,conditional=True)
            return dict(key=key,date=day,talkgroup=group,count=out['count'],added=out['count']-before,
                source_calls=len(new_calls),transcripts=sum(bool(c.get('transcript')) for c in out['calls']))
        except Exception as e:
            if error_code(e) not in ('412','PreconditionFailed','409','ConditionalRequestConflict'):
                raise
            time.sleep(min(1+attempt,8))
    raise RuntimeError('Daily manifest kept changing: '+key)


def import_raw_day(s3,raw_day):
    report_key=f'{REPORT_ROOT}/{raw_day}.json'
    previous,_=read_json(s3,report_key)
    if previous and previous.get('state')=='complete' and previous.get('source_etag')==ZIP_ETAG:
        print(json.dumps({'raw_day':raw_day,'state':'already-complete'}));return
    counters=collections.Counter();manifests=[];last_progress=time.monotonic()
    def progress(state):
        put_json(s3,report_key,dict(state=state,source_key=ZIP_KEY,source_etag=ZIP_ETAG,
            raw_day=raw_day,counters=dict(counters),manifests=manifests,updated_at=now()))
    progress('running')
    with tempfile.TemporaryDirectory() as tmp, checked_zip(s3) as z:
        db=sqlite3.connect(str(pathlib.Path(tmp)/'calls.sqlite'))
        db.execute('create table metadata (stem text primary key, tg int, day text, data text)')
        db.execute('create table audio (stem text primary key, tg int, day text, data text)')
        selected=[e for e in z.infolist() if not e.is_dir() and re.match(r'12/0?'+raw_day+r'/',e.filename)]
        if not selected:
            raise ValueError('No archive entries for source day '+raw_day)
        selected.sort(key=lambda e:e.header_offset)
        pending={}
        def collect(done):
            for future in done:
                info=pending.pop(future);saved=future.result()
                db.execute('insert into audio values (?,?,?,?)',(info['stem'],info['talkgroup'],info['day'],json.dumps(saved)))
                counters['audio_verified']+=1
                counters['audio_created' if saved['created'] else 'audio_existing_verified']+=1
                counters['audio_bytes']+=saved['size_bytes']
                if saved['conflict_preserved']:counters['audio_conflicts_preserved']+=1
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            for e in selected:
                info=parse_member(e.filename)
                if info['extension']=='wav':
                    counters['wav_excluded']+=1
                    counters['entries_processed']+=1
                    continue  # Preserve in source ZIP; never extract, upload or convert.
                if e.file_size > 512*1024*1024:
                    raise ValueError('Unexpectedly large single member: '+e.filename)
                content=z.read(e)  # ZIP CRC is verified by zipfile before upload.
                if info['extension']=='json':
                    try:
                        raw=json.loads(content)
                    except (json.JSONDecodeError,UnicodeDecodeError) as exc:
                        raw={'talkgroup':info['talkgroup'],'srcList':[]}
                        c=record_from_metadata(info,raw,hashlib.sha256(content).hexdigest())
                        c.update(source_metadata_missing=True,source_metadata_invalid=True,source_metadata_size_bytes=len(content),source_metadata_error=str(exc))
                        counters['malformed_metadata']+=1
                        if not content:counters['empty_metadata']+=1
                        print(json.dumps({'unavailable_metadata':e.filename,'bytes':len(content)}),flush=True)
                    else:
                        c=record_from_metadata(info,raw,hashlib.sha256(content).hexdigest())
                    db.execute('insert into metadata values (?,?,?,?)',(info['stem'],info['talkgroup'],info['day'],json.dumps(c)))
                    counters['metadata_records']+=1
                elif not content:
                    db.execute('insert into audio values (?,?,?,?)',(info['stem'],info['talkgroup'],info['day'],json.dumps({'empty':True})))
                    counters['audio_empty']+=1
                    print(json.dumps({'unavailable_audio':e.filename,'bytes':0}),flush=True)
                else:
                    pending[pool.submit(upload_audio,s3,info,content)]=info
                    if len(pending)>=64:
                        done,_=concurrent.futures.wait(pending,return_when=concurrent.futures.FIRST_COMPLETED)
                        collect(done)
                counters['entries_processed']+=1
                if time.monotonic()-last_progress>=60:
                    collect([f for f in pending if f.done()]);db.commit();progress('running')
                    print(json.dumps({'raw_day':raw_day,**counters}),flush=True)
                    last_progress=time.monotonic()
            collect(list(pending))
        db.commit()
        pairs=set(db.execute('select tg,day from metadata union select tg,day from audio'))
        for group,day in sorted(pairs):
            calls_out=[]
            for stem,text in db.execute('select stem,data from metadata where tg=? and day=?',(group,day)):
                c=json.loads(text);row=db.execute('select data from audio where stem=?',(stem,)).fetchone()
                if row:
                    audio=json.loads(row[0])
                    if audio.get('empty'):
                        c.update(audio_status='unavailable',audio_downloaded=False,audio_missing_reason='M4A member in source ZIP is empty',source_audio_empty=True)
                    else:
                        c.update(audio_storage={k:v for k,v in audio.items() if k not in ('created','conflict_preserved')},
                            audio_status='downloaded',audio_downloaded=True,sha256=audio['sha256'],size_bytes=audio['size_bytes'],
                            original_filename=audio['key'].rsplit('/',1)[1],media_url='r2://'+BUCKET+'/'+audio['key'])
                else:
                    c.update(audio_status='unavailable',audio_downloaded=False,
                        audio_missing_reason='No matching M4A member in the provided ZIP')
                    counters['metadata_only']+=1
                calls_out.append(c)
            for stem,text in db.execute('select a.stem,a.data from audio a left join metadata m on m.stem=a.stem where a.tg=? and a.day=? and m.stem is null',(group,day)):
                audio=json.loads(text);info=parse_member(stem+'.m4a')
                c=record_from_metadata(dict(info,original_filename=info['original_filename'][:-4]+'.json'),
                    {'talkgroup':group,'srcList':[]},'')
                if audio.get('empty'):
                    c.update(source_metadata_missing=True,audio_status='unavailable',audio_downloaded=False,audio_missing_reason='M4A member in source ZIP is empty',source_audio_empty=True)
                else:
                    c.update(source_metadata_missing=True,audio_storage={k:v for k,v in audio.items() if k not in ('created','conflict_preserved')},
                        audio_status='downloaded',audio_downloaded=True,sha256=audio['sha256'],size_bytes=audio['size_bytes'],
                        original_filename=audio['key'].rsplit('/',1)[1],media_url='r2://'+BUCKET+'/'+audio['key'])
                calls_out.append(c);counters['audio_only']+=1
            manifests.append(merge_day(s3,group,day,calls_out))
            counters['manifests_written']+=1
        progress('complete')
    print(json.dumps({'raw_day':raw_day,'state':'complete',**counters}),flush=True)


def collect_final_inputs(s3):
    plan,_=read_json(s3,'utah-county-site-month-zips/12-import-plan.json')
    if not plan or not plan.get('days'):
        raise ValueError('Missing import plan')
    if plan.get('source_etag',ZIP_ETAG)!=ZIP_ETAG:
        raise ValueError('Import plan source identity changed')
    keys=set();totals=collections.Counter()
    for raw_day in plan['days']:
        report,_=read_json(s3,f'{REPORT_ROOT}/{raw_day}.json')
        if not report or report.get('state')!='complete' or report.get('source_etag')!=ZIP_ETAG:
            raise ValueError('Source day not complete: '+raw_day)
        if report['counters'].get('metadata_records',0)!=plan['days'][raw_day].get('json',0) or (report['counters'].get('audio_verified',0)+report['counters'].get('audio_empty',0))!=plan['days'][raw_day].get('m4a',0):
            raise ValueError('Source day counts differ: '+raw_day)
        if report['counters'].get('wav_excluded',0)!=plan['days'][raw_day].get('wav',0):
            raise ValueError('Excluded WAV count differs: '+raw_day)
        totals.update(report['counters'])
        keys.update(x['key'] for x in report['manifests'])
    if not keys:
        raise ValueError('No imported manifest keys')
    return dict(source_etag=ZIP_ETAG,keys=sorted(keys),totals=dict(totals))


def verify_manifest(s3,key):
    d,_=read_json(s3,key)
    if not d or not isinstance(d.get('calls'),list):
        raise ValueError('Missing or invalid daily manifest: '+key)
    if key!=f"dcfems/{d['talkgroup']}/{d['date']}/calls.json" or d['count']!=len(d['calls']):
        raise ValueError('Daily manifest identity or count differs: '+key)
    row={k:d[k] for k in ('date','talkgroup','count')}
    # Preserve a known label, otherwise defer to the current index or an explicit unknown value.
    for k in ('agency','talkgroup_name'):
        if isinstance(d.get(k),str) and d[k].strip():
            row[k]=d[k]
    row.update(metadata_key=key,coverage=d.get('coverage'),full_day_coverage=d.get('full_day_coverage',False),
        downloaded=sum(c.get('audio_status')=='downloaded' for c in d['calls']),
        unavailable=sum(c.get('audio_status')=='unavailable' for c in d['calls']),
        failed=sum(c.get('audio_status')=='failed' for c in d['calls']),
        transcribed=sum(bool(c.get('transcript')) for c in d['calls']))
    row['remaining']=row['count']-row['downloaded']-row['unavailable']-row['failed']
    return row


def assert_source_identity(s3):
    head=s3.head_object(Bucket=BUCKET,Key=ZIP_KEY)
    if head['ContentLength']!=ZIP_SIZE or head['ETag'].strip('"')!=ZIP_ETAG:
        raise ValueError('Source ZIP identity changed during import')


def publish_final_report(s3,rows,totals):
    assert_source_identity(s3)
    for attempt in range(12):
        index,etag=read_json(s3,'index.json')
        index=index or dict(schema_version=1,system='dcfems',days=[])
        merged={r['metadata_key']:r for r in index.get('days',[])}
        final_rows=[]
        for original in rows:
            row=dict(original)
            previous=merged.get(row['metadata_key'],{})
            row['agency']=row.get('agency') or previous.get('agency') or 'Unidentified'
            row['talkgroup_name']=row.get('talkgroup_name') or previous.get('talkgroup_name') or f"Talkgroup {row['talkgroup']}"
            merged[row['metadata_key']]={**previous,**row}
            final_rows.append(row)
        index['days']=sorted(merged.values(),key=lambda r:(r['date'],r['talkgroup']),reverse=True)
        index['updated_at']=now()
        try:
            put_json(s3,'index.json',index,etag,conditional=True);break
        except Exception as e:
            if error_code(e) not in ('412','PreconditionFailed','409','ConditionalRequestConflict'):raise
            time.sleep(min(1+attempt,8))
    else:raise RuntimeError('Archive index kept changing')
    assert_source_identity(s3)
    report=dict(state='complete',source_key=ZIP_KEY,source_etag=ZIP_ETAG,source_size=ZIP_SIZE,
        source_zip_preserved=True,counters=dict(totals),manifest_count=len(final_rows),
        talkgroups=len({r['talkgroup'] for r in final_rows}),dates=sorted({r['date'] for r in final_rows}),
        manifests=final_rows,updated_at=now())
    put_json(s3,'utah-county-site-month-zips/12-import-report.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='manifests'},indent=2))


def finalize_import(s3):
    inputs=collect_final_inputs(s3)
    publish_final_report(s3,[verify_manifest(s3,k) for k in inputs['keys']],inputs['totals'])


VERIFY_SHARDS=6

def verification_root():
    run_id=os.environ['GITHUB_RUN_ID']
    if not re.fullmatch(r'\d+',run_id):
        raise ValueError('Invalid GitHub run ID')
    return f'utah-county-site-month-zips/12-final-verification/{run_id}/'


def prepare_verification(s3):
    assert_source_identity(s3)
    inputs=collect_final_inputs(s3)
    inputs['shards']=VERIFY_SHARDS
    put_json(s3,verification_root()+'plan.json',inputs)
    print(f"Verified source-day batch totals; {len(inputs['keys'])} manifests assigned to {VERIFY_SHARDS} shards")


def read_verification_plan(s3):
    plan,_=read_json(s3,verification_root()+'plan.json')
    if not plan or plan.get('source_etag')!=ZIP_ETAG or plan.get('shards')!=VERIFY_SHARDS:
        raise ValueError('Invalid parallel verification plan')
    if not plan['keys'] or len(set(plan['keys']))!=len(plan['keys']):
        raise ValueError('Invalid parallel manifest selection')
    return plan


def verify_shard(s3,shard):
    plan=read_verification_plan(s3)
    if not 0<=shard<VERIFY_SHARDS:
        raise ValueError('Invalid shard number')
    keys=plan['keys'][shard::VERIFY_SHARDS]
    rows=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for i,row in enumerate(pool.map(lambda k:verify_manifest(s3,k),keys),1):
            rows.append(row)
            if i%100==0: print(f'Shard {shard}: {i}/{len(keys)}',flush=True)
    put_json(s3,verification_root()+f'shard-{shard}.json',dict(state='complete',source_etag=ZIP_ETAG,shard=shard,rows=rows))
    print(f'Shard {shard}: {len(rows)} manifests verified')


def finalize_shards(s3):
    plan=read_verification_plan(s3)
    current=collect_final_inputs(s3)
    if current['keys']!=plan['keys'] or current['totals']!=plan['totals']:
        raise ValueError('Daily import reports changed since verification plan')
    rows=[]
    for shard in range(VERIFY_SHARDS):
        report,_=read_json(s3,verification_root()+f'shard-{shard}.json')
        if not report or report.get('state')!='complete' or report.get('source_etag')!=ZIP_ETAG or report.get('shard')!=shard:
            raise ValueError(f'Missing verified shard {shard}')
        if [r['metadata_key'] for r in report['rows']]!=plan['keys'][shard::VERIFY_SHARDS]:
            raise ValueError(f'Verification coverage mismatch in shard {shard}')
        rows.extend(report['rows'])
    if sorted(r['metadata_key'] for r in rows)!=plan['keys']:
        raise ValueError('Parallel verification coverage incomplete')
    publish_final_report(s3,sorted(rows,key=lambda r:r['metadata_key']),plan['totals'])


def inspect_zip(s3):
    head = s3.head_object(Bucket=BUCKET, Key=ZIP_KEY)
    if head['ContentLength'] != ZIP_SIZE or head['ETag'].strip('"') != ZIP_ETAG:
        raise ValueError('Source ZIP changed; stop before importing')
    reader = S3ZipReader(s3, ZIP_SIZE)
    with zipfile.ZipFile(reader) as z:
        entries = z.infolist()
        validate_entries(entries)
        counts, sizes = collections.Counter(), collections.Counter()
        top = collections.Counter()
        for e in entries:
            if e.is_dir():
                continue
            ext = pathlib.PurePosixPath(e.filename).suffix.lower() or '(no extension)'
            counts[ext] += 1
            sizes[ext] += e.file_size
            top[e.filename.split('/')[0]] += 1
        samples = []
        json_entries = [e for e in entries if e.filename.lower().endswith('.json') and e.file_size < 10*1024*1024]
        selected = json_entries[:3]
        if len(json_entries) > 3:
            selected += [json_entries[len(json_entries)//2], json_entries[-1]]
        for e in selected:
            data = json.loads(z.read(e))
            samples.append({'path':e.filename,'size':e.file_size,'data':data})
        report = dict(schema_version=1, source_bucket=BUCKET, source_key=ZIP_KEY,
            source_size=ZIP_SIZE, source_etag=ZIP_ETAG, total_entries=len(entries),
            file_counts=dict(counts), uncompressed_bytes_by_type=dict(sizes),
            top_level_counts=dict(top), first_paths=[e.filename for e in entries[:35]],
            last_paths=[e.filename for e in entries[-10:]], json_samples=samples,
            bytes_read_for_inspection=reader.bytes_fetched,
            import_state='inspection-only; no audio or daily manifests changed')
    s3.put_object(Bucket=BUCKET, Key=REPORT_KEY,
        Body=(json.dumps(report, indent=2)+'\n').encode(), ContentType='application/json')
    # Logs intentionally contain structure/counts only. Full source samples stay in R2.
    print(json.dumps({k:report[k] for k in ['source_size','total_entries','file_counts',
        'uncompressed_bytes_by_type','first_paths','last_paths','bytes_read_for_inspection']},indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',choices=['plan','day','finalize','verify-plan','verify-shard','finalize-shards'])
    parser.add_argument('--day')
    parser.add_argument('--shard',type=int)
    args=parser.parse_args()
    request = json.loads(pathlib.Path('data/collection-requests/utah-county-december-zip-import.json').read_text())
    if request.get('source_key')!=ZIP_KEY or request.get('month')!='2026-12':
        raise ValueError('Unexpected import request')
    s3=client()
    if request['mode']=='inspect':
        inspect_zip(s3)
    elif request['mode']=='import':
        if args.phase=='plan':prepare_import(s3)
        elif args.phase=='day' and args.day and re.fullmatch(r'[1-9]|[12][0-9]|3[01]',args.day):import_raw_day(s3,args.day)
        elif args.phase=='finalize':finalize_import(s3)
        elif args.phase=='verify-plan':prepare_verification(s3)
        elif args.phase=='verify-shard' and args.shard is not None:verify_shard(s3,args.shard)
        elif args.phase=='finalize-shards':finalize_shards(s3)
        else:raise ValueError('Import phase/day required')
    else:raise ValueError('Unexpected request mode')


if __name__ == '__main__':
    main()
