import importlib.util
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from utah_county_unfiltered_inventory import summarize, BatchUploader

class InventoryTests(unittest.TestCase):
    def test_unknown_groups_and_exact_ids(self):
        request={'date':'2026-12-09','known_county_groups':[6001],'watch_radio_ids':['14590027']}
        raw={'date':request['date'],'system':'dcfems','talkgroup':None,'calls':[
            {'_id':'a','talkgroupNum':6001,'time':'2026-12-09T12:00:00Z','srcList':[{'src':14590027}]},
            {'_id':'b','talkgroupNum':63767,'time':'2026-12-09T12:01:00Z','srcList':[{'src':145900270}]},
            {'_id':'c','talkgroupNum':63767,'time':'2026-12-09T12:02:00Z','srcList':[{'src':14590027}]}]}
        report=summarize(raw,request)
        self.assertEqual(report['coverage'],'incomplete')
        self.assertEqual(report['distinct_talkgroups'],2)
        self.assertEqual(report['additional_talkgroups'],1)
        self.assertEqual(report['talkgroups'][1]['watch_id_calls'],1)
        self.assertEqual(report['talkgroups'][1]['calls'],2)
        partial=summarize(raw,request,{'status':'complete','olderBoundaryReached':True,'newerBoundaryReached':False})
        self.assertEqual(partial['coverage'],'incomplete')
        complete=summarize(raw,request,{'status':'complete','olderBoundaryReached':True,'newerBoundaryReached':True})
        self.assertEqual(complete['coverage'],'complete')
        raw['calls'].append(raw['calls'][0])
        with self.assertRaises(ValueError): summarize(raw,request)
    def test_filtered_source_cannot_be_counted_as_whole_feed(self):
        with self.assertRaises(ValueError):
            summarize({'date':'2026-12-09','system':'dcfems','talkgroup':6001,'calls':[]},
                      {'date':'2026-12-09'})
class BatchTests(unittest.TestCase):
    def setUp(self):
        self.objects={}
        def put(name,value):
            self.assertNotIn(name,self.objects)
            self.objects[name]=value
        self.uploader=BatchUploader(put,batch_size=2)

    def raw(self,*calls):
        return {'date':'2026-12-09','system':'dcfems','talkgroup':None,'calls':list(calls)}

    def test_incremental_batches_and_cumulative_progress(self):
        a,b,c,d=({'_id':x} for x in 'abcd')
        self.assertEqual(self.uploader.upload(self.raw(a,b,c)),3)
        self.assertEqual([o['count'] for o in self.objects.values()],[2,1])
        self.assertEqual(self.uploader.upload(self.raw(c,b,a)),0)
        self.assertEqual(self.uploader.upload(self.raw(d,c,b,a)),1)
        self.assertEqual(self.uploader.progress()['unique_uploaded_calls'],4)
        self.assertEqual(self.uploader.progress()['batch_count'],3)
        self.assertEqual(self.objects['batches/batch-000003.json']['calls'],[d])

    def test_changed_call_is_upserted_not_silently_dropped(self):
        self.uploader.upload(self.raw({'_id':'a','len':2}))
        self.uploader.upload(self.raw({'_id':'a','len':3}))
        self.assertEqual(self.uploader.progress()['unique_uploaded_calls'],1)
        self.assertEqual(self.objects['batches/batch-000002.json']['calls'],[{'_id':'a','len':3}])

    def test_invalid_snapshot_is_rejected(self):
        a={'_id':'a'}
        self.uploader.upload(self.raw(a))
        with self.assertRaises(ValueError): self.uploader.upload(self.raw())
        with self.assertRaises(ValueError): self.uploader.upload(self.raw(a,a))

    def test_failed_batch_not_counted_as_uploaded(self):
        def fail(name,value): raise RuntimeError('upload failed')
        uploader=BatchUploader(fail)
        with self.assertRaises(RuntimeError): uploader.upload(self.raw({'_id':'a'}))
        self.assertEqual(uploader.progress()['unique_uploaded_calls'],0)
        self.assertEqual(uploader.progress()['batch_count'],0)

if __name__=='__main__':
    unittest.main()
