import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curve import (  # noqa: E402
    BASE,
    FINAL_STEP,
    INTERVAL_DAYS,
    STEP,
    TIMED_LIMIT,
    boundary_schedule,
    elapsed_days_from_lua_day,
    timed_base,
    timed_base_for_lua_day,
    total_cap,
)


class TimedCurveTests(unittest.TestCase):
    def test_constants_match_approved_curve(self):
        self.assertEqual((BASE, STEP, INTERVAL_DAYS, TIMED_LIMIT, FINAL_STEP), (200, 1000, 14, 10000, 800))

    def test_initial_value_and_full_steps(self):
        expected = [200, 1200, 2200, 3200, 4200, 5200, 6200, 7200, 8200, 9200]
        self.assertEqual([timed_base(day * INTERVAL_DAYS) for day in range(10)], expected)

    def test_value_changes_only_at_fourteen_day_boundaries(self):
        for day in range(0, 160):
            expected = timed_base((day // INTERVAL_DAYS) * INTERVAL_DAYS)
            self.assertEqual(timed_base(day), expected, day)
        self.assertEqual(timed_base(13), 200)
        self.assertEqual(timed_base(14), 1200)
        self.assertEqual(timed_base(27), 1200)
        self.assertEqual(timed_base(28), 2200)

    def test_final_step_is_capped_800_and_then_flat(self):
        self.assertEqual(timed_base(126), 9200)
        self.assertEqual(timed_base(139), 9200)
        self.assertEqual(timed_base(140), 10000)
        self.assertEqual(timed_base(140) - timed_base(139), FINAL_STEP)
        self.assertEqual(timed_base(154), 10000)
        self.assertEqual(timed_base(100000), 10000)

    def test_lua_day_is_one_based(self):
        self.assertEqual(elapsed_days_from_lua_day(1), 0)
        self.assertEqual(timed_base_for_lua_day(1), 200)
        self.assertEqual(timed_base_for_lua_day(14), 200)
        self.assertEqual(timed_base_for_lua_day(15), 1200)
        self.assertEqual(timed_base_for_lua_day(29), 2200)
        self.assertEqual(timed_base_for_lua_day(140), 9200)
        self.assertEqual(timed_base_for_lua_day(141), 10000)

    def test_additional_engine_terms_are_not_capped(self):
        self.assertEqual(total_cap(timed_base(140), 37, 150, 150), 10337)
        self.assertEqual(total_cap(10000, 5000), 15000)

    def test_schedule_has_explicit_final_delta(self):
        schedule = boundary_schedule()
        self.assertEqual(schedule[0], (0, 1, 200, 200))
        self.assertEqual(schedule[-2], (126, 127, 9200, 1000))
        self.assertEqual(schedule[-1], (140, 141, 10000, 800))
        self.assertEqual(len(schedule), 11)

    def test_invalid_days_are_rejected(self):
        for value in (-1, -100):
            with self.assertRaises(ValueError):
                timed_base(value)
        for value in (0, -1):
            with self.assertRaises(ValueError):
                elapsed_days_from_lua_day(value)
        with self.assertRaises(TypeError):
            timed_base(True)
        with self.assertRaises(TypeError):
            timed_base(1.5)


if __name__ == "__main__":
    unittest.main()
