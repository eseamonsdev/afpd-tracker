"""Offline benchmark only: private R2 reads and immutable report writes, no API calls."""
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
    p=subprocess.run(['node',str(Path(__file__).with_name('radio_association_context_v3.cjs'))],
        input=json.dumps({'snapshot':snapshot,'cases':cases,'prior':prior}),text=True,capture_output=True,check=True)
    report=json.loads(p.stdout)
    run=os.environ['PILOT_RUN']
    if not all(x.isdigit() for x in run.split('-')): raise ValueError('Invalid run ID')
    prefix='contextual-reconciliation/association-context-v3/'+run+'/'
    detail={k:report.pop(k) for k in ['details','paired','fullContexts']}
    put(s3,prefix+'details.json',detail)
    put(s3,prefix+'report.json',report)
    print(json.dumps(report,indent=2))
    print('Private benchmark objects saved and readback verified; no AI calls.')
if __name__=='__main__': main()
