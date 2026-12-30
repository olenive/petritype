"""A run's summary says why the run ended: every reason that the run knows to hold, the
primary first, and everything it waits for with what holds it back, in one fixed order
(rules/firing.md 36). ``quiesced`` is true exactly where the nets are at rest.

``p`` and a number in a test's name is the row, in the report on how runs end, of the ending
it holds; ``p`` with none is another. The outermost net is a yard, and each car is a token that
carries a net. No test waits by time: a function waits at a gate, and the source of real time
is moved by hand. A bound of 5 seconds is reached only by a run that never ends."""

import asyncio
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ExternalState, Guards, HorizonForRunsInside, Landed, ManualTime, Net, NetOperations, PassOn, Place, Port,
    RunContext, Runner, RunSummary, SubnetPlace, Timings, TooManyFiringsError, Transition, TransitionFailedError,
)
from petritype import runtime
from petritype.core.clock import ClockStates
from petritype.core.net_components import AbandonedFunctions, ThreadLimits
from petritype.core.waiting import Outstanding, Waits
from tests.test_a_run_of_a_net_inside_moves_the_clock import MINUTE, MODES, NINE, Yard, at, up_to
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import Listened
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import fired

CLOCKS = pytest.mark.parametrize("rate", [0, 1], ids=["stands still", "moves"])
NOT_AT_ALL = HorizonForRunsInside.not_at_all()


def same(x: Any) -> Any:
    return x


def nothing(*_handed: Any, **_named: Any) -> None:
    return None


def refuses(x: int) -> bool:
    return False


def look(cars: list[Net], x: int) -> None:
    return None


def minute(instant: Any) -> Optional[float]:
    return None if instant is None else (instant - NINE) / MINUTE


def names(summary: RunSummary) -> list[tuple]:
    """Each thing named: its kind, or what is due; its transition; its firing's id; the minute
    past nine of its instant; the places on the way down; and what holds it back."""
    return [
        (each.what or each.kind, each.transition, each.firing, minute(each.at), [step.place for step in each.path],
         [by.kind for by in each.held_back_by])
        for each in summary.waits_for
    ]


def told(summary: RunSummary) -> tuple[tuple, list[tuple]]:
    """The reasons and the names, once what holds for every summary is seen to."""
    assert summary.reasons and summary.ended_because == summary.reasons[0]
    assert summary.quiesced == ("at_rest" in summary.reasons)
    assert bool(summary.waits_for) == ("waiting" in summary.reasons)
    return summary.reasons, names(summary)


def fire(name: str, place: str = "Bells", **declared: Any) -> list[Any]:
    """``name``, inline, which takes the one token of a place of its own."""
    own = f"{place} of {name}"
    return [Place(own, int, [1]), Transition(name, nothing, inputs=[Arcs.take("x", own)], inline=True, **declared)]


def reserving(name: str, **declared: Any) -> list[Any]:
    return fire(name, waits_for_launch=True, **declared)


def shared_tool(taker: str = "Grind", **declared: Any) -> list[Any]:
    """``Inspect``, once reserved, reads the tool that ``taker`` would take."""
    return [
        Place("Tools", int, [1]), Place("Looks", int, [1]),
        Transition("Inspect", nothing, inputs=[Arcs.read("tool", "Tools"), Arcs.take("look", "Looks")],
                   waits_for_launch=True, priority=declared.get("priority", 0)),
        Transition(taker, nothing, inputs=[Arcs.take("tool", "Tools")], inline=True, **declared),
    ]


def declining(name: str, minutes: float, **declared: Any) -> list[Any]:
    """``name``, whose first try is declined and whose second is due ``minutes`` on."""
    def declined(x: int) -> None:
        raise ValueError("declined")

    return [
        Place(f"{name} orders", int, [1]),
        Transition(name, declined, inputs=[Arcs.take("x", f"{name} orders")], tries=2, inline=True,
                   wait_between_tries=Timings.after(minutes * MINUTE), **declared),
    ]


def net_of(*nodes: Any, rate: float = 0, source: Optional[ManualTime] = None) -> Net:
    return NetOperations.build(
        nodes, exposed=True, clock=Clock.simulated(NINE, rate=rate, source=source or ManualTime(NINE)),
    )


def run(net: Net, mode: ExecutionMode, until: Optional[float] = None, *first: tuple[Net, str], **of: Any) -> RunSummary:
    """A run of ``net``, each of ``first`` fired before it: a transition of a net."""
    async def go() -> RunSummary:
        for where, transition in first:
            await fired(where, transition)
        return await asyncio.wait_for(
            Runner.run(RunContext(net=net, mode=mode), until=None if until is None else at(until), **of), 5,
        )

    return asyncio.run(go())


# --- the rows of the table ---


@MODES
def test_p1_a_net_with_nothing_left_is_at_rest(mode: ExecutionMode):
    assert told(run(net_of(*fire("Work")), mode)) == (("at_rest",), [])


@MODES
def test_p2_a_run_given_no_instant_names_everything_due_later(mode: ExecutionMode):
    net = net_of(
        *fire("Late", timing=Timings.after(20 * MINUTE)), *fire("Soon", timing=Timings.after(10 * MINUTE)),
        *declining("Charge", 15, net_time_deadline=Timings.after(30 * MINUTE)),
    )
    assert told(run(net, mode)) == (("waiting",), [
        ("fire", "Soon", None, 10, [], []), ("try", "Charge", 1, 15, [], []), ("fire", "Late", None, 20, [], []),
        ("deadline", "Charge", 1, 30, [], []),
    ])


