"""Firing one transition at a time and landing it, on ``NetOperations.fire``, for the
tests that do that.

``fire(net, wait=True)`` hands back the firing with its outcome, a failure among them;
these helpers raise a failure's ``TransitionFailedError``, so a test that expects a
landing fails when a firing fails, and one that expects a failure catches it."""

import asyncio
import time
from typing import Callable, Optional, Union

from petritype import Firing, InnerFiring, Net, NetOperations, RunContext, Runner


async def fire_and_land(net: Net, times: Optional[int] = 1) -> int:
    """Fire the net's choice and land it, one firing at a time, until ``times``
    firings have been made, or, ``None``, until nothing fires; how many fired. A
    firing that fails raises its ``TransitionFailedError``."""
    fired = 0
    while times is None or fired < times:
        firing = await NetOperations.fire(net, wait=True)
        if firing is None:
            return fired
        fired += 1
        landed(firing)
    return fired


def landed(firing: Firing) -> Firing:
    """``firing``, once it has landed; its ``TransitionFailedError`` raised when it failed."""
    outcome = firing.outcome
    assert outcome is not None, f"{firing!r} has not ended"
    if not outcome.landed:
        assert outcome.error is not None
        raise outcome.error
    return firing


async def fire_one(net: Net) -> Optional[Union[str, InnerFiring]]:
    """One firing, the net's choice, landed: the transition's name for one of the
    net's own, an ``InnerFiring`` for one inside a net within it, or ``None`` when
    nothing fired. A firing that fails raises its ``TransitionFailedError``."""
    firing = await NetOperations.fire(net, wait=True)
    if firing is None:
        return None
    landed(firing)
    return InnerFiring(firing.path, firing.transition) if firing.path else firing.transition


async def run_one(ctx: RunContext) -> int:
    """A run limited to one launch: the input taken, then, unless a launch it gave was
    the one, the fuse checked and one firing, the net's choice, launched and landed;
    how many launched, 0 or 1 when the input launches nothing. A firing that fails
    raises its ``TransitionFailedError``, as a run does."""
    return (await Runner.run(ctx, stop_after_n_firings=1)).counts.launched


async def until(condition: Callable[[], bool], within: float = 5.0) -> None:
    """Until ``condition`` holds; ``AssertionError`` if it has not within ``within``
    seconds. For what waits on a body on a thread: it returns once the system gives its
    thread a turn, which no number of turns of the event loop makes sure of."""
    deadline = time.monotonic() + within
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the condition never held")
        await asyncio.sleep(0.001)


async def land_in_flight(net: Net) -> list[Firing]:
    """Land every firing of ``net`` in flight, as a program that launched them with a
    ``Fire`` command, and so holds no handle, does: ``catch_up`` until none is in flight.
    The firings it ended, in that order."""
    ended: list[Firing] = []
    while True:
        ended += await NetOperations.catch_up(net)
        if not NetOperations.firings_in_flight(net):
            return ended
        await asyncio.sleep(0.001)
