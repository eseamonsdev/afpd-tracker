import copy
import hashlib
import importlib.util
import json
import sys
import unittest
import tempfile
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import utah_county_transcribe as county
from test_utah_county_openmhz import fixture, FakeR2

class CountyTranscriptionTests(unittest.TestCase):
    def selection_fixture(self):
        raw,_=fixture()
        call=county.merge_documents([('source',raw)])[0]['calls'][0]
        key='dcfems/6018/2026-11-01/calls.json'
        row=[call['id'],call['epoch'],call['displayed_seconds']]
        queue={'context_before':0,'context_after':0,'metadata_source_keys':[key],
               'jobs':[{'date':raw['date'],'talkgroup':6018,'calls':[row]}]}
        digest=hashlib.sha256(json.dumps([(call['id'],6018,call['epoch'])],separators=(',',':')).encode()).hexdigest()
        request={'call_selection_key':'transcription-requests/test/queue.json','call_selection_sha256':digest,'target_calls':1}
        s3=FakeR2()
        county.archive.write_json(s3,key,raw,None)
        county.archive.write_json(s3,request['call_selection_key'],queue,None)
        return s3,raw,call,request

    def test_matching_only_prepare_excludes_neighbors_and_preserves_exact_targets(self):
        s3,raw,call,request=self.selection_fixture()
        raw['calls'].append(dict(raw['calls'][0],_id='not-selected',url='https://example.com/not-a-source'))
        s3.objects['dcfems/6018/2026-11-01/calls.json']=json.dumps(raw).encode()
        with patch.object(county,'REQUEST') as source:
            source.read_text.return_value=json.dumps(request)
            plan=county.prepare(s3,'transcription-runs/test')
        self.assertEqual(plan['total_calls'],1)
        data,_=county.archive.read_json(s3,'transcription-runs/test/inputs/6018/2026-11-01.json')
        self.assertEqual([c['id'] for c in data['calls']],[call['id']])
        self.assertEqual(data['coverage'],'incomplete')

    def test_matching_only_selection_rejects_changed_queue_or_missing_source_calls(self):
        s3,raw,call,request=self.selection_fixture()
        with self.assertRaisesRegex(ValueError,'selection changed'):
            county.read_call_selection(s3,dict(request,target_calls=2))
        selected,_=county.read_call_selection(s3,request)
        with self.assertRaisesRegex(ValueError,'lack source metadata'):
            county.validate_call_selection([],selected)
        days=county.merge_documents([('source',raw)])
        days[0]['calls'][0]['epoch']+=1
        with self.assertRaisesRegex(ValueError,'identity'):
            county.validate_call_selection(days,selected)

    def test_matching_only_prepare_splits_unfiltered_multigroup_snapshots(self):
        s3,raw,call,request=self.selection_fixture()
        key='dcfems/6018/2026-11-01/calls.json'
        second=copy.deepcopy(raw['calls'][0])
        second.update(_id='second',talkgroupNum=6020,url=second['url'].replace('/6018/','/6020/').replace('-6018-','-6020-'))
        raw.update(talkgroup=None,calls=raw['calls']+[second])
        s3.objects[key]=json.dumps(raw).encode()
        queue,_=county.archive.read_json(s3,request['call_selection_key'])
        queue['jobs'].append({'date':raw['date'],'talkgroup':6020,'calls':[['second',call['epoch'],call['displayed_seconds']]]})
        s3.objects[request['call_selection_key']]=json.dumps(queue).encode()
        identity=sorted([(call['id'],6018,call['epoch']),('second',6020,call['epoch'])])
        request.update(target_calls=2,call_selection_sha256=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest())
        with patch.object(county,'REQUEST') as source:
            source.read_text.return_value=json.dumps(request)
            plan=county.prepare(s3,'transcription-runs/mixed')
        self.assertEqual(plan['total_calls'],2)
        self.assertEqual({j['talkgroup'] for j in plan['jobs']},{6018,6020})

    def test_union_deduplicates_call_identity_and_keeps_partial_context(self):
        raw,summary=fixture();complete=county.archive.normalize(raw,summary,raw['date'],raw['talkgroup'])
        merged=county.merge_documents([('partial',raw),('complete',complete),('retry',raw)])
        self.assertEqual(len(merged),1);self.assertEqual(merged[0]['count'],1)
        self.assertEqual(merged[0]['coverage'],'complete');self.assertEqual(len(merged[0]['sources']),3)
        self.assertEqual(merged[0]['calls'][0]['radio_ids'],['14750139'])

    def test_distinct_calls_sharing_audio_are_preserved(self):
        raw,_=fixture();second=copy.deepcopy(raw['calls'][0]);second['_id']='second-id';raw['calls'].append(second)
        merged=county.merge_documents([('source',raw)])
        self.assertEqual(merged[0]['count'],2)
        self.assertEqual(len({c['original_filename'] for c in merged[0]['calls']}),1)

    def test_partial_metadata_stays_partial(self):
        raw,_=fixture();merged=county.merge_documents([('partial',raw)])
        self.assertEqual(merged[0]['coverage'],'incomplete')
        self.assertEqual(merged[0]['calls'][0]['original_filename'],'dcfems-6018-1793523600.m4a')

    def test_complete_hour_window_does_not_mark_transcription_day_complete(self):
        raw,summary=fixture()
        window=county.archive.time_window(raw['date'],0,12)
        raw['collectionWindow']=summary['collectionWindow']=window
        data=county.archive.normalize(raw,summary,raw['date'],raw['talkgroup'],window=window)
        self.assertEqual(data['coverage'],'window-complete')
        self.assertEqual(county.merge_documents([('window',data)])[0]['coverage'],'incomplete')

    def test_conflicting_identity_and_source_urls_are_rejected(self):
        raw,_=fixture();other=copy.deepcopy(raw);other['calls'][0]['len']=10
        with self.assertRaises(ValueError):county.merge_documents([('a',raw),('b',other)])
        raw['calls'][0]['url']='https://example.com/other.m4a'
        with self.assertRaises(ValueError):county.merge_documents([('bad',raw)])

    def test_shards_cover_each_target_once_without_slicing_context_input(self):
        data={'date':'2026-11-01','talkgroup':6018,'calls':[{}]*401}
        jobs=county.split_jobs([data]);self.assertEqual([(j['start'],j['end']) for j in jobs],[(0,200),(200,400),(400,401)])
        self.assertEqual(sum(j['end']-j['start'] for j in jobs),401)
        with self.assertRaises(ValueError):county.split_jobs([{'date':'2026-11-01','talkgroup':6018,'calls':[{}]*257}],1)

    def test_resume_rejects_different_audio_identity_or_settings(self):
        c={'id':'a','epoch':123}
        county.validate_result({'call_id':'a','epoch':123,'settings_sha256':'cfg','passes':{'original':{}}},c,'cfg')
        for saved in [{'call_id':'b','epoch':123,'settings_sha256':'cfg'}, {'call_id':'a','epoch':124,'settings_sha256':'cfg'}, {'call_id':'a','epoch':123,'settings_sha256':'other'}, {'call_id':'a','epoch':123,'settings_sha256':'cfg','passes':{'bogus':{}}}]:
            with self.assertRaises(ValueError):county.validate_result(saved,c,'cfg')

    def test_county_rate_reservation_and_cooldown_share_bucket(self):
        s3=FakeR2()
        with patch.object(county.time,'time',return_value=100):county.reserve_download(s3)
        state,_=county.archive.read_json(s3,'locks/county-source-audio-rate.json');self.assertEqual(state['next_request_at'],101)
        with patch.object(county.time,'time',return_value=100):county.cooldown(s3,60)
        state,_=county.archive.read_json(s3,'locks/county-source-audio-rate.json');self.assertEqual(state['next_request_at'],160)
        self.assertTrue(all(bucket=='utah-county-radio' for bucket,key in s3.writes))

    def test_asr_uses_existing_context_settings_and_preserves_quality_signals(self):
        class Segment:
            text=' test ';tokens=[1,2];start=0;end=1;avg_logprob=-.1;no_speech_prob=.2;compression_ratio=1
        class Model:
            def transcribe(self,path,**kwargs):self.kwargs=kwargs;return iter([Segment()]),None
        cfg,_=county.config();model=Model();out=county.asr(model,Path('clip.m4a'),cfg,1,'previous context')
        self.assertEqual(out['text'],'test');self.assertEqual(out['token_count'],2)
        self.assertEqual(model.kwargs['initial_prompt'],'previous context')
        self.assertFalse(model.kwargs['condition_on_previous_text']);self.assertEqual(out['segments'][0]['no_speech_prob'],.2)

    @patch.object(county, 'REQUEST')
    def test_access_denial_stops_all_future_source_requests(self, request):
        request.read_text.return_value = '{}'
        raw,_=fixture();call=county.merge_documents([('partial',raw)])[0]['calls'][0]
        s3=FakeR2()
        with tempfile.TemporaryDirectory() as tmp, patch.object(county.archive,'fetch_audio',side_effect=HTTPError(call['media_url'],403,'Forbidden',{},None)) as fetch:
            with self.assertRaises(county.SourceAccessDenied):
                county.audio(s3,call,raw['date'],raw['talkgroup'],Path(tmp))
            with self.assertRaises(county.SourceAccessDenied):
                county.reserve_download(s3)
            self.assertEqual(fetch.call_count,1)
        halt,_=county.archive.read_json(s3,county.SOURCE_HALT_KEY)
        self.assertTrue(halt['blocked']);self.assertEqual(halt['status'],403)
        with self.assertRaises(county.SourceAccessDenied):county.prepare(s3,'new-request')

    @patch.object(county, 'REQUEST')
    def test_saved_only_never_downloads_missing_audio(self, request):
        request.read_text.return_value = '{"saved_audio_only":true}'
        raw,_=fixture()
        call=county.merge_documents([('partial',raw)])[0]['calls'][0]
        with tempfile.TemporaryDirectory() as tmp, patch.object(county.archive,'fetch_audio') as fetch:
            with self.assertRaisesRegex(ValueError, 'source download disabled'):
                county.audio(FakeR2(),call,raw['date'],raw['talkgroup'],Path(tmp))
            fetch.assert_not_called()