@MODES
@pytest.mark.parametrize("every, named", [(5, True), (15, False)], ids=["sooner", "later"])
def test_p2_a_recheck_is_named_where_it_comes_sooner_than_what_is_due(every: float, named: bool, mode: ExecutionMode):
    net = net_of(
        *fire("Soon", timing=Timings.after(10 * MINUTE)),
        *fire("Look", guard=Guards.function(refuses), reads_external_state=ExternalState(recheck_every=every * MINUTE)),
    )
    assert told(run(net, mode)) == (("waiting",), [
        *([("recheck", "Look", None, 5, [], [])] if named else []), ("fire", "Soon", None, 10, [], []),
    ])


@MODES
@pytest.mark.parametrize("left", [None, 40], ids=["nothing due later", "a timer due later"])
def test_p4_a_run_that_reached_its_instant_says_so(left: Optional[float], mode: ExecutionMode):
    net = net_of(
        *fire("Soon", timing=Timings.after(10 * MINUTE)),
        *([] if left is None else fire("Late", timing=Timings.after(left * MINUTE))),
    )
    summary = run(net, mode, 35)
    assert told(summary) == (("instant_reached", "at_rest") if left is None else ("instant_reached",), [])
    assert (summary.waiting is None) == (left is None), "today's one answer stays as it is"


@MODES
@pytest.mark.parametrize("until", [10, 4], ids=["before its instant", "at its instant"])
def test_p5_what_is_due_in_a_driven_net_is_named_with_why_the_run_does_not_fire_it(until: float, mode: ExecutionMode):
    till = NetOperations.build([
        *fire("Ring", timing=Timings.after(4 * MINUTE)), *fire("Chime", timing=Timings.after(4 * MINUTE)),
    ])
    net = net_of(Place("Tills", Net, [till], nested=True, autonomous=False))
    summary = run(net, mode, until)
    assert told(summary) == (("instant_reached", "waiting") if until == 4 else ("waiting",), [
        ("fire", "Ring", None, 4, ["Tills"], ["not_fired_here"]), ("fire", "Chime", None, 4, ["Tills"], ["not_fired_here"]),
    ])
    assert {by.why for each in summary.waits_for for by in each.held_back_by} == {"driven"}


@MODES
@CLOCKS
def test_p6_a_reservation_is_named_at_the_instant(rate: float, mode: ExecutionMode):
    net = net_of(*fire("Work"), *reserving("Hold"), rate=rate)
    assert told(run(net, mode, 0, (net, "Hold"))) == (
        ("instant_reached", "waiting"), [("launch", "Hold", 1, None, [], [])],
    )


@MODES
def test_p7_a_run_that_could_launch_more_at_its_instant_is_not_at_rest(mode: ExecutionMode):
    """Its round at the instant is its last: ``Pack`` could launch once ``Work`` has landed."""
    net = net_of(
        Place("In", int, [1]), Place("Mid", int),
        Transition("Work", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Mid")], inline=True),
        Transition("Pack", nothing, inputs=[Arcs.take("x", "Mid")], inline=True), rate=1,
    )
    summary = run(net, mode, 0)
    assert told(summary) == (("instant_reached",), []) and summary.waiting is None
    assert list(net.place("Mid").tokens) == [1]


@MODES
@CLOCKS
def test_p8_what_was_due_by_the_instant_is_named_with_what_holds_it_back(rate: float, mode: ExecutionMode):
    """``Grind`` waits for the tool that ``Inspect``, reserved, reads, and outranks ``Paint``."""
    net = net_of(
        *fire("Paint", timing=Timings.after(0 * MINUTE)),
        *shared_tool(priority=1, timing=Timings.after(0 * MINUTE)), rate=rate,
    )
    summary = run(net, mode, 0, (net, "Inspect"))
    assert told(summary) == (("instant_reached", "waiting"), [
        ("fire", "Paint", None, 0, [], ["outranked"]), ("fire", "Grind", None, 0, [], ["token"]),
        ("launch", "Inspect", 1, None, [], []),
    ])
    paint, grind, _inspect = summary.waits_for
    assert paint.held_back_by[0].outranker is not None and paint.held_back_by[0].outranker.transition == "Grind"
    holds = grind.held_back_by[0]
    assert holds.holder is not None and (holds.holder.firing, holds.holder.transition, holds.holder.state) == (1, "Inspect", "reads")
    assert holds.token is not None and (holds.token.place, holds.use) == ("Tools", "take")
    assert [holds.token.id] == list(net.place("Tools")._token_ids)


@MODES
def test_p9_a_run_at_its_limit_says_so_and_names_what_it_knows(mode: ExecutionMode):
    net = net_of(
        *fire("Work"), *reserving("Keep"), *declining("Charge", 15), *fire("Late", timing=Timings.after(20 * MINUTE)),
    )
    summary = run(net, mode, None, (net, "Keep"), (net, "Charge"), stop_after_n_firings=1)
    assert told(summary) == (("launch_limit_reached", "waiting"), [
        ("try", "Charge", 2, 15, [], []), ("fire", "Late", None, 20, [], []), ("launch", "Keep", 1, None, [], []),
    ])
    assert summary.waiting is None and not summary.quiesced


@MODES
def test_p9_a_run_at_its_limit_with_nothing_left_does_not_say_that_the_net_is_at_rest(mode: ExecutionMode):
    summary = run(net_of(*fire("Work")), mode, None, stop_after_n_firings=1)
    assert told(summary) == (("launch_limit_reached",), [])


@MODES
@CLOCKS
def test_p10_reached_means_that_the_clock_reads_the_instant(rate: float, mode: ExecutionMode):
    """Two timers due at 09:10 and a run until 09:10 that may launch once: on either clock it
    reached its instant and its limit, and names the second timer."""
    source = Listened(NINE)
    net = net_of(
        *fire("First", timing=Timings.after(10 * MINUTE)), *fire("Second", timing=Timings.after(10 * MINUTE)),
        rate=rate, source=source,
    )

    async def go() -> RunSummary:
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=at(10), stop_after_n_firings=1))
        if rate:
            await source.until_heard()
            source.move_on(10 * MINUTE)
        return await asyncio.wait_for(run, 5)

    assert told(asyncio.run(go())) == (
        ("instant_reached", "launch_limit_reached", "waiting"), [("fire", "Second", None, 10, [], [])],
    )


