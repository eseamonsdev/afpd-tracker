"""Law 2 (5922) metadata and existing transcript evidence inventory. No audio/API transcription."""
import argparse, collections, concurrent.futures, datetime, json, os, pathlib, re
import boto3
from botocore.config import Config

BUCKET="utah-county-radio"
TG=5922
PREFIXES=("1458","1459")
SHARDS=20
ROOT="contextual-reconciliation/law2-5922-prefixes-1458-1459-all-dates/"
NAME="law2-5922-prefixes-1458-1459-all-dates.json"
SUMMARY="law2-5922-prefixes-1458-1459-all-dates-summary.json"
BASE=pathlib.Path("public/records/openmhz")
SIGN=re.compile(r"(?<![A-Za-z0-9])(\d{1,2})[\s-]*J[\s-]*(?:(VICTOR|V)[\s-]*)?(\d{1,3})(?![A-Za-z0-9])",re.I)
HEADER=re.compile(r"(?m)^(?P<time>\d{1,2}:\d{2}:\d{2}\s+[AP]M)\s*[\u2013\u2014-]\s*Clip\s+(?P<clip>\d+)\s*$")
def client():
    return boto3.client("s3",endpoint_url=os.environ["R2_ENDPOINT"],aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],region_name="auto",config=Config(max_pool_connections=16,retries={"max_attempts":6,"mode":"standard"},connect_timeout=15,read_timeout=90))
def read(s,key):
    r=s.get_object(Bucket=BUCKET,Key=key)
    with r["Body"] as f: return json.load(f),r.get("ETag")
def write(s,key,value):
    data=json.dumps(value,sort_keys=True,separators=(",",":")).encode()
    s.put_object(Bucket=BUCKET,Key=key,Body=data,ContentType="application/json",IfNoneMatch="*")
    if read(s,key)[0]!=value: raise RuntimeError("Readback mismatch: "+key)
def full_ids(c):
    vals=[]
    for k in ("radio_ids","radioIds"):
        v=c.get(k) or []
        vals.extend(v if isinstance(v,list) else [v])
    vals.extend(x.get("src") for x in (c.get("srcList") or []) if isinstance(x,dict))
    return sorted({str(v).strip() for v in vals if re.fullmatch(r"\d+",str(v).strip())})
def target_ids(ids):
    return sorted({i for i in ids if re.fullmatch(r"[0-9]{8}",i) and i.startswith(PREFIXES)})
def transcript_paths():
    paths={}
    for p in BASE.glob("openmhz-afpd-law-2-*/law-2-transcript-*.txt"):
        m=re.fullmatch(r"law-2-transcript-(\d{4}-\d{2}-\d{2})\.txt",p.name)
        if m and p.parent.name=="openmhz-afpd-law-2-"+m[1]: paths[m[1]]=str(p)
    return paths
def prepare(s,root):
    index,etag=read(s,"index.json")
    md={d["metadata_key"]:d for d in index["days"] if str(d.get("talkgroup"))==str(TG)}
    by_day={}
    for d in md.values():by_day.setdefault(d["date"],[]).append(d)
    tp=transcript_paths()
    dates=sorted(set(by_day)|set(tp))
    if not by_day:raise ValueError("Missing Law 2 index entries")
    if not tp:raise ValueError("No existing Law 2 transcripts found in checkout; check sparse paths")
    groups=[[] for _ in range(SHARDS)];loads=[0]*SHARDS
    for date in sorted(dates,key=lambda d:(-sum(int(x.get("count") or 0) for x in by_day.get(d,[])),d)):
        k=min(range(SHARDS),key=lambda i:(loads[i],i))
        rec={"date":date,"manifests":by_day.get(date,[]),"transcript_path":tp.get(date)}
        groups[k].append(rec);loads[k]+=sum(int(x.get("count") or 0) for x in rec["manifests"])+500
    for i,g in enumerate(groups):write(s,root+f"plan-{i:02}.json",g)
    assoc_path=BASE/"officer-associations.json"
    assoc=json.loads(assoc_path.read_text())["associations"]
    known={k:[{f:v.get(f) for f in ("officer_id","name","status","review_status","evidence_days")} for v in vals] for k,vals in assoc.items() if target_ids([k])}
    write(s,root+"existing-associations.json",known)
    plan={"index_etag":etag,"metadata_date_range":[min(by_day),max(by_day)],"transcript_date_range":[min(tp),max(tp)],"metadata_days":len(by_day),"transcript_days":len(tp),"planned_days":len(dates),"planned_manifests":len(md),"indexed_calls":sum(int(d.get("count") or 0) for d in md.values()),"source_commit":os.environ.get("GITHUB_SHA"),"shards":[{"shard":i,"days":len(g)} for i,g in enumerate(groups)]}
    write(s,root+"plan.json",plan);print(json.dumps(plan),flush=True)
