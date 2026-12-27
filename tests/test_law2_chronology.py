import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('chronology',Path(__file__).resolve().parents[1]/'scripts/reorder_law2_chronology.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class ChronologyReferences(unittest.TestCase):
    def setUp(self):
        self.day='2026-10-01'
        self.m=module.Remapper({self.day:[
            {'id':'a','filename':'dcfems-5922-1790834401.m4a','old':1,'new':1},
            {'id':'b','filename':'dcfems-5922-1790834403.m4a','old':2,'new':3},
            {'id':'c','filename':'dcfems-5922-1790834402.m4a','old':3,'new':2}]})

    def test_discontiguous_links_keep_exact_recordings(self):
        value='/police-radio/?talkgroup=5922&date=2026-10-01&clips=1-2'
        self.assertEqual(self.m.url(value),'/police-radio/?talkgroup=5922&date=2026-10-01&clips=1,3')

    def test_filenames_and_ids_override_stale_numbers(self):
        item={'date':self.day,'talkgroup':5922,'filename':'dcfems-5922-1790834402.m4a','clip_number':2}
        self.assertEqual(self.m.walk(item)['clip_number'],2)
        self.assertEqual(self.m.walk({'date':self.day,'talkgroup':5922,'clips':[{'id':'b','position':2,'speaker_confirmed':True}]})['clips'][0],{'id':'b','position':3,'speaker_confirmed':True})

    def test_inherited_date_keys_and_nested_json(self):
        item={self.day:{'talkgroup':5922,'clips':[2],'source_json':'{"clip":2}'}}
        out=self.m.walk(item)[self.day]
        self.assertEqual(out['clips'],[3]);self.assertEqual(out['source_json'],'{"clip":3}')

    def test_prose_and_labels_change_without_transcript_edits(self):
        item={'date':self.day,'talkgroup':5922,'evidence':'Clips 1–2 identify the radio. Clip 3 is the response.','transcript':'Clip 2, 10-4.','reviewed':True}
        out=self.m.walk(item)
        self.assertEqual(out['evidence'],'Clips 1, 3 identify the radio. Clip 2 is the response.')
        self.assertEqual(out['transcript'],item['transcript']);self.assertTrue(out['reviewed'])

    def test_other_talkgroups_and_counts_are_untouched(self):
        item={'date':self.day,'talkgroup':6001,'clips':[2],'clip_count':2,'index':2}
        self.assertEqual(self.m.walk(item),item)
        self.assertEqual(self.m.walk({'date':self.day,'talkgroup':5922,'clip_count':2,'index':2})['index'],2)

    def test_dated_url_supplies_label_context(self):
        item={'url':'/police-radio/?talkgroup=5922&date=2026-10-01&clips=2','label':'Law 2 · Clip 2'}
        out=self.m.walk(item);self.assertEqual(out['label'],'Law 2 · Clip 3')

    def test_directory_dates_do_not_override_the_evidence_recording_date(self):
        item={'date':self.day,'talkgroup':5922,'evidence':'The September 28, 2026 directory supports clip 2.'}
        self.assertEqual(self.m.walk(item)['evidence'],'The September 28, 2026 directory supports clip 3.')

    def test_note_reference_labels_and_colons_are_renumbered(self):
        item={'date':self.day,'talkgroup':5922,'evidence':'Owner-provided clip references: 2. Clip numbers: 3.'}
        self.assertEqual(self.m.walk(item)['evidence'],'Owner-provided clip references: 3. Clip numbers: 2.')

    def test_call_sign_after_em_dash_is_not_a_clip_range(self):
        item={'date':self.day,'talkgroup':5922,'source_label':'Law 2 clip 2 — 32'}
        self.assertEqual(self.m.walk(item)['source_label'],'Law 2 clip 3 — 32')

    def test_duplicate_aliases_resolve_to_canonical_ids_and_single_clip_selections(self):
        mapper=module.Remapper({self.day:[{'id':'a','filename':'original.m4a','old':1,'new':1},
                                             {'id':'duplicate','filename':'duplicate.m4a','old':2,'new':1}]},
                              {'duplicate':'a'},{'duplicate.m4a':'original.m4a'})
        item={'date':self.day,'talkgroup':5922,'clips':[1,2],'clip_id':'duplicate','filename':'duplicate.m4a','clip_number':2}
        result=mapper.walk(item)
        self.assertEqual(result['clips'],[1]);self.assertEqual(result['clip_id'],'a')
        self.assertEqual(result['filename'],'original.m4a');self.assertEqual(result['clip_number'],1)

    def test_oxford_lists_and_radio_ids_are_not_confused(self):
        item={'date':self.day,'talkgroup':5922,'evidence':'Clips 1, 2, and 3. In clip 2, 14590319 answers.'}
        out=self.m.walk(item)
        self.assertEqual(out['evidence'],'Clips 1, 3, 2. In clip 3, 14590319 answers.')
        self.assertFalse(self.m.unresolved)

if __name__=='__main__':unittest.main()
