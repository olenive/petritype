"""After a launch a step asks a designer's function only of a transition that could launch as
the step began, can launch now and has not had its turn (``rules/firing.md`` 1,
``rules/enabling.md`` 13 and 15). Any other launches nothing more in the step, so that a
function of it which fails does not fail the step. A timed transition that waits is asked
where it is due before one that can launch, since it keeps that one off the offer
(``rules/enabling.md`` 14).

The net is a depot (``depot``). What the check for holds after the last launch asks is in
``tests/test_a_step_checks_for_nets_to_hold_still_before_its_launches_and_after.py``.

Each test names the functions asked, as a net that checks what it keeps would ask them again."""

import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Clock, Filters, FiringCounts, Guards, ManualTime, Net, NetOperations, Place, Priorities, Timing, Timings,
    Transition,
)
from petritype.core.binding_functions import Candidates
from petritype.core.firings import Launching

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]

NINE = datetime.datetime(2026, 12, 30, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
KINDS = ["guard", "filter", "binding function", "priority"]
EACH = pytest.mark.parametrize("kind", KINDS)


class NoAnswer(Exception):
    """What a designer's function raises of any load but the first."""


def failing(kind: Optional[str], asked: list[int], *before: Any) -> dict[str, Any]:
    """What a transition declares that takes a load, after the arcs ``before``, and whose
    function of ``kind`` notes the load it is asked of and fails of any but load 1. Its
    priority is a function in any case, so that the net ranks its transitions at each choice."""
    def judge(load: int) -> bool:
        asked.append(load)
        if load != 1:
            raise NoAnswer(f"load {load}")
        return True

    def picks(load: Candidates[int]) -> dict[str, list[int]]:
        judge(load[0])
        return {"load": [load[0]]}

    def rank(load: int) -> float:
        return 0 * judge(load) if kind == "priority" else 0

    declared: dict[str, Any] = {
        "inputs": [*before, Arcs.take("load", "Loads", filter=Filters.function(judge) if kind == "filter" else None)],
        "priority": Priorities.function(rank),
    }
    if kind == "guard":
        declared["guard"] = Guards.function(judge)
    if kind == "binding function":
        declared["binding_function"] = BindingFunctions.function(picks)
    return declared


def depot(loads: list[int], *before: Any, after: tuple[Any, ...] = (), source: Optional[ManualTime] = None) -> Net:
    """A depot with one van and ``loads``, in which ``Weigh`` takes a load. What is declared
    ``before`` it stands first in the net, and so is chosen first. Its clock begins at 9:00."""
    return NetOperations.build([
        Place("Vans", int, [1]), Place("Loads", int, loads), Place("Cloths", int, [1]), *before,
        Transition("Weigh", lambda load: None, inline=True, inputs=[Arcs.take("load", "Loads")]), *after,
    ], clock=Clock.simulated(NINE, rate=1, source=source or ManualTime(NINE)))


def look(*, reserved: bool) -> Transition:
    """``Look`` reads the van, and waits for its launch where ``reserved``."""
    return Transition("Look", lambda van: None, inline=True, waits_for_launch=reserved, inputs=[Arcs.read("van", "Vans")])


def wash(kind: str, asked: list[int], timing: Optional[Timing] = None) -> Transition:
    """``Wash`` takes the van and a load, and its function of ``kind`` fails."""
    return Transition("Wash", lambda van, load: None, inline=True, timing=timing,
                      **failing(kind, asked, Arcs.take("van", "Vans")))


def ring(asked: list[int], after: datetime.timedelta) -> Transition:
    """``Ring``, timed ``after`` a delay, takes a load, may have two firings in flight, and its
    priority fails of any load but the first."""
    return Transition("Ring", lambda load: None, inline=True, auto_concurrency=2, timing=Timings.after(after),
                      **failing("priority", asked))


def polish() -> Transition:
    """``Polish``, due at 9:02, takes the one cloth."""
    return Transition("Polish", lambda cloth: None, inline=True, timing=Timings.after(2 * MINUTE),
                      inputs=[Arcs.take("cloth", "Cloths")])


async def step(net: Net, **options: Any) -> list[str]:
    """The transitions that a step of ``net`` launches, by name, each firing ended."""
    return [firing.transition for firing in await NetOperations.step(net, wait=True, **options)]


@EACH
async def test_a_transition_that_waits_as_the_step_begins_is_not_asked_after_a_launch(kind: str):
    """``Wash`` waits for the van that ``Look``, reserved, reads, and ``Weigh`` takes load 1.
    The step ends without a failure, and the next one, which asks every transition as it
    begins, meets the function that fails of load 2."""
    asked: list[int] = []
    net = depot([1, 2], look(reserved=True), after=(wash(kind, asked),))
    await NetOperations.fire(net, "Look")
    assert await step(net) == ["Weigh"]
    assert set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)
    assert FiringCounts.of_net(net).launched == 1


