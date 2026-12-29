#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pure timed Dark Energy curve for the Pioneer 3.1.7 mod.

The native patch replaces only the engine's EnergyBase term.  Hero, building
and grail terms are deliberately not passed through this module's limit: the
engine adds them afterwards, so the total pool may exceed 30000.

``elapsed_days`` is zero-based: the first day of a new game is 0.  Lua's
``GetDate(DAY)`` is one-based, hence ``timed_base_for_lua_day(day)`` subtracts
one before evaluating the curve.
"""

from __future__ import annotations

BASE = 200
STEP = 1000
INTERVAL_DAYS = 7
TIMED_LIMIT = 30000
FINAL_STEP = 800


def timed_base(elapsed_days: int) -> int:
    """Return the timed EnergyBase term after ``elapsed_days`` full days.

    Full weekly steps are +1000.  The thirtieth step is capped at 30000,
    making its actual increment +800; later days remain at 30000.  This is an
    absolute value, not an accumulated delta, so loading a save cannot drift
    the curve.
    """
    if isinstance(elapsed_days, bool) or not isinstance(elapsed_days, int):
        raise TypeError("elapsed_days must be an integer")
    if elapsed_days < 0:
        raise ValueError("elapsed_days cannot be negative")
    steps = elapsed_days // INTERVAL_DAYS
    return min(TIMED_LIMIT, BASE + STEP * steps)


def elapsed_days_from_lua_day(game_day: int) -> int:
    """Convert one-based Lua GetDate(DAY) to the engine's zero-based day."""
    if isinstance(game_day, bool) or not isinstance(game_day, int):
        raise TypeError("game_day must be an integer")
    if game_day < 1:
        raise ValueError("Lua game day starts at 1")
    return game_day - 1


def timed_base_for_lua_day(game_day: int) -> int:
    """Return the timed term for a one-based Lua game day."""
    return timed_base(elapsed_days_from_lua_day(game_day))


def total_cap(timed_term: int, *additional_terms: int) -> int:
    """Model the engine's sum without capping hero/building/grail bonuses."""
    values = (timed_term,) + additional_terms
    if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
        raise TypeError("cap terms must be integers")
    if any(v < 0 for v in values):
        raise ValueError("cap terms cannot be negative")
    return sum(values)


def boundary_schedule() -> list[tuple[int, int, int, int]]:
    """Return (elapsed day, Lua day, timed term, increment) at each change."""
    last_day = ((TIMED_LIMIT - BASE + STEP - 1) // STEP) * INTERVAL_DAYS
    result = []
    previous = None
    for day in range(0, last_day + 1, INTERVAL_DAYS):
        value = timed_base(day)
        increment = value if previous is None else value - previous
        result.append((day, day + 1, value, increment))
        previous = value
    return result