def metadata(s,d):
    out={"key":d["metadata_key"],"date":d["date"],"index_count":d.get("count")}
    try:
        data,etag=read(s,d["metadata_key"]);calls=data["calls"]
        if data["date"]!=d["date"] or int(data["talkgroup"])!=TG or not isinstance(calls,list):raise ValueError("Manifest mismatch")
        matches=[]
        for i,c in enumerate(calls,1):
            rs=target_ids(full_ids(c))
            if not rs:continue
            audio=c.get("audio_storage") or {}
            matches.append({"index":i,"id":c.get("id") or c.get("_id"),"epoch":c.get("epoch") or c.get("start_time"),"timestamp_mountain":c.get("timestamp_mountain"),"audio_key":audio.get("key") or c.get("media_url"),"radio_ids":rs})
        out.update(etag=etag,scanned=len(calls),matches=matches)
    except Exception as e:out["error"]=type(e).__name__+": "+str(e)[:220]
    return out
def parse_transcript(text):
    hdr=list(HEADER.finditer(text));rows=[]
    for i,h in enumerate(hdr):
        body=text[h.end():hdr[i+1].start() if i+1<len(hdr) else len(text)]
        rid=re.search(r"(?m)^Radio IDs:\s*([^\n]*)$",body)
        if not rid:continue
        ids=sorted(set(re.findall(r"\b\d+\b",rid[1])))
        v=re.search(r"(?m)^Verified:\s*([^\n]*)$",body)
        msg=body[v.end():].strip() if v else body[rid.end():].strip()
        msg=re.sub(r"(?m)^Reviewer:[^\n]*\n?","",msg).strip()
        rows.append({"clip":int(h["clip"]),"time":h["time"],"ids":ids,"verified":v[1].strip() if v else None,"msg":msg})
    return rows
def signs(row):
    out={}
    msg=row["msg"]
    for m in SIGN.finditer(msg):
        sign=m[1]+"J"+("V" if m[2] else "")+m[3]
        lead=not msg[:m.start()].strip(" \t\n[({\"'") # starts with callsign, not proof of speaker identity
        v={"callsign":sign,"position":"leading" if lead else "mention","uncertain":"?" in msg[max(0,m.start()-3):m.end()+3],"excerpt":msg[max(0,m.start()-45):m.end()+80].replace("\n"," ")}
        if sign not in out or lead:out[sign]=v
    return out
def transcript(date,path):
    out={"path":path,"date":date}
    try:
        rows=parse_transcript(pathlib.Path(path).read_text(encoding="utf-8"))
        if not rows:raise ValueError("Transcript had no parseable clip blocks")
        matched=[];evidence=[]
        for i,r in enumerate(rows):
            rs=target_ids(r["ids"])
            if not rs:continue
            matched.append({"clip":r["clip"],"time":r["time"],"radio_ids":rs,"transcript_verified":r["verified"]})
            for sign,v in signs(r).items():
                for rid in rs:
                    evidence.append({"radio_id":rid,"clip":r["clip"],"time":r["time"],"evidence_clip":r["clip"],"relationship":"same_clip_"+v["position"],"source_radio_ids":r["ids"],"callsign":sign,"uncertain":v["uncertain"],"transcript_verified":r["verified"],"excerpt":v["excerpt"]})
            # Dispatch-like prefix is a cue, not verified identity; neighboring words never prove a mapping.
            for k in range(max(0,i-2),min(len(rows),i+3)):
                n=rows[k]
                if k==i or not any(x.startswith("904") for x in n["ids"]):continue
                for sign,v in signs(n).items():
                    for rid in rs:
                        evidence.append({"radio_id":rid,"clip":r["clip"],"time":r["time"],"evidence_clip":n["clip"],"relationship":"neighbor_dispatch_like","offset":k-i,"source_radio_ids":n["ids"],"callsign":sign,"uncertain":v["uncertain"],"transcript_verified":n["verified"],"excerpt":v["excerpt"]})
        out.update(scanned=len(rows),matches=matched,evidence=evidence)
    except Exception as e:out["error"]=type(e).__name__+": "+str(e)[:220]
    return out
def scan(s,root,shard):
    days,_=read(s,root+f"plan-{shard:02}.json")
    def day(rec):
        return {"date":rec["date"],"metadata":[metadata(s,d) for d in rec["manifests"]],"transcript":transcript(rec["date"],rec["transcript_path"]) if rec["transcript_path"] else None}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(day,days))
    write(s,root+f"result-{shard:02}.json",rows)
    print(json.dumps({"shard":shard,"days":len(rows),"metadata_calls":sum(m.get("scanned",0) for r in rows for m in r["metadata"]),"transcript_clips":sum((r["transcript"] or {}).get("scanned",0) for r in rows)}),flush=True)
