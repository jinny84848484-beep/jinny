"""Keep Korean date boundaries explicit when drafting or repairing an Ojirap short."""
import unittest

import cloud_runner as runner


class EditorialCalendarStyle(unittest.TestCase):
    def test_draft_and_repair_request_explicit_calendar_boundaries(self):
        for prompt in (runner.PROMPT, runner.FIX_PROMPT):
            self.assertIn('"11월 30일" (November 30)', prompt)
            self.assertIn('"1월 31일" (January 31)', prompt)
            self.assertIn('both in on-screen text and narration', prompt)
            self.assertIn('exact day in the verified facts', prompt)
            self.assertIn('identical to the first narrated sentence', prompt)
        self.assertIn('except calendar dates', runner.PROMPT)
        self.assertIn('dates such as "11월 30일" unchanged', runner.CORRECTION_PROMPT)
        self.assertNotIn(runner.KOREAN_DATE_STYLE, runner.REVIEW_PROMPT)
