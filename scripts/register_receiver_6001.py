#!/usr/bin/env python3
"""Register verified receiver archive calls in the staging editor's JSON index.

Preserve existing IDs, transcripts, validation, and audio references. Missing
audio stays unavailable on newly added days; existing days retain their
original unavailable calls without inserting new metadata-only entries. An
ambiguous canonical filename is not duplicated.
"""
import collections
import datetime
import json
from pathlib import Path
import re
from radio_config import archive_path
from r2_audio import stored_audio

START = datetime.date(2026, 6, 30)
END = datetime.date(2026, 9, 30)


def read(path):
    return json.loads(path.read_text())


def ids(c):
    return list(dict.fromkeys(str(v) for v in (c.get('radio_ids') or []) +
        [s.get('src') for s in (c.get('srcList') or [])]
        if re.fullmatch('[1-9][0-9]*', str(v)) and str(v) != '1'))


def merge(src, old, folder):
    day = src['date']
    assert src['talkgroup'] == 6001 and src['count'] == len(src['calls'])
    if old:
        assert old['date'] == day and old.get('talkgroup', 6001) == 6001 and old['count'] == len(old['calls'])
    original = {c['original_filename']: c for c in (old or {}).get('calls', [])}
    if len(original) != len((old or {}).get('calls', [])):
        raise ValueError('Duplicate existing archive filename')
    merged = dict(original)
    stats = collections.Counter(old=len(original))
    # Verified recordings win over unverified duplicate-timestamp sidecars.
    for c in sorted(src['calls'], key=lambda c: (c['epoch'], not stored_audio(c, folder))):
        name = c['original_filename']
        o = merged.get(name)
        if o is not None:
            if name in original and (c.get('existing_openmhz_call_id') == o['id'] or c['id'] == o.get('receiver_source_id')):
                if c.get('sha256') and o.get('sha256') and c['sha256'] != o['sha256']:
                    raise ValueError('Existing audio hash conflict: ' + name)
                new_ids = [v for v in ids(c) if v not in ids(o)]
                stats['ids_added'] += len(new_ids)
                positions = list(o.get('srcList') or [])
                seen = {str(v.get('src')) for v in positions}
                for v in c.get('srcList') or []:
                    if str(v.get('src')) not in seen:
                        positions.append(v)
                        seen.add(str(v.get('src')))
                merged[name] = {**o, 'radio_ids': list(dict.fromkeys(ids(o)+ids(c))),
                                'srcList': positions, 'frequency_hz': o.get('frequency_hz') if o.get('frequency_hz') is not None else c.get('frequency_hz'),
                                'emergency': o.get('emergency') if o.get('emergency') is not None else c.get('emergency'),
                                'receiver_source_id': c['id'], 'receiver_metadata_path': c['source_metadata_path'], 'radio_metadata_status': 'available' if ids(o)+ids(c) else o.get('radio_metadata_status')}
            else:
                stats['withheld'] += 1
            continue
        # Admin editor accepts only URL-safe IDs; retain original receiver ID separately.
        n = {k:v for k,v in c.items() if k != 'trunk_recorder'}
        n.update(id=c['id'].replace('trunk-recorder:', 'trunk-recorder-', 1), receiver_source_id=c['id'],
                 radio_ids=ids(c), validated=False, transcript=None, original_transcript=None)
        ok = stored_audio(c, folder)
        n['audio_downloaded'] = ok
        if not ok:
            if old is not None:
                stats['metadata_only_omitted'] += 1
                continue
            n['audio_status'] = 'unavailable'
            n['playback_url'] = '/records/openmhz/place-holder-audio.m4a'
            stats['metadata_only'] += 1
        else:
            stats['new_verified'] += 1
        merged[name] = n
    calls = sorted(merged.values(),key=lambda c:c['epoch'])
    if len({c['id'] for c in calls}) != len(calls):
        raise ValueError('Duplicate stable clip ID')
    for c in calls:
        if not re.fullmatch(r'[\w.-]{1,150}', c['id']):
            raise ValueError('Invalid editor clip ID')
    a = {**(old or src), 'schema_version':1, 'system':'dcfems', 'talkgroup':6001, 'count':len(calls), 'source_call_count':max(src.get('source_call_count') or 0,(old or {}).get('source_call_count') or 0,len(calls)),
         'calls':calls,'coverage': (old or {}).get('coverage', 'unknown'),
         'receiver_coverage_note':'Supplemental Trunk Recorder metadata does not independently establish complete reception. Prior OpenMHz inventory coverage remains unchanged.',
         'enableTranscription':(old or {}).get('enableTranscription',False)}
    if not old:
        a['coverage_note'] = 'Receiver-only archive; full-day OpenMHz inventory coverage is not independently verified.'
        a['collection'] = {'method':'Trunk Recorder archive import','verified_r2_audio_count':stats['new_verified']}
    return a, stats


def write(path, archive):
    path.parent.mkdir(parents=True, exist_ok=True)
    head = json.dumps({k:v for k,v in archive.items() if k!='calls'},ensure_ascii=False,indent=2)
    content = head[:-2]+',\n  "calls": [\n'+',\n'.join('    '+json.dumps(c,ensure_ascii=False,separators=(',',':')) for c in archive['calls'])+'\n  ]\n}\n'
    assert json.loads(content)==archive
    path.write_text(content)


def main(root=Path.cwd()):
    index_path=root/'public/records/openmhz/index.json'
    index=read(index_path)
    entries={e['date']:e for e in index['days']}
    totals=collections.Counter()
    dates={}
    day=START
    while day<=END:
        date=day.isoformat()
        folder=archive_path(root,date,6001)
        path=folder/'calls.json'
        src=read(root/'records-pending-review/openmhz-metadata/car-to-car'/date/'calls.json')
        old=read(path) if path.exists() else None
        a,stats=merge(src,old,folder.name)
        dates[date]=dict(stats)
        totals.update(stats)
        write(path,a)
        e=entries.setdefault(date,{'date':date,'folder':folder.name})
        e['count']=a['count']
        day+=datetime.timedelta(days=1)
    # No clip is silently lost; counts reflect the verified recovery plan.
    assert totals['old']==7169, totals
    assert totals['new_verified']==22296 and totals['metadata_only']==0 and totals['metadata_only_omitted']==405 and totals['withheld']==1, totals
    index['days']=sorted(entries.values(),key=lambda e:e['date'],reverse=True)
    index_path.write_text(json.dumps(index,ensure_ascii=False,indent=2)+'\n')
    report=root/'records-pending-review/receiver-6001-registration-summary.json'
    report.write_text(json.dumps({'totals':dict(totals),'days':dates},indent=2)+'\n')
    print('REGISTERED',json.dumps(dict(totals)))


if __name__=='__main__':
    main()
