#!/usr/bin/env python3
"""Prepare a staging-only Law 2 catalog deduplication and evidence migration."""
import argparse,collections,copy,gzip,json,re,shutil,sqlite3,subprocess,sys
from pathlib import Path
from import_receiver_5922 import write_manifest
from reorder_law2_chronology import Remapper,DATE,quote,talkgroup

def merge_source_metadata(target,source):
    """Retain the canonical recording and reviewed text; keep the recorder provenance."""
    target['radio_ids']=list(dict.fromkeys(str(x) for x in (target.get('radio_ids') or [])+(source.get('radio_ids') or [])))
    entries=list(target.get('srcList') or []);seen={str(x.get('src')) for x in entries}
    for entry in source.get('srcList') or []:
        if str(entry.get('src')) not in seen:entries.append(copy.deepcopy(entry));seen.add(str(entry.get('src')))
    target['srcList']=entries
    if target['radio_ids']:target['radio_metadata_status']='available'
    reference={'bucket':'afpd-private-media','metadata_key':source.get('source_metadata_path'),
               'audio_key':source.get('source_audio_key'),'id':source['id']}
    if reference not in target.setdefault('receiver_sources',[]):target['receiver_sources'].append(reference)

def canonicalize(calls,aliases):
    by_id={c['id']:c for c in calls};kept=copy.deepcopy([c for c in calls if c['id'] not in aliases]);targets={c['id']:c for c in kept}
    for duplicate,canonical in aliases.items():
        if duplicate not in by_id:continue
        source=by_id[duplicate];target=targets[canonical]
        if not duplicate.startswith('trunk-recorder-5922-') or canonical.startswith('trunk-recorder-5922-'):
            raise ValueError('Only supplemental copies can be removed')
        if source.get('transcript') or source.get('original_transcript') or source.get('validated') or source.get('reviewer'):
            raise ValueError('Supplemental recording has transcript/review data; reconcile it before deduplication')
        merge_source_metadata(target,source)
    return sorted(kept,key=lambda c:(c['epoch'],c['original_filename'],c['id']))

def repair_single_clip_labels(value,day=None,tg=None,selection=None):
    """Resolve descriptive single-clip labels from their structured selection first."""
    if isinstance(value,list):return [repair_single_clip_labels(x,day,tg,selection) for x in value]
    if not isinstance(value,dict):return value
    day=value.get('date',value.get('archive_date',day));tg=talkgroup(value.get('talkgroup',value.get('talkgroup_number',tg)))
    selected=value.get('clips')
    if isinstance(selected,list) and len(selected)==1 and type(selected[0])==int:selection=selected[0]
    elif isinstance(selected,list) and selected:selection=None
    owner=value.get('owner_confirmation_evidence')
    if isinstance(owner,dict) and type(owner.get('clip'))==int:selection=owner['clip']
    out={}
    for key,item in value.items():
        if tg==5922 and selection and key in {'source_label','label'} and isinstance(item,str):
            item=re.sub(r'(?i)(\bclip\s*#?\s*)\d+',lambda m:m[1]+str(selection),item,count=1)
        out[key]=repair_single_clip_labels(item,key if DATE.fullmatch(key) else day,tg,selection)
    return out

