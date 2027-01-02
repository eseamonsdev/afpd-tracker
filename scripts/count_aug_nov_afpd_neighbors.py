"""Count August-November same-day same-talkgroup +/-2 verified audio neighbors, without ASR."""
import hashlib,json,re,sys,calendar
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import utah_county_openmhz as a
import utah_county_transcribe as tr

MONTH=sys.argv[1] if len(sys.argv)==2 else ''
if MONTH not in ('08','09','10','11'):raise ValueError('Specify month 08, 09, 10, or 11')
MONTH_NAME=calendar.month_name[int(MONTH)]
LAST=calendar.monthrange(2026,int(MONTH))[1]
ROOT=f'transcription-runs/{MONTH_NAME.lower()}-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936'
COVER=f'contextual-reconciliation/radio-prefix-inventory/53198395231-1/coverage-2026-{MONTH}.json'
CAND=set('14580151 14580152 14580153 14580154 14580155 14580020 14580023 14580041 14580046 14580068 14580107 14580157 14580158 14580159 14580021 14580031 14580045'.split())
KINDS={'original','filtered','context'}
EXCLUDE={5922,5936}

def ids(c):
    return {str(v) for v in (c.get('radio_ids') or [])+[x.get('src') for x in (c.get('srcList') or []) if isinstance(x,dict)]}
def match(v):return str(v).startswith('1459') or str(v) in CAND
def complete(p):
    return isinstance(p,dict) and KINDS<=set(p) and all(isinstance(p[k],str) or isinstance(p[k],dict) and isinstance(p[k].get('text'),str) for k in KINDS)
def final(c):return any(isinstance(c.get(k),str) and c[k].strip() for k in ('transcript','final_transcript','reconciled_transcript'))
def sha(c):
    h=c.get('sha256') or (c.get('audio_storage') or {}).get('sha256')
    return h if isinstance(h,str) and re.fullmatch('[0-9a-f]{64}',h) else None
def verified(c):
    h=sha(c);st=c.get('audio_storage') or {}
    return bool(c.get('audio_downloaded') and h and st.get('verified') is True and st.get('bucket')==a.BUCKET and st.get('sha256')==h and isinstance(c.get('size_bytes'),int) and c['size_bytes']>0)
def read(s3,key):
    x,_=a.read_json(s3,key)
    if x is None:raise ValueError('Missing '+key)
    return x
def save(s3,key,data):
    old,etag=a.read_json(s3,key)
    if old is not None and old!=data:raise ValueError('Existing frozen selection differs: '+key)
    if old is None:a.write_json(s3,key,data,None)

