"""Read-only Law 2 coverage audit: final text OR identity-matched three passes is sufficient."""
import collections, concurrent.futures, datetime, json, os, pathlib, re
import utah_county_openmhz as archive
PASSES={'original','filtered','context'}
SHA=re.compile(r'[0-9a-f]{64}')
def final(c):
    return c.get('validated') is True or c.get('human_validated') is True or any(isinstance(c.get(k),str) and c[k].strip() for k in ('transcript','original_transcript'))
def full(p):
    return isinstance(p,dict) and set(p)==PASSES and all(isinstance(x,dict) and isinstance(x.get('text'),str) for x in p.values())
def identity(c):
    hash=c.get('sha256')
    epoch=c.get('epoch')
    return (hash,epoch) if isinstance(hash,str) and SHA.fullmatch(hash) and type(epoch) is int else None
def project_coverage(root,day):
    path=root/'public'/'records'/'openmhz'/f'openmhz-afpd-law-2-{day}'/'calls.json'
    doc=json.loads(path.read_text()) if path.exists() else {'calls':[]}
    calls=doc['calls']; finals=set(); passes=set(); final_aliases=set(); pass_aliases=set()
    def aliases(c):
        return {(c['sha256'],pathlib.PurePosixPath(r['audio_key']).name) for r in c.get('receiver_sources',[]) if isinstance(r,dict) and isinstance(r.get('audio_key'),str)}
    for c in calls:
        i=identity(c)
        if i and final(c):
            finals.add(i);final_aliases.update(aliases(c))
    by_file={c.get('original_filename'):c for c in calls}
    for f in (root/'transcription-work'/'5922'/day).glob('batch-*.json'):
        saved=json.loads(f.read_text())
        if saved.get('date')!=day or saved.get('talkgroup',5922)!=5922:raise ValueError('Project checkpoint scope mismatch')
        for name,r in saved['clips'].items():
            c=by_file.get(name)
            if c and identity(c) and (r.get('sha256'),r.get('epoch'))==identity(c) and full(r.get('passes')):
                passes.add(identity(c));pass_aliases.update(aliases(c))
    return finals,passes,final_aliases,pass_aliases,len(calls)
def keys(s, prefix):
    return [o['Key'] for page in s.get_paginator('list_objects_v2').paginate(Bucket=archive.BUCKET,Prefix=prefix) for o in page.get('Contents',[])]
def read(s,key):
    x,_=archive.read_json(s,key)
    if x is None:raise ValueError('Missing listed object '+key)
    return x
