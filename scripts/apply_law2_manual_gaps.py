"""Apply the private, manually reviewed Law 2 result; no ASR or API calls."""
import collections
import copy
import json
import utah_county_openmhz as archive
import audit_law2_missing_passes as audit
from consolidate_county_passes import pass_fields

ROOT='transcription-runs/law2-2026-july-december-final-audio-checksum-gaps-three-pass'
RESULT=ROOT+'/manual-reconciliation.json'
REPORT=ROOT+'/manual-reconciliation-status.json'
SIG='3906253b04d3c268a711cc65c94a797cbaa52dac418217965a4ce21b8f390813'

def key(r):
    return (r['date'],r['id'],r['sha256'],r['epoch'])

def main():
    s3=archive.client()
    work,_=archive.read_json(s3,RESULT)
    selected,_=archive.read_json(s3,ROOT+'/selection.json')
    status,_=archive.read_json(s3,ROOT+'/status.json')
    assert status['total_calls']==status['three_pass_clips']==37
    assert work['method']=='manual-three-pass-review' and work['talkgroup']==5922
    assert work['paid_api_used'] is False and work['audio_listening_verified'] is False and work['human_validated'] is False
    records=work['records']
    assert len(records)==len(selected['selected'])==37
    assert len(set(map(key,records)))==37
    assert set(map(key,records))==set(map(key,selected['selected']))
    groups=collections.defaultdict(list)
    for r in records:groups[r['date']].append(r)
    pending=[]; summaries=[]
    for day,rows in sorted(groups.items()):
        pre=f'dcfems/5922/{day}/'
        file=pre+'calls.json'
        doc,etag=archive.read_json(s3,file)
        assert doc is not None and etag
        assert (doc['system'],doc['date'],int(doc['talkgroup']))==('dcfems',day,5922)
        index={c['id']:c for c in doc['calls']}
        assert len(index)==len(doc['calls'])
        # Recheck any later separate reconciled manifests before writing.
        final_hashes=set()
        for path in audit.keys(s3,pre+'reconciled/'):
            if path.endswith('/calls.json'):
                other,_=archive.read_json(s3,path)
                for c in other['calls']:
                    if audit.final(c) and (c.get('audio') or {}).get('verified') is True:
                        final_hashes.add(c['audio'].get('sha256'))
        updated=0; results=[]
        for r in rows:
            c=index[r['id']]
            assert c['sha256']==r['sha256'] and c['epoch']==r['epoch']
            assert c['audio_storage']['sha256']==r['sha256'] and c['audio_storage']['verified'] is True
            ck=pre+'transcription/'+SIG+'/'+r['id']+'.json'
            record,_=archive.read_json(s3,ck)
            fields=pass_fields(c,record,SIG,ck)
            assert fields['transcript_passes_complete'] is True
            assert fields['transcript_passes']==r['raw_passes']==c['transcript_passes']
            assert r['settings_sha256']==SIG and isinstance(r['transcript'],str) and r['transcript'].strip()
            assert all(isinstance(x,str) for x in r['alternatives'])
            if c.get('reconciliation_source')==RESULT and c.get('transcript')==r['transcript']:
                state='already_applied'
            elif audit.final(c) or c.get('reconciled') is True or c.get('final_transcript') or c.get('verified_transcript') or r['sha256'] in final_hashes:
                state='skipped_existing_final'
            else:
                new={'transcript':r['transcript'],'reconciled':True,'human_validated':False,'validated':False,
                     'audio_listening_verified':False,'reconciliation_method':'manual-three-pass-review',
                     'reconciliation_source':RESULT,'transcript_alternatives':r['alternatives'],
                     'reconciliation_confidence':r['confidence'],'reconciliation_note':r['review_note']}
                # Refuse to overwrite any existing substantive non-final metadata.
                for k,v in new.items():
                    if k in c and c[k] not in (None,'',False,[]) and c[k]!=v:
                        raise ValueError('Conflicting pre-existing reconciliation field: '+k+' '+r['id'])
                c.update(copy.deepcopy(new));updated+=1;state='applied'
            results.append({'date':day,'id':r['id'],'sha256':r['sha256'],'state':state})
        pending.append((file,doc,etag,updated,results))
    # All 37 validated before the first canonical write. ETag prevents lost updates.
    for file,doc,etag,updated,results in pending:
        if updated:
            archive.write_json(s3,file,doc,etag)
            saved,_=archive.read_json(s3,file)
            if saved!=doc:raise ValueError('Canonical readback differs: '+file)
        summaries.extend(results)
        print(json.dumps({'date':doc['date'],'updated':updated,'count':len(results)}),flush=True)
    counts=dict(collections.Counter(r['state'] for r in summaries))
    report={'schema_version':1,'review_source':RESULT,'counts':counts,'rows':summaries,
            'raw_passes_preserved':True,'human_validated':False,'audio_listening_verified':False,'paid_api_used':False}
    old,etag=archive.read_json(s3,REPORT)
    archive.write_json(s3,REPORT,report,etag)
    saved,_=archive.read_json(s3,REPORT)
    assert saved==report
    print(json.dumps({'counts':counts,'verified':len(summaries)}),flush=True)

if __name__=='__main__':main()
