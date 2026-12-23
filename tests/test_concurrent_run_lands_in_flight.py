"""A concurrent run that ends on an error lands every firing in flight before the
error goes on: a guard, a priority or a selector that raises in
the middle of a sweep, the fuse, or a failed firing, whose peers did nothing
wrong. The transition functions in flight finish, each by its own real-time limit at
the latest, their outputs are deposited and their events recorded, and then the
error is raised. A cancellation from outside still cancels the transition functions
in flight (``tests/test_runtime_cancellation.py``)."""

from unittest.mock import ANY
import asyncio
import time

import pytest

from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken
from petritype.core.filters import Guards
from petritype.core.priorities import Priorities, Selectors
from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    Net,
    NetOperations,
    NetParams,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runtime import ExecutionMode, RunContext, Runner, TooManyFiringsError


async def slow(a: int) -> str:
    await asyncio.sleep(0.05)
    return f"slow {a}"


def slow_on_a_thread(a: int) -> str:
    time.sleep(0.05)
    return f"slow {a}"


async def fails_slowly(a: int) -> str:
    await asyncio.sleep(0.05)
    raise RuntimeError("the slow transition function fails")


def other(b: int) -> str:
    return f"other {b}"


def raises_the_second_time(what: str):
    """A function of ``Other``'s token and a parameter that answers once, passing or 0, and raises
    when asked again, which a sweep does once it has launched ``Slow``."""
    asked = []

    def question(b: int, again: bool):
        asked.append(b)
        if len(asked) > 1:
            raise RuntimeError(f"the {what} raises")
        return True if what == "guard" else 0.0

    return question


def selector_that_raises_the_second_time(names: list[str]) -> str:
    """Answers ``Slow`` while it is offered, and raises once it is not: when asked
    again after ``Slow``'s launch."""
    if "Slow" not in names:
        raise RuntimeError("the selector raises")
    return "Slow"


def two_lanes(what: str, slow_function=slow, **settings) -> Net:
    """``Slow`` takes from ``A`` and ``Other`` from ``B``, each into ``Done``; ``Slow``
    is declared first, so it launches first, and then ``what`` raises, asked again in
    the same sweep. A guard and a priority read the parameter ``again``, which an observer
    sets as ``Slow`` launches: the sweep binds ``Other`` again, asking them again."""
    other_settings: dict = {}
    net_settings: dict = {}
    if what == "guard":
        other_settings = {"guard": Guards.function(raises_the_second_time(what), name="guard")}
    if what == "priority":
        other_settings = {"priority": Priorities.function(raises_the_second_time(what), name="priority")}
    if what == "selector":
        net_settings = {"transition_selector": Selectors.function(selector_that_raises_the_second_time)}
    net = NetOperations.build([
        Place("A", int, [1]), Place("B", int, [2]), Place("Done", str),
        Transition(
            "Slow", slow_function,
            inputs=[Arcs.take("a", "A")],
            outputs=[Arcs.output("done", "Done")],
        ),
        Transition(
            "Other", other, **other_settings,
            inputs=[Arcs.take("b", "B")],
            outputs=[Arcs.output("done", "Done")],
        ),
    ], exposed=True, record_events=True, params={"again": False}, **net_settings, **settings)
    if what in ("guard", "priority"):
        NetOperations.observe(net, lambda event, _path, _net: (
            NetParams.set(net, "again", True) if isinstance(event, Launched) and event.transition == "Slow" else None
        ))
    return net


async def run(ctx: RunContext, indefinitely: bool, to_completion: bool = False) -> None:
    if indefinitely:
        ctx.stop = asyncio.Event()
        await Runner.run_indefinitely(ctx)
    elif to_completion:
        await Runner.run_to_completion(ctx)
    else:
        await Runner.run(ctx)


async def boom(b: int) -> str:
    raise RuntimeError("Boom fails")


async def quick(a: int) -> str:
    return f"quick {a}"


def a_failure_beside(*peers, **settings) -> Net:
    """``Boom``, declared and so launched first, takes the 2 of ``B`` and fails at once;
    each peer, a ``(name, function)`` pair, takes the 1 of ``In <name>`` into
    ``Done``."""
    parts: list = [
        Place("B", int, [2]), Place("Done", str),
        Transition("Boom", boom, inputs=[Arcs.take("b", "B")], outputs=[Arcs.output("done", "Done")]),
    ]
    for name, function in peers:
        parts += [
            Place(f"In {name}", int, [1]),
            Transition(
                name, function,
                inputs=[Arcs.take("a", f"In {name}")],
                outputs=[Arcs.output("done", "Done")],
            ),
        ]
    return NetOperations.build(parts, record_events=True, **settings)


