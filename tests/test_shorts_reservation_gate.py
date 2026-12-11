import os
from datetime import datetime, timedelta
from io import StringIO
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from shorts_reservation_gate import SEOUL, check_result, read_result

ROOT = Path(__file__).resolve().parents[1]


class ReservationGate(unittest.TestCase):
    def call(self, channel, lines, expected):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status"
            summary = Path(directory) / "summary"
            path.write_text(lines, encoding="utf-8")
            command = [sys.executable, str(ROOT / "shorts_reservation_gate.py"),
                       "--channel", channel, "--results", str(path)]
            result = subprocess.run(command, text=True, capture_output=True,
                                    env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)}, check=False)
            self.assertEqual(result.returncode, expected)
            return result.stdout, summary.read_text()

    def test_empty_or_unapproved_no_longer_green(self):
        for outcome in ("owner_viewpoint_pending", "draft_preview_only",
                        "partial_or_no_reservation", "prior_day_window_closed"):
            with self.subTest(outcome=outcome):
                log, summary = self.call("ojirap",
                    "shorts_result channel=ojirap release_date=2026-12-09 outcome=" + outcome, 78)
                self.assertIn("not_verified", summary)
                self.assertIn(outcome, log)
        self.assertIn("missing_or_invalid_evidence", self.call("ojirap", "", 78)[0])

    def test_kitchen_hold_and_native_reservation_have_distinct_job_results(self):
        day = (datetime.now(SEOUL).date() + timedelta(days=1)).isoformat()
        base = "shorts_result channel=kitchen release_date=" + day + " outcome="
        self.assertIn("not_verified", self.call("kitchen",
            "::warning title=World Kitchen reservation not verified::" + base + "held", 78)[1])
        for outcome in ("reserved", "reserved_existing", "reserved_external_existing"):
            with self.subTest(outcome=outcome):
                log, summary = self.call("kitchen", base + outcome, 0)
                self.assertIn("| verified | " + outcome, log)
                self.assertIn(day, summary)
        self.assertIsNone(read_result([base.replace("kitchen", "ojirap") + "reserved_external_existing"], "ojirap"))

    def test_midnight_rejects_a_stale_success_without_changing_the_reservation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status"
            source = "shorts_result channel=ojirap release_date=2026-12-09 outcome=reserved"
            path.write_text(source)
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(check_result("ojirap", path, now=datetime(2026, 12, 8, 23, 59, 59, tzinfo=SEOUL)), 0)
                # 2026-12-10: overnight runs may reserve the same morning's 08:00 slot.
                self.assertEqual(check_result("ojirap", path, now=datetime(2026, 12, 9, 0, 0, tzinfo=SEOUL)), 0)
                self.assertEqual(check_result("ojirap", path, now=datetime(2026, 12, 9, 8, 0, tzinfo=SEOUL)), 78)
                self.assertEqual(check_result("kitchen", Path(directory) / "missing", now=datetime(2026, 12, 9, 0, 0, tzinfo=SEOUL)), 78)
            self.assertIn("reservation_outside_prior_day", out.getvalue())
            self.assertEqual(path.read_text(), source)

    def test_bad_date_conflicts_and_unrecognized_values_fail_closed(self):
        good = "shorts_result channel=ojirap release_date=2026-12-09 outcome=reserved"
        for lines in ((good, good), (good + " draft=DO_NOT_LEAK",),
                      (good.replace("2026-12-09", "2026-02-31"),),
                      (good.replace("2026-12-09", "unknown"),), (good.replace("ojirap", "kitchen"),)):
            with self.subTest(lines=lines):
                self.assertIsNone(read_result(lines, "ojirap"))
        log, summary = self.call("ojirap", good + " draft=DO_NOT_LEAK", 78)
        self.assertNotIn("DO_NOT_LEAK", log + summary)

    def test_each_production_workflow_calls_gate_with_the_correct_channel(self):
        for workflow, channel in (("shorts.yml", "ojirap"), ("world-kitchen.yml", "kitchen")):
            doc = (ROOT / ".github" / "workflows" / workflow).read_text()
            self.assertIn('python shorts_reservation_gate.py --channel ' + channel + ' --results "$safe_status"', doc)
