"""Read-only source screening. Outputs candidate evidence, never final leads."""
import json,re,os,hashlib,sys
from collections import defaultdict,Counter
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
import utah_county_openmhz as a
ROOT='lead-screening/all-agencies-july-december-2026-'+os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
DATE=re.compile(r'^2026-(?:0[789]|1[012])-\d\d$')
TERMS={
'afpd_reference':r'\b(?:american fork|cedar hills|afpd|a\.?f\.? signal|5\s*[jg]\s*\d{1,2}|greg(?:ory)? hazard|chief (?:cameron )?paul|adamson|goodale|makai|halladay|ashlee)\b',
'complaint_legality':r'\b(?:complain(?:t|ts|ed|ing|ant)|accountab\w*|lawsuit|su(?:e|es|ing|ed)|litigat\w*|attorney|lawyer|civil rights|constitutional|rights violation|retaliat\w*|corrupt\w*|grievance|internal affairs|misconduct|disciplin\w*|report us|film(?:ing|ed)? us|record(?:ing|ed)? us|reporter|journalist|news crew|interview|KSL|body.?cam|dash.?cam)\b',
'stop_search_force':r'\b(?:find (?:a|the|some) reason|reason to stop|grounds to stop|reasonable suspicion|probable cause|PC|pretext|without (?:a )?warrant|consent|warrant|K.?9|canine|search|detain|arrest|citation quota|quota|hook (?:him|her|them) up|trespass\w*|(?:taser|taze|bean.?bag|use of force|pursu(?:it|e)|pit maneuver|ram (?:him|her|them)|shoot (?:him|her|them)))\b',
'care_disability':r'\b(?:wheel.?chair|autis\w*|disab\w*|handicap\w*|mental (?:health|illness|patient|subject)|suicid\w*|welfare check|homeless|panhandl\w*|seizure|group home|care facility|special needs|deaf|blind|ADA|service dog|puppy|dementia|overdose)\b',
'attitude':r'\b(?:idiot|moron|stupid|dumb|crazy|weirdo|loser|tweaker|tweaking|doper|lazy|worthless|clown|[a-z]*fuck[a-z]*|bitch|asshole|hate (?:him|her|them)|laugh at|make fun|not (?:my|our) problem|don.t care|don.t want to (?:deal|respond)|(?:not|never) going to (?:help|respond|deal)|bend over backwards|harass\w*)\b',
'department':r'\b(?:chief|lieutenant|sergeant|supervisor|administration|command staff|policy|procedure|training|trainee|rookie|FTO|academy|certifi\w*|instructor|promotion|retir\w*|staffing|overtime|short staffed|minimum staffing|shift supervisor|body camera|ride.?along|equipment|drone|records request|GRAMA|dispatch center|CAD (?:down|crash)|VPN|flock camera|evidence\.com|signal|group chat|radio channel|radio station|encrypt\w*|switch channels|private channel|radio (?:change|issue|problem))\b',
'public_event':r'\b(?:city council|mayor|city manager|public meeting|news (?:media|station)|protest\w*|demonstrat\w*|press conference|press release|public information|correction|wrong (?:person|car|vehicle|address)|different (?:car|vehicle|person)|mistak\w*|complain\w*|victim|witness)\b'
}
RX={k:re.compile(v,re.I) for k,v in TERMS.items()}
def listkeys(s3,prefix,delimiter=None):
    kw={'Bucket':a.BUCKET,'Prefix':prefix}
    if delimiter:kw['Delimiter']=delimiter
    for page in s3.get_paginator('list_objects_v2').paginate(**kw):
        for x in page.get('Contents',[]):yield x['Key']
        if delimiter:
            for x in page.get('CommonPrefixes',[]):yield x['Prefix']
def get(s3,key):return a.read_json(s3,key)[0]
def save(s3,key,d):
    old,_=a.read_json(s3,key)
    if old is not None:raise ValueError('Do not overwrite '+key)
    a.write_json(s3,key,d,None)
def pairs_from(d):
    if not isinstance(d,dict):return []
    return [(str(x.get('date')),int(x.get('talkgroup'))) for x in (d.get('jobs') or d.get('shards') or []) if isinstance(x,dict) and DATE.match(str(x.get('date'))) and str(x.get('talkgroup')).isdigit() and (not d.get('shards') or x.get('completed',0)>0)]
def text_fields(c):
    out={}
    for k in ('transcript','original_transcript','final_transcript','reconciled_transcript','manual_reconciled_transcript'):
        if isinstance(c.get(k),str) and c[k].strip():out[k]=c[k]
    for name in ('transcript_passes','passes','source_passes'):
        for k,v in (c.get(name) or {}).items() if isinstance(c.get(name),dict) else []:
            t=v.get('text') if isinstance(v,dict) else v
            if isinstance(t,str) and t.strip():out[name+'_'+k]=t
    return out
