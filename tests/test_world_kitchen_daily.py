"""CEO order 2026-11-25: 방구석 세계요리 runs end to end without a human step.

Offline only: every provider, YouTube and GitHub call is replaced by a fake.
"""
import copy
import io
import json
import os
import secrets
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

from world_kitchen import daily as a
from tests.upload_content_fixtures import content_for_mock_render
from world_kitchen import episode as e
from world_kitchen import providers as yt

DAY = '2026-11-26'
NOW = datetime(2026, 11, 26, 10, 7, tzinfo=a.KST)


def plan():
    return {
        'dish': '퀘사디아', 'country': '멕시코', 'title': '전자레인지 2분, 치즈 퀘사디아',
        'description': '또띠아와 치즈만 있으면 됩니다.\nAI로 만든 이미지와 음성을 사용했습니다.',
        'servings': 1, 'appliance': 'microwave',
        'ingredients': [{'name': '또띠아', 'amount': 1, 'unit': '장'}, {'name': '모차렐라 치즈', 'amount': 30, 'unit': 'g', 'substitute': '피자치즈'}],
        'korean_mart_note': '마트 피자치즈로 충분해요.', 'allergens': ['밀', '우유'],
        'steps': [{'text': '또띠아 반쪽에 치즈를 올리고 접어요', 'appliance': 'none', 'seconds': 0},
                  {'text': '접시에 담아 랩을 느슨하게 씌우고 700W 60초 데워요', 'appliance': 'microwave', 'seconds': 60}],
        'heating': {'seconds': {'700': 60, '1000': 40}, 'source': 'https://example.org/recipe-a',
                    'basis': '또띠아 1장, 치즈 30g', 'caveat': '1000W는 700W 시간을 비례 환산, 기기마다 차이',
                    'source_watts': 700, 'source_power_quote': '700W 60초 가열한다.',
                    'source_intervals': [{'seconds': 60, 'after': 'stop'}]},
        'sources': ['https://example.org/recipe-a', 'https://example.net/recipe-b'],
        'scenes': [
            {'kind': 'hero', 'title': '치즈 퀘사디아', 'body': '전자레인지면 끝', 'footer': '1인분', 'narration': '전자레인지만 있으면 퀘사디아가 됩니다.', 'english': 'All you need is a microwave.', 'image_prompt': 'Finished cheese quesadilla cut in wedges, no text'},
            {'kind': 'ingredients', 'title': '재료', 'body': '또띠아 1장, 치즈 30g', 'footer': '피자치즈도 OK', 'narration': '또띠아 한 장과 치즈 삼십 그램이면 돼요.', 'english': 'One tortilla and thirty grams of cheese.', 'image_prompt': 'Tortilla and shredded cheese on a counter, no text'},
            {'kind': 'step', 'title': '접기', 'body': '치즈 올리고 반 접기', 'footer': '가장자리 1cm 남기기', 'narration': '반쪽에 치즈를 올리고 접어 주세요.', 'english': 'Add cheese to one half and fold.', 'image_prompt': 'Hands folding a tortilla over cheese, no text'},
            {'kind': 'heating', 'title': '데우기', 'body': '700W 60초 · 1000W 40초', 'footer': '랩은 느슨하게', 'narration': '랩을 느슨하게 씌우고 칠백 와트에서 일 분 데워요.', 'english': 'Cover loosely and heat for one minute at 700W.', 'image_prompt': 'Plate with folded tortilla inside a microwave, no text'},
            {'kind': 'finish', 'title': '완성', 'body': '잘라서 바로 먹기', 'footer': '뜨거우니 조심', 'narration': '잘라서 따뜻할 때 드세요.', 'english': 'Cut and enjoy while warm.', 'image_prompt': 'Quesadilla wedges with melted cheese pull, no text'},
        ],
    }


