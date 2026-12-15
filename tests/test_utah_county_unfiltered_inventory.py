import importlib.util
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from utah_county_unfiltered_inventory import summarize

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
if __name__=='__main__':
    unittest.main()
