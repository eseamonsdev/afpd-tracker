#!/usr/bin/env python3
"""One-time audio-only recovery from scoped R2 transfer packages. Never overwrites audio."""
import argparse, collections, concurrent.futures, hashlib, json, pathlib, re, tempfile, zipfile
from r2_audio import client_and_bucket, read_verified

BUCKET='afpd-public-media'
BASE=pathlib.Path('records-pending-review/openmhz-metadata/car-to-car')
KEY_RE=re.compile(r'openmhz/openmhz-afpd-car-to-car-(2026-0[6789]-\d{2})/dcfems-6001-(\d+)\.m4a')


def sha(data):return hashlib.sha256(data).hexdigest()

def missing(exc):return getattr(exc,'response',{}).get('Error',{}).get('Code') in ('NoSuchKey','404','NotFound')

def transfer(client,bucket,archive,plan):
    key=plan['key']; expected=plan['sha256']; size=plan['size_bytes']; flag='existing'
    if plan['status']=='new':
        data=archive.read(key)
        if len(data)!=size or sha(data)!=expected or data[4:8]!=b'ftyp': raise ValueError('Invalid transfer audio: '+key)
        try:
            client.put_object(Bucket=bucket,Key=key,Body=data,ContentType='audio/mp4',Metadata={'sha256':expected},IfNoneMatch='*')
            flag='uploaded'
        except Exception as exc:
            if getattr(exc,'response',{}).get('Error',{}).get('Code') not in ('PreconditionFailed','412','ConditionalRequestConflict','409'):raise
    read_verified(client,bucket,key,expected,size)
    return plan,flag

def process(root,client,bucket,source_bucket,request):
    if bucket!=BUCKET or source_bucket not in ('afpd-public-media','afpd-private-media'):raise ValueError('Unexpected R2 bucket')
    docs={}; calls={}; totals=collections.Counter()
    for path in sorted((root/BASE).glob('2026-0[6789]-*/calls.json')):
        doc=json.loads(path.read_text());docs[doc['date']]=(path,doc)
        for c in doc['calls']:calls[(doc['date'],c['id'])]=c
    for pack in request['packs']:
        key=pack['key']
        if not re.fullmatch(r'staging/afpd-6001-recovery-2026-0[6789]-27a3ecc\.zip',key):raise ValueError('Unexpected transfer key')
        with tempfile.TemporaryDirectory() as temp:
            p=pathlib.Path(temp)/'pack.zip';client.download_file(source_bucket,key,str(p));digest=hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
            if digest!=pack['sha256'] or p.stat().st_size!=pack['size_bytes']:raise ValueError('Transfer package hash mismatch')
            with zipfile.ZipFile(p) as z:
                rows=json.loads(z.read('manifest.json'));new={x['key'] for x in rows if x['status']=='new'}
                if len(set(z.namelist()))!=len(z.namelist()) or set(z.namelist())!=new|{'manifest.json'}:raise ValueError('Unexpected ZIP contents')
                if len(rows)!=pack['records'] or len(new)!=pack['new_records']:raise ValueError('Transfer count mismatch')
                seen=set()
                for x in rows:
                    m=KEY_RE.fullmatch(x['key']);c=calls.get((x['day'],x['id']))
                    if not m or not c or m[1]!=x['day'] or int(m[2])!=c['epoch'] or x['key'] in seen or not c['source_audio_present'] or not re.fullmatch(r'[a-f0-9]{64}',x['sha256']) or not isinstance(x['size_bytes'],int) or x['size_bytes']<=0 or x['status'] not in ('new','existing'):raise ValueError('Transfer entry inconsistent with metadata')
                    seen.add(x['key'])
                verified=[]; errors=[]
                with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
                    futures={pool.submit(transfer,client,bucket,z,x):x for x in rows}
                    for i,f in enumerate(concurrent.futures.as_completed(futures),1):
                        try:verified.append(f.result())
                        except Exception as exc:errors.append({'id':futures[f]['id'],'key':futures[f]['key'],'error':str(exc)[:300]})
                        if i%500==0 or i==len(rows):print(f'{key}: {i}/{len(rows)} completed; {len(errors)} errors',flush=True)
                for x,flag in verified:
                    c=calls[(x['day'],x['id'])];c.update(sha256=x['sha256'],size_bytes=x['size_bytes'],audio_duration_seconds=x['audio_duration_seconds'],source_duration_matches=abs(x['audio_duration_seconds']-c['displayed_seconds'])<=1,audio_storage={'provider':'r2','bucket':bucket,'key':x['key'],'sha256':x['sha256'],'size_bytes':x['size_bytes'],'verified':True});totals[flag]+=1
                for day in sorted({x['day'] for x,_ in verified}):
                    path,doc=docs[day];doc['collection']['verified_r2_audio_count']=sum(c.get('audio_storage',{}).get('verified') is True for c in doc['calls'])
                    header={k:v for k,v in doc.items() if k!='calls'};path.write_text(json.dumps(header,indent=2)[:-2]+',\n  "calls": [\n'+',\n'.join('    '+json.dumps(c,separators=(',',':')) for c in doc['calls'])+'\n  ]\n}\n')
                totals['errors']+=len(errors)
                (root/BASE/f'audio-recovery-{pack["month"]}-27a3ecc.json').write_text(json.dumps({'transfer_key':key,'verified':len(verified),'uploaded':sum(flag=='uploaded' for _,flag in verified),'existing_verified':sum(flag=='existing' for _,flag in verified),'errors':errors},indent=2)+'\n')
    print('RECOVERY TOTALS',json.dumps(totals),flush=True)
    return totals

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=pathlib.Path,required=True);args=parser.parse_args();request=json.loads(args.request.read_text());client,bucket=client_and_bucket();totals=process(pathlib.Path.cwd(),client,bucket,request['source_bucket'],request);raise SystemExit(1 if totals['errors'] else 0)
