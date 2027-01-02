"""Materialize five authorized, immutable July-November neighbor selections."""
import os,json,hashlib,heapq
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor
import utah_county_openmhz as a
import utah_county_transcribe as tr

RUN='jul-nov-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936'
ROOT='transcription-runs/'+RUN
SOURCES=[{"month":"07","root":"transcription-runs/july-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936","count":3500,"sha":"de9c605bb3da348ec260b40b524709313402638ac19e708eab578ab2e8168401","groups":157},{"month":"08","root":"transcription-runs/august-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936","count":4746,"sha":"2dd9527b007b5e3e02cef6c373139529dd74a861359abd8ceae4ddc037b51792","groups":150},{"month":"09","root":"transcription-runs/september-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936","count":4404,"sha":"7e5945232c03842581fa3547274064fb70452afb720ca959e3f571d17223bb51","groups":159},{"month":"10","root":"transcription-runs/october-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936","count":4701,"sha":"90eb2ca7423aed641ea126646e7ca7e51439ee9371cd14d2704e234d217825b1","groups":157},{"month":"11","root":"transcription-runs/november-2026-1459-plus-17-1458-neighbors-2x2-exclude-5936","count":3963,"sha":"a4c8d67ecd7c3851b5589c15d56f6161972ab50165d0ea8da992b1239a37a0b1","groups":133}]
TOTAL=21314

def read(s3,key):
    x,_=a.read_json(s3,key)
    if x is None:raise ValueError('Missing source '+key)
    return x
def save(s3,key,data):
    old,etag=a.read_json(s3,key)
    if old is not None:
        if old!=data:raise ValueError('Immutable selection differs: '+key)
    else:a.write_json(s3,key,data,None)
def matrix(plan):
    if plan['total_calls']!=TOTAL or plan['bucket']!=a.BUCKET or plan['settings_sha256']!=tr.config()[1]:
        raise ValueError('Frozen plan scope/settings changed')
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
    print(json.dumps({'total_calls':plan['total_calls'],'jobs':len(jobs),'lanes':len(lanes),'max_parallel':20}),flush=True)
def main():
    s3=a.client();s3.head_bucket(Bucket=a.BUCKET)
    cfg,sig=tr.config()
    existing,_=a.read_json(s3,ROOT+'/plan.json')
    if existing:matrix(existing);return
    expected={};all_ids=set();months={}
    for src in SOURCES:
        q=read(s3,src['root']+'/selection.json')
        if (q.get('context_before'),q.get('context_after'),q.get('neighbor_before'),q.get('neighbor_after'))!=(0,0,2,2):
            raise ValueError('Unexpected context selection scope')
        identity=[];keys=set()
        for j in q['jobs']:
            day,tg=j['date'],j['talkgroup']
            if not day.startswith('2026-'+src['month']+'-') or tg in (5922,5936):
                raise ValueError('Excluded or out-of-month group')
            tr.transcription_identity(day,tg)
            pair=(day,tg)
            if pair in expected:raise ValueError('Duplicate day/group')
            records={}
            for cid,epoch,sec in j['calls']:
                if cid in all_ids:raise ValueError('Duplicate authorized call ID')
                all_ids.add(cid)
                records[cid]=(epoch,sec);identity.append((cid,tg,epoch))
            if not records:raise ValueError('Empty selection shard')
            expected[pair]=records;keys.add(f'dcfems/{tg}/{day}/calls.json')
        digest=hashlib.sha256(json.dumps(sorted(identity),separators=(',',':')).encode()).hexdigest()
        if digest!=src['sha'] or len(identity)!=src['count'] or len(q['jobs'])!=src['groups'] or keys!=set(q['metadata_source_keys']):
            raise ValueError('Frozen monthly selection mismatch: '+src['month'])
        months[src['month']]=len(identity)
    if len(all_ids)!=TOTAL or sum(months.values())!=TOTAL:raise ValueError('Unexpected combined selection total')
    print('Authorized monthly counts '+json.dumps(months),flush=True)
    def materialize(item):
        (d,tg),records=item
        key=f'dcfems/{tg}/{d}/calls.json'
        doc=read(s3,key)
        if (doc.get('system'),doc.get('date'),int(doc['talkgroup']))!=('dcfems',d,tg):raise ValueError('Manifest identity mismatch')
        calls=[];seen=set();audio_hashes=set()
        for raw in doc['calls']:
            cid=raw.get('id',raw.get('_id'))
            if cid not in records:continue
            c=tr.normalize_call(raw,d,tg)
            if (c['epoch'],c['displayed_seconds'])!=records[cid] or cid in seen:
                raise ValueError('Frozen identity mismatch: '+cid)
            st=c.get('audio_storage') or {};h=c.get('sha256')
            if not (c.get('audio_downloaded') and st.get('verified') is True and st.get('bucket')==a.BUCKET and st.get('sha256')==h and st.get('size_bytes')==c.get('size_bytes') and isinstance(c.get('size_bytes'),int) and c['size_bytes']>0 and isinstance(h,str) and len(h)==64):
                raise ValueError('Saved audio unavailable or changed: '+cid)
            if h in audio_hashes:raise ValueError('Duplicate audio within frozen day/group')
            audio_hashes.add(h);seen.add(cid);calls.append(c)
        if seen!=set(records):raise ValueError('Missing authorized audio record '+key)
        calls.sort(key=lambda c:(c['epoch'],c['id']))
        save(s3,f'{ROOT}/inputs/{tg}/{d}.json',{'system':'dcfems','date':d,'talkgroup':tg,'coverage':'authorized-frozen-neighbor-selection-saved-audio-only','count':len(calls),'sources':[key],'calls':calls})
        return d,tg,len(calls)
    rows=[]
    with ThreadPoolExecutor(max_workers=20) as pool:
        for row in pool.map(materialize,sorted(expected.items())):
            rows.append(row)
            if len(rows)%50==0:print('Prepared',len(rows),'/',len(expected),'day/group manifests',flush=True)
    jobs=[]
    for d,tg,n in sorted(rows):
        for start in range(0,n,100):
            jobs.append({'part':len(jobs),'date':d,'talkgroup':tg,'start':start,'end':min(start+100,n)})
    if sum(j['end']-j['start'] for j in jobs)!=TOTAL:raise ValueError('Combined plan count mismatch')
    plan={'schema_version':1,'bucket':a.BUCKET,'settings':cfg,'settings_sha256':sig,'jobs':jobs,'days':len(rows),'total_calls':TOTAL,'created_at':datetime.now(timezone.utc).isoformat(),'scope':'July-November 2026 five frozen verified neighboring selections, no reconciliation; exclude 5936 and Law 2'}
    save(s3,ROOT+'/selection-summary.json',{'sources':SOURCES,'months':months,'total_calls':TOTAL,'day_groups':len(rows),'no_reconciliation':True})
    save(s3,ROOT+'/plan.json',plan)
    matrix(plan)
if __name__=='__main__':main()