def rows(d):
    if not isinstance(d,dict):return []
    if isinstance(d.get('calls'),list):return d['calls']
    if isinstance(d.get('calls'),dict):return list(d['calls'].values())
    if d.get('call_id'):return [d]
    return []
def identity(c):
    epoch=c.get('epoch')
    sha=c.get('sha256') or (c.get('audio_storage') or {}).get('sha256') or (c.get('audio') or {}).get('sha256')
    cid=c.get('id') or c.get('call_id') or c.get('_id')
    if not cid or not isinstance(epoch,(int,float)):return None
    return (str(cid),int(epoch),str(sha or ''))
def discover(s3):
    pairs=set();sources=defaultdict(list);project=defaultdict(list);run_info=[];errors=[]
    idx=get(s3,'index.json') or {}
    for row in idx.get('days',[])+idx.get('windows',[]):
        if row.get('transcribed',0)>0 and DATE.match(str(row.get('date'))) and str(row.get('talkgroup')).isdigit():pairs.add((row['date'],int(row['talkgroup'])))
    for root in listkeys(s3,'transcription-runs/','/'):
        if not root.endswith('/'):continue
        try:
            plan=get(s3,root+'plan.json');status=get(s3,root+'status.json')
            ps=set(pairs_from(plan));ss=set(pairs_from(status))
            # Scan plan days even if status not finalized: checkpoint files can already exist.
            pairs.update(ps|ss);run_info.append({'root':root,'plan_pairs':len(ps),'completed_pairs':len(ss)})
        except Exception as e:errors.append({'source':root,'error':str(e)})
    for root in ('reconciliations/','reconciliation-reviews/','investigations/manual-law2-2026-12-19/'):
        for key in listkeys(s3,root):
            if not key.endswith('.json') or not re.search(r'(?:calls|^\d+-2026-\d\d-\d\d)\.json$',key.rsplit('/',1)[-1]):continue
            try:
                doc=get(s3,key)
                ds=doc.get('date');tg=doc.get('talkgroup')
                if DATE.match(str(ds)) and str(tg).isdigit():
                    pair=(ds,int(tg));pairs.add(pair);sources[pair].append(key)
                else:
                    match=re.search(r'/(\d+)-(2026-\d\d-\d\d)\.json$',key)
                    if match and DATE.match(match[2]):pair=(match[2],int(match[1]));pairs.add(pair);sources[pair].append(key)
                    elif 'tg6027-contextual' in key:
                        match=re.search(r'/(2026-\d\d-\d\d)/calls.json',key)
                        if match:pair=(match[1],6027);pairs.add(pair);sources[pair].append(key)
            except Exception as e:errors.append({'source':key,'error':str(e)})
    for path in Path('public/records/openmhz').glob('**/calls.json'):
        try:
            d=json.loads(path.read_text());cs=d.get('calls') or [];date=d.get('date') or re.search(r'2026-\d\d-\d\d',str(path)).group();tg=d.get('talkgroup') or (cs[0].get('talkgroup') if cs else None)
            if DATE.match(str(date)) and str(tg).isdigit() and any(text_fields(c) for c in cs):
                pair=(date,int(tg));pairs.add(pair);project[pair].append(str(path))
        except Exception as e:errors.append({'source':str(path),'error':str(e)})
    for path in Path('transcription-work').glob('**/*.json'):
        m=re.search(r'transcription-work/(\d+)/(2026-\d\d-\d\d)/',str(path))
        if m and DATE.match(m[2]):
            pair=(m[2],int(m[1]));pairs.add(pair);project[pair].append(str(path))
    return pairs,sources,project,run_info,errors
