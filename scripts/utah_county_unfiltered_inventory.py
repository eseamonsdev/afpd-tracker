#!/usr/bin/env python3
"""Read-only source scan; checkpoint all observed groups and watch-ID matches in R2."""
import json, os, subprocess, tempfile, time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import utah_county_openmhz as archive

def summarize(raw, request, summary=None):
    if raw.get('date') != request['date'] or raw.get('system') != 'dcfems' or raw.get('talkgroup') is not None:
        raise ValueError('Unexpected unfiltered collection identity')
    known=set(request['known_county_groups'])
    watch=set(request['watch_radio_ids'])
    counts=Counter()
    matches={}
    seen=set()
    for call in raw['calls']:
        group=call['talkgroupNum']
        if not isinstance(group,int) or not 1 <= group <= 65535 or call['_id'] in seen:
            raise ValueError('Invalid talkgroup or duplicate call')
        seen.add(call['_id'])
        counts[group]+=1
        ids={str(s.get('src')) for s in call.get('srcList',[])}
        matched=sorted(ids & watch)
        if matched:
            row=matches.setdefault(group,{'count':0,'radio_ids':set(),'examples':[]})
            row['count']+=1
            row['radio_ids'].update(matched)
            if len(row['examples'])<8:
                row['examples'].append({'id':call['_id'],'time':call['time'],'radio_ids':matched,'listen_url':'https://openmhz.com/system/dcfems?call-id='+call['_id']+'&time='+str(int(datetime.fromisoformat(call['time'].replace('Z','+00:00')).timestamp()*1000))})
    complete=bool(summary and summary.get('status')=='complete' and summary.get('olderBoundaryReached') and summary.get('newerBoundaryReached'))
    rows=[{'talkgroup':group,'calls':count,'outside_prior_inventory':group not in known,
           'watch_id_calls':matches.get(group,{}).get('count',0),
           'watch_radio_ids':sorted(matches.get(group,{}).get('radio_ids',[])),
           'examples':matches.get(group,{}).get('examples',[])}
          for group,count in sorted(counts.items())]
    return {'request':request,'updated_at':datetime.now(timezone.utc).isoformat(),'coverage':'complete' if complete else 'incomplete',
            'audio_downloaded':False,'total_calls':len(seen),'distinct_talkgroups':len(rows),
            'additional_talkgroups':sum(r['outside_prior_inventory'] for r in rows),
            'talkgroups':rows,'collection_summary':summary,
            'coverage_note':'Both source date boundaries reached.' if complete else 'Partial scan; counts are lower bounds and absence is not evidence of no activity.'}

def main():
    request=json.loads(Path('data/collection-requests/utah-county-unfiltered-dec9.json').read_text())
    s3=archive.client()
    root='investigations/'+request['id']
    def put(name,value):
        _,etag=archive.read_json(s3,root+'/'+name)
        archive.write_json(s3,root+'/'+name,value,etag)
    put('status.json',{'request':request,'coverage':'incomplete','state':'starting','audio_downloaded':False})
    with tempfile.TemporaryDirectory(prefix='utah-county-unfiltered-') as tmp:
        folder=Path(tmp,request['date'])
        command=['node','scripts/openmhz-browser-test/collect-openmhz.cjs','--date='+request['date'],
                 '--all-talkgroups','--system=dcfems','--timezone=America/Denver','--output='+tmp,
                 '--max-requests=5000','--max-scrolls=5000','--progress-seconds=30']
        process=subprocess.Popen(command)
        begun=time.monotonic()
        last_count=-1
        def checkpoint():
            nonlocal last_count
            try:
                raw=json.loads((folder/'calls.json').read_text())
                summary=json.loads((folder/'summary.json').read_text()) if (folder/'summary.json').exists() else None
            except (FileNotFoundError,json.JSONDecodeError):
                return
            if len(raw['calls'])==last_count and summary is None:
                return
            last_count=len(raw['calls'])
            report=summarize(raw,request,summary)
            put('calls.json',raw)
            put('status.json',report)
            print('INVENTORY '+json.dumps({k:report[k] for k in ('coverage','total_calls','distinct_talkgroups','additional_talkgroups')}),flush=True)
        while process.poll() is None:
            if time.monotonic()-begun>7200:
                process.terminate()
                try: process.wait(timeout=30)
                except subprocess.TimeoutExpired: process.kill()
            checkpoint()
            time.sleep(30)
        checkpoint()
        for name in ('summary.json','network-diagnostics.json'):
            if (folder/name).exists():
                put(name,json.loads((folder/name).read_text()))
        report,_=archive.read_json(s3,root+'/status.json')
        print('FINAL INVENTORY '+json.dumps(report),flush=True)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
                out.write('Unfiltered December 9 inventory: '+json.dumps({k:report.get(k) for k in ('coverage','total_calls','distinct_talkgroups','additional_talkgroups')})+'\\n\\n')
                out.write('| Talkgroup | Calls | Outside original list | Watch-ID calls | IDs |\\n|---|---|---|---|---|\\n')
                for row in report.get('talkgroups',[]):
                    out.write('| '+str(row['talkgroup'])+' | '+str(row['calls'])+' | '+str(row['outside_prior_inventory'])+' | '+str(row['watch_id_calls'])+' | '+', '.join(row['watch_radio_ids'])+' |\\n')
        if report.get('coverage') != 'complete' or process.returncode:
            raise SystemExit('Unfiltered scan incomplete; partial evidence checkpointed separately.')
if __name__=='__main__':
    main()