def firings(net: Net) -> list[tuple[str, int, str]]:
    """Each moment of each firing the net recorded, in order: the event's kind, the
    firing's id and its transition."""
    return [
        (type(event).__name__, event.firing, event.transition)
        for event in net.drain_events() if isinstance(event, (Launched, Landed, Failed))
    ]


@pytest.mark.parametrize("what", ["guard", "priority", "selector"])
@pytest.mark.parametrize("function", [slow, slow_on_a_thread], ids=["async", "thread"])
@pytest.mark.parametrize("indefinitely", [False, True], ids=["run", "run_indefinitely"])
def test_a_question_that_raises_mid_sweep_lands_the_firing_in_flight_first(what, function, indefinitely):
    async def go():
        net = two_lanes(what, function)
        with pytest.raises(RuntimeError, match=f"the {what} raises"):
            await run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), indefinitely)
        assert net.place("Done").tokens == ["slow 1"], "Slow landed"
        assert net.place("A").tokens == [] and net.place("B").tokens == [2]
        assert firings(net) == [("Launched", 1, "Slow"), ("Landed", 1, "Slow")]
        assert net.in_flight == set()
        assert FiringCounts.by_transition(net) == {"Slow": Counts(reserved=1, launched=1, landed=1), "Other": Counts()}
    asyncio.run(go())


class Fragile:
    """A token that cannot be copied."""

    def __deepcopy__(self, memo):
        raise RuntimeError("the copy raises")


def other_handed(b: Fragile) -> str:
    return "other"


@pytest.mark.parametrize("function", [slow, slow_on_a_thread], ids=["async", "thread"])
@pytest.mark.parametrize("indefinitely", [False, True], ids=["run", "run_indefinitely"])
def test_a_copy_that_raises_mid_sweep_lands_the_firing_in_flight_first_as_a_guard_does(function, indefinitely):
    """``Other``'s launch, after ``Slow``'s, cannot copy its token: an error before
    launch, which fails no firing, so the run ends on it as on a guard that raises."""
    async def go():
        net = NetOperations.build([
            Place("A", int, [1]), Place("B", Fragile, [Fragile()]), Place("Done", str),
            Transition(
                "Slow", function,
                inputs=[Arcs.take("a", "A")], outputs=[Arcs.output("done", "Done")],
            ),
            Transition("Other", other_handed, inputs=[Arcs.take("b", "B")], outputs=[Arcs.output("done", "Done")]),
        ], record_events=True)
        fragile = net.place("B").tokens[0]
        with pytest.raises(RuntimeError, match="the copy raises") as raised:
            await run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), indefinitely)
        assert type(raised.value) is RuntimeError, "no firing failed"
        assert "Transition 'Other' did not launch" in raised.value.__notes__[0]
        assert net.place("Done").tokens == ["slow 1"], "Slow landed"
        assert net.place("A").tokens == [] and net.place("B").tokens == [fragile]
        assert firings(net) == [("Launched", 1, "Slow"), ("Landed", 1, "Slow")]
        assert net.in_flight == set()
        assert FiringCounts.by_transition(net) == {"Slow": Counts(reserved=1, launched=1, landed=1), "Other": Counts()}
    asyncio.run(go())


def test_the_fuse_lands_the_firing_in_flight_first():
    async def go():
        net = two_lanes("nothing")
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, error_after_n_firings=1)
        with pytest.raises(TooManyFiringsError) as blown:
            await Runner.run(ctx)
        assert net.place("Done").tokens == ["slow 1"] and net.place("B").tokens == [2]
        assert blown.value.summary.transition_counts == {"Slow": Counts(reserved=1, launched=1, landed=1)}
        assert FiringCounts.by_transition(net) == {"Slow": Counts(reserved=1, launched=1, landed=1), "Other": Counts()}
    asyncio.run(go())


def test_a_firing_that_fails_as_it_lands_is_told_in_a_note_on_the_error():
    async def go():
        net = two_lanes("guard", fails_slowly)
        with pytest.raises(RuntimeError, match="the guard raises") as raised:
            await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        [note] = raised.value.__notes__
        assert "'Slow'" in note and "failed as it landed" in note
        assert net.place("Done").tokens == [] and net.in_flight == set()
    asyncio.run(go())


@pytest.mark.parametrize("function", [slow, slow_on_a_thread], ids=["async", "thread"])
def test_a_transition_function_still_running_at_its_limit_fails_timed_out_and_is_named(function):
    """No separate wait: ``Slow`` runs out of the net's real-time limit for its
    transitions, and fails as timed out, named in a note, its token back."""
    async def go():
        net = two_lanes("guard", function, real_time_limit=0.02)
        with pytest.raises(RuntimeError, match="the guard raises") as raised:
            await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        [note] = raised.value.__notes__
        assert "Slow" in note and "failed as it landed" in note
        assert net.place("Done").tokens == [] and net.place("A").tokens == [1] and net.in_flight == set()
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.transition, failed.kind) == ("Slow", "timed_out")
        assert "real_time_limit of 0.02 s" in failed.error
    asyncio.run(go())


