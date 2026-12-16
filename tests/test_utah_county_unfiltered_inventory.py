import importlib.util
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from utah_county_unfiltered_inventory import summarize, BatchUploader, collection_window, load_request
from unittest.mock import patch

class WindowTests(unittest.TestCase):
    def test_half_days_and_dst(self):
        for day, duration in [('2026-12-08',12),('2026-03-08',11),('2026-11-01',13)]:
            from datetime import datetime
            first=collection_window({'date':day,'window':'first-half'})
            second=collection_window({'date':day,'window':'second-half'})
            self.assertEqual(first['endUtc'],second['startUtc'])
            self.assertEqual((datetime.fromisoformat(first['endUtc'])-datetime.fromisoformat(first['startUtc'])).total_seconds(),duration*3600)
        self.assertEqual(collection_window({'date':'2026-11-01','start_hour':1})['startUtc'],'2026-11-01T07:00:00.000Z')

    def test_invalid_windows(self):
        for options in [{'window':'bad'},{'start_hour':True},{'start_hour':'1.5'},{'start_hour':-1},{'start_hour':24},{'end_hour':25},{'start_hour':12,'end_hour':12},{'window':'first-half','start_hour':13},{'window':'second-half','start_hour':8}]:
            with self.assertRaises(ValueError):
                collection_window({'date':'2026-12-08',**options})
        with self.assertRaises(ValueError):
            collection_window({'date':'2026-03-08','start_hour':2})

    def test_dispatch_overrides_saved_date_and_window(self):
        import json
        with patch('pathlib.Path.read_text',return_value=json.dumps({'date':'2026-12-08','id':'original'})),patch.dict('os.environ',{'COLLECTION_DATE':'2026-12-14','COLLECTION_WINDOW':'second-half','COLLECTION_START_HOUR':'18','COLLECTION_END_HOUR':''},clear=True):
            request=load_request()
        self.assertEqual(request['date'],'2026-12-14')
        self.assertEqual(request['id'],'afpd-unfiltered-2026-12-14')
        self.assertEqual(collection_window(request)['startHour'],18)

    def test_complete_window_is_not_a_complete_day(self):
        request={'date':'2026-12-08','window':'second-half','known_county_groups':[],'watch_radio_ids':['14590027']}
        window=collection_window(request)
        call={'_id':'a','talkgroupNum':63468,'time':window['startUtc'],'srcList':[{'src':14590027}]}
        raw={'date':request['date'],'system':'dcfems','talkgroup':None,'collectionWindow':window,'calls':[call]}
        summary={'status':'complete','olderBoundaryReached':True,'newerBoundaryReached':True,'collectionWindow':window}
        report=summarize(raw,request,summary)
        self.assertEqual(report['coverage'],'complete')
        self.assertFalse(report['full_day_coverage'])
        self.assertEqual(report['talkgroups'][0]['watch_id_calls'],1)
        with self.assertRaises(ValueError): summarize(raw,{**request,'window':'full-day'},summary)
        raw['calls']=[{**call,'time':window['endUtc']}]
        with self.assertRaises(ValueError): summarize(raw,request,summary)

    def test_full_day_publisher_rejects_hour_windows(self):
        from utah_county_openmhz import normalize
        window=collection_window({'date':'2026-12-08','window':'second-half'})
        with self.assertRaisesRegex(ValueError,'cannot be published'):
            normalize({'collectionWindow':window},{},'2026-12-08',6001)

    def test_wrapper_passes_hours_and_isolates_complete_slice_in_r2(self):
        self.check_wrapper()

    def test_single_group_wrapper_uses_filtered_browser_and_same_hour_boundaries(self):
        self.check_wrapper(6001)

    def check_wrapper(self, target=None):
        import json
        from utah_county_unfiltered_inventory import main
        request={'id':'test-request','date':'2026-12-08','window':'second-half','start_hour':18,'talkgroup':target,'known_county_groups':[],'watch_radio_ids':['14590027']}
        window=collection_window(request)
        saved={}
        commands=[]
        class FinishedCollector:
            returncode=0
            def __init__(self,command):
                commands.append(command)
                tmp=next(arg.split('=',1)[1] for arg in command if arg.startswith('--output='))
                folder=Path(tmp,request['date'],'hours-18-24')
                folder.mkdir(parents=True)
                raw={'date':request['date'],'system':'dcfems','talkgroup':target,'collectionWindow':window,'calls':[]}
                summary={'status':'complete','count':0,'olderBoundaryReached':True,'newerBoundaryReached':True,'collectionWindow':window}
                (folder/'calls.json').write_text(json.dumps(raw))
                (folder/'summary.json').write_text(json.dumps(summary))
            def poll(self): return 0
        def write(client,key,value,etag): saved[key]=value
        with patch('utah_county_unfiltered_inventory.load_request',return_value=request),patch('utah_county_unfiltered_inventory.archive.client',return_value=object()),patch('utah_county_unfiltered_inventory.archive.read_json',return_value=(None,None)),patch('utah_county_unfiltered_inventory.archive.write_json',side_effect=write),patch('utah_county_unfiltered_inventory.subprocess.Popen',FinishedCollector),patch.dict('os.environ',{'GITHUB_RUN_ID':'123','GITHUB_RUN_ATTEMPT':'1'},clear=True),patch('builtins.print'):
            main()
        self.assertIn('--start-hour=18',commands[0])
        self.assertIn('--end-hour=24',commands[0])
        if target is None:
            self.assertIn('--all-talkgroups',commands[0])
        else:
            self.assertIn('--talkgroup='+str(target),commands[0])
            self.assertNotIn('--all-talkgroups',commands[0])
        base='investigations/test-request/windows/18-24'
        self.assertEqual(saved[base+'/runs/123-1/status.json']['coverage'],'complete')
        self.assertFalse(saved[base+'/runs/123-1/status.json']['full_day_coverage'])
        self.assertIn(base+'/latest-run.json',saved)
        self.assertNotIn('investigations/test-request/latest-run.json',saved)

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
