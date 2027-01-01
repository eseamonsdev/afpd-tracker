import unittest,sys,json
sys.path.insert(0,'scripts')
import association_reconcile_v3 as v
class Tests(unittest.TestCase):
    def case(self):
        return {'id':'target','date':'2026-07-01','talkgroup':5922,'epoch':1,'radio_ids':['123456'],'passes':{'original':{'text':'raw target'}} ,'references':[],'examples':[],'spelling_options':[{'spelling':'Candidate'}],'neighbors':[{'id':'neighbor','radio_ids':['234'],'passes':{'original':'NEIGHBOR_SENTINEL'}}],'context_b':{'radio_candidates':[]},'context_c':{'radio_candidates':[]}}
    def test_transcription_isolation(self):
        p=v.payload(self.case(),'transcript',800)
        s=json.dumps(p);self.assertNotIn('NEIGHBOR_SENTINEL',s);self.assertNotIn('123456',s);self.assertIn('Candidate',s)
    def test_no_neighbor_in_b(self):
        self.assertNotIn('NEIGHBOR_SENTINEL',json.dumps(v.payload(self.case(),'association_b',1400)))
    def test_neighbor_in_c(self):
        self.assertIn('NEIGHBOR_SENTINEL',json.dumps(v.payload(self.case(),'association_c',1400)))
    def test_budget(self):
        self.assertEqual(v.CAP,4750000);self.assertEqual(v.CAP//v.LANES*v.LANES,v.CAP)
