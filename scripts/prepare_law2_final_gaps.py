"""Final Law 2 gap job. Filter by global audio checksum, preserve full-day context, no reconciliation."""
import json, os, pathlib, re, collections
from datetime import datetime,timezone
import utah_county_openmhz as ar
import utah_county_transcribe as tr
import audit_law2_missing_passes as au
RUN='law2-2026-july-december-final-audio-checksum-gaps-three-pass'
ROOT='transcription-runs/'+RUN
SOURCE='contextual-reconciliation/law2-missing-pass-audit/53209755898-1/missing-clips.json'
def main():
    s=ar.client();cfg,sig=tr.config();plan,_=ar.read_json(s,ROOT+'/plan.json')
    if plan is None:
        rows=au.read(s,SOURCE);candidates=[(r['day'],m) for r in rows for m in r['missing']]
        if len(candidates)!=149:raise ValueError('Unexpected frozen candidate count')
        project=pathlib.Path('project')
        target_hashes={m['sha256'] for _,m in candidates}
        covered=set()
        for r in rows:
            f,p,*_=au.project_coverage(project,r['day'])
            covered.update(h for h,e in f|p if h in target_hashes)
        # Hash only, independent of write timestamp. Still preserve recording metadata.
        # Private manifests and checkpoints are checked against the exact saved audio identity.
        by_day=collections.defaultdict(list)
        for day,m in candidates:by_day[day].append(m)
        jobs=[];selected=[];skipped=[]
        for day,items in sorted(by_day.items()):
            pre=f'dcfems/5922/{day}/'
            doc=au.read(s,pre+'calls.json')
            if (doc['system'],doc['date'],int(doc['talkgroup']))!=('dcfems',day,5922):raise ValueError('Manifest identity mismatch')
            calls=[]
            for raw in doc['calls']:
                st=raw.get('audio_storage') or {}
                if not (raw.get('audio_downloaded') and st.get('verified') is True and st.get('bucket')==ar.BUCKET and raw.get('size_bytes',0)>0):continue
                calls.append(tr.normalize_call(raw,day,5922))
            calls.sort(key=lambda c:(c['epoch'],c['id']))
            indices={c['id']:i for i,c in enumerate(calls)}
            if len(indices)!=len(calls):raise ValueError('Duplicate canonical IDs')
            existing=collections.defaultdict(list)
            for k in au.keys(s,pre+'transcription/'):
                m=re.fullmatch(re.escape(pre)+r'transcription/([0-9a-f]{64})/([A-Za-z0-9_-]+)\.json',k)
                if m:existing[m[2]].append(k)
            finals=set()
            for k in au.keys(s,pre+'reconciled/'):
                if k.endswith('/calls.json'):
                    for c in au.read(s,k)['calls']:
                        if au.final(c) and (c.get('audio') or {}).get('verified') is True:finals.add((c.get('audio') or {}).get('sha256'))
            targets=[]
            for item in items:
                c=calls[indices[item['id']]]
                if c['sha256']!=item['sha256']:raise ValueError('Audit source audio changed')
                reason=None
                if c['sha256'] in covered:reason='project_any_date_identical_sha256'
                elif au.final(c) or c['sha256'] in finals:reason='private_final'
                else:
                    for k in existing[c['id']]:
                        r=au.read(s,k);a=r.get('audio') or {}
                        if r.get('call_id')==c['id'] and a.get('sha256')==c['sha256'] and a.get('verified') is True and au.full(r.get('passes')):
                            reason='private_three_pass';break
                if reason:
                    skipped.append({'date':day,'id':c['id'],'sha256':c['sha256'],'reason':reason});continue
                i=indices[c['id']];targets.append(i)
                selected.append({'date':day,'id':c['id'],'sha256':c['sha256'],'epoch':c['epoch'],'index':i})
            if targets:
                row={'system':'dcfems','date':day,'talkgroup':5922,'coverage':'verified-saved-audio-only','count':len(calls),'sources':[pre+'calls.json'],'calls':calls}
                tr.save(s,f"{ROOT}/inputs/5922/{day}.json",row)
                for i in sorted(targets):
                    jobs.append({'part':len(jobs),'date':day,'talkgroup':5922,'start':i,'end':i+1})
        if len(selected)+len(skipped)!=149:raise ValueError('Candidate accounting mismatch')
        plan={'schema_version':1,'bucket':ar.BUCKET,'settings':cfg,'settings_sha256':sig,'jobs':jobs,'days':len({j['date'] for j in jobs}),'total_calls':len(selected),'already_complete':len(skipped),'remaining':len(selected),'created_at':datetime.now(timezone.utc).isoformat(),'scope':'Final Law 2 audit gaps; global project SHA-only dedup; private current checkpoint recheck; full day context; raw passes only.'}
        tr.save(s,ROOT+'/selection.json',{'selected':selected,'skipped':skipped})
        tr.save(s,ROOT+'/plan.json',plan)
    if plan['settings_sha256']!=sig:raise ValueError('Settings mismatch')
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
        out.write('matrix='+json.dumps({'include':plan['jobs']},separators=(',',':'))+'\n')
        out.write('has_work='+str(bool(plan['jobs'])).lower()+'\n')
    print(json.dumps({k:plan[k] for k in ('days','total_calls','already_complete','remaining')}),flush=True)
if __name__=='__main__':main()
