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
        self.assertEqual((BASE, STEP, INTERVAL_DAYS, TIMED_LIMIT, FINAL_STEP), (200, 500, 7, 10000, 300))

    def test_initial_value_and_full_steps(self):
        expected = [200 + 500 * week for week in range(20)]
        self.assertEqual([timed_base(week * INTERVAL_DAYS) for week in range(20)], expected)
        self.assertEqual(expected[-1], 9700)
        self.assertEqual(timed_base(20 * INTERVAL_DAYS), 10000)

    def test_value_changes_only_at_seven_day_boundaries(self):
        for day in range(0, 160):
            expected = timed_base((day // INTERVAL_DAYS) * INTERVAL_DAYS)
            self.assertEqual(timed_base(day), expected, day)
        self.assertEqual(timed_base(6), 200)
        self.assertEqual(timed_base(7), 700)
        self.assertEqual(timed_base(13), 700)
        self.assertEqual(timed_base(14), 1200)

    def test_final_step_is_capped_300_and_then_flat(self):
        self.assertEqual(timed_base(133), 9700)
        self.assertEqual(timed_base(139), 9700)
        self.assertEqual(timed_base(140), 10000)
        self.assertEqual(timed_base(140) - timed_base(139), FINAL_STEP)
        self.assertEqual(timed_base(147), 10000)
        self.assertEqual(timed_base(100000), 10000)

    def test_lua_day_is_one_based(self):
        self.assertEqual(elapsed_days_from_lua_day(1), 0)
        self.assertEqual(timed_base_for_lua_day(1), 200)
        self.assertEqual(timed_base_for_lua_day(7), 200)
        self.assertEqual(timed_base_for_lua_day(8), 700)
        self.assertEqual(timed_base_for_lua_day(15), 1200)
        self.assertEqual(timed_base_for_lua_day(134), 9700)
        self.assertEqual(timed_base_for_lua_day(140), 9700)
        self.assertEqual(timed_base_for_lua_day(141), 10000)

    def test_additional_engine_terms_are_not_capped(self):
        self.assertEqual(total_cap(timed_base(140), 37, 150, 150), 10337)
        self.assertEqual(total_cap(10000, 5000), 15000)

    def test_schedule_has_explicit_final_delta(self):
        schedule = boundary_schedule()
        self.assertEqual(schedule[0], (0, 1, 200, 200))
        self.assertEqual(schedule[-2], (133, 134, 9700, 500))
        self.assertEqual(schedule[-1], (140, 141, 10000, 300))
        self.assertEqual(len(schedule), 21)
        self.assertEqual([row[3] for row in schedule[1:-1]], [500] * 19)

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