@MODES
def test_p11_a_run_past_its_failing_limit_gives_its_error(mode: ExecutionMode):
    net = net_of(*fire("First"), *fire("Second"))
    with pytest.raises(TooManyFiringsError) as failed:
        asyncio.run(Runner.run(RunContext(net=net, mode=mode, error_after_n_firings=1)))
    summary = failed.value.summary
    assert summary is not None and summary.counts.launched == 1
    assert (summary.ended_because, summary.reasons, summary.waits_for, summary.quiesced) == (None, (), (), False)


@MODES
def test_p12_a_run_that_fails_gives_its_error(mode: ExecutionMode):
    def fails(x: int) -> None:
        raise ValueError("broken")

    net = net_of(Place("In", int, [1]), Transition("Work", fails, inputs=[Arcs.take("x", "In")], inline=True))
    with pytest.raises(TransitionFailedError):
        run(net, mode)


class Abandoned:
    """A net whose ``Work`` ran out of time, its function abandoned and running still, with
    ``more``; its transition is switched off, so that a run waits for the return."""

    def __init__(self, *more: Any, rate: float = 1) -> None:
        self.gate, self.begun, self.source = threading.Event(), threading.Semaphore(0), ManualTime(NINE)

        def work(x: int) -> None:
            self.begun.release()
            assert self.gate.wait(5), "the test never opened the gate"

        self.net = net_of(
            Place("Jobs", int, [1]),
            Transition("Work", work, inputs=[Arcs.take("x", "Jobs")], real_time_limit=1, switched_off_when_failed=True),
            *more, rate=rate, source=self.source,
        )

    async def leaves(self) -> None:
        firing = await fired(self.net, "Work")
        await asyncio.to_thread(self.begun.acquire)
        self.source.move_on(MINUTE)
        await NetOperations.catch_up(self.net)
        assert firing.outcome is not None and firing.outcome.kind == "timed_out"

    async def returns(self) -> None:
        self.gate.set()
        for record in AbandonedFunctions.in_tree(self.net):
            await AbandonedFunctions.returned(record)


@MODES
@pytest.mark.parametrize("more, due", [
    (None, False), ({}, False), ({"timing": Timings.after(MINUTE)}, True),
], ids=["nothing else", "a transition", "a timer"])
def test_p14_an_abandoned_function_is_named_and_what_it_holds_back(more: Optional[dict], due: bool, mode: ExecutionMode):
    async def go() -> RunSummary:
        shop = Abandoned(*([] if more is None else fire("Ring", **more)))
        try:
            await shop.leaves()
            return await asyncio.wait_for(Runner.run(RunContext(net=shop.net, mode=mode), until=at(1)), 5)
        finally:
            await shop.returns()

    summary = asyncio.run(go())
    assert told(summary) == (("instant_reached", "waiting"), [
        *([("fire", "Ring", None, 1, [], ["abandoned_function"])] if due else []),
        ("abandoned_function", "Work", 1, None, [], []),
    ])
    if due:
        holder = summary.waits_for[0].held_back_by[0].holder
        assert holder is not None and (holder.transition, holder.firing, holder.state) == ("Work", 1, "keeps")
    assert summary.waits_for[-1].words == (
        "the function of firing 1 of transition 'Work', abandoned when its firing ran out of time, has not returned"
    )


async def stopped_at_once(net: Net, mode: ExecutionMode) -> RunSummary:
    """What a run that goes on until stopped gives, the stop set before its first round."""
    stop = asyncio.Event()
    stop.set()
    summary: Any = await asyncio.wait_for(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=stop)), 5)
    return summary


@MODES
def test_p15_a_run_that_is_stopped_gives_a_summary(mode: ExecutionMode):
    """It counts what it landed as it ended, and does not say that the net is at rest."""
    stop = asyncio.Event()

    def work(x: int) -> None:
        stop.set()

    net = net_of(Place("In", int, [1]), Transition("Work", work, inputs=[Arcs.take("x", "In")], inline=True))
    ctx = RunContext(net=net, mode=mode, stop=stop)
    summary: Any = asyncio.run(asyncio.wait_for(Runner.run_indefinitely(ctx), 5))
    assert told(summary) == (("stopped",), [])
    assert (summary.counts.launched, summary.counts.landed, summary.waiting) == (1, 1, None)
    assert summary.transition_counts["Work"].landed == 1


