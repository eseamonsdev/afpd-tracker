#!/usr/bin/env python3
"""Prepare a Law 2 chronology migration, resolving evidence by recording identity."""
import argparse,collections,copy,datetime,gzip,hashlib,json,re,shutil,sqlite3,subprocess,sys
from pathlib import Path
from urllib.parse import parse_qsl,urlencode,urlsplit,urlunsplit
from zoneinfo import ZoneInfo

DATE=re.compile(r'2026-\d{2}-\d{2}')
FILENAME=re.compile(r'dcfems-5922-(\d+)\.m4a')
NUMBER_FIELDS={'clip','clip_number','number'}
NUMBER_LISTS={'clips','cue_clips','evidence_clips','candidate_speaker_clips','name_clips','reply_clips','response_clips'}
VERBATIM={'transcript','original_transcript','current_source_transcript','edited_transcript','original','filtered','context','question','reply','text'}
CLIP_TEXT=re.compile(r'\b(clips?\s*(?:(?:references?|numbers?|numbered)\s*)?:?\s*#?\s*)(\d+(?:(?:\s*[-–]\s*|\s*,\s*(?:and\s+)?|\s+and\s+)\d+)*)',re.I)
URL=re.compile(r'(?:https?://[^\s<>"\)]+)?/police-radio/\?[^\s<>"\)]+')
MONTH_DATE=re.compile(r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(2026)',re.I)

def ranges(numbers):
    numbers=list(dict.fromkeys(numbers));out=[];i=0
    while i<len(numbers):
        j=i
        while j+1<len(numbers) and numbers[j+1]==numbers[j]+1:j+=1
        out.append(str(numbers[i]) if i==j else f'{numbers[i]}-{numbers[j]}');i=j+1
    return ','.join(out)

def expand(value):
    out=[]
    for part in re.split(r'\s*,\s*|\s+and\s+',value):
        part=re.sub(r'^and\s+','',part.strip())
        if not part:continue
        bits=re.split('[-–—]',part)
        if len(bits)==1:out.append(int(bits[0]))
        elif len(bits)==2:
            first,last=map(int,bits)
            if first>last or last-first>10000:raise ValueError('Invalid clip range')
            out.extend(range(first,last+1))
        else:raise ValueError('Invalid clip list')
    return out

def talkgroup(value):
    if isinstance(value,(int,float)):return int(value)
    if isinstance(value,str):
        if value.isdecimal():return int(value)
        if re.search(r'\b5922\b|\bLaw\s*2\b',value,re.I):return 5922
        if re.search(r'\b6001\b|\b6036\b',value):return int(re.search(r'6001|6036',value)[0])
    return None

class Remapper:
    def __init__(self,days,aliases=None,filename_aliases=None):
        self.days=days;self.by_id={};self.by_name={};self.changes=[];self.unresolved=[]
        self.aliases=aliases or {};self.filename_aliases=filename_aliases or {}
        for day,rows in days.items():
            for row in rows:
                self.by_id[row['id']]=(day,row)
                self.by_name[row['filename']]=(day,row)
        self.numbers={d:{r['old']:r['new'] for r in rows} for d,rows in days.items()}

    def number(self,day,n,at):
        if day not in self.numbers:return n
        if type(n)!=int or n not in self.numbers[day]:
            self.unresolved.append({'path':at,'date':day,'number':n});return n
        return self.numbers[day][n]

    def url(self,value):
        def change(match):
            text=match[0];u=urlsplit(text);pairs=parse_qsl(u.query,keep_blank_values=True);q=dict(pairs)
            if q.get('talkgroup')!='5922' or q.get('date') not in self.numbers:return text
            result=[]
            for k,v in pairs:
                if k in {'clips','clip'} and re.fullmatch(r'[\d,\s–—-]+',v):v=ranges([self.number(q['date'],n,'url:'+text) for n in expand(v)])
                result.append((k,v))
            return urlunsplit((u.scheme,u.netloc,u.path,urlencode(result,safe=',-'),u.fragment))
        return URL.sub(change,value)

    def text(self,value,day,tg,at):
        value=self.url(value)
        explicit=MONTH_DATE.search(value)
        if day is None and explicit:
            day=datetime.datetime.strptime(' '.join(explicit.groups()),'%B %d %Y').date().isoformat()
        elif day is None and DATE.search(value) and len(set(DATE.findall(value)))==1:day=DATE.search(value)[0]
        if re.search(r'\bLaw\s*2\b|\b5922\b',value,re.I):tg=5922
        if tg!=5922 or day not in self.numbers:return value
        def change(match):
            try:old=expand(match[2])
            except ValueError:return match[0]
            new=[self.numbers[day].get(n,n) for n in old]
            return match[1]+ranges(new).replace('-', '–').replace(',', ', ')
        value=CLIP_TEXT.sub(change,value)
        return re.sub(r'(?i)(follows up on|replies to|reply to|response to|compared with)(\s+)(\d+)',lambda m:m[1]+m[2]+str(self.numbers[day].get(int(m[3]),int(m[3]))),value)

    def walk(self,value,day=None,tg=None,at='',field=None):
        if isinstance(value,list):return [self.walk(x,day,tg,f'{at}/{i}',field) for i,x in enumerate(value)]
        if isinstance(value,str):
            if field in VERBATIM:return value
            if value in self.aliases:return self.aliases[value]
            if field in {'filename','original_filename'} and value in self.filename_aliases:return self.filename_aliases[value]
            if field and field.endswith('_json'):
                try:parsed=json.loads(value)
                except (ValueError,TypeError):return value
                changed=self.walk(parsed,day,tg,at)
                return json.dumps(changed,ensure_ascii=False,separators=(',',':')) if changed!=parsed else value
            return self.text(value,day,tg,at)
        if not isinstance(value,dict):return value
        out={};day=value.get('date',value.get('archive_date',day))
        own_tg=talkgroup(value.get('talkgroup',value.get('talkgroup_number')))
        if own_tg is not None:tg=own_tg
        anchor=None
        for key in ['call_id','clip_id','id','filename','original_filename']:
            v=value.get(key)
            if not isinstance(v,str):continue
            if v in self.by_id:anchor=self.by_id[v];break
            m=FILENAME.search(v)
            if m and m[0] in self.by_name:anchor=self.by_name[m[0]];break
        if anchor:day=anchor[0];tg=5922
        url_context=None
        for k in ['url','href','source_url']:
            if isinstance(value.get(k),str) and '/police-radio/' in value[k]:
                q=dict(parse_qsl(urlsplit(value[k]).query))
                if q.get('talkgroup')=='5922' and q.get('date'):day=q['date'];tg=5922;url_context=q
        for key,v in value.items():
            child_day=key if DATE.fullmatch(key) else day
            if tg==5922 and day in self.numbers:
                if key in NUMBER_LISTS and isinstance(v,list) and all(type(n)==int for n in v):
                    out[key]=list(dict.fromkeys(self.number(day,n,at+'/'+key) for n in v));continue
                if (key in NUMBER_FIELDS or (key=='report_number' and anchor)) and type(v)==int:
                    out[key]=anchor[1]['new'] if anchor else self.number(day,v,at+'/'+key);continue
                if key=='position' and type(v)==int and anchor:
                    out[key]=anchor[1]['new'];continue
                if key=='index' and type(v)==int and anchor:
                    out[key]=anchor[1]['new'];continue
                if key=='clip_roles' and isinstance(v,dict):
                    out[key]={str(self.number(day,int(n),at+'/'+key)):role for n,role in v.items()};continue
            out[key]=self.walk(v,child_day,tg,at+'/'+key,key)
        if out!=value:self.changes.append(at)
        return out

def quote(value):
    return 'NULL' if value is None else str(value) if isinstance(value,int) else "'"+str(value).replace("'","''")+"'"

def prepare(root,backup,work):
    work.mkdir(parents=True,exist_ok=True);days={};changed=[];manifest_stats={}
    for path in sorted((root/'public/records/openmhz').glob('openmhz-afpd-law-2-*/calls.json')):
        doc=json.loads(path.read_text())
        if 'count' not in doc:continue  # In-progress collector source, outside the registered archive.
        before=doc['calls'];ordered=sorted(before,key=lambda c:(c['epoch'],c['original_filename'],c['id']))
        assert doc['count']==len(before) and len({c['id'] for c in before})==len(before)
        if before==ordered:continue
        positions={c['id']:n for n,c in enumerate(ordered,1)}
        day=doc['date'];days[day]=[{'id':c['id'],'filename':c['original_filename'],'old':n,'new':positions[c['id']]} for n,c in enumerate(before,1)]
        manifest_stats[day]={'clips':len(before),'renumbered':sum(r['old']!=r['new'] for r in days[day])}
        doc['calls']=ordered
        # Per-call metadata stays attached to the same immutable recording ID.
        assert {c['id']:c for c in before}=={c['id']:c for c in ordered}
        sys.path.insert(0,str(root/'scripts'));from import_receiver_5922 import write_manifest
        write_manifest(path,doc);changed.append(path.relative_to(root).as_posix())
    mapper=Remapper(days)
    connection=sqlite3.connect(backup);connection.row_factory=sqlite3.Row
    all_db={r['id']:dict(r) for r in connection.execute('SELECT * FROM radio_clips WHERE talkgroup_number=5922')}
    for day,rows in days.items():
        for r in rows:
            db=all_db[r['id']]
            assert db['clip_number']==r['old'] and db['archive_date']==day and db['original_filename']==r['filename'],r
    # Refresh the editing snapshot from the actual database, including hidden and deleted evidence.
    sys.path.insert(0,str(root/'db'));from evidence_from_db import rows_from_db,snapshot_from_rows
    snapshot='data/db-evidenence-associations.json'
    (root/snapshot).write_text(json.dumps(snapshot_from_rows(rows_from_db(connection)),ensure_ascii=False,indent=2)+'\n')
    tracked=subprocess.check_output(['git','ls-files','*.json'],cwd=root).decode().splitlines()
    reference_files={};text_edits={}
    for relative in tracked:
        path=root/relative
        if path.name in {'calls.json','receiver-5922-import-summary.json','receiver-5922-publish-request.json'}:continue
        if path.stat().st_size>30000000:continue
        try:doc=json.loads(path.read_text())
        except (ValueError,UnicodeError):continue
        initial_day=(DATE.search(relative) or [None])[0]
        initial_tg=5922 if re.search(r'(?:5922/|5922-|law2-|law-2)',relative) else None
        updated=mapper.walk(doc,initial_day,initial_tg,relative)
        if updated!=doc:
            path.write_text(json.dumps(updated,ensure_ascii=False,indent=2)+'\n');changed.append(relative);reference_files[relative]=True
    if snapshot not in changed:changed.append(snapshot)
    # Numeric references in prose files are also resolved where date and talkgroup are explicit.
    for relative in subprocess.check_output(['git','ls-files','*.md','*.txt','*.njk'],cwd=root).decode().splitlines():
        if re.search(r'(?:law-2-transcript-\d{4}|transcription-work|node_modules)',relative):continue
        path=root/relative
        try:original=path.read_text()
        except UnicodeError:continue
        day=(DATE.search(relative) or [None])[0];tg=5922 if re.search(r'5922|law-2|law2',relative) else None
        # Each line carries its own explicit date context; do not infer a date across unrelated paragraphs.
        updated=''.join(mapper.text(line,day,tg,relative) for line in original.splitlines(keepends=True))
        if updated!=original:path.write_text(updated);changed.append(relative);text_edits[relative]=True
    db_updates=[];guards=[];sql=[]
    # A durable private preparation map permits identity checks before remote writes.
    # Large positive staging numbers avoid the UNIQUE day/clip constraint during the permutation.
    sql.append('CREATE TABLE IF NOT EXISTS _law2_chronology_map (id TEXT PRIMARY KEY,archive_date TEXT NOT NULL,old_number INTEGER NOT NULL,new_number INTEGER NOT NULL);')
    sql.append('DELETE FROM _law2_chronology_map;')
    mapping=[{'id':r['id'],'archive_date':day,'old_number':r['old'],'new_number':r['new']} for day,rows in days.items() for r in rows]
    for i in range(0,len(mapping),500):
        payload=json.dumps(mapping[i:i+500],separators=(',',':'))
        sql.append("INSERT INTO _law2_chronology_map SELECT json_extract(value,'$.id'),json_extract(value,'$.archive_date'),json_extract(value,'$.old_number'),json_extract(value,'$.new_number') FROM json_each("+quote(payload)+');')
    sql.append('CREATE TABLE IF NOT EXISTS _law2_chronology_guard (ok INTEGER NOT NULL CHECK(ok=1));')
    sql.append('DELETE FROM _law2_chronology_guard;')
    sql.append("INSERT INTO _law2_chronology_guard SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM _law2_chronology_map m LEFT JOIN radio_clips c ON c.id=m.id WHERE c.id IS NULL OR c.talkgroup_number!=5922 OR c.archive_date!=m.archive_date OR c.clip_number!=m.old_number) THEN 1 ELSE 0 END;")
    json_tables=[]
    for name, in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns=[dict(r) for r in connection.execute('PRAGMA table_info('+name+')')]
        json_columns=[r['name'] for r in columns if r['name'].endswith('_json')]
        pk=[r['name'] for r in columns if r['pk']]
        if not json_columns or not pk:continue
        for row in connection.execute('SELECT * FROM '+name).fetchall():
            for col in json_columns:
                if not row[col]:continue
                try:doc=json.loads(row[col])
                except ValueError:continue
                updated=mapper.walk(doc,row['archive_date'] if 'archive_date' in row.keys() else None,row['talkgroup_number'] if 'talkgroup_number' in row.keys() else None,name+':'+str(row[pk[0]])+':'+col)
                if updated==doc:continue
                new=json.dumps(updated,ensure_ascii=False,separators=(',',':'))
                where=' AND '.join(k+'='+quote(row[k]) for k in pk)
                guards.append('INSERT INTO _law2_chronology_guard SELECT CASE WHEN EXISTS(SELECT 1 FROM '+name+' WHERE '+where+' AND '+col+' IS '+quote(row[col])+') THEN 1 ELSE 0 END;')
                db_updates.append('UPDATE '+name+' SET '+col+'='+quote(new)+' WHERE '+where+';')
                json_tables.append(name)
    sql.extend(guards)
    sql.append('UPDATE radio_clips SET clip_number=clip_number+1000000 WHERE id IN (SELECT id FROM _law2_chronology_map);')
    sql.append('UPDATE radio_clips SET clip_number=(SELECT new_number FROM _law2_chronology_map WHERE id=radio_clips.id) WHERE id IN (SELECT id FROM _law2_chronology_map);')
    sql.extend(db_updates)
    sql.append('UPDATE radio_association_evidence_clips SET position=(SELECT c.clip_number FROM radio_clips c WHERE c.id=clip_id) WHERE clip_id IN (SELECT id FROM _law2_chronology_map);')
    sql.append('UPDATE radio_association_evidence SET revision=revision+1 WHERE talkgroup_number=5922 AND archive_date IN (SELECT DISTINCT archive_date FROM _law2_chronology_map);')
    # The migration map is an implementation detail; current data contains only chronological counts.
    sql.append('DELETE FROM _law2_chronology_map;');sql.append('DELETE FROM _law2_chronology_guard;')
    (work/'migration.sql').write_text('\n'.join(sql)+'\n')
    shutil.copyfile(backup,work/'after.sqlite');after=sqlite3.connect(work/'after.sqlite');after.row_factory=sqlite3.Row;after.execute('PRAGMA synchronous=OFF');after.execute('PRAGMA foreign_keys=ON');after.executescript('\n'.join(sql))
    assert not after.execute('PRAGMA foreign_key_check').fetchall()
    columns=[r['name'] for r in after.execute('PRAGMA table_info(radio_clips)') if r['name']!='clip_number']
    assert list(connection.execute('SELECT '+','.join(columns)+' FROM radio_clips ORDER BY id'))==list(after.execute('SELECT '+','.join(columns)+' FROM radio_clips ORDER BY id'))
    for table in ['radio_clip_radio_ids','radio_excerpt_clips']:
        assert list(connection.execute('SELECT * FROM '+table+' ORDER BY 1,2'))==list(after.execute('SELECT * FROM '+table+' ORDER BY 1,2'))
    before_members=[tuple(r) for r in connection.execute('SELECT evidence_id,clip_id,speaker_confirmed FROM radio_association_evidence_clips ORDER BY 1,2')]
    assert before_members==[tuple(r) for r in after.execute('SELECT evidence_id,clip_id,speaker_confirmed FROM radio_association_evidence_clips ORDER BY 1,2')]
    assert [tuple(r) for r in connection.execute('SELECT id,reviewed,correction_notes FROM radio_association_evidence ORDER BY id')]==[tuple(r) for r in after.execute('SELECT id,reviewed,correction_notes FROM radio_association_evidence ORDER BY id')]
    # Replace the snapshot with the exact post-migration database representation.
    (root/snapshot).write_text(json.dumps(snapshot_from_rows(rows_from_db(after)),ensure_ascii=False,indent=2)+'\n')
    (work/'map.json.gz').write_bytes(gzip.compress(json.dumps(days,separators=(',',':')).encode(),mtime=0))
    (work/'changed.json').write_text(json.dumps(sorted(set(changed))))
    report={'talkgroup':5922,'days':manifest_stats,'changed_days':len(days),'renumbered_clips':sum(x['renumbered'] for x in manifest_stats.values()),'json_reference_files':len(reference_files),'prose_reference_files':len(text_edits),'database_json_updates':dict(collections.Counter(json_tables)),'unresolved':mapper.unresolved}
    (work/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k not in {'days','unresolved'}},indent=2));print('Unresolved:',len(mapper.unresolved))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--backup',type=Path,required=True);p.add_argument('--work',type=Path,required=True);a=p.parse_args();prepare(a.root.resolve(),a.backup.resolve(),a.work.resolve())
