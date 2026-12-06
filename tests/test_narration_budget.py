"""Offline budget/CAS and per-piece fallback tests. No production ledger or TTS."""
import base64
import copy
import datetime as dt
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import cloud_runner as oj
import narration_budget as guard
import ojirap_public_journal as private
from world_kitchen import daily as kitchen

DAY = '2026-12-06'
TARGET = '2026-12-07'
CAP = {'SHORTS_DAILY_TTS_CREDITS': '1800', 'GITHUB_REPOSITORY':'example/test'}
HEAD = '7' * 40
NEXT = '8' * 40
ACCOUNT = {'character_count': 0, 'character_limit': 1800}
MODEL = 'eleven_multilingual_v2'


def encoded(data):
    return base64.b64encode(json.dumps(data).encode()).decode()


class CAS:
    def __init__(self, count=0, conflict=None, write_failure=None):
        self.blob = {'version': 1, 'days': {DAY: count}}
        self.conflict = conflict
        self.write_failure = write_failure
        self.puts = []
        self.gets = 0

    def http(self, url, body=None, headers=None, method=None):
        self.url = url
        if not method:
            assert url.endswith('state/narration-budget.json?ref=main')
            self.gets += 1
            return {'sha': HEAD, 'content': encoded(self.blob)}
        assert method == 'PUT' and body['sha'] == HEAD and body['branch'] == 'main'
        self.puts.append(body)
        if self.conflict is not None:
            self.blob['days'][DAY] = self.conflict
            self.conflict = None
            raise RuntimeError('api.github.com HTTP 409')
        if self.write_failure:
            raise RuntimeError(self.write_failure)
        self.blob = json.loads(base64.b64decode(body['content']))
        return {'content': {'sha': NEXT}}


