"""Explicitly apply a completed, budgeted selected Sol run to private calls.json.
Never overwrite existing text or verified associations; never call an AI API."""
import collections
import copy
import re
import json
import argparse
import utah_county_openmhz as archive

def protected(c):
    return any(c.get(k) is True for k in ('validated','human_validated','audio_listening_verified','reconciled')) or str(c.get('transcript_verified','')).lower() in ('yes','true') or any(isinstance(c.get(k),str) and c[k].strip() for k in ('transcript','original_transcript'))

def build_fields(row, root):
    case=row['case']; result=row['results']['transcript']
    if not result or result.get('status')!='completed':raise ValueError('No completed transcript result')
    r=result['result']
    primary=r['transcript']; display=r['discovery_transcript']
    if not isinstance(primary,str) or not isinstance(display,str):raise ValueError('Invalid transcript')
    leads=list(dict.fromkeys(x['wording'] for x in r.get('phonetic_leads',[]) if isinstance(x.get('wording'),str) and x['wording'].strip()))
    combined=display+(' [Optional phonetic search leads, unverified: '+' / '.join(leads)+']' if leads else '')
    assoc=(row['results'].get('association_c') or {}).get('result',{}).get('candidates',[])
    eligible=[copy.deepcopy(a) for a in assoc if not a.get('invalid_radio_id') and not a.get('invalid_source_refs')]
    return {'transcript':combined,'original_transcript':combined,'reconciled':True,
            'reconciliation_method':'selected-sol-v5','reconciliation_primary':primary,
            'reconciliation_review_transcript':display,'reconciliation_search_text':' '.join(x for x in [r.get('search_text',''),*leads] if x),
            'reconciliation_alternative_groups':copy.deepcopy(r.get('alternative_groups',[])),
            'reconciliation_phonetic_leads':copy.deepcopy(r.get('phonetic_leads',[])),
            'reconciliation_normalized_search_aliases':copy.deepcopy(r.get('normalized_search_aliases',[])),
            'reconciliation_association_candidates':eligible,'needs_review':bool(r.get('needs_review') or leads),
            'reconciliation_source':{'run':root,'clip_id':case['id'],'details_key':root+'/results/'+case['id']+'-transcript.json'},
            'validated':False,'human_validated':False,'audio_listening_verified':False}

def apply_run(s3,root):
    if not re.fullmatch(r'contextual-reconciliation/selected-sol-v1/\d+-\d+',root):
        raise ValueError('Invalid selected reconciliation root')
    plan,_=archive.read_json(s3,root+'/plan.json')
    score,_=archive.read_json(s3,root+'/score.json')
    rows,_=archive.read_json(s3,root+'/details.json')
    if not plan or not score or not rows:raise ValueError('Complete scored run required')
    request=plan['request']
    if request.get('mode')!='paid' or request.get('apply_to_calls') is not True or not request.get('authorization') or request.get('holdout_origin'):
        raise ValueError('Explicit authorized writeback required')
    if score['debit_microdollars']>request['budget_microdollars'] or score['counts'].get('fresh_reconciled')!=plan['selected'] or score.get('complete_lane_reports')!=plan['lanes'] or len(rows)!=plan['selected']:
        raise ValueError('Incomplete or over-budget run; no writeback')
    by_day=collections.defaultdict(list)
    for row in rows:
        c=row['case'];key=f"dcfems/{c['talkgroup']}/{c['date']}/calls.json"
        if c['manifest']!=key:raise ValueError('Noncanonical source not eligible for R2 writeback')
        by_day[key].append(row)
    stats=collections.Counter()
    staged=[]
    # Validate every selected case before performing any writes.
    for key,group in sorted(by_day.items()):
        doc,etag=archive.read_json(s3,key)
        if not doc or not etag:raise ValueError('Missing canonical manifest')
        calls={c['id']:c for c in doc['calls']}
        if len(calls)!=len(doc['calls']):raise ValueError('Duplicate canonical IDs')
        edits={}
        for row in group:
            case=row['case'];c=calls.get(case['id'])
            if c is None or (c.get('epoch'),c.get('sha256'))!=(case['epoch'],case['audio_sha256']):
                raise ValueError('Canonical recording changed')
            fields=build_fields(row,root)
            if c.get('reconciliation_source')==fields['reconciliation_source']:
                if any(c.get(k)!=v for k,v in fields.items()):raise ValueError('Existing reconciliation has been modified; refusing overwrite')
                stats['unchanged']+=1;continue
            if protected(c) or row['reference']['prior_validated'] or row['reference']['prior_transcript']:
                stats['protected_skipped']+=1;continue
            # Consolidated ASR text, if present, must match the exact inputs.
            for name,value in c.get('transcript_passes',{}).items():
                if case['passes'][name]['text']!=value:raise ValueError('Raw pass changed since selection')
            edits[c['id']]=fields
            c.update(copy.deepcopy(fields))
        staged.append((key,etag,doc,edits))
    for key,etag,doc,edits in staged:
        if not edits:continue
        archive.write_json(s3,key,doc,etag)
        actual,_=archive.read_json(s3,key)
        by_id={c['id']:c for c in actual['calls']}
        for cid,fields in edits.items():
            if any(by_id[cid].get(k)!=v for k,v in fields.items()):raise ValueError('Writeback readback mismatch')
        stats['updated']+=len(edits)
    result={'run':root,'selected':len(rows),'counts':dict(stats),'raw_passes_preserved':True,'verified_transcripts_protected':True}
    key=root+'/writeback-status.json';_,etag=archive.read_json(s3,key);archive.write_json(s3,key,result,etag)
    print(json.dumps(result),flush=True)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);a=p.parse_args()
    apply_run(archive.client(),'contextual-reconciliation/selected-sol-v1/'+a.run)
