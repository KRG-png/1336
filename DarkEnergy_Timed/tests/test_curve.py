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
        self.assertEqual((BASE, STEP, INTERVAL_DAYS, TIMED_LIMIT, FINAL_STEP), (200, 1000, 7, 30000, 800))

    def test_initial_value_and_full_steps(self):
        expected = [200 + 1000 * week for week in range(30)]
        self.assertEqual([timed_base(week * INTERVAL_DAYS) for week in range(30)], expected)
        self.assertEqual(expected[-1], 29200)
        self.assertEqual(timed_base(30 * INTERVAL_DAYS), 30000)

    def test_value_changes_only_at_seven_day_boundaries(self):
        for day in range(0, 230):
            expected = timed_base((day // INTERVAL_DAYS) * INTERVAL_DAYS)
            self.assertEqual(timed_base(day), expected, day)
        self.assertEqual(timed_base(6), 200)
        self.assertEqual(timed_base(7), 1200)
        self.assertEqual(timed_base(13), 1200)
        self.assertEqual(timed_base(14), 2200)

    def test_final_step_is_capped_800_and_then_flat(self):
        self.assertEqual(timed_base(203), 29200)
        self.assertEqual(timed_base(209), 29200)
        self.assertEqual(timed_base(210), 30000)
        self.assertEqual(timed_base(210) - timed_base(209), FINAL_STEP)
        self.assertEqual(timed_base(217), 30000)
        self.assertEqual(timed_base(100000), 30000)

    def test_lua_day_is_one_based(self):
        self.assertEqual(elapsed_days_from_lua_day(1), 0)
        self.assertEqual(timed_base_for_lua_day(1), 200)
        self.assertEqual(timed_base_for_lua_day(7), 200)
        self.assertEqual(timed_base_for_lua_day(8), 1200)
        self.assertEqual(timed_base_for_lua_day(15), 2200)
        self.assertEqual(timed_base_for_lua_day(204), 29200)
        self.assertEqual(timed_base_for_lua_day(210), 29200)
        self.assertEqual(timed_base_for_lua_day(211), 30000)

    def test_additional_engine_terms_are_not_capped(self):
        self.assertEqual(total_cap(timed_base(210), 37, 150, 150), 30337)
        self.assertEqual(total_cap(30000, 5000), 35000)

    def test_schedule_has_explicit_final_delta(self):
        schedule = boundary_schedule()
        self.assertEqual(schedule[0], (0, 1, 200, 200))
        self.assertEqual(schedule[-2], (203, 204, 29200, 1000))
        self.assertEqual(schedule[-1], (210, 211, 30000, 800))
        self.assertEqual(len(schedule), 31)
        self.assertEqual([row[3] for row in schedule[1:-1]], [1000] * 29)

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
