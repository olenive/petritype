"""A run given an instant to run until ends there saying what it waits for, as one
answer on a clock that stands still and on one that moves (rules/time.md 20, 21;
rules/firing.md 4). On a clock that stands still it goes round by round until a round
changes nothing; on one that moves, its round at the instant is its last, and it then
asks whether a round more would launch something: counting priority and the order
things came due, a hold the next step of the net around ends (rules/nets-inside-nets.md
21), a try due now in the nets it fires in and in those of passive places, and a timed
transition due. It names what came due by its instant and did not launch, the instant at
or before the clock's reading; with nothing left due it ends as a limit ends it where a
round more would launch something, and else says what it waits for; and an error a guard, a priority or a
timing raises there is raised by the run.

Each run starts at nine and goes until nine: on a clock that moves its source stands
still, so its first round is its last. No test sleeps or polls: a transition function
that must still run as the run's round ends waits on a gate, opened once the run waits
on the clock's source for it."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, ClockWaiting, ExecutionMode, Filters, Guards, LaunchWaiting, Net, NetOperations,
    Place, Priorities, RunContext, Runner, SubnetPlace, Timings, Transition,
)
from petritype.core.net_components import NestedNets
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, NINE, Declined, Listened, clock_of, declined_once, placed, tokens,
)

WHERE = ["its own net", "a subnet", "a passive place"]
CLOCKS = [False, True]
CLOCK_IDS = ["stands still", "moves"]
STEPPING = ["inner_first", "take_turns", "outer_first"]
NOW = datetime.timedelta(0)


def check(order: int) -> None:
    return None


def charge(order: int) -> int:
    return order


def note(note: int) -> int:
    return note


def ring(bell: int) -> int:
    return bell


def look(box: Net) -> None:
    return None


def ship(box: Net, order: int) -> int:
    return order


def checked(*more: Any) -> list[Any]:
    """``Orders``, holding one order, and ``Check``, of priority 2, which waits for its
    launch and reads it; once reserved, nothing that takes the order can launch until
    ``Check`` is launched from outside."""
    return [
        Place("Orders", int, [7]),
        Transition("Check", check, inputs=[Arcs.read("order", "Orders")], inline=True, waits_for_launch=True,
                   priority=2),
        *more,
    ]


def charged() -> list[Any]:
    """``Charge``, of priority 1, which takes the order into ``Paid``."""
    return [
        Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True, priority=1),
    ]


def ringing(**more: Any) -> list[Any]:
    """``Ring``, due at once, which takes a bell into ``Rung``: due at nine."""
    return [
        Place("Bells", int, [1]), Place("Rung", int),
        Transition("Ring", ring, inputs=[Arcs.take("bell", "Bells")], outputs=[Arcs.output("rung", "Rung")],
                   inline=True, timing=Timings.after(NOW), **more),
    ]


async def at_nine(outer: Net, mode: ExecutionMode, gate: Optional[threading.Event] = None,
                  source: Optional[Listened] = None) -> Any:
    """A run of ``outer`` until nine, where its clock reads nine. With ``gate``, the
    transition function that waits on it is let go once the run waits for it, on its
    real-time limit at the latest, which it listens for on ``source``."""
    run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=NINE))
    if gate is not None:
        assert source is not None
        try:
            await source.until_heard()
            assert not run.done(), "the run waits for the transition function"
        finally:
            gate.set()
    return await asyncio.wait_for(run, 5)


def ended(summary: Any) -> tuple[bool, Optional[str]]:
    return summary.quiesced, None if summary.waiting is None else summary.waiting.kind


# --- 1: outranked by a transition that waits for a free token ----------------------------------------------


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_transition_outranked_by_one_that_waits_for_a_free_token_launches_nothing_at_the_instant(
    mode: ExecutionMode, moving: bool, where: str,
):
    """``Charge``, of priority 1, waits for the order ``Check``, reserved, reads, and
    outranks ``Note``, which could launch: nothing can, on either clock, and the run
    waits for ``Check``'s launch. On a clock that moves the run counted ``Note`` as able
    to launch and ended as a limit ends it."""
    inner = NetOperations.build([
        *checked(*charged()), Place("Notes", int, [1]), Place("Noted", int),
        Transition("Note", note, inputs=[Arcs.take("note", "Notes")], outputs=[Arcs.output("noted", "Noted")],
                   inline=True),
    ], exposed=True)
    outer = placed(inner, where, clock_of(moving, Listened(NINE)))

    async def go() -> Any:
        assert (await NetOperations.fire(inner, "Check")).reserved
        return await at_nine(outer, mode)

    summary = asyncio.run(go())
    assert ended(summary) == (False, "launch")
    assert (summary.waiting.transition, summary.waiting.firing, summary.waiting.clock) == ("Check", 1, None)
    assert tokens(inner, "Noted") == [] and tokens(inner, "Paid") == []


# --- 2: a net held by a firing reserved that reads its token -------------------------------------------------


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_net_a_reserved_firing_reads_launches_nothing_at_the_instant(mode: ExecutionMode, moving: bool):
    """``Look``, reserved, reads the token that carries the box, whose ``Note`` could
    launch: the run fires nothing in the box, and waits for ``Look``'s launch."""
    box = NetOperations.build([
        Place("Notes", int, [1]), Place("Noted", int),
        Transition("Note", note, inputs=[Arcs.take("note", "Notes")], outputs=[Arcs.output("noted", "Noted")],
                   inline=True),
    ], exposed=True)
    outer = NetOperations.build([
        Place("Boxes", Net, [box], nested=True),
        Transition("Look", look, inputs=[Arcs.read("box", "Boxes")], inline=True, waits_for_launch=True),
    ], exposed=True, clock=clock_of(moving, Listened(NINE)))

    async def go() -> Any:
        assert (await NetOperations.fire(outer, "Look")).reserved
        return await at_nine(outer, mode)

    summary = asyncio.run(go())
    assert ended(summary) == (False, "launch") and summary.waiting.transition == "Look"
    assert tokens(box, "Noted") == []