async def test_a_transition_that_a_launch_leaves_waiting_is_not_asked_its_priority():
    """``Wash`` can launch as the step begins, and waits for the van once ``Look`` reads it.
    Its search is made again, and its priority is not asked of load 2."""
    asked: list[int] = []
    net = depot([1, 2], look(reserved=False), after=(wash("priority", asked),))
    assert await step(net) == ["Look", "Weigh"]
    assert set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)


async def test_a_timed_transition_that_has_launched_is_not_asked_its_priority_again():
    """``Ring`` is timed, and so launches once in a step: its priority is not asked of the
    second load, and the next step meets it."""
    asked: list[int] = []
    net = depot([1, 2], ring(asked, 0 * MINUTE))
    NetOperations.switch_off(net, "Weigh")
    assert await step(net) == ["Ring"]
    assert set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)


async def test_a_timed_transition_that_has_launched_keeps_none_off_the_offer():
    """``Ring``, due at 9:01, has launched, and ``Polish``, due at 9:02, launches after it in
    the same step: whether ``Ring`` is due again is not asked, nor its priority."""
    source = ManualTime(NINE)
    asked: list[int] = []
    net = depot([1, 2], ring(asked, MINUTE), after=(polish(),), source=source)
    NetOperations.switch_off(net, "Weigh")
    source.move_on(2 * MINUTE)
    assert await step(net) == ["Ring", "Polish"]
    assert set(asked) == {1}


async def test_a_timed_transition_that_launched_earlier_in_the_round_is_no_part_of_a_later_step_of_it():
    """``Ring``, due again at once, launched in an earlier step of the round of a run: the
    next step of the round launches ``Weigh`` and, after it, no ``Ring``."""
    rings = Transition("Ring", lambda load: None, inline=True, auto_concurrency=2, timing=Timings.after(0 * MINUTE),
                       inputs=[Arcs.take("load", "Loads")])
    net = depot([1, 1], rings)
    flights = Launching.maximal_step(net, Launching.thread_limit(net, None), timed_chosen=frozenset({"Ring"}))
    assert [flight.transition.name for flight in flights] == ["Weigh"]
    await NetOperations.wait(net, [flight.handle for flight in flights])


@EACH
async def test_a_transition_that_waits_for_a_thread_is_asked_nothing(kind: str):
    """``Haul`` has the one thread, so that it cannot launch again in the step, whichever of
    its functions fails of the second load."""
    asked: list[int] = []
    net = depot([1, 2], Transition("Haul", lambda load: None, auto_concurrency=2, **failing(kind, asked)))
    NetOperations.switch_off(net, "Weigh")
    assert await step(net, threads=1) == ["Haul"]
    assert set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)


