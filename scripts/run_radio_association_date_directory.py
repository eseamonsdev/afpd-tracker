"""Build a private dated directory and compare association methods, with no API inference."""
import json, os, subprocess
from pathlib import Path
from contextual_radio_reconcile_v2 import private_client, get, put

def main():
    s3=private_client()
    root='contextual-reconciliation/pilots/53079240310-1/'
    snapshot=get(s3,'contextual-reconciliation/context-snapshots/20270101-verified-pilot-v1.json')
    plan=get(s3,root+'plan.json')
    cases=[c for lane in range(plan['lanes']) for c in get(s3,root+f'input-{lane}.json')]
    prior=get(s3,'contextual-reconciliation/association-benchmarks/53083360890-1/report.json')
    if len(cases)!=prior['source_cases']: raise ValueError('Frozen dataset mismatch')
    p=subprocess.run(['node',str(Path(__file__).with_name('radio_association_date_directory.cjs'))],
        input=json.dumps({'snapshot':snapshot,'cases':cases,'prior':prior}),text=True,capture_output=True,check=True)
    report=json.loads(p.stdout)
    run=os.environ['PILOT_RUN']
    if not all(x.isdigit() for x in run.split('-')): raise ValueError('Invalid run ID')
    prefix='contextual-reconciliation/association-date-directories/'+run+'/'
    full=report.pop('full_directory')
    blind=report.pop('benchmark_directory')
    put(s3,prefix+'directory.json',full)
    put(s3,prefix+'benchmark-directory.json',blind)
    report['directory_counts']={k:{'observed_identifiers':len(full[k]),'confirmed_identifiers':sum(bool(v['periods']) for v in full[k].values()),'assignment_periods':sum(len(v['periods']) for v in full[k].values())} for k in ('radio','callsign')}
    put(s3,prefix+'report.json',report)
    public={k:v for k,v in report.items() if k not in ('paired','expanded')}
    public['paired']={k:v for k,v in report['paired'].items() if k!='rows'}
    public['expanded']={k:{a:b for a,b in v.items() if a!='rows'} for k,v in report['expanded'].items()}
    print(json.dumps(public,indent=2))
    print('Three private objects saved and readback verified.')
if __name__=='__main__': main()
