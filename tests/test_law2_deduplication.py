import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from deduplicate_law2 import canonicalize,repair_single_clip_labels
from reorder_law2_chronology import Remapper

class Deduplication(unittest.TestCase):
    def pair(self):
        old={'id':'original','epoch':10,'original_filename':'old.m4a','radio_ids':None,'srcList':[],
             'transcript':'Reviewed wording','original_transcript':'Original wording','validated':True,
             'reviewer':'Eric','audio_storage':{'key':'original-audio','verified':True},'sha256':'a'*64}
        new={'id':'trunk-recorder-5922-copy','epoch':9,'original_filename':'new.m4a','radio_ids':['123'],
             'srcList':[{'src':123,'pos':0}],'transcript':None,'source_metadata_path':'original-recorder-name.json',
             'source_audio_key':'original-recorder-name.m4a','sha256':'a'*64}
        return old,new

    def test_canonical_audio_and_reviewed_text_are_preserved(self):
        old,new=self.pair();before=copy.deepcopy(old)
        kept=canonicalize([new,old],{new['id']:old['id']})
        self.assertEqual(len(kept),1)
        for key in ['id','epoch','original_filename','transcript','original_transcript','validated','reviewer','audio_storage','sha256']:
            self.assertEqual(kept[0][key],before[key])
        self.assertEqual(kept[0]['radio_ids'],['123'])
        self.assertEqual(kept[0]['receiver_sources'][0]['audio_key'],'original-recorder-name.m4a')
        self.assertEqual(old,before)

    def test_newly_reviewed_duplicate_requires_reconciliation(self):
        old,new=self.pair();new['validated']=True
        with self.assertRaisesRegex(ValueError,'review data'):canonicalize([old,new],{new['id']:old['id']})

    def test_original_recordings_cannot_be_removed_by_the_plan(self):
        old,new=self.pair()
        with self.assertRaisesRegex(ValueError,'supplemental'):canonicalize([old,new],{old['id']:new['id']})

    def test_label_uses_structured_selection_not_an_obsolete_embedded_number(self):
        value={'date':'2026-11-11','talkgroup':5922,'clips':[693],
               'source_label':'November 11 Law 2 clip 454 — 32'}
        updated=repair_single_clip_labels(value)
        self.assertEqual(updated['source_label'],'November 11 Law 2 clip 693 — 32')

    def test_other_talkgroup_labels_are_untouched(self):
        value={'date':'2026-11-11','talkgroup':6001,'clips':[5],'label':'Clip 4'}
        self.assertEqual(repair_single_clip_labels(value),value)

    def test_alias_selection_deduplicates_urls_and_maintains_exact_target(self):
        day='2026-10-01';m=Remapper({day:[{'id':'old','filename':'a.m4a','old':1,'new':1},
                                       {'id':'trunk-recorder-5922-copy','filename':'b.m4a','old':2,'new':1},
                                       {'id':'second','filename':'c.m4a','old':3,'new':2}]})
        self.assertEqual(m.url('/police-radio/?talkgroup=5922&date='+day+'&clips=1-3'),
                         '/police-radio/?talkgroup=5922&date='+day+'&clips=1-2')

if __name__=='__main__':unittest.main()
