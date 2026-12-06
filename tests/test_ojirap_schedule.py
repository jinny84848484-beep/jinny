import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud_runner as oj
from upload_content_fixtures import content_for_mock_render


class ScheduledDelivery(unittest.TestCase):
    day = '2026-11-30'
    release = oj.morning_release(day)
    previous = dt.datetime(2026, 11, 29, 16, tzinfo=oj.SEOUL)
    vid = '0123456789A'

    def setUp(self):
        # Scheduled Actions also run these offline fixtures. Default to a non-cron
        # event; tests exercising cron explicitly provide their own event metadata.
        self.enterContext(patch.dict(oj.os.environ, {'GITHUB_EVENT_NAME': 'workflow_dispatch'}))
        # These cases isolate schedule/transport; the real viewpoint gate has its own tests.
        self.enterContext(patch.object(oj.owner_viewpoint, 'require_upload'))
        self.enterContext(patch.object(oj.owner_viewpoint, 'exact', return_value=True))
        self.enterContext(patch.object(oj,'ojirap_upcoming_room',return_value=True))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / 'short.mp4').write_bytes(b'fixture')
        oj.p.write(self.folder / 'upload-metadata.json', {
            'title':'Reviewed story', 'description':'With sources', 'language':'ko'})
        self.cid = oj.p.cfg()['channels']['ojirap']['channel_id']
        self.job = {'channel':'ojirap', 'channel_id':self.cid, 'category':'society'}
        self.receipt = {'id':self.vid, 'snippet':{'channelId':self.cid},
                        'status':{'privacyStatus':'private', 'publishAt':'2026-11-29T23:00:00Z', 'uploadStatus':'processed'}}

    def test_08_kst_is_previous_23_utc_even_at_year_boundary(self):
        self.assertEqual(oj.youtube_time(self.release), '2026-11-29T23:00:00Z')
        self.assertEqual(oj.youtube_time(oj.morning_release('2027-01-01')), '2026-12-31T23:00:00Z')

    def test_upload_requests_exact_private_schedule_with_independent_readback(self):
        with patch.object(oj.p, 'now', return_value=self.previous), \
             patch.object(oj.urllib.request, 'urlopen') as init, \
             patch.object(oj,'http',side_effect=[self.receipt,{'items':[self.receipt]}]) as send:
            init.return_value.__enter__.return_value.headers={'Location':'https://www.googleapis.com/upload-example'}
            self.assertEqual(oj.upload(self.folder,self.job,'fixture',publish_at=self.release),self.vid)
        request=json.loads(init.call_args.args[0].data)
        self.assertEqual(request['status']['privacyStatus'],'private')
        self.assertEqual(request['status']['publishAt'],'2026-11-29T23:00:00Z')
        self.assertEqual(send.call_count,2)
        self.assertIn(self.vid,send.call_args.args[0])

    def test_missing_or_wrong_insert_and_readback_time_never_succeed(self):
        wrong = {**self.receipt,'status':{'privacyStatus':'private','publishAt':'2026-11-29T23:01:00Z'}}
        missing = {**self.receipt,'status':{'privacyStatus':'private'}}
        for insert,readback in ((missing,self.receipt),(wrong,self.receipt),(self.receipt,wrong),
                                (self.receipt,{**self.receipt,'id':'Z123456789B'})):
            with self.subTest(insert=insert,readback=readback), patch.object(oj.p,'now',return_value=self.previous), \
                 patch.object(oj.urllib.request,'urlopen') as init, \
                 patch.object(oj,'http',side_effect=[insert,{'items':[readback]}]):
                init.return_value.__enter__.return_value.headers={'Location':'https://www.googleapis.com/upload-example'}
                with self.assertRaisesRegex(RuntimeError,'inspect Studio'):
                    oj.upload(self.folder,self.job,'fixture',publish_at=self.release)

    def test_unsafe_time_never_creates_session(self):
        for at in (self.release, self.release + dt.timedelta(minutes=4)):
            with patch.object(oj.p,'now',return_value=self.release), patch.object(oj.urllib.request,'urlopen') as init:
                with self.assertRaisesRegex(RuntimeError,'not safely in the future'):
                    oj.upload(self.folder,self.job,'fixture',publish_at=at)
                init.assert_not_called()

    def test_fresh_and_crossed_midnight_slots_use_originating_kst_date(self):
        env={'GITHUB_EVENT_NAME':'schedule','GITHUB_RUN_ID':'123','GITHUB_REPOSITORY':'owner/repo',
             'GITHUB_TOKEN':'fixture','OJIRAP_SCHEDULE':'3 12 * * *','PUBLIC_UPLOADS_ENABLED':'true'}
        payload={'id':123,'event':'schedule','head_branch':'main','created_at':'2026-11-29T16:00:00Z'}
        # Runner next afternoon, created just after midnight KST, prior event was 21:03 the day before.
        now=self.previous+dt.timedelta(days=1)
        with patch.dict(oj.os.environ,env), patch.object(oj,'http',return_value=payload), \
             patch.object(oj.p,'now',return_value=now), patch.object(oj,'journal_get') as get:
            self.assertEqual(oj.ojirap_schedule_owner_day(now), self.previous.date())
            oj.produce(schedule_tomorrow=True)
            get.assert_not_called()
        payload['created_at']='2026-11-29T12:04:00Z'
        with patch.dict(oj.os.environ,env), patch.object(oj,'http',return_value=payload):
            self.assertEqual(oj.ojirap_schedule_owner_day(self.previous.replace(hour=22)),self.previous.date())

    def test_bad_schedule_identity_blocks_before_ledger_open(self):
        env={'GITHUB_EVENT_NAME':'schedule','GITHUB_RUN_ID':'123','GITHUB_REPOSITORY':'owner/repo',
             'GITHUB_TOKEN':'fixture','OJIRAP_SCHEDULE':'3 12 * * *','PUBLIC_UPLOADS_ENABLED':'true'}
        payload={'id':123,'event':'workflow_dispatch','head_branch':'main','created_at':'2026-11-29T12:04:00Z'}
        with patch.dict(oj.os.environ,env), patch.object(oj,'http',return_value=payload), \
             patch.object(oj.p,'now',return_value=self.previous.replace(hour=22)), patch.object(oj,'journal_get') as get:
            with self.assertRaisesRegex(RuntimeError,'identity mismatch'):
                oj.produce(schedule_tomorrow=True)
            get.assert_not_called()

    def test_after_midnight_never_creates_upload_even_before_publication(self):
        now=self.release.replace(hour=0)
        with patch.object(oj.p,'now',return_value=now), patch.object(oj.urllib.request,'urlopen') as init:
            with self.assertRaisesRegex(RuntimeError,'Prior-day reservation window closed'):
                oj.upload(self.folder,self.job,'fixture',publish_at=self.release)
            init.assert_not_called()

    def test_done_ledger_mismatch_never_counts_or_recreates_reservation(self):
        record={'scheduled_uploads':[{'video_id':self.vid}]}
        with patch.object(oj,'youtube_token',return_value='fixture'), \
             patch.object(oj,'verify_channel',return_value=self.cid), \
             patch.object(oj,'read_scheduled_video',return_value={'status':{'privacyStatus':'private'}}):
            with self.assertRaisesRegex(RuntimeError,'no longer matches YouTube'):
                oj.verify_completed_ojirap_batch(record,self.day)

    def test_late_cron_before_13_never_opens_batch(self):
        now=self.previous.replace(hour=0)
        with patch.dict(oj.os.environ,{'PUBLIC_UPLOADS_ENABLED':'true'}), \
             patch.object(oj.p,'now',return_value=now), patch.object(oj,'journal_get') as get:
            oj.produce(schedule_tomorrow=True)
        get.assert_not_called()

    def test_target_date_key_is_tomorrow_not_today(self):
        ledger={'days':{self.day:{'status':'complete'}},'publications':[]}
        with patch.dict(oj.os.environ,{'PUBLIC_UPLOADS_ENABLED':'true'}), \
             patch.object(oj.p,'now',return_value=self.previous), \
             patch.object(oj,'journal_get',return_value=(ledger,'initial')), \
             patch.object(oj,'preflight') as preflight:
            oj.produce(schedule_tomorrow=True,expected_day=self.day)
        preflight.assert_not_called()

    def test_same_day_cannot_duplicate_scheduled_batch(self):
        ledger={'days':{self.day:{'scheduled_for':oj.youtube_time(self.release),'status':'reviewed'}},'publications':[]}
        with patch.dict(oj.os.environ,{'PUBLIC_UPLOADS_ENABLED':'true'}), \
             patch.object(oj.p,'now',return_value=self.release), \
             patch.object(oj,'journal_get',return_value=(ledger,'initial')), \
             patch.object(oj,'preflight') as preflight:
            with self.assertRaisesRegex(RuntimeError,'must not be replaced'):
                oj.produce()
        preflight.assert_not_called()

    def test_journal_reconciles_only_confirmed_public_once_at_observed_time(self):
        row={'job_id':'a','video_id':self.vid,'topic_key':'new-story','channel':'ojirap',
             'url':'https://www.youtube.com/shorts/'+self.vid,'scheduled_for':oj.youtube_time(self.release)}
        ledger={'days':{self.day:{'scheduled_uploads':[row]}},'publications':[]}
        public={**self.receipt,'snippet':{'channelId':self.cid,'publishedAt':'2026-11-29T23:01:00Z'},
                'status':{'privacyStatus':'public'}}
        later=self.release+dt.timedelta(minutes=3)
        with patch.object(oj,'youtube_token',return_value='fixture') as token, \
             patch.object(oj,'verify_channel',return_value=self.cid), \
             patch.object(oj,'read_scheduled_video',side_effect=[self.receipt,public]), \
             patch.object(oj,'journal_put',return_value='saved') as write:
            self.assertEqual(oj.reconcile_scheduled(ledger,'initial',self.previous),'initial')
            token.assert_not_called()
            self.assertEqual(oj.reconcile_scheduled(ledger,'initial',later),'initial')
            self.assertEqual(ledger['publications'],[])
            self.assertIn(('ojirap','new-story'),oj.recent_topics(ledger))
            self.assertEqual(oj.reconcile_scheduled(ledger,'initial',later),'saved')
            self.assertEqual(oj.reconcile_scheduled(ledger,'saved',later),'saved')
            write.assert_called_once()
        self.assertEqual(ledger['publications'][0]['at'],'2026-11-30T08:01:00+09:00')

    def test_end_to_end_reviewed_batch_reserves_two_or_excludes_graphics(self):
        self.enterContext(patch.object(oj.upload_content_guard,'make_evidence',side_effect=content_for_mock_render))
        from test_ojirap_only import active, DAY
        release = oj.morning_release(DAY)
        now = release - dt.timedelta(hours=16)
        for graphics_only in (False, True):
            with self.subTest(graphics_only=graphics_only):
                jobs=active(); media={}
                jobs[1]['title'] += ' 별개 소재'
                for n, job in enumerate(jobs):
                    for i, scene in enumerate(job['scenes']):
                        key=('graphic-' if graphics_only and n == 0 else 'photo-')+job['id']+str(i)
                        scene['media']=key
                        media[key]={'topic_key':job['topic_key'],'channel':'ojirap','relevance_verified':True}
                record={'jobs':jobs,'media':media,'status':'reviewed','scheduled_for':oj.youtube_time(release)}
                ledger={'days':{DAY:record},'publications':[]}
                with tempfile.TemporaryDirectory() as tmp, patch.dict(oj.os.environ,{'PUBLIC_UPLOADS_ENABLED':'true'}), \
                     patch.object(oj.p,'ROOT',Path(tmp)), patch.object(oj.p,'now',return_value=now), \
                     patch.object(oj,'journal_get',return_value=(ledger,'sha')), patch.object(oj,'journal_put',return_value='sha'), \
                     patch.object(oj,'preflight'), patch.object(oj,'collect_metrics'), patch.object(oj,'download_media'), \
                     patch.object(oj.daily_graphics,'ensure'), patch.object(oj.media_renderer,'render') as render, \
                     patch.object(oj,'youtube_token',return_value='test'), patch.object(oj,'verify_channel'), \
                     patch.object(oj,'upload',side_effect=[self.vid,'Z123456789B']) as upload:
                    oj.produce(schedule_tomorrow=True)
                    oj.produce(schedule_tomorrow=True)
                count=1 if graphics_only else 2
                self.assertEqual(render.call_count,count)
                self.assertEqual(upload.call_count,count)
                self.assertTrue(all(call.kwargs == {'publish_at':release} for call in upload.call_args_list))
                self.assertEqual(record['status'],'complete')
                self.assertEqual(len(record['scheduled_uploads']),count)
                self.assertEqual(ledger['publications'],[])
                self.assertEqual(len(record['publication_exclusions']),int(graphics_only))

