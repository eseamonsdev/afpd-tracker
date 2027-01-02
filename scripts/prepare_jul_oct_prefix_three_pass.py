"""Frozen July–October prefix-ASR preparation; no reconciliation."""
import os,json,re,heapq
from pathlib import Path
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import utah_county_openmhz as a
import utah_county_transcribe as tr
RUN='jul-oct-2026-1459-plus-17-1458-three-pass'
ROOT='transcription-runs/'+RUN
COVER='contextual-reconciliation/radio-prefix-inventory/53198395231-1/'
CAND=set('14580151 14580152 14580153 14580154 14580155 14580020 14580023 14580041 14580046 14580068 14580107 14580157 14580158 14580159 14580021 14580031 14580045'.split())
KINDS={'original','filtered','context'}
def ids(c):
    return {str(v) for v in (c.get('radio_ids') or [])+[x.get('src') for x in (c.get('srcList') or []) if isinstance(x,dict)]}
def match_id(v): return v.startswith('1459') or v in CAND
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
def read(s3,key):
    x,_=a.read_json(s3,key)
    if x is None: raise ValueError('Missing source: '+key)
    return x
def matrix(plan):
    jobs=plan['jobs']
    lanes=[(0,i,[]) for i in range(min(80,len(jobs)))]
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
    # Prior Law 2 exact-audio audit and final gap selection covered the same dates.
    law_base='transcription-runs/law2-2026-july-december-final-audio-checksum-gaps-three-pass/'
    law_status=read(s3,law_base+'status.json')
    law_selection=read(s3,law_base+'selection.json')
    law_audit=read(s3,'contextual-reconciliation/law2-missing-pass-audit/53209755898-1/summary.json')
    assert law_status['three_pass_clips']==law_status['total_calls']==len(law_selection['selected'])==37
    assert not law_status['consolidation_pending']
    assert sum(m.get('missing',0) for m in law_audit['months'].values())==len(law_selection['selected'])+len(law_selection['skipped'])
    # Capture project finals or full passes by matching audio hash, group and epoch.
    project=set()
    for path in Path('public/records/openmhz').glob('**/calls.json'):
        if not re.search(r'2026-(07|08|09|10)-\d\d',str(path)):continue
        doc=json.loads(path.read_text())
        for c in doc.get('calls',[]):
            h=sha(c);tg=c.get('talkgroup',doc.get('talkgroup'));e=c.get('epoch')
            if h and tg is not None and isinstance(e,(int,float)) and (final(c) or complete(c.get('transcript_passes'))):
                project.add((h,int(tg),int(e)))
    print('Project final/full-pass audio identities',len(project),flush=True)
    coverage=[]
    for m in ('07','08','09','10'):
        coverage.extend(read(s3,COVER+'coverage-2026-'+m+'.json'))
    manifests=[x for x in coverage if any(match_id(v) for v in x['ids'])]
    def scan(row):
        d=row['date'];tg=int(row['talkgroup']);key=row['key']
        doc=read(s3,key)
        if (doc['system'],doc['date'],int(doc['talkgroup']))!=('dcfems',d,tg):raise ValueError('Manifest identity mismatch')
        count=Counter();selected=[];seen=set()
        for raw in doc['calls']:
            if not any(match_id(v) for v in ids(raw)):continue
            count['matched']+=1
            h=sha(raw);st=raw.get('audio_storage') or {}
            if not (raw.get('audio_downloaded') and h and st.get('verified') is True and st.get('bucket')==a.BUCKET and isinstance(raw.get('size_bytes'),int) and raw['size_bytes']>0):
                count['unavailable_or_unverified']+=1;continue
            c=tr.normalize_call(raw,d,tg)
            if c['id'] in seen:raise ValueError('Duplicate source call ID')
            seen.add(c['id'])
            if final(raw) or complete(raw.get('transcript_passes')):
                count['canonical_final_or_full_passes']+=1;continue
            if any((h,tg,c['epoch']+offset) in project for offset in range(-2,3)):
                count['project_exact_audio_final_or_full_passes']+=1;continue
            if tg==5922:
                count['law2_verified_prior_audit']+=1;continue
            selected.append(c)
        # Existing exact, verified checkpoint data may be complete even before consolidation.
        if selected:
            prefix=f'dcfems/{tg}/{d}/transcription/{sig}/'
            present=set()
            for page in s3.get_paginator('list_objects_v2').paginate(Bucket=a.BUCKET,Prefix=prefix):
                present.update(x['Key'] for x in page.get('Contents',[]))
            remaining=[]
            for c in selected:
                k=tr.result_key({'date':d,'talkgroup':tg},c,sig)
                if k in present:
                    record=read(s3,k);tr.validate_result(record,c,sig)
                    if record.get('audio',{}).get('sha256')!=c.get('sha256'):
                        raise ValueError('Checkpoint audio identity changed: '+c['id'])
                    if complete(record.get('passes')):
                        count['checkpoint_complete']+=1;continue
                remaining.append(c)
            selected=remaining
        selected.sort(key=lambda c:(c['epoch'],c['id']))
        count['selected']=len(selected)
        if selected:
            save(s3,f'{ROOT}/inputs/{tg}/{d}.json',{'system':'dcfems','date':d,'talkgroup':tg,'coverage':'exact-rid-match-saved-audio-only','count':len(selected),'sources':[key],'calls':selected})
        return {'date':d,'talkgroup':tg,**dict(count)}
    rows=[]
    with ThreadPoolExecutor(max_workers=20) as pool:
        for result in pool.map(scan,manifests):
            rows.append(result)
            if len(rows)%100==0:print('Scanned',len(rows),'/',len(manifests),flush=True)
    counts=Counter();jobs=[]
    for row in sorted(rows,key=lambda r:(r['date'],r['talkgroup'])):
        counts.update({k:v for k,v in row.items() if k not in ('date','talkgroup')})
        n=row.get('selected',0)
        for start in range(0,n,200):
            jobs.append({'part':len(jobs),'date':row['date'],'talkgroup':row['talkgroup'],'start':start,'end':min(start+200,n)})
    if not 107000<=counts['matched']<=111000:raise ValueError('Unexpected match count; review metadata scope')
    if counts['matched']!=sum(v for k,v in counts.items() if k!='matched'):raise ValueError('Incomplete coverage accounting')
    summary={'scope':'2026-07-01 through 2026-10-31; direct 1459 or listed 17 1458 IDs; saved private R2 audio only; Law 2 completed earlier exact-audio audit; no reconciliation','counts':dict(counts),'rows':rows,'candidate_1458_ids':sorted(CAND),'source_inventory':COVER,'law2_audit':law_base+'status.json','reconciled':False}
    save(s3,ROOT+'/selection-summary.json',summary)
    plan={'schema_version':1,'bucket':a.BUCKET,'settings':cfg,'settings_sha256':sig,'jobs':jobs,'days':sum(r.get('selected',0)>0 for r in rows),'total_calls':counts['selected'],'created_at':datetime.now(timezone.utc).isoformat(),'scope':summary['scope']}
    save(s3,ROOT+'/plan.json',plan)
    print(json.dumps(counts),flush=True);matrix(plan)
if __name__=='__main__':main()
