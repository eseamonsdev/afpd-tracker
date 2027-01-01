"""Metadata-only countywide prefix clip inventory for 2026-11-01 through 03."""
import argparse, concurrent.futures, collections, json, os, re
import boto3
from botocore.config import Config

BUCKET = "utah-county-radio"
START, END = "2026-11-01", "2026-11-03"
PREFIXES = ("1458", "1459")
SHARDS = 20
ROOT = "contextual-reconciliation/radio-prefix-clip-inventory/2026-11-01_to_2026-11-03_1458_1459/"
def client():
    return boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto", config=Config(max_pool_connections=16, retries={"max_attempts":6,"mode":"standard"}, connect_timeout=15, read_timeout=90))
def read(s,key):
    r=s.get_object(Bucket=BUCKET,Key=key)
    with r["Body"] as f:
        return json.load(f), r.get("ETag")
def write(s,key,value):
    data=json.dumps(value,sort_keys=True,separators=(",",":")).encode()
    s.put_object(Bucket=BUCKET,Key=key,Body=data,ContentType="application/json",IfNoneMatch="*")
    if read(s,key)[0]!=value: raise RuntimeError("Readback mismatch: "+key)
def radio_ids(c):
    vals=[]
    for k in ("radio_ids","radioIds"):
        v=c.get(k) or []
        vals.extend(v if isinstance(v,list) else [v])
    vals.extend(x.get("src") for x in (c.get("srcList") or []) if isinstance(x,dict))
    return sorted({str(v).strip() for v in vals if re.fullmatch(r"[0-9]{8}",str(v).strip()) and str(v).strip().startswith(PREFIXES)})
def number(v):
    try: return max(0,float(v))
    except (TypeError,ValueError): return 0
def clip(c,i,rs,why):
    audio=c.get("audio_storage") or {}
    evidence=[k for k in ("transcript","transcription","transcripts","reconciled_transcript") if c.get(k)]
    return {"manifest_clip_index":i+1,"id":c.get("id") or c.get("_id"),"epoch":c.get("epoch") or c.get("start_time"),"timestamp_mountain":c.get("timestamp_mountain"),"audio_key":audio.get("key") or c.get("media_url"),"audio_status":c.get("audio_status"),"duration_seconds":number(c.get("call_length") or c.get("displayed_seconds") or c.get("duration_seconds")),"matching_radio_ids":rs,"selection_reason":why,"embedded_transcript_fields":evidence}
def prepare(s,root):
    index,etag=read(s,"index.json")
    days={d["metadata_key"]:d for d in index["days"] if START<=d["date"]<=END}
    if set(d["date"] for d in days.values())!={"2026-11-01","2026-11-02","2026-11-03"}: raise ValueError("Missing target date in index")
    groups=[[] for _ in range(SHARDS)]; loads=[0]*SHARDS
    for d in sorted(days.values(),key=lambda d:(-int(d.get("count") or 0),d["metadata_key"])):
        k=min(range(SHARDS),key=lambda i:(loads[i],i))
        groups[k].append(d); loads[k]+=int(d.get("count") or 0)
    for i,g in enumerate(groups): write(s,root+f"plan-{i:02}.json",g)
    plan={"index_etag":etag,"dates":[START,END],"prefixes":list(PREFIXES),"shards":[{"shard":i,"manifests":len(g),"indexed_calls":loads[i]} for i,g in enumerate(groups)],"planned":len(days),"indexed_calls":sum(loads)}
    write(s,root+"plan.json",plan)
    print(json.dumps(plan),flush=True)
def one(s,d):
    key=d["metadata_key"]
    base={"date":d["date"],"talkgroup":int(d["talkgroup"]),"key":key,"index_count":d.get("count"),"index_transcribed":d.get("transcribed"),"agency":d.get("agency"),"talkgroup_name":d.get("talkgroup_name")}
    try:
        data,etag=read(s,key); calls=data["calls"]
        if data["date"]!=d["date"] or int(data["talkgroup"])!=base["talkgroup"] or not isinstance(calls,list): raise ValueError("Manifest mismatch")
        if any(not isinstance(c,dict) for c in calls): raise ValueError("Nonobject call")
        order=sorted(range(len(calls)),key=lambda i:(number(calls[i].get("epoch") or calls[i].get("start_time")),i))
        rs=[radio_ids(c) for c in calls]
        exact={i for i,v in enumerate(rs) if v}
        chosen=set(exact)
        for pos,i in enumerate(order):
            if i in exact: chosen.update(order[max(0,pos-2):pos+3])
        clips=[clip(calls[i],i,rs[i],"match" if i in exact else "neighbor") for i in order if i in chosen]
        base.update(etag=etag,scanned=len(calls),matched=len(exact),clips=clips,exact_seconds=sum(c["duration_seconds"] for c in clips if c["selection_reason"]=="match"),selected_seconds=sum(c["duration_seconds"] for c in clips))
    except Exception as e: base.update(error=type(e).__name__+": "+str(e)[:250])
    return base
