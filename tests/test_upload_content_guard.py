import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import cloud_runner as oj
import ojirap_public_journal as public
import upload_content_guard as guard
from test_ojirap_only import active
from world_kitchen import daily as kitchen

DAY = '2026-12-07'
CHANNEL = 'UC' + 'W'*22
OTHER_CHANNEL = 'UC' + 'Q'*22
NOW = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)


def evidence(**overrides):
    return dict(day=DAY, channel_id=CHANNEL, video_sha256='1'*64,
                title_key=guard.title_key('오늘의 제목'), opening_key='3'*64,
                opening_scheme=guard.SCHEME) | overrides


class ContentGuard(unittest.TestCase):
    def test_normalizes_wrapping_unicode_and_spacing_not_decimal_or_quantities(self):
        self.assertEqual(guard.title_key('\"A　오늘의  제목！\"'), guard.title_key('a 오늘의 제목'))
        self.assertNotEqual(guard.title_key('할인 7.5%'), guard.title_key('할인 75%'))

    def test_channel_and_kst_release_date_bound(self):
        x = evidence()
        guard.check(evidence=x, previous=[dict(x, channel_id=OTHER_CHANNEL),
                                           dict(x, day='2026-12-06', video_sha256='2'*64)])
        for row, code in (
            (dict(x, day='2026-12-06'), 'duplicate_video_sha256'),
            (dict(x, video_sha256='2'*64, opening_key='4'*64), 'duplicate_same_day_title'),
            (dict(x, video_sha256='2'*64, title_key='4'*64), 'duplicate_same_day_opening_3s'),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(guard.ContentConflict, code):
                guard.check(evidence=x, previous=[row])

    def test_retry_does_not_bypass_exact_matches_or_count_legacy_as_matches(self):
        x = evidence()
        guard.check(evidence=x, previous=[{'day':DAY, 'channel_id':CHANNEL},
                                           dict(x, opening_scheme='different', title_key=None, video_sha256=None)])
        with self.assertRaisesRegex(guard.ContentConflict, 'duplicate_video_sha256'):
            guard.check(evidence=x, previous=[dict(x, video_sha256='2'*64), x])
        with self.assertRaisesRegex(guard.ContentConflict, 'content_guard_scope_invalid'):
            guard.check(evidence=dict(x, day='20261207'), previous=[])
        with self.assertRaisesRegex(guard.ContentConflict, 'duplicate_same_day_title'):
            guard.check_title(day=DAY, channel_id=CHANNEL, title='오늘의 제목!', previous=[x])

    def test_missing_and_truncated_fingerprints_fail_closed(self):
        with patch.object(guard.subprocess,'run',side_effect=OSError), self.assertRaisesRegex(
                guard.ContentConflict,'opening_fingerprint_unavailable'):
            guard.opening_key('no-media.mp4')
        with patch.object(guard.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout=b'bad')), \
                self.assertRaisesRegex(guard.ContentConflict,'opening_fingerprint_incomplete'):
            guard.opening_key('no-media.mp4')

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg unavailable')
    def test_real_media_distinguishes_repackaged_duplicate_opening_from_new_opening(self):
        def render(path, color, metadata):
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                            f'color={color}:s=120x200:d=4:r=30','-c:v','mpeg4',
                            '-metadata', 'comment='+metadata,str(path)],
                           check=True, capture_output=True, timeout=15)
        with tempfile.TemporaryDirectory() as folder:
            a,b,c=[Path(folder)/(n+'.mp4') for n in 'abc']
            render(a, 'red','one');render(b,'red','two');render(c,'blue','three')
            prepared=[guard.make_evidence(path, day=DAY, channel_id=CHANNEL, title=title)
                      for path,title in zip((a,b,c),('First','Second','Third'))]
        self.assertNotEqual(prepared[0]['video_sha256'], prepared[1]['video_sha256'])
        self.assertEqual(prepared[0]['opening_key'], prepared[1]['opening_key'])
        with self.assertRaisesRegex(guard.ContentConflict,'duplicate_same_day_opening_3s'):
            guard.check(evidence=prepared[1], previous=[prepared[0]])
        guard.check(evidence=prepared[2], previous=prepared[:2])

    def test_privacy_journal_keeps_digests_without_title_and_historical_kitchen_sha(self):
        x = evidence()
        row = {'channel':'ojirap', 'channel_id':CHANNEL, 'video_id':'a1234567890',
               'title':'private', 'upload_content':x}
        trim = public.row_view(row)
        self.assertNotIn('title', trim)
        self.assertNotIn('title_key', trim['upload_content'])
        self.assertEqual(trim['upload_content']['video_sha256'], x['video_sha256'])
        self.assertEqual(guard.ojirap_history({'publications':[trim]}), [trim['upload_content']])
        record = {'status':'scheduled','video_id':'a1234567890','video_sha256':x['video_sha256']}
        self.assertEqual(guard.kitchen_history({DAY:record}, CHANNEL)[0]['video_sha256'], x['video_sha256'])
        self.assertEqual(guard.kitchen_history({DAY:dict(record,status='upload_submitted')}, CHANNEL), [])

    def test_manual_review_may_be_reused_only_for_same_bytes_scope_and_policy(self):
        x = evidence()
        receipt = dict(policy=guard.MANUAL_POLICY, status='PASS_FINAL', day=DAY, channel_id=CHANNEL,
                       reviewer='editor-a', checked_at=NOW.isoformat(), input_sha256='a'*64,
                       video_sha256=x['video_sha256'], listening_reviewed=True, visual_reviewed=True, issues=[])
        args = dict(evidence=x, input_sha256='a'*64, approved_reviewers={'editor-a'},
                    now=NOW + timedelta(minutes=4))
        self.assertTrue(guard.reusable_final_qa(receipt, **args))
        for changed in ({'reviewer':'other'},{'status':'PASS_PRE_RENDER_ONLY'},{'day':'2026-12-08'},
                        {'input_sha256':'f'*64},{'video_sha256':'f'*64},{'channel_id':OTHER_CHANNEL},
                        {'listening_reviewed':False},{'visual_reviewed':False},{'policy':'outdated'},
                        {'checked_at':(NOW-timedelta(days=2)).isoformat()},
                        {'checked_at':(NOW+timedelta(minutes=5)).isoformat()}):
            with self.subTest(changed=changed):
                self.assertFalse(guard.reusable_final_qa(dict(receipt, **changed), **args))

    def test_ojirap_second_same_day_title_skips_second_paid_render_and_upload(self):
        jobs = active()
        day = jobs[0]['id'][:10]
        jobs[1]['title'] = jobs[0]['title']+'!'
        media = {}
        for job in jobs:
            for ix, scene in enumerate(job['scenes']):
                key = job['id']+str(ix)
                scene['media'] = key
                media[key] = {'topic_key':job['topic_key'],'channel':'ojirap','relevance_verified':True}
        ledger = {'days':{day:{'jobs':jobs,'media':media}},'publications':[]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(oj.p,'ROOT',Path(tmp)), \
             patch.object(oj,'journal_put',return_value='sha'), patch.object(oj,'download_media'), \
             patch.object(oj.daily_graphics,'ensure'), patch.object(oj.owner_viewpoint,'exact',return_value=True), \
             patch.object(oj.media_renderer,'render') as render, patch.object(oj,'youtube_token',return_value='test'), \
             patch.object(oj,'verify_channel'), patch.object(oj,'upload',return_value='a1234567890') as upload, \
             patch.object(guard,'make_evidence',side_effect=lambda _file, *, day, channel_id, title: evidence(
                 day=day, channel_id=channel_id, title_key=guard.title_key(title))):
            oj.publish_reviewed(ledger,'sha',day)
        self.assertEqual(render.call_count, 1)
        self.assertEqual(upload.call_count, 1)
        self.assertEqual(ledger['days'][day]['publication_exclusions'][0]['codes'], ['duplicate_same_day_title'])

    def test_kitchen_same_file_from_earlier_date_never_submits(self):
        old = {'2026-12-05':{'status':'scheduled','video_id':'a1234567890','video_sha256':'1'*64}}
        stamp = datetime(2026,12,6,13,50,tzinfo=kitchen.KST)
        future = stamp.date()+timedelta(days=1)
        records = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(kitchen,'ROOT',Path(tmp)), \
             patch.object(kitchen,'datetime',wraps=datetime) as clock, \
             patch.object(kitchen,'read_ledger',return_value=(old,'sha')), \
             patch.object(kitchen,'write_ledger',side_effect=lambda ledger,*_: records.append(copy.deepcopy(ledger)) or 'sha'), \
             patch.object(kitchen,'preflight',return_value=('t','UU')), patch.object(kitchen,'find_existing',return_value=None), \
             patch.object(kitchen,'prepare',return_value={'dish':'test','title':'test'}), \
             patch.object(kitchen,'render_reviewed',return_value=Path(tmp)/'fake.mp4'), \
             patch.object(kitchen,'upload') as upload, \
             patch.object(guard,'make_evidence',side_effect=lambda _file, *, day, channel_id, title: evidence(
                 day=day, channel_id=channel_id, title_key=guard.title_key(title))):
            clock.now.return_value = stamp
            self.assertEqual(kitchen.run(stamp,target_date=future),'held')
        upload.assert_not_called()
        self.assertEqual([x[DAY]['status'] for x in records],['planning','held'])
        self.assertEqual(records[-1][DAY]['reason'],'duplicate_video_sha256')
