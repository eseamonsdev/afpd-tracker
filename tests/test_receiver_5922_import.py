import copy
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from import_receiver_5922 import merge

def call(epoch=1782864153):
    name=f'dcfems-5922-{epoch}.m4a'
    return {'id':f'trunk-recorder-5922-{epoch}-test','epoch':epoch,'talkgroup':5922,
            'original_filename':name,'source_metadata_path':'source.json','source_audio_key':'source.m4a',
            'radio_ids':['14590044'],'srcList':[{'src':14590044,'pos':0}],
            'sha256':'a'*64,'size_bytes':13535,'audio_downloaded':True,'audio_duration_seconds':1.92,
            'source_duration_matches':True,'transcript':None,'validated':False,
            'audio_storage':{'provider':'r2','bucket':'afpd-public-media','verified':True,
                             'key':'openmhz/openmhz-afpd-law-2-2026-06-30/'+name,'sha256':'a'*64,'size_bytes':13535}}

class Tests(unittest.TestCase):
    def test_timestamp_offset_copy_keeps_original_identity_and_audio_url(self):
        c=call();original=call(c['epoch']+1)
        original.update(id='original-openmhz',transcript='Reviewed speech',validated=True,reviewer='Eric')
        old={'date':'2026-06-30','talkgroup':5922,'count':1,'calls':[original]}
        result,stats=merge('2026-06-30',[c],old)
        self.assertEqual(result['count'],1)
        kept=result['calls'][0]
        self.assertEqual(kept['id'],original['id'])
        self.assertEqual(kept['original_filename'],original['original_filename'])
        self.assertEqual(kept['audio_storage'],original['audio_storage'])
        self.assertEqual(kept['transcript'],'Reviewed speech')
        self.assertTrue(kept['validated'])
        self.assertEqual(kept['receiver_sources'][0]['audio_key'],c['source_audio_key'])
        self.assertEqual(stats['duplicate_audio_merged'],1)

    def test_nearby_different_bytes_are_not_automatically_substituted(self):
        c=call();different=call(c['epoch']+1)
        different['sha256']='b'*64;different['audio_storage']['sha256']='b'*64
        old={'date':'2026-06-30','talkgroup':5922,'count':1,'calls':[different]}
        result,_=merge('2026-06-30',[c],old)
        self.assertEqual(result['count'],2)
    def test_merge_preserves_existing_id_text_review_and_clip_order(self):
        c=call();existing=copy.deepcopy(c)
        existing.update(id='openmhz-id',transcript='Reviewed wording',original_transcript='Original wording',validated=True,reviewer='Eric')
        old={'date':'2026-06-30','talkgroup':5922,'count':1,'calls':[existing],'coverage':'complete','coverage_note':'Existing coverage'}
        later=call(1782864160)
        archive,stats=merge('2026-06-30',[later,c],old)
        self.assertEqual(archive['calls'][0]['id'],'openmhz-id')
        self.assertEqual(archive['calls'][0]['transcript'],'Reviewed wording')
        self.assertTrue(archive['calls'][0]['validated'])
        self.assertEqual(archive['calls'][0]['reviewer'],'Eric')
        self.assertEqual(archive['calls'][0]['original_transcript'],'Original wording')
        self.assertEqual(archive['calls'][1]['id'],later['id'])
        self.assertEqual(archive['coverage_note'],'Existing coverage')
        self.assertEqual(stats['new_verified'],1)
        self.assertEqual(old['calls'][0]['radio_ids'],['14590044'])

    def test_duplicate_source_same_filename_is_one_call_and_repeat_is_idempotent(self):
        c=call();alternate=copy.deepcopy(c)
        alternate.update(id='alternate-source',source_metadata_path='alternate.json')
        a,_=merge('2026-06-30',[c,alternate])
        self.assertEqual(a['count'],1)
        b,stats=merge('2026-06-30',[c,alternate],a)
        self.assertEqual(b['count'],1)
        self.assertEqual(stats['new_verified'],0)
        self.assertEqual(len(b['calls'][0]['receiver_sources']),2)

    def test_incorrect_date_and_unverified_audio_are_rejected(self):
        c=call()
        with self.assertRaises(ValueError):merge('2026-07-01',[c])
        c['audio_storage']['verified']=False
        with self.assertRaises(ValueError):merge('2026-06-30',[c])

    def test_conflicting_manifest_hash_is_not_overwritten(self):
        c=call();old=copy.deepcopy(c);old['sha256']='b'*64
        archive={'date':'2026-06-30','talkgroup':5922,'count':1,'calls':[old]}
        with self.assertRaisesRegex(ValueError,'hash conflicts'):merge('2026-06-30',[c],archive)
        self.assertEqual(archive['calls'][0]['sha256'],'b'*64)

if __name__=='__main__':unittest.main()