class SharedCounterTests(unittest.TestCase):
    def reserve(self, cas, units, account=ACCOUNT):
        with patch.dict(os.environ,CAP,clear=True), patch.object(guard,'production_day',return_value=DAY):
            return guard.reserve_hosted(cas.http, {}, account, MODEL, ['가' * units])

    def test_both_channels_share_actual_production_day_and_cap(self):
        cas=CAS(1000)
        self.assertEqual(self.reserve(cas,500), DAY)
        self.assertEqual(self.reserve(cas,300), DAY)
        self.assertEqual(cas.blob, {'version':1,'days':{DAY:1800}})
        self.assertNotIn(TARGET,cas.blob['days'])
        with self.assertRaisesRegex(guard.NarrationDeferred,'daily_cap'):
            self.reserve(cas,1)
        self.assertEqual(len(cas.puts),2)

    def test_balance_is_conservatively_reserved_for_concurrent_jobs(self):
        cas=CAS(200)
        with self.assertRaisesRegex(guard.NarrationDeferred,'included_balance'):
            self.reserve(cas,100,{'character_count':0,'character_limit':299})
        self.assertFalse(cas.puts)

    def test_conflict_reloads_instead_of_overwriting_other_channel(self):
        cas=CAS(1000,conflict=1550)
        with self.assertRaisesRegex(guard.NarrationDeferred,'daily_cap'):
            self.reserve(cas,300)
        self.assertEqual((cas.gets,len(cas.puts)),(2,1))
        self.assertEqual(cas.blob['days'][DAY],1550)

    def test_definite_conflict_can_admit_an_affordable_request(self):
        cas=CAS(500,conflict=750)
        self.reserve(cas,250)
        self.assertEqual(cas.blob['days'][DAY],1000)
        self.assertEqual((cas.gets,len(cas.puts)),(2,2))

    def test_ambiguous_write_does_not_retry(self):
        cas=CAS(write_failure='Network request failed')
        with self.assertRaisesRegex(RuntimeError,'reservation not verified'):
            self.reserve(cas,250)
        self.assertEqual((cas.gets,len(cas.puts)),(1,1))

    def test_ambiguous_balance_and_malformed_config_do_not_spend(self):
        cas=CAS()
        with self.assertRaisesRegex(guard.NarrationDeferred,'unverified_balance'):
            self.reserve(cas,250,{'character_limit':1800})
        with patch.dict(os.environ,{**CAP,'SHORTS_DAILY_TTS_CREDITS':'-1'},clear=True):
            with self.assertRaisesRegex(RuntimeError,'Invalid SHORTS_DAILY_TTS_CREDITS'):
                guard.reserve_hosted(cas.http,{},ACCOUNT,MODEL,['가'])
        self.assertEqual((cas.gets,len(cas.puts)),(0,0))

    def test_unknown_models_fail_closed_and_total_includes_prefix_and_every_scene(self):
        self.assertEqual(guard.budget_units('eleven_v4',['[calm] 가','나🌊']),11)
        with self.assertRaisesRegex(guard.NarrationDeferred,'unsupported_model'):
            guard.budget_units('unknown_voice_model',['가'])
        with self.assertRaises(ValueError):
            guard.budget_units(MODEL,['가','  '])

    def test_provider_classification_ignores_permissions_or_throttling_without_exact_code(self):
        self.assertTrue(guard.quota_response(401,b'{"detail":{"status":"quota_exceeded","message":"not public"}}'))
        self.assertFalse(guard.quota_response(429,b'{"detail":{"status":"too_many_concurrent_requests"}}'))
        self.assertFalse(guard.quota_response(401,b'{"detail":{"status":"invalid_api_key"}}'))
        self.assertFalse(guard.quota_response(429,b'quota_exceeded from unrelated request'))
        self.assertFalse(guard.quota_response(503,b'{"detail":{"status":"quota_exceeded"}}'))

    def test_midnight_does_not_debit_yesterday_or_start_remaining_speech(self):
        cas=CAS()
        with patch.dict(os.environ,CAP,clear=True), patch.object(guard,'production_day',side_effect=[DAY,DAY,TARGET]):
            with self.assertRaisesRegex(guard.NarrationDeferred,'production_day_closed'):
                guard.reserve_hosted(cas.http,{},ACCOUNT,MODEL,['가'])
        self.assertFalse(cas.puts)
        with guard.reserved_speech(DAY), patch.object(guard,'production_day',return_value=TARGET):
            with self.assertRaisesRegex(guard.NarrationDeferred,'production_day_closed'):
                guard.assert_submission_day()
        guard.assert_submission_day()

    def test_public_budget_counter_and_status_do_not_copy_editorial_text(self):
        cas=CAS()
        self.reserve(cas,150)
        self.assertEqual(set(cas.blob), {'days','version'})
        data=private.day_view({'status':'narration_budget_deferred','narration_defer_count':1,
            'narration_defer_reason':'daily_cap','jobs':[{'narration':'개인 의견'}]})
        self.assertEqual(data, {private.MARKER:True,'status':'narration_budget_deferred',
                               'narration_defer_count':1,'narration_defer_reason':'daily_cap'})