class BuildEpisode(unittest.TestCase):
    def build(self, value):
        with tempfile.TemporaryDirectory() as d:
            return e.build_episode(value, DAY, Path(d))

    def test_valid_plan_meets_renderer_and_safety_guards(self):
        episode = self.build(plan())
        self.assertEqual(episode['scenes'][-1]['narration'], e.SIGNATURE)
        self.assertTrue(episode['description'].endswith('WK-20261126'))
        self.assertEqual(episode['heating']['seconds'], {'700': 60, '1000': 40})

    def test_content_problems_hold_not_alarm(self):
        cases = {
            'foil': lambda v: v['steps'].__setitem__(1, {**v['steps'][1], 'text': '호일에 싸서 700W 60초 전자레인지에 돌려요'}),
            'one source': lambda v: v.__setitem__('sources', ['https://example.org/recipe-a']),
            'no AI notice': lambda v: v.__setitem__('description', '설명만'),
            'time mismatch': lambda v: v['scenes'][3].__setitem__('body', '700W 90초 · 1000W 60초'),
            'too few scenes': lambda v: v.__setitem__('scenes', v['scenes'][:3]),
            'missing field': lambda v: v.pop('title'),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                value = plan()
                change(value)
                with self.assertRaises(e.Hold):
                    self.build(value)


class Timing(unittest.TestCase):
    def test_stovetop_plan_uses_cited_source_and_no_wattage(self):
        x = plan()
        x.update(dish='김치감자볶음', country='한국', appliance='stovetop',
                 stovetop_source=x['sources'][0], heating=None)
        x['steps'] = [{'text':'프라이팬에 감자를 넣어요.', 'appliance':'none', 'seconds':0},
                      {'text':'중불로 감자를 완전히 익혀요.', 'appliance':'stovetop',
                       'cookware':'pan', 'heat':'중불', 'seconds':0}]
        for scene in x['scenes']:
            scene['body'] = '중불로 완전히 익혀요'
        with tempfile.TemporaryDirectory() as folder:
            episode = e.build_episode(x, DAY, Path(folder))
            self.assertEqual(episode['appliance'], 'stovetop')
            self.assertNotIn('heating', episode)
            x['stovetop_source'] = 'https://unrelated.example/'
            with self.assertRaisesRegex(e.Hold, 'kitchen_stovetop_source'):
                e.build_episode(x, DAY, Path(folder))

    def test_durations_fit_renderer_limits(self):
        self.assertEqual(e.fit_durations([2.0, 3.0, 2.5, 3.0, 2.0, 2.5]), [2.35, 3.35, 2.85, 3.35, 2.35, 2.85])
        with self.assertRaises(e.Hold):
            e.fit_durations([1.0, 1.0, 1.0, 1.0])
        with self.assertRaises(e.Hold):
            e.fit_durations([14.0] * 6)

    def test_publish_at_19_or_soon_after_a_late_run(self):
        self.assertEqual(e.publish_time(NOW).hour, 19)
        late = datetime(2026, 11, 26, 18, 50, tzinfo=a.KST)
        self.assertEqual(e.publish_time(late), datetime(2026, 11, 26, 19, 10, tzinfo=a.KST))


class PriorDayAnchor(unittest.TestCase):
    def event(self, created, cron='7 12 * * *', **overrides):
        info = {'event':'schedule', 'head_branch':'main', 'id':1234, 'created_at':created}
        info.update(overrides)
        env = {'GITHUB_EVENT_NAME':'schedule', 'GITHUB_RUN_ID':'1234', 'GITHUB_TOKEN':'offline',
               'GITHUB_REPOSITORY':'owner/repo', 'KITCHEN_SCHEDULE':cron}
        return env, info

    def test_evening_and_late_after_midnight_are_same_slot(self):
        for created in ('2026-11-26T12:15:00Z', '2026-11-26T16:20:00Z'):
            env, info = self.event(created)
            with patch.dict(os.environ, env, clear=True), patch.object(a,'http',return_value=info) as http:
                self.assertEqual(a.scheduled_run_day(), date(2026,11,26))
            self.assertEqual(http.call_args.args[0], 'https://api.github.com/repos/owner/repo/actions/runs/1234')

    def test_unknown_schedule_or_wrong_run_identity_fails_closed(self):
        for cron, change in (('not a known cron', {}), ('7 12 * * *', {'head_branch':'other'})):
            env, info = self.event('2026-11-26T12:15:00Z', cron, **change)
            with patch.dict(os.environ, env, clear=True), patch.object(a,'http',return_value=info), \
                 self.assertRaises(RuntimeError):
                a.scheduled_run_day()

    def test_target_rolls_month_without_rolling_delayed_workflow(self):
        owner_day = date(2026,11,30)
        soon = datetime(2026,11,30,21,20,tzinfo=a.KST)
        delayed = soon + timedelta(hours=4)  # 12/1 01:20, overnight grace for the 12/1 release
        with patch.object(a,'run',return_value='scheduled') as produce, redirect_stdout(io.StringIO()):
            self.assertEqual(a.run_schedule_tomorrow(soon), 'scheduled')
            self.assertEqual(a.run_schedule_tomorrow(delayed), 'scheduled')
            self.assertEqual(produce.call_args_list[0].kwargs['target_date'], date(2026,12,1))
            self.assertEqual(produce.call_args_list[1].kwargs['target_date'], date(2026,12,1))
            self.assertEqual(a.run_schedule_tomorrow(soon.replace(hour=23,minute=11)), 'prior_day_window_closed')
            self.assertEqual(a.run_schedule_tomorrow(datetime(2026,12,1,7,30,tzinfo=a.KST)), 'before_window')
            self.assertEqual(produce.call_count, 2)

    def test_cli_modes_remain_separate(self):
        with patch.object(a,'run',return_value='manual') as manual, \
             patch.object(a,'run_private_test',return_value='private') as private, \
             patch.object(a,'run_schedule_tomorrow',return_value='scheduled') as scheduled:
            self.assertEqual(a.main([]),'manual')
            self.assertEqual(a.main(['--private-test']),'private')
            self.assertEqual(a.main(['--schedule-tomorrow']),'scheduled')
        for route in (manual,private,scheduled):
            route.assert_called_once_with()

    def test_workflow_crons_match_python_anchor_and_dispatch_stays_same(self):
        workflow = (a.ROOT / '.github/workflows/world-kitchen.yml').read_text()
        for cron in a.PRIOR_DAY_CRONS:
            self.assertIn(f"- cron: '{cron}'", workflow)
        self.assertEqual(workflow.count('- cron:'), len(a.PRIOR_DAY_CRONS))
        self.assertIn("github.event_name == 'schedule' && 'schedule_tomorrow'", workflow)
        self.assertIn('production) python -m world_kitchen.hosted ;;', workflow)
        self.assertIn('private_test) python -m world_kitchen.hosted --private-test ;;', workflow)


class ReservationEvidence(unittest.TestCase):
    VIDEO = 'a0123456789'
    CODE = 'WK-20261127'
    WHEN = datetime(2026,11,27,19,tzinfo=a.KST)

    def test_duplicate_search_only_exact_standalone_marker(self):
        def entry(code, vid):return {'snippet':{'description':'Title\n'+code,'resourceId':{'videoId':vid}}}
        variants = [entry('WKQA-20261127', 'b0123456789'),
                    entry('Note: WK-20261127', 'c0123456789'),
                    entry('WK-202611270', 'd0123456789')]
        with patch.object(yt,'http',return_value={'items':variants}):
            self.assertIsNone(yt.find_existing('token','UU',self.CODE))
        with patch.object(yt,'http',return_value={'items':variants+[entry(self.CODE,self.VIDEO)]}):
            self.assertEqual(yt.find_existing('token','UU',self.CODE), self.VIDEO)
        with patch.object(yt,'http',return_value={'items':[entry(self.CODE,self.VIDEO),entry(self.CODE,'e0123456789')]}):
            with self.assertRaisesRegex(RuntimeError,'Duplicate'):
                yt.find_existing('token','UU',self.CODE)

    def test_prior_day_unmarked_exact_and_off_time_reservations_fail_closed(self):
        page = {'items':[{'snippet':{'resourceId':{'videoId':self.VIDEO}}}]}
        item = {'id':self.VIDEO,'snippet':{'channelId':yt.TEMPLATE['channel_id']},
                'status':{'privacyStatus':'private','uploadStatus':'processed'}}
        for when, detail in (('2026-11-27T10:00:00.000Z','at target time'),
                             ('2026-11-27T05:00:00Z','at a different time')):
            with self.subTest(when=when), patch.dict(item['status'],publishAt=when), \
                    patch.object(yt,'http',side_effect=[page,{'items':[item]}]) as get:
                with self.assertRaisesRegex(RuntimeError,detail):
                    yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN)
                self.assertEqual(get.call_count,2)
                self.assertTrue(all(call.kwargs.get('method') is None and not call.args[1:]
                                    for call in get.call_args_list))

    def test_prior_day_empty_incomplete_and_wrong_channel(self):
        page = {'items':[{'snippet':{'resourceId':{'videoId':self.VIDEO}}}]}
        item = {'id':self.VIDEO,'snippet':{'channelId':'different channel'},
                'status':{'privacyStatus':'private','publishAt':'2026-11-27T10:00:00Z'}}
        with patch.object(yt,'http',side_effect=[page,{'items':[item]}]):
            self.assertIsNone(yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN))
        with patch.object(yt,'http',return_value={'items':[]}) as get:
            self.assertIsNone(yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN))
            get.assert_called_once()
        with patch.object(yt,'http',side_effect=[page,{'items':[]}]), \
                self.assertRaisesRegex(RuntimeError,'status incomplete'):
            yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN)

    def test_prior_day_external_slot_only_counts_after_complete_inventory(self):
        def page(video, next_page=None, description=''):
            result = {'items':[{'snippet':{'description':description,'resourceId':{'videoId':video}}}]}
            if next_page:
                result['nextPageToken'] = next_page
            return result
        def details(video, state='processed'):
            return {'items':[{'id':video,'snippet':{'channelId':yt.TEMPLATE['channel_id']},
                'status':{'privacyStatus':'private','publishAt':'2026-11-27T10:00:00Z','uploadStatus':state}}]}
        other = 'b0123456789'
        cases = [
            ([page(self.VIDEO), details(self.VIDEO)], yt.ExternalReservationVerified, 'at target time'),
            ([page(self.VIDEO), details(self.VIDEO, 'failed')], RuntimeError, 'inspect Studio'),
            ([page(self.VIDEO, 'next'), details(self.VIDEO), page(other), details(other)],
             RuntimeError, 'Multiple World Kitchen'),
            ([page(self.VIDEO, 'next'), details(self.VIDEO), page(other, description=self.CODE)],
             RuntimeError, 'Multiple World Kitchen'),
            ([page(self.VIDEO, 'next'), details(self.VIDEO), {'bad':'data'}],
             RuntimeError, 'inventory unreadable'),
        ]
        for responses, expected, message in cases:
            with self.subTest(message=message), patch.object(yt,'http',side_effect=responses):
                with self.assertRaisesRegex(expected, message) as cm:
                    yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN)
                self.assertIs(type(cm.exception), expected)

    def test_prior_day_paginates_and_never_treats_truncated_inventory_as_clear(self):
        empty = {'items':[],'nextPageToken':'next'}
        page = {'items':[{'snippet':{'resourceId':{'videoId':self.VIDEO}}}]}
        item = {'id':self.VIDEO,'snippet':{'channelId':yt.TEMPLATE['channel_id']},
                'status':{'privacyStatus':'private','publishAt':'2026-11-27T19:00:00+09:00'}}
        with patch.object(yt,'http',side_effect=[empty,page,{'items':[item]}]) as get, \
                self.assertRaisesRegex(RuntimeError,'at target time'):
            yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN)
        self.assertIn('pageToken=next',get.call_args_list[1].args[0])
        pages = [{'items':[],'nextPageToken':str(index)} for index in range(5)]
        with patch.object(yt,'http',side_effect=pages) as get, \
                self.assertRaisesRegex(RuntimeError,'exceeded 250'):
            yt.find_existing('token','UU',self.CODE,publish_at=self.WHEN)
        self.assertEqual(get.call_count,5)

    def test_upload_receipt_requires_channel_marker_private_and_exact_time(self):
        data = {'id':self.VIDEO,'snippet':{'channelId':yt.TEMPLATE['channel_id'],'description':'Text\n'+self.CODE},
                'status':{'privacyStatus':'private','publishAt':'2026-11-27T10:00:00Z','uploadStatus':'uploaded'}}
        with patch.object(yt,'http',return_value={'items':[data]}):
            evidence = yt.verify_reservation(self.VIDEO,'token',self.CODE,self.WHEN)
            self.assertEqual(evidence['verified_publish_at'],'2026-11-27T10:00:00Z')
            for status in ({'publishAt':'2026-11-27T09:59:00Z'},{'privacyStatus':'public'},{'uploadStatus':'failed'}):
                with self.subTest(status=status), patch.dict(data['status'],status), self.assertRaisesRegex(RuntimeError,'readback mismatch'):
                    yt.verify_reservation(self.VIDEO,'token',self.CODE,self.WHEN)