def main():
    s3=a.client()
    _,sig=tr.config()
    project=set()
    for path in Path('public/records/openmhz').glob('**/calls.json'):
        if not re.search(rf'2026-{MONTH}-\d\d',str(path)):continue
        doc=json.loads(path.read_text())
        for c in doc.get('calls',[]):
            h=sha(c);tg=c.get('talkgroup',doc.get('talkgroup'));e=c.get('epoch')
            if h and tg is not None and isinstance(e,(int,float)) and (final(c) or complete(c.get('transcript_passes'))):
                project.add((h,int(tg),int(e)))
    print('Existing project audio identities',len(project),flush=True)
    coverage=read(s3,COVER)
    manifests=[x for x in coverage if int(x['talkgroup']) not in EXCLUDE and any(match(v) for v in x['ids'])]
    def scan(row):
        d=row['date'];tg=int(row['talkgroup']);key=row['key']
        doc=read(s3,key)
        if (doc['system'],doc['date'],int(doc['talkgroup']))!=('dcfems',d,tg):raise ValueError('Manifest identity mismatch')
        counts=Counter();groups=defaultdict(list)
        # Use playable, verified audio in chronological order. Identical receiver copies
        # of the same audio are one recording, not extra positions in the context window.
        for c in doc['calls']:
            if not verified(c):
                if any(match(v) for v in ids(c)):counts['unavailable_matching_metadata']+=1
                continue
            groups[sha(c)].append(c)
        seq=sorted(groups.items(),key=lambda p:(min(int(c['epoch']) for c in p[1]),p[0]))
        anchors={i for i,(_,aliases) in enumerate(seq) if any(match(v) for c in aliases for v in ids(c))}
        indices={j for i in anchors for j in range(max(0,i-2),min(len(seq),i+3))}
        counts['unique_matching_audio']=len(anchors)
        counts['unique_context_only_audio']=len(indices-anchors)
        counts['unique_window_audio']=len(indices)
        pending=[]
        prefix=f'dcfems/{tg}/{d}/transcription/{sig}/'
        present=None
        for i in sorted(indices):
            h,aliases=seq[i]
            kind='matching' if i in anchors else 'context'
            if any(final(c) or complete(c.get('transcript_passes')) for c in aliases):
                counts['existing_canonical']+=1;continue
            calls=[tr.normalize_call(c,d,tg) for c in aliases]
            if any((h,tg,c['epoch']+offset) in project for c in calls for offset in range(-2,3)):
                counts['existing_project']+=1;continue
            if present is None:
                present=set()
                for page in s3.get_paginator('list_objects_v2').paginate(Bucket=a.BUCKET,Prefix=prefix):
                    present.update(x['Key'] for x in page.get('Contents',[]))
            partial=[];finished=False
            for c in calls:
                k=tr.result_key({'date':d,'talkgroup':tg},c,sig)
                if k not in present:continue
                record=read(s3,k);tr.validate_result(record,c,sig)
                if record.get('audio',{}).get('sha256')!=h:raise ValueError('Checkpoint identity mismatch')
                if complete(record.get('passes')):
                    finished=True;break
                partial.append((len(record.get('passes',{})),c))
            if finished:
                counts['existing_checkpoints']+=1;continue
            c=max(partial,key=lambda p:p[0])[1] if partial else max(calls,key=lambda c:str(c.get('media_url','')).startswith('r2://'))
            pending.append([c['id'],c['epoch'],c['displayed_seconds']])
            counts['pending_'+kind]+=1
            counts['pending_seconds']+=float(c['displayed_seconds'])
        counts['pending']=len(pending)
        if counts['unique_window_audio']!=counts['existing_canonical']+counts['existing_project']+counts['existing_checkpoints']+counts['pending']:raise ValueError('Incomplete audit')
        return {'date':d,'talkgroup':tg,'key':key,'counts':dict(counts),'pending':pending}
    rows=[]
    with ThreadPoolExecutor(max_workers=12) as pool:
        for r in pool.map(scan,manifests):
            rows.append(r)
            if len(rows)%25==0:print('Scanned',len(rows),'/',len(manifests),flush=True)
    totals=Counter()
    jobs=[]
    source_keys=[]
    by_group=defaultdict(Counter)
    for r in sorted(rows,key=lambda r:(r['date'],r['talkgroup'])):
        totals.update(r['counts']);by_group[r['talkgroup']].update(r['counts'])
        if r['pending']:
            jobs.append({'date':r['date'],'talkgroup':r['talkgroup'],'calls':r['pending']})
            source_keys.append(r['key'])
    identity=sorted((cid,j['talkgroup'],epoch) for j in jobs for cid,epoch,_ in j['calls'])
    if len({cid for cid,_,_ in identity})!=len(identity):raise ValueError('Duplicate selected call ID')
    digest=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
    selection={'context_before':0,'context_after':0,'neighbor_before':2,'neighbor_after':2,'scope':f'{MONTH_NAME} 1-{LAST} 2026 same-talkgroup same-day verified audio neighbors, 1459 prefix plus 17 selected 1458 IDs; exclude TG 5936 and already covered Law 2; no existing complete passes/finals','metadata_source_keys':source_keys,'jobs':jobs}
    summary={'scope':selection['scope'],'manifests_scanned':len(rows),'counts':dict(totals),'selected_day_groups':len(jobs),'selection_sha256':digest,'by_talkgroup':{str(k):dict(v) for k,v in sorted(by_group.items())},'rows':[dict(date=r['date'],talkgroup=r['talkgroup'],**r['counts']) for r in rows],'transcription_started':False}
    save(s3,ROOT+'/selection.json',selection)
    save(s3,ROOT+'/count-summary.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('rows','by_talkgroup')}),flush=True)
    print('No ASR or reconciliation performed.',flush=True)
if __name__=='__main__':main()