class FallbackTests(unittest.TestCase):
    def test_ojirap_schedules_affordable_reviewed_job_and_defers_other(self):
        media={}
        jobs=[]
        for j in ('good','long'):
            m={'relevance_verified':True,'topic_key':j,'channel':'ojirap'}
            media[j]=m
            jobs.append({'id':j,'topic_key':j,'channel':'ojirap','category':'culture','title':j,
                         'channel_id':'UC'+'a'*22,'scenes':[{'media':j}]})
        publish=dt.datetime(2026,12,7,8,tzinfo=guard.KST)
        now=dt.datetime(2026,12,6,17,tzinfo=guard.KST)
        ledger={'publications':[],'days':{TARGET:{'status':'reviewed','jobs':jobs,'media':media,
                'scheduled_for':oj.youtube_time(publish)}}}
        def save(v, sha):
            return sha
        def budget(*args):
            if args[-1] == ['long']:
                raise guard.NarrationDeferred('daily_cap')
            return DAY
        with tempfile.TemporaryDirectory() as root, ExitStack() as s:
            for name,result in {'ojirap_upcoming_room':True,'recent_topics':set(),
                                'graphics_only_ojirap':False,'youtube_token':'t',
                                'verify_channel':True,'gh_headers':{},'upload':'yx1_4567890',
                                'reserve_hosted':None}.items():
                if name == 'reserve_hosted':
                    s.enter_context(patch.object(oj,name,side_effect=budget))
                else:
                    s.enter_context(patch.object(oj,name,return_value=result))
            for name in ('assert_no_unresolved_additional','validate_batch','assert_additional_day_budget','download_media'):
                s.enter_context(patch.object(oj,name))
            s.enter_context(patch.object(oj,'journal_put',side_effect=save))
            s.enter_context(patch.object(oj.p,'ROOT',Path(root)))
            s.enter_context(patch.object(oj.p,'now',return_value=now))
            s.enter_context(patch.object(oj.p,'subscription',return_value=ACCOUNT))
            s.enter_context(patch.object(oj.p,'paid_speech_input',side_effect=lambda j,c:(j['id'],MODEL)))
            s.enter_context(patch.object(oj.owner_viewpoint,'read',return_value={}))
            s.enter_context(patch.object(oj.owner_viewpoint,'exact',return_value=True))
            s.enter_context(patch.object(oj.daily_graphics,'ensure'))
            render=s.enter_context(patch.object(oj.media_renderer,'render'))
            from tests.upload_content_fixtures import content_for_mock_render
            s.enter_context(patch.object(oj.upload_content_guard,'make_evidence',side_effect=content_for_mock_render))
            s.enter_context(patch.dict(os.environ,CAP,clear=True))
            with self.assertRaisesRegex(guard.NarrationDeferred,'daily_cap'):
                oj.publish_reviewed(ledger,'sha',TARGET,publish_at=publish)
        self.assertEqual(render.call_count,1)
        self.assertEqual(render.call_args.args[0].name,'good.json')
        self.assertEqual(ledger['days'][TARGET]['status'],'narration_budget_deferred')
        self.assertEqual(ledger['days'][TARGET]['narration_defer_count'],1)
        self.assertEqual([u['job_id'] for u in ledger['days'][TARGET]['scheduled_uploads']],['good'])
        self.assertEqual(ledger['publications'],[])

    def test_kitchen_shortage_never_starts_images_or_narration(self):
        episode={'scenes':[{'narration':'하나'},{'narration':'둘'}]}
        with patch.dict(os.environ,CAP,clear=True), patch.object(kitchen,'gh_headers',return_value={}), \
             patch.object(kitchen,'narration_account',return_value=ACCOUNT), \
             patch.object(kitchen,'reserve_hosted',side_effect=guard.NarrationDeferred('daily_cap')) as reserve, \
             patch.object(kitchen,'openai_image') as images,patch.object(kitchen,'narrate') as tts:
            with self.assertRaisesRegex(guard.NarrationDeferred,'daily_cap'):
                kitchen.render_reviewed(episode,Path('/unused'))
        self.assertEqual(reserve.call_args.args[-1], ['하나','둘'])
        images.assert_not_called()
        tts.assert_not_called()

    def test_kitchen_budget_defer_is_not_a_quality_rejection_or_same_day_paid_retry(self):
        ledger={}
        writes=[]
        now=dt.datetime(2026,12,6,17,tzinfo=guard.KST)
        def save(value, sha, day):
            writes.append(copy.deepcopy(value[day]))
            return 'sha'
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,CAP,clear=True), \
             patch.object(kitchen,'ROOT',Path(root)), patch.object(kitchen,'read_ledger',return_value=(ledger,'sha')), \
             patch.object(kitchen,'write_ledger',side_effect=save),patch.object(kitchen,'preflight',return_value=('token','uploads')), \
             patch.object(kitchen,'find_existing',return_value=None),patch.object(kitchen,'narration_account',return_value=ACCOUNT), \
             patch.object(kitchen,'prepare',return_value={}) as prep, \
             patch.object(kitchen,'render_reviewed',side_effect=guard.NarrationDeferred('daily_cap')), \
             patch.object(kitchen,'upload') as upload:
            results=[kitchen.run(now,target_date=dt.date.fromisoformat(TARGET)) for _ in range(2)]
        self.assertEqual(results,['narration_budget_deferred']*2)
        self.assertEqual(prep.call_count,1)
        self.assertEqual(writes[-1]['attempts'],1)
        self.assertNotIn('rejected_dishes',writes[-1])
        upload.assert_not_called()
