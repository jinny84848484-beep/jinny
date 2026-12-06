"""Synthetic date dispatch, operator fallback, and native verification tests."""

import datetime as dt
import os
import unittest
from unittest.mock import patch

import cloud_runner as oj
from prior_day_recovery import SEOUL, ReleaseSlotUnavailable, manual_release_date
from world_kitchen import daily as kitchen

ENV = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"}
NOW = dt.datetime(2026, 12, 31, 15, 30, tzinfo=SEOUL)
TARGET = "2027-01-01"


class DateFence(unittest.TestCase):
    def validate(self, date=TARGET, now=NOW, env=ENV):
        return manual_release_date(date, now, env, earliest=dt.time(13), latest=dt.time(23, 10))

    def test_event_and_utc_rollover(self):
        self.assertEqual(self.validate(now=NOW.astimezone(dt.timezone.utc)), dt.date(2027, 1, 1))
        for env in ({}, {**ENV, "GITHUB_EVENT_NAME": "schedule"}, {**ENV, "GITHUB_REF": "refs/heads/feature"}):
            with self.subTest(env=env), self.assertRaises(ReleaseSlotUnavailable):
                self.validate(env=env)

    def test_explicit_date_cannot_roll_or_use_ambiguous_value(self):
        for value in (None, "", "tomorrow", "20270101", "2027-01-01 ", "2026-12-32", "2026-12-31", "2027-01-02"):
            with self.subTest(value=value), self.assertRaises(ReleaseSlotUnavailable):
                self.validate(date=value)
        for now in (NOW.replace(hour=12), NOW.replace(hour=23, minute=11), NOW + dt.timedelta(days=1),
                    NOW.replace(tzinfo=None)):
            with self.subTest(now=now), self.assertRaises(ReleaseSlotUnavailable):
                self.validate(now=now)


class DatedRecovery(unittest.TestCase):
    def test_wrong_date_stops_both_channels_before_calls(self):
        with patch.dict(os.environ, ENV, clear=True), patch.object(oj.p, "now", return_value=NOW), \
             patch.object(oj, "produce") as oj_run, patch.object(kitchen, "run") as kitchen_run:
            for entry in (oj.run_release_slot_recovery, lambda date: kitchen.recover_release_slot(date, NOW)):
                with self.assertRaises(ReleaseSlotUnavailable):
                    entry("2026-12-31")
        oj_run.assert_not_called()
        kitchen_run.assert_not_called()

    def test_ojirap_pins_target_and_checks_native_slot(self):
        record = {"status": "complete", "scheduled_uploads": []}
        journal = {"days": {TARGET: record}}
        with patch.dict(os.environ, ENV, clear=True), patch.object(oj.p, "now", return_value=NOW), \
             patch.object(oj, "produce") as run, patch.object(oj, "journal_get", return_value=(journal, "x")), \
             patch.object(oj, "ojirap_upcoming_room", side_effect=[False, True]) as inventory:
            oj.run_release_slot_recovery(TARGET)
            run.assert_called_once_with(schedule_tomorrow=True, expected_day=TARGET)
            inventory.assert_called_once_with(TARGET, record)
            with self.assertRaisesRegex(RuntimeError, "did not verify both"):
                oj.run_release_slot_recovery(TARGET)

    def test_kitchen_does_not_use_cron_and_fails_for_held_or_closed_attempt(self):
        with patch.dict(os.environ, ENV, clear=True), patch.object(kitchen, "scheduled_run_day") as cron, \
             patch.object(kitchen, "run", side_effect=["scheduled", "done", "held", "prior_day_window_closed"]) as run:
            self.assertEqual(kitchen.recover_release_slot(TARGET, NOW), "scheduled")
            run.assert_called_once_with(NOW, target_date=dt.date.fromisoformat(TARGET))
            self.assertEqual(kitchen.recover_release_slot(TARGET, NOW), "done")
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "did not verify"):
                    kitchen.recover_release_slot(TARGET, NOW)
        cron.assert_not_called()

    def test_production_hold_is_not_converted_to_success_or_replay(self):
        with patch.dict(os.environ, ENV, clear=True), patch.object(oj.p, "now", return_value=NOW), \
             patch.object(oj, "produce", side_effect=RuntimeError(oj.QUOTA_BLOCK_MESSAGE)) as oj_run, \
             patch.object(oj, "journal_get") as read, \
             patch.object(kitchen, "run", side_effect=RuntimeError(kitchen.QUOTA_BLOCK_MESSAGE)) as kitchen_run:
            for entry in (oj.run_release_slot_recovery, lambda date: kitchen.recover_release_slot(date, NOW)):
                with self.assertRaisesRegex(RuntimeError, "automatic replay blocked"):
                    entry(TARGET)
        self.assertEqual(oj_run.call_count, 1)
        self.assertEqual(kitchen_run.call_count, 1)
        read.assert_not_called()

    def test_workflows_keep_distinct_dated_and_scheduled_routes(self):
        for file in ("shorts.yml", "world-kitchen.yml"):
            workflow = (kitchen.ROOT / ".github" / "workflows" / file).read_text()
            with self.subTest(file=file):
                self.assertIn("target_release_date:", workflow)
                self.assertIn("TARGET_RELEASE_DATE: ${{ inputs.target_release_date }}", workflow)
                self.assertIn("recover_release_slot", workflow)
                self.assertIn("schedule_tomorrow", workflow)
