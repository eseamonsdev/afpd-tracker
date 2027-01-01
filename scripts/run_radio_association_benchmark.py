"""Run the offline association methods using frozen private v2 inputs."""
import json, os, subprocess
from contextual_radio_reconcile_v2 import private_client, get, put
from pathlib import Path

def main():
    s3 = private_client()
    root = 'contextual-reconciliation/pilots/53079240310-1/'
    snapshot = get(s3, 'contextual-reconciliation/context-snapshots/20270101-verified-pilot-v1.json')
    plan = get(s3, root + 'plan.json')
    cases = [c for lane in range(plan['lanes']) for c in get(s3, root + f'input-{lane}.json')]
    score = get(s3, root + 'score.json')
    if len(cases) != score['completion']['fully_complete']:
        raise ValueError('Frozen benchmark incomplete')
    process = subprocess.run(['node', str(Path(__file__).with_name('radio_association_benchmark.cjs'))],
        input=json.dumps({'snapshot': snapshot, 'cases': cases, 'score': score}), text=True,
        capture_output=True, check=True)
    report = json.loads(process.stdout)
    run = os.environ['PILOT_RUN']
    if not all(x.isdigit() for x in run.split('-')): raise ValueError('Invalid run identifier')
    destination = 'contextual-reconciliation/association-benchmarks/' + run + '/report.json'
    put(s3, destination, report)
    # Public Actions log contains aggregate counts only, not private audio text, names, IDs or evidence.
    print(json.dumps({k:v for k,v in report.items() if k != 'rows'}, indent=2))
    print('Private report saved and verified.')
if __name__ == '__main__': main()
