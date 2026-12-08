from contextlib import redirect_stdout
from io import StringIO
import subprocess
import sys
import unittest
from unittest.mock import patch

from world_kitchen import hosted


class HostedKitchenLogTests(unittest.TestCase):
    def test_only_date_and_outcome_are_forwarded(self):
        status = 'shorts_result channel=kitchen release_date=2026-01-09 outcome=reserved_existing'
        self.assertEqual(hosted.public_line(status + '\n'), status)
        external = status.replace('reserved_existing', 'reserved_external_existing')
        self.assertEqual(hosted.public_line(external), external)
        self.assertIsNone(hosted.public_line(status + ' https://example.invalid/video'))
        self.assertIsNone(hosted.public_line(status.replace('01-09', '01-99')))
        self.assertIsNone(hosted.public_line(status.replace('2026-01-09', 'unknown')))

    def test_manual_hold_omits_id_and_qa_omits_entire_line(self):
        marker = 'SYNTH123456'
        self.assertEqual(hosted.public_line(
            'World Kitchen stopped: Unmarked World Kitchen private reservation at target time: '
            + marker + '; inspect Studio before any upload'),
            'world_kitchen_diagnostic reason=manual_reservation_present')
        for line in ('Private QA insert returned video ID ', 'World Kitchen already recorded: ',
                     'Scheduled draft-recipe: https://example.invalid/', 'token=',
                     '::error::', 'Traceback draft='):
            self.assertIsNone(hosted.public_line(line + marker))

    def test_real_pipe_preserves_nonzero_exit_and_filters_both_streams(self):
        real_popen = subprocess.Popen
        script = (
            "import sys; print('unpublished title SYNTH123456'); "
            "print('World Kitchen stopped: exception with SYNTH123456', file=sys.stderr); "
            "print('response body TOKEN_SYNTHETIC', file=sys.stderr); sys.exit(47)"
        )
        with patch.object(hosted.subprocess, 'Popen', side_effect=lambda _, **kw:
                          real_popen([sys.executable, '-c', script], **kw)):
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(hosted.run(), 47)
        self.assertEqual(out.getvalue(), 'world_kitchen_diagnostic reason=stopped_unclassified\n')

    def test_provider_quota_classification_is_not_raw_diagnostic(self):
        self.assertEqual(hosted.public_line('World Kitchen stopped: OpenAI reported insufficient_quota; raw SYNTH123456'),
                         'world_kitchen_diagnostic reason=openai_insufficient_quota')

        self.assertEqual(hosted.public_line(
            'World Kitchen stopped: CEO ALARM (World Kitchen connection/credits): '
            'api.openai.com HTTP 429 billing_reason=billing_hard_limit_reached'),
            'world_kitchen_diagnostic reason=openai_insufficient_quota')
        self.assertEqual(hosted.public_line('World Kitchen stopped: api.openai.com HTTP 429'),
                         'world_kitchen_diagnostic reason=openai_429_unclassified')

    def test_workflow_uses_log_boundary_for_all_four_modes(self):
        from pathlib import Path
        yaml = (Path(__file__).resolve().parents[1] / '.github/workflows/world-kitchen.yml').read_text()
        for mode, args in [('production', ''), ('private_test', ' --private-test'),
                           ('recover_release_slot', ' --recover-release-slot')]:
            self.assertIn(f'{mode}) python -m world_kitchen.hosted{args} ;;', yaml)
        self.assertIn('python -m world_kitchen.hosted --schedule-tomorrow >"$safe_status" || rc=$?', yaml)
        self.assertIn('python shorts_reservation_gate.py --channel kitchen --results "$safe_status"', yaml)
        self.assertNotIn('python -m world_kitchen.daily', yaml)