def audit_day(s,root,day,key):
    doc=read(s,key)
    if (doc.get('system'),doc.get('date'),int(doc.get('talkgroup')))!=('dcfems',day,5922):raise ValueError('Manifest identity mismatch')
    pf,pp,pfa,ppa,project_count=project_coverage(root,day)
    pre=f'dcfems/5922/{day}/'
    private_final=set()
    for k in keys(s,pre+'reconciled/'):
        if not k.endswith('/calls.json'):continue
        result=read(s,k)
        if (result.get('date'),int(result.get('talkgroup')))!=(day,5922):raise ValueError('Reconciled document mismatch')
        for c in result['calls']:
            a=c.get('audio') or {};ident=(a.get('sha256'),c.get('epoch'))
            if final(c) and a.get('verified') is True and isinstance(ident[0],str) and SHA.fullmatch(ident[0]):private_final.add(ident)
    cp=collections.defaultdict(list)
    for k in keys(s,pre+'transcription/'):
        m=re.fullmatch(re.escape(pre)+r'transcription/([a-f0-9]{64})/([A-Za-z0-9_-]+)\.json',k)
        if m:cp[m[2]].append((k,m[1]))
    counts=collections.Counter();missing=[];seen=set()
    for c in doc['calls']:
        cid=c['id']
        if cid in seen:raise ValueError('Duplicate canonical call ID')
        seen.add(cid);counts['metadata']+=1
        ident=identity(c);st=c.get('audio_storage') or {}
        if not ident or not (c.get('audio_downloaded') and st.get('verified') is True and st.get('bucket')==archive.BUCKET and st.get('sha256')==ident[0] and st.get('size_bytes')==c.get('size_bytes') and c.get('size_bytes',0)>0):
            counts['unavailable_or_unverified']+=1;continue
        counts['verified_audio']+=1
        if final(c) or ident in private_final:counts['private_final']+=1;continue
        if ident in pf:counts['project_final']+=1;continue
        if ident in pp:counts['project_three_pass']+=1;continue
        alias=(ident[0],c.get('original_filename'))
        if alias in pfa:counts['project_final_receiver_alias']+=1;continue
        if alias in ppa:counts['project_three_pass_receiver_alias']+=1;continue
        # Identical audio bytes within a two-second recorder clock offset are safe to reuse.
        if any((ident[0],ident[1]+offset) in pf for offset in (-2,-1,1,2)):
            counts['project_final_timestamp_offset']+=1;continue
        if any((ident[0],ident[1]+offset) in pp for offset in (-2,-1,1,2)):
            counts['project_three_pass_timestamp_offset']+=1;continue
        if c.get('transcript_passes_complete') is True and set(c.get('transcript_passes',{}))==PASSES:
            # Still verify the raw checkpoint if listed, rather than trusting a marker alone.
            pass
        valid=False;partial=False
        for k,sig in cp.get(cid,[]):
            r=read(s,k);a=r.get('audio') or {}
            if (r.get('call_id'),r.get('epoch'),r.get('settings_sha256'),a.get('sha256'),a.get('verified'),a.get('key'))!=(cid,ident[1],sig,ident[0],True,pre+c.get('original_filename','')):continue
            if full(r.get('passes')):valid=True;break
            partial|=bool(r.get('passes'))
        if valid:counts['private_three_pass']+=1;continue
        counts['missing']+=1
        if partial:counts['partial_passes']+=1
        missing.append({'id':cid,'epoch':ident[1],'sha256':ident[0],'filename':c.get('original_filename'),'partial_passes':partial})
    assert counts['metadata']==counts['verified_audio']+counts['unavailable_or_unverified']
    assert counts['verified_audio']==sum(counts[k] for k in ('private_final','project_final','project_three_pass','project_final_receiver_alias','project_three_pass_receiver_alias','project_final_timestamp_offset','project_three_pass_timestamp_offset','private_three_pass','missing'))
    return {'day':day,'manifest':key,'project_manifest_records':project_count,'counts':dict(counts),'missing':missing}
def main():
    s=archive.client();root=pathlib.Path(os.environ.get('PROJECT_ROOT','project'))
    idx=read(s,'index.json')
    docs={r['date']:r['metadata_key'] for r in idx['days'] if int(r['talkgroup'])==5922 and '2026-07-01'<=r['date']<='2026-12-31'}
    if not docs:raise ValueError('No Law 2 manifest index')
    run=os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
    out='contextual-reconciliation/law2-missing-pass-audit/'+run+'/'
    rows=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        for r in pool.map(lambda pair:audit_day(s,root,*pair),sorted(docs.items())):
            rows.append(r);print(json.dumps({'day':r['day'],'counts':r['counts']}),flush=True)
    months=collections.defaultdict(collections.Counter)
    for r in rows:months[r['day'][:7]].update(r['counts'])
    summary={'scope':'Verified saved R2 Law 2 audio, July–December; exact audio SHA256 plus epoch, documented receiver alias, or ±2s timestamp offset for project matches; final OR three passes; snapshot of in-flight checkpoints; no transcription or reconciliation','dates':len(rows),'months':{k:dict(v) for k,v in months.items()},'project_ref':os.environ.get('PROJECT_REF'),'active_december_run':'53201912902'}
    archive.write_json(s,out+'missing-clips.json',rows,None)
    archive.write_json(s,out+'summary.json',summary,None)
    print(json.dumps(summary),flush=True)
if __name__=='__main__':main()