class CountyReconciliationTests(unittest.TestCase):
    def reconciliation_fixture(self):
        s3 = FakeR2()
        raw, _ = fixture()
        data = county.merge_documents([('source', raw)])[0]
        call = data['calls'][0]
        call.update(sha256='a'*64, size_bytes=123)
        day, group = data['date'], data['talkgroup']
        root = 'transcription-runs/reconciliation-test'
        signature = county.config()[1]
        plan = {'bucket':county.archive.BUCKET, 'settings_sha256':signature,
                'total_calls':1, 'jobs':[{'date':day, 'talkgroup':group}]}
        aid = {'call_id':call['id'], 'epoch':call['epoch'], 'bucket':county.archive.BUCKET,
               'key':f'dcfems/{group}/{day}/'+call['original_filename'],
               'verified':True, 'sha256':'a'*64, 'size_bytes':123}
        record = {'call_id':call['id'], 'epoch':call['epoch'], 'settings_sha256':signature,
                  'audio':aid, 'passes':{k:{'text':t, 'segments':[]} for k,t in
                  zip(('original','filtered','context'),('42.','43.','42.'))},
                  'reconciled':False}
        key = county.result_key(data, call, signature)
        for path, value in [(root+'/plan.json',plan),
                (f'{root}/inputs/{group}/{day}.json',data),(key,record)]:
            county.archive.write_json(s3,path,value,None)
        request = {'target_calls':1, 'dates':[day], 'talkgroups':[group]}
        return s3,root,request,key

    def test_reconciliation_selected_dates_excludes_other_frozen_days(self):
        s3,root,request,key = self.reconciliation_fixture()
        day = request['dates'][0]
        extra = '2026-11-02'
        request.update(dates=[day,extra], target_calls=2,
                       reconcile_dates=[day], reconcile_target_calls=1)
        plan,_ = county.archive.read_json(s3,root+'/plan.json')
        plan['total_calls']=2
        plan['jobs'].append({'date':extra,'talkgroup':request['talkgroups'][0]})
        s3.objects[root+'/plan.json']=json.dumps(plan).encode()
        result=county.reconcile_saved_passes(s3,root,request)
        self.assertEqual(result['reconciled_calls'],1)
        self.assertEqual(result['target_calls'],1)
        self.assertEqual(len(result['outputs']),1)
        self.assertIn(day,result['outputs'][0]['key'])

    def test_reconciliation_selection_rejects_bad_scope_and_count_without_writes(self):
        for selection,count in [([],1),(['2026-11-02'],1),(['2026-11-01'],2)]:
            s3,root,request,key = self.reconciliation_fixture()
            request.update(reconcile_dates=selection,reconcile_target_calls=count)
            before=dict(s3.objects)
            with self.assertRaises(ValueError):
                county.reconcile_saved_passes(s3,root,request)
            self.assertEqual(s3.objects,before)

    def test_reconciliation_preserves_raw_and_marks_numeric_disagreement(self):
        s3,root,request,key = self.reconciliation_fixture()
        before = s3.objects[key]
        result = county.reconcile_saved_passes(s3,root,request)
        self.assertEqual(result['reconciled_calls'],1)
        self.assertEqual(result['needs_audio_review'],1)
        self.assertTrue(result['verified_by_readback'])
        self.assertEqual(s3.objects[key],before)
        output,_ = county.archive.read_json(s3,result['outputs'][0]['key'])
        call = output['calls'][0]
        self.assertIn('42',call['transcript'])
        self.assertIn('43',call['transcript'])
        self.assertFalse(call['human_validated'])
        self.assertTrue(call['reconciled'])
        self.assertEqual(set(call['source_passes']),county.KINDS)

    def test_reconciliation_rejects_missing_pass_before_any_writes(self):
        s3,root,request,key = self.reconciliation_fixture()
        record,_ = county.archive.read_json(s3,key)
        del record['passes']['context']
        s3.objects[key] = json.dumps(record).encode()
        before = dict(s3.objects)
        with self.assertRaisesRegex(ValueError,'Missing transcription pass'):
            county.reconcile_saved_passes(s3,root,request)
        self.assertEqual(s3.objects,before)

    def test_reconciliation_rejects_changed_scope_audio_or_count(self):
        for change in ('scope','audio','count'):
            s3,root,request,key = self.reconciliation_fixture()
            if change=='scope':
                request['talkgroups']=[6027]
            elif change=='count':
                request['target_calls']=2
            else:
                record,_=county.archive.read_json(s3,key)
                record['audio']['sha256']='b'*64
                s3.objects[key]=json.dumps(record).encode()
            before = dict(s3.objects)
            with self.assertRaises(ValueError):
                county.reconcile_saved_passes(s3,root,request)
            self.assertEqual(s3.objects,before)


if __name__=='__main__':unittest.main()
