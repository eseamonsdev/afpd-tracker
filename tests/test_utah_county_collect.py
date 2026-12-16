import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import utah_county_collect as combined
import utah_county_openmhz as archive
import utah_county_unfiltered_inventory as inventory
from test_utah_county_openmhz import FakeR2


class CombinedCollectionTests(unittest.TestCase):
    def request(self, scope='all-talkgroups', window='full-day', start=None, end=None):
        template=json.dumps({'known_county_groups':[6001,5922],'watch_radio_ids':['14590027']})
        with patch('pathlib.Path.read_text',return_value=template):
            return combined.make_request('2026-12-08',scope,'6001',window,start,end)

    def source(self, s3, request):
        window=inventory.collection_window(request)
        stamp=datetime.fromisoformat(window['startUtc'])+timedelta(seconds=1)
        epoch=int(stamp.timestamp())
        calls=[]
        for group in ([6001,63468] if request['talkgroup'] is None else [request['talkgroup']]):
            calls.append(dict(_id=f'call-{group}',talkgroupNum=group,time=stamp.isoformat(),len=2,
                              url=f'https://media2.openmhz.com/media/dcfems/{group}/dcfems-{group}-{epoch}.m4a',
                              srcList=[{'src':14590027}]))
        raw=dict(date=request['date'],system='dcfems',timezone='America/Denver',talkgroup=request['talkgroup'],collectionWindow=window,calls=calls)
        summary={k:raw[k] for k in ('date','system','timezone','talkgroup','collectionWindow')}
        summary.update(status='complete',count=len(calls),olderBoundaryReached=True,newerBoundaryReached=True)
        prefix='investigations/test-run/runs/123-1'
        archive.write_json(s3,prefix+'/calls.json',raw,None)
        report=inventory.summarize(raw,request,summary)
        report['run_prefix']=prefix
        return report

    def test_all_groups_include_patch_and_publish_without_audio(self):
        s3,request=FakeR2(),self.request()
        report=self.source(s3,request)
        with patch.object(archive,'fetch_audio',side_effect=AssertionError('No audio')):
            manifest=combined.publish_collected(s3,request,report)
        self.assertEqual(manifest['total_calls'],2)
        self.assertEqual([r['talkgroup'] for r in manifest['groups']],[6001,63468])
        self.assertIn('dcfems/63468/2026-12-08/calls.json',s3.objects)
        self.assertTrue(manifest['full_day_coverage'])

    def test_single_and_all_partial_windows_publish_separately_from_full_day(self):
        for scope in ('single-talkgroup','all-talkgroups'):
            with self.subTest(scope=scope):
                s3,request=FakeR2(),self.request(scope,'second-half',18)
                report=self.source(s3,request)
                manifest=combined.publish_collected(s3,request,report)
                self.assertFalse(manifest['full_day_coverage'])
                self.assertEqual(manifest['collection_window']['startHour'],18)
                for row in manifest['groups']:
                    self.assertIn('/windows/18-24/',row['metadata_key'])
                    data=json.loads(s3.objects[row['metadata_key']])
                    self.assertFalse(data['full_day_coverage'])
                    self.assertEqual(data['coverage'],'window-complete')
                    self.assertEqual(data['start_utc'],'2026-12-09T01:00:00+00:00')
                self.assertNotIn('dcfems/6001/2026-12-08/calls.json',s3.objects)

    def test_partial_and_full_day_index_entries_coexist(self):
        s3=FakeR2()
        first=self.request('single-talkgroup')
        combined.publish_collected(s3,first,self.source(s3,first))
        # New source run so the fake object-store creation guard still applies.
        s3.objects.pop('investigations/test-run/runs/123-1/calls.json')
        partial=self.request('single-talkgroup','first-half')
        combined.publish_collected(s3,partial,self.source(s3,partial))
        index=json.loads(s3.objects['index.json'])
        self.assertEqual(len(index['days']),1)
        self.assertEqual(len(index['windows']),1)
        self.assertTrue(index['days'][0]['full_day_coverage'])
        self.assertFalse(index['windows'][0]['full_day_coverage'])

    def test_incomplete_source_never_publishes_group_manifests(self):
        s3,request=FakeR2(),self.request()
        report=self.source(s3,request)
        report['collection_summary']['newerBoundaryReached']=False
        with self.assertRaisesRegex(ValueError,'did not complete'):
            combined.publish_collected(s3,request,report)
        self.assertFalse(any(k.startswith('dcfems/') for k in s3.objects))

    def test_download_all_uses_per_group_identity_and_saved_window(self):
        s3,request=FakeR2(),self.request('all-talkgroups','second-half')
        combined.publish_collected(s3,request,self.source(s3,request))
        with patch.object(archive,'download') as download:
            combined.download_saved(s3,request)
        self.assertEqual(download.call_count,2)
        self.assertEqual({call.args[2]['talkgroup'] for call in download.call_args_list},{6001,63468})
        self.assertTrue(all('/windows/12-24/' in call.args[1] for call in download.call_args_list))
        wrong=self.request('all-talkgroups','first-half')
        with self.assertRaisesRegex(ValueError,'No saved collection'):
            combined.download_saved(s3,wrong)

    def test_partial_audio_download_verifies_and_resumes_without_recollecting(self):
        s3,request=FakeR2(),self.request('single-talkgroup','second-half',18)
        manifest=combined.publish_collected(s3,request,self.source(s3,request))
        with patch.object(archive,'fetch_audio',return_value=(b'audio',2)) as fetch,patch.object(archive.time,'sleep'):
            combined.download_saved(s3,request)
            combined.download_saved(s3,request)
        self.assertEqual(fetch.call_count,1)
        data=json.loads(s3.objects[manifest['groups'][0]['metadata_key']])
        self.assertEqual(data['calls'][0]['audio_status'],'downloaded')
        self.assertTrue(data['calls'][0]['audio_storage']['verified'])
        self.assertFalse(data['full_day_coverage'])

    def test_legacy_single_group_download_only_still_works(self):
        s3,request=FakeR2(),self.request('single-talkgroup')
        manifest=combined.publish_collected(s3,request,self.source(s3,request))
        s3.objects.pop(combined.manifest_key(request))
        data=json.loads(s3.objects[manifest['groups'][0]['metadata_key']])
        data.pop('collection_window')
        s3.objects[manifest['groups'][0]['metadata_key']]=json.dumps(data).encode()
        with patch.object(archive,'download') as download:
            combined.download_saved(s3,request)
        download.assert_called_once()

    def test_wrong_window_or_talkgroup_cannot_be_downloaded(self):
        s3,request=FakeR2(),self.request('single-talkgroup','second-half')
        manifest=combined.publish_collected(s3,request,self.source(s3,request))
        key=combined.manifest_key(request)
        manifest['groups'][0]['talkgroup']=5922
        s3.objects[key]=json.dumps(manifest).encode()
        with self.assertRaisesRegex(ValueError,'talkgroup differs'):
            combined.download_saved(s3,request)

    def test_invalid_scope_hours_and_talkgroup_rejected_before_collection(self):
        for args in [('bad','6001','full-day',None,None),('single-talkgroup','0','full-day',None,None),('single-talkgroup','65536','full-day',None,None),('single-talkgroup','6001','first-half',18,None)]:
            with self.assertRaises(ValueError): combined.make_request('2026-12-08',*args)
        # All-group mode does not interpret the unused single-group field.
        template=json.dumps({'known_county_groups':[],'watch_radio_ids':[]})
        with patch('pathlib.Path.read_text',return_value=template):
            self.assertIsNone(combined.make_request('2026-12-08','all-talkgroups','ignored')['talkgroup'])

    def test_cli_routes_each_mode_without_unwanted_collection_or_audio(self):
        request=self.request()
        for mode in ('check','metadata-only','collect-and-download','download-only'):
            with self.subTest(mode=mode),patch.object(sys,'argv',['collect','--mode',mode,'--date','2026-12-08']),patch.object(combined,'make_request',return_value=request),patch.object(archive,'client',return_value=FakeR2()),patch.object(inventory,'main',return_value={'run_prefix':'source'}) as collect,patch.object(combined,'publish_collected') as publish,patch.object(combined,'download_saved') as download:
                combined.main()
                self.assertEqual(collect.called,mode in ('metadata-only','collect-and-download'))
                self.assertEqual(publish.called,collect.called)
                self.assertEqual(download.called,mode in ('collect-and-download','download-only'))


if __name__=='__main__':
    unittest.main()
