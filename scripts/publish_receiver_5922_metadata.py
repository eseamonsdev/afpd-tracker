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
EXTRA={'data/association-review-removed-records.json', 'public/officers/sammantha-j-halladay/index.html', 'data/officer-association-evidence.json', 'records-pending-review/openmhz-reconciliations/law2-2026-10-07.json', 'transcription-work/5922/2026-11-25/batch-023.json', 'public/officers/ivan-r-bird/index.html', 'public/officers/spencer-tonga/index.html', 'public/officers/anthony-s-neil/index.html', 'records-pending-review/openmhz-reconciliations/law2-2026-09-12.json', 'public/officers/mckay-a-valadez/index.html', 'data/voice-profiles/joshua-m-jensen.json', 'transcription-helpers/vocabulary/local-terminology.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-16.json', 'transcription-helpers/vocabulary/named-streets.json', 'data/voice-profiles/brennan-cox.json', 'public/officers/david-gonzalez/index.html', 'data/voice-profiles/kyle-b-pitt.json', 'data/voice-profiles/bryce-tholl.json', 'public/officers/cameron-j-paul/index.html', 'public/officers/dustin-r-renter/index.html', 'public/officers/jonathan-wagley/index.html', 'tests/law-2-radio-index.test.js', 'records-pending-review/openmhz-reconciliations/5922-2026-11-22.json', 'data/entities/pages/police-radio-resources.json', 'records-pending-review/openmhz-reconciliations/5922-2026-12-14.json', 'public/officers/colby-a-heaton/index.html', 'public/officers/samuel-canizalez/index.html', 'scripts/reorder_law2_chronology.py', 'data/voice-profiles/cameron-j-paul.json', 'data/voice-profiles/jaclyn-g-strong.json', 'public/officers/cole-g-richardson/index.html', 'data/voice-profiles/mitchell-r-godfrey.json', 'public/officers/dennis-r-mcclellan/index.html', 'public/officers/bronson-t-kitchen/index.html', 'data/voice-profiles/anthony-s-neil.json', 'data/voice-profiles/diego-o-garcia.json', 'data/voice-profiles/spencer-tonga.json', 'data/voice-profiles/luke-a-sumbot.json', 'data/voice-profiles/ronald-j-bibeau.json', 'public/officers/luke-a-sumbot/index.html', 'public/records/openmhz/afpd-radio-officer-ids.csv', 'records-pending-review/openmhz-reconciliations/law2-2026-09-13.json', 'transcription-helpers/name-phonetics.json', 'data/voice-profiles/jonathan-wagley.json', 'data/voice-profiles/brandon-k-mason.json', 'public/officers/j-tayler-somerville/index.html', 'public/officers/tanner-m-ballamis/index.html', 'public/officers/mitchell-r-godfrey/index.html', 'transcription-work/5922/2026-12-09/batch-114.json', 'data/voice-profiles/kelepi-makai.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-27.json', 'public/officers/jaclyn-g-strong/index.html', 'public/officers/delton-l-choates/index.html', 'data/voice-profiles/jordan-d-mcomie.json', 'tests/test_law2_chronology.py', 'public/officers/jordan-d-mcomie/index.html', 'data/voice-profiles/david-o-guerra.json', 'public/officers/brandon-k-mason/index.html', 'data/voice-profiles/greg-b-mecham.json', 'public/officers/ronald-j-bibeau/index.html', 'public/officers/austin-w-murray/index.html', 'data/voice-profiles/dustin-r-renter.json', 'public/officers/philip-e-valadez/index.html', 'data/voice-profiles/sammantha-j-halladay.json', 'data/voice-profiles/christian-l-halverson.json', 'data/voice-profiles/steven-g-hawkins.json', 'data/voice-profiles/bronson-t-kitchen.json', 'public/officers/steven-g-hawkins/index.html', 'records-pending-review/law-2-chronology-summary.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-25.json', 'lib/build-law-2-radio-index.js', 'data/radio-agency-corrections.json', 'public/officers/greg-b-mecham/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-29.json', 'data/voice-profiles/austin-w-murray.json', 'public/officers/christian-l-halverson/index.html', 'public/police-radio-resources/index.html', 'public/records/openmhz/officer-associations.json', 'data/voice-profiles/s-scott-daughrity.json', 'data/association-review-context-exclusions.json', 'data/officer-call-sign-assignments.json', 'data/voice-profiles/samuel-canizalez.json', 'public/officers/bryce-tholl/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-19.json', 'public/officers/kyle-b-pitt/index.html', 'public/records/openmhz/officer-association-evidence.csv', 'records-pending-review/openmhz-reconciliations/5922-2026-12-01.json', 'data/voice-profiles/tanner-m-ballamis.json', 'records-pending-review/openmhz-reconciliations/law2-2026-10-07-clip-665.json', 'records-pending-review/openmhz-reconciliations/5922-2026-12-02.json', 'public/officers/david-o-guerra/index.html', 'transcription-work/5922/2026-12-09/batch-107.json', 'public/officers/joshua-m-jensen/index.html', 'public/officers/m-marquel-whetton/index.html', 'public/officers/brennan-cox/index.html', 'public/officers/jake-d-laycock/index.html', 'data/voice-profiles/jake-d-laycock.json', 'public/officers/kelepi-makai/index.html', 'records-pending-review/openmhz-reconciliations/law2-2026-09-11.json', 'records-pending-review/openmhz-reconciliations/5922-2026-12-03.json', 'data/voice-profiles/cole-g-richardson.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-28.json', 'transcription-helpers/reference-catalog.json', 'data/voice-profiles/david-gonzalez.json', 'public/officers/diego-o-garcia/index.html', 'public/officers/dustin-k-manis/index.html', 'data/voice-profiles/delton-l-choates.json', 'public/officers/kolten-d-fraughton/index.html', 'transcription-work/5922/2026-11-25/batch-022.json', 'data/voice-profiles/mckay-a-valadez.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-30.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-26.json', 'tests/officer-associations.test.js', 'data/voice-profiles/philip-e-valadez.json', 'data/voice-profiles/colby-a-heaton.json', 'public/officers/s-scott-daughrity/index.html', 'data/db-evidenence-associations.json', 'data/voice-profiles/dennis-r-mcclellan.json', 'data/voice-profiles/j-tayler-somerville.json'}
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
