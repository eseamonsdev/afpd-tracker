#!/usr/bin/env python3
"""Prepare an incremental staging import; never resets tables or saved reviews."""
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
from import_receiver_5922 import write_manifest

FIELDS = ('id','system','talkgroup_number','archive_date','clip_number','timestamp_utc',
          'original_filename','displayed_seconds','audio_duration_seconds','frequency_hz','emergency',
          'transcript','original_transcript','transcript_validated','needs_review','audio_provider',
          'audio_bucket','audio_key','audio_sha256','audio_size_bytes','audio_verified','audio_downloaded',
          'source_duration_matches','archive_path','reviewer')
AUDIO_FIELDS = ('audio_provider','audio_bucket','audio_key','audio_sha256','audio_size_bytes',
                'audio_verified','audio_downloaded','audio_duration_seconds','source_duration_matches')

def quote(value):
    if value is None:return 'NULL'
    if isinstance(value,(int,float)):return str(value)
    return "'"+str(value).replace("'","''")+"'"

def flag(value):
    return None if value is None else int(bool(value))

def prepare(root, backup, output):
    summary=json.loads((root/'records-pending-review/receiver-5922-import-summary.json').read_text())
    connection=sqlite3.connect(f'file:{backup}?mode=ro',uri=True)
    connection.row_factory=sqlite3.Row
    target=output.with_suffix('.validation.sqlite')
    shutil.copyfile(backup,target)
    validation=sqlite3.connect(target)
    validation.execute('PRAGMA foreign_keys=ON')
    validation.execute('PRAGMA synchronous=OFF')
    lines=["INSERT OR IGNORE INTO radio_talkgroups(system,number,name) VALUES('dcfems',5922,'Law 2 Northeast');"]
    total=new=preserved=0
    for day in sorted(summary['days']):
        path=root/f'public/records/openmhz/openmhz-afpd-law-2-{day}/calls.json'
        data=json.loads(path.read_text())
        relative=path.relative_to(root).as_posix()
        rows={row['id']:row for row in connection.execute('SELECT * FROM radio_clips WHERE talkgroup_number=5922 AND archive_date=?',(day,))}
        if set(rows)-{c['id'] for c in data['calls']}:
            raise ValueError('Staging has clips absent from JSON: '+day)
        day_fields=('system','talkgroup_number','archive_date','archive_path','timezone','start_utc','end_utc_exclusive','clip_count','source_call_count','coverage','coverage_note','collected_through_utc','download_failure_count','player_enabled','transcripts_enabled','extra_json')
        day_values=('dcfems',5922,day,relative,'America/Denver',data.get('start_utc'),data.get('end_utc_exclusive'),len(data['calls']),data.get('source_call_count'),data.get('coverage'),data.get('coverage_note'),data.get('collected_through_utc'),data.get('download_failure_count'),1,int(data.get('enableTranscription') is True),None)
        updates=('archive_path','clip_count','source_call_count','player_enabled')
        lines.append('INSERT INTO radio_archive_days ('+','.join(day_fields)+') VALUES('+','.join(map(quote,day_values))+') ON CONFLICT(system,talkgroup_number,archive_date) DO UPDATE SET '+','.join(f'{f}=excluded.{f}' for f in updates)+';')
        for number,c in enumerate(data['calls'],1):
            total+=1
            previous=rows.get(c['id'])
            if previous:
                if previous['clip_number']!=number or previous['archive_path']!=relative or previous['original_filename']!=c['original_filename']:
                    raise ValueError('Existing staging clip identity/number differs: '+c['id'])
                if previous['transcript'] and previous['transcript'].strip():
                    c['transcript']=previous['transcript']
                    c['validated']=previous['transcript_validated']==1
                    c['original_transcript']=previous['original_transcript']
                    if previous['reviewer']:c['reviewer']=previous['reviewer']
                    preserved+=1
            else:new+=1
            storage=c.get('audio_storage') or {}
            if previous and previous['audio_verified']==1:
                if storage.get('verified') is not True:
                    storage={'provider':previous['audio_provider'],'bucket':previous['audio_bucket'],
                             'key':previous['audio_key'],'sha256':previous['audio_sha256'],
                             'size_bytes':previous['audio_size_bytes'],'verified':True}
                    c.update(audio_storage=storage,sha256=storage['sha256'],size_bytes=storage['size_bytes'],
                             audio_downloaded=bool(previous['audio_downloaded']),
                             audio_duration_seconds=previous['audio_duration_seconds'],
                             source_duration_matches=None if previous['source_duration_matches'] is None else bool(previous['source_duration_matches']))
                    c.pop('audio_status',None)
                    c.pop('playback_url',None)
                elif previous['audio_sha256'] and previous['audio_sha256']!=storage.get('sha256'):
                    raise ValueError('Existing verified staging audio hash differs: '+c['id'])
            values=(c['id'],'dcfems',5922,day,number,c['timestamp_utc'],c.get('original_filename'),c.get('displayed_seconds'),c.get('audio_duration_seconds'),c.get('frequency_hz',c.get('freq')),flag(c.get('emergency')),c.get('transcript'),c.get('original_transcript'),int(c.get('validated') is True),flag(c.get('needs_review')),storage.get('provider'),storage.get('bucket'),storage.get('key'),storage.get('sha256'),storage.get('size_bytes'),flag(storage.get('verified')),flag(c.get('audio_downloaded')),flag(c.get('source_duration_matches')),relative,c.get('reviewer'))
            lines.append('INSERT INTO radio_clips ('+','.join(FIELDS)+') VALUES('+','.join(map(quote,values))+') ON CONFLICT(id) DO UPDATE SET '+','.join(f'{f}=excluded.{f}' for f in AUDIO_FIELDS)+',frequency_hz=COALESCE(radio_clips.frequency_hz,excluded.frequency_hz),emergency=COALESCE(radio_clips.emergency,excluded.emergency);')
            positions={str(s.get('src')):s.get('pos') for s in c.get('srcList') or []}
            for rid in dict.fromkeys(str(v) for v in c.get('radio_ids') or []):
                if not rid.isdecimal() or int(rid)<=1:continue
                lines.append('INSERT OR IGNORE INTO radio_ids(radio_id) VALUES('+quote(rid)+');')
                lines.append('INSERT OR IGNORE INTO radio_clip_radio_ids(clip_id,radio_id,source_position) VALUES('+','.join(map(quote,(c['id'],rid,positions.get(rid))))+');')
        write_manifest(path,data)
    sql='\n'.join(lines)+'\n'
    validation.executescript('BEGIN;\n'+sql+'\nCOMMIT;')
    violations=validation.execute('PRAGMA foreign_key_check').fetchall()
    if violations:raise ValueError('Foreign key violations: '+str(violations[:3]))
    for day in summary['days']:
        count=validation.execute('SELECT count(*) FROM radio_clips WHERE talkgroup_number=5922 AND archive_date=?',(day,)).fetchone()[0]
        actual=json.loads((root/f'public/records/openmhz/openmhz-afpd-law-2-{day}/calls.json').read_text())['count']
        if count!=actual:raise ValueError('Staging count validation mismatch: '+day)
    output.write_text(sql)
    result={'days':len(summary['days']),'clips':total,'new_database_clips':new,'saved_database_transcripts_preserved':preserved,'statements':len(lines),'sql_bytes':len(sql.encode())}
    output.with_suffix('.summary.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result),flush=True)
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path.cwd())
    parser.add_argument('--backup',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    prepare(args.root.resolve(),args.backup.resolve(),args.output.resolve())
