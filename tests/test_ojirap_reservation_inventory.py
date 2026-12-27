import datetime as dt
import os
import unittest
from unittest.mock import patch

import cloud_runner as c
import ojirap_reservation_inventory as inventory
from upload_content_fixtures import content_for_mock_render

CHANNEL = 'expected-channel'
A, B, C = 'manualA0001', 'manualB0002', 'midnightxyz'
DAY = '2026-12-06'
UTC_SLOT = '2026-12-05T23:00:00Z'
D = c.morning_release(DAY)


def response(*ids,next_page=None):
    return {'items':[{'contentDetails':{'videoId':vid}} for vid in ids],
            **({'nextPageToken':next_page} if next_page else {})}


def vid(video_id, stamp=UTC_SLOT, channel=CHANNEL, privacy='private', processing='processed'):
    return {'id':video_id,'snippet':{'channelId':channel},
            'status':{'privacyStatus':privacy,'uploadStatus':processing,
                      **({'publishAt':stamp} if stamp else {})}}


MINE = {'items':[{'id':CHANNEL,'contentDetails':{'relatedPlaylists':{'uploads':'UUfixture'}}}]}


class ReservationInventory(unittest.TestCase):
    def scan(self,*calls):
        with patch.object(c,'http',side_effect=calls) as http:
            result=inventory.scan(c.http,'fixture',CHANNEL,D,c.read_youtube_time)
        return result,http

    def test_checked_exact_time_and_channel_across_pages(self):
        result,http=self.scan(MINE,response(A,C,next_page='page2'),
            {'items':[vid(A),vid(C,'2026-12-06T23:00:00Z')]},response(B),{'items':[vid(B)]})
        self.assertEqual(result,{A,B})
        self.assertEqual(http.call_count,5)
        self.assertIn('pageToken=page2',http.call_args_list[3].args[0])

    def test_wrong_channel_or_unreadable_inventory_hold(self):
        for videos,msg in [({'items':[]},'omitted'),({'items':[vid(A,channel='other')]},'mismatch'),
                           ({'items':[vid(A,processing='failed')]},'off-slot'),
                           ({'items':[vid(A,'2026-12-05T23:01:00Z')]},'off-slot')]:
            with self.subTest(msg=msg),self.assertRaisesRegex(RuntimeError,msg):
                self.scan(MINE,response(A),videos)

    def test_bound_never_treats_partial_inventory_as_empty(self):
        with patch.object(inventory,'MAX_PAGES',1),self.assertRaisesRegex(RuntimeError,'safety bound'):
            self.scan(MINE,response(A,next_page='more'),{'items':[vid(A,None)]})

    def test_full_external_pair_stops_before_research_or_writes(self):
        now=dt.datetime.fromisoformat('2026-12-05T21:00:00+09:00')
        ledger={'days':{},'publications':[]}
        with patch.dict(os.environ,{'PUBLIC_UPLOADS_ENABLED':'true','GITHUB_EVENT_NAME':'workflow_dispatch'}), \
             patch.object(c.p,'now',return_value=now), patch.object(c,'journal_get',return_value=(ledger,'sha')), \
             patch.object(c,'youtube_token',return_value='fixture'), patch.object(inventory,'scan',return_value={A,B}), \
             patch.object(c,'preflight') as pre, patch.object(c,'openai') as paid, patch.object(c,'journal_put') as write:
            c.produce(schedule_tomorrow=True)
        pre.assert_not_called()
        paid.assert_not_called()
        write.assert_not_called()

    def test_external_half_never_fills_but_exact_own_one_may_continue(self):
        with patch.object(inventory,'scan',return_value={A}):
            with self.assertRaisesRegex(RuntimeError,'external reservation'):
                c.ojirap_upcoming_room(DAY,{},token='fixture')
            self.assertTrue(c.ojirap_upcoming_room(DAY,{'scheduled_uploads':[{'video_id':A}]},token='fixture'))
            with self.assertRaisesRegex(RuntimeError,'missing'):
                c.ojirap_upcoming_room(DAY,{'scheduled_uploads':[{'video_id':B}]},token='fixture')

    def test_manual_pair_appearing_during_render_never_inserts(self):
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        at=dt.datetime.fromisoformat("2026-12-05T21:00:00+09:00")
        job=dict(id=DAY+"-ojirap-1",channel="ojirap",channel_id="UC"+"F"*22,
                 topic_key="first",title="Fixture",scenes=[{"media":"frame"}])
        record=dict(scheduled_for=UTC_SLOT,jobs=[job],media={})
        ledger=dict(days={DAY:record},publications=[])
        with TemporaryDirectory() as root, ExitStack() as stack:
            def setmock(obj,key,**kwargs):return stack.enter_context(patch.object(obj,key,**kwargs))
            setmock(c.p,"ROOT",new=Path(root))
            setmock(c.p,"cfg",return_value={"channels":{"ojirap":{"channel_id":CHANNEL}}})
            setmock(c.p,"read",return_value={"frame":{"relevance_verified":True,"topic_key":"first"}})
            setmock(c.p,"write")
            setmock(c.p,"now",return_value=at)
            setmock(c,"assert_no_unresolved_additional")
            setmock(c,"assert_additional_day_budget")
            setmock(c,"recent_topics",return_value=set())
            setmock(c,"validate_batch")
            setmock(c,"news_publication_blocked",return_value=False)
            setmock(c.owner_viewpoint,"exact",return_value=True)
            setmock(c,"graphics_only_ojirap",return_value=False)
            setmock(c,"media_matches_channel",return_value=True)
            setmock(c.daily_graphics,"ensure")
            setmock(c,"download_media")
            setmock(c,"journal_put",return_value="sha")
            setmock(c,"youtube_token",return_value="fixture")
            setmock(c,"verify_channel",return_value=CHANNEL)
            render=setmock(c.media_renderer,"render")
            setmock(c.upload_content_guard,"make_evidence",side_effect=content_for_mock_render)
            scan=setmock(inventory,"scan",side_effect=[set(),set(),{A,B}])
            upload=setmock(c,"upload")
            c.publish_reviewed(ledger,"sha",DAY,publish_at=D)
        self.assertEqual(scan.call_count,3)
        render.assert_called_once()
        upload.assert_not_called()
        self.assertFalse(record.get("scheduled_uploads"))