def scan(s,root,shard):
    days,_=read(s,root+f"plan-{shard:02}.json")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda d:one(s,d),days))
    write(s,root+f"result-{shard:02}.json",rows)
    print(json.dumps({"shard":shard,"planned":len(days),"failed":sum("error" in r for r in rows),"scanned":sum(r.get("scanned",0) for r in rows),"matched":sum(r.get("matched",0) for r in rows)}),flush=True)
def merge(s,root):
    plan,_=read(s,root+"plan.json"); rows=[]; shard_errors=[]
    for sh in plan["shards"]:
        i=sh["shard"]
        try:
            part,_=read(s,root+f"result-{i:02}.json")
            if len(part)!=sh["manifests"]: raise ValueError("Shard manifest count mismatch")
            rows.extend(part)
        except Exception as e: shard_errors.append({"shard":i,"error":str(e)[:200]})
    seen=set(); dup=[]; by_tg={}; by_date={}; by_radio={}; prefix_counts=collections.Counter(); exact=selected=scanned=0; exact_sec=selected_sec=0
    failures=[]; mismatches=[]; matches=[]
    def add(table,k,r):
        v=table.setdefault(str(k),{"matched":0,"selected":0,"exact_seconds":0,"selected_seconds":0})
        v["matched"]+=r["matched"];v["selected"]+=len(r["clips"]);v["exact_seconds"]+=r["exact_seconds"];v["selected_seconds"]+=r["selected_seconds"]
    for r in rows:
        if r["key"] in seen: dup.append(r["key"]);continue
        seen.add(r["key"])
        if "error" in r: failures.append(r);continue
        if r["index_count"] is not None and int(r["index_count"])!=r["scanned"]: mismatches.append({"key":r["key"],"index":r["index_count"],"actual":r["scanned"]})
        scanned+=r["scanned"];exact+=r["matched"];selected+=len(r["clips"]);exact_sec+=r["exact_seconds"];selected_sec+=r["selected_seconds"]
        if not r["matched"]: continue
        matches.append(r);add(by_tg,r["talkgroup"],r);add(by_date,r["date"],r)
        for c in r["clips"]:
            if c["selection_reason"]!="match":continue
            for p in {rid[:4] for rid in c["matching_radio_ids"]}:prefix_counts[p]+=1
            for rid in c["matching_radio_ids"]:
                entry=by_radio.setdefault(rid,{"calls":0,"talkgroups":{},"dates":{}})
                entry["calls"]+=1
                t=str(r["talkgroup"]);d=r["date"]
                entry["talkgroups"][t]=entry["talkgroups"].get(t,0)+1;entry["dates"][d]=entry["dates"].get(d,0)+1
    summary={"scope":"Indexed R2 manifests only; no agency affiliation inferred; adjacent selection within same talkgroup/day; embedded transcript fields do not establish complete transcription coverage. No audio downloads or transcription.","dates":[START,END],"prefixes":list(PREFIXES),"plan":plan,"complete":not(failures or shard_errors or dup or mismatches) and len(seen)==plan["planned"],"manifests_scanned":len(seen)-len(failures),"scanned_calls":scanned,"exact_matching_clips":exact,"selected_including_neighbors":selected,"exact_audio_seconds":exact_sec,"selected_audio_seconds":selected_sec,"prefix_clip_counts":dict(prefix_counts),"unique_matching_radios":len(by_radio),"by_date":by_date,"by_talkgroup":by_tg,"manifest_errors":failures,"shard_errors":shard_errors,"duplicate_manifest_keys":dup,"index_count_discrepancies":mismatches}
    write(s,root+"clip-inventory.json",matches);write(s,root+"radio-ids.json",by_radio);write(s,root+"summary.json",summary)
    print(json.dumps(summary),flush=True)
    if not summary["complete"]: raise RuntimeError("Incomplete inventory; see summary")
def main():
    p=argparse.ArgumentParser();p.add_argument("phase",choices=["prepare","scan","merge"]);p.add_argument("--run",required=True);p.add_argument("--shard",type=int);a=p.parse_args()
    if not re.fullmatch(r"[0-9]+-[0-9]+",a.run):raise ValueError("Invalid run ID")
    s=client();root=ROOT+a.run+"/"
    if a.phase=="prepare":prepare(s,root)
    elif a.phase=="scan":
        if a.shard is None or not 0<=a.shard<SHARDS:raise ValueError("Invalid shard")
        scan(s,root,a.shard)
    else:merge(s,root)
if __name__=="__main__":main()
