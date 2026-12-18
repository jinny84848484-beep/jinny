import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud_runner as c
import owner_viewpoint as ov
import ojirap_public_journal as pub


DAY='2026-12-09'
NOW=dt.datetime(2026,12,8,14,tzinfo=c.SEOUL)
NATIVE={'OJIRAP_HOSTED_PRIVATE':'1','PUBLIC_UPLOADS_ENABLED':'true','GITHUB_EVENT_NAME':'schedule'}
KEYS=('test-subject-one','test-subject-two')
VOICES=('이전 날짜에만 승인된 가상의 첫째 문장입니다.', '두 번째 가상 승인 의견은 따로 있습니다.')
VIDEO='0123456789a'


def packet(day=DAY, count=2):
    return json.dumps({'day':day,'approved_by':'CEO','viewpoints':[
        {'topic_key':k,'narration':v} for k,v in list(zip(KEYS,VOICES))[:count]]},ensure_ascii=False)


def job(topic=KEYS[0], category='society'):
    line=ov.channel_line(category)
    return {'id':DAY+'-ojirap-fixture','channel':'ojirap',
            'channel_id':c.p.cfg()['channels']['ojirap']['channel_id'],
            'category':category, 'topic_key':topic,'scenes':[{
                'kind':'opinion','headline':ov.CHANNEL_LABEL,'body':line,'narration':line,'source_indices':[]}]}


