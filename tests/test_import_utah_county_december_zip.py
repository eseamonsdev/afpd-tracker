import hashlib
import importlib.util
import io
import json
import os
from unittest.mock import patch
import pathlib
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone

ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('month_zip',ROOT/'scripts/import_utah_county_december_zip.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class S3Error(Exception):
    def __init__(self,code):
        self.response={'Error':{'Code':code}}


class S3:
    def __init__(self,data):self.objects={m.ZIP_KEY:data}
    def head_object(self,Key,**kwargs):
        if Key not in self.objects:raise S3Error('NoSuchKey')
        data=self.objects[Key]
        return {'ContentLength':len(data),'ETag':'"'+m.ZIP_ETAG+'"' if Key==m.ZIP_KEY else self.etag(data)}
    def etag(self,data):return '"'+hashlib.sha256(data).hexdigest()+'"'
    def get_object(self,Key,Range=None,**kwargs):
        if Key not in self.objects:raise S3Error('NoSuchKey')
        data=self.objects[Key];etag=self.etag(data)
        if Range:
            a,b=map(int,Range[6:].split('-'));data=data[a:b+1]
        return {'Body':io.BytesIO(data),'ETag':etag}
    def put_object(self,Key,Body,IfNoneMatch=None,IfMatch=None,**kwargs):
        if IfNoneMatch=='*' and Key in self.objects:raise S3Error('PreconditionFailed')
        if IfMatch and (Key not in self.objects or self.etag(self.objects[Key])!=IfMatch):raise S3Error('PreconditionFailed')
        self.objects[Key]=Body
        return {'ETag':self.etag(Body)}
    def get_paginator(self,name):return self
    def paginate(self,Prefix,**kwargs):
        yield {'Contents':[{'Key':k} for k in self.objects if k.startswith(Prefix)]}


class ImportTests(unittest.TestCase):
    def setUp(self):self.size,self.etag=m.ZIP_SIZE,m.ZIP_ETAG
    def tearDown(self):m.ZIP_SIZE,m.ZIP_ETAG=self.size,self.etag
    def test_streamed_import_preserves_existing_text_missing_audio_and_orphan_audio(self):
        epoch=int(datetime(2026,12,1,18,tzinfo=timezone.utc).timestamp())
        stem=lambda delta:f'12/1/6010-{epoch+delta}_771231250.0-call_{delta}'
        audio=b'\x00\x00\x00\x18ftypM4A '+b'audio'*50
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr(stem(0)+'.m4a',audio)
            z.writestr(stem(0)+'.json',json.dumps({'talkgroup':6010,'short_name':'dcfems','call_length':2,'srcList':[{'src':14590001}]}))
            z.writestr(stem(1)+'.json',json.dumps({'talkgroup':6010,'short_name':'dcfems','call_length':0,'encrypted':1,'srcList':[]}))
            z.writestr(stem(2)+'.m4a',audio+b'orphan')
        source=buffer.getvalue();m.ZIP_SIZE=len(source);m.ZIP_ETAG='test-source'
        s=S3(source)
        day_key='dcfems/6010/2026-12-01/calls.json'
        original={'id':'existing','epoch':epoch-1,'transcript':'User corrected wording.','human_validated':True,'note':'Preserve this.'}
        s.objects[day_key]=json.dumps({'system':'dcfems','talkgroup':6010,'date':'2026-12-01','agency':'Lehi','talkgroup_name':'Lehi','calls':[original]}).encode()
        m.import_raw_day(s,'1')
        day=json.loads(s.objects[day_key]);self.assertEqual(day['count'],4)
        self.assertEqual(next(c for c in day['calls'] if c['id']=='existing'),original)
        self.assertEqual(sum(c.get('audio_status')=='downloaded' for c in day['calls']),2)
        self.assertEqual(sum(c.get('audio_status')=='unavailable' for c in day['calls']),1)
        self.assertEqual(sum(c.get('source_metadata_missing',False) for c in day['calls']),1)
        self.assertEqual(s.objects[m.ZIP_KEY],source)
        before=dict(s.objects);m.import_raw_day(s,'1');self.assertEqual(before,s.objects)
        s.objects['utah-county-site-month-zips/12-import-plan.json']=json.dumps({'days':{'1':{'json':2,'m4a':2}}}).encode()
        # Legacy manifest is missing labels; keep the known index labels.
        day.pop('agency');day.pop('talkgroup_name')
        s.objects[day_key]=json.dumps(day).encode()
        s.objects['index.json']=json.dumps({'days':[{'metadata_key':day_key,'agency':'Lehi Police','talkgroup_name':'Lehi dispatch'}]}).encode()
        with patch.dict(os.environ,{'GITHUB_RUN_ID':'42'}):
            m.prepare_verification(s)
            with self.assertRaises(ValueError):m.finalize_shards(s)
            for shard in range(m.VERIFY_SHARDS):m.verify_shard(s,shard)
            m.finalize_shards(s)
        final=json.loads(s.objects['utah-county-site-month-zips/12-import-report.json'])
        self.assertEqual(final['manifests'][0]['agency'],'Lehi Police')
        self.assertEqual(final['manifests'][0]['talkgroup_name'],'Lehi dispatch')
        self.assertEqual(final['state'],'complete');self.assertEqual(final['counters']['audio_verified'],2)
        self.assertEqual(json.loads(s.objects['index.json'])['days'][0]['count'],4)
    def test_empty_source_files_are_unavailable_and_finalize(self):
        epoch=int(datetime(2026,12,21,18,tzinfo=timezone.utc).timestamp())
        stem=lambda i:f'12/21/5923-{epoch+i}_771231250.0-call_{i}'
        audio=b'\x00\x00\x00\x18ftypM4A '+b'audio'*30
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:
            z.writestr(stem(0)+'.json',b'')
            z.writestr(stem(0)+'.m4a',b'')
            z.writestr(stem(1)+'.json',b'')
            z.writestr(stem(2)+'.json',b'{')
            z.writestr(stem(2)+'.m4a',audio)
            z.writestr(stem(3)+'.m4a',b'')
        source=b.getvalue();m.ZIP_SIZE=len(source);m.ZIP_ETAG='test-source'
        s=S3(source)
        m.import_raw_day(s,'21')
        day=json.loads(s.objects['dcfems/5923/2026-12-21/calls.json'])
        self.assertEqual(day['count'],4)
        self.assertEqual(sum(c.get('audio_status')=='unavailable' for c in day['calls']),3)
        self.assertEqual(sum(c.get('audio_status')=='downloaded' for c in day['calls']),1)
        self.assertEqual(sum(c.get('source_metadata_invalid',False) for c in day['calls']),3)
        self.assertEqual(sum(c.get('source_audio_empty',False) for c in day['calls']),2)
        s.objects['utah-county-site-month-zips/12-import-plan.json']=json.dumps({'days':{'21':{'json':3,'m4a':3}}}).encode()
        day.pop('agency');day.pop('talkgroup_name')
        s.objects['dcfems/5923/2026-12-21/calls.json']=json.dumps(day).encode()
        m.finalize_import(s)
        final=json.loads(s.objects['utah-county-site-month-zips/12-import-report.json'])
        self.assertEqual(final['manifests'][0]['agency'],'Unidentified')
        self.assertEqual(final['manifests'][0]['talkgroup_name'],'Talkgroup 5923')
        self.assertEqual(final['counters']['audio_verified'],1)
        self.assertEqual(final['counters']['audio_empty'],2)
        self.assertEqual(s.objects[m.ZIP_KEY],source)
    def test_wav_members_excluded_even_with_matching_metadata(self):
        epoch=int(datetime(2026,12,30,18,tzinfo=timezone.utc).timestamp())
        stem=f'12/30/3701-{epoch}_772718750.0-call_1'
        m4a=b'\x00\x00\x00\x18ftypM4A '+b'other'
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:
            z.writestr(stem+'.json',json.dumps({'talkgroup':3701,'srcList':[]}))
            z.writestr(stem+'.wav',b'original WAV')
            z.writestr(stem+'.m4a',m4a)
            stem2=stem.replace('call_1','call_2')
            z.writestr(stem2+'.json',json.dumps({'talkgroup':3701,'srcList':[]}))
            z.writestr(stem2+'.wav',b'original WAV')
        source=b.getvalue();m.ZIP_SIZE=len(source);m.ZIP_ETAG='test-source'
        s=S3(source);m.import_raw_day(s,'30')
        d=json.loads(s.objects['dcfems/3701/2026-12-30/calls.json'])
        self.assertEqual(d['count'],2)
        self.assertEqual(sum(c['audio_status']=='downloaded' for c in d['calls']),1)
        self.assertFalse(any(k.endswith('.wav') for k in s.objects))
        self.assertEqual(s.objects[m.ZIP_KEY],source)
        s.objects['utah-county-site-month-zips/12-import-plan.json']=json.dumps({'days':{'30':{'json':2,'m4a':1,'wav':2}}}).encode()
        m.finalize_import(s)
        final=json.loads(s.objects['utah-county-site-month-zips/12-import-report.json'])
        self.assertEqual(final['counters']['wav_excluded'],2)
        self.assertEqual(final['counters']['audio_verified'],1)
    def test_audio_conflict_never_overwrites_existing_bytes(self):
        info={'talkgroup':6010,'day':'2026-12-01','original_filename':'sample.m4a'}
        s=S3(b'zip');s.objects['dcfems/6010/2026-12-01/sample.m4a']=b'older-recording'
        saved=m.upload_audio(s,info,b'new-recording')
        self.assertEqual(s.objects['dcfems/6010/2026-12-01/sample.m4a'],b'older-recording')
        self.assertTrue(saved['conflict_preserved']);self.assertTrue(saved['verified'])
    def test_cached_reader_crc_and_traversal_rejection(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('safe.json',b'hello'*1000)
        data=b.getvalue();s=S3(data)
        r=m.S3ZipReader(s,len(data),block_size=31)
        with zipfile.ZipFile(r) as z:self.assertEqual(z.read('safe.json'),b'hello'*1000)
        self.assertLessEqual(len(r.cache),3)
        with self.assertRaises(ValueError):m.validate_entries([zipfile.ZipInfo('../unsafe')])


if __name__=='__main__':unittest.main()
