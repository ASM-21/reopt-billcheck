"""Calendar for a modelled year, aligned the way REopt aligns load profiles.

REopt always works on 8760 hours (times steps per hour). For a leap year it
keeps Feb 29 and drops Dec 31, so the weekday of every remaining day is still
correct. This module reproduces that layout so a bill computed here lines up
hour for hour with a REopt run on the same load profile.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Timeline:
    year: int
    steps_per_hour: int
    month: np.ndarray    # 1..12 per step
    day: np.ndarray      # 1..31 per step
    hour: np.ndarray     # 0..23 per step
    weekend: np.ndarray  # True on Saturday and Sunday
    date: list           # datetime.date per day in the profile

    @property
    def n_steps(self) -> int:
        return len(self.month)

    @property
    def hours_per_step(self) -> float:
        return 1.0 / self.steps_per_hour

    def billing_days(self, month: int) -> int:
        """Days the customer is billed for in `month`, from the real calendar.

        This is the calendar month, not the profile: a leap-year December is
        still 31 billed days even though the profile drops Dec 31.
        """
        import calendar as _cal
        return _cal.monthrange(self.year, month)[1]


def is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def timeline(year: int, steps_per_hour: int = 1) -> Timeline:
    n_days = 365  # REopt convention: leap years drop Dec 31
    start = dt.date(year, 1, 1)
    dates = [start + dt.timedelta(days=d) for d in range(n_days)]
    sph = int(steps_per_hour)
    per_day = 24 * sph
    month = np.repeat([d.month for d in dates], per_day)
    day = np.repeat([d.day for d in dates], per_day)
    weekend = np.repeat([d.weekday() >= 5 for d in dates], per_day)
    hour = np.tile(np.repeat(np.arange(24), sph), n_days)
    return Timeline(year, sph, month, day, hour, weekend, dates)