class ChannelCommentary(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(patch.dict(os.environ,NATIVE,clear=True))
        self.enterContext(patch.object(c.p,'now',return_value=NOW))
        self.enterContext(patch.object(c,'ojirap_schedule_owner_day',return_value=NOW.date()))
        self.ledger={'days':{},'publications':[]}
        self.enterContext(patch.object(c,'journal_get',return_value=(self.ledger,'sha')))
        self.enterContext(patch.object(c,'reconcile_scheduled',return_value='sha'))
        self.room=self.enterContext(patch.object(c,'ojirap_upcoming_room',return_value=True))
        self.pre=self.enterContext(patch.object(c,'preflight'))

    def test_unattended_past_packet_is_absent_but_future_or_partial_is_invalid(self):
        for raw,want in (('', 'absent'),(packet('2026-12-08'),'absent'),(packet(),'approved'),
                         (packet('2026-12-10'),'invalid'),(packet(count=1),'invalid'),
                         (packet('2026-12-08',1),'invalid'),(' ','invalid'),('broken','invalid'),
                         (packet().replace('"viewpoints":','"approved_by":"CEO","viewpoints":'),'invalid')):
            with self.subTest(want=want,raw=raw),patch.dict(os.environ,{'OJIRAP_VIEWPOINT_PACKET':raw}):
                state,lines=ov.hosted_packet(DAY)
                self.assertEqual(state,want)
                self.assertEqual(lines,dict(zip(KEYS,VOICES)) if want=='approved' else {})

    def test_valid_past_or_empty_secret_enters_standard_research_and_review_without_asking(self):
        for raw in ('',packet('2026-12-08')):
            self.ledger['days'].clear()
            manifest={'stories':[{'topic_key':KEYS[0],'category':'society'},{'topic_key':KEYS[1],'category':'science'}]}
            jobs=[job(KEYS[0]),job(KEYS[1],'science')]
            with self.subTest(raw=raw),patch.dict(os.environ,{'OJIRAP_VIEWPOINT_PACKET':raw}), \
                 patch.object(c.p,'collect',return_value={'path':'trend'}),patch.object(c.p,'read',return_value={}), \
                 patch.object(c,'collect_metrics'),patch.object(c,'stage_checkpoint',return_value=(('draft',[]),'sha')) as checkpoint, \
                 patch.object(c,'guarded_research_manifest',return_value=manifest) as research, \
                 patch.object(c,'guarded_draft_validation',return_value=jobs) as validate, \
                 patch.object(c,'review_jobs',return_value='sha') as review, \
                 patch.object(c,'publish_reviewed') as publish,patch.object(c,'missing_viewpoint') as ask:
                self.room.side_effect=[True,False]
                self.assertEqual(c.produce(schedule_tomorrow=True),'reserved')
            self.assertTrue(research.call_args.kwargs['photo_only'])
            self.assertTrue(review.call_args.kwargs['photo_only'])
            self.assertTrue(validate.call_args.kwargs['active_only'])
            self.assertTrue(self.ledger['days'][DAY][pub.MARKER])
            self.assertEqual(publish.call_args.kwargs,{'publish_at':c.morning_release(DAY),
                                                     'channel_commentary':True,'backup_day':None})
            review.assert_called_once()
            ask.assert_not_called()
            research_prompt=checkpoint.call_args_list[0].kwargs['request']['prompt']
            draft_prompt=checkpoint.call_args_list[1].kwargs['request']['prompt']
            self.assertNotIn('Plan only these exact public subject identifiers',research_prompt)
            self.assertIn('not the owner’s',draft_prompt)
            self.assertIn(ov.channel_line('society'),draft_prompt)
            self.assertTrue(all(line not in draft_prompt+research_prompt for line in VOICES))
            serialized=pub.view({'days':{DAY:{**self.ledger['days'][DAY],'jobs':jobs}},'publications':[]})
            self.assertNotIn(ov.channel_line('society'),json.dumps(serialized,ensure_ascii=False))

    def test_current_complete_input_preserves_owner_route_and_topics(self):
        manifest={'stories':[{'topic_key':KEYS[0],'category':'society'},{'topic_key':KEYS[1],'category':'science'}]}
        jobs=[job(KEYS[0]),job(KEYS[1],'science')]
        for j,v in zip(jobs,VOICES):
            j['scenes'][0]['narration']=v
        with patch.dict(os.environ,{'OJIRAP_VIEWPOINT_PACKET':packet()}), \
             patch.object(c.p,'collect',return_value={'path':'trend'}),patch.object(c.p,'read',return_value={}), \
             patch.object(c,'collect_metrics'),patch.object(c,'stage_checkpoint',return_value=(('draft',[]),'sha')) as checkpoint, \
             patch.object(c,'guarded_research_manifest',return_value=manifest),patch.object(c,'guarded_draft_validation',return_value=jobs), \
             patch.object(c,'review_jobs',return_value='sha'),patch.object(c,'publish_reviewed') as publish:
            self.room.side_effect=[True,False]
            self.assertEqual(c.produce(schedule_tomorrow=True),'reserved')
        self.assertIn('Plan only these exact public subject identifiers',checkpoint.call_args_list[0].kwargs['request']['prompt'])
        draft=checkpoint.call_args_list[1].kwargs['request']['prompt']
        self.assertTrue(all(line in draft for line in VOICES))
        self.assertNotIn('Commentary data by topic',draft)
        self.assertNotIn('channel_commentary',publish.call_args.kwargs)

    def test_invalid_and_partial_never_enter_draft_preview_or_paid_production(self):
        with patch.object(c,'missing_viewpoint') as preview,patch.object(c,'openai') as api:
            for raw in (packet(count=1),'null',packet('2026-12-10')):
                with self.subTest(raw=raw),patch.dict(os.environ,{'OJIRAP_VIEWPOINT_PACKET':raw,'OJIRAP_MISSING_VIEWPOINT_MODE':'auto_draft'}):
                    self.assertEqual(c.produce(schedule_tomorrow=True),'owner_viewpoint_pending')
            preview.assert_not_called()
            api.assert_not_called()
        self.pre.assert_not_called()
        self.assertEqual(self.ledger['days'],{})

    def test_explicit_hold_and_preview_still_obey_missing_viewpoint_route(self):
        for mode,result in (('hold','owner_viewpoint_pending'),('auto_draft','draft_preview_only')):
            with patch.dict(os.environ,{'OJIRAP_MISSING_VIEWPOINT_MODE':mode}), \
                 patch.object(c,'missing_viewpoint',return_value=result) as route:
                self.assertEqual(c.produce(schedule_tomorrow=True),result)
                route.assert_called_once()
        self.pre.assert_not_called()

    def test_recovery_and_manual_default_never_take_channel_path(self):
        with self.assertRaisesRegex(ov.ViewpointPending,'date_scoped'):
            c.produce(schedule_tomorrow=True,expected_day=DAY)
        with patch.dict(os.environ,{'GITHUB_EVENT_NAME':'workflow_dispatch','OJIRAP_MISSING_VIEWPOINT_MODE':'channel_commentary'}):
            self.assertEqual(c.produce(schedule_tomorrow=True),'owner_viewpoint_pending')
        self.pre.assert_not_called()

    def test_opinion_attribution_change_blocks_before_review_and_no_title_leak(self):
        manifest={'stories':[{'topic_key':KEYS[0],'category':'society'},{'topic_key':KEYS[1],'category':'science'}]}
        jobs=[job(),job(KEYS[1],'science')]
        jobs[0]['scenes'][0].update(narration='FAKE_UNKNOWN_CEO_OPINION')
        with patch.object(c.p,'collect',return_value={'path':'trend'}),patch.object(c.p,'read',return_value={}), \
             patch.object(c,'collect_metrics'),patch.object(c,'stage_checkpoint',return_value=(('draft',[]),'sha')), \
             patch.object(c,'guarded_research_manifest',return_value=manifest),patch.object(c,'guarded_draft_validation',return_value=jobs), \
             patch.object(c,'review_jobs') as review,patch.object(c,'publish_reviewed') as publish:
            with self.assertRaisesRegex(ov.ViewpointPending,'channel_commentary_changed_in_draft') as caught:
                c.produce(schedule_tomorrow=True)
        self.assertNotIn('FAKE_UNKNOWN_CEO_OPINION',str(caught.exception))
        review.assert_not_called();publish.assert_not_called()

    def test_last_upload_boundary_never_accepts_tamper_manual_packet_or_wrong_time(self):
        j=job()
        with patch.object(c.urllib.request,'urlopen') as net:
            for env,at,change in (
                    ({},None,{}), ({},c.morning_release(DAY)+dt.timedelta(minutes=1),{}),
                    ({'GITHUB_EVENT_NAME':'workflow_dispatch'},c.morning_release(DAY),{}),
                    ({'OJIRAP_MISSING_VIEWPOINT_MODE':'hold'},c.morning_release(DAY),{}),
                    ({'OJIRAP_VIEWPOINT_PACKET':packet()},c.morning_release(DAY),{}),
                    ({'OJIRAP_VIEWPOINT_PACKET':packet(count=1)},c.morning_release(DAY),{}),
                    ({},c.morning_release(DAY),{'headline':'대표의 견해'}),
                    ({},c.morning_release(DAY),{'source_indices':[0]}),
                    ({},c.morning_release(DAY),{'narration':'시청자 모두 같은 생각입니다.'})):
                with self.subTest(env=env,change=change),patch.dict(os.environ,env):
                    modified={**j,'scenes':[{**j['scenes'][0],**change}]}
                    with self.assertRaises(ov.ViewpointPending):
                        c.upload(Path('/unused'),modified,'fake',publish_at=at,channel_commentary=True)
            net.assert_not_called()

    def test_full_native_inventory_short_circuits_before_paid_production(self):
        self.room.return_value=False
        with patch.object(c,'openai') as paid,patch.object(c,'publish_reviewed') as publish:
            self.assertEqual(c.produce(schedule_tomorrow=True),'reserved_existing')
        self.pre.assert_not_called()
        paid.assert_not_called()
        publish.assert_not_called()

    def test_pre_render_gate_rechecks_attribution_after_editorial_review(self):
        release=c.morning_release(DAY)
        j=job()
        j['scenes'][0]['body']='사장님이 찬성합니다.'
        rec={'jobs':[j],'scheduled_for':c.youtube_time(release)}
        ledger={'days':{DAY:rec},'publications':[]}
        with patch.object(c.p,'read',return_value={}),patch.object(c.p,'write'), \
             patch.object(c,'validate_batch'), patch.object(c,'download_media') as download, \
             patch.object(c.media_renderer,'render') as render,patch.object(c,'upload') as upload:
            with self.assertRaisesRegex(ov.ViewpointPending,'channel_commentary_not_authorized'):
                c.publish_reviewed(ledger,'sha',DAY,publish_at=release,channel_commentary=True)
        download.assert_not_called();render.assert_not_called();upload.assert_not_called()

    def scheduled_upload_fixture(self, original, readback, *, commentary=True, error=None, backup_day=None):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            (folder/'short.mp4').write_bytes(b'fixture')
            c.p.write(folder/'upload-metadata.json',{'title':'test','description':original,'language':'ko'})
            j=job()
            if not commentary:
                j['scenes'][0]['narration']=VOICES[0]
            release=c.morning_release(DAY)
            receipt={'id':VIDEO,'snippet':{'channelId':j['channel_id']},'status':{
                'privacyStatus':'private','publishAt':c.youtube_time(release),'uploadStatus':'processed'}}
            confirmed={**receipt,'snippet':{**receipt['snippet'],'description':readback}}
            with patch.dict(os.environ,{'OJIRAP_VIEWPOINT_PACKET':packet('2026-12-08' if commentary else DAY)}), \
                 patch.object(c.urllib.request,'urlopen') as init, \
                 patch.object(c,'http',side_effect=[receipt,{'items':[confirmed]}]) as send:
                init.return_value.__enter__.return_value.headers={'Location':'https://www.googleapis.com/upload-example'}
                if error:
                    with self.assertRaisesRegex(RuntimeError,error):
                        c.upload(folder,j,'fixture',publish_at=release,
                                 channel_commentary=commentary,backup_day=backup_day)
                    pending = c.p.read(folder/'upload-receipt.json')
                    self.assertEqual(pending['video_id'],VIDEO)
                    self.assertEqual(pending['publish_at'],c.youtube_time(release))
                else:
                    self.assertEqual(c.upload(folder,j,'fixture',publish_at=release,
                                              channel_commentary=commentary,backup_day=backup_day),VIDEO)
            sent=json.loads(init.call_args.args[0].data)
            init.assert_called_once()
            self.assertEqual(sent['status']['privacyStatus'],'private')
            self.assertEqual(sent['status']['publishAt'],c.youtube_time(release))
            self.assertEqual(send.call_count,2)
            return sent['snippet']['description']

    def test_channel_mode_uses_real_upload_gate_and_exact_youtube_readback(self):
        original='가상 기사 설명\n\nSources:\nhttps://example.com/source'
        labeled='채널 논평\n\n'+original
        self.assertEqual(self.scheduled_upload_fixture(original,labeled),labeled)

    def test_channel_label_already_at_top_is_not_duplicated(self):
        labeled='채널 논평\n\n가상 기사 설명'
        self.assertEqual(self.scheduled_upload_fixture(labeled,labeled),labeled)

    def test_channel_label_mismatch_in_readback_leaves_receipt_for_reconciliation(self):
        original='가상 기사 설명'
        dispatch={'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_REF':'refs/heads/main'}
        for env, backup_day in (({},None),(dispatch,DAY)):
            with self.subTest(backup_day=backup_day),patch.dict(os.environ,env):
                self.assertEqual(self.scheduled_upload_fixture(
                    original,original,error='channel commentary label missing in readback',
                    backup_day=backup_day),'채널 논평\n\n'+original)

    def test_exact_owner_opinion_upload_does_not_add_channel_label(self):
        original='승인 의견이 반영된 가상 기사 설명'
        self.assertEqual(self.scheduled_upload_fixture(original,original,commentary=False),original)

    def test_validated_backup_opens_final_upload_gate_only_for_proven_day_on_main(self):
        env = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main'}
        with patch.dict(os.environ, env):
            with patch.object(c.urllib.request, 'urlopen') as net:
                for ref, backup_day in (('refs/heads/main', None),
                                        ('refs/heads/main', '2026-12-10'),
                                        ('refs/heads/qa-other', DAY)):
                    with self.subTest(ref=ref, backup_day=backup_day), \
                         patch.dict(os.environ, {'GITHUB_REF': ref}):
                        with self.assertRaisesRegex(ov.ViewpointPending, 'channel_commentary_not_authorized'):
                            c.upload(Path('/unused'), job(), 'fixture', publish_at=c.morning_release(DAY),
                                     channel_commentary=True, backup_day=backup_day)
                net.assert_not_called()
            original='가상 기사 설명'
            labeled='채널 논평\n\n'+original
            for initial in (original,labeled):
                with self.subTest(initial=initial):
                    sent=self.scheduled_upload_fixture(initial,labeled,backup_day=DAY)
                    self.assertEqual(sent,labeled)
                    self.assertEqual(sent.splitlines().count('채널 논평'),1)