async def test_a_transition_whose_thread_the_system_would_refuse_too_is_not_tried(monkeypatch: pytest.MonkeyPatch):
    """The system refuses ``Haul`` a thread while ``Press`` has one. ``Tow``, which needs one
    too, waits as ``Haul`` does, and ``Weigh``, which needs none, launches."""
    gate = threading.Event()
    refused: list[str] = []

    def cannot_start(self: threading.Thread) -> None:
        refused.append(self.name)
        raise RuntimeError("can't start new thread")

    net = depot(
        [1], Place("Bales", int, [1]), Place("Cars", int, [1]),
        Transition("Press", lambda bale: None if gate.wait(5) else None, inputs=[Arcs.take("bale", "Bales")]),
        Transition("Haul", lambda van: None, inputs=[Arcs.take("van", "Vans")]),
        Transition("Tow", lambda car: None, inputs=[Arcs.take("car", "Cars")]),
    )
    pressing = await NetOperations.fire(net, "Press")
    with monkeypatch.context() as patched:
        patched.setattr(threading.Thread, "start", cannot_start)
        assert await step(net) == ["Weigh"]
    assert len(refused) == 1
    gate.set()
    await NetOperations.wait(net, [pressing])


@pytest.mark.parametrize("chosen", ["Haul", "Weigh"])
async def test_a_transition_that_can_launch_still_is_asked_its_priority(chosen: str):
    """``Haul`` could launch as the step began, can launch still and has a thread: the step
    asks its priority of the load that ``Weigh`` leaves, or that ``Haul`` leaves itself, and
    fails with it."""
    asked: list[int] = []
    haul = Transition("Haul", lambda load: None, inline=True, auto_concurrency=2, **failing("priority", asked))
    net = depot([1, 2], haul) if chosen == "Haul" else depot([1, 2], after=(haul,))
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)
    assert set(asked) == {1, 2}
    counts = FiringCounts.of_net(net)
    assert (counts.launched, FiringCounts.of_transition(net, chosen).launched) == (1, 1)


@pytest.mark.parametrize("by_function", [False, True], ids=["one number", "a function"])
async def test_a_transition_that_waits_as_the_step_begins_is_no_part_of_it(by_function: bool):
    """``Pack`` waits as the step begins: its guard accepts load 9, which ``Look``, reserved,
    reads, and accepts load 5 once no crate is left. ``Open`` takes the last crate, after which
    ``Pack`` can launch. It is no part of that step, whether the net ranks its transitions by
    one number or by a function."""
    def light_or_no_crate(load: int, crates: list[int]) -> bool:
        return load == 9 or not crates

    def packs(load: int, crates: list[int]) -> None:
        pass

    net = NetOperations.build([
        Place("Crates", int, [1]), Place("Loads", int, [5, 9]),
        Transition("Look", lambda load: None, inline=True, waits_for_launch=True,
                   inputs=[Arcs.read("load", "Loads", filter=Filters.function(lambda load: load == 9, name="nine"))]),
        Transition("Open", lambda crate: None, inline=True, inputs=[Arcs.take("crate", "Crates")]),
        Transition("Pack", packs, inline=True, guard=Guards.function(light_or_no_crate),
                   priority=Priorities.function(lambda load: 0, name="none") if by_function else 0,
                   inputs=[Arcs.take("load", "Loads"), Arcs.read("crates", "Crates", list_of="all")]),
    ])
    await NetOperations.fire(net, "Look")
    assert await step(net) == ["Open"]
    assert await step(net) == ["Pack"]


# --- a timed transition that waits, and one due later ---------------------------------------------


async def two_timed(loads: list[int], washes: Transition) -> Net:
    """A depot at 9:02, where ``washes``, ``Wash``, due by then, waits for the van that ``Look``,
    reserved, reads, and ``Polish``, due at 9:02, can launch."""
    source = ManualTime(NINE)
    net = depot(loads, look(reserved=True), after=(washes, polish()), source=source)
    await NetOperations.fire(net, "Look")
    source.move_on(2 * MINUTE)
    return net