def merge(s,root):
    plan,_=read(s,root+"plan.json");known,_=read(s,root+"existing-associations.json");rows=[];errors=[]
    for sh in plan["shards"]:
        i=sh["shard"]
        try:
            part,_=read(s,root+f"result-{i:02}.json")
            if len(part)!=sh["days"]:raise ValueError("Shard day count mismatch")
            rows.extend(part)
        except Exception as e:errors.append({"shard":i,"error":str(e)[:200]})
    radios={};coverage=[];seen_dates=set();seen_keys=set();stats=collections.Counter();prefixes=collections.defaultdict(collections.Counter)
    def radio(id):
        return radios.setdefault(id,{"existing_associations":known.get(id,[]),"metadata_clip_count":0,"transcript_clip_count":0,"metadata_days":{},"transcript_days":{},"callsign_candidates":{}})
    for r in sorted(rows,key=lambda r:r["date"]):
        d=r["date"]
        if d in seen_dates:errors.append({"date":d,"error":"Duplicate day"});continue
        seen_dates.add(d);cov={"date":d,"metadata":[]}
        for m in r["metadata"]:
            k=m["key"]
            if k in seen_keys:errors.append({"key":k,"error":"Duplicate manifest"});continue
            seen_keys.add(k);cov["metadata"].append({f:v for f,v in m.items() if f!="matches"})
            if "error" in m:errors.append({"key":k,"error":m["error"]});continue
            if m["index_count"] is not None and int(m["index_count"])!=m["scanned"]:errors.append({"key":k,"error":"Count mismatch","index":m["index_count"],"actual":m["scanned"]})
            stats["metadata_manifests"]+=1;stats["metadata_calls"]+=m["scanned"];stats["metadata_matching_clips"]+=len(m["matches"])
            for c in m["matches"]:
                for p in {id[:4] for id in c["radio_ids"]}:prefixes[p]["metadata_matching_clips"]+=1
                for id in c["radio_ids"]:
                    v=radio(id);v["metadata_clip_count"]+=1
                    v["metadata_days"].setdefault(d,[]).append({"manifest_key":k,**{f:x for f,x in c.items() if f!="radio_ids"}})
        t=r["transcript"];cov["transcript"]=None if t is None else {f:v for f,v in t.items() if f not in ("matches","evidence")}
        if t:
            if "error" in t:errors.append({"path":t["path"],"error":t["error"]})
            else:
                stats["transcript_days"]+=1;stats["transcript_clips"]+=t["scanned"];stats["transcript_matching_clips"]+=len(t["matches"])
                for c in t["matches"]:
                    for p in {id[:4] for id in c["radio_ids"]}:prefixes[p]["transcript_matching_clips"]+=1
                    for id in c["radio_ids"]:
                        v=radio(id);v["transcript_clip_count"]+=1;v["transcript_days"].setdefault(d,[]).append({f:x for f,x in c.items() if f!="radio_ids"})
                for e in t["evidence"]:
                    v=radio(e["radio_id"]);cs=e["callsign"];a=v["callsign_candidates"].setdefault(cs,{"counts":{},"days":[],"evidence":[]})
                    rel=e["relationship"];a["counts"][rel]=a["counts"].get(rel,0)+1
                    if d not in a["days"]:a["days"].append(d)
                    a["evidence"].append({"date":d,"transcript_path":t["path"],**{f:x for f,x in e.items() if f not in ("radio_id","callsign")}})
        coverage.append(cov)
    for id,v in radios.items():
        p=prefixes[id[:4]];p["distinct_ids"]+=1;p["existing_association" if v["existing_associations"] else "no_existing_association"]+=1
        if v["callsign_candidates"]:p["ids_with_callsign_cues"]+=1
    complete=not errors and len(seen_dates)==plan["planned_days"] and len(seen_keys)==plan["planned_manifests"] and stats["transcript_days"]==plan["transcript_days"]
    summary={"complete":complete,"talkgroup":TG,"prefixes":list(PREFIXES),"plan":plan,"counts":dict(stats),"prefix_counts":{k:dict(v) for k,v in prefixes.items()},"unique_ids":len(radios),"errors":errors,"scope":"Indexed metadata and existing repository transcripts only. Call sign cues are unverified hypotheses, including direct mentions and neighbor dispatch-like calls. Metadata and transcript clip numbering are source-specific and not equated. No audio download or new transcription."}
    write(s,root+NAME,{"summary":summary,"coverage":coverage,"radios":radios});write(s,root+SUMMARY,summary)
    print(json.dumps(summary),flush=True)
    if not complete:raise RuntimeError("Incomplete inventory; inspect summary")
def main():
    p=argparse.ArgumentParser();p.add_argument("phase",choices=["prepare","scan","merge"]);p.add_argument("--run",required=True);p.add_argument("--shard",type=int);a=p.parse_args()
    if not re.fullmatch(r"\d+-\d+",a.run):raise ValueError("Invalid run ID")
    s=client();root=ROOT+a.run+"/"
    if a.phase=="prepare":prepare(s,root)
    elif a.phase=="scan":
        if a.shard is None or not 0<=a.shard<SHARDS:raise ValueError("Invalid shard")
        scan(s,root,a.shard)
    else:merge(s,root)
if __name__=="__main__":main()
