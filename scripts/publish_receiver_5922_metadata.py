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
EXTRA={'public/officers/jake-d-laycock/index.html', 'public/officers/samuel-canizalez/index.html', 'data/voice-profiles/samuel-canizalez.json', 'public/officers/sammantha-j-halladay/index.html', 'public/officers/ronald-j-bibeau/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-19.json', 'public/officers/joshua-m-jensen/index.html', 'data/voice-profiles/christian-l-halverson.json', 'records-pending-review/openmhz-reconciliations/5922-2026-12-03.json', 'public/officers/diego-o-garcia/index.html', 'public/officers/cameron-j-paul/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-30.json', 'public/officers/s-scott-daughrity/index.html', 'transcription-helpers/vocabulary/named-streets.json', 'data/radio-agency-corrections.json', 'data/voice-profiles/greg-b-mecham.json', 'data/voice-profiles/tanner-m-ballamis.json', 'transcription-work/5922/2026-12-09/batch-107.json', 'data/voice-profiles/steven-g-hawkins.json', 'data/officer-call-sign-assignments.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-29.json', 'public/police-radio-resources/index.html', 'tests/test_law2_chronology.py', 'transcription-work/5922/2026-11-25/batch-023.json', 'tests/test_receiver_5922_import.py', 'public/officers/m-marquel-whetton/index.html', 'data/voice-profiles/mitchell-r-godfrey.json', 'tests/test_law2_deduplication.py', 'data/db-evidenence-associations.json', 'public/officers/jaclyn-g-strong/index.html', 'data/voice-profiles/jaclyn-g-strong.json', 'records-pending-review/openmhz-reconciliations/law2-2026-09-13.json', 'data/voice-profiles/j-tayler-somerville.json', 'data/officer-association-evidence.json', 'data/voice-profiles/brandon-k-mason.json', 'data/voice-profiles/kelepi-makai.json', 'public/officers/kyle-b-pitt/index.html', 'data/voice-profiles/bronson-t-kitchen.json', 'records-pending-review/openmhz-reconciliations/law2-2026-09-12.json', 'data/voice-profiles/jonathan-wagley.json', 'public/officers/kelepi-makai/index.html', 'public/officers/brennan-cox/index.html', 'data/voice-profiles/david-o-guerra.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-22.json', 'public/officers/bryce-tholl/index.html', 'public/officers/dustin-r-renter/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-12-01.json', 'public/officers/dennis-r-mcclellan/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-12-14.json', 'public/officers/ivan-r-bird/index.html', 'public/officers/christian-l-halverson/index.html', 'transcription-work/5922/2026-12-09/batch-114.json', 'data/voice-profiles/anthony-s-neil.json', 'public/officers/greg-b-mecham/index.html', 'public/officers/delton-l-choates/index.html', 'data/voice-profiles/ronald-j-bibeau.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-25.json', 'public/officers/cole-g-richardson/index.html', 'data/voice-profiles/spencer-tonga.json', 'data/voice-profiles/philip-e-valadez.json', 'public/officers/colby-a-heaton/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-27.json', 'data/voice-profiles/austin-w-murray.json', 'public/officers/j-tayler-somerville/index.html', 'public/officers/anthony-s-neil/index.html', 'data/voice-profiles/bryce-tholl.json', 'public/officers/bronson-t-kitchen/index.html', 'public/officers/jonathan-wagley/index.html', 'transcription-helpers/name-phonetics.json', 'data/voice-profiles/brennan-cox.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-28.json', 'data/association-review-context-exclusions.json', 'public/records/openmhz/officer-association-evidence.csv', 'records-pending-review/law-2-deduplication-summary.json', 'transcription-helpers/reference-catalog.json', 'scripts/import_receiver_5922.py', 'data/voice-profiles/colby-a-heaton.json', 'public/officers/david-o-guerra/index.html', 'records-pending-review/openmhz-reconciliations/5922-2026-11-16.json', 'data/voice-profiles/dennis-r-mcclellan.json', 'public/officers/david-gonzalez/index.html', 'public/officers/steven-g-hawkins/index.html', 'data/voice-profiles/mckay-a-valadez.json', 'records-pending-review/openmhz-reconciliations/law2-2026-10-07.json', 'data/voice-profiles/david-gonzalez.json', 'records-pending-review/openmhz-reconciliations/5922-2026-11-26.json', 'public/officers/kolten-d-fraughton/index.html', 'data/voice-profiles/delton-l-choates.json', 'transcription-work/5922/2026-11-25/batch-022.json', 'data/voice-profiles/diego-o-garcia.json', 'data/association-review-removed-records.json', 'data/voice-profiles/s-scott-daughrity.json', 'data/voice-profiles/kyle-b-pitt.json', 'public/officers/dustin-k-manis/index.html', 'public/officers/luke-a-sumbot/index.html', 'data/voice-profiles/luke-a-sumbot.json', 'public/officers/austin-w-murray/index.html', 'scripts/deduplicate_law2.py', 'data/voice-profiles/sammantha-j-halladay.json', 'public/officers/mckay-a-valadez/index.html', 'records-pending-review/openmhz-reconciliations/law2-2026-10-07-clip-665.json', 'public/officers/spencer-tonga/index.html', 'public/officers/tanner-m-ballamis/index.html', 'public/records/openmhz/afpd-radio-officer-ids.csv', 'transcription-helpers/vocabulary/local-terminology.json', 'data/voice-profiles/jordan-d-mcomie.json', 'public/officers/brandon-k-mason/index.html', 'public/officers/jordan-d-mcomie/index.html', 'data/entities/pages/police-radio-resources.json', 'data/voice-profiles/joshua-m-jensen.json', 'records-pending-review/openmhz-reconciliations/law2-2026-09-11.json', 'data/voice-profiles/cole-g-richardson.json', 'data/voice-profiles/cameron-j-paul.json', 'public/officers/philip-e-valadez/index.html', 'public/officers/mitchell-r-godfrey/index.html', 'public/records/openmhz/officer-associations.json', 'data/voice-profiles/jake-d-laycock.json', 'records-pending-review/openmhz-reconciliations/5922-2026-12-02.json', 'scripts/reorder_law2_chronology.py', 'data/voice-profiles/dustin-r-renter.json', 'public/records/openmhz/law-2-index.json'}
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
