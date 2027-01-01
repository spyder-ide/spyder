# -----------------------------------------------------------------------------
# Copyright (c) 2024- Spyder Project Contributors
#
# Released under the terms of the MIT License
# (see LICENSE.txt in the project root directory for details)
# -----------------------------------------------------------------------------

"""Tests for spyder.api.asyncdispatcher."""

import asyncio
import typing

import pytest

from spyder.api.asyncdispatcher import AsyncDebounce


class _VirtualClockLoop(asyncio.SelectorEventLoop):
    """
    Event loop whose clock jumps to the next timer instead of waiting.

    Timers fire in the same order as on a real loop. A test reads exact times
    from ``loop.time()``, which starts at 0, and takes no real time.
    """

    def __init__(self):
        super().__init__()
        self._now = 0.0
        # The resolution of the Windows clock fires timers up to 16 ms early.
        self._clock_resolution = 1e-9
        select = self._selector.select

        def select_and_advance(timeout=None):
            events = select(0 if timeout else timeout)
            if timeout and not events:
                self._now += timeout
            return events

        self._selector.select = select_and_advance

    def time(self):
        return self._now


def _run_on_virtual_clock(main):
    with asyncio.Runner(loop_factory=_VirtualClockLoop) as runner:
        return runner.run(main)


class _Timeline(typing.NamedTuple):
    """What happened to the calls made by ``_call_debounced``."""

    starts: list
    """``(seconds, value)`` of each time the function started."""

    cancelled: list
    """Values of the executions that were cancelled."""

    results: list
    """Result of each call, in the order of the calls."""


def _call_debounced(calls, *, duration=0.0, **options):
    """
    Call a function debounced with ``time=1.0`` on a virtual clock.

    ``calls`` holds a ``(seconds, value)`` pair per call. The function takes
    ``duration`` seconds and returns its value. ``options`` are the other
    arguments of ``AsyncDebounce``.
    """
    starts = []
    cancelled = []

    async def scenario():
        loop = asyncio.get_running_loop()

        @AsyncDebounce(time=1.0, **options)
        async def fetch(value):
            starts.append((loop.time(), value))
            try:
                await asyncio.sleep(duration)
            except asyncio.CancelledError:
                cancelled.append(value)
                raise
            return value

        async def call_at(seconds, value):
            await asyncio.sleep(seconds)
            return await fetch(value)

        return await asyncio.gather(*(call_at(*call) for call in calls))

    results = _run_on_virtual_clock(scenario())
    return _Timeline(starts, cancelled, results)


@pytest.mark.parametrize("leading", [False, True])
@pytest.mark.parametrize(
    "mode",
    [{}, {"replace": True}, {"enqueue": True}],
    ids=["share", "replace", "enqueue"],
)
def test_debounce_starts_are_at_least_time_apart(leading, mode):
    calls = [(0.375 * i, i) for i in range(8)]
    timeline = _call_debounced(calls, duration=0.5, leading=leading, **mode)

    times = [seconds for seconds, __ in timeline.starts]
    assert len(times) > 1
    assert all(
        later - earlier >= 1.0 for earlier, later in zip(times, times[1:])
    )


@pytest.mark.parametrize(
    ("duration", "calls", "starts", "cancelled", "results"),
    [
        (
            0.5,
            [(0.0, "a"), (1.25, "b"), (1.5, "c")],
            [(1.0, "a"), (2.25, "c")],
            ["a"],
            ["c", "c", "c"],
        ),
        (
            0.0,
            [(0.0, "a"), (1.25, "b"), (1.5, "c")],
            [(1.0, "a"), (2.25, "c")],
            [],
            ["a", "c", "c"],
        ),
        (
            1.5,
            [(0.0, "a"), (2.25, "b"), (2.5, "c")],
            [(1.0, "a"), (3.25, "c")],
            ["a"],
            ["c", "c", "c"],
        ),
    ],
    ids=["executing", "finished", "executing past the window"],
)
def test_debounce_trailing_replace_after_the_start_opens_a_new_window(
    duration, calls, starts, cancelled, results
):
    """The function runs ``time`` after the first call made after the start."""
    timeline = _call_debounced(calls, duration=duration, replace=True)

    assert timeline.starts == starts
    assert timeline.cancelled == cancelled
    assert timeline.results == results


@pytest.mark.parametrize(
    ("duration", "calls", "starts", "cancelled", "results"),
    [
        (
            0.5,
            [(0.0, "a"), (0.25, "b"), (0.75, "c")],
            [(0.0, "a"), (1.0, "c")],
            ["a"],
            ["c", "c", "c"],
        ),
        (
            0.0,
            [(0.0, "a"), (0.25, "b"), (0.75, "c")],
            [(0.0, "a"), (1.0, "c")],
            [],
            ["a", "c", "c"],
        ),
        (
            1.5,
            [(0.0, "a"), (1.25, "b")],
            [(0.0, "a"), (1.25, "b")],
            ["a"],
            ["b", "b"],
        ),
    ],
    ids=["executing", "finished", "executing past the window"],
)
def test_debounce_leading_replace_after_the_start_runs_at_the_window_end(
    duration, calls, starts, cancelled, results
):
    timeline = _call_debounced(
        calls, duration=duration, leading=True, replace=True
    )

    assert timeline.starts == starts
    assert timeline.cancelled == cancelled
    assert timeline.results == results


def test_debounce_replace_discards_a_result_that_is_not_delivered_yet():
    async def scenario():
        gate = asyncio.get_running_loop().create_future()

        @AsyncDebounce(time=1.0, replace=True)
        async def fetch(value):
            if value == "a":
                await gate
            return value

        first = asyncio.ensure_future(fetch("a"))
        await asyncio.sleep(1.5)

        # The execution of "a" ends before the call with "b" is processed,
        # and its waiting call is answered after it.
        gate.set_result(None)
        second = asyncio.ensure_future(fetch("b"))
        return await asyncio.gather(first, second)

    assert _run_on_virtual_clock(scenario()) == ["b", "b"]