# --- 3: a net held by a waiting transition, a hold the next step ends ------------------------------------------


def held_box(stepping: str, moving: bool, source: Listened) -> tuple[Net, Net, threading.Event]:
    """``Ship`` takes a box and the order. The box's ``Work``, on a thread, waits on the
    gate; once it is in flight ``Ship`` waits for the box and for the order ``Check``,
    reserved, reads, and holds the box still. Its ``Note`` is enabled once held."""
    gate = threading.Event()

    def work(job: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return job

    box = NetOperations.build([
        Place("Jobs", int, [1]), Place("Worked", int), Place("Notes", int), Place("Noted", int),
        Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("worked", "Worked")],
                   real_time_limit=600),
        Transition("Note", note, inputs=[Arcs.take("note", "Notes")], outputs=[Arcs.output("noted", "Noted")],
                   inline=True),
    ], exposed=True)
    outer = NetOperations.build([
        *checked(), Place("Boxes", Net, [box], nested=True, stepping=stepping), Place("Shipped", int),
        Transition("Ship", ship, inputs=[Arcs.take("box", "Boxes"), Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("shipped", "Shipped")], inline=True),
    ], exposed=True, clock=clock_of(moving, source))
    return outer, box, gate


@pytest.mark.parametrize("stepping", STEPPING)
@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_hold_the_next_step_of_the_net_around_ends_counts_as_a_launch_to_come(
    mode: ExecutionMode, moving: bool, stepping: str,
):
    """``Work`` lands only as the run's round ends. ``Ship`` then waits only for the
    reservation, so the next step of the net around ends its hold on the box, whose
    ``Note`` then launches: on a clock that stands still the run goes on and fires it,
    and waits for ``Check``'s launch; on one that moves it ends as a limit ends it, the
    next call to fire ``Note``, and never says it is at rest."""
    source = Listened(NINE)
    outer, box, gate = held_box(stepping, moving, source)

    async def go() -> Any:
        assert (await NetOperations.fire(outer, "Check")).reserved
        assert not (await NetOperations.fire(box, "Work")).reserved
        assert await NetOperations.fire(outer) is None, "the choice holds the box"
        NestedNets.put(box, "Notes", [1])
        return await at_nine(outer, mode, gate, source)

    summary = asyncio.run(go())
    assert tokens(box, "Worked") == [1]
    if moving:
        assert ended(summary) == (False, None) and tokens(box, "Noted") == []
    else:
        assert ended(summary) == (False, "launch") and summary.waiting.transition == "Check"
        assert tokens(box, "Noted") == [1]


