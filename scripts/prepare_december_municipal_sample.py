"""Private December municipal talkgroup sample: verified saved audio, three passes only."""
import os,json,re,heapq
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
import utah_county_openmhz as a
import utah_county_transcribe as tr

RUN='december-2026-municipal-car-to-car-sample'
ROOT='transcription-runs/'+RUN
SAMPLES={6010:'09',6015:'04',6018:'18',6021:'12',6023:'09',6024:'09',6027:'10',6030:'08',6213:'12'}
KINDS={'original','filtered','context'}

def complete(p):
    return isinstance(p,dict) and KINDS<=set(p) and all(isinstance(p[k],str) or (isinstance(p[k],dict) and isinstance(p[k].get('text'),str)) for k in KINDS)
def final(c):
    return any(isinstance(c.get(k),str) and c[k].strip() for k in ('transcript','final_transcript','reconciled_transcript'))
def sha(c):
    h=c.get('sha256') or (c.get('audio_storage') or {}).get('sha256')
    return h if isinstance(h,str) and re.fullmatch('[0-9a-f]{64}',h) else None
def save(s3,key,obj):
    old,etag=a.read_json(s3,key)
    if old is not None:
        if old!=obj: raise ValueError('Immutable selection differs: '+key)
    else: a.write_json(s3,key,obj,None)
def matrix(plan):
    jobs=plan['jobs']
    lanes=[(0,i,[]) for i in range(min(20,len(jobs)))]
    heapq.heapify(lanes)
    for j in sorted(jobs,key=lambda j:(-(j['end']-j['start']),j['part'])):
        w,i,parts=heapq.heappop(lanes)
        heapq.heappush(lanes,(w+j['end']-j['start'],i,parts+[j['part']]))
    out={'include':[{'lane':i,'parts':' '.join(map(str,sorted(parts))),'calls':w} for w,i,parts in sorted(lanes,key=lambda x:x[1])]}
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        f.write('matrix='+json.dumps(out,separators=(',',':'))+'\n')
        f.write('has_work='+str(bool(jobs)).lower()+'\n')
    print(json.dumps({'new_or_incomplete':plan['total_calls'],'jobs':len(jobs),'lanes':len(lanes)}),flush=True)
def main():
    s3=a.client()
    existing,_=a.read_json(s3,ROOT+'/plan.json')
    if existing: matrix(existing);return
    cfg,sig=tr.config()
    pairs={(f'2026-12-{day}',tg) for tg,day in SAMPLES.items()}|{(f'2026-12-{day:02}',6012) for day in range(1,32)}
    project=set()
    for path in Path('public/records/openmhz').glob('**/calls.json'):
        if not re.search(r'2026-12-\d\d',str(path)):continue
        doc=json.loads(path.read_text())
        for c in doc.get('calls',[]):
            h=sha(c);tg=c.get('talkgroup',doc.get('talkgroup'));e=c.get('epoch')
            if h and tg is not None and isinstance(e,(int,float)) and (final(c) or complete(c.get('transcript_passes'))):
                project.add((h,int(tg),int(e)))
    rows=[];jobs=[];counts=Counter();inputs={}
    for d,tg in sorted(pairs):
        key=f'dcfems/{tg}/{d}/calls.json'
        doc,_=a.read_json(s3,key)
        if doc is None:
            if tg!=6012:raise ValueError('Missing selected manifest: '+key)
            continue
        if (doc['system'],doc['date'],int(doc['talkgroup']))!=('dcfems',d,tg):raise ValueError('Manifest identity mismatch')
        count=Counter();by_hash=defaultdict(list)
        for raw in doc['calls']:
            count['metadata']+=1
            h=sha(raw);st=raw.get('audio_storage') or {}
            if not (raw.get('audio_downloaded') and h and st.get('verified') is True and st.get('bucket')==a.BUCKET and st.get('sha256')==h and isinstance(raw.get('size_bytes'),int) and raw['size_bytes']>0):
                count['unavailable_or_unverified']+=1;continue
            by_hash[h].append(raw)
        selected=[]
        count['unique_verified']=len(by_hash)
        count['duplicate_audio_metadata']=sum(len(x)-1 for x in by_hash.values())
        prefix=f'dcfems/{tg}/{d}/transcription/{sig}/'
        present=set()
        if by_hash:
            for page in s3.get_paginator('list_objects_v2').paginate(Bucket=a.BUCKET,Prefix=prefix):
                present.update(x['Key'] for x in page.get('Contents',[]))
        for h,aliases in by_hash.items():
            if any(final(c) or complete(c.get('transcript_passes')) for c in aliases):
                count['canonical_final_or_full_passes']+=1;continue
            calls=[tr.normalize_call(raw,d,tg) for raw in aliases]
            if any((h,tg,c['epoch']+offset) in project for c in calls for offset in range(-2,3)):
                count['project_exact_audio_final_or_full_passes']+=1;continue
            partial=[];finished=False
            for c in calls:
                k=tr.result_key({'date':d,'talkgroup':tg},c,sig)
                if k not in present:continue
                record,_=a.read_json(s3,k);tr.validate_result(record,c,sig)
                if not record or record.get('audio',{}).get('sha256')!=h:raise ValueError('Checkpoint audio identity changed: '+c['id'])
                if complete(record.get('passes')):
                    finished=True;break
                partial.append((len(record.get('passes',{})),c))
            if finished:
                count['checkpoint_complete']+=1;continue
            # Prefer resumable checkpoints, otherwise the verified direct archive variant.
            c=max(partial,key=lambda x:x[0])[1] if partial else max(calls,key=lambda c:str(c.get('media_url','')).startswith('r2://'))
            selected.append(c)
        selected.sort(key=lambda c:(c['epoch'],c['id']))
        count['selected']=len(selected)
        if count['unique_verified']!=sum(count[k] for k in ('canonical_final_or_full_passes','project_exact_audio_final_or_full_passes','checkpoint_complete','selected')):
            raise ValueError('Incomplete coverage accounting')
        if selected:
            inputs[(d,tg)]={'system':'dcfems','date':d,'talkgroup':tg,'coverage':'selected-daily-verified-unique-audio-only','count':len(selected),'sources':[key],'calls':selected}
            for start in range(0,len(selected),15):
                jobs.append({'part':len(jobs),'date':d,'talkgroup':tg,'start':start,'end':min(start+15,len(selected))})
        counts.update(count);row={'date':d,'talkgroup':tg,**dict(count)};rows.append(row);print(json.dumps(row),flush=True)
    if not 750<=counts['unique_verified']<=900:raise ValueError('Unexpected sample size; review before paid work')
    if counts['selected']>450:raise ValueError('New transcription count exceeds expected cost scope; review before work')
    for (d,tg),data in inputs.items():save(s3,f'{ROOT}/inputs/{tg}/{d}.json',data)
    summary={'scope':'December 2026 municipal samples and every archived December day of 6012; verified saved audio only; exact-hash duplicate reuse; no reconciliation','counts':dict(counts),'rows':rows,'reconciled':False}
    save(s3,ROOT+'/selection-summary.json',summary)
    plan={'schema_version':1,'bucket':a.BUCKET,'settings':cfg,'settings_sha256':sig,'jobs':jobs,'days':len(inputs),'total_calls':counts['selected'],'created_at':datetime.now(timezone.utc).isoformat(),'scope':summary['scope']}
    save(s3,ROOT+'/plan.json',plan)
    print(json.dumps(counts),flush=True);matrix(plan)
if __name__=='__main__':main()