@MODES
def test_p15_a_stopped_run_names_what_it_knows_without_asking(mode: ExecutionMode):
    """Not ``Grind``, which waits for the tool in use: that rests on what is enabled."""
    net = net_of(*fire("Late", timing=Timings.after(20 * MINUTE)), *shared_tool(), *declining("Charge", 5))

    async def go() -> RunSummary:
        await fired(net, "Inspect")
        await fired(net, "Charge")
        NetOperations.switch_off(net, "Charge")
        return await stopped_at_once(net, mode)

    assert told(asyncio.run(go())) == (("stopped", "waiting"), [
        ("fire", "Late", None, 20, [], []), ("launch", "Inspect", 1, None, [], []), ("switch", "Charge", 2, None, [], []),
    ])


@MODES
@pytest.mark.parametrize("ends", ["at its instant", "stopped"])
def test_a_firing_in_flight_in_a_net_that_an_abandoned_function_keeps_is_named(ends: str, mode: ExecutionMode):
    """``Wash`` is in flight in the car that ``Tow``'s abandoned function keeps, and cannot land:
    the nets are not at rest."""
    async def go() -> RunSummary:
        yard = Kept()
        try:
            await yard.begins(yard.car, "Wash")
            await yard.begins(yard.net, "Tow")
            yard.source.move_on(MINUTE)
            await NetOperations.catch_up(yard.net)
            if ends == "stopped":
                return await stopped_at_once(yard.net, mode)
            return await asyncio.wait_for(Runner.run(RunContext(net=yard.net, mode=mode), until=at(1)), 5)
        finally:
            await yard.returns()

    summary = asyncio.run(go())
    assert told(summary) == (("stopped" if ends == "stopped" else "instant_reached", "waiting"), [
        ("abandoned_function", "Tow", 1, None, [], []), ("in_flight", "Wash", 1, None, ["Cars"], ["held_net"]),
    ])
    holder = summary.waits_for[1].held_back_by[0].holder
    assert holder is not None and (holder.transition, holder.firing, holder.path, holder.state) == ("Tow", 1, (), "keeps")


@MODES
def test_p16_a_run_that_ends_by_itself_takes_no_notice_of_a_stop(mode: ExecutionMode):
    async def go() -> RunSummary:
        stop = asyncio.Event()
        stop.set()
        return await Runner.run(RunContext(net=net_of(*fire("Work")), mode=mode, stop=stop))

    assert told(asyncio.run(go())) == (("at_rest",), [])


@MODES
def test_p20_every_reservation_is_named(mode: ExecutionMode):
    """In the order declared, two of one transition by their ids; one switched off says so."""
    till = NetOperations.build([
        Place("Doors", int, [1, 2]),
        Transition("Load", nothing, inputs=[Arcs.take("x", "Doors")], waits_for_launch=True,
                   auto_concurrency=2), *reserving("Ship"),
    ], exposed=True)
    net = net_of(SubnetPlace("Till", till), *reserving("Hold"))

    async def go() -> RunSummary:
        for where, transition in ((till, "Ship"), (till, "Load"), (net, "Hold"), (till, "Load")):
            await fired(where, transition)
        NetOperations.switch_off(till, "Ship")
        return await Runner.run(RunContext(net=net, mode=mode))

    assert told(asyncio.run(go())) == (("waiting",), [
        ("launch", "Hold", 1, None, [], []), ("launch", "Load", 2, None, ["Till"], []),
        ("launch", "Load", 3, None, ["Till"], []), ("launch", "Ship", 1, None, ["Till"], ["switched_off"]),
    ])


class Kept:
    """A yard on a clock that moves, whose ``Tow``, which passes the car on, runs on a thread:
    out of time or cancelled, its abandoned function keeps the car, which has ``nodes``. ``Wash``
    of the car runs on a thread too."""

    def __init__(self, *nodes: Any) -> None:
        self.gate, self.begun, self.source = threading.Event(), threading.Semaphore(0), ManualTime(NINE)

        def waits(x: Any) -> None:
            self.begun.release()
            assert self.gate.wait(5), "the test never opened the gate"

        def tow(car: Net) -> Any:
            waits(car)
            return PassOn(car)

        self.car = NetOperations.build([
            *nodes, Place("Buckets", int, [1]),
            Transition("Wash", waits, inputs=[Arcs.take("x", "Buckets")], real_time_limit=600),
        ], exposed=True)
        self.net = net_of(
            Place("Cars", Net, [self.car], nested=True), Place("Away", Net, nested=True),
            Transition("Tow", tow, inputs=[Arcs.take("car", "Cars")], real_time_limit=1, switched_off_when_failed=True,
                       outputs=[Arcs.output("away", "Away", passes_on="car")]),
            rate=1, source=self.source,
        )

    async def begins(self, net: Net, transition: str) -> Any:
        firing = await fired(net, transition)
        await asyncio.to_thread(self.begun.acquire)
        return firing

    async def returns(self) -> None:
        records = AbandonedFunctions.in_tree(self.net, sweep=False)
        self.gate.set()
        for record in records:
            await AbandonedFunctions.returned(record)
        await NetOperations.catch_up(self.net)