# --- 4: a try due now --------------------------------------------------------------------------------------


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_try_due_at_once_after_the_rounds_last_landing_counts_as_a_launch_to_come(
    mode: ExecutionMode, moving: bool,
):
    """``Charge``, in a subnet, inline, declines its first try, its next due at once. A
    concurrent round lands it after it launched the tries due: on a clock that stands
    still the run goes on and the try lands; on one that moves the run ends naming the
    try, due by its instant and not launched. A sequential round launches the try as it lands the
    firing, on either clock. The run on a clock that moves said the net quiesced."""
    inner = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2, wait_between_tries=Timings.after(NOW)),
    ], exposed=True)
    outer = NetOperations.build([SubnetPlace("Till", inner)], clock=clock_of(moving, Listened(NINE)), exposed=True)
    summary = asyncio.run(at_nine(outer, mode))
    if moving and mode is ExecutionMode.CONCURRENT:
        assert ended(summary) == (False, "clock")
        assert (summary.waiting.what, summary.waiting.transition, summary.waiting.at) == ("try", "Charge", NINE)
        assert tokens(inner, "Paid") == [] and NetOperations.in_flight_summary(inner).between_tries == 1
    else:
        assert ended(summary) == (True, None) and tokens(inner, "Paid") == [7]


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_try_due_at_once_in_a_passive_net_counts_as_a_launch_to_come(mode: ExecutionMode, moving: bool):
    """``Charge``, in a passive place's net and on a thread, declines its first try as
    the run lands it, its next due at once. On a clock that stands still the run
    launches that try and it lands; on one that moves the run ends naming the try, due by
    its instant, though a round more would launch it. The run on a clock that moves said the net
    quiesced."""
    source = Listened(NINE)
    gate = threading.Event()
    calls: list[int] = []

    def declining(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            assert gate.wait(5), "the test never opened the gate"
            raise Declined("declined")
        return order

    inner = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", declining, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   tries=2, wait_between_tries=Timings.after(NOW), real_time_limit=600),
    ], exposed=True)
    outer = placed(inner, "a passive place", clock_of(moving, source))

    async def go() -> Any:
        assert not (await NetOperations.fire(inner, "Charge")).reserved
        return await at_nine(outer, mode, gate, source)

    summary = asyncio.run(go())
    if moving:
        assert ended(summary) == (False, "clock") and summary.waiting.transition == "Charge"
        assert tokens(inner, "Paid") == [] and NetOperations.in_flight_summary(inner).between_tries == 1
    else:
        assert ended(summary) == (True, None) and tokens(inner, "Paid") == [7]


# --- 5: a reservation to come --------------------------------------------------------------------------------


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_reservation_to_come_counts_as_a_launch_to_come(mode: ExecutionMode, moving: bool):
    """``Check`` waits for its launch, two at a time, with two orders. A concurrent round
    reserves both, and the run waits for the first's launch. A sequential round
    reserves one: on a clock that stands still the run goes on and reserves the other;
    on one that moves it ends as a limit ends it, the next call to reserve it."""
    net = NetOperations.build([
        Place("Orders", int, [7, 8]),
        Transition("Check", check, inputs=[Arcs.take("order", "Orders")], inline=True, waits_for_launch=True,
                   auto_concurrency=2),
    ], exposed=True, clock=clock_of(moving, Listened(NINE)))
    summary = asyncio.run(at_nine(net, mode))
    if moving and mode is ExecutionMode.SEQUENTIAL:
        assert ended(summary) == (False, None) and len(NetOperations.firings_reserved(net)) == 1
    else:
        assert ended(summary) == (False, "launch") and summary.waiting.firing == 1
        assert len(NetOperations.firings_reserved(net)) == 2


# --- 6: a timed transition due at the instant -------------------------------------------------------------------


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_timed_transition_due_at_the_instant_alone_fires_and_the_run_is_at_rest(mode: ExecutionMode, moving: bool):
    net = NetOperations.build(ringing(), exposed=True, clock=clock_of(moving, Listened(NINE)))
    summary = asyncio.run(at_nine(net, mode))
    assert ended(summary) == (True, None) and tokens(net, "Rung") == [1]


SINCE = "waits for the clock: transition 'Ring' has been due to fire since 2026-12-12T09:00:00.000Z"


def due_beside(waiting: Any) -> ClockWaiting:
    assert isinstance(waiting, LaunchWaiting) and (waiting.transition, waiting.firing) == ("Check", 1)
    assert waiting.clock is not None
    return waiting.clock


