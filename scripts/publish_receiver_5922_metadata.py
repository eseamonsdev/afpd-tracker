#!/usr/bin/env python3
"""Verify and apply an authorized TG5922 metadata transfer to staging."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import urllib.request
import shutil

ROOT=Path.cwd()
REQUEST=ROOT/'records-pending-review/receiver-5922-publish-request.json'
EXTRA={'scripts/import_receiver_5922.py','scripts/prepare_receiver_5922_d1.py',
       'scripts/receiver_5922_copy_worker.js','tests/receiver-5922-copy.test.js',
       'tests/test_receiver_5922_import.py','records-pending-review/receiver-5922-import-summary.json',
       'public/records/openmhz/law-2-index.json'}
PATTERN=re.compile(r'public/records/openmhz/openmhz-afpd-law-2-(2026-\d{2}-\d{2})/(?:calls\.json|law-2-transcript-2026-\d{2}-\d{2}\.txt)')

def allowed(path):
    return path in EXTRA or PATTERN.fullmatch(path) is not None

def main():
    req=json.loads(REQUEST.read_text())
    if req['talkgroup']!=5922 or req['branch']!='staging':raise ValueError('Unexpected destination')
    if any(not allowed(p) for p in req['files']):raise ValueError('Unexpected transfer path')
    index={}
    for row in subprocess.check_output(['git','ls-files','--stage','-z']).decode().split('\0'):
        if row:
            info,path=row.split('\t',1);index[path]=info.split()[1]
    for path,meta in req['files'].items():
        if index.get(path)!=meta['base_sha']:raise ValueError('Staging file changed since preparation: '+path)
    with tempfile.TemporaryDirectory() as temp:
        package=Path(temp)/'metadata.tar.gz'
        url='https://afpd-5922-metadata-download-temp.ericseamonsdeveloper.workers.dev/metadata.tar.gz'
        if req['archive_url']!=url:raise ValueError('Unexpected temporary transfer source')
        request=urllib.request.Request(url,headers={'User-Agent':'AFPD-5922-Archive-Import/1.0'})
        with urllib.request.urlopen(request,timeout=120) as response,package.open('wb') as output:
            shutil.copyfileobj(response,output)
        with package.open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest()!=req['archive_sha256']:
                raise ValueError('Transfer archive integrity mismatch')
        # Preflight the complete package before changing a tracked file.
        verified={}
        with tarfile.open(package,'r:gz') as archive:
            members=archive.getmembers()
            if len(members)!=len(req['files']) or {m.name for m in members}!=set(req['files']):raise ValueError('Unexpected archive members')
            for member in members:
                if not member.isfile() or not allowed(member.name):raise ValueError('Unsupported member')
                data=archive.extractfile(member).read();meta=req['files'][member.name]
                if len(data)!=meta['size_bytes'] or hashlib.sha256(data).hexdigest()!=meta['sha256']:raise ValueError('Metadata integrity mismatch')
                if member.name.endswith('/calls.json'):
                    doc=json.loads(data)
                    if doc['talkgroup']!=5922 or doc['count']!=len(doc['calls']):raise ValueError('Invalid day manifest')
                verified[member.name]=data
        for relative,data in verified.items():
            path=ROOT/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    print(json.dumps({'verified_files':len(verified),'branch':'staging'}),flush=True)

if __name__=='__main__':main()