def scan(s3,pair,extra,project):
    date,tg=pair;base=f'dcfems/{tg}/{date}/';merged={};failures=[];n_sources=Counter();canonical_count=0
    def ingest(c,key,kind,clip=None):
        f=text_fields(c)
        if not f:return
        ident=identity(c)
        if not ident:
            failures.append({'key':key,'error':'Text without stable call ID/epoch'});return
        # Exact same ID, epoch and hash are collapsed, dissimilar source identities remain separate.
        cid,epoch,sha=ident
        row=merged.setdefault(ident,{'id':cid,'epoch':epoch,'sha256':sha or None,'radio_ids':set(),'texts':{},'sources':[],'clip_numbers':[]})
        row['radio_ids'].update(str(x) for x in c.get('radio_ids') or [])
        row['radio_ids'].update(str(x.get('src')) for x in c.get('srcList') or [] if isinstance(x,dict) and x.get('src') is not None)
        for field,t in f.items():
            if t not in row['texts'].setdefault(field,[]):row['texts'][field].append(t)
        row['sources'].append({'key':key,'kind':kind,'fields':list(f),'clip':clip})
        if clip is not None:row['clip_numbers'].append(clip)
        n_sources[kind]+=1
    def doc(key,kind):
        nonlocal canonical_count
        try:
            d=get(s3,key)
            if d is None:return
            for i,c in enumerate(rows(d),1):
                if not isinstance(c,dict):continue
                if kind=='canonical':canonical_count+=1
                ingest(c,key,kind,i if kind!='checkpoint' else None)
        except Exception as e:failures.append({'key':key,'error':str(e)})
    doc(base+'calls.json','canonical')
    for key in extra:doc(key,'reconciliation_snapshot')
    for key in listkeys(s3,base+'reconciled/'):
        if key.endswith('/calls.json'):doc(key,'reconciled')
    for path in project:
        try:
            d=json.loads(Path(path).read_text())
            for i,c in enumerate(rows(d),1):ingest(c,'github:'+path,'project',i)
        except Exception as e:failures.append({'key':path,'error':str(e)})
    # Read all checkpoint JSONs, including alternate settings and partially completed runs.
    checkpoints=[key for key in listkeys(s3,base+'transcription/') if key.endswith('.json')]
    for key in checkpoints:doc(key,'checkpoint')
    records=sorted(merged.values(),key=lambda x:(x['epoch'],x['id'],x['sha256'] or ''))
    hits=[];category_counts=Counter()
    for i,v in enumerate(records):
        v['radio_ids']=sorted(v['radio_ids']);v['clip_numbers']=sorted(set(v['clip_numbers']))
        matches=defaultdict(set)
        for field,alts in v['texts'].items():
            for t in alts:
                for cat,r in RX.items():
                    for m in r.finditer(t):matches[cat].add(m.group().lower())
        if matches:
            category_counts.update(matches.keys());hits.append({'index':i,'categories':sorted(matches),'matched_terms':{k:sorted(s) for k,s in matches.items()}})
    keep=set()
    for h in hits:
        i=h['index'];keep.update(range(max(0,i-2),min(len(records),i+3)))
    # Deterministic sample of non-hits for false-negative review.
    samples=[i for i,v in enumerate(records) if i not in keep and int(hashlib.sha256((v['id']+str(v['epoch'])).encode()).hexdigest()[:8],16)%100==0]
    keep.update(samples)
    audit={'date':date,'talkgroup':tg,'canonical_calls':canonical_count,'text_identities':len(records),'source_text_rows':dict(n_sources),'checkpoint_objects':len(checkpoints),'candidate_count':len(hits),'sample_count':len(samples),'categories':dict(category_counts),'errors':failures}
    if keep:
        obj={'schema_version':1,'date':date,'talkgroup':tg,'scope':'Unreviewed machine-retrieved evidence; not conclusions. Each hit includes all available alternate text and neighboring transcribed identities. Nearby clips are not automatically related. No paid API, audio listening, or automatic AFPD affiliation.','candidates':hits,'nonhit_samples':samples,'records':{str(i):records[i] for i in sorted(keep)},'audit':audit}
        save(s3,f'{ROOT}/candidates/{tg}/{date}.json',obj)
    return audit
def main():
    s3=a.client()
    pairs,extra,project,runs,errs=discover(s3)
    save(s3,ROOT+'/scope.json',{'created_at':datetime.now(timezone.utc).isoformat(),'pairs':[{'date':d,'talkgroup':g} for d,g in sorted(pairs)],'run_sources':runs,'discovery_errors':errs,'limitation':'Indexed transcribed days, all discovered transcription-run plan/status days, project calls.json and explicit reconciliation snapshots. Not a raw metadata scan of every day with no known text.'})
    print('Discovered',len(pairs),'date/talkgroup pairs',flush=True)
    results=[]
    with ThreadPoolExecutor(max_workers=24) as pool:
        tasks={pool.submit(scan,s3,p,extra[p],project[p]):p for p in sorted(pairs)}
        for f in as_completed(tasks):
            p=tasks[f]
            try: v=f.result()
            except Exception as e:v={'date':p[0],'talkgroup':p[1],'errors':[{'error':str(e)}],'fatal':True}
            results.append(v)
            if len(results)%50==0:
                print('Screened',len(results),'/',len(pairs),flush=True)
                save(s3,ROOT+f'/progress/{len(results):05d}.json',{'screened':len(results),'total':len(pairs),'candidate_count':sum(x.get('candidate_count',0) for x in results),'text_identities':sum(x.get('text_identities',0) for x in results),'error_days':sum(bool(x.get('errors')) for x in results)})
    report={'scope_pairs':len(pairs),'screened_pairs':len(results),'text_identities':sum(x.get('text_identities',0) for x in results),'candidate_count':sum(x.get('candidate_count',0) for x in results),'nonhit_samples':sum(x.get('sample_count',0) for x in results),'error_days':sum(bool(x.get('errors')) for x in results),'discovery_errors':errs,'rows':sorted(results,key=lambda x:(x['date'],x['talkgroup'])),'manual_review_complete':False}
    save(s3,ROOT+'/screening-summary.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='rows'}),flush=True)
if __name__=='__main__':main()
