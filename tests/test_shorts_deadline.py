import datetime as dt
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import cloud_runner as oj
from world_kitchen import daily as wk


class PriorDayDeadline(unittest.TestCase):
    def test_actual_cron_delayed_to_same_evening_reserves_the_original_next_day(self):
        # Real runner is 9h+ after opening; morning schedule still owns this day.
        now = dt.datetime(2026, 12, 7, 19, 22, tzinfo=oj.SEOUL)
        for module, cron_name, cron, slot in (
            (oj, 'OJIRAP_SCHEDULE', '13 0 * * *', '2026-12-07T10:20:00Z'),
            (wk, 'KITCHEN_SCHEDULE', '23 0 * * *', '2026-12-07T10:20:00Z'),
        ):
            env = {cron_name: cron, 'GITHUB_EVENT_NAME': 'schedule', 'GITHUB_RUN_ID': '123',
                   'GITHUB_REPOSITORY': 'owner/repo', 'GITHUB_TOKEN': 'synthetic'}
            info = {'id': 123, 'event': 'schedule', 'head_branch': 'main', 'created_at': slot}
            with self.subTest(cron=cron), patch.dict(module.os.environ, env, clear=True), \
                    patch.object(module, 'http', return_value=info):
                selected = oj.ojirap_schedule_owner_day(now) if module is oj else wk.scheduled_run_day()
                self.assertEqual(selected, now.date())

    def test_ojirap_opens_morning_checks_existing_slot_and_emits_safe_success(self):
        now = dt.datetime(2026, 12, 7, 9, 13, tzinfo=oj.SEOUL)
        with patch.dict(oj.os.environ, {'PUBLIC_UPLOADS_ENABLED': 'true'}, clear=True), \
                patch.object(oj.p,'now',return_value=now), \
                patch.object(oj,'journal_get',return_value=({'days':{}},'sha')), \
                patch.object(oj,'ojirap_upcoming_room',return_value=False) as native, \
                patch.object(oj.failure,'summary') as summary, patch.object(oj,'openai') as paid:
            self.assertEqual(oj.produce(schedule_tomorrow=True), 'reserved_existing')
            native.assert_called_once_with('2026-12-08', {})
            summary.assert_called_once_with('shorts_result channel=ojirap release_date=2026-12-08 outcome=reserved_existing')
            paid.assert_not_called()

    def test_ojirap_gap_between_late_cutoff_and_window_never_opens_ledger(self):
        # 2026-12-10: after 07:20 the same morning's slot is too close; before 09:00 the
        # next day's window has not opened. Nothing is produced or paid for.
        now = dt.datetime(2026, 12, 8, 7, 30, tzinfo=oj.SEOUL)
        with patch.dict(oj.os.environ, {'PUBLIC_UPLOADS_ENABLED':'true','GITHUB_EVENT_NAME':'schedule'},clear=True), \
                patch.object(oj.p,'now',return_value=now), \
                patch.object(oj,'journal_get') as ledger, patch.object(oj.failure,'summary') as summary:
            self.assertEqual(oj.produce(schedule_tomorrow=True), 'before_window')
            summary.assert_called_once_with('shorts_result channel=ojirap release_date=2026-12-09 outcome=before_window')
            ledger.assert_not_called()

    def test_ojirap_delayed_overnight_run_still_targets_the_same_morning(self):
        # GitHub delivered 12/9 evening backups between 00:50 and 08:16 on 12/10.
        for hour, minute in ((0, 50), (3, 19), (7, 19)):
            now = dt.datetime(2026, 12, 10, hour, minute, tzinfo=oj.SEOUL)
            with self.subTest(now=now), patch.dict(oj.os.environ, {'PUBLIC_UPLOADS_ENABLED':'true','GITHUB_EVENT_NAME':'schedule'},clear=True), \
                    patch.object(oj.p,'now',return_value=now), \
                    patch.object(oj,'journal_get',side_effect=RuntimeError('ledger opened')):
                self.assertEqual(oj.ojirap_clock_owner_day(now), dt.date(2026, 12, 9))
                with self.assertRaisesRegex(RuntimeError, 'ledger opened'):
                    oj.produce(schedule_tomorrow=True)
                self.assertTrue(oj.prior_day_open(oj.morning_release('2026-12-10'), now))

    def test_ojirap_complete_journal_with_partial_native_coverage_is_not_success(self):
        now = dt.datetime(2026, 12, 8, 19, 52, tzinfo=oj.SEOUL)
        day = '2026-12-09'
        ledger = {'days': {day: {'status': 'complete'}}, 'publications': []}
        with patch.dict(oj.os.environ, {'PUBLIC_UPLOADS_ENABLED': 'true', 'GITHUB_EVENT_NAME': 'schedule'}, clear=True), \
                patch.object(oj.p, 'now', return_value=now), \
                                patch.object(oj, 'journal_get', return_value=(ledger, 'sha')), \
                patch.object(oj, 'ojirap_upcoming_room', return_value=True), \
                patch.object(oj, 'verify_completed_ojirap_batch') as verify, \
                patch.object(oj.failure, 'summary') as summary, patch.object(oj, 'openai') as paid:
            self.assertEqual(oj.produce(schedule_tomorrow=True), 'partial_or_no_reservation')
            verify.assert_called_once_with(ledger['days'][day], day)
            summary.assert_called_once_with(
                'shorts_result channel=ojirap release_date=2026-12-09 outcome=partial_or_no_reservation')
            paid.assert_not_called()

    def test_kitchen_no_early_or_late_start_and_hold_is_not_counted_as_reserved(self):
        owner = dt.datetime(2026, 12, 7, 9, 23, tzinfo=wk.KST)
        cases = ((owner.replace(hour=8),'before_window'),
                 (owner.replace(hour=23,minute=11),'prior_day_window_closed'),
                 (owner.replace(day=8,hour=3),'held'),
                 (owner,'held'))
        for now,wanted in cases:
            log=io.StringIO()
            with self.subTest(now=now), \
                    patch.object(wk,'run', return_value='held') as run, redirect_stdout(log):
                self.assertEqual(wk.run_schedule_tomorrow(now),wanted)
                self.assertIn(f'release_date=2026-12-08 outcome={wanted}',log.getvalue())
                self.assertIn('::warning',log.getvalue())
                if wanted == 'held':
                    run.assert_called_once_with(now,target_date=dt.date(2026,12,8))
                else:
                    run.assert_not_called()