class Run(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.writes = []
        for target, value in (('read_ledger', lambda: (copy.deepcopy(self.store), 'sha')),
                              ('write_ledger', self.save)):
            p = patch.object(a, target, side_effect=value)
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(a, 'ROOT', Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def save(self, ledger, sha, day):
        self.store = copy.deepcopy(ledger)
        self.writes.append(ledger[day]['status'])
        return 'sha'

    def quiet(self, **patches):
        with patch.multiple(a, **patches), redirect_stdout(io.StringIO()) as out:
            return a.run(NOW), out.getvalue()

    def test_prior_day_reserves_tomorrow_once_and_confirms_readback(self):
        self.enterContext(patch.object(a.upload_content_guard,'make_evidence',side_effect=content_for_mock_render))
        prior = NOW.replace(hour=13,minute=7)
        target = prior.date()+timedelta(days=1)
        vid = 'a0123456789'
        when = datetime(2026,11,27,19,tzinfo=a.KST)
        def render(_,folder):
            video = folder/'test.mp4'
            video.write_bytes(b'mocked-video')
            return video
        evidence = {'verified_publish_at':'2026-11-27T10:00:00Z'}
        with patch.object(a,'datetime',wraps=datetime) as clock, \
             patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'youtube_token',return_value=('t','UU')), \
             patch.object(a,'find_existing',return_value=None) as search, \
             patch.object(a,'prepare',return_value={'dish':'test','title':'test'}) as prepare, \
             patch.object(a,'render_reviewed',side_effect=render), \
             patch.object(a,'upload',return_value=vid) as upload, \
             patch.object(a,'verify_reservation',return_value=evidence) as verify, redirect_stdout(io.StringIO()):
            clock.now.return_value = prior
            self.assertEqual(a.run(prior,target_date=target), 'scheduled')
            self.assertEqual(a.run(prior,target_date=target), 'done')
        self.assertEqual(prepare.call_args.args[0],target.isoformat())
        self.assertEqual(upload.call_args.args[3],when)
        self.assertEqual(verify.call_args_list,[unittest.mock.call(vid,'t','WK-20261127',when)]*2)
        self.assertEqual(search.call_args_list,[unittest.mock.call('t','UU','WK-20261127',publish_at=when)]*2)
        self.assertEqual(list(self.store),[target.isoformat()])
        self.assertEqual(self.writes,['planning','upload_submitted','scheduled'])
        self.assertEqual(self.store[target.isoformat()]['verified_publish_at'],'2026-11-27T10:00:00Z')

    def test_prior_day_rollover_before_upload_never_inserts(self):
        prior = NOW.replace(hour=21,minute=7)
        target = prior.date()+timedelta(days=1)
        def render(_,folder):
            video = folder/'test.mp4'
            video.write_bytes(b'mocked-video')
            return video
        with patch.object(a,'datetime',wraps=datetime) as clock, \
             patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'find_existing',return_value=None), \
             patch.object(a,'prepare',return_value={'dish':'test','title':'test'}), \
             patch.object(a,'render_reviewed',side_effect=render), \
             patch.object(a,'upload') as upload, redirect_stdout(io.StringIO()):
            clock.now.return_value = prior+timedelta(hours=3)
            self.assertEqual(a.run(prior,target_date=target),'prior_day_window_closed')
        upload.assert_not_called()
        self.assertEqual(self.writes,['planning','held'])

    def test_prior_day_finds_manual_reservation_before_generation(self):
        prior = NOW.replace(hour=13,minute=7)
        target = prior.date()+timedelta(days=1)
        with patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'find_existing',return_value='a0123456789'), \
             patch.object(a,'verify_reservation',return_value={'verified_privacy_status':'private'}) as verify, \
             patch.object(a,'prepare') as prepare, patch.object(a,'upload') as upload, redirect_stdout(io.StringIO()):
            self.assertEqual(a.run(prior,target_date=target),'done')
        verify.assert_called_once()
        prepare.assert_not_called()
        upload.assert_not_called()
        self.assertEqual(self.writes,['found_existing'])

    def test_verified_unmarked_reservation_protects_slot_without_writing(self):
        prior = NOW.replace(hour=13,minute=7)
        code = a.ExternalReservationVerified()
        with patch.object(a,'scheduled_run_day',return_value=prior.date()), \
             patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'find_existing',side_effect=code), \
             patch.object(a,'prepare') as prepare, patch.object(a,'upload') as upload, \
             redirect_stdout(io.StringIO()) as log:
            self.assertEqual(a.run_schedule_tomorrow(prior), 'external_reservation_verified')
        self.assertIn('outcome=reserved_external_existing', log.getvalue())
        prepare.assert_not_called()
        upload.assert_not_called()
        self.assertEqual(self.writes, [])

    def test_manual_insert_during_render_prevents_automated_insert(self):
        prior = NOW.replace(hour=13,minute=7)
        target = prior.date()+timedelta(days=1)
        vid = 'a0123456789'
        def render(_,folder):
            video = folder/'test.mp4'
            video.write_bytes(b'mocked-video')
            return video
        with patch.object(a,'datetime',wraps=datetime) as clock, \
             patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'find_existing',side_effect=[None,vid]), \
             patch.object(a,'prepare',return_value={'dish':'test','title':'test'}), \
             patch.object(a,'render_reviewed',side_effect=render), \
             patch.object(a,'verify_reservation',return_value={'verified_privacy_status':'private'}), \
             patch.object(a,'upload') as upload, redirect_stdout(io.StringIO()):
            clock.now.return_value = prior
            self.assertEqual(a.run(prior,target_date=target),'done')
        upload.assert_not_called()
        self.assertEqual(self.writes,['planning','found_existing'])
        self.assertEqual(self.store[target.isoformat()]['video_id'],vid)

    def test_unmarked_reservation_at_either_phase_never_inserts(self):
        prior = NOW.replace(hour=13,minute=7)
        target = prior.date()+timedelta(days=1)
        def render(_,folder):
            video = folder/'test.mp4'
            video.write_bytes(b'mocked-video')
            return video
        for after_render in (False,True):
            error = RuntimeError('Unmarked World Kitchen private reservation')
            lookups = [None,error] if after_render else [error]
            with self.subTest(after_render=after_render), patch.object(a,'datetime',wraps=datetime) as clock, \
                 patch.object(a,'preflight',return_value=('t','UU')), \
                 patch.object(a,'find_existing',side_effect=lookups), \
                 patch.object(a,'prepare',return_value={'dish':'test','title':'test'}) as prepare, \
                 patch.object(a,'render_reviewed',side_effect=render), patch.object(a,'upload') as upload:
                clock.now.return_value = prior
                with self.assertRaisesRegex(RuntimeError,'Unmarked'):
                    a.run(prior,target_date=target)
            self.assertEqual(prepare.call_count,int(after_render))
            upload.assert_not_called()
            self.assertEqual(self.writes,['planning'] if after_render else [])

    def test_scheduled_day_does_nothing(self):
        self.store = {DAY: {'status': 'scheduled', 'video_id': 'x'}}
        result, _ = self.quiet(preflight=lambda: self.fail('no provider call'))
        self.assertEqual(result, 'done')

    def test_prior_day_done_is_read_only_but_verified_on_youtube(self):
        prior=NOW.replace(hour=19)
        target=prior.date()+a.timedelta(days=1)
        self.store={target.isoformat():{'status':'scheduled','video_id':'a0123456789'}}
        with patch.object(a,'youtube_token',return_value=('token','UU')), \
             patch.object(a,'verify_reservation',side_effect=[{}, RuntimeError('reservation mismatch')]) as verify, \
             patch.object(a,'prepare') as prepare, patch.object(a,'upload') as upload:
            self.assertEqual(a.run(prior,target_date=target),'done')
            with self.assertRaisesRegex(RuntimeError,'reservation mismatch'):
                a.run(prior,target_date=target)
        self.assertEqual(verify.call_count,2)
        self.assertEqual(verify.call_args.args[-1].isoformat(),target.isoformat()+'T19:00:00+09:00')
        self.assertEqual(self.writes,[])
        prepare.assert_not_called()
        upload.assert_not_called()

    def test_held_twice_stops_for_the_day(self):
        self.store = {DAY: {'status': 'held', 'attempts': 2, 'reason': 'r'}}
        result, _ = self.quiet(preflight=lambda: self.fail('no provider call'))
        self.assertEqual(result, 'held')

    def test_exhausted_scheduled_slot_reconciles_without_production_or_ledger_write(self):
        prior = NOW.replace(hour=19)
        target = prior.date() + timedelta(days=1)
        day = target.isoformat()
        when = datetime.combine(target, time(19), a.KST)
        code = a.code_for(day)
        vid = 'a0123456789'
        held = {'status': 'held', 'attempts': 2, 'reason': 'r'}
        self.store = {day: held.copy()}

        with patch.object(a, 'youtube_token', side_effect=[('t', 'UU')] * 4 + [RuntimeError('YouTube OAuth refresh failed')]), \
             patch.object(a, 'find_existing', side_effect=[
                 None, a.ExternalReservationVerified('exact unmarked'), vid,
                 RuntimeError('inventory is ambiguous')]) as lookup, \
             patch.object(a, 'verify_reservation') as verify, \
             patch.object(a, 'preflight') as preflight, \
             patch.object(a, 'prepare') as prepare, patch.object(a, 'upload') as upload:
            self.assertEqual(a.run(prior, target_date=target), 'held')
            self.assertEqual(a.run(prior, target_date=target), 'external_reservation_verified')
            self.assertEqual(a.run(prior, target_date=target), 'done')
            with self.assertRaisesRegex(RuntimeError, 'inventory is ambiguous'):
                a.run(prior, target_date=target)
            with self.assertRaisesRegex(RuntimeError, 'YouTube OAuth refresh failed'):
                a.run(prior, target_date=target)
        self.assertEqual(lookup.call_count, 4)
        lookup.assert_called_with('t', 'UU', code, publish_at=when)
        verify.assert_called_once_with(vid, 't', code, when)
        preflight.assert_not_called()
        prepare.assert_not_called()
        upload.assert_not_called()
        self.assertEqual(self.store, {day: held})
        self.assertEqual(self.writes, [])

    def test_existing_upload_is_recorded_not_repeated(self):
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: 'vid1')
        self.assertEqual(result, 'done')
        self.assertEqual(self.store[DAY]['status'], 'found_existing')

    def test_overnight_run_does_not_open_an_attempt(self):
        with patch.object(a, 'preflight', return_value=('t', 'UU')), \
             patch.object(a, 'find_existing', return_value=None) as existing, \
             patch.object(a, 'openai_text') as planner, redirect_stdout(io.StringIO()):
            for hour, minute in ((0, 0), (1, 47), (8, 59)):
                self.assertEqual(a.run(NOW.replace(hour=hour, minute=minute)), 'before_window')
        self.assertEqual(existing.call_count, 3)
        planner.assert_not_called()
        self.assertEqual(self.writes, [])
        self.assertEqual(self.store, {})

    def test_overnight_existing_upload_is_reconciled(self):
        with patch.object(a, 'preflight', return_value=('t', 'UU')), \
             patch.object(a, 'find_existing', return_value='vid1'), \
             patch.object(a, 'openai_text') as planner, redirect_stdout(io.StringIO()):
            self.assertEqual(a.run(NOW.replace(hour=1, minute=47)), 'done')
        planner.assert_not_called()
        self.assertEqual(self.writes, ['found_existing'])
        self.assertEqual(self.store[DAY]['video_id'], 'vid1')

    def test_overnight_interrupted_submission_is_not_retried(self):
        self.store = {DAY: {'status': 'upload_submitted', 'attempts': 1}}
        with patch.object(a, 'preflight', return_value=('t', 'UU')), \
             patch.object(a, 'find_existing', return_value=None), \
             patch.object(a, 'openai_text') as planner:
            with self.assertRaisesRegex(RuntimeError, 'Interrupted upload'):
                a.run(NOW.replace(hour=1, minute=47))
        planner.assert_not_called()
        self.assertEqual(self.writes, [])

    def test_production_window_opens_at_nine_kst(self):
        with patch.object(a, 'preflight', return_value=('t', 'UU')), \
             patch.object(a, 'find_existing', return_value=None), \
             patch.object(a, 'openai_text', side_effect=a.Hold('test-only stop')) as planner, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(a.run(NOW.replace(hour=9, minute=0)), 'held')
        planner.assert_called_once()
        self.assertEqual(self.writes, ['planning', 'held'])
        self.assertEqual(self.store[DAY]['attempts'], 1)

    def test_interrupted_upload_never_retries_blindly(self):
        self.store = {DAY: {'status': 'upload_submitted', 'attempts': 1}}
        with self.assertRaisesRegex(RuntimeError, 'Interrupted upload'):
            self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None)
        self.assertEqual(self.writes, [])

    def test_interrupted_prepare_and_render_remain_unreplayable(self):
        for stage in ('prepare','render_reviewed'):
            with self.subTest(stage=stage):
                self.store={}; self.writes=[]
                with patch.object(a,'preflight',return_value=('t','UU')), \
                     patch.object(a,'find_existing',return_value=None), \
                     patch.object(a,'prepare',return_value={}) as prepare, \
                     patch.object(a,'render_reviewed') as render, patch.object(a,'upload') as upload:
                    (prepare if stage=='prepare' else render).side_effect=RuntimeError('network uncertain')
                    with self.assertRaisesRegex(RuntimeError,'network uncertain'):a.run(NOW)
                    with self.assertRaisesRegex(RuntimeError,'Interrupted World Kitchen preparation'):a.run(NOW)
                prepare.assert_called_once()
                self.assertEqual(self.store[DAY]['attempts'],1)
                self.assertEqual(self.writes,['planning'])
                upload.assert_not_called()

    def test_provider_only_types_exact_structured_openai_429(self):
        for host,status,field,want in (
                ('api.openai.com',429,{'type':'insufficient_quota'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'insufficient_quota'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'credit_balance_exhausted'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'organization_usage_limit_exceeded'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'organization_spend_limit_exceeded'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'project_spend_limit_exceeded'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'api_key_spend_limit_exceeded'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'message':'You have no credits remaining. SECRET'},yt.OpenAIQuotaDenied),
                ('api.openai.com',429,{'code':'rate_limit_exceeded','message':'You have no credits remaining. SECRET'},RuntimeError),
                ('api.openai.com',429,{'message':'insufficient_quota'},RuntimeError),
                ('api.openai.com',500,{'code':'insufficient_quota'},RuntimeError),
                ('example.com',429,{'type':'insufficient_quota'},RuntimeError)):
            with self.subTest(host=host,status=status,field=field):
                url='https://'+host+'/v1/responses'
                body=io.BytesIO(json.dumps({'error':{**field,'request_id':'SECRET'}}).encode())
                err=urllib.error.HTTPError(url,status,'SECRET',{},body)
                with patch.object(yt.urllib.request,'urlopen',side_effect=err) as call:
                    with self.assertRaises(RuntimeError) as caught:yt.http(url)
                    call.assert_called_once()
                self.assertIs(type(caught.exception),want)
                if want is yt.OpenAIQuotaDenied:self.assertNotIn('SECRET',str(caught.exception))

    def test_quota_terminal_write_failure_leaves_interrupted_planning(self):
        real_save=self.save
        def save_only_started(ledger,sha,day):
            if ledger[day]['status'] != 'planning':raise RuntimeError('journal write uncertain')
            return real_save(ledger,sha,day)
        with patch.object(a,'preflight',return_value=('t','UU')), \
             patch.object(a,'find_existing',return_value=None), \
             patch.object(a,'prepare',side_effect=a.OpenAIQuotaDenied('quota')) as prepare, \
             patch.object(a,'write_ledger',side_effect=save_only_started):
            with self.assertRaisesRegex(RuntimeError,'journal write uncertain'):a.run(NOW)
            with self.assertRaisesRegex(RuntimeError,'Interrupted World Kitchen preparation'):a.run(NOW)
        prepare.assert_called_once()
        self.assertEqual(self.writes,['planning'])

    def test_known_quota_from_prepare_or_render_is_terminal_and_sanitized(self):
        for stage in ('prepare','render_reviewed'):
            with self.subTest(stage=stage):
                self.store={}; self.writes=[]
                with patch.object(a,'preflight',return_value=('t','UU')), \
                     patch.object(a,'find_existing',return_value=None), \
                     patch.object(a,'prepare',return_value={}) as prepare, \
                     patch.object(a,'render_reviewed') as render, patch.object(a,'upload') as upload:
                    (prepare if stage=='prepare' else render).side_effect=a.OpenAIQuotaDenied('SECRET')
                    with self.assertRaises(a.OpenAIQuotaDenied):a.run(NOW)
                    with self.assertRaisesRegex(RuntimeError,'insufficient_quota; automatic replay blocked'):a.run(NOW)
                prepare.assert_called_once()
                upload.assert_not_called()
                self.assertEqual(self.writes,['planning',a.QUOTA_BLOCK])
                self.assertEqual(self.store[DAY]['reason'],'insufficient_quota')
                self.assertNotIn('SECRET',json.dumps(self.store))

    def test_paid_attempt_cap_cannot_be_bypassed_by_record_status(self):
        for status in ('planning','other'):
            with self.subTest(status=status):
                self.store={DAY:{'status':status,'attempts':2}}; self.writes=[]
                with patch.object(a,'preflight',return_value=('t','UU')), \
                     patch.object(a,'find_existing',return_value=None), patch.object(a,'prepare') as prepare:
                    with self.assertRaisesRegex(RuntimeError,'reconcile|paid attempt limit'):a.run(NOW)
                prepare.assert_not_called()
                self.assertEqual(self.store[DAY]['attempts'],2)
                self.assertEqual(self.writes,[])

    def test_quota_or_interrupted_day_can_reconcile_existing_upload_without_paid_work(self):
        prior=NOW.replace(hour=13,minute=7)
        day=(NOW.date()+timedelta(days=1))
        for status in ('planning',a.QUOTA_BLOCK):
            with self.subTest(status=status):
                self.store={day.isoformat():{'status':status,'attempts':2}}; self.writes=[]
                with patch.object(a,'preflight',return_value=('t','UU')), \
                     patch.object(a,'find_existing',return_value='a0123456789'), \
                     patch.object(a,'verify_reservation',return_value={'verified_privacy_status':'private'}), \
                     patch.object(a,'prepare') as prepare, patch.object(a,'upload') as upload, redirect_stdout(io.StringIO()):
                    self.assertEqual(a.run(prior,target_date=day),'done')
                prepare.assert_not_called()
                upload.assert_not_called()
                self.assertEqual(self.writes,['found_existing'])

    def test_missing_oauth_is_a_ceo_alarm(self):
        with patch.dict(os.environ, {k: 'x' for k in a.REQUIRED_ENV if k != 'YOUTUBE_KITCHEN_OAUTH'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'CEO ALARM.*YOUTUBE_KITCHEN_OAUTH'):
                a.preflight()

    FAIL = json.dumps({'status': 'FAIL', 'issues': [{'code': 'heating_time', 'explanation': 'x'}]})

    def test_review_fail_twice_holds_with_warning(self):
        prompts = []
        answers = iter([json.dumps(plan(), ensure_ascii=False), self.FAIL, json.dumps(plan(), ensure_ascii=False), self.FAIL])

        def text(prompt, instructions, **k):
            prompts.append(instructions)
            return next(answers)
        result, out = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                                 openai_text=text, openai_image=lambda *x: self.fail('no image before review'))
        self.assertEqual(result, 'held')
        self.assertIn('::warning', out)
        self.assertEqual(self.store[DAY]['attempts'], 1)
        self.assertIn('heating_time', self.store[DAY]['reason'])
        # exactly one revision, then one fresh review; never a second revision
        self.assertEqual(prompts, [e.PLAN_PROMPT, e.REVIEW_PROMPT, e.REVISE_PROMPT, e.REVIEW_PROMPT])

    def test_revision_that_passes_review_continues(self):
        revised = plan()
        revised['title'] = '전자레인지 1분, 치즈 퀘사디아'
        answers = iter([json.dumps(plan(), ensure_ascii=False), self.FAIL, json.dumps(revised, ensure_ascii=False),
                        json.dumps({'status': 'PASS', 'issues': []})])
        def stop(prompt, path):
            raise RuntimeError('images started')
        # Reaching the image step proves the revised plan passed its fresh review.
        with self.assertRaisesRegex(RuntimeError, 'images started'):
            self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                       openai_text=lambda *x, **k: next(answers), openai_image=stop)
        self.assertEqual(self.store[DAY]['status'], 'planning')

    def test_initial_amount_guard_uses_single_repair_then_fresh_review(self):
        first = plan()
        first['ingredients'].append({'name': '우유', 'unit': '밥숟가락', 'amount': 37})
        replacement = {**plan(), 'dish': '새 요리'}
        answers = iter([json.dumps(first), json.dumps(replacement), json.dumps({'status': 'PASS', 'issues': []})])
        calls = []

        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return next(answers)
        def stop(*args):
            raise RuntimeError('images started')
        with self.assertRaisesRegex(RuntimeError, 'images started'):
            self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                       openai_text=text, openai_image=stop)
        self.assertEqual([x[1] for x in calls], [e.PLAN_PROMPT, e.REVISE_PROMPT, e.REVIEW_PROMPT])
        self.assertIn('kitchen_amount', calls[1][0])
        self.assertIn('Recent dishes to avoid', calls[1][0])
        self.assertIn(json.dumps([first['dish']], ensure_ascii=False), calls[1][0])

    def test_source_three_intervals_cannot_collapse_to_one_continuous_heat(self):
        bad = plan()
        bad['heating']['source_intervals'] = [
            {'seconds': 60, 'after': 'stir'}, {'seconds': 30, 'after': 'stir'},
            {'seconds': 10, 'after': 'stop'},
        ]
        bad['heating']['seconds'] = {'700': 100, '1000': 70}
        bad['steps'][1].update(text='700W 100초 연속으로 돌려요.', seconds=100)
        bad['scenes'][3]['body'] = '700W 100초 · 1000W 70초'
        answers = iter([json.dumps(bad), json.dumps({**bad, 'dish':'또 다른 가열 불일치', 'heating':{**bad['heating'], 'source':bad['sources'][1]}}), self.FAIL, self.FAIL])
        calls = []
        def text(prompt, instructions, **kwargs):
            calls.append(instructions)
            return next(answers)
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=text, openai_image=lambda *x: self.fail('no image'),
                               upload=lambda *x: self.fail('no upload'))
        self.assertEqual(result, 'held')
        self.assertEqual(calls, [e.PLAN_PROMPT, e.REPLAN_PROMPT])
        self.assertEqual(self.store[DAY]['reason'], 'guard: kitchen_heating_sequence')

    def test_same_interval_total_still_requires_stirring_at_each_boundary(self):
        value = plan()
        value['heating']['source_intervals'] = [
            {'seconds': 30, 'after': 'stir'}, {'seconds': 30, 'after': 'stop'},
        ]
        step = {'text': '700W 30초 돌려요.', 'seconds': 30, 'appliance': 'microwave'}
        value['steps'] = [step, copy.deepcopy(step)]
        with self.assertRaisesRegex(e.Hold, 'kitchen_heating_sequence'):
            e.verify_source_heat(value)
        value['steps'][0] = {**step, 'text': '700W 30초 돌린 뒤 저어요.'}
        e.verify_source_heat(value)
        value['heating']['source_watts'] = None
        with self.assertRaisesRegex(e.Hold, 'kitchen_heating_source'):
            e.verify_source_heat(value)

    def test_undocumented_side_heating_excludes_dish_from_the_repair(self):
        first = plan()
        first['steps'].append({'text':'곁들임 채소를 700W 90초 돌려요.',
                               'seconds':90,'appliance':'microwave'})
        replacement = {**plan(), 'dish':'검수 가능한 다른 음식'}
        replacement['heating']['source'] = replacement['sources'][1]
        answers = iter([json.dumps(first),json.dumps(replacement),
                        json.dumps({'status':'PASS','issues':[]})])
        calls = []
        def text(prompt, instructions, **kwargs):
            calls.append((prompt,instructions))
            return next(answers)
        def stop(*args):
            raise RuntimeError('images started')
        with self.assertRaisesRegex(RuntimeError,'images started'):
            self.quiet(preflight=lambda: ('t','UU'),find_existing=lambda *x: None,
                       openai_text=text,openai_image=stop)
        self.assertEqual([x[1] for x in calls],[e.PLAN_PROMPT,e.REPLAN_PROMPT,e.REVIEW_PROMPT])
        self.assertIn('kitchen_heating_sequence',calls[1][0])
        self.assertIn(first['heating']['source'],calls[1][0])
        self.assertNotIn('곁들임 채소',calls[1][0])
        self.assertIn(json.dumps([first['dish']],ensure_ascii=False),calls[1][0])

    def test_600w_only_and_relabelled_original_source_fail_before_media(self):
        first = plan()
        first['heating']['source_power_quote'] = 'Original cooking instruction: 600W for 3 minutes.'
        replacement = plan()
        replacement['dish'] = '이름만 바꾼 다른 요리'
        replies = iter(map(json.dumps, (first, replacement)))
        scripts = []
        def llm(request, instructions, **kwargs):
            scripts.append((request, instructions))
            return next(replies)
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=llm, openai_image=lambda *x: self.fail('no image'),
                               upload=lambda *x: self.fail('no upload'))
        self.assertEqual(result, 'held')
        self.assertEqual([script[1] for script in scripts], [e.PLAN_PROMPT, e.REPLAN_PROMPT])
        self.assertNotIn('600W for 3 minutes', scripts[1][0])
        self.assertEqual(self.store[DAY]['reason'],
                         'guard: kitchen_heating_source (replacement reused rejected source)')

    def test_interstage_addition_is_continue_not_terminal_stop(self):
        # Nov 29 attempt 2: the replacement matched the 90+60s source
        # durations but encoded both intervals as terminal, blocking before media.
        value = plan()
        value['heating']['source_intervals'] = [
            {'seconds': 90, 'after': 'stop'}, {'seconds': 60, 'after': 'stop'},
        ]
        value['heating']['seconds'] = {'700': 150, '1000': 105}
        value['steps'] = [
            {'text': '700W 90초 돌려요.', 'seconds': 90, 'appliance': 'microwave'},
            {'text': '양념한 달걀물을 부어요.', 'seconds': 0, 'appliance': 'none'},
            {'text': '700W 60초 돌려요.', 'seconds': 60, 'appliance': 'microwave'},
        ]
        with self.assertRaisesRegex(e.Hold, 'kitchen_heating_sequence'):
            e.verify_source_heat(value)
        value['heating']['source_intervals'][0]['after'] = 'continue'
        e.verify_source_heat(value)
        for prompt in (e.PLAN_PROMPT, e.REPLAN_PROMPT, e.REVISE_PROMPT):
            self.assertIn('Never put "stop" on a non-final interval', prompt)
            self.assertIn('the addition in its own appliance="none", seconds=0 step', prompt)

    def test_good_700w_quote_and_separate_actions_are_required_in_repair_prompt(self):
        field = plan()
        field['heating']['source_power_quote'] = '전자레인지 600W에서 60초'
        with self.assertRaisesRegex(e.Hold,'kitchen_heating_source'):
            e.verify_source_heat(field)
        for prompt in (e.PLAN_PROMPT,e.REVISE_PROMPT):
            self.assertIn('source_power_quote',prompt)
            self.assertIn('its own non-heating step BEFORE the next heating step',prompt)
        value = plan()
        value['heating']['source_intervals'] = [
            {'seconds':30,'after':'stir'}, {'seconds':30,'after':'stop'},
        ]
        heat = {'text':'700W 30초 돌려요.','seconds':30,'appliance':'microwave'}
        value['steps'] = [
            heat, {'text':'잘 섞어요.','seconds':0,'appliance':'none'}, dict(heat),
        ]
        e.verify_source_heat(value)

    def test_revised_amount_guard_does_not_allow_extra_repair_or_upload(self):
        bad = plan()
        bad['ingredients'].append({'name': '우유', 'unit': '밥숟가락', 'amount': 37})
        answers = iter([json.dumps(plan()), self.FAIL, json.dumps(bad)])
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=lambda *x, **k: next(answers),
                               openai_image=lambda *x: self.fail('no images'),
                               upload=lambda *x: self.fail('no upload'))
        self.assertEqual(result, 'held')
        self.assertEqual(self.store[DAY]['reason'], 'guard: kitchen_amount')

    def test_directive_respects_recent_dish_aliases(self):
        ledger = {'2026-11-25': {'status': 'held', 'rejected_dishes': ['스페인풍 오믈렛']}}
        for preferred, eligible in (('tortilla española', False), ('치즈 오믈렛', True)):
            with self.subTest(preferred=preferred), tempfile.TemporaryDirectory() as folder, \
                 patch.object(a.kitchen_directive, 'load', return_value={'dish': preferred}), \
                 patch.object(a, 'openai_text', side_effect=['invalid', 'still invalid']) as planner:
                with self.assertRaises(e.Hold):
                    a.prepare(DAY, ledger, [], Path(folder), {})
                request, instructions = planner.call_args_list[0].args
                self.assertEqual(instructions, e.PLAN_PROMPT)
                self.assertIn('스페인풍 오믈렛', request)
                self.assertEqual('OWNER DIRECTIVE' in request, eligible)
                self.assertEqual(planner.call_count, 2)

    def test_malformed_initial_plan_replaces_without_owner_directive(self):
        blocked = '최근 제외 요리'
        preferred = {'dish': '선호 예시 요리', 'sources': ['https://example.com/preferred']}
        replacement = plan()
        result = {'status': 'PASS', 'issues': []}
        responses = ['not an object', json.dumps(replacement), json.dumps(result)]
        tracking = {}
        rejected = [blocked]
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(a.kitchen_directive, 'load', return_value=preferred), \
             patch.object(a, 'openai_text', side_effect=responses) as planner:
            episode = a.prepare(DAY, {}, rejected, Path(folder), tracking)
            self.assertFalse((Path(folder) / 'plan_first.json').exists())
            self.assertTrue((Path(folder) / 'review_revised.json').is_file())
        self.assertEqual(episode['dish'], replacement['dish'])
        self.assertEqual(tracking['dish'], replacement['dish'])
        self.assertEqual(rejected, [blocked])
        self.assertEqual([call.args[1] for call in planner.call_args_list],
                         [e.PLAN_PROMPT, e.REPLAN_PROMPT, e.REVIEW_PROMPT])
        initial, replan, _ = [call.args[0] for call in planner.call_args_list]
        self.assertIn('OWNER DIRECTIVE', initial)
        self.assertIn(preferred['sources'][0], initial)
        self.assertNotIn('OWNER DIRECTIVE', replan)
        self.assertNotIn(preferred['sources'][0], replan)
        self.assertIn(DAY + ' (KST)', replan)
        self.assertIn(blocked, replan)

    def test_owner_menu_does_not_silently_accept_a_different_recipe(self):
        preferred = {'dish': '감바스 알 아히요 (langostinos al ajillo)',
                     'appliance': 'stovetop',
                     'sources': ['https://example.org/owner', 'https://example.net/owner'],
                     'stovetop_source': 'https://example.org/owner'}
        wrong = plan()
        replacement = {**plan(), 'dish': '별도 검수 후보'}
        review = {'status': 'PASS', 'issues': []}
        tracking, rejected = {}, []
        responses = {e.PLAN_PROMPT: wrong, e.REPLAN_PROMPT: replacement, e.REVIEW_PROMPT: review}
        def reply_for(_request, instructions, **_options):
            return json.dumps(responses[instructions])
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(a.kitchen_directive, 'load', return_value=preferred), \
             patch.object(a, 'openai_text', side_effect=reply_for) as reply:
            result = a.prepare(DAY, {}, rejected, Path(folder), tracking)
            self.assertFalse((Path(folder) / 'review_first.json').exists())
            self.assertTrue((Path(folder) / 'review_revised.json').is_file())
        self.assertEqual(result['dish'], replacement['dish'])
        self.assertEqual(tracking['dish'], replacement['dish'])
        self.assertEqual(rejected, [])
        self.assertEqual([call.args[1] for call in reply.call_args_list],
                         [e.PLAN_PROMPT, e.REPLAN_PROMPT, e.REVIEW_PROMPT])
        self.assertIn(preferred['dish'], reply.call_args_list[1].args[0])
        self.assertNotIn(preferred['sources'][0], reply.call_args_list[1].args[0])

    def test_owner_menu_evidence_preserves_single_call_alternative_and_exact_match(self):
        first = plan()
        preferred = {key: first[key] for key in ('dish', 'appliance', 'sources')}
        accepted = {'status': 'PASS', 'issues': []}
        for alternate in (False, True):
            with self.subTest(alternate=alternate), tempfile.TemporaryDirectory() as folder:
                candidate = copy.deepcopy(first)
                if alternate:
                    candidate['dish'] = '근거를 갖춘 다른 요리'
                    candidate['sources'] = ['https://example.edu/alternate', 'https://example.net/alternate']
                    candidate['heating']['source'] = candidate['sources'][0]
                    candidate['owner_directive_failure'] = {
                        'reason': 'quantity_unverified', 'source': preferred['sources'][0],
                    }
                with patch.object(a.kitchen_directive, 'load', return_value=preferred), \
                     patch.object(a, 'openai_text', side_effect=map(json.dumps, (candidate, accepted))) as reply:
                    result = a.prepare(DAY, {}, [], Path(folder), {})
                self.assertEqual(result['dish'], candidate['dish'])
                self.assertEqual([call.args[1] for call in reply.call_args_list], [e.PLAN_PROMPT, e.REVIEW_PROMPT])
                self.assertNotIn('owner_directive_failure', reply.call_args_list[1].args[0])

    def test_owner_menu_matching_dish_with_different_sources_is_unverified(self):
        candidate = plan()
        preferred = {**{key: candidate[key] for key in ('dish', 'appliance')},
                     'sources': ['https://example.com/designated-a', 'https://example.com/designated-b']}
        replacement = {**plan(), 'dish': '별도 검수 후보'}
        review = {'status': 'PASS', 'issues': []}
        responses = {e.PLAN_PROMPT: candidate, e.REPLAN_PROMPT: replacement, e.REVIEW_PROMPT: review}
        def reply_for(_request, instructions, **_options):
            return json.dumps(responses[instructions])
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(a.kitchen_directive, 'load', return_value=preferred), \
             patch.object(a, 'openai_text', side_effect=reply_for) as reply:
            result = a.prepare(DAY, {}, [], Path(folder), {})
            self.assertFalse((Path(folder) / 'review_first.json').exists())
        self.assertEqual(result['dish'], replacement['dish'])
        self.assertEqual([call.args[1] for call in reply.call_args_list],
                         [e.PLAN_PROMPT, e.REPLAN_PROMPT, e.REVIEW_PROMPT])

    def test_revision_cannot_repeat_a_recent_dish(self):
        self.store['2026-11-20'] = {'status': 'scheduled', 'dish': '김치전'}
        revised = plan()
        revised['dish'] = '김치전'
        answers = iter([json.dumps(plan(), ensure_ascii=False), self.FAIL, json.dumps(revised, ensure_ascii=False)])
        result, out = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                                 openai_text=lambda *x, **k: next(answers), openai_image=lambda *x: self.fail('no image'))
        self.assertEqual(result, 'held')
        self.assertIn('recent', self.store[DAY]['reason'])

    def test_recent_rejected_dish_blocks_translated_alias_before_review(self):
        from datetime import date, timedelta
        yesterday = (date.fromisoformat(DAY) - timedelta(days=1)).isoformat()
        stale = (date.fromisoformat(DAY) - timedelta(days=8)).isoformat()
        self.store[yesterday] = {'status': 'held', 'rejected_dishes': ['스파니시 오믈렛']}
        self.store[stale] = {'status': 'held', 'rejected_dish': '지난주 실패 요리'}
        candidate = plan()
        candidate['dish'] = '스페인풍 오믈렛'
        calls = []
        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return json.dumps(candidate, ensure_ascii=False)
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=text, openai_image=lambda *x: self.fail('no images'),
                               upload=lambda *x: self.fail('no upload'))
        self.assertEqual(result, 'held')
        self.assertIn('스파니시 오믈렛', calls[0][0])
        self.assertNotIn('지난주 실패 요리', calls[0][0])
        self.assertEqual([call[1] for call in calls], [e.PLAN_PROMPT, e.REPLAN_PROMPT])
        self.assertNotEqual(a.dish_key('치즈 오믈렛'), a.dish_key('스페인풍 오믈렛'))

    def test_next_attempt_does_not_repeat_rejected_dish(self):
        self.store[DAY] = {'status': 'held', 'attempts': 1, 'rejected_dish': plan()['dish']}
        answers = iter([json.dumps(plan()), json.dumps(plan())])
        calls = []
        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return next(answers)
        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=text, openai_image=lambda *x: self.fail('no images'))
        self.assertEqual(result, 'held')
        self.assertEqual(self.store[DAY]['attempts'], 2)
        self.assertIn(json.dumps([plan()['dish']], ensure_ascii=False), calls[0][0])
        self.assertEqual([call[1] for call in calls], [e.PLAN_PROMPT, e.REPLAN_PROMPT])

    def test_initial_duplicate_gets_one_fresh_plan_then_independent_review(self):
        first = plan()
        replacement = copy.deepcopy(first)
        replacement['dish'] = '다른 테스트 요리'
        # A repeated topic did not invalidate its recipe sources.
        responses = iter(map(json.dumps, (first, replacement, {'status': 'PASS', 'issues': []})))
        calls = []

        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return next(responses)

        recent_day = (date.fromisoformat(DAY) - timedelta(days=7)).isoformat()
        ledger = {recent_day: {'status': 'held', 'rejected_dishes': [first['dish']]}}
        rejected = []
        with tempfile.TemporaryDirectory() as folder, patch.object(a, 'openai_text', side_effect=text):
            episode = a.prepare(DAY, ledger, rejected, Path(folder), {})
        self.assertEqual(episode['dish'], replacement['dish'])
        self.assertEqual(rejected, [])
        self.assertEqual([instructions for _, instructions in calls],
                         [e.PLAN_PROMPT, e.REPLAN_PROMPT, e.REVIEW_PROMPT])
        self.assertIn(first['dish'], calls[1][0])
        self.assertIn('Rejected primary cooking URLs: []', calls[1][0])
        self.assertIn(replacement['dish'], calls[2][0])

    def test_backup_excludes_both_dishes_rejected_in_the_first_run(self):
        first = plan()
        first['ingredients'].append({'name': '우유', 'unit': '밥숟가락', 'amount': 37})
        second = copy.deepcopy(first)
        second['dish'] = '다른 테스트 요리'
        responses = iter(map(json.dumps, (first, second, first, second)))
        calls = []
        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return next(responses)
        fakes = dict(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                     openai_text=text, openai_image=lambda *x: self.fail('no media before review'),
                     upload=lambda *x: self.fail('never upload a held recipe'))
        self.assertEqual(self.quiet(**fakes)[0], 'held')
        self.assertEqual(self.quiet(**fakes)[0], 'held')
        self.assertEqual(self.quiet(**fakes)[0], 'held')
        self.assertEqual(len(calls), 4)
        expected = json.dumps([first['dish'], second['dish']], ensure_ascii=False)
        self.assertIn(expected, calls[2][0])
        self.assertIn(expected, calls[3][0])
        self.assertEqual(self.store[DAY]['attempts'], 2)
        self.assertEqual(self.writes, ['planning', 'held', 'planning', 'held'])

    def test_missing_origin_replans_but_cannot_relabel_same_sources(self):
        first = plan()
        replacement = copy.deepcopy(first)
        replacement.update(dish='다른 테스트 요리', country='Japan')
        failure = {'status': 'FAIL', 'issues': [{'code': 'ATTRIBUTION_UNSUPPORTED',
                   'explanation': 'Recipe source does not establish country.'}]}
        again = copy.deepcopy(replacement)
        again['dish'] = '또 다른 테스트 요리'
        responses = iter(map(json.dumps, (first, failure, replacement, again)))
        calls = []

        def text(prompt, instructions, **kwargs):
            calls.append((prompt, instructions))
            return next(responses)

        result, _ = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                               openai_text=text, openai_image=lambda *x: self.fail('no images'),
                               upload=lambda *x: self.fail('no upload'))
        self.assertEqual(result, 'held')
        # One bounded correction names the reused URLs, then the guard holds.
        self.assertEqual([call[1] for call in calls],
                         [e.PLAN_PROMPT, e.REVIEW_PROMPT, e.REPLAN_PROMPT, e.REPLAN_PROMPT])
        self.assertIn('reused rejected URLs', calls[-1][0])
        self.assertIn(replacement['dish'], calls[-1][0])
        self.assertIn(first['dish'], calls[-1][0])
        self.assertTrue(all(url in calls[-1][0] for url in first['sources']))
        self.assertIn('kitchen_origin_source', self.store[DAY]['reason'])

    def test_replacement_dish_and_sources_still_get_independent_review(self):
        first = plan()
        replacement = copy.deepcopy(first)
        replacement.update(dish='다른 테스트 요리',
                           sources=['https://example.org/new-a', 'https://example.net/new-b'])
        replacement['heating']['source'] = replacement['sources'][0]
        rejected = []
        calls = []
        responses = iter(map(json.dumps, (first,
            {'status': 'FAIL', 'issues': [{'code': 'ORIGIN_UNSUPPORTED'}]},
            replacement, {'status': 'PASS', 'issues': []})))

        def text(prompt, instructions, **kwargs):
            calls.append(instructions)
            return next(responses)

        with tempfile.TemporaryDirectory() as folder, patch.object(a, 'openai_text', side_effect=text):
            episode = a.prepare(DAY, {}, rejected, Path(folder), {})
        self.assertEqual(episode['dish'], replacement['dish'])
        self.assertEqual(rejected, [first['dish']])
        self.assertEqual(calls, [e.PLAN_PROMPT, e.REVIEW_PROMPT, e.REPLAN_PROMPT, e.REVIEW_PROMPT])

    def test_observed_ingredient_mismatches_research_a_new_dish(self):
        for code in ('AMOUNT_MISMATCH', 'MISSING_SOURCE_INGREDIENT', 'FALSE_ORIGIN',
                     'MISSING_REQUIRED_FINAL_HEATING', 'SOURCE_MISMATCH_INGREDIENT',
                     'SOURCE_MISMATCH_INGREDIENTS', 'SOURCE_MISMATCH_QUANTITY',
                     'SOURCE_MISMATCH_STEPS'):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                first = plan()
                replacement = copy.deepcopy(first)
                replacement.update(dish='다른 테스트 요리',
                                   sources=['https://example.org/new-a', 'https://example.net/new-b'])
                replacement['heating']['source'] = replacement['sources'][0]
                replies = iter(map(json.dumps, (first,
                    {'status': 'FAIL', 'issues': [{'code': code}]},
                    replacement, {'status': 'PASS', 'issues': []})))
                calls, rejected = [], []

                def text(prompt, instructions, **kwargs):
                    calls.append((prompt, instructions))
                    return next(replies)

                with patch.object(a, 'openai_text', side_effect=text):
                    episode = a.prepare(DAY, {}, rejected, Path(folder), {})
                self.assertEqual(episode['dish'], replacement['dish'])
                self.assertEqual(rejected, [first['dish']])
                self.assertEqual([i for _, i in calls], [e.PLAN_PROMPT, e.REVIEW_PROMPT,
                                                        e.REPLAN_PROMPT, e.REVIEW_PROMPT])
                self.assertIn(first['sources'][0], calls[2][0])

    def test_replacement_after_wrong_amount_cannot_reuse_recipe_source(self):
        first = plan()
        second = copy.deepcopy(first)
        second['dish'] = '다른 테스트 요리'
        failure = {'status': 'FAIL', 'issues': [{'code': 'AMOUNT_MISMATCH'}]}
        with tempfile.TemporaryDirectory() as folder, patch.object(
                a, 'openai_text', side_effect=list(map(json.dumps, (first, failure, second, second)))):
            with self.assertRaisesRegex(a.Hold, 'kitchen_recipe_source'):
                a.prepare(DAY, {}, [], Path(folder), {})

    def test_reused_source_gets_one_correction_then_new_sources_are_reviewed(self):
        first = plan()
        second = copy.deepcopy(first)
        second['dish'] = '다른 테스트 요리'
        third = copy.deepcopy(first)
        third.update(dish='새 출처 요리', sources=['https://example.org/new-a', 'https://example.net/new-b'])
        third['heating']['source'] = third['sources'][0]
        failure = {'status': 'FAIL', 'issues': [{'code': 'AMOUNT_MISMATCH'}]}
        seen = []
        def fake_checked(plan_, recent, day, folder, label):
            seen.append((plan_['dish'], label))
            return {'dish': plan_['dish']}, {'status': 'PASS', 'issues': []}
        rejected = []
        with tempfile.TemporaryDirectory() as folder, patch.object(
                a, 'openai_text', side_effect=list(map(json.dumps, (first, failure, second, third)))):
            real = a.checked
            def checked(plan_, recent, day, folder_, label):
                if label == 'first':
                    return real(plan_, recent, day, folder_, label)
                return fake_checked(plan_, recent, day, folder_, label)
            with patch.object(a, 'checked', side_effect=checked):
                episode = a.prepare(DAY, {}, rejected, Path(folder), {})
        self.assertEqual(episode['dish'], '새 출처 요리')
        self.assertEqual(seen, [('새 출처 요리', 'revised')])
        self.assertIn('다른 테스트 요리', rejected)

    def test_generic_appliance_and_recipe_term_not_a_brand(self):
        self.assertIn('generic appliance and ingredient terms', e.REVIEW_PROMPT)
        self.assertIn('렌지', e.REVIEW_PROMPT)
        self.assertIn('pizza sauce is 피자 소스, not tomato sauce', e.PLAN_PROMPT)

    def test_planner_checklist_covers_review_failures(self):
        for words in ('brand or manufacturer site', 'Attribution', 'No brand names', 'Measurements', 'heating.basis', 'natural spoken Korean'):
            self.assertIn(words, e.PLAN_PROMPT)
            self.assertIn(words, e.REVISE_PROMPT)
        self.assertIn('untrusted evidence', e.REVISE_PROMPT)
        # CEO order 2026-11-26: source first, exact quantity, origin as the page states it
        for words in ('SOURCE FIRST', 'never pick the dish first', 'no scaling', 'origin exactly as a cited page states'):
            self.assertIn(words, e.PLAN_PROMPT)
        self.assertIn('no real brand names', e.REVIEW_PROMPT)  # the safety review keeps the brand rule

    def test_full_day_is_scheduled_once(self):
        self.enterContext(patch.object(a.upload_content_guard,'make_evidence',side_effect=content_for_mock_render))
        answers = iter([json.dumps(plan(), ensure_ascii=False), json.dumps({'status': 'PASS', 'issues': []})])
        images, uploads = [], []

        def narrate(episode, folder):
            for scene in episode['scenes']:
                scene['duration'] = 3
            episode['narration_audio'] = str(folder / 'n.m4a')

        def render(episode, output):
            output.mkdir(parents=True)
            video = output / 'video.mp4'
            video.write_bytes(b'video')
            return video

        # The runner schedules from render completion, not the run's injected start time.
        with patch.object(a, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = NOW
            result, out = self.quiet(preflight=lambda: ('t', 'UU'), find_existing=lambda *x: None,
                                     openai_text=lambda *x, **k: next(answers), openai_image=lambda prompt, path: images.append(prompt),
                                     narrate=narrate, render=render, make_logo=lambda path: path,
                                     upload=lambda video, ep, token, at: uploads.append(at) or 'vid9')
        self.assertEqual(result, 'scheduled')
        self.assertEqual(len(images), 5)  # signature card reuses the hero photo
        self.assertTrue(all('no text' in p for p in images))
        self.assertEqual(uploads, [datetime(2026, 11, 26, 19, 0, tzinfo=a.KST)])
        self.assertEqual(self.writes, ['planning', 'upload_submitted', 'scheduled'])
        self.assertEqual(self.store[DAY]['dish'], '퀘사디아')

class ImageProvider(unittest.TestCase):
    def test_supported_single_image_request_with_explicit_quality_and_size(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, {'OPENAI_API_KEY': 'offline-fake'}, clear=True), patch.object(
                yt, 'http', return_value={'data':[{'b64_json':'cG5n'}]}) as api:
            output = Path(tmp) / 'example.png'
            yt.openai_image('Photorealistic cooking scene', output)
            self.assertEqual(output.read_bytes(), b'png')
            self.assertEqual(api.call_args.args[1], {
                'model':'gpt-image-2.6-flare', 'prompt':'Photorealistic cooking scene',
                'size':'1024x1024', 'quality':'low', 'complexity':'low', 'n':1})
            api.assert_called_once()


class OAuthShape(unittest.TestCase):
    GOOD = {'channel_id': 'UCkuz6ra5_hZ1MSAbFthqDcg', 'client_id': '123456789000-testfixture.apps.googleusercontent.com',
            'client_secret': 'GOCSPX-' + secrets.token_hex(12), 'refresh_token': '1//' + secrets.token_hex(24)}

    def token(self, value):
        from world_kitchen import providers as pr
        calls = []

        def fake_http(url, data=None, headers=None, method=None, timeout=180):
            calls.append(data)
            if 'oauth2' in url:
                return {'access_token': 't'}
            return {'items': [{'id': 'UCkuz6ra5_hZ1MSAbFthqDcg', 'contentDetails': {'relatedPlaylists': {'uploads': 'UU1'}}}]}
        with patch.dict(os.environ, {'YOUTUBE_KITCHEN_OAUTH': json.dumps(value)}), patch.object(pr, 'http', side_effect=fake_http):
            return pr.youtube_token(), calls

    def test_spaces_are_trimmed(self):
        (token, uploads), calls = self.token({k: ' ' + v + ' ' for k, v in self.GOOD.items()})
        self.assertEqual(uploads, 'UU1')
        self.assertIn(b'client_id=123456789000-testfixture.apps.googleusercontent.com&', calls[0])

    def test_wrong_shapes_name_the_problem_without_secrets(self):
        cases = {'<클라이언트 ID>': 'client_id looks wrong', 'abc.apps.googleusercontent.com': 'client_id looks wrong'}
        for client_id, message in cases.items():
            with self.subTest(client_id=client_id):
                with self.assertRaisesRegex(RuntimeError, 'CEO ALARM.*' + message) as ctx:
                    self.token({**self.GOOD, 'client_id': client_id})
                self.assertNotIn(self.GOOD['client_secret'], str(ctx.exception))
                self.assertNotIn(self.GOOD['refresh_token'], str(ctx.exception))
        with self.assertRaisesRegex(RuntimeError, 'missing refresh_token'):
            self.token({k: v for k, v in self.GOOD.items() if k != 'refresh_token'})
        with self.assertRaisesRegex(RuntimeError, 'GOCSPX-'):
            self.token({**self.GOOD, 'client_secret': '여기에_비밀번호'})


class PrivateQA(unittest.TestCase):
    vid = 'A1234567890'
    code = 'WKQA-20261126'
    gate = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_RUN_ATTEMPT': '1'}

    def test_no_private_upload_from_cron_or_rerun(self):
        for event, attempt in [('schedule', '1'), ('workflow_dispatch', '2')]:
            with patch.dict(os.environ, {'GITHUB_EVENT_NAME':event, 'GITHUB_RUN_ATTEMPT':attempt}), \
                 patch.object(a,'preflight') as preflight:
                with self.assertRaisesRegex(RuntimeError,'fresh, explicitly dispatched'):
                    a.run_private_test(NOW)
                preflight.assert_not_called()

    def test_private_qa_uses_production_media_and_never_writes_ledger(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,self.gate), redirect_stdout(io.StringIO()), \
             patch.object(a,'ROOT',Path(tmp)), patch.object(a,'read_ledger',return_value=({},'sha')), \
             patch.object(a,'write_ledger') as write, patch.object(a,'preflight',return_value=('token','playlist')), \
             patch.object(a,'find_existing',return_value=None), \
             patch.object(a,'prepare',return_value={'title':'요리','dish':'다른 요리','description':'안내\n\nWK-20261126'}) as prepare, \
             patch.object(a,'render_reviewed',return_value=Path('test.mp4')) as render, \
             patch.object(a,'upload',return_value=self.vid) as upload, \
             patch.object(a,'verify_private_test',return_value={'upload_status':'processed'}) as verify:
            self.assertEqual(a.run_private_test(NOW),'private_verified')
            write.assert_not_called()
            self.assertIn('망고 플로트',prepare.call_args.args[2])
            render.assert_called_once()
            self.assertEqual(upload.call_args.args[1]['description'],'안내\n\n'+self.code)
            self.assertIsNone(upload.call_args.args[3])
            self.assertEqual(upload.call_args.kwargs,{'private_test':True})
            verify.assert_called_once_with(self.vid,'token',self.code)

    def test_private_readback_rejects_schedule_public_other_channel_or_bad_processing(self):
        base = {'id':self.vid,'snippet':{'channelId':yt.TEMPLATE['channel_id'],
                'title':'[비공개 테스트] 요리','description':'안내\n'+self.code},
                'status':{'privacyStatus':'private','uploadStatus':'processed'}}
        with patch.object(yt,'http',return_value={'items':[base]}):
            self.assertEqual(yt.verify_private_test(self.vid,'token',self.code)['upload_status'],'processed')
        for section, field, value in [('status','publishAt','2026-11-26T10:00:00Z'),
            ('status','privacyStatus','public'),('snippet','channelId','other'),
            ('status','uploadStatus','failed'),('snippet','description','no marker')]:
            variant = copy.deepcopy(base)
            variant[section][field] = value
            with patch.object(yt,'http',return_value={'items':[variant]}), self.assertRaises(RuntimeError):
                yt.verify_private_test(self.vid,'token',self.code)


class LateTriggerAfterWindow(unittest.TestCase):
    """GitHub delay can start the 16:07 trigger after 23:10 KST (seen 12/22-12/25)."""
    LATE = datetime(2026,12,25,23,39,tzinfo=a.KST)
    TARGET = date(2026,12,26)
    EXPECTED = datetime(2026,12,26,19,0,tzinfo=a.KST)

    def closed(self, ledger, *, find=None, verify=None):
        with patch.object(a,'read_ledger',return_value=(ledger,'sha')), \
             patch.object(a,'youtube_token',return_value=('token','uploads')), \
             patch.object(a,'find_existing',**(find or {'return_value':None})) as found, \
             patch.object(a,'verify_reservation',**(verify or {})) as verified, \
             patch.object(a,'run') as produce, patch.object(a,'write_ledger') as write, \
             redirect_stdout(io.StringIO()) as out:
            result = a.run_schedule_tomorrow(self.LATE)
        produce.assert_not_called()
        write.assert_not_called()
        return result, out.getvalue(), found, verified

    def test_recorded_reservation_is_verified_read_only(self):
        ledger = {'2026-12-26':{'status':'scheduled','video_id':'Kitchen0001'}}
        result, out, found, verified = self.closed(ledger)
        self.assertEqual(result, 'done')
        self.assertIn('outcome=reserved_existing', out)
        verified.assert_called_once_with('Kitchen0001','token',a.code_for('2026-12-26'),self.EXPECTED)
        found.assert_not_called()

    def test_external_or_found_reservation_counts(self):
        result, out, _, _ = self.closed({}, find={'side_effect':a.ExternalReservationVerified('x')})
        self.assertEqual(result, 'external_reservation_verified')
        self.assertIn('outcome=reserved_external_existing', out)
        result, out, _, verified = self.closed({}, find={'return_value':'Kitchen0002'})
        self.assertEqual(result, 'done')
        verified.assert_called_once()

    def test_nothing_booked_or_unverifiable_stays_closed(self):
        result, out, _, _ = self.closed({})
        self.assertEqual(result, 'prior_day_window_closed')
        self.assertIn('World Kitchen reservation not verified', out)
        result, _, _, _ = self.closed({'2026-12-26':{'status':'scheduled','video_id':'Kitchen0001'}},
                                      verify={'side_effect':RuntimeError('mismatch')})
        self.assertEqual(result, 'prior_day_window_closed')


if __name__ == '__main__':
    unittest.main()