@pytest.mark.parametrize("case", ["outranked", "waits for a free token"])
@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_timed_transition_due_at_the_instant_that_cannot_launch_is_named_beside_the_reservation(
    mode: ExecutionMode, moving: bool, case: str,
):
    """``Ring`` is due at nine and cannot launch: ``Charge``, of priority 1, waits for
    the order ``Check``, reserved, reads, and outranks it; or ``Ring`` itself takes
    that order. The run waits for ``Check``'s launch, with ``Ring`` beside it on the
    clock, due since nine, on either clock. On a clock that moves the run ended as a
    limit ends it where ``Ring`` was outranked, and named no clock where it waited for
    the order."""
    nodes = checked(*charged(), *ringing()) if case == "outranked" else checked(
        Place("Rung", int),
        Transition("Ring", ring, inputs=[Arcs.take("bell", "Orders")], outputs=[Arcs.output("rung", "Rung")],
                   inline=True, timing=Timings.after(NOW)),
    )
    net = NetOperations.build(nodes, exposed=True, clock=clock_of(moving, Listened(NINE)))

    async def go() -> Any:
        assert (await NetOperations.fire(net, "Check")).reserved
        return await at_nine(net, mode)

    summary = asyncio.run(go())
    assert ended(summary) == (False, "launch")
    clock = due_beside(summary.waiting)
    assert (clock.what, clock.transition, clock.at, clock.path) == ("fire", "Ring", NINE, ())
    assert clock.words == SINCE
    assert tokens(net, "Rung") == []


@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_a_timed_transition_due_at_the_instant_in_a_passive_net_is_named_as_the_clock(
    mode: ExecutionMode, moving: bool,
):
    """``Ring`` is due at nine in a passive place's net, where the run fires nothing:
    the run waits for the clock, ``Ring`` due since nine, on either clock. On a clock
    that moves the run said the net quiesced."""
    inner = NetOperations.build(ringing(), exposed=True)
    outer = placed(inner, "a passive place", clock_of(moving, Listened(NINE)))
    summary = asyncio.run(at_nine(outer, mode))
    assert ended(summary) == (False, "clock")
    waiting = summary.waiting
    assert (waiting.what, waiting.transition, waiting.at, len(waiting.path)) == ("fire", "Ring", NINE, 1)
    assert waiting.words == f"{SINCE} (in the net of token 1 of place 'Tills')"
    assert tokens(inner, "Rung") == []


# --- 7: an error met at the instant ---------------------------------------------------------------------------


class Unreadable(Exception):
    """A function of the net cannot read what it is handed."""


def refusing(name: str) -> None:
    raise Unreadable(f"{name} cannot read it")


def chosen(moved: Candidates[int]) -> Optional[dict[str, list[int]]]:
    refusing("the binding function")
    return None


# By what fails, the keywords ``Judge`` is built with, ``filter`` on its arc.
JUDGED = {
    "a guard": {"guard": Guards.function(lambda moved: refusing("the guard"), name="judged")},
    "a filter": {"filter": Filters.function(lambda moved: refusing("the filter"), name="sifted")},
    "a priority": {"priority": Priorities.function(lambda moved: refusing("the priority"), name="ranked")},
    "a timing": {"timing": Timings.function(lambda start: refusing("the timing"), name="timed")},
    "a binding function": {"binding_function": BindingFunctions.function(chosen)},
}


@pytest.mark.parametrize("what", list(JUDGED))
@pytest.mark.parametrize("moving", CLOCKS, ids=CLOCK_IDS)
@pytest.mark.parametrize("mode", MODES)
def test_an_error_met_at_the_instant_is_raised_by_the_run_on_either_clock(
    mode: ExecutionMode, moving: bool, what: str,
):
    """``Move``, in a subnet, puts a token in ``Moved`` in the run's round at nine, and
    ``Judge``'s guard, the filter of its arc, its priority, timing or binding function
    raises once ``Judge`` is enabled by it, a filter as it is handed the token: the
    run raises it, on either clock. On a clock that moves the run raised a guard's,
    ended as a limit ends it on a priority's and said the net quiesced on a timing's."""
    judged = dict(JUDGED[what])
    inner = NetOperations.build([
        Place("In", int, [1]), Place("Moved", int), Place("Judged", int),
        Transition("Move", lambda token: token, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("moved", "Moved")],
                   inline=True),
        Transition("Judge", lambda moved: moved, inputs=[Arcs.take("moved", "Moved", filter=judged.pop("filter", None))],
                   outputs=[Arcs.output("judged", "Judged")], inline=True, **judged),
    ], exposed=True)
    outer = NetOperations.build([SubnetPlace("Desk", inner)], clock=clock_of(moving, Listened(NINE)), exposed=True)
    with pytest.raises(Unreadable, match=f"^the {what.removeprefix('a ')} cannot read it$"):
        asyncio.run(at_nine(outer, mode))
    assert tokens(inner, "Moved") == [1] and tokens(inner, "Judged") == []