class ResearchPacketCompatibility(unittest.TestCase):
    def test_exact_active_model_hint_is_ignored_but_any_other_scope_is_rejected(self):
        for value in ('ojirap','korean','english',None,['ojirap']):
            with self.subTest(channel=value):
                story={'channel':value,'topic_key':'some-topic'}
                if value=='ojirap':
                    oj.normalize_research_channel(story)
                    self.assertEqual(story,{'topic_key':'some-topic'})
                else:
                    with self.assertRaisesRegex(ValueError,'research_manifest_shared_packet'):
                        oj.normalize_research_channel(story)

    def test_research_not_confused_with_draft_or_second_slot_repair(self):
        one=oj.research_instructions(photo_only=True,story_count=1)
        two=oj.research_instructions(photo_only=True)
        self.assertIn('a ONE-element array',one)
        self.assertNotIn('a TWO-element array',one)
        self.assertIn('a TWO-element array',two)
        for prompt in (one,two):
            self.assertNotIn('Produce exactly two Korean-language jobs',prompt)
            self.assertIn('no narrative report, scripts, jobs object, channel field',prompt.lower())
            self.assertIn('two distinct relevant real',prompt)

    def test_manual_publication_dedup_is_exact_channel_and_bounded(self):
        cid=oj.p.cfg()['channels']['ojirap']['channel_id']
        row={'day':'2026-11-29','channel':'ojirap','channel_id':cid,
             'topic_key':'test-real-event','video_id':'0123456789A'}
        good=oj.recent_manual_topics(dt.date(2026,11,30),[row,{**row,'topic_key':'other-event','channel_id':'wrong'}])
        self.assertEqual(good,{('ojirap','test-real-event')})
        self.assertEqual(oj.recent_manual_topics(dt.date(2026,12,7),[row]),set())
        self.assertEqual(oj.recent_manual_topics(dt.date(2026,11,28),[row]),set())
