import pathlib,sys,unittest,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'scripts'))
import selected_sol_reconcile as x
class Tests(unittest.TestCase):
 def request(self):
  return dict(start_date='2026-11-01',end_date='2026-11-30',talkgroups=[6001],radio_prefixes=['1459'],limit=400,neighbors=2,budget_microdollars=0,mode='prepare_only')
 def test_dates_and_budget(self):
  q=self.request();self.assertEqual(len(x.validate(q)),30)
  with self.assertRaises(ValueError):x.validate(dict(q,mode='paid'))
  with self.assertRaises(ValueError):x.validate(dict(q,budget_microdollars=15000001))
 def test_selection(self):
  calls=[dict(id=str(i),epoch=i*10,radio_ids=['14590001'] if i==3 else ['904123']) for i in range(7)]
  self.assertEqual(set(x.select_indices(calls,self.request())),{1,2,3,4,5})
 def test_text_isolation(self):
  c=dict(id='x',date='2026-11-01',talkgroup=6001,epoch=0,radio_ids=['14590001'],passes={m:{'text':'hello'} for m in x.old.PASS_NAMES},neighbors=[{'id':'n','passes':{'original':'DO NOT INJECT THIS'}}],references=[],examples=[],spelling_options=[],context_c={'radio_candidates':[]})
  p=json.dumps(x.v3.payload(c,'transcript',800));self.assertNotIn('DO NOT INJECT THIS',p);self.assertNotIn('14590001',p)
  self.assertIn('DO NOT INJECT THIS',json.dumps(x.v3.payload(c,'association_c',1400)))

 def test_historical_citations(self):
  import selected_sol_refinements as y
  def radio(rid,eid,clip):
   return {'radio_id':rid,'candidates':[{'earlier':[{'evidence_id':eid,'clip_ids':[clip]}],'later':[],'same_day':[]}]}
  c={'id':'target','radio_ids':['14590001'],'neighbors':[{'id':'next','radio_ids':['14590002']}],'context_c':{'radio_candidates':[radio('14590001','e1','past1'),radio('14590002','e2','past2')]}}
  a={'radio_id':'14590001','clip_ids':['target','past1'],'association_evidence_ids':['e1']}
  self.assertEqual(y.validate_citations(c,a)['invalid_clip_ids'],[])
  self.assertEqual(y.validate_citations(c,a)['accepted_historical_clip_ids'],['past1'])
  a['clip_ids']+=['past2'];self.assertEqual(y.validate_citations(c,a)['invalid_clip_ids'],['past2'])
  a['association_evidence_ids']=['e2'];self.assertEqual(y.validate_citations(c,a)['invalid_association_evidence_ids'],['e2'])
  self.assertIn('past1',y.validate_citations(c,a)['invalid_clip_ids'])
 def test_target_hints_and_isolation(self):
  import selected_sol_refinements as y
  c=dict(id='x',date='2026-11-01',talkgroup=6001,epoch=0,radio_ids=['14590001'],passes={m:{'text':'5 day 46, Advantage Point','low_confidence':False} for m in x.old.PASS_NAMES},neighbors=[{'id':'n','passes':{'original':'NOT IN TARGET'}}],references=[{'name':'Vantage Point','spoken_forms':[],'category':'location'}],examples=[],spelling_options=[],context_c={'radio_candidates':[]})
  h=y.target_hints(c);self.assertTrue(any('5J46' in v['possible_spellings'] for v in h['callsign_spellings']))
  self.assertTrue(any(v['spelling']=='Vantage Point' for v in h['raw_supported_reference_spellings']))
  p=json.dumps(y.payload(c,'transcript',800));self.assertNotIn('NOT IN TARGET',p);self.assertNotIn('14590001',p)
 def test_low_confidence_and_missing_markers(self):
  import selected_sol_refinements as y
  c={'passes':{m:{'text':'You','low_confidence':True} for m in x.old.PASS_NAMES}}
  a={'transcript':'You','review_transcript':'You','needs_review':False}
  y.apply_transcript(c,a);self.assertEqual(a['review_transcript'],'[unclear: You]');self.assertTrue(a['needs_review'])
  self.assertEqual(a['quality_audit']['before']['review_transcript'],'You')
  c={'passes':{m:{'text':'Thanks for watching!' if m=='original' else '','low_confidence':True} for m in x.old.PASS_NAMES}}
  a={'transcript':'Thanks for watching!','review_transcript':'Thanks for watching!','needs_review':False}
  y.apply_transcript(c,a);self.assertEqual(a['transcript'],'[unclear]')
  c={'passes':{m:{'text':'something else','low_confidence':False} for m in x.old.PASS_NAMES}}
  a={'transcript':'something else','review_transcript':'something else','needs_review':True}
  y.apply_transcript(c,a);self.assertEqual(a['review_transcript'],'[unclear: something else]')


 def test_discovery_alternatives_displayed_and_searchable(self):
  import selected_sol_refinements as y
  c={'passes':{'original':{'text':"I'm talking about a holiday."},'filtered':{'text':"I'm talking about Halladay."},'context':{'text':"I'm talking about a holiday."}}}
  a={'transcript':"I'm talking about a holiday.",'review_transcript':"I'm talking about [unclear: a holiday].",'needs_review':False,'alternative_groups':[{'primary':'a holiday','category':'name','options':[{'wording':'Halladay','source_pass':'filtered','source_text':'Halladay'},{'wording':'unsupported person','source_pass':'filtered','source_text':'not present'}]}]}
  y.apply_discovery(c,a);self.assertEqual(a['transcript'],"I'm talking about a holiday.")
  self.assertIn('[unclear: a holiday / Halladay]',a['discovery_transcript'])
  self.assertEqual(a['searchable_alternatives'],['Halladay']);self.assertIn('Halladay',a['search_text']);self.assertTrue(a['needs_review'])
  self.assertEqual(len(a['alternative_audit']['rejected']),1)
 def test_discovery_multiple_options_and_repeat_anchor(self):
  import selected_sol_refinements as y
  c={'passes':{'original':{'text':'Copy. Copy.'},'filtered':{'text':'Sorry. Copy.'},'context':{'text':'Happy. Copy.'}}}
  a={'transcript':'Copy. Copy.','review_transcript':'Copy. Copy.','needs_review':False,'alternative_groups':[{'primary':'Copy','category':'wording','options':[{'wording':'Sorry','source_pass':'filtered','source_text':'Sorry'},{'wording':'Happy','source_pass':'context','source_text':'Happy'},{'wording':'Copy!','source_pass':'original','source_text':'Copy'}]}]}
  y.apply_discovery(c,a);self.assertEqual(a['searchable_alternatives'],['Sorry','Happy'])
  self.assertIn('[alternatives for "Copy": Sorry / Happy]',a['discovery_transcript'])
 def test_discovery_format_and_target_only(self):
  import selected_sol_refinements as y
  c=dict(id='x',date='2026-11-01',talkgroup=6001,epoch=0,radio_ids=['14590001'],passes={m:{'text':'5 day 46, Advantage Point','low_confidence':False} for m in x.old.PASS_NAMES},neighbors=[{'id':'n','passes':{'original':'NOT IN TARGET'}}],references=[],examples=[],spelling_options=[],context_c={'radio_candidates':[]})
  p=y.payload(c,'transcript',1200);self.assertIn('alternative_groups',p['text']['format']['schema']['required'])
  self.assertNotIn('NOT IN TARGET',json.dumps(p));self.assertNotIn('14590001',json.dumps(p))

 def test_holdout_parameters(self):
  q=dict(self.request(),talkgroups=[5922,6001,6036],holdout_origin='53126312739-1',cross_limit=200)
  self.assertEqual(len(x.validate(q)),30)
  with self.assertRaises(ValueError):x.validate(dict(q,cross_limit=199))
  self.assertFalse(x.selects({'id':'x','radio_ids':['14590002']},dict(q,radio_ids_exact=['14590001'])))
 def test_v4_beeps_and_radio_codes(self):
  import selected_sol_refinements as y
  c={'passes':{m:{'text':'Beep beep beep'} for m in x.old.PASS_NAMES}}
  a={'transcript':'[unclear]','review_transcript':'[unclear]','needs_review':True}
  y.apply_transcript(c,a);self.assertEqual(a['transcript'],'[beeps]')
  c={'passes':{m:{'text':'10 for you too.'} for m in x.old.PASS_NAMES}}
  a={'transcript':'10 for you too.','review_transcript':'10 for you too.','needs_review':False}
  y.apply_discovery(c,a);self.assertEqual(a['transcript'],'10 for you too.')
  self.assertIn('10-4',a['searchable_alternatives'])
 def test_v4_automatic_disagreement(self):
  import selected_sol_refinements as y
  c={'passes':{'original':{'text':'See if he tried.'},'context':{'text':'See if you tried.'},'filtered':{'text':'See if you tried.'}}}
  a={'transcript':'See if he tried.','review_transcript':'See if he tried.','needs_review':False}
  y.apply_discovery(c,a);self.assertEqual(a['transcript'],'See if he tried.')
  self.assertIn('you',a['searchable_alternatives'])
  self.assertEqual(a['alternative_groups'][0]['options'][0]['strength'],'supporting')

 def test_v5_weak_reference_not_searchable(self):
  import selected_sol_refinements as y
  c={'passes':{m:{'text':'Give it ten minutes and see.'} for m in x.old.PASS_NAMES},'references':[{'name':'Dustin Manis','spoken_forms':['Manis'],'category':'officer'}]}
  a={'transcript':'Give it ten minutes and see.','review_transcript':'Give it ten minutes and see.','needs_review':False}
  y.apply_discovery(c,a);self.assertNotIn('Manis',a['search_text'])
 def test_v5_code_context_and_thousands(self):
  import selected_sol_refinements as y
  self.assertEqual(y.radio_code_hints('Clearance code for that call, apartment 108.', 'original'),[])
  self.assertTrue(y.passage('36,000 West','36000 West'))
  self.assertTrue(any(o['spelling']=='10-42' for o in y.radio_code_hints('15J11 going 1042','original')))
 def test_v5_numeric_citations_are_not_canonical(self):
  import selected_sol_refinements as y
  c={'id':'target','radio_ids':['14590001'],'neighbors':[],'context_c':{'radio_candidates':[{'radio_id':'14590001','candidates':[{'earlier':[{'evidence_id':'law2-e','source_clip_number':943,'evidence_clip_number':944}],'later':[],'same_day':[]}]}]}}
  a={'radio_id':'14590001','clip_ids':['target','943','945'],'association_evidence_ids':['law2-e']}
  audit=y.validate_citations(c,a)
  self.assertEqual(audit['invalid_clip_ids'],['945'])
  self.assertEqual(audit['historical_clip_number_refs'][0]['canonical_clip_id'],None)
 def test_exclude_prior_cohorts(self):
  q=dict(self.request(),talkgroups=[5922,6001,6036],holdout_origin='53126312739-1',exclude_runs=['53177263288-1'],cross_limit=200)
  self.assertEqual(len(x.validate(q)),30)
  with self.assertRaises(ValueError):x.validate(dict(q,exclude_runs=['53126312739-1']))
  with self.assertRaises(ValueError):x.validate(dict(q,exclude_runs=['invalid']))
if __name__=='__main__':unittest.main()