EVENING_UTC = '2026-12-06T09:00:00Z'  # 2026-12-06 18:00 KST
E = c.evening_release(DAY)


class MorningEveningSlots(unittest.TestCase):
    """Owner decision 2026-12-24: Ojirap posts at 08:00 and 18:00 KST."""
    def scan(self, *calls, evening=E):
        with patch.object(c,'http',side_effect=calls):
            return inventory.scan(c.http,'fixture',CHANNEL,D,c.read_youtube_time,evening=evening)

    def test_slots_are_0800_and_1800_kst(self):
        self.assertEqual(c.youtube_time(E), EVENING_UTC)
        self.assertEqual(c.release_slots(DAY), (D, E))

    def test_evening_reservation_is_accepted_but_other_times_still_stop(self):
        self.assertEqual(self.scan(MINE,response(A,B),{'items':[vid(A),vid(B,EVENING_UTC)]}),{A,B})
        for stamp in ('2026-12-06T03:00:00Z','2026-12-06T09:01:00Z'):
            with self.subTest(stamp=stamp),self.assertRaisesRegex(RuntimeError,'off-slot'):
                self.scan(MINE,response(B),{'items':[vid(B,stamp)]})
        with self.assertRaisesRegex(RuntimeError,'off-slot'):
            self.scan(MINE,response(B),{'items':[vid(B,EVENING_UTC,privacy='public')]})

    def test_without_evening_argument_only_morning_counts(self):
        with self.assertRaisesRegex(RuntimeError,'off-slot'):
            self.scan(MINE,response(B),{'items':[vid(B,EVENING_UTC)]},evening=None)

    def test_manual_morning_and_evening_pair_fills_the_day(self):
        calls=[MINE,response(A,B),{'items':[vid(A),vid(B,EVENING_UTC)]}]
        with patch.object(c,'http',side_effect=calls), \
             patch.object(c.p,'cfg',return_value={'channels':{'ojirap':{'channel_id':CHANNEL}}}):
            self.assertFalse(c.ojirap_upcoming_room(DAY,{},token='fixture'))

    def test_one_external_evening_reservation_still_never_auto_fills(self):
        calls=[MINE,response(B),{'items':[vid(B,EVENING_UTC)]}]
        with patch.object(c,'http',side_effect=calls), \
             patch.object(c.p,'cfg',return_value={'channels':{'ojirap':{'channel_id':CHANNEL}}}), \
             self.assertRaisesRegex(RuntimeError,'external reservation'):
            c.ojirap_upcoming_room(DAY,{},token='fixture')

    def test_job_slot_follows_saved_batch_order(self):
        jobs=[{'id':DAY+'-ojirap-1'},{'id':DAY+'-ojirap-2'}]
        self.assertEqual(c.job_release(DAY,jobs,jobs[0]['id']),D)
        self.assertEqual(c.job_release(DAY,jobs,jobs[1]['id']),E)

    def test_completed_batch_verifies_each_row_at_its_own_slot(self):
        rows=[{'video_id':A,'scheduled_for':UTC_SLOT},{'video_id':B,'scheduled_for':EVENING_UTC}]
        stamps={A:UTC_SLOT,B:EVENING_UTC}
        def readback(video_id, token, channel_id):
            return {'status':{'privacyStatus':'private','publishAt':stamps[video_id],'uploadStatus':'processed'}}
        with patch.object(c,'youtube_token',return_value='fixture'), \
             patch.object(c,'verify_channel',return_value=CHANNEL), \
             patch.object(c,'read_scheduled_video',side_effect=readback):
            c.verify_completed_ojirap_batch({'scheduled_uploads':rows},DAY)
            stamps[B]=UTC_SLOT
            with self.assertRaisesRegex(RuntimeError,'no longer matches'):
                c.verify_completed_ojirap_batch({'scheduled_uploads':rows},DAY)
            with self.assertRaisesRegex(RuntimeError,'not 08:00 or 18:00'):
                c.verify_completed_ojirap_batch({'scheduled_uploads':[{'video_id':A,'scheduled_for':'2026-12-06T03:00:00Z'}]},DAY)
