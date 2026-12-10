import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cloud_runner
import owner_viewpoint
from world_kitchen import daily
import shorts_start_backup as b
from prior_day_recovery import ReleaseSlotUnavailable

DAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 9, 10, 35, tzinfo=b.SEOUL)
ENV = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
       'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_RUN_ID':'100',
       'GITHUB_TOKEN':'fixture', 'GITHUB_REPOSITORY':b.REPO}


def run(rid=100, *, channel='ojirap', status='in_progress', event='workflow_dispatch', at=NOW):
    return dict(id=rid, path=b.CHANNELS[channel][1], head_branch='main',
                status=status, event=event, created_at=at.isoformat())


def snap(*rows):
    return dict(total_count=len(rows), workflow_runs=list(rows))


class StartBackup(TestCase):
    def setUp(self):
        notes = patch.object(b, 'run_annotations', return_value=[])
        notes.start()
        self.addCleanup(notes.stop)

    def test_late_native_run_closed_for_earlier_day_no_longer_blocks(self):
        # 12/10 10:30: a 12/09 slot arrived late and closed for 12/10 release.
        late = run(101, event='schedule', status='completed', at=NOW - timedelta(minutes=5))
        gate = 'Reservation gate: ojirap | KST release: 2026-12-09 | not_verified | prior_day_window_closed'
        with patch.object(b, 'list_today', return_value=snap(run(), late)), \
             patch.object(b, 'run_annotations', return_value=['Process completed with exit code 78.', gate]):
            self.assertEqual(b.runner_gate('ojirap', DAY.isoformat(), NOW, ENV), DAY)
        self.assertEqual(b.decision(snap(late), 'ojirap', NOW, DAY, closed_runs={101}), 'dispatch_allowed')

    def test_closed_evidence_must_be_exact_earlier_day_and_same_channel(self):
        base = 'Reservation gate: {c} | KST release: {d} | {s} | {o}'
        ok = dict(c='ojirap', d='2026-12-09', s='not_verified', o='prior_day_window_closed')
        self.assertTrue(b.closed_for_earlier_day([base.format(**ok)], 'ojirap', DAY))
        for change in (dict(d='2026-12-10'), dict(d='2026-12-11'), dict(c='kitchen'), dict(s='verified'),
                       dict(o='editorial_review_failed'), dict(o='unknown')):
            with self.subTest(change=change):
                self.assertFalse(b.closed_for_earlier_day([base.format(**{**ok, **change})], 'ojirap', DAY))
        self.assertFalse(b.closed_for_earlier_day([], 'ojirap', DAY))
        self.assertFalse(b.closed_for_earlier_day(['Reservation gate: garbage'], 'ojirap', DAY))
        mixed = [base.format(**ok), base.format(**{**ok, 'd': '2026-12-10', 'o': 'nothing_publishable'})]
        self.assertFalse(b.closed_for_earlier_day(mixed, 'ojirap', DAY))

    def test_closed_lookup_errors_or_active_runs_keep_veto(self):
        late = run(101, event='schedule', status='completed', at=NOW - timedelta(minutes=5))
        live = run(102, event='schedule', status='in_progress', at=NOW - timedelta(minutes=5))
        manual = run(103, event='workflow_dispatch', status='completed', at=NOW - timedelta(minutes=5))
        gate = 'Reservation gate: ojirap | KST release: 2026-12-09 | not_verified | prior_day_window_closed'
        with patch.object(b, 'run_annotations', side_effect=OSError):
            self.assertEqual(b.find_closed_runs(snap(late), 'ojirap', DAY, 'fixture'), frozenset())
        with patch.object(b, 'run_annotations', return_value=[gate]) as notes:
            self.assertEqual(b.find_closed_runs(snap(late, live, manual), 'ojirap', DAY, 'fixture'), {101})
            notes.assert_called_once_with(101, 'fixture')
        self.assertEqual(b.decision(snap(live), 'ojirap', NOW, DAY, closed_runs={102}), 'another_run_exists')
        self.assertEqual(b.decision(snap(manual), 'ojirap', NOW, DAY, closed_runs={103}), 'another_run_exists')

    def test_dates_and_windows_are_strict(self):
        for channel in b.CHANNELS:
            for value in (NOW - timedelta(hours=1), NOW.replace(hour=21, minute=41), NOW+timedelta(days=1)):
                with self.assertRaises(ReleaseSlotUnavailable):
                    b.backup_release_date(DAY.isoformat(), value, ENV)
                self.assertEqual(b.decision(snap(), channel, value, DAY), 'outside_prior_day_window')
        self.assertEqual(b.backup_release_date(DAY.isoformat(), NOW, ENV), DAY)

    def test_non_main_non_dispatch_and_retry_stop_before_api(self):
        for key, val in [('GITHUB_EVENT_NAME','schedule'),('GITHUB_REF','refs/heads/branch'),
                         ('GITHUB_RUN_ATTEMPT','2'),('GITHUB_RUN_ATTEMPT',''),
                         ('GITHUB_REPOSITORY','another/repo')]:
            with self.subTest(key=key,val=val), patch.object(b,'list_today') as api:
                with self.assertRaises(ReleaseSlotUnavailable):
                    b.runner_gate('ojirap',DAY.isoformat(),NOW,{**ENV,key:val})
                api.assert_not_called()

    def test_fail_closed_for_incomplete_snapshot_or_unseen_own_run(self):
        self.assertEqual(b.decision({'workflow_runs':[],'total_count':1}, 'ojirap', NOW, DAY),
                         'incomplete_actions_snapshot')
        self.assertEqual(b.decision(snap(),'ojirap',NOW,DAY,workflow_run_id=100), 'own_backup_not_visible')
        with self.assertRaises(ValueError):
            b.decision(snap(run(channel='kitchen')), 'ojirap', NOW, DAY)

    def test_active_or_failed_native_and_manual_attempts_block(self):
        for event in ('workflow_dispatch','schedule'):
            for status in ('in_progress','queued','completed'):
                with self.subTest(event=event,status=status):
                    other=run(101,event=event,status=status,at=NOW-timedelta(minutes=1))
                    with patch.object(b,'list_today',return_value=snap(run(),other)):
                        with self.assertRaisesRegex(ReleaseSlotUnavailable,'another_run_exists'):
                            b.runner_gate('ojirap',DAY.isoformat(),NOW,ENV)

    def test_previous_late_slot_before_first_start_only_ignores_completed_native(self):
        late=run(101,event='schedule',status='completed',at=NOW.replace(hour=8,minute=29))
        with patch.object(b,'list_today',return_value=snap(run(),late)):
            self.assertEqual(b.runner_gate('ojirap',DAY.isoformat(),NOW,ENV), DAY)
        late['status']='in_progress'
        self.assertEqual(b.decision(snap(late),'ojirap',NOW,DAY),'another_run_exists')

    def test_decision_rejects_ambiguous_or_unexpected_data(self):
        for rows in (snap(run(),run()), snap(run(at=NOW+timedelta(minutes=1))),
                     snap({**run(), 'head_branch':'dev'}),snap({**run(), 'status':'???'})):
            with self.assertRaises(ValueError):
                b.decision(rows,'ojirap',NOW,DAY)

    def test_external_dry_run_and_uncertain_post_never_repeat(self):
        with TemporaryDirectory() as folder, patch.object(b,'list_today',return_value=snap()), \
             patch.object(b,'github_request',side_effect=OSError) as send, patch.object(b,'datetime',wraps=datetime) as clock, \
             patch.object(b,'decision',return_value='dispatch_allowed'):
            clock.now.return_value=NOW
            path=Path(folder)
            self.assertEqual(b.run_external('kitchen',DAY,path,now=NOW,token='fixture'),'dispatch_allowed')
            send.assert_not_called()
            with self.assertRaises(OSError):
                b.run_external('kitchen',DAY,path,now=NOW,token='fixture',execute=True)
            self.assertEqual(b.run_external('kitchen',DAY,path,now=NOW,token='fixture',execute=True),'already_claimed')
            send.assert_called_once_with('kitchen','fixture',target=DAY)

    def test_external_rechecks_before_post_and_will_not_start_second_producer(self):
        with TemporaryDirectory() as folder, patch.object(b,'list_today',side_effect=[snap(),snap(run())]), \
             patch.object(b,'decision',side_effect=['dispatch_allowed','another_run_exists']), \
             patch.object(b,'github_request') as send:
            self.assertEqual(b.run_external('ojirap',DAY,Path(folder),now=NOW,token='fixture',execute=True),
                             'another_run_exists')
            send.assert_not_called()

    def test_ojirap_runner_gate_is_before_any_production_and_binds_exact_date(self):
        with patch.object(cloud_runner.p,'now',return_value=NOW), patch.object(cloud_runner,'produce') as produce, \
             patch.object(cloud_runner,'runner_gate',side_effect=[ReleaseSlotUnavailable('blocked'),DAY]):
            with self.assertRaises(ReleaseSlotUnavailable):
                cloud_runner.run_scheduled_backup(DAY.isoformat())
            produce.assert_not_called()
            cloud_runner.run_scheduled_backup(DAY.isoformat())
            produce.assert_called_once_with(schedule_tomorrow=True,expected_day=DAY.isoformat(),validated_backup=True)

    def test_kitchen_runner_gate_is_before_any_production_and_binds_exact_date(self):
        with patch.dict(os.environ,{'TARGET_RELEASE_DATE':DAY.isoformat()}), \
             patch.object(daily,'runner_gate',side_effect=[ReleaseSlotUnavailable('blocked'),DAY]), \
             patch.object(daily,'run_dated_window') as produce:
            with self.assertRaises(ReleaseSlotUnavailable):
                daily.main(['--scheduled-backup'])
            produce.assert_not_called()
            daily.main(['--scheduled-backup'])
            self.assertEqual(produce.call_args.args[0], DAY - timedelta(days=1))

    def test_ojirap_absent_approved_invalid_paths_still_distinct(self):
        # Stop at provider preflight: validate route without any paid request.
        env = {**ENV,'OJIRAP_HOSTED_PRIVATE':'1','PUBLIC_UPLOADS_ENABLED':'true'}
        for state, should_start in [('absent',True),('approved',True),('invalid',False)]:
            with self.subTest(state=state), patch.dict(os.environ,env,clear=True), \
                 patch.object(cloud_runner.p,'now',return_value=NOW), \
                 patch.object(cloud_runner,'journal_get',return_value=({'days':{},'publications':[]},'sha')), \
                 patch.object(cloud_runner,'ojirap_upcoming_room',return_value=True), \
                 patch.object(cloud_runner,'reconcile_scheduled',return_value='sha'), \
                 patch.object(owner_viewpoint,'hosted_packet',return_value=(state,{})), \
                 patch.object(cloud_runner,'preflight',side_effect=RuntimeError('test cutoff')) as pre:
                if should_start:
                    with self.assertRaisesRegex(RuntimeError,'test cutoff'):
                        cloud_runner.produce(schedule_tomorrow=True,expected_day=DAY.isoformat(),validated_backup=True)
                    pre.assert_called_once()
                else:
                    with self.assertRaises(owner_viewpoint.ViewpointPending):
                        cloud_runner.produce(schedule_tomorrow=True,expected_day=DAY.isoformat(),validated_backup=True)
                    pre.assert_not_called()

    def test_shared_workflow_serialization_and_safe_status_gate(self):
        root=Path(__file__).resolve().parents[1]
        for channel, group in [('ojirap','shorts-production'),('kitchen','world-kitchen-single-producer')]:
            content = (root/b.CHANNELS[channel][1]).read_text()
            self.assertIn('group: '+group,content)
            self.assertIn('cancel-in-progress: false',content)
            self.assertIn('scheduled_backup',content)
            self.assertIn('shorts_reservation_gate.py --channel '+channel,content)
