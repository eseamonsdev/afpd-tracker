import sys, pathlib, unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'scripts'))
import contextual_radio_reconcile as m

def candidate():
    return {'id':'x','transcript':'Please meet me at Art Dye Park and let me know if Cole is still waiting there.',
            'transcript_validated':1,'reviewer':'Eric Seamons','audio_verified':1,'audio_sha256':'a'*64,'needs_review':0}
class TestPilot(unittest.TestCase):
    def test_eligibility(self):
        c=candidate();self.assertTrue(m.eligible(c))
        for change in [{'transcript_validated':0},{'reviewer':'AI'},{'transcript':'Copy.'},{'needs_review':1},{'transcript':c['transcript']+' [unclear]'}]:
            self.assertFalse(m.eligible(dict(c,**change)))
        self.assertTrue(m.eligible(dict(c,transcript=c['transcript'].rstrip('.')+'?')))
    def test_matching_identity_requires_all_three_passes(self):
        c={'epoch':123,'sha256':'b'*64};r=dict(c,passes={k:{'text':'hello'} for k in m.PASS_NAMES})
        self.assertTrue(m.complete(r,c))
        self.assertFalse(m.complete(dict(r,sha256='c'*64),c))
        self.assertFalse(m.complete(dict(r,passes={'original':{'text':'hello'}}),c))
    def test_reference_relevance(self):
        case={'passes':{'original':{'text':'meet at art die park'},'filtered':{'text':'meet at Art Dye'},'context':{'text':'Art Dye Park'}},'neighbors':[]}
        cat={'entries':[{'id':'art','category':'park','name':'Art Dye Park','spoken_forms':['Art Dye'],'observed_asr_forms':['art die']},
                        {'id':'other','category':'park','name':'Canyon View'}]}
        self.assertEqual([x['id'] for x in m.select_references(case,cat,{'entries':[]})],['art'])
    def test_associations_dated_and_heldout(self):
        case={'radio_ids':['123'],'date':'2026-09-12'}
        row={'radio_id':'123','officer_name':'Example','source_status':'Confirmed dates only','archive_date':case['date'],'talkgroup_number':6001,'reviewed':1,'evidence_id':'e','source':[{'name_heard':'5J42','status':'confirmed'}],'clips':[{'clip_id':'target'}]}
        self.assertEqual(m.select_associations(case,[row],{'target'}),[])
        self.assertEqual(m.select_associations(case,[dict(row,archive_date='2026-09-13')],set()),[])
        self.assertEqual(m.select_associations(case,[row],set())[0]['name_or_callsign_forms'][0]['form'],'5J42')
    def test_blind_payload_never_includes_test_truth(self):
        c={'date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},
           'neighbors':[{'offset_seconds':1,'text':'neighbor raw','id':'n','transcript':'SECRET GOLD'}],
           'references':[{'name':'candidate'}],'associations':[],'examples':[{'date':'2026-09-10','verified_text':'different-day demonstration'}],
           'transcript':'SECRET GOLD','gold':'SECRET GOLD','checkpoint':{'path':'secret'}}
        plain=m.model_input(c,False);ctx=m.model_input(c,True)
        self.assertNotIn('SECRET GOLD',str(plain));self.assertNotIn('SECRET GOLD',str(ctx))
        self.assertNotIn('reference_candidates',plain);self.assertIn('reference_candidates',ctx)
        self.assertNotIn('different-day demonstration',str(plain));self.assertIn('different-day demonstration',str(ctx))
    def test_paid_reservation_covers_input_and_output(self):
        c={'date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],
           'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},'neighbors':[],
           'references':[{'name':'candidate'}],'associations':[],'examples':[]}
        for context in (False,True):
            body=m.encode(m.model_payload(c,m.SOL_MODEL,context,1200))
            expected=((len(body)+m.FRAMING_TOKEN_RESERVE)*5+1)//2+1200*10
            self.assertEqual(m.estimated_request_microdollars(c,context,1200),expected)
        self.assertEqual(m.usage_microdollars({'input_tokens':4000,'output_tokens':500}),13000)
    def test_word_errors(self):
        self.assertEqual(m.edit_distance(m.tokens('on my way'),m.tokens('on the list')),2)
if __name__=='__main__':unittest.main()