@MODES
def test_p20_a_reservation_whose_cancel_was_asked_is_not_named(mode: ExecutionMode):
    """In a net that an abandoned function keeps, it waits for that function, and not for a
    launch."""
    async def go() -> RunSummary:
        yard = Kept(*reserving("Hold"))
        try:
            assert (await fired(yard.car, "Hold")).reserved
            await yard.begins(yard.net, "Tow")
            await NetOperations.cancel_in_flight(yard.net)
            NetOperations.switch_off(yard.net, "Tow")
            return await asyncio.wait_for(Runner.run(RunContext(net=yard.net, mode=mode), until=at(0)), 5)
        finally:
            await yard.returns()

    reasons, found = told(asyncio.run(go()))
    assert reasons == ("instant_reached", "waiting")
    assert ("launch", "Hold") not in [each[:2] for each in found] and ("abandoned_function", "Tow") in [each[:2] for each in found]


@MODES
def test_p21_every_transition_that_waits_for_a_token_in_use_is_named(mode: ExecutionMode):
    net = net_of(*shared_tool(), Transition("Polish", nothing, inputs=[Arcs.take("tool", "Tools")], inline=True))
    summary = run(net, mode, None, (net, "Inspect"))
    assert told(summary) == (("waiting",), [
        ("launch", "Inspect", 1, None, [], []), ("free_token", "Grind", None, None, [], ["token"]),
        ("free_token", "Polish", None, None, [], ["token"]),
    ])


@MODES
@pytest.mark.parametrize("deadline", [False, True])
def test_p22_every_firing_whose_transition_is_switched_off_is_named(deadline: bool, mode: ExecutionMode):
    """With a deadline its instant names it, once, with the switch as what holds it back."""
    late = {"net_time_deadline": Timings.after(30 * MINUTE)} if deadline else {}
    net = net_of(*declining("Charge", 5, **late), *declining("Refund", 5))

    async def go() -> RunSummary:
        for transition in ("Charge", "Refund"):
            await fired(net, transition)
            NetOperations.switch_off(net, transition)
        return await Runner.run(RunContext(net=net, mode=mode))

    assert told(asyncio.run(go())) == (("waiting",), [
        ("deadline", "Charge", 1, 30, [], ["switched_off"]) if deadline else ("switch", "Charge", 1, None, [], []),
        ("switch", "Refund", 2, None, [], []),
    ])


@MODES
def test_p23_every_held_net_with_something_enabled_is_named(mode: ExecutionMode):
    """``Look`` reads each car, and what is enabled in the third is nothing."""
    cars = [NetOperations.build(nodes, exposed=True) for nodes in (fire("Wash"), fire("Wax"), [Place("Seats", int)])]
    net = net_of(
        Place("Cars", Net, cars, nested=True), Place("Looks", int, [1]),
        Transition("Look", look, inputs=[Arcs.read("cars", "Cars", list_of="all"), Arcs.take("x", "Looks")],
                   waits_for_launch=True),
    )
    summary = run(net, mode, None, (net, "Look"))
    assert told(summary) == (("waiting",), [
        ("launch", "Look", 1, None, [], []), ("held", None, None, None, ["Cars"], ["held_net"]),
        ("held", None, None, None, ["Cars"], ["held_net"]),
    ])
    first, second = summary.waits_for[1:]
    assert [each.path[0].token for each in (first, second)] == [1, 2]
    holder = first.held_back_by[0].holder
    assert holder is not None and (holder.transition, holder.firing, holder.path, holder.state) == ("Look", 1, (), "reads")


class Threads:
    """A yard whose ``Mix`` has the only thread, and a car with ``nodes``."""

    def __init__(self, *nodes: Any) -> None:
        self.gate, self.begun = threading.Event(), threading.Semaphore(0)

        def mix(x: int) -> None:
            self.begun.release()
            assert self.gate.wait(5), "the test never opened the gate"

        self.car = NetOperations.build(nodes, exposed=True)
        self.net = net_of(
            Place("Cars", Net, [self.car], nested=True), Place("Mixes", int, [1]),
            Transition("Mix", mix, inputs=[Arcs.take("x", "Mixes")], real_time_limit=600),
        )

    async def taken(self) -> Any:
        mix = await NetOperations.fire(self.net, "Mix", threads=1)
        await asyncio.to_thread(self.begun.acquire)
        return mix


def on_a_thread(name: str, **declared: Any) -> list[Any]:
    return [Place(f"{name} left", int, [1]),
            Transition(name, nothing, inputs=[Arcs.take("x", f"{name} left")], **declared)]


@MODES
def test_p24_every_launch_that_waits_for_a_thread_is_named(mode: ExecutionMode):
    async def go() -> RunSummary:
        yard = Threads(*on_a_thread("Wash"), *on_a_thread("Wax"), *on_a_thread("Ring", timing=Timings.after(0 * MINUTE)))
        try:
            mix = await yard.taken()
            return await asyncio.wait_for(Runner.run(RunContext(net=yard.car, mode=mode)), 5)
        finally:
            yard.gate.set()
            await NetOperations.wait(yard.net, [mix])

    summary = asyncio.run(go())
    assert told(summary) == (("waiting",), [
        ("fire", "Ring", None, 0, ["Cars"], ["thread"]), ("thread", "Wash", None, None, ["Cars"], ["thread"]),
        ("thread", "Wax", None, None, ["Cars"], ["thread"]),
    ])
    holder = summary.waits_for[1].held_back_by[0].holder
    assert holder is not None and (holder.transition, holder.firing, holder.path, holder.state) == ("Mix", 1, (), "in_flight")


