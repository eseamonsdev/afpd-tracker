#!/usr/bin/env python3
"""Read-only source scan; checkpoint all observed groups and watch-ID matches in R2."""
import json, os, subprocess, tempfile, time, uuid
from collections import Counter
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import utah_county_openmhz as archive

def collection_window(request):
    presets = {'full-day': (0, 24), 'first-half': (0, 12), 'second-half': (12, 24)}
    preset = request.get('window', 'full-day')
    if preset not in presets:
        raise ValueError('window must be full-day, first-half, or second-half')
    lower, upper = presets[preset]
    def hour(key, fallback):
        value = request.get(key, fallback)
        if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit() or len(str(value)) > 2:
            raise ValueError(f'{key} must be a whole hour')
        return int(value)
    start, end = hour('start_hour', lower), hour('end_hour', upper)
    if not lower <= start < end <= upper:
        raise ValueError('Hours must be increasing and within the selected window')
    day = date.fromisoformat(request['date'])
    if str(day) != request['date']:
        raise ValueError('Use an ISO calendar date')
    zone = ZoneInfo('America/Denver')
    def boundary(h):
        local = datetime.combine(day + timedelta(days=h // 24), day_time(h % 24), zone)
        utc = local.astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
            raise ValueError(f'Hour {h} does not exist on {day} in America/Denver')
        return utc.isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    return {'startHour': start, 'endHour': end, 'startUtc': boundary(start),
            'endUtc': boundary(end), 'fullDay': start == 0 and end == 24}

def load_request():
    request=json.loads(Path('data/collection-requests/utah-county-unfiltered-dec9.json').read_text())
    if os.environ.get('COLLECTION_DATE'):
        request['date'] = os.environ['COLLECTION_DATE']
        request['id'] = 'afpd-unfiltered-' + str(date.fromisoformat(request['date']))
    for field in ('window', 'start_hour', 'end_hour'):
        value = os.environ.get('COLLECTION_' + field.upper(), '')
        if value:
            request[field] = value
    collection_window(request)  # Reject invalid overrides before creating R2 objects.
    return request

def summarize(raw, request, summary=None):
    target = request.get('talkgroup')
    if target is not None and (type(target) is not int or not 1 <= target <= 65535):
        raise ValueError('Invalid target talkgroup')
    if raw.get('date') != request['date'] or raw.get('system') != 'dcfems' or raw.get('talkgroup') != target:
        raise ValueError('Unexpected collection identity')
    window = collection_window(request)
    if raw.get('collectionWindow', window if window['fullDay'] else None) != window:
        raise ValueError('Unexpected collection window')
    if summary and summary.get('collectionWindow', window if window['fullDay'] else None) != window:
        raise ValueError('Unexpected summary window')
    start = datetime.fromisoformat(window['startUtc'].replace('Z', '+00:00'))
    end = datetime.fromisoformat(window['endUtc'].replace('Z', '+00:00'))
    known=set(request['known_county_groups'])
    watch=set(request['watch_radio_ids'])
    counts=Counter()
    matches={}
    observed_ids={}
    seen=set()
    for call in raw['calls']:
        timestamp = datetime.fromisoformat(call['time'].replace('Z', '+00:00'))
        if timestamp.tzinfo is None or not start <= timestamp < end:
            raise ValueError('Call outside requested window')
        group=call['talkgroupNum']
        if target is not None and group != target:
            raise ValueError('Call outside requested talkgroup')
        if not isinstance(group,int) or not 1 <= group <= 65535 or call['_id'] in seen:
            raise ValueError('Invalid talkgroup or duplicate call')
        seen.add(call['_id'])
        counts[group]+=1
        ids={str(s.get('src')) for s in call.get('srcList',[])}
        observed_ids.setdefault(group,set()).update(i for i in ids if i.isdigit() and int(i)>1)
        matched=sorted(ids & watch)
        if matched:
            row=matches.setdefault(group,{'count':0,'radio_ids':set(),'examples':[]})
            row['count']+=1
            row['radio_ids'].update(matched)
            if len(row['examples'])<8:
                row['examples'].append({'id':call['_id'],'time':call['time'],'radio_ids':matched,'listen_url':'https://openmhz.com/system/dcfems?call-id='+call['_id']+'&time='+str(int(datetime.fromisoformat(call['time'].replace('Z','+00:00')).timestamp()*1000))})
    complete=bool(summary and summary.get('status')=='complete' and summary.get('olderBoundaryReached') and summary.get('newerBoundaryReached'))
    rows=[{'talkgroup':group,'calls':count,'outside_prior_inventory':group not in known,
           'radio_ids':sorted(observed_ids[group]),
           'watch_id_calls':matches.get(group,{}).get('count',0),
           'watch_radio_ids':sorted(matches.get(group,{}).get('radio_ids',[])),
           'examples':matches.get(group,{}).get('examples',[])}
          for group,count in sorted(counts.items())]
    return {'request':request,'updated_at':datetime.now(timezone.utc).isoformat(),'coverage':'complete' if complete else 'incomplete',
            'collection_window':window,'full_day_coverage':complete and window['fullDay'],
            'audio_downloaded':False,'total_calls':len(seen),'distinct_talkgroups':len(rows),
            'additional_talkgroups':sum(r['outside_prior_inventory'] for r in rows),
            'talkgroups':rows,'collection_summary':summary,
            'coverage_note':('Both source date boundaries reached.' if window['fullDay'] else 'Requested hour window complete; this is not a full-day scan.') if complete else 'Partial scan; counts are lower bounds and absence is not evidence of no activity.'}

BATCH_SIZE = 500
CHECKPOINT_SECONDS = 30
# Leave an hour within the seven-hour workflow for setup and final checkpoints.
MAX_COLLECTION_SECONDS = 6 * 60 * 60

class BatchUploader:
    """Write immutable numbered upsert batches; never upload unchanged calls."""
    def __init__(self, put_new, batch_size=BATCH_SIZE):
        if batch_size < 1:
            raise ValueError('batch_size must be positive')
        self.put_new = put_new
        self.batch_size = batch_size
        self.saved = {}
        self.manifest = []

    def upload(self, raw):
        current = {call['_id']: call for call in raw['calls']}
        if len(current) != len(raw['calls']) or not self.saved.keys() <= current.keys():
            raise ValueError('Snapshot has duplicates or lost previously captured calls')
        changed = [call for call in raw['calls'] if self.saved.get(call['_id']) != call]
        for start in range(0, len(changed), self.batch_size):
            batch = changed[start:start+self.batch_size]
            sequence = len(self.manifest)+1
            name = f'batches/batch-{sequence:06d}.json'
            payload = {key:raw[key] for key in ('date','system','talkgroup')}
            if 'collectionWindow' in raw:
                payload['collectionWindow'] = raw['collectionWindow']
            payload.update(timezone=raw.get('timezone','America/Denver'), sequence=sequence,
                           operation='upsert_by_call_id', count=len(batch), calls=batch)
            self.put_new(name,payload)
            self.saved.update({call['_id']:call for call in batch})
            self.manifest.append({'key':name,'count':len(batch)})
        return len(changed)

    def progress(self):
        return {'batch_count':len(self.manifest),'batch_size_limit':self.batch_size,
                'batch_manifest':list(self.manifest),'unique_uploaded_calls':len(self.saved),
                'checkpoint_seconds':CHECKPOINT_SECONDS}

def main(request=None):
    request=load_request() if request is None else request
    window=collection_window(request)
    target=request.get('talkgroup')
    if target is not None and (type(target) is not int or not 1 <= target <= 65535):
        raise ValueError('Invalid target talkgroup')
    s3=archive.client()
    base='investigations/'+request['id']
    if not window['fullDay']:
        base += f"/windows/{window['startHour']:02d}-{window['endHour']:02d}"
    run_id=os.environ.get('GITHUB_RUN_ID') or uuid.uuid4().hex
    attempt=os.environ.get('GITHUB_RUN_ATTEMPT','1')
    if not run_id.isalnum() or not attempt.isdigit():
        raise ValueError('Invalid run identity')
    root=f'{base}/runs/{run_id}-{attempt}'
    def put(name,value):
        _,etag=archive.read_json(s3,root+'/'+name)
        archive.write_json(s3,root+'/'+name,value,etag)
    def put_new(name,value):
        archive.write_json(s3,root+'/'+name,value,None)
    uploader=BatchUploader(put_new)
    report={'request':request,'coverage':'incomplete','state':'starting','audio_downloaded':False,
            'collection_window':window,'full_day_coverage':False,
            'total_calls':0,'distinct_talkgroups':0,'additional_talkgroups':0,'talkgroups':[],
            'run_prefix':root,**uploader.progress()}
    put_new('status.json',report)
    _,etag=archive.read_json(s3,base+'/latest-run.json')
    archive.write_json(s3,base+'/latest-run.json',{'run_prefix':root,'status_key':root+'/status.json'},etag)
    print('R2 run prefix: '+root,flush=True)
    with tempfile.TemporaryDirectory(prefix='utah-county-unfiltered-') as tmp:
        folder=Path(tmp,request['date'])
        if not window['fullDay']:
            folder=folder/f"hours-{window['startHour']:02d}-{window['endHour']:02d}"
        command=['node','scripts/openmhz-browser-test/collect-openmhz.cjs','--date='+request['date'],
                 *(['--all-talkgroups'] if target is None else ['--talkgroup='+str(target)]),
                 '--system=dcfems','--timezone=America/Denver','--output='+tmp,
                 '--max-requests=5000','--max-scrolls=5000','--progress-seconds=30']
        command += [f"--start-hour={window['startHour']}", f"--end-hour={window['endHour']}"]
        process=subprocess.Popen(command)
        begun=time.monotonic()
        final_raw=None
        def checkpoint(final=False):
            nonlocal report,final_raw
            try:
                raw=json.loads((folder/'calls.json').read_text())
                summary=json.loads((folder/'summary.json').read_text()) if final and (folder/'summary.json').exists() else None
            except (FileNotFoundError,json.JSONDecodeError):
                if final:
                    print('Final snapshot unavailable; earlier R2 batches retained.',flush=True)
                return
            if summary and (process.returncode or summary.get('count') != len(raw['calls'])):
                summary=dict(summary,status='incomplete')
            next_report=summarize(raw,request,summary)
            changed=uploader.upload(raw)
            if changed or final:
                report={**next_report,**uploader.progress(),'run_prefix':root,
                        'state':'finished' if final else 'collecting'}
                put('status.json',report)
                print('INVENTORY '+json.dumps({k:report[k] for k in ('coverage','total_calls','distinct_talkgroups','additional_talkgroups','batch_count')}),flush=True)
            if final:
                final_raw=raw
        try:
            while process.poll() is None:
                if time.monotonic()-begun>MAX_COLLECTION_SECONDS:
                    process.terminate()
                    try: process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    break
                checkpoint()
                try: process.wait(timeout=CHECKPOINT_SECONDS)
                except subprocess.TimeoutExpired: pass
            checkpoint(final=True)
        finally:
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        # A consolidated convenience snapshot is written once at exit; batches
        # remain the authoritative recoverable incremental record.
        if final_raw is not None:
            put('calls.json',final_raw)
        for name in ('summary.json','network-diagnostics.json'):
            if (folder/name).exists():
                put(name,json.loads((folder/name).read_text()))
        if final_raw is None:
            report={**report,'state':'finished','coverage':'incomplete'}
            put('status.json',report)
        print('FINAL INVENTORY '+json.dumps({k:report[k] for k in ('coverage','total_calls','distinct_talkgroups','additional_talkgroups','batch_count','run_prefix')}),flush=True)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
                out.write('Unfiltered '+request['date']+' inventory: '+json.dumps({k:report.get(k) for k in ('coverage','collection_window','full_day_coverage','total_calls','distinct_talkgroups','additional_talkgroups','batch_count','run_prefix')})+'\n\n')
                out.write('| Talkgroup | Calls | Outside original list | Watch-ID calls | IDs |\n|---|---|---|---|---|\n')
                for row in report.get('talkgroups',[]):
                    out.write('| '+str(row['talkgroup'])+' | '+str(row['calls'])+' | '+str(row['outside_prior_inventory'])+' | '+str(row['watch_id_calls'])+' | '+', '.join(row['watch_radio_ids'])+' |\n')
        if report.get('coverage') != 'complete' or process.returncode:
            raise SystemExit('Unfiltered scan incomplete; partial evidence checkpointed separately.')
        return report
if __name__=='__main__':
    main()
