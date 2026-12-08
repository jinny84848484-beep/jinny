import unittest
from shorts_schedule_watch import inspect

def row(id,at,which='Daily Shorts',path='.github/workflows/shorts.yml',event='schedule',branch='main',status='completed'):
    return dict(id=id,name=which,path=path,created_at=at,run_started_at=at,event=event,head_branch=branch,status=status,conclusion='success' if status=='completed' else None)
OLD=row(1,'2026-12-04T14:55:00Z')
LAST='2026-12-05T21:55:00+09:00'
def check(rows,now=LAST):
    return inspect({'workflow_runs':rows},now,'2026-12-06')['channels']

class ScheduleWatch(unittest.TestCase):
    def test_prior_utc_date_same_kst_morning_is_not_tomorrow_production(self):
        a=check([OLD,row(2,'2026-12-04T20:25:00Z')])
        self.assertEqual(a['ojirap']['state'],'not_observed_after_last_slot')
        self.assertFalse(a['ojirap']['matches'])
    def test_manual_other_branch_and_other_workflow_never_count(self):
        rows=[OLD,row(2,'2026-12-05T07:40:00Z',event='workflow_dispatch'),
              row(3,'2026-12-05T07:55:00Z',branch='other'),
              row(4,'2026-12-05T08:05:00Z',path='.github/workflows/instagram.yml')]
        self.assertFalse(check(rows)['ojirap']['matches'])
    def test_in_progress_and_success_are_trigger_evidence_not_publication(self):
        rows=[OLD,row(2,'2026-12-05T04:40:00Z',status='queued'),
              row(3,'2026-12-05T06:20:00Z','World Kitchen daily','.github/workflows/world-kitchen.yml')]
        res=inspect({'workflow_runs':rows},LAST,'2026-12-06')
        self.assertFalse(res['provider_and_youtube_verified'])
        self.assertEqual(res['channels']['ojirap']['state'],'scheduled_run_active')
        self.assertEqual(res['channels']['kitchen']['state'],'scheduled_run_seen')
    def test_incomplete_snapshot_does_not_yield_no_run_alarm(self):
        self.assertEqual(check([])['ojirap']['state'],'incomplete_snapshot')
    def test_first_slot_window_does_not_report_absence(self):
        self.assertEqual(check([OLD],'2026-12-05T09:50:00+09:00')['ojirap']['state'],'first_slot_grace')
        self.assertEqual(check([OLD],'2026-12-05T10:00:00+09:00')['ojirap']['state'],'not_observed_after_first_slot')
        self.assertEqual(check([OLD],'2026-12-05T10:09:00+09:00')['kitchen']['state'],'not_observed_after_first_slot')
    def test_delayed_success_from_wrong_release_day_is_not_evidence(self):
        late = row(2, '2026-12-05T10:52:00Z')
        late['production_result'] = 'shorts_result channel=ojirap release_date=2026-12-05 outcome=prior_day_window_closed'
        self.assertEqual(check([OLD, late])['ojirap']['state'], 'only_other_release_results')
    def test_same_target_hold_not_mistaken_for_booked_even_on_green_legacy_run(self):
        late = row(2, '2026-12-05T10:52:00Z')
        late['production_result'] = 'shorts_result channel=ojirap release_date=2026-12-06 outcome=owner_viewpoint_pending'
        self.assertEqual(check([OLD, late])['ojirap']['state'], 'owner_viewpoint_pending')
        ok = row(3, '2026-12-05T12:10:00Z')
        ok['production_result'] = 'shorts_result channel=ojirap release_date=2026-12-06 outcome=reserved'
        self.assertEqual(check([OLD, late, ok])['ojirap']['state'], 'reservation_reported')
        ok['conclusion'] = 'failure'
        self.assertEqual(check([OLD, late, ok])['ojirap']['state'], 'reservation_evidence_conflict')
    def test_production_windows_match_active_workflows(self):
        import datetime as dt
        from pathlib import Path
        import re
        from shorts_schedule_watch import CHANNELS, KST
        root = Path(__file__).resolve().parents[1]
        for _, workflow_path, slots, _, _ in CHANNELS.values():
            yaml = (root / workflow_path).read_text()
            expected = []
            for minute, hour in re.findall(r"- cron: '([0-9]+) ([0-9]+) \* \* \*'", yaml):
                utc = dt.datetime(2026, 12, 8, int(hour), int(minute), tzinfo=dt.timezone.utc)
                expected.append(utc.astimezone(KST).time())
            self.assertEqual(tuple(expected), slots)
    def test_explicit_date_is_preserved_after_midnight(self):
        self.assertEqual(check([OLD],'2026-12-06T00:30:00+09:00')['kitchen']['next_day_release_kst'],'19:00')
    def test_future_and_duplicate_rejected(self):
        with self.assertRaises(ValueError): check([OLD,OLD])
        with self.assertRaises(ValueError): check([OLD,row(2,'2026-12-07T04:40:00Z')])