@MODES
def test_p25_a_run_goes_on_if_the_thread_has_been_given_back_as_it_would_end(
    mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    """A thread is free after the run's round looked, just as the run reads why it would end."""
    async def go() -> RunSummary:
        yard = Threads(*on_a_thread("Wash"))
        ends = runtime._ends
        free = []

        def freed_first(*handed: Any, **named: Any) -> Any:
            if not free:
                free.append(True)
                ThreadLimits.set(yard.net, 2)
            return ends(*handed, **named)

        monkeypatch.setattr(runtime, "_ends", freed_first)
        try:
            mix = await yard.taken()
            summary = await asyncio.wait_for(Runner.run(RunContext(net=yard.car, mode=mode)), 5)
            assert free and list(yard.car.place("Wash left").tokens) == []
            return summary
        finally:
            yard.gate.set()
            await NetOperations.wait(yard.net, [mix])

    summary = asyncio.run(go())
    assert told(summary) == (("at_rest",), []) and summary.counts.landed == 1


@MODES
@pytest.mark.parametrize("until", [None, 3], ids=["no instant", "until 09:03"])
def test_p26_a_run_whose_net_is_held_names_the_hold_and_when_its_holder_tries_again(until: Any, mode: ExecutionMode):
    """In one net: that it is held, a reservation, a transition that waits for a token in use."""
    def declined(car: Net, x: int) -> None:
        raise ValueError("declined")

    car = NetOperations.build([*fire("Wash"), *shared_tool(), *reserving("Keep")], exposed=True)
    yard = net_of(
        Place("Cars", Net, [car], nested=True), Place("Tows", int, [1]), Place("Starts", int, [1]),
        Transition("Tow", declined, inputs=[Arcs.read("car", "Cars"), Arcs.take("x", "Tows")], tries=2, inline=True,
                   wait_between_tries=Timings.after(5 * MINUTE)),
    )

    async def go() -> RunSummary:
        await fired(car, "Inspect")
        await fired(car, "Keep")

        def tows(event: Any, _path: Any, _net: Net) -> None:
            if isinstance(event, Landed) and event.transition == "Wash":
                pending.append(asyncio.ensure_future(NetOperations.fire(yard, "Tow")))

        pending: list[Any] = []
        NetOperations.observe(car, tows)
        summary = await asyncio.wait_for(
            Runner.run(RunContext(net=car, mode=mode), until=None if until is None else at(until)), 5,
        )
        assert (await pending[0]).between_tries
        return summary

    summary = asyncio.run(go())
    assert told(summary) == (("waiting",) if until is None else ("instant_reached", "waiting"), [
        ("held", None, None, None, ["Cars"], ["held_net"]), ("launch", "Inspect", 1, None, ["Cars"], ["held_net"]),
        ("free_token", "Grind", None, None, ["Cars"], ["held_net", "token"]),
        ("launch", "Keep", 2, None, ["Cars"], ["held_net"]),
    ])
    hold = summary.waits_for[0].held_back_by[0]
    assert hold.holder is not None and (hold.holder.transition, hold.holder.path, hold.holder.state) == ("Tow", (), "reads")
    assert hold.next_try_at == at(5)


def test_p26_a_token_that_a_firing_around_reads_at_a_port_is_named_with_where_that_firing_is():
    """``Check`` of the yard, between tries, reads the key at a port of its subnet, where
    ``Turn`` would take it: what a run of the subnet would name, no run starting while it is held."""
    def declined(key: int, x: int) -> None:
        raise ValueError("declined")

    shed = NetOperations.build([
        Place("Keys", int, [1], port=True), Place("Turns", int, [1]),
        Transition("Turn", nothing, inputs=[Arcs.take("key", "Keys"), Arcs.take("x", "Turns")], inline=True,
                   timing=Timings.after(0 * MINUTE)),
    ], exposed=True)
    yard = net_of(
        SubnetPlace("Shed", shed), Place("Checks", int, [1]),
        Transition("Check", declined, inputs=[Arcs.read("key", Port("Shed", "Keys")), Arcs.take("x", "Checks")], tries=2,
                   inline=True, wait_between_tries=Timings.after(5 * MINUTE)),
    )
    asyncio.run(fired(yard, "Check"))
    Waits.begin(shed)
    named = Outstanding.of(shed, until=ClockStates.reading(yard._clock))
    [turn] = [each for each in named if each.transition == "Turn"]
    assert [by.kind for by in turn.held_back_by] == ["held_net", "token"]
    for by in turn.held_back_by:
        assert by.holder is not None and (by.holder.transition, by.holder.path) == ("Check", ()) and by.next_try_at == at(5)


@MODES
def test_p10_what_came_due_after_the_instant_is_not_named_however_late_the_run_looks(mode: ExecutionMode):
    till = NetOperations.build([
        *fire("Ring", timing=Timings.after(4 * MINUTE)), *fire("Chime", timing=Timings.after(11 * MINUTE)),
    ])
    source = Listened(NINE)
    net = net_of(Place("Tills", Net, [till], nested=True, autonomous=False), rate=1, source=source)

    async def go() -> RunSummary:
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=at(10)))
        await source.until_heard()
        source.move_on(12 * MINUTE)
        return await asyncio.wait_for(run, 5)

    assert told(asyncio.run(go())) == (
        ("instant_reached", "waiting"), [("fire", "Ring", None, 4, ["Tills"], ["not_fired_here"])],
    )


