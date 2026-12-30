"""Firing one transition at a time and landing it, on ``NetOperations.fire``, for the
tests that do that.

``fire(net, wait=True)`` hands back the firing with its outcome, a failure among them;
these helpers raise a failure's ``TransitionFailedError``, so a test that expects a
landing fails when a firing fails, and one that expects a failure catches it.
``HeldStarts`` holds the threads transition functions run on back from calling
them, and ``as_the_program`` makes a change in the middle of a call."""

import asyncio
import contextvars
import threading
import time
from typing import Any, Callable, Optional, Union

import pytest

from petritype import CommandRefused, Firing, InnerFiring, NestedNets, Net, NetOperations, RunContext, Runner, ThreadLimits


class HeldStarts:
    """A gate on the threads transition functions run on: each thread handed a
    transition function waits at the gate until the test opens it before it goes
    on to the function, so that the function's firing can end before its thread
    calls it. ``reached`` counts the threads that have come to the gate,
    ``gone_on`` those that have gone on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.open = threading.Event()
        self.reached = threading.Semaphore(0)
        self.gone_on = threading.Semaphore(0)
        hand = ThreadLimits.hand

        def held(thread, run) -> None:
            def after_the_gate() -> None:
                try:
                    self.reached.release()
                    assert self.open.wait(5), "the test never opened the gate"
                    run()
                finally:
                    self.gone_on.release()

            hand(thread, after_the_gate)

        monkeypatch.setattr(ThreadLimits, "hand", staticmethod(held))

    async def at_the_gate(self, count: int = 1) -> None:
        """Wait until ``count`` more threads have come to the gate."""
        for _ in range(count):
            assert await asyncio.to_thread(self.reached.acquire, True, 5), "no thread came to the gate"

    async def let_through(self, count: int) -> None:
        """Open the gate, and wait until ``count`` held threads have gone on."""
        self.open.set()
        for _ in range(count):
            assert await asyncio.to_thread(self.gone_on.acquire, True, 5), "a held thread never went on"


def as_the_program(change: Callable[[], Any]) -> None:
    """Make ``change`` from inside an inline transition function, which runs as its call
    works, as code that tells no firing: the library takes it for the program's, as it
    does a thread's that a transition function starts itself
    (``EncapsulatedNets.ensure_may_read``)."""
    contextvars.Context().run(change)


def after_its_turn(net: Net) -> Net:
    """``net``, as after a firing of its own that took its turn: its round goes on with the first
    net inside it (``rules/nets-inside-nets.md`` 23)."""
    NestedNets.took_own_turn(net)
    return net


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


def set_from_a_thread(event: asyncio.Event) -> Callable[[], None]:
    """What a transition function on a thread calls to set ``event``, an event of the
    running loop: an ``asyncio.Event`` is its loop's alone, and set from another thread
    it can miss a wait that is just beginning, or fail as one ends."""
    loop = asyncio.get_running_loop()

    def set_it() -> None:
        loop.call_soon_threadsafe(event.set)

    return set_it


async def until(condition: Callable[[], bool], within: float = 5.0) -> None:
    """Until ``condition`` holds; ``AssertionError`` if it has not within ``within``
    seconds. For what waits on a transition function on a thread: it returns once the
    system gives its thread a turn, which no number of turns of the event loop makes
    sure of."""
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


def refusals_told(net: Net) -> list[Exception]:
    """The refusals ``net`` told since its record was last read, of commands taken from an
    inbox (``CommandRefused``): it told nothing else, so nothing in it changed."""
    told = net.drain_events()
    assert all(isinstance(event, CommandRefused) for event in told), told
    return [event.refusal for event in told if isinstance(event, CommandRefused)]
