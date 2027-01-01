import copy, pathlib, sys, unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'scripts'))
import apply_selected_sol_results as a
class ApplySelectedSolTests(unittest.TestCase):
    def test_protect_existing_and_verified(self):
        for x in ({'validated':True},{'reconciled':True},{'transcript':'old'},{'transcript_verified':'Yes'},{'human_validated':True}):
            self.assertTrue(a.protected(x))
        self.assertFalse(a.protected({'transcript_passes':{'original':'raw'}}))
    def test_discovery_display_and_fields(self):
        row={'case':{'id':'clip'},'results':{'transcript':{'status':'completed','result':{'transcript':'main','discovery_transcript':'main [or alternate]','search_text':'main alternate','phonetic_leads':[{'wording':'possible name'}],'needs_review':False}},'association_c':{'result':{'candidates':[{'invalid_radio_id':True},{'name':'possible'}]}}}}
        fields=a.build_fields(row,'run')
        self.assertEqual(fields['reconciliation_primary'],'main')
        self.assertIn('alternate',fields['transcript'])
        self.assertIn('Optional phonetic search leads, unverified: possible name',fields['transcript'])
        self.assertIn('possible name',fields['reconciliation_search_text'])
        self.assertEqual(len(fields['reconciliation_association_candidates']),1)
        self.assertFalse(fields['validated'])
        self.assertNotIn('transcript_passes',fields)
    def test_incomplete_not_applied(self):
        with self.assertRaises(ValueError):a.build_fields({'case':{},'results':{'transcript':{'status':'incomplete'}}},'run')
if __name__=='__main__':unittest.main()
