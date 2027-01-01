import copy, importlib.util, pathlib, sys, unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'scripts'))
import consolidate_county_passes as c
class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.sig='a'*64; self.sha='b'*64
        self.base='dcfems/5922/2026-12-24/'
        self.key=self.base+'transcription/'+self.sig+'/clip1.json'
        self.call={'id':'clip1','epoch':1,'sha256':self.sha,'size_bytes':42,'original_filename':'clip.m4a','transcript':'human-reviewed text','validated':True,'reconciled':True,'association':{'status':'confirmed'}}
        self.rec={'call_id':'clip1','epoch':1,'settings_sha256':self.sig,'audio':{'call_id':'clip1','epoch':1,'sha256':self.sha,'size_bytes':42,'verified':True,'bucket':c.archive.BUCKET,'key':self.base+'clip.m4a'},'passes':{'original':{'text':'raw one'},'filtered':{'text':''}}}
    def test_partial_and_later_completion_preserve_fields(self):
        before=copy.deepcopy(self.call)
        self.call.update(c.pass_fields(self.call,self.rec,self.sig,self.key))
        self.assertFalse(self.call['transcript_passes_complete'])
        self.rec['passes']['context']={'text':'raw three'}
        self.call.update(c.pass_fields(self.call,self.rec,self.sig,self.key))
        self.assertTrue(self.call['transcript_passes_complete'])
        self.assertEqual({k:self.call[k] for k in before},before)
        self.assertEqual(self.call['transcript_passes']['filtered'],'')
        self.assertEqual(c.pass_fields(self.call,self.rec,self.sig,self.key)['transcript_passes'],self.call['transcript_passes'])
    def test_wrong_audio_rejected(self):
        self.rec['audio']['sha256']='c'*64
        with self.assertRaises(ValueError):c.pass_fields(self.call,self.rec,self.sig,self.key)
    def test_conflicting_pass_rejected(self):
        self.call.update(c.pass_fields(self.call,self.rec,self.sig,self.key))
        self.rec['passes']['original']['text']='changed'
        with self.assertRaises(ValueError):c.pass_fields(self.call,self.rec,self.sig,self.key)
    def test_other_config_rejected(self):
        self.call.update(c.pass_fields(self.call,self.rec,self.sig,self.key))
        self.call['transcript_passes_settings_sha256']='c'*64
        with self.assertRaises(ValueError):c.pass_fields(self.call,self.rec,self.sig,self.key)
    def test_apply_verified_and_dry_run_no_write(self):
        root='transcription-runs/test-run'
        doc={'system':'dcfems','date':'2026-12-24','talkgroup':5922,'calls':[copy.deepcopy(self.call)]}
        docs={self.base+'calls.json':doc,root+'/inputs/5922/2026-12-24.json':doc,self.key:self.rec}
        class S3:
            def get_paginator(inner,_):return inner
            def paginate(inner,**kw):return [{'Contents':[{'Key':self.key}]}]
        def read(_,key):return copy.deepcopy(docs.get(key)), 'etag'
        def write(_,key,data,etag):
            self.assertEqual(etag,'etag');docs[key]=copy.deepcopy(data)
        with patch.object(c.archive,'read_json',read),patch.object(c.archive,'write_json',write):
            c.one_day(S3(),root,'2026-12-24',5922,self.sig,False)
            self.assertNotIn('transcript_passes',docs[self.base+'calls.json']['calls'][0])
            c.one_day(S3(),root,'2026-12-24',5922,self.sig,True)
            out=docs[self.base+'calls.json']['calls'][0]
            self.assertEqual(out['transcript'],'human-reviewed text')
            self.assertEqual(out['transcript_passes']['original'],'raw one')
            self.assertTrue(out['validated'])
if __name__=='__main__':unittest.main()
