import json
import os
import time
import urllib.request

URL = 'https://api.github.com/repos/eseamonsdev/afpd-tracker/actions/runs/52163271983'

def request(method='GET', suffix=''):
    req = urllib.request.Request(URL+suffix, method=method, headers={
        'Authorization':'Bearer '+os.environ['GH_TOKEN'],
        'Accept':'application/vnd.github+json', 'X-GitHub-Api-Version':'2022-11-28'})
    with urllib.request.urlopen(req, timeout=30) as response:
        body = response.read()
        return json.loads(body) if body else None

run = request()
if run['name'] != 'Collect 2026-12-26 / TG 6001' or run['path'] != '.github/workflows/collect-openmhz-pi.yml':
    raise ValueError('Unexpected collection job; no cancellation sent')
if run['status'] != 'completed':
    request('POST','/cancel')
    for attempt in range(20):
        run = request()
        if run['status'] == 'completed':
            break
        time.sleep(2)
    else:
        raise RuntimeError('Cancellation sent but completion not yet confirmed')
print(json.dumps({'run_id':run['id'],'status':run['status'],'conclusion':run['conclusion']}))
