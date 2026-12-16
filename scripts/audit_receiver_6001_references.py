#!/usr/bin/env python3
"""Verify visible clip references against original stable recording identities."""
import csv
import datetime
import io
import json
import re
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
ORIGINAL="22c191a8686bbb93f5c0a3827c725e3ab09e602e"
DAYS=("2026-09-14","2026-09-18")
def old(path):
    return subprocess.check_output(["git","show",f"{ORIGINAL}:{path}"],cwd=ROOT).decode()
def current(path):
    return (ROOT/path).read_text()
def main():
    mapping={}
    count=0
    for d in DAYS:
        root=f"public/records/openmhz/openmhz-afpd-car-to-car-{d}"
        p=root+"/calls.json"
        a=json.loads(old(p))["calls"]; b=json.loads(current(p))["calls"]
        now={c["id"]:i for i,c in enumerate(b,1)}
        mapping[d]={i:now[c["id"]] for i,c in enumerate(a,1)}
        assert [c["id"] for c in b if c["id"] in {x["id"] for x in a}]==[c["id"] for c in a]
        p=root+f"/afpd-car-to-car-transcript-{d}.txt"
        matches=re.findall(r"^(\d{1,2}:\d{2}:\d{2} [AP]M) — Clip (\d+)$",current(p),re.M)
        assert [int(n) for _,n in matches]==list(range(1,len(b)+1))
        assert [t for t,_ in matches]==[datetime.datetime.fromtimestamp(c["epoch"],ZoneInfo("America/Denver")).strftime("%I:%M:%S %p").lstrip("0") for c in b]
        count+=len(matches)
    pattern=re.compile(r'<a\s+[^>]*href="[^"]*date=(2026-09-(?:14|18))&amp;talkgroup=6001"[^>]*>.*?Clips?\s+([\d, ]+)</a>',re.S)
    references=0; pages=0
    for p in (ROOT/"public").rglob("*.html"):
        links=pattern.findall(p.read_text(errors="ignore"))
        if not links:
            continue
        original=pattern.findall(old(p.relative_to(ROOT).as_posix()))
        expected=[(d,", ".join(str(mapping[d][int(n)]) for n in re.findall(r"\d+",ns))) for d,ns in original]
        assert links==expected, f"Incorrect visible clip numbers: {p}"
        references+=len(links); pages+=1
    p="public/police-radio/excerpts/2026-09-14-vehicle-suspicions-driver-identity/index.html"
    pat=r'data-archive-date="2026-09-14" data-original-filename="([^"]+)"[^>]*data-label="[^"]*Clip (\d+)"'
    originals=re.findall(pat,old(p)); current_refs=re.findall(pat,current(p))
    assert [(f,str(mapping[DAYS[0]][int(n)])) for f,n in originals]==current_refs
    p="public/records/openmhz/officer-association-evidence.csv"
    a=list(csv.DictReader(io.StringIO(old(p)))); b=list(csv.DictReader(io.StringIO(current(p))))
    evidence=0
    assert len(a)==len(b)
    for x,y in zip(a,b):
        if x["Date"] not in DAYS or x["Talkgroup"]!="6001":
            continue
        assert x["Record ID"]==y["Record ID"]
        expected="; ".join(str(mapping[x["Date"]][int(n)]) for n in re.findall(r"\d+",x["Clips"]))
        assert expected==y["Clips"],f"CSV evidence numbering: {x['Record ID']}"
        evidence+=1
    print(f"Verified {count} transcript entries, {references} visible links on {pages} pages, {len(current_refs)} excerpt recordings, and {evidence} CSV evidence records.")
if __name__=="__main__":
    main()
