"""Read-only metadata inventory. Never assign an agency from a numeric prefix."""
import argparse,collections,concurrent.futures,datetime,json,os,re
import boto3
from botocore.config import Config
BUCKET='utah-county-radio'
PREFIX='contextual-reconciliation/radio-prefix-inventory/'
CORE={6001,6036}
def client():
 return boto3.client('s3',endpoint_url=os.environ['R2_ENDPOINT'],aws_access_key_id=os.environ['R2_ACCESS_KEY_ID'],aws_secret_access_key=os.environ['R2_SECRET_ACCESS_KEY'],region_name='auto',config=Config(max_pool_connections=32,retries={'max_attempts':6,'mode':'standard'},connect_timeout=15,read_timeout=90))
def read(s,key):
 r=s.get_object(Bucket=BUCKET,Key=key)
 with r['Body'] as f:return json.load(f),r.get('ETag')
def write(s,key,value):
 b=json.dumps(value,sort_keys=True,separators=(',',':')).encode()
 s.put_object(Bucket=BUCKET,Key=key,Body=b,ContentType='application/json',IfNoneMatch='*')
 if read(s,key)[0]!=value:raise RuntimeError('Readback mismatch')
def ids(c):
 values=[]
 for k in ('radio_ids','radioIds'):
  v=c.get(k) or []
  values.extend(v if isinstance(v,list) else [v])
 src=c.get('srcList') or []
 if isinstance(src,list):values.extend(x.get('src') for x in src if isinstance(x,dict))
 return {str(int(str(x).strip())) for x in values if re.fullmatch(r'\d+',str(x).strip()) and str(int(str(x).strip())).startswith(('1458','1459'))}
def prepare(s,root):
 index,etag=read(s,'index.json')
 by_month=collections.defaultdict(list)
 for d in {x['metadata_key']:x for x in index['days']}.values():
  if '2026-07-01'<=d['date']<='2026-12-31':by_month[d['date'][:7]].append(d)
 for month,days in sorted(by_month.items()):write(s,root+'plan-'+month+'.json',days)
 plan={'index_etag':etag,'months':{m:len(by_month[m]) for m in [f'2026-{i:02}' for i in range(7,13)]}}
 # Empty months are reported, never silently treated as complete.
 for month,n in plan['months'].items():
  if not n:write(s,root+'plan-'+month+'.json',[])
 write(s,root+'plan.json',plan);print(json.dumps(plan),flush=True)
def scan(s,root,month,shard=None):
 days,_=read(s,root+'plan-'+month+'.json')
 if shard is not None:days=sorted(days,key=lambda d:d['metadata_key'])[shard::3]
 def one(d):
  try:
   data,etag=read(s,d['metadata_key']);tg=int(d['talkgroup'])
   if data['date']!=d['date'] or int(data['talkgroup'])!=tg or not isinstance(data['calls'],list):raise ValueError('Manifest mismatch')
   cnt=collections.Counter();matched=0
   for c in data['calls']:
    rs=ids(c);matched+=bool(rs);cnt.update(rs)
   return {'date':d['date'],'talkgroup':tg,'key':d['metadata_key'],'etag':etag,'scanned':len(data['calls']),'index_count':d.get('count'),'matched':matched,'ids':dict(cnt)}
  except Exception as e:return {'date':d['date'],'talkgroup':int(d['talkgroup']),'key':d['metadata_key'],'error':type(e).__name__}
 out=[]
 with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
  for i,row in enumerate(pool.map(one,sorted(days,key=lambda d:d['metadata_key'])),1):
   out.append(row)
   if i%500==0:print(f'{month}: {i}/{len(days)} manifests',flush=True)
 write(s,root+'coverage-'+month+('' if shard is None else '-shard-'+str(shard))+'.json',out)
 print(json.dumps({'month':month,'planned':len(days),'scanned':sum('error' not in x for x in out),'failed':sum('error' in x for x in out),'records':sum(x.get('scanned',0) for x in out),'matched':sum(x.get('matched',0) for x in out)}),flush=True)