@MODES
@pytest.mark.parametrize("horizon, left, reasons", [
    pytest.param(up_to(5), None, ("horizon_reached", "at_rest"), id="nothing due later"),
    pytest.param(up_to(5), 9, ("horizon_reached",), id="a timer due later"),
    pytest.param(NOT_AT_ALL, 9, ("horizon_reached",), id="not at all"),
    pytest.param(up_to(-9), 9, ("horizon_reached",), id="before the reading"),
    pytest.param(up_to(20), None, ("instant_reached", "at_rest"), id="past its instant"),
    pytest.param(up_to(10), 30, ("instant_reached", "horizon_reached"), id="at its instant"),
])
def test_p27_a_run_at_the_horizon_says_so(horizon: Any, left: Optional[float], reasons: tuple, mode: ExecutionMode):
    yard = Yard()
    yard.park([], [] if left is None else yard.timer("Strip", left), horizon=horizon)
    assert told(yard.run(10, mode)) == (reasons, [])


@MODES
def test_p27_a_later_timer_counts_as_waited_for_only_where_no_instant_was_given(mode: ExecutionMode):
    """The horizon is at 09:30, the instant at 10:00 and a timer of the car's own at 09:45."""
    yard = Yard()
    yard.park([], yard.timer("Strip", 45), horizon=up_to(30))
    assert told(yard.run(60, mode)) == (("horizon_reached",), []) and yard.minute == 30
    assert told(yard.run(None, mode)) == (("waiting",), [("fire", "Strip", None, 45, ["Cars"], [])])


@MODES
@pytest.mark.parametrize("horizon", [None, up_to(6)], ids=["any instant", "up to what is due"])
def test_p27_at_something_due_around_everything_due_by_then_is_named(horizon: Any, mode: ExecutionMode):
    """In the yard, in the car beside, and in a driven place of the car's own."""
    yard = Yard()
    radio = NetOperations.build(yard.timer("Tune", 6))
    yard.park(
        yard.timer("Polish", 6), [Place("Radios", Net, [radio], nested=True, autonomous=False), *yard.timer("Strip", 4)],
        more=(*yard.timer("Ring", 6), *yard.timer("Later", 7)), horizon=horizon,
    )
    summary = yard.run(10, mode)
    assert told(summary) == (("waiting",) if horizon is None else ("waiting", "horizon_reached"), [
        ("fire", "Ring", None, 6, [], ["not_fired_here"]), ("fire", "Polish", None, 6, ["Cars"], ["not_fired_here"]),
        ("fire", "Tune", None, 6, ["Cars", "Radios"], ["not_fired_here"]),
    ])
    assert [each.held_back_by[0].why for each in summary.waits_for] == ["around", "around", "driven"]
    assert [each.path[0].token for each in summary.waits_for[1:]] == [1, 2]


@MODES
def test_p28_an_instant_that_is_the_reading_is_reached(mode: ExecutionMode):
    net = net_of(*fire("Now", timing=Timings.after(0 * MINUTE)), *fire("Late", timing=Timings.after(MINUTE)))
    assert told(run(net, mode, 0)) == (("instant_reached",), [])


# --- the order of the names ---


@MODES
def test_the_order_things_at_one_instant_come_net_by_net_and_a_net_with_all_inside_it(mode: ExecutionMode):
    """Token 1 carries A, which has B inside; token 2 carries C. In one net a timer comes before
    a deadline and that before a try, whatever was declared first."""
    def timers(name: str) -> list[Any]:
        return fire(name, timing=Timings.after(5 * MINUTE))

    b = NetOperations.build(timers("in B"), exposed=True)
    a = NetOperations.build([SubnetPlace("Inside", b), *timers("in A")], exposed=True)
    c = NetOperations.build(timers("in C"), exposed=True)
    net = net_of(
        *declining("Charge", 5, net_time_deadline=Timings.after(5 * MINUTE)), Place("Cars", Net, [a, c], nested=True),
        *timers("in the net"), *timers("and in the net"),
    )
    assert told(run(net, mode)) == (("waiting",), [
        ("fire", "in the net", None, 5, [], []), ("fire", "and in the net", None, 5, [], []),
        ("deadline", "Charge", 1, 5, [], []), ("try", "Charge", 1, 5, [], []),
        ("fire", "in A", None, 5, ["Cars"], []), ("fire", "in B", None, 5, ["Cars", "Inside"], []),
        ("fire", "in C", None, 5, ["Cars"], []),
    ])


@MODES
def test_the_order_a_thing_with_an_instant_comes_before_one_with_none(mode: ExecutionMode):
    till = NetOperations.build(fire("Late", timing=Timings.after(50 * MINUTE)), exposed=True)
    net = net_of(*reserving("Hold"), SubnetPlace("Till", till))
    assert told(run(net, mode, None, (net, "Hold"))) == (("waiting",), [
        ("fire", "Late", None, 50, ["Till"], []), ("launch", "Hold", 1, None, [], []),
    ])


@MODES
def test_the_order_a_net_whose_token_a_firing_took_comes_after_the_tokens_still_there(mode: ExecutionMode):
    """``Tow``, reserved, has taken the first car, in which ``Wash`` is reserved."""
    first, second = (NetOperations.build(reserving("Wash"), exposed=True) for _each in range(2))
    net = net_of(
        Place("Cars", Net, [first, second], nested=True), Place("Away", Net, nested=True),
        Transition("Tow", lambda car: PassOn(car), inputs=[Arcs.take("car", "Cars")], waits_for_launch=True,
                   outputs=[Arcs.output("away", "Away", passes_on="car")]),
    )
    summary = run(net, mode, None, (first, "Wash"), (second, "Wash"), (net, "Tow"))
    assert [(each.kind, each.transition, [step.token for step in each.path]) for each in summary.waits_for][:3] == [
        ("launch", "Tow", []), ("launch", "Wash", [2]), ("launch", "Wash", [1]),
    ]


