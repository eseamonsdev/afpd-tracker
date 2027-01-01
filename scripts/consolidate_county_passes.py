"""Consolidate existing ASR text into private canonical manifests only.
No audio processing, reconciliation, external API, or checkpoint deletion."""
import argparse
import collections
import concurrent.futures
import copy
import json
import re
import utah_county_openmhz as archive

KINDS={'original','filtered','context'}
SIGNATURE=re.compile(r'[0-9a-f]{64}')
IDENTIFIER=re.compile(r'[a-z0-9][a-z0-9-]{1,79}')

def pass_fields(call, record, signature, key, bucket=archive.BUCKET):
    """Return the only allowed additions; fail closed on audio or pass conflicts."""
    if not SIGNATURE.fullmatch(signature):
        raise ValueError('Invalid settings signature')
    audio=record.get('audio',{})
    if (record.get('call_id'),record.get('epoch'),record.get('settings_sha256'))!=(call['id'],call['epoch'],signature):
        raise ValueError('Checkpoint call identity mismatch')
    if (not SIGNATURE.fullmatch(str(call.get('sha256'))) or
        (audio.get('sha256'),audio.get('size_bytes'),audio.get('verified'),audio.get('bucket'),audio.get('key'),audio.get('call_id'),audio.get('epoch')) !=
        (call['sha256'],call.get('size_bytes'),True,bucket,key.split('/transcription/')[0]+'/'+call['original_filename'],call['id'],call['epoch'])):
        raise ValueError('Checkpoint audio identity mismatch')
    passes=record.get('passes',{})
    if not isinstance(passes,dict) or not set(passes)<=KINDS or any(not isinstance(p.get('text'),str) for p in passes.values()):
        raise ValueError('Invalid raw pass text')
    if not passes:return {}
    previous=call.get('transcript_passes',{})
    if not isinstance(previous,dict) or not set(previous)<=KINDS or any(not isinstance(v,str) for v in previous.values()):
        raise ValueError('Existing pass fields have unexpected format')
    if previous and (call.get('transcript_passes_settings_sha256')!=signature or call.get('transcript_passes_checkpoint')!=key):
        raise ValueError('Existing pass provenance differs; preserve both checkpoints and review')
    incoming={name:obj['text'] for name,obj in passes.items()}
    if any(previous[k]!=v for k,v in incoming.items() if k in previous):
        raise ValueError('Existing raw transcript differs; refusing overwrite')
    merged={**previous,**incoming}
    return {'transcript_passes':merged,'transcript_passes_settings_sha256':signature,
            'transcript_passes_checkpoint':key,'transcript_passes_complete':set(merged)==KINDS}

def one_day(s3, root, day, group, signature, apply):
    base=f'dcfems/{group}/{day}/'
    input_doc,_=archive.read_json(s3,f'{root}/inputs/{group}/{day}.json')
    if not input_doc or (input_doc['date'],int(input_doc['talkgroup']))!=(day,group):
        raise ValueError('Missing frozen input')
    targets={c['id']:c for c in input_doc['calls']}
    if len(targets)!=len(input_doc['calls']):raise ValueError('Duplicate frozen IDs')
    canonical=base+'calls.json'
    doc,etag=archive.read_json(s3,canonical)
    if doc is None:return {'day':day,'talkgroup':group,'targets':len(targets),'no_canonical_manifest':len(targets),'updated':0}
    if (doc.get('system'),doc.get('date'),int(doc.get('talkgroup')))!=('dcfems',day,group):
        raise ValueError('Canonical manifest identity mismatch')
    index={c['id']:c for c in doc['calls']}
    if len(index)!=len(doc['calls']):raise ValueError('Duplicate canonical IDs')
    prefix=base+'transcription/'+signature+'/'
    present=set()
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=archive.BUCKET,Prefix=prefix):
        present.update(x['Key'] for x in page.get('Contents',[]))
    stats=collections.Counter(targets=len(targets)); additions={}
    def read_target(pair):
        cid,frozen=pair
        key=prefix+cid+'.json'
        if key not in present:return cid,'no_checkpoint',None
        if cid not in index:return cid,'not_in_canonical',None
        c=index[cid]
        if any(c.get(k)!=frozen.get(k) for k in ('id','epoch','original_filename')) or (frozen.get('sha256') and c.get('sha256')!=frozen['sha256']):
            raise ValueError('Frozen/canonical recording mismatch: '+cid)
        record,_=archive.read_json(s3,key)
        if record is None:raise ValueError('Listed checkpoint disappeared')
        fields=pass_fields(c,record,signature,key)
        return cid,'complete' if fields.get('transcript_passes_complete') else 'partial',fields
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        for cid,state,fields in pool.map(read_target,targets.items()):
            stats[state]+=1
            if fields:additions[cid]=fields
    for cid,fields in additions.items():
        if any(index[cid].get(k)!=v for k,v in fields.items()):
            index[cid].update(copy.deepcopy(fields));stats['updated']+=1
        else:stats['unchanged']+=1
    if apply and stats['updated']:
        if not etag:raise ValueError('Missing canonical ETag')
        archive.write_json(s3,canonical,doc,etag)
        verified,_=archive.read_json(s3,canonical)
        actual={c['id']:c for c in verified['calls']}
        for cid,fields in additions.items():
            if any(actual[cid].get(k)!=v for k,v in fields.items()):
                raise ValueError('Consolidation readback mismatch: '+cid)
    return {'day':day,'talkgroup':group,**dict(stats),'applied':apply,'updated':stats['updated']}

def consolidate_run(s3,root,apply=False):
    if not re.fullmatch(r'transcription-runs/[a-z0-9][a-z0-9-]{1,79}',root):
        raise ValueError('Invalid transcription root')
    plan,_=archive.read_json(s3,root+'/plan.json')
    if not plan or plan.get('bucket')!=archive.BUCKET or not SIGNATURE.fullmatch(str(plan.get('settings_sha256'))):
        raise ValueError('Invalid transcription plan')
    pairs=sorted({(j['date'],int(j['talkgroup'])) for j in plan['jobs']})
    from datetime import date
    if any(str(date.fromisoformat(d))!=d or not 1<=g<=65535 for d,g in pairs):
        raise ValueError('Invalid scope')
    rows=[]
    for day,group in pairs:
        row=one_day(s3,root,day,group,plan['settings_sha256'],apply)
        rows.append(row);print(json.dumps(row),flush=True)
    counts=collections.Counter()
    for row in rows:
        for name in ('targets','complete','partial','no_checkpoint','not_in_canonical','no_canonical_manifest','updated','unchanged'):
            counts[name]+=row.get(name,0)
    summary={'schema_version':1,'source_run':root,'applied':apply,'counts':dict(counts),'rows':rows,'reconciliation_performed':False,'checkpoint_deletion':False}
    if apply:
        key=root+'/consolidation-status.json'
        _,etag=archive.read_json(s3,key)
        archive.write_json(s3,key,summary,etag)
        saved,_=archive.read_json(s3,key)
        if saved!=summary:raise ValueError('Consolidation report readback mismatch')
    print(json.dumps(summary),flush=True)
    return summary

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--apply',action='store_true');a=p.parse_args()
    if not IDENTIFIER.fullmatch(a.run):raise ValueError('Invalid run ID')
    consolidate_run(archive.client(),'transcription-runs/'+a.run,a.apply)
if __name__=='__main__':main()
