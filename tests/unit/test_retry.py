import pytest

from alphalens.data.retry import call_with_retries


class Transient(Exception):
    pass


def _flaky(failures: int):
    state = {"calls": 0}

    def fn():
        state["calls"] += 1
        if state["calls"] <= failures:
            raise Transient("try again")
        return "ok"

    return fn, state


def _call(fn, sleeps, max_retries=3):
    return call_with_retries(
        fn,
        retry_on=(Transient,),
        max_retries=max_retries,
        backoff_initial=1.0,
        backoff_multiplier=2.0,
        sleep=sleeps.append,
    )


def test_succeeds_after_transient_failures_with_exponential_backoff():
    fn, state = _flaky(3)
    sleeps: list[float] = []
    assert _call(fn, sleeps) == "ok"
    assert state["calls"] == 4
    assert sleeps == [1.0, 2.0, 4.0]


def test_raises_after_retries_exhausted():
    fn, state = _flaky(10)
    with pytest.raises(Transient):
        _call(fn, [], max_retries=2)
    assert state["calls"] == 3


def test_non_retryable_errors_propagate_immediately():
    sleeps: list[float] = []

    def fn():
        raise KeyError("bug, not a network problem")

    with pytest.raises(KeyError):
        _call(fn, sleeps)
    assert sleeps == []
