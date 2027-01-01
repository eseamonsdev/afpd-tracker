import sys, pathlib, unittest, json, io
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'scripts'))
import contextual_radio_reconcile_v2 as m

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
        self.assertEqual(m.select_associations(case,[dict(row,archive_date='2026-09-13')],set())[0]['relationship'],'later')
        self.assertEqual(m.select_associations(case,[row],set())[0]['name_or_callsign_forms'][0]['form'],'5J42')
    def test_blind_payload_and_strict_separation(self):
        c={'id':'target','date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},
           'neighbors':[{'offset_seconds':1,'passes':{'original':'NEIGHBOR WORDING'},'id':'n','radio_ids':['456']}],
           'references':[{'name':'candidate'}],'associations':[{'officer':'HISTORICAL IDENTITY'}],'examples':[{'date':'2026-09-10','verified_text':'different-day demonstration'}],
           'transcript':'SECRET GOLD','gold':'SECRET GOLD','checkpoint':{'path':'secret'}}
        tr=m.model_input(c,'transcription');assoc=m.model_input(c,'association')
        self.assertNotIn('SECRET GOLD',str(tr));self.assertNotIn('SECRET GOLD',str(assoc))
        self.assertNotIn('NEIGHBOR WORDING',str(tr));self.assertNotIn('HISTORICAL IDENTITY',str(tr))
        self.assertIn('NEIGHBOR WORDING',str(assoc));self.assertIn('HISTORICAL IDENTITY',str(assoc))
        self.assertIn('different-day demonstration',str(tr));self.assertNotIn('different-day demonstration',str(assoc))
    def test_reference_retrieval_does_not_use_neighbor_words(self):
        case={'passes':{k:{'text':'please copy'} for k in m.PASS_NAMES},'neighbors':[{'passes':{'original':'Canyon View'}}]}
        cat={'entries':[{'id':'other','category':'park','name':'Canyon View'}]}
        self.assertEqual(m.select_references(case,cat,{'entries':[]}),[])
    def test_phonetic_matching_general(self):
        self.assertGreaterEqual(m.phonetic_score('Clark','Clarke'),.68)
    def test_historical_conflicts_and_role_boundary(self):
        case={'radio_ids':['123'],'date':'2026-09-12'}
        row={'radio_id':'123','officer_name':'A','source_status':'Confirmed','archive_date':'2026-09-01','talkgroup_number':6001,'reviewed':1,'evidence_id':'e1','source':[],'clips':[{'clip_id':'x'}]}
        newer=dict(row,officer_name='B',archive_date='2026-10-01',evidence_id='e2',clips=[{'clip_id':'y'}])
        got=m.select_associations(case,[row,newer],set())
        self.assertEqual({r['relationship'] for r in got},{'earlier','later'})
        self.assertEqual({r['officer'] for r in got},{'A','B'})
        self.assertEqual([r['evidence_id'] for r in m.select_associations(case,[row,newer],{'x'})],['e2'])
    def test_paid_reservation_covers_input_and_output(self):
        c={'id':'target','date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],
           'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},'neighbors':[],
           'references':[{'name':'candidate'}],'associations':[],'examples':[]}
        for context in ('transcription','association'):
            body=m.encode(m.model_payload(c,m.SOL_MODEL,context,1200))
            expected=((len(body)+m.FRAMING_TOKEN_RESERVE)*5+1)//2+1200*10
            self.assertEqual(m.estimated_request_microdollars(c,context,1200),expected)
        self.assertEqual(m.usage_microdollars({'input_tokens':4000,'output_tokens':500}),13000)
    def test_official_count_reservation_and_identical_request(self):
        c={'id':'target','date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],
           'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},'neighbors':[],
           'references':[],'associations':[],'examples':[]}
        def fake_open(req,timeout):
            self.assertTrue(req.full_url.endswith('/responses/input_tokens'))
            body=json.loads(req.data)
            self.assertEqual(set(body),{'model','input','reasoning','text'})
            return io.BytesIO(b'{"input_tokens":100}')
        with patch.dict(m.os.environ,{'OPENAI_API_KEY':'test'}),patch.object(m,'urlopen',side_effect=fake_open):
            counted=m.count_case(c,650)
        restored=json.loads(m.encode(c))  # R2 round-trip sorts all nested keys
        for mode,res in counted.items():
            self.assertEqual(res['payload_sha256'],m.hashlib.sha256(m.encode(m.model_payload(restored,m.SOL_MODEL,mode,650))).hexdigest())
            self.assertEqual(res['reserved_microdollars'],7390)
            self.assertEqual(res['payload_sha256'],m.hashlib.sha256(m.encode(m.model_payload(c,m.SOL_MODEL,mode,650))).hexdigest())
        with patch.dict(m.os.environ,{'OPENAI_API_KEY':'test'}),patch.object(m,'urlopen') as never:
            with self.assertRaises(ValueError):m.ask_model(c,m.SOL_MODEL,'transcription',650)
            never.assert_not_called()
    def test_resize_preserves_counted_input_and_worst_cost(self):
        c={'id':'t','date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],
           'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},'neighbors':[],'references':[],'associations':[],'examples':[]}
        payload=m.model_payload(c,m.SOL_MODEL,'association',650)
        c['request_reservations']={'association':{'counted_input_tokens':100,'input_token_margin':256,'max_output_tokens':650,
            'payload_sha256':m.hashlib.sha256(m.encode(payload)).hexdigest(),'reserved_microdollars':7390}}
        reserve=m.resized_reservation(c,'association',1600)
        self.assertEqual(reserve['reserved_microdollars'],16890)
        self.assertEqual(m.worst_usage_cost({'input_tokens':100,'output_tokens':200},reserve),2250)
        self.assertEqual(m.worst_usage_cost({},reserve),16890)
        with self.assertRaises(RuntimeError):m.worst_usage_cost({'input_tokens':100,'output_tokens':1601},reserve)
        c['passes']['original']['text']='changed'
        with self.assertRaises(ValueError):m.resized_reservation(c,'association',1600)
    def test_resume_reuses_transcript_and_accounts_failed_association(self):
        c={'id':'t','date':'2026-09-12','talkgroup':6001,'epoch':123,'radio_ids':['123'],'cohort':'new_holdout','audio_sha256':'a'*64,
           'passes':{k:{'text':'raw'} for k in m.PASS_NAMES},'neighbors':[],'references':[],'associations':[],'examples':[]}
        c['request_reservations']={mode:{'counted_input_tokens':100,'input_token_margin':256,'max_output_tokens':650,
            'payload_sha256':m.hashlib.sha256(m.encode(m.model_payload(c,m.SOL_MODEL,mode,650))).hexdigest(),'reserved_microdollars':7390}
            for mode in ('transcription','association')}
        src=m.run_root(m.RESUME_SOURCE)
        objects={src+'plan.json':{'authorized_cost_microdollars':4750000,'model':m.SOL_MODEL,'selected':1,'lanes':1},
            src+'gold.json':{'t':{'audio_sha256':'a'*64,'text':'raw'}},src+'input-0.json':[c],
            src+'claims/t.json':{'id':'t'},src+'partial/t-transcription.json':{'prompt_sha256':c['request_reservations']['transcription']['payload_sha256'],'usage':{'input_tokens':100,'output_tokens':200}}}
        def put(_,k,v):objects[k]=v
        with patch.object(m,'get',side_effect=lambda _,k:objects[k]),patch.object(m,'optional_get',side_effect=lambda _,k:objects.get(k)),patch.object(m,'put',side_effect=put),patch.object(m,'git',return_value='test'):
            plan=m.resume_prep(None,'new/',{'model':m.SOL_MODEL,'sample_size':1,'budget_microdollars':4750000,'association_max_output_tokens':1600})
        self.assertEqual(plan['reused_transcripts'],1)
        self.assertEqual(plan['paid_requests'],1)
        self.assertEqual(plan['prior_upper_cost_microdollars'],9640)
        self.assertEqual(sum(plan['lane_budgets_microdollars'])+plan['prior_upper_cost_microdollars'],4750000)
        self.assertEqual(objects['new/input-0.json'][0]['request_reservations']['association']['max_output_tokens'],1600)
        self.assertIn('new/partial/t-transcription.json',objects)
    def test_word_errors(self):
        self.assertEqual(m.edit_distance(m.tokens('on my way'),m.tokens('on the list')),2)
if __name__=='__main__':unittest.main()