def prepare(root,backup,plan_path,work):
    work.mkdir(parents=True,exist_ok=True);plan=json.loads(plan_path.read_text());aliases={r['duplicate_id']:r['canonical_id'] for r in plan}
    assert len(aliases)==len(plan)
    con=sqlite3.connect(backup);con.row_factory=sqlite3.Row
    old_rows={r['id']:dict(r) for r in con.execute('SELECT * FROM radio_clips WHERE talkgroup_number=5922')}
    for row in plan:
        a,b=old_rows[row['duplicate_id']],old_rows[row['canonical_id']]
        assert a['archive_date']==b['archive_date']==row['date']
        assert a['transcript'] is None and a['original_transcript'] is None and a['transcript_validated']==0 and a['reviewer'] is None
        if not row.get('variant'):assert a['audio_sha256']==b['audio_sha256']==row['sha256']
    alias_json=json.dumps(list(aliases))
    # No reviewed evidence or excerpt is discarded. Future callers must explicitly reconcile any selected alias.
    for table in ['radio_association_evidence_clips','radio_excerpt_clips']:
        assert con.execute('SELECT count(*) FROM '+table+' WHERE clip_id IN(SELECT value FROM json_each(?))',(alias_json,)).fetchone()[0]==0
    days={};stats={};changed=[];filename_aliases={};call_updates=[]
    for path in sorted((root/'public/records/openmhz').glob('openmhz-afpd-law-2-*/calls.json')):
        doc=json.loads(path.read_text());before=doc['calls'];local={c['id']:aliases[c['id']] for c in before if c['id'] in aliases}
        if not local:continue
        kept=canonicalize(before,local);positions={c['id']:i for i,c in enumerate(kept,1)};originals={c['id']:c for c in before}
        rows=[]
        for n,c in enumerate(before,1):
            canonical=local.get(c['id'],c['id']);rows.append({'id':c['id'],'filename':c['original_filename'],'old':n,'new':positions[canonical]})
            assert old_rows[c['id']]['clip_number']==n
            if c['id'] in local:filename_aliases[c['original_filename']]=originals[canonical]['original_filename']
        day=doc['date'];days[day]=rows
        # Rehearse identity/text preservation for every retained recording.
        for c in kept:
            old=originals[c['id']]
            for key in ['id','epoch','original_filename','transcript','original_transcript','validated','reviewer','audio_storage','sha256','size_bytes','audio_duration_seconds']:
                assert c.get(key)==old.get(key),(c['id'],key)
        doc['calls']=kept;doc['count']=len(kept);doc['source_call_count']=len(kept)
        doc['download_failure_count']=sum(c.get('audio_status')=='unavailable' for c in kept)
        doc.setdefault('receiver_import',{})['receiver_clips']=sum(c['id'].startswith('trunk-recorder-5922-') for c in kept)
        doc['receiver_import']['duplicate_audio_entries_removed']=len(local)
        doc['receiver_coverage_note']='Available uploaded Law 2 receiver recordings are merged chronologically. Byte-identical timestamp-offset copies are represented once, using the existing recording identity and retaining original recorder filenames in receiver_sources. Differing recordings require separate review. Reception completeness is not established.'
        if 'collection' in doc:doc['collection']['verified_r2_audio_count']=sum(c.get('audio_storage',{}).get('verified') is True for c in kept)
        write_manifest(path,doc);changed.append(path.relative_to(root).as_posix())
        stats[day]={'clips':len(kept),'duplicate_entries_removed':len(local),'renumbered_retained_clips':sum(positions[c['id']]!=i for i,c in enumerate(before,1) if c['id'] not in local)}
    mapper=Remapper(days,aliases,filename_aliases)
    sys.path.insert(0,str(root/'db'));from evidence_from_db import rows_from_db,snapshot_from_rows
    snapshot='data/db-evidenence-associations.json'
    (root/snapshot).write_text(json.dumps(snapshot_from_rows(rows_from_db(con)),ensure_ascii=False,indent=2)+'\n')
    reference_files=[]
    for relative in subprocess.check_output(['git','ls-files','*.json'],cwd=root).decode().splitlines():
        path=root/relative
        if path.name in {'calls.json','receiver-5922-import-summary.json','receiver-5922-publish-request.json','law-2-chronology-summary.json'} or path.stat().st_size>30000000:continue
        try:doc=json.loads(path.read_text())
        except ValueError:continue
        day=(DATE.search(relative) or [None])[0];tg=5922 if re.search(r'(?:5922/|5922-|law2-|law-2)',relative) else None
        repaired=repair_single_clip_labels(doc,day,tg)
        updated=mapper.walk(repaired,day,tg,relative)
        if updated!=doc:path.write_text(json.dumps(updated,ensure_ascii=False,indent=2)+'\n');reference_files.append(relative);changed.append(relative)
    for relative in subprocess.check_output(['git','ls-files','*.md','*.txt','*.njk'],cwd=root).decode().splitlines():
        if re.search(r'law-2-transcript-\d{4}|transcription-work',relative):continue
        path=root/relative
        try:original=path.read_text()
        except UnicodeError:continue
        day=(DATE.search(relative) or [None])[0];tg=5922 if re.search(r'5922|law-2|law2',relative) else None
        updated=''.join(mapper.text(line,day,tg,relative) for line in original.splitlines(keepends=True))
        if updated!=original:path.write_text(updated);changed.append(relative)
    assert not mapper.unresolved,mapper.unresolved[:10]
    # Stage the complete old->new mapping, including supplemental aliases, before modifying clips.
    sql=['CREATE TABLE IF NOT EXISTS _law2_dedupe_map(id TEXT PRIMARY KEY,canonical_id TEXT NOT NULL,archive_date TEXT NOT NULL,old_number INTEGER NOT NULL,new_number INTEGER NOT NULL,audio_sha256 TEXT);','DELETE FROM _law2_dedupe_map;',
         'CREATE TABLE IF NOT EXISTS _law2_dedupe_guard(ok INTEGER NOT NULL CHECK(ok=1));','DELETE FROM _law2_dedupe_guard;']
    mapping=[{'id':r['id'],'canonical_id':aliases.get(r['id'],r['id']),'date':day,'old':r['old'],'new':r['new'],'sha':old_rows[r['id']]['audio_sha256']} for day,rows in days.items() for r in rows]
    for i in range(0,len(mapping),350):
        payload=json.dumps(mapping[i:i+350],separators=(',',':'))
        sql.append("INSERT INTO _law2_dedupe_map SELECT json_extract(value,'$.id'),json_extract(value,'$.canonical_id'),json_extract(value,'$.date'),json_extract(value,'$.old'),json_extract(value,'$.new'),json_extract(value,'$.sha') FROM json_each("+quote(payload)+');')
    sql.append("INSERT INTO _law2_dedupe_guard SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM _law2_dedupe_map m LEFT JOIN radio_clips c ON c.id=m.id WHERE c.id IS NULL OR c.talkgroup_number!=5922 OR c.archive_date!=m.archive_date OR c.clip_number!=m.old_number OR c.audio_sha256 IS NOT m.audio_sha256) THEN 1 ELSE 0 END;")
    sql.append("INSERT INTO _law2_dedupe_guard SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM radio_clips c JOIN _law2_dedupe_map m ON m.id=c.id WHERE m.id!=m.canonical_id AND (c.transcript IS NOT NULL OR c.original_transcript IS NOT NULL OR c.transcript_validated!=0 OR c.reviewer IS NOT NULL OR EXISTS(SELECT 1 FROM radio_association_evidence_clips e WHERE e.clip_id=c.id) OR EXISTS(SELECT 1 FROM radio_excerpt_clips e WHERE e.clip_id=c.id))) THEN 1 ELSE 0 END;")
    updates=[];guards=[];counts=collections.Counter()
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns=[dict(r) for r in con.execute('PRAGMA table_info('+name+')')];json_cols=[r['name'] for r in columns if r['name'].endswith('_json')];pk=[r['name'] for r in columns if r['pk']]
        if not json_cols or not pk:continue
        for row in con.execute('SELECT * FROM '+name).fetchall():
            for col in json_cols:
                if not row[col]:continue
                try:doc=json.loads(row[col])
                except ValueError:continue
                day=row['archive_date'] if 'archive_date' in row.keys() else None;tg=row['talkgroup_number'] if 'talkgroup_number' in row.keys() else None
                updated=mapper.walk(repair_single_clip_labels(doc,day,tg),day,tg,name+':'+str(row[pk[0]]))
                if updated==doc:continue
                where=' AND '.join(k+'='+quote(row[k]) for k in pk);value=json.dumps(updated,ensure_ascii=False,separators=(',',':'))
                guards.append('INSERT INTO _law2_dedupe_guard SELECT CASE WHEN EXISTS(SELECT 1 FROM '+name+' WHERE '+where+' AND '+col+' IS '+quote(row[col])+') THEN 1 ELSE 0 END;')
                updates.append('UPDATE '+name+' SET '+col+'='+quote(value)+' WHERE '+where+';');counts[name]+=1
    assert not mapper.unresolved,mapper.unresolved[:10]
    sql+=guards
    sql.append('INSERT OR IGNORE INTO radio_clip_radio_ids(clip_id,radio_id,source_position) SELECT m.canonical_id,r.radio_id,r.source_position FROM radio_clip_radio_ids r JOIN _law2_dedupe_map m ON m.id=r.clip_id WHERE m.id!=m.canonical_id;')
    sql.append('DELETE FROM radio_clip_radio_ids WHERE clip_id IN(SELECT id FROM _law2_dedupe_map WHERE id!=canonical_id);')
    sql.append('DELETE FROM radio_clips WHERE id IN(SELECT id FROM _law2_dedupe_map WHERE id!=canonical_id);')
    sql.append('UPDATE radio_clips SET clip_number=clip_number+1000000 WHERE id IN(SELECT id FROM _law2_dedupe_map WHERE id=canonical_id);')
    sql.append('UPDATE radio_clips SET clip_number=(SELECT new_number FROM _law2_dedupe_map m WHERE m.id=radio_clips.id) WHERE id IN(SELECT id FROM _law2_dedupe_map WHERE id=canonical_id);')
    sql+=updates
    sql.append('UPDATE radio_association_evidence_clips SET position=(SELECT c.clip_number FROM radio_clips c WHERE c.id=clip_id) WHERE clip_id IN(SELECT canonical_id FROM _law2_dedupe_map);')
    sql.append('UPDATE radio_association_evidence SET revision=revision+1 WHERE talkgroup_number=5922 AND archive_date IN(SELECT DISTINCT archive_date FROM _law2_dedupe_map);')
    for day,entry in stats.items():sql.append('UPDATE radio_archive_days SET clip_count='+str(entry['clips'])+',source_call_count='+str(entry['clips'])+" WHERE system='dcfems' AND talkgroup_number=5922 AND archive_date="+quote(day)+';')
    sql+=['DELETE FROM _law2_dedupe_map;','DELETE FROM _law2_dedupe_guard;']
    (work/'migration.sql').write_text('\n'.join(sql)+'\n')
    shutil.copyfile(backup,work/'after.sqlite');after=sqlite3.connect(work/'after.sqlite');after.row_factory=sqlite3.Row;after.execute('PRAGMA synchronous=OFF');after.execute('PRAGMA foreign_keys=ON');after.executescript('\n'.join(sql))
    assert not after.execute('PRAGMA foreign_key_check').fetchall()
    final_count=after.execute('SELECT count(*) FROM radio_clips WHERE talkgroup_number=5922').fetchone()[0]
    assert final_count==len(old_rows)-len(aliases)
    assert after.execute('SELECT sum(transcript_validated) FROM radio_clips WHERE talkgroup_number=5922').fetchone()[0]==con.execute('SELECT sum(transcript_validated) FROM radio_clips WHERE talkgroup_number=5922').fetchone()[0]
    for row in after.execute('SELECT * FROM radio_clips'):
        before=con.execute('SELECT * FROM radio_clips WHERE id=?',(row['id'],)).fetchone()
        assert all(row[k]==before[k] for k in row.keys() if k!='clip_number'),row['id']
    for table,cols in [('radio_association_evidence_clips','evidence_id,clip_id,speaker_confirmed'),('radio_association_evidence','id,reviewed,correction_notes'),('radio_excerpt_clips','*')]:
        assert [tuple(r) for r in con.execute('SELECT '+cols+' FROM '+table+' ORDER BY 1,2')]==[tuple(r) for r in after.execute('SELECT '+cols+' FROM '+table+' ORDER BY 1,2')],table
    for day,entry in stats.items():
        assert after.execute('SELECT count(*) FROM radio_clips WHERE talkgroup_number=5922 AND archive_date=?',(day,)).fetchone()[0]==entry['clips']
    (root/snapshot).write_text(json.dumps(snapshot_from_rows(rows_from_db(after)),ensure_ascii=False,indent=2)+'\n');changed.append(snapshot)
    (work/'map.json.gz').write_bytes(gzip.compress(json.dumps(days,separators=(',',':')).encode(),mtime=0))
    (work/'changed.json').write_text(json.dumps(sorted(set(changed))))
    report={'talkgroup':5922,'duplicate_entries_removed':len(aliases),'exact_copies_removed':sum(not r.get('variant') for r in plan),'alternate_same_transmission_entries_removed':sum(bool(r.get('variant')) for r in plan),'current_database_clips':final_count,'affected_days':len(days),'days':stats,'json_reference_files_updated':len(reference_files),'database_source_records_updated':dict(counts),'checks':{'original_recording_ids_retained':True,'reviewed_transcripts_and_flags_preserved':True,'evidence_memberships_and_confirmed_speakers_preserved':True,'underlying_audio_unchanged':True,'r2_source_files_retained':True,'foreign_key_check_passed':True}}
    summary=root/'records-pending-review/law-2-deduplication-summary.json';summary.write_text(json.dumps(report,indent=2)+'\n');changed.append(summary.relative_to(root).as_posix());(work/'changed.json').write_text(json.dumps(sorted(set(changed))));(work/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='days'},indent=2),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--backup',type=Path,required=True);p.add_argument('--plan',type=Path,required=True);p.add_argument('--work',type=Path,required=True);args=p.parse_args();prepare(args.root.resolve(),args.backup.resolve(),args.plan.resolve(),args.work.resolve())
