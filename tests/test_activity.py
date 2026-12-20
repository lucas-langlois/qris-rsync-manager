from __future__ import annotations

from app.core.activity import JobProgress, describe_time_left


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_overall_progress_weights_each_step() -> None:
    job = JobProgress(_Clock())
    job.set_total(400)
    job.begin("loose", 100)
    job.update(0.5)
    assert job.overall == 50 / 400
    job.begin("build", 150)  # The loose step counts as done.
    job.update(1.0)
    assert job.overall == 250 / 400
    job.begin("upload", 150)
    job.update(0.2)
    assert job.overall == 280 / 400


def test_a_step_never_goes_backwards_and_a_job_without_a_plan_follows_its_step() -> None:
    job = JobProgress(_Clock())
    job.update(0.6)
    job.update(0.4)  # rsync's percent dips when it finds more files.
    assert job.overall == 0.6


def test_time_left_waits_for_a_reliable_estimate() -> None:
    clock = _Clock()
    job = JobProgress(clock)
    job.update(0.5)
    clock.now += 10
    assert job.seconds_left() is None  # Too early.
    clock.now += 10
    assert job.seconds_left() == 20
    job.update(1.0)
    assert job.seconds_left() is None


def test_time_left_in_words() -> None:
    assert describe_time_left(None) == ""
    assert describe_time_left(30) == "less than a minute left"
    assert describe_time_left(5 * 60) == "about 5 min left"
    assert describe_time_left(70 * 60) == "about 1 h 10 min left"
    assert describe_time_left(3 * 24 * 3600) == "about 3 days left"
