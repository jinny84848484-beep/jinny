"""World Kitchen owner recipe directive (CEO order 2026-12-11)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from world_kitchen import directive as kd

GOOD = {"day": "2026-12-12", "dish": "감바스 알 아히요", "country": "Spain", "appliance": "stovetop",
        "sources": ["https://example.com/a", "https://example.com/b"],
        "stovetop_source": "https://example.com/a", "notes": ["2인분 기준"]}


class KitchenDirectiveTests(unittest.TestCase):
    def load(self, data, day="2026-12-12"):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "directives" / "kitchen"
            folder.mkdir(parents=True)
            (folder / (day + ".json")).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with patch.object(kd, "ROOT", Path(root)):
                return kd.load(day)

    def test_valid_directive_becomes_first_plan_clause(self):
        loaded = self.load(GOOD)
        self.assertEqual(loaded["dish"], "감바스 알 아히요")
        clause = kd.plan_clause(loaded)
        self.assertIn("OWNER DIRECTIVE", clause)
        self.assertIn("https://example.com/a", clause)

    def test_missing_or_malformed_directive_is_ignored(self):
        with tempfile.TemporaryDirectory() as root, patch.object(kd, "ROOT", Path(root)):
            self.assertIsNone(kd.load("2026-12-12"))
        for bad in ({**GOOD, "day": "2026-12-13"}, {**GOOD, "sources": ["https://example.com/a"]},
                    {**GOOD, "stovetop_source": "https://other.example/x"}, {**GOOD, "appliance": "oven"}):
            with self.subTest(bad=bad):
                self.assertIsNone(self.load(bad))
        self.assertEqual(kd.plan_clause(None), "")

    def test_rejected_directive_dish_is_not_forced_again(self):
        self.assertEqual(kd.plan_clause(kd.validate(GOOD, "2026-12-12"), ["감바스 알 아히요"]), "")


if __name__ == "__main__":
    unittest.main()
