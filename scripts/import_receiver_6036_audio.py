#!/usr/bin/env python3
"""One-time audio-only transfer: private package -> canonical 6036 public keys."""
import concurrent.futures
import datetime
import hashlib
import json
import pathlib
import re
import tempfile
import zipfile
from zoneinfo import ZoneInfo
from r2_audio import client_and_bucket, read_verified

REQUEST = pathlib.Path("records-pending-review/receiver-6036-audio-request.json")
KEY_RE = re.compile(r"openmhz/openmhz-afpd-6036-(2026-\d{2}-\d{2})/dcfems-6036-(\d+)\.m4a")
HEX = re.compile(r"[a-f0-9]{64}")
def sha(b):
    return hashlib.sha256(b).hexdigest()

def run(client, bucket, req):
    if bucket != "afpd-public-media" or req["target_bucket"] != bucket or req["source_bucket"] != "afpd-private-media" or req["talkgroup"] != 6036:
        raise ValueError("Unexpected bucket or talkgroup")
    if req["records"] != 774 or not HEX.fullmatch(req["sha256"]):
        raise ValueError("Unexpected archive plan")
    prefix = f'staging/afpd-6036-recovery-{req["sha256"][:12]}/parts/'
    with tempfile.TemporaryDirectory() as temp:
        archive = pathlib.Path(temp)/"transfer.zip"
        with archive.open("wb") as out:
            for i, part in enumerate(req["parts"]):
                if part["key"] != prefix + f"{i:04d}" or not HEX.fullmatch(part["sha256"]):
                    raise ValueError("Unexpected transfer part")
                out.write(read_verified(client, req["source_bucket"], part["key"], part["sha256"], part["size_bytes"]))
        if archive.stat().st_size != req["size_bytes"] or sha(archive.read_bytes()) != req["sha256"]:
            raise ValueError("Archive integrity mismatch")
        print("Verified and reconstructed private transfer archive", flush=True)
        with zipfile.ZipFile(archive) as z:
            rows = json.loads(z.read("manifest.json"))
            keys = {x["key"] for x in rows}
            if len(rows) != req["records"] or len(keys) != len(rows) or len(z.namelist()) != len(set(z.namelist())) or set(z.namelist()) != keys | {"manifest.json"}:
                raise ValueError("Unexpected manifest or ZIP entries")
            # Preflight every object before writing any public object.
            for row in rows:
                m = KEY_RE.fullmatch(row["key"])
                if not m or not HEX.fullmatch(row["sha256"]) or not isinstance(row["size_bytes"],int) or row["size_bytes"] <= 0:
                    raise ValueError("Unexpected manifest entry")
                date = datetime.datetime.fromtimestamp(int(m[2]), datetime.timezone.utc).astimezone(ZoneInfo("America/Denver")).date().isoformat()
                data = z.read(row["key"])
                if date != m[1] or not ("2026-07-16" <= date <= "2026-12-08") or len(data) != row["size_bytes"] or sha(data) != row["sha256"] or data[4:8] != b"ftyp":
                    raise ValueError("Invalid ZIP audio or date")
            def transfer(row):
                key=row["key"]; size=row["size_bytes"]; digest=row["sha256"]
                try:
                    read_verified(client,bucket,key,digest,size)
                    return "existing"
                except Exception as e:
                    if getattr(e,"response",{}).get("Error",{}).get("Code") not in ("NoSuchKey","404","NotFound"):
                        raise
                try:
                    client.put_object(Bucket=bucket,Key=key,Body=z.read(key),ContentType="audio/mp4",Metadata={"sha256":digest},IfNoneMatch="*")
                    flag="uploaded"
                except Exception as e:
                    if getattr(e,"response",{}).get("Error",{}).get("Code") not in ("PreconditionFailed","412","ConditionalRequestConflict","409"):
                        raise
                    flag="existing"
                read_verified(client,bucket,key,digest,size)
                return flag
            counts={"uploaded":0,"existing":0,"errors":0}
            with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
                pending={pool.submit(transfer,row):row for row in rows}
                for i,f in enumerate(concurrent.futures.as_completed(pending),1):
                    try:
                        counts[f.result()]+=1
                    except Exception as e:
                        counts["errors"]+=1
                        print(f'ERROR {pending[f]["key"]}: {type(e).__name__}',flush=True)
                    if i%100==0 or i==len(rows):
                        print(f'{i}/{len(rows)} processed; {json.dumps(counts)}',flush=True)
            print("RECOVERY TOTALS",json.dumps(counts),flush=True)
            return counts
if __name__ == "__main__":
    client,bucket=client_and_bucket()
    counts=run(client,bucket,json.loads(REQUEST.read_text()))
    raise SystemExit(1 if counts["errors"] else 0)