ENTRY_POINTS = {
    "run": {"indefinitely": False},
    "run_to_completion": {"indefinitely": False, "to_completion": True},
    "run_indefinitely": {"indefinitely": True},
}


@pytest.mark.parametrize("how", ENTRY_POINTS)
@pytest.mark.parametrize("function", [slow, slow_on_a_thread], ids=["async", "thread"])
def test_a_failed_firing_lets_its_peer_land_first(how, function):
    """``Slow`` lands, and ``Boom``'s own token is back in its place."""
    async def go():
        net = a_failure_beside(("Slow", function))
        with pytest.raises(TransitionFailedError) as raised:
            await run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), **ENTRY_POINTS[how])
        assert raised.value.transition_name == "Boom" and not getattr(raised.value, "__notes__", [])
        assert raised.value.consumed == {"b": 2}
        assert net.place("Done").tokens == ["slow 1"], "Slow landed"
        assert net.place("B").tokens == [2] and net.place("In Slow").tokens == []
        assert firings(net) == [("Launched", 1, "Boom"), ("Launched", 2, "Slow"), ("Failed", 1, "Boom"), ("Landed", 2, "Slow")]
        assert net.in_flight == set()
        assert FiringCounts.by_transition(net) == {
            "Boom": Counts(reserved=1, launched=1, failed=1), "Slow": Counts(reserved=1, launched=1, landed=1),
        }
    asyncio.run(go())


@pytest.mark.parametrize("indefinitely", [False, True], ids=["run", "run_indefinitely"])
def test_a_peer_that_finished_beside_the_failing_transition_function_lands(indefinitely):
    """``Quick`` finishes in the same batch as ``Boom``, which was launched before it
    and fails."""
    async def go():
        net = a_failure_beside(("Quick", quick))
        with pytest.raises(TransitionFailedError, match="'Boom'"):
            await run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), indefinitely)
        assert net.place("Done").tokens == ["quick 1"]
        assert firings(net) == [
            ("Launched", 1, "Boom"), ("Launched", 2, "Quick"), ("Failed", 1, "Boom"), ("Landed", 2, "Quick"),
        ]
    asyncio.run(go())


def test_a_peer_that_fails_as_it_lands_is_told_in_a_note_on_the_first_failure():
    """The run raises the failure it met first, ``Boom``'s, and tells ``Slow``'s, met
    as ``Slow`` landed, in a note; both have their tokens back."""
    async def go():
        net = a_failure_beside(("Slow", fails_slowly))
        [two], [one] = net.place("B").token_ids, net.place("In Slow").token_ids
        with pytest.raises(TransitionFailedError) as raised:
            await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        assert raised.value.transition_name == "Boom"
        [note] = raised.value.__notes__
        assert "'Slow'" in note and "failed as it landed" in note
        assert net.place("B").tokens == [2]
        assert net.place("In Slow").tokens == [1]
        assert net.place("Done").tokens == [] and net.in_flight == set()
        assert net.drain_events() == [
            Launched(1, "Boom", ANY, (LaunchedToken("b", "B", two, "take"),)),
            Launched(2, "Slow", ANY, (LaunchedToken("a", "In Slow", one, "take"),)),
            Failed(1, "Boom", "transition_function", "RuntimeError: Boom fails", (ArcToken("b", "B", two),)),
            Failed(2, "Slow", "transition_function", "RuntimeError: the slow transition function fails", (ArcToken("a", "In Slow", one),)),
        ]
    asyncio.run(go())


def test_a_cancellation_while_a_failure_waits_for_its_peer_cancels_the_peer():
    """A cancellation from outside cancels every transition function in flight,
    as before, also while a failed firing's peers are landing."""
    async def go():
        started = asyncio.Event()
        cancelled = []

        async def long(a: int) -> str:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(a)
                raise
            return f"long {a}"

        net = a_failure_beside(("Long", long))
        running = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.wait_for(started.wait(), timeout=1.0)
        await asyncio.sleep(0.02)  # Boom has failed, and the run waits for Long to land
        assert firings(net) == [("Launched", 1, "Boom"), ("Launched", 2, "Long"), ("Failed", 1, "Boom")]
        assert not running.done()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert cancelled == [1]
        assert net.place("Done").tokens == [] and net.in_flight == set()
    asyncio.run(go())
