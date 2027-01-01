"""Private read-only evidence-lead search of all stored Law 2 text; no model calls."""
import collections, concurrent.futures, json, os, pathlib, re
import utah_county_openmhz as ar
import audit_law2_missing_passes as au
ROOT=pathlib.Path('project')
OUT='contextual-reconciliation/law2-accountability-leads-july-december-2026/'+os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
PAT={
 'hazard_name':r'\b(?:greg(?:ory|g)?|hazzard|hazerd|hazart|hasard|hassard|hazard)\b',
 'legal_accountability':r'\b(?:lawsuit|law suit|suing|sued|sue the|civil rights|constitutional(?:ity)?|unconstitutional|notice of claim|city attorney|attorney general|internal affairs|professional standards|police complaint|complaint against|complaint (?:on|about) (?:an? |the )?(?:officer|police|deputy)|record[s]? request|GRAMA|probable cause|consent to search|qualified immunity|lawyer|attorney)\b',
 'camera':r'\b(?:body[ -]?cam(?:era)?|dash[ -]?cam|no camera|turn(?:ed)? off (?:the |my |your )?camera)\b',
 'channel':r'\b(?:car.to.car|switch(?:ed|ing)?(?: to)? (?:the |a |another |our )?channel|change(?:d|ing)? (?:the |a |our )?channel|new channel|other channel|signal notifications?|signal app|encrypt(?:ed|ion)?|go (?:to|on) (?:tac|talkgroup|channel)|switch(?:ed|ing)? (?:to )?(?:tac|talkgroup|car.to.car)|text me)\b',
 'known_event':r'\b(?:our girlfriend|miss ashlee|sparkles|driving like an angel|guy (?:who|that) (?:is|\x27s) suing|wheelchair|hallad(?:ay|y)|hazard.{0,25}lawsuit)\b',
 'supervisor':r'\b(?:request(?:ing|ed)?|want(?:s|ed)?|ask(?:ing|ed)?|speak|talk|call)\b.{0,40}\b(?:supervisor|sergeant|lieutenant|chief)\b',
 'conduct':r'\b(?:use of force|excessive force|tase[dr]?|pepper spray|chokehold|refus(?:e|ed|ing) (?:to )?(?:help|assist|identify|give (?:his|her|my) name)|no warrant|without (?:a )?warrant|no probable cause|turn (?:it|that) off|retaliat(?:e|ion)|harass(?:ment|ing))\b',
}
PAT={k:re.compile(p,re.I) for k,p in PAT.items()}
FOCUS=re.compile(r'\b(?:follow[ -]?up|fire assist|fire alarm|smoke|burning|trespass(?:ing)?|property damage|civil standby|civil matter|civil dispute)\b',re.I)
AFPD=re.compile(r'\b5[ -]?[JG][ -]?\d+\b',re.I)

def texts(c):
    out={}
    for k in ('transcript','original_transcript','final_transcript'):
        if isinstance(c.get(k),str) and c[k].strip():out[k]=c[k]
    for field in ('passes','transcript_passes','source_passes'):
        for k,v in (c.get(field) or {}).items():
            v=v.get('text') if isinstance(v,dict) else v
            if isinstance(v,str) and v.strip():out[field+'.'+k]=v
    return out