@pytest.mark.parametrize("loads, launched", [([1, 1], ["Weigh"]), ([1], ["Weigh", "Polish"])], ids=["a load is left", "none is"])
async def test_a_timed_transition_that_waits_keeps_one_due_later_off_the_offer_after_a_launch(loads: list[int], launched: list[str]):
    """``Wash``, which waits, keeps ``Polish`` off the offer after a launch as before it, for as
    long as it is firable: ``Polish`` launches in the same step once ``Weigh`` has taken the
    last load that ``Wash`` could take."""
    net = await two_timed(loads, wash("guard", [], Timings.after(MINUTE)))
    assert await step(net) == launched


@EACH
async def test_a_timed_transition_that_waits_is_asked_where_one_due_later_can_launch(kind: str):
    """The step needs to know whether ``Wash`` is still firable, since ``Polish`` can launch: a
    function of ``Wash`` that fails of load 2 fails the step."""
    asked: list[int] = []
    net = await two_timed([1, 2], wash(kind, asked, Timings.after(MINUTE)))
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)
    assert set(asked) == {1, 2}
    assert FiringCounts.of_net(net).launched == 1, "Weigh"


@EACH
async def test_a_timed_transition_that_waits_is_not_asked_where_none_due_later_can_launch(kind: str):
    """``Polish`` is switched off, so that nothing in the step rests on whether ``Wash`` is
    still firable."""
    asked: list[int] = []
    net = await two_timed([1, 2], wash(kind, asked, Timings.after(MINUTE)))
    NetOperations.switch_off(net, "Polish")
    assert await step(net) == ["Weigh"]
    assert kind != "priority" or set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)


async def test_a_timed_transition_that_waits_and_came_due_no_earlier_is_not_asked():
    """``Wash`` came due at 9:02 as ``Polish`` did, so it keeps ``Polish`` off no offer: its
    priority is not asked of load 2, and the next step meets it."""
    asked: list[int] = []
    net = await two_timed([1, 2], wash("priority", asked, Timings.after(2 * MINUTE)))
    assert await step(net) == ["Weigh", "Polish"]
    assert set(asked) == {1}
    with pytest.raises(NoAnswer, match="load 2"):
        await step(net)


async def test_a_timed_transition_that_waits_at_a_lower_priority_keeps_none_off_the_offer():
    """``Wash`` waits, and is firable no more once its priority has fallen for the load that
    ``Weigh`` leaves: ``Polish`` launches in the same step."""
    washes = Transition(
        "Wash", lambda van, load: None, inline=True, timing=Timings.after(MINUTE),
        priority=Priorities.function(lambda load: 1 - load, name="light first"),
        inputs=[Arcs.take("van", "Vans"), Arcs.take("load", "Loads")],
    )
    assert await step(await two_timed([1, 2], washes)) == ["Weigh", "Polish"]


@pytest.mark.parametrize("in_the_step", [False, True], ids=["Haul runs as the step begins", "the step launches Haul"])
async def test_a_timed_transition_that_waits_for_a_thread_keeps_one_due_later_off_the_offer_after_a_launch(in_the_step: bool):
    """``Wash``, due at 9:01, needs the one thread, which ``Haul`` has or takes in this very
    step. It keeps ``Polish``, due at 9:02, off the offer after ``Weigh`` has launched too."""
    source = ManualTime(NINE)
    gate = threading.Event()
    haul = Transition("Haul", lambda van: None if gate.wait(5) else None, inputs=[Arcs.take("van", "Vans")])
    washes = Transition("Wash", lambda car: None, timing=Timings.after(MINUTE), inputs=[Arcs.take("car", "Cars")])
    net = depot([1], haul, after=(Place("Cars", int, [1]), washes, polish()), source=source)
    running = [] if in_the_step else [await NetOperations.fire(net, "Haul", threads=1)]
    source.move_on(2 * MINUTE)
    launched = await NetOperations.step(net, threads=1)
    assert [firing.transition for firing in launched] == (["Haul", "Weigh"] if in_the_step else ["Weigh"])
    gate.set()
    await NetOperations.wait(net, running or launched[:1])