def merge(s,root):
 plan,_=read(s,root+'plan.json');stats={};coverage={};ranges=collections.defaultdict(lambda:collections.Counter())
 for month,n in plan['months'].items():
  rows=[]
  for shard in range(3):
   part,_=read(s,root+'coverage-'+month+'-shard-'+str(shard)+'.json');rows.extend(part)
  planned,_=read(s,root+'plan-'+month+'.json')
  if sorted(r['key'] for r in rows)!=sorted(r['metadata_key'] for r in planned):raise ValueError('Shard coverage mismatch')
  write(s,root+'coverage-'+month+'.json',rows)
  if len(rows)!=n:raise ValueError('Manifest count mismatch')
  good=[r for r in rows if 'error' not in r]
  coverage[month]={'planned':n,'scanned':len(good),'failed':n-len(good),'records':sum(r['scanned'] for r in good),'matching_records':sum(r['matched'] for r in good),'indexed_count_discrepancies':sum(r['index_count'] is not None and r['index_count']!=r['scanned'] for r in good),'days':sorted(set(r['date'] for r in good))}
  for r in good:
   for rid,num in r['ids'].items():
    v=stats.setdefault(rid,{'calls':0,'talkgroups':{},'months':{},'first_date':r['date'],'last_date':r['date'],'days':set()})
    v['calls']+=num;v['talkgroups'][str(r['talkgroup'])]=v['talkgroups'].get(str(r['talkgroup']),0)+num
    v['months'][month]=v['months'].get(month,0)+num;v['first_date']=min(v['first_date'],r['date']);v['last_date']=max(v['last_date'],r['date']);v['days'].add(r['date'])
 keys=sorted(stats,key=int)
 for rid in keys:
  v=stats[rid];v['days']=sorted(v['days']);v['car_to_car']=sum(v['talkgroups'].get(str(g),0) for g in CORE)
  v['law2']=v['talkgroups'].get('5922',0);v['outside_core']=v['calls']-v['car_to_car']-v['law2']
  v['dominant_talkgroup']=max(v['talkgroups'],key=v['talkgroups'].get);v['top_talkgroups']=dict(sorted(v['talkgroups'].items(),key=lambda z:-z[1])[:5])
  b=str(int(rid)//100*100);ranges[b].update({'observed_ids':1,'seen_car_to_car':int(v['car_to_car']>0),'seen_law2':int(v['law2']>0),'outside_core_only':int(v['car_to_car']==0 and v['law2']==0),'calls':v['calls']})
 summary={'index_etag':plan['index_etag'],'coverage':coverage,'observed_ids':len(keys),'prefix_counts':dict(collections.Counter(k[:4] for k in keys)),'blocks':{k:dict(v) for k,v in sorted(ranges.items(),key=lambda z:int(z[0]))},'scope':'Indexed R2 July–December manifests at captured index ETag; not a guarantee of unindexed ZIP coverage or agency membership.'}
 write(s,root+'radio-ids.json',stats);write(s,root+'summary.json',summary)
 print(json.dumps(summary),flush=True)
 if any(x['failed'] for x in coverage.values()):raise RuntimeError('One or more manifests could not be scanned; inspect coverage')
def main():
 p=argparse.ArgumentParser();p.add_argument('phase',choices=['prepare','scan','merge']);p.add_argument('--run',required=True);p.add_argument('--month');p.add_argument('--shard',type=int,choices=[0,1,2]);a=p.parse_args()
 if not re.fullmatch(r'\d+-\d+',a.run):raise ValueError('Invalid run ID')
 s=client();root=PREFIX+a.run+'/'
 if a.phase=='prepare':prepare(s,root)
 elif a.phase=='scan':
  if not re.fullmatch(r'2026-(07|08|09|10|11|12)',a.month or ''):raise ValueError('Invalid month')
  scan(s,root,a.month,a.shard)
 else:merge(s,root)
if __name__=='__main__':main()
