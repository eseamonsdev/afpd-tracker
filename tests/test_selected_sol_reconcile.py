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
if __name__=='__main__':unittest.main()
