"""Overall progress of one job, across all its steps, and the time left.

A packaged upload is several rsync runs and TAR builds. Each step has a
weight (its bytes); the bar shows the whole job, not just the current step.
"""

from __future__ import annotations

import time
from typing import Callable


class JobProgress:
    # Too early, the estimate swings wildly; better to say nothing.
    ETA_AFTER_SECONDS = 20
    ETA_AFTER_FRACTION = 0.01

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self.total = 0.0
        self.title = ""
        self._done = 0.0  # Weight of the finished steps.
        self._step = 0.0  # Weight of the current step.
        self._fraction = 0.0  # How far the current step is.

    def set_total(self, total: float) -> None:
        self.total = max(0.0, float(total))

    def begin(self, title: str, weight: float) -> None:
        """Start the next step; the one before counts as finished."""
        self._done += self._step
        self._step = max(0.0, float(weight))
        self._fraction = 0.0
        self.title = title

    def update(self, fraction: float) -> None:
        # Never backwards within a step: rsync's own percent can dip while it
        # finds more files.
        self._fraction = max(self._fraction, min(1.0, max(0.0, fraction)))

    @property
    def overall(self) -> float:
        if self.total <= 0:
            return self._fraction  # One step, no plan: the step is the job.
        return min(1.0, (self._done + self._step * self._fraction) / self.total)

    def seconds_left(self) -> int | None:
        elapsed = self._clock() - self._started
        done = self.overall
        if elapsed < self.ETA_AFTER_SECONDS or done < self.ETA_AFTER_FRACTION or done >= 1:
            return None
        return int(elapsed * (1 - done) / done)


def describe_time_left(seconds: int | None) -> str:
    if seconds is None:
        return ""
    if seconds < 60:
        return "less than a minute left"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min left"
    hours, minutes = divmod(minutes, 60)
    if hours >= 48:
        return f"about {round(hours / 24)} days left"
    return f"about {hours} h {minutes:02d} min left"
