"""A synchronous body runs on a thread of its own unless its transition declares it
``inline``: in every way of running, so the engine can keep its real-time limit and the
event loop stays free. An inline body runs on the engine's own thread. An async body
runs on the event loop and cannot be declared inline: the build refuses it. A run
starts a thread for each body, within its capacity
(``test_a_run_has_a_capacity_in_threads.py``), and so does a
firing the program fires one at a time. Where no thread can be had, the launch is refused:
``test_a_launch_with_no_thread_is_refused.py``."""

import asyncio
import threading

import pytest

from petritype import (
    Arcs,
    Counts,
    ExecutionMode,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    Transition,
)
from firing_helpers import fire_and_land, fire_one


def one_step(body, *, inline: bool = False, tokens=(1,)) -> Net:
    """``In -(Work)-> Out`` with ``tokens`` in ``In``."""
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", body, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=inline),
    ], exposed=True)


def recording(threads: list):
    def body(x: int) -> int:
        threads.append(threading.current_thread())
        return x + 1
    return body


WAYS = {
    "execute_net": lambda net: fire_and_land(net, times=None),
    "sequential": lambda net: Runner.run(RunContext(net=net)),
    "concurrent": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


@pytest.mark.parametrize("way", WAYS)
def test_a_synchronous_body_runs_on_a_thread_of_its_own_by_default(way):
    threads: list = []
    net = one_step(recording(threads), tokens=(1, 2))

    async def go():
        loop_thread = threading.current_thread()
        await WAYS[way](net)
        return loop_thread

    loop_thread = asyncio.run(go())
    assert len(threads) == 2 and all(thread is not loop_thread for thread in threads)
    assert all(thread.daemon for thread in threads), "a daemon thread, so an abandoned body never holds the exit"
    assert net.place("Out").tokens == [2, 3]


@pytest.mark.parametrize("way", WAYS)
def test_an_inline_body_runs_on_the_engines_own_thread(way):
    threads: list = []
    net = one_step(recording(threads), inline=True, tokens=(1, 2))

    async def go():
        await WAYS[way](net)
        return threading.current_thread()

    loop_thread = asyncio.run(go())
    assert threads == [loop_thread, loop_thread]
    assert net.place("Out").tokens == [2, 3]


def test_two_bodies_in_flight_in_a_concurrent_run_run_at_once():
    """Each waits for the other at a barrier: only bodies on threads of their own can
    both arrive. Inline, the first would hold the loop and the barrier would break."""
    barrier = threading.Barrier(2, timeout=2.0)

    def meet(x: int) -> int:
        barrier.wait()
        return x

    net = NetOperations.build([
        Place("In", int, [1, 2]),
        Place("Out", int),
        Transition("First", meet, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Second", meet, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    summary = asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=2)))
    assert summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert sorted(net.place("Out").tokens) == [1, 2]


def test_an_async_body_runs_on_the_event_loop():
    threads: list = []

    async def body(x: int) -> int:
        threads.append(threading.current_thread())
        return x

    net = one_step(body)

    async def go():
        await Runner.run(RunContext(net=net))
        return threading.current_thread()

    assert threads == [asyncio.run(go())]


def test_an_async_body_declared_inline_is_refused_when_the_net_is_built():
    async def body(x: int) -> int:
        return x

    with pytest.raises(ValueError, match="'Work' declares its transition function inline, but the function is async"):
        one_step(body, inline=True)


def test_inline_is_given_by_keyword_alone_and_is_false_unless_declared():
    transition = Transition("Work", recording([]), inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")])
    assert transition.inline is False
    with pytest.raises(TypeError, match="at most 6 positional"):
        Transition("Work", recording([]), None, None, None, None, True)  # type: ignore[misc]


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_run_starts_a_daemon_thread_for_each_body(mode):
    threads: list = []
    net = one_step(recording(threads), tokens=(1, 2))
    asyncio.run(Runner.run(RunContext(net=net, mode=mode, threads=1)))
    assert len(threads) == 2 and threads[0] is not threads[1]
    assert all(thread.daemon and thread.name == "petritype call of 'Work'" for thread in threads)


@pytest.mark.parametrize("way", ["a firing", "a run of the library"])
def test_a_firing_fired_one_at_a_time_runs_its_body_on_a_daemon_thread_the_library_starts(way):
    threads: list = []
    net = one_step(recording(threads), tokens=(1, 2))
    for _ in range(2):
        if way == "a firing":
            asyncio.run(fire_one(net))
        else:
            asyncio.run(fire_and_land(net, times=1))
    assert len(threads) == 2 and threads[0] is not threads[1] and threading.main_thread() not in threads
    assert all(thread.daemon and thread.name == "petritype call of 'Work'" for thread in threads)