# --- what a run asks as it ends ---


@pytest.mark.counts_calls
@MODES
@pytest.mark.parametrize("ends", ["at its limit", "stopped"])
def test_a_run_that_ends_at_its_limit_or_stopped_asks_nothing_to_say_why(ends: str, mode: ExecutionMode):
    """``Pack``'s guard raises when asked about what ``Work`` left: the run ends cleanly, and
    the next run meets the error."""
    asked: list[int] = []

    def broken(x: int) -> bool:
        asked.append(x)
        raise ValueError("the guard is broken")

    stop = asyncio.Event()

    def work(x: int) -> int:
        stop.set()
        return x

    net = net_of(
        Place("In", int, [7]), Place("Mid", int),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Mid")], inline=True),
        Transition("Pack", nothing, inputs=[Arcs.take("x", "Mid")], guard=Guards.function(broken), inline=True),
    )

    async def go() -> None:
        ctx = RunContext(net=net, mode=mode, stop=stop)
        if ends == "stopped":
            summary = await asyncio.wait_for(Runner.run_indefinitely(ctx), 5)
        else:
            summary = await Runner.run(ctx, stop_after_n_firings=1)
        assert asked == [] and told(summary) == (
            ("stopped" if ends == "stopped" else "launch_limit_reached",), [],
        )
        with pytest.raises(ValueError, match="the guard is broken"):
            await Runner.run(RunContext(net=net, mode=mode))
        assert asked == [7]

    asyncio.run(go())


@pytest.mark.counts_calls
@MODES
@pytest.mark.parametrize("until", [None, 0], ids=["no instant", "an instant"])
@CLOCKS
def test_a_run_at_rest_asks_a_guard_no_more_than_its_rounds_did(rate: float, until: Optional[float], mode: ExecutionMode):
    """Two free tokens, a guard that takes the first alone and is asked once for each."""
    asked: list[int] = []

    def odd(x: int) -> bool:
        asked.append(x)
        return x == 1

    net = net_of(Place("In", int, [1, 2]), Transition("Work", nothing, inputs=[Arcs.take("x", "In")], guard=Guards.function(odd), inline=True),
                 rate=rate)
    assert told(run(net, mode, until)) == ((("instant_reached", "at_rest") if until == 0 else ("at_rest",)), [])
    assert asked == [1, 2]


def counted_guard(asked: list[tuple], name: str) -> Any:
    def answers(x: int) -> bool:
        asked.append((name, x))
        return True

    return Guards.function(answers, name=name)


@pytest.mark.counts_calls
@MODES
@pytest.mark.parametrize("held", [False, True])
def test_naming_every_held_net_asks_each_guard_there_once_and_a_net_with_none_nothing_more(held: bool, mode: ExecutionMode):
    """The run's rounds enter no held net, so what is enabled there is asked as it ends."""
    asked: list[tuple] = []
    cars = [
        NetOperations.build([*fire("Wash", guard=counted_guard(asked, f"wash {car}")),
                             *fire("Wax", guard=counted_guard(asked, f"wax {car}"))], exposed=True)
        for car in (1, 2)
    ]
    net = net_of(
        Place("Cars", Net, cars, nested=True), Place("Looks", int, [1]),
        Transition("Look", look, inputs=[Arcs.read("cars", "Cars", list_of="all"), Arcs.take("x", "Looks")],
                   waits_for_launch=True),
    )
    for car in () if held else cars:  # washed and waxed, so that nothing is enabled there
        asyncio.run(NetOperations.step(car, wait=True))
    summary = run(net, mode, None, *([(net, "Look")] if held else []))
    assert sorted(asked) == [("wash 1", 1), ("wash 2", 1), ("wax 1", 1), ("wax 2", 1)]
    assert [each.kind for each in summary.waits_for] == (["launch", "held", "held"] if held else ["launch"])


@pytest.mark.counts_calls
@MODES
def test_naming_every_token_in_use_searches_again_once_for_each_transition_with_two(mode: ExecutionMode):
    """``Look``, reserved, reads the first token of each place, and one of ``Left`` is free: to
    name the token that is in the way, each transition's guard is asked once of the free one."""
    asked: list[tuple] = []

    def guard(name: str) -> Any:
        def answers(a: int, b: int) -> bool:
            asked.append((name, a, b))
            return True

        return Guards.function(answers, name=name)

    net = net_of(
        Place("Left", int, [1, 7]), Place("Right", int, [2]), Place("Looks", int, [1]),
        Transition("Look", nothing, inputs=[Arcs.read("a", "Left"), Arcs.read("b", "Right"), Arcs.take("x", "Looks")],
                   waits_for_launch=True),
        *(Transition(name, nothing, inputs=[Arcs.take("a", "Left"), Arcs.take("b", "Right")], guard=guard(name), inline=True)
          for name in ("Glue", "Screw")),
    )
    summary = run(net, mode, None, (net, "Look"))
    assert asked == [("Glue", 1, 2), ("Screw", 1, 2), ("Glue", 7, 2), ("Screw", 7, 2)]
    assert [
        (each.transition, each.held_back_by[0].token.place) for each in summary.waits_for[1:] if each.held_back_by[0].token
    ] == [("Glue", "Right"), ("Screw", "Right")]