def scan_day(s,day,meta):
    seen=set();hits=[];counts=collections.Counter()
    project_file=ROOT/'public'/'records'/'openmhz'/f'openmhz-afpd-law-2-{day}'/'calls.json'
    project=json.loads(project_file.read_text())['calls'] if project_file.exists() else []
    counts['project_calls']=len(project)
    by_filename={c.get('original_filename'):(i,c) for i,c in enumerate(project)}
    have=set()
    def scan(c,source,base=None,clip=None):
        base=base or c
        raw=texts(c)
        if not raw:return
        sha=(base.get('sha256') or (base.get('audio') or {}).get('sha256') or (c.get('audio') or {}).get('sha256'))
        if sha:have.add(sha)
        ids=base.get('radio_ids') or c.get('radio_ids') or []
        epoch=base.get('epoch') or c.get('epoch')
        timestamp=base.get('timestamp_mountain') or c.get('timestamp_mountain')
        key=(sha or str(base.get('id')),tuple(sorted(set(raw.values()))))
        if key in seen:return
        seen.add(key);counts['unique_text_sets']+=1
        matched={}
        for field,t in raw.items():
            flags=[k for k,p in PAT.items() if p.search(t)]
            if '2026-11-10'<=day<='2026-11-18' and FOCUS.search(t) and (AFPD.search(t) or any(str(x).startswith('1459') for x in ids)):flags.append('november_focus')
            if flags:matched[field]=flags
        if not matched:return
        flags=sorted({k for v in matched.values() for k in v})
        counts['match_records']+=1
        context=[]
        if clip and source.startswith('project'):
            for x in range(max(0,clip-3),min(len(project),clip+2)):
                a=project[x];context.append({'clip':x+1,'id':a.get('id'),'time':a.get('timestamp_mountain'),'text':a.get('transcript') or a.get('original_transcript'),'radio_ids':a.get('radio_ids')})
        hits.append({'day':day,'clip':clip,'id':base.get('id') or c.get('call_id') or c.get('id'),'epoch':epoch,'time':timestamp,'sha256':sha,'radio_ids':ids,'source':source,'link':base.get('call_link'),'texts':raw,'categories':flags,'matched_fields':matched,'context':context})
    for i,c in enumerate(project):
        if texts(c):counts['project_final_or_inline_text']+=1
        scan(c,'project:'+str(project_file.relative_to(ROOT)),clip=i+1)
    for p in sorted((ROOT/'transcription-work'/'5922'/day).glob('batch-*.json')):
        doc=json.loads(p.read_text())
        if doc.get('date')!=day or int(doc.get('talkgroup',5922))!=5922:raise ValueError('Project checkpoint scope mismatch')
        for fn,c in doc['clips'].items():
            found=by_filename.get(fn)
            if not found:counts['project_checkpoint_unmatched']+=1;continue
            i,b=found
            if (c.get('sha256'),c.get('epoch'))!=(b.get('sha256'),b.get('epoch')):counts['project_checkpoint_identity_mismatch']+=1;continue
            if texts(c):counts['project_checkpoint_text']+=1
            scan(c,'project:'+str(p.relative_to(ROOT)),base=b,clip=i+1)
    if meta:
        d,_=ar.read_json(s,meta)
        assert d['date']==day and int(d['talkgroup'])==5922
        calls=d['calls'];counts['r2_calls']=len(calls)
        by_id={c['id']:c for c in calls}
        assert len(by_id)==len(calls)
        pre=f'dcfems/5922/{day}/'
        for c in calls:
            if texts(c):counts['r2_inline_text']+=1
            scan(c,'r2:'+meta)
        for k in au.keys(s,pre+'reconciled/'):
            if not k.endswith('/calls.json'):continue
            m,_=ar.read_json(s,k)
            assert m['date']==day and int(m['talkgroup'])==5922
            for c in m['calls']:
                if texts(c):counts['r2_reconciled_text']+=1
                scan(c,'r2:'+k)
        remaining={c['id']:c for c in calls if c.get('sha256') and c.get('audio_downloaded') and (c.get('audio_storage') or {}).get('verified') is True and c['sha256'] not in have}
        counts['r2_missing_text_before_checkpoint']=len(remaining)
        if remaining:
            for k in au.keys(s,pre+'transcription/'):
                if not k.endswith('.json'):continue
                cid=k.rsplit('/',1)[-1][:-5]
                b=remaining.get(cid)
                if b is None:continue
                c,_=ar.read_json(s,k)
                if c and c.get('call_id')==cid and (c.get('audio') or {}).get('sha256')==b['sha256'] and (c.get('audio') or {}).get('verified') is True and texts(c):
                    scan(c,'r2:'+k,base=b);counts['r2_checkpoint_text']+=1
                    remaining.pop(cid)
        counts['r2_verified_audio_without_text']=sum(1 for c in remaining.values() if c['sha256'] not in have)
    return {'date':day,'counts':dict(counts),'hits':hits}

def main():
    s=ar.client();idx,_=ar.read_json(s,'index.json')
    docs={r['date']:r['metadata_key'] for r in idx['days'] if int(r['talkgroup'])==5922 and '2026-07-01'<=r['date']<='2026-12-31'}
    days=sorted(set(docs)|{p.parent.name[-10:] for p in ROOT.glob('public/records/openmhz/openmhz-afpd-law-2-2026-*/calls.json') if '2026-07-01'<=p.parent.name[-10:]<='2026-12-31'})
    allrows=[];allhits=[];counts=collections.Counter();cats=collections.Counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for d in pool.map(lambda date:scan_day(s,date,docs.get(date)),days):
            allrows.append({'date':d['date'],'counts':d['counts']})
            counts.update(d['counts']);allhits.extend(d['hits'])
            for r in d['hits']:cats.update(r['categories'])
            print(json.dumps({'date':d['date'],'counts':d['counts']}),flush=True)
    report={'scope':'July–December 2026 Law 2; project finals, saved project raw passes, private R2 inline/reconciled/pass texts, and private checkpoints for verified recordings missing other text; search-only, no new ASR, no API, no audio verification','days':len(days),'counts':dict(counts),'categories':dict(cats),'daily':allrows,'matches_key':OUT+'/matches.json'}
    ar.write_json(s,OUT+'/matches.json',allhits,None)
    ar.write_json(s,OUT+'/summary.json',report,None)
    saved,_=ar.read_json(s,OUT+'/summary.json');assert saved==report
    print(json.dumps(report),flush=True)
if __name__=='__main__':main()
