"""Freeze a December Law 2 continuation queue from verified private audio."""
import json, os
from datetime import datetime, timezone
import utah_county_openmhz as archive
import utah_county_transcribe as tr

RUN='december-2026-law2-5922-dec23-30-three-pass'
ROOT='transcription-runs/'+RUN
DAYS=[f'2026-12-{d:02d}' for d in range(23,31)]
def main():
    s=archive.client()
    cfg,sig=tr.config()
    plan,_=archive.read_json(s,ROOT+'/plan.json')
    if plan is None:
        days=[]; coverage=[]
        for day in DAYS:
            prefix='dcfems/5922/'+day
            data,etag=archive.read_json(s,prefix+'/calls.json')
            if not data or (data['system'],data['date'],int(data['talkgroup']))!=('dcfems',day,5922):
                raise ValueError('Missing or invalid day: '+day)
            calls=[]; seen=set()
            for raw in data['calls']:
                st=raw.get('audio_storage') or {}
                if not (raw.get('audio_downloaded') and st.get('verified') is True and st.get('bucket')==archive.BUCKET and raw.get('size_bytes',0)>0):
                    continue
                c=tr.normalize_call(raw,day,5922)
                if c['id'] in seen:raise ValueError('Duplicate ID: '+c['id'])
                seen.add(c['id']); calls.append(c)
            calls.sort(key=lambda c:(c['epoch'],c['id']))
            if not calls:raise ValueError('No verified audio: '+day)
            row={'system':'dcfems','date':day,'talkgroup':5922,'coverage':'verified-saved-audio-only','count':len(calls),'sources':[prefix+'/calls.json'],'calls':calls}
            days.append(row)
            existing=set()
            for page in s.get_paginator('list_objects_v2').paginate(Bucket=archive.BUCKET,Prefix=prefix+'/transcription/'+sig+'/'):
                existing.update(item['Key'] for item in page.get('Contents',[]))
            cached=0
            for c in calls:
                key=tr.result_key(row,c,sig)
                if key not in existing:continue
                record,_=archive.read_json(s,key)
                tr.validate_result(record,c,sig)
                if record and set(record.get('passes',{}))==tr.KINDS:
                    if record['audio']['sha256']!=c['sha256']:raise ValueError('Cached audio digest mismatch')
                    cached+=1
            coverage.append({'day':day,'source_etag':etag,'metadata_calls':len(data['calls']),'verified_audio':len(calls),'already_complete':cached,'remaining':len(calls)-cached,'unavailable_or_unverified':len(data['calls'])-len(calls)})
            print(json.dumps(coverage[-1]),flush=True)
        jobs=tr.split_jobs(days,size=100)
        for row in days:tr.save(s,f"{ROOT}/inputs/5922/{row['date']}.json",row)
        tr.save(s,ROOT+'/coverage.json',coverage)
        plan={'schema_version':1,'bucket':archive.BUCKET,'settings':cfg,'settings_sha256':sig,'jobs':jobs,'days':len(days),'total_calls':sum(d['count'] for d in days),'already_complete':sum(r['already_complete'] for r in coverage),'remaining':sum(r['remaining'] for r in coverage),'created_at':datetime.now(timezone.utc).isoformat(),'scope':'December 23–30 2026 Law 2, verified private R2 audio only; existing matching checkpoints reused; no reconciliation'}
        tr.save(s,ROOT+'/plan.json',plan)
    if plan['settings_sha256']!=sig:raise ValueError('Settings mismatch')
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
        out.write('matrix='+json.dumps({'include':plan['jobs']},separators=(',',':'))+'\n')
        out.write('has_work='+str(bool(plan['jobs'])).lower()+'\n')
    print(json.dumps({k:plan[k] for k in ('days','total_calls','already_complete','remaining') if k in plan}),flush=True)
if __name__=='__main__':main()
