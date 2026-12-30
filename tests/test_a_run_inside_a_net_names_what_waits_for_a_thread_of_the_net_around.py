"""A run on a net inside another, given an instant to run until, ends there naming what was
due by then and waited for a thread that a firing of the net around it had, on either
clock (rules/time.md 20, 21). One given no instant, or with nothing due by it, that ends
so has not come to rest (rules/firing.md 4): it says that the launch waits for a thread,
and which firing has it, as ``NetOperations.waiting`` does, and the state of a net inside
on the wire (PROTOCOL.md §5). No test sleeps or polls:
the clock stands still, or reads a source moved by hand once the run listens on it, and
transition functions wait at gates."""

import asyncio
import threading
from typing import Any, Optional, Sequence

import pytest

from petritype import (
    Arcs, ClockWaiting, ExecutionMode, LaunchWaiting, ManualTime, Net, NetOperations, PathStep, Place, RunContext, Runner, SubnetPlace,
    ThreadWaiting, Timings, Transition, WaitingHolder, petri_net,
)
from petritype.core.clock import ClockStates
from petritype.core.firings import Flights
from petritype.core.net_components import AbandonedFunctions, NestedNets, ThreadLimits
from petritype.core.waiting import Outstanding, Waits
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, NINE, SECOND, Declined, Listened, clock_of, tokens,
)
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import STILL
from tests.test_the_wire_tells_what_a_net_waits_for import hold_nodes, same

CLOCKS = pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])


def oven(what: str) -> list[Any]:
    """What waits for a thread 10 seconds past nine: ``Charge``'s second try, or
    ``Ring``, timed; or ``Ring``, not timed, from the first."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    timing = {} if what == "an untimed transition" else {"timing": Timings.after(10 * SECOND)}
    return {
        "a try": [
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       tries=2, wait_between_tries=Timings.after(10 * SECOND)),
        ],
    }.get(what, [
        Place("Bells", int, [7]), Place("Paid", int),
        Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Paid")], **timing),
    ])


def house(what: str, held: Held, source: Listened, moving: bool, *more: Any) -> tuple[Net, Net]:
    """The net around, whose ``Mix`` takes the one thread and waits at a gate, and the
    subnet ``Oven``, run on its own, with ``what`` and ``more``."""
    inner = NetOperations.build([*oven(what), *more], exposed=True)
    return NetOperations.build([
        SubnetPlace("Oven", inner), Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
    ], exposed=True, clock=clock_of(moving, source)), inner


async def tried_once(outer: Net, inner: Net) -> None:
    """``Charge``, where ``inner`` has it, left between its tries."""
    if inner.place_named("Orders") is None:
        return
    firing = await NetOperations.fire(inner, "Charge", threads=1)
    assert firing is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(outer)
    assert firing.between_tries


async def ended(
    outer: Net, inner: Net, held: Held, source: Listened, moving: bool, mode: ExecutionMode, *,
    threads: Optional[int] = None, sleeps: Sequence[int] = (10, 5),
) -> Any:
    """What a run on ``inner`` until 15 seconds past nine ends with, ``Mix`` in flight
    in ``outer`` from before it. A clock that stands still is moved to 10 past before
    the run, through the net around, as no run on a net inside moves it; one that moves
    is moved by each of ``sleeps`` in turn, once the run sleeps."""
    await tried_once(outer, inner)
    mix = await NetOperations.fire(outer, "Mix", threads=1)
    assert mix is not None and await asyncio.to_thread(held.begun.wait, 5)
    try:
        if not moving:
            NetOperations.advance(outer, by=10 * SECOND)
        run = asyncio.ensure_future(Runner.run(RunContext(inner, mode=mode, threads=threads), until=NINE + 15 * SECOND))
        for seconds in (sleeps if moving else ()):
            source._heard.clear()
            await asyncio.wait_for(source.until_heard(), 5)
            assert not run.done()
            source.move_on(seconds * SECOND)
        summary = await asyncio.wait_for(run, 5)
        assert mix.outcome is None, "the run waited for no firing of the net around it"
        return summary
    finally:
        held.gate.set()
        await NetOperations.wait(outer, [mix])


def for_the_thread(outer: Net, what: str) -> ThreadWaiting:
    """What ``Oven`` waits for while ``Mix``, the net around's first firing, has the thread."""
    tried = what == "a try"
    said = "the next try of firing 1 of transition 'Charge'" if tried else "transition 'Ring'"
    return ThreadWaiting(
        words=f"{said} waits for a thread: firing 1 of transition 'Mix' of net '#{outer.net_id}' has one, until it lands",
        transition="Charge" if tried else "Ring", firing=1 if tried else None,
        holder=WaitingHolder(firing=1, transition="Mix", path=None, state="in_flight"),
    )


@CLOCKS
@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
@pytest.mark.parametrize("what", ["a try", "a timed transition"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_names_at_until_what_waited_for_the_thread_of_the_net_around(
    mode: ExecutionMode, what: str, reserved: bool, moving: bool,
):
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, moving, *(hold_nodes() if reserved else []))

    async def go() -> Any:
        if reserved:
            assert (await NetOperations.fire(inner, "Hold")).reserved
        return await ended(outer, inner, held, source, moving, mode)

    summary = asyncio.run(go())
    waiting = summary.waiting
    if reserved:
        assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Hold"
        waiting = waiting.clock
    assert summary.quiesced is False and isinstance(waiting, ClockWaiting)
    said = f"the next try of firing {2 if reserved else 1} of transition 'Charge' has been due" if what == "a try" \
        else "transition 'Ring' has been due to fire"
    assert (waiting.what, waiting.at) == ("try" if what == "a try" else "fire", NINE + 10 * SECOND)
    assert waiting.words == f"waits for the clock: {said} since 2026-12-12T09:00:10.000Z"
    assert tokens(inner, "Paid") == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_with_nothing_due_at_its_instant_says_that_it_waits_for_the_thread(mode: ExecutionMode):
    """``Ring``, not timed, waits for the thread: nothing is due, and it launches once
    ``Mix`` has landed. The run named nothing."""
    source, held = Listened(NINE), Held()
    outer, inner = house("an untimed transition", held, source, True)
    summary = asyncio.run(ended(outer, inner, held, source, True, mode, sleeps=[15]))
    assert summary.quiesced is False and summary.waiting == for_the_thread(outer, "an untimed transition")
    assert tokens(inner, "Paid") == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_whose_limit_leaves_a_thread_launches_what_is_due(mode: ExecutionMode):
    source, held = Listened(NINE), Held()
    outer, inner = house("a timed transition", held, source, True)
    summary = asyncio.run(ended(outer, inner, held, source, True, mode, threads=2))
    assert tokens(inner, "Paid") == [7] and (summary.quiesced, summary.waiting) == (True, None)


@pytest.mark.parametrize("what", ["a try", "a timed transition"])
def test_a_thread_whose_function_has_returned_holds_nothing_due_up(what: str):
    """A round more lands ``Mix`` first, as every call on the tree does, and then
    launches what is due. While ``Mix`` runs it would launch nothing."""
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, True)
    due = "Charge" if what == "a try" else "Ring"

    def left() -> list[tuple[Optional[str], list[str]]]:
        """What is due, and what holds each back."""
        Waits.begin(inner)
        named = Outstanding.of(inner, until=ClockStates.reading(outer._clock))
        return [(each.transition, [by.kind for by in each.held_back_by]) for each in named]

    async def go() -> None:
        await tried_once(outer, inner)
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        source.move_on(10 * SECOND)
        try:
            assert left() == [(due, ["thread"])]
            ThreadLimits.set(outer, 2)
            assert left() == [(due, [])], "a second thread is free"
            ThreadLimits.set(outer, 1)
        finally:
            held.gate.set()
        await NetOperations.until_returned(outer)
        assert mix.outcome is None and left() == [(due, [])]
        await NetOperations.wait(outer, [mix])

    asyncio.run(go())


@CLOCKS
@pytest.mark.parametrize("what", ["a try", "a timed transition", "an untimed transition"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_given_no_instant_that_waits_for_the_thread_has_not_come_to_rest(
    mode: ExecutionMode, what: str, moving: bool,
):
    """What is firable, or a try due, waits for the thread ``Mix`` has, and launches once
    ``Mix`` has landed: the run ends, having nothing it can launch or land, and says
    so, as ``NetOperations.waiting`` does, which gave no answer. A run once ``Mix`` has
    landed launches it and quiesces."""
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, moving)

    async def go() -> None:
        await tried_once(outer, inner)
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None and await asyncio.to_thread(held.begun.wait, 5)
        try:
            source.move_on(10 * SECOND) if moving else NetOperations.advance(outer, by=10 * SECOND)
            waits = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
            assert mix.outcome is None and tokens(inner, "Paid") == []
            assert (waits.quiesced, waits.waiting, waits.counts.launched) == (False, for_the_thread(outer, what), 0)
            assert NetOperations.waiting(inner) == waits.waiting and NetOperations.waiting(outer) is None
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])
        rests = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
        assert (rests.quiesced, rests.waiting) == (True, None) and tokens(inner, "Paid") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_with_nothing_firable_quiesces_though_the_net_around_has_the_thread(mode: ExecutionMode):
    source, held = Listened(NINE), Held()
    outer, inner = house("an untimed transition", held, source, False)
    NestedNets.take(inner, "Bells")

    async def go() -> None:
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        try:
            summary = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
            assert mix.outcome is None and (summary.quiesced, summary.waiting) == (True, None)
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])

    asyncio.run(go())


@CLOCKS
@pytest.mark.parametrize("beside", [
    "a reservation", "something due later", "a firing switched off", "one that needs no thread", "one deeper inside",
])
def test_what_goes_before_a_launch_that_waits_for_the_thread_and_after_it(beside: str, moving: bool):
    """A firing reserved goes first; what is due later on the clock, and a firing between
    tries whose transition is switched off, come after. Where a second transition needs
    no thread, in the same net or one inside it, a run would launch it, and nothing waits."""
    source, held = Listened(NINE), Held()
    more = {
        "a reservation": hold_nodes(),
        "something due later": [Place("Laters", int, [1]), Transition(
            "Later", nothing, inputs=[Arcs.take("x", "Laters")], timing=Timings.after(60 * SECOND),
        )],
        "a firing switched off": [Place("Offs", int, [1]), Transition(
            "Off", failing, inputs=[Arcs.take("x", "Offs")], inline=True, tries=2,
        )],
    }.get(beside)
    quick = [Place("Quicks", int, [1]), Transition("Quick", nothing, inputs=[Arcs.take("x", "Quicks")], inline=True)]
    if more is None:
        more = quick if beside == "one that needs no thread" else [
            SubnetPlace("Shelf", NetOperations.build(quick, exposed=True)),
        ]
    outer, inner = house("an untimed transition", held, source, moving, *more)

    async def go() -> None:
        if beside == "a reservation":
            assert (await NetOperations.fire(inner, "Hold")).reserved
        if beside == "a firing switched off":
            assert (await NetOperations.fire(inner, "Off")).between_tries
            NetOperations.switch_off(inner, "Off")
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        try:
            waiting = NetOperations.waiting(inner)
            if beside == "a reservation":
                assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Hold"
            elif beside.startswith("one "):
                assert waiting is None
            else:
                assert waiting == for_the_thread(outer, "an untimed transition")
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])
        assert not isinstance(NetOperations.waiting(inner), ThreadWaiting)

    asyncio.run(go())


def test_a_net_inside_where_an_abandoned_function_holds_up_every_launch_waits_for_no_thread():
    """``Mix`` has the one thread, the limit since lowered from two, and ``Work``'s
    abandoned function runs on: until that returns nothing launches, whatever thread is
    free."""
    source, held, abandoned = Listened(NINE), Held(), Held()
    inner = NetOperations.build(oven("an untimed transition"), exposed=True)
    outer = NetOperations.build([SubnetPlace("Oven", inner), *(
        node for name, each in (("Mix", held), ("Work", abandoned)) for node in (
            Place(f"{name} in", int, [1]),
            Transition(name, taking(each), inputs=[Arcs.take("job", f"{name} in")],
                       real_time_limit=600 if name == "Mix" else 5),
        )
    )], exposed=True, clock=clock_of(True, source))

    async def go() -> None:
        mix, work = [await NetOperations.fire(outer, name, threads=2) for name in ("Mix", "Work")]
        assert mix is not None and work is not None
        ThreadLimits.set(outer, 1)
        try:
            assert isinstance(NetOperations.waiting(inner), ThreadWaiting)
            assert await asyncio.to_thread(abandoned.begun.wait, 5), "Work never began"
            source.move_on(6 * SECOND)
            await NetOperations.catch_up(outer)
            assert work.outcome is not None and work.outcome.kind == "timed_out"
            assert NetOperations.waiting(inner) is None
        finally:
            held.gate.set()
            abandoned.gate.set()
        await NetOperations.wait(outer, [mix])
        for record in AbandonedFunctions.in_tree(outer):
            await AbandonedFunctions.returned(record)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_whose_thread_is_given_back_as_it_ends_goes_on(
    mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    """``Mix``'s function returns once the run's round has found no thread for ``Ring``,
    before the run says what it waits for: nothing waits, so the run goes on and launches it."""
    source, held, returned = Listened(NINE), Held(), threading.Event()
    outer, inner = house("an untimed transition", held, source, False)
    first, came_back = Waits.first, Flights._returned

    def noting(*arguments: Any) -> None:
        came_back(*arguments)
        returned.set()

    def given_back(*arguments: Any, **more: Any) -> Any:
        held.gate.set()
        assert returned.wait(5)
        return first(*arguments, **more)

    monkeypatch.setattr(Flights, "_returned", staticmethod(noting))

    async def go() -> None:
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        monkeypatch.setattr(Waits, "first", staticmethod(given_back))
        summary = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
        assert (summary.quiesced, summary.waiting) == (True, None) and tokens(inner, "Paid") == [7]

    asyncio.run(go())


def taking(held: Held) -> Any:
    def work(job: int) -> None:
        held.function(job)

    return work


def nothing(x: int) -> None:
    return None


def failing(x: int) -> None:
    raise Declined("no")


def test_the_try_due_first_is_named_before_a_transition_in_a_net_deeper_inside():
    """``Oven``'s ``Ring`` waits too, but a run launches the tries due first, and of them
    ``Second``'s, in the net inside ``Oven``, due before ``First``'s."""
    source, held = Listened(NINE), Held()

    def tried(name: str, wait: int) -> list[Any]:
        calls: list[int] = []

        def work(x: int) -> None:
            calls.append(x)
            if len(calls) == 1:
                raise Declined("no")

        return [Place(f"{name} in", int, [1]), Transition(
            name, work, inputs=[Arcs.take("x", f"{name} in")], tries=2, wait_between_tries=Timings.after(wait * SECOND),
        )]

    deep = NetOperations.build(tried("Second", 3), exposed=True)
    outer, inner = house("an untimed transition", held, source, True, *tried("First", 5), SubnetPlace("Shelf", deep))

    async def go() -> None:
        for net, name in ((inner, "First"), (deep, "Second")):
            firing = await NetOperations.fire(net, name)
            assert firing is not None
            await NetOperations.until_returned(outer)
            await NetOperations.catch_up(outer)
            assert firing.between_tries
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        source.move_on(6 * SECOND)
        try:
            waiting = NetOperations.waiting(inner)
            assert isinstance(waiting, ThreadWaiting)
            assert (waiting.transition, waiting.firing, waiting.path) == ("Second", 1, (PathStep("Shelf"),))
            assert waiting.words.startswith("the next try of firing 1 of transition 'Second' waits for a thread: ")
            assert waiting.words.endswith("until it lands (in the net of the subnet place 'Shelf')")
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])

    asyncio.run(go())


def test_a_net_inside_whose_own_firing_has_the_thread_waits_for_none():
    """A run on ``Oven`` would land that firing and go on."""
    source, held = Listened(NINE), Held()
    outer, inner = house("an untimed transition", held, source, False, Place("Ins", int, [1]), Transition(
        "Work", held.function, inputs=[Arcs.take("job", "Ins")], outputs=[Arcs.output("y", "Paid")], real_time_limit=600,
    ))

    async def go() -> None:
        work = await NetOperations.fire(inner, "Work", threads=1)
        assert work is not None
        try:
            assert NetOperations.waiting(inner) is None
        finally:
            held.gate.set()
        await NetOperations.wait(inner, [work])

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("beside", [False, True], ids=["in the loaded net", "in a net beside"])
async def test_the_state_of_a_net_inside_says_which_firing_has_the_thread_from_the_loaded_net(beside: bool):
    """``Mix`` is a firing of the loaded net, or of ``Bench``, a subnet beside ``Oven``:
    its net is said by ``path`` and ``nested_id`` from the loaded net, both left out for
    the loaded net. The loaded net's own state carries no ``waiting``."""
    held = Held()

    @petri_net(name="house")
    def build() -> Net:
        mix = [
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       real_time_limit=600),
        ]
        return NetOperations.build([
            SubnetPlace("Oven", NetOperations.build(oven("an untimed transition"), exposed=True)),
            *([SubnetPlace("Bench", NetOperations.build(mix, exposed=True))] if beside else mix),
        ], exposed=True)

    h = Harness(build, real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "house", "params": {}, "threads": 1, "clock": STILL}))[-1]
    loaded = h.owner._loaded.outer.net
    whose = loaded.place_named("Bench").subnet if beside else loaded
    mix = await NetOperations.fire(whose, "Mix")
    assert mix is not None
    try:
        state = result(await h.send("get_state", {"path": [{"place": "Oven"}]}))
        nested = str(loaded.place_named("Oven").subnet.net_id)
        named = f"the net with nested_id {whose.net_id}" if beside else "net 'house'"
        assert state["waiting"] == {
            "kind": "thread", "transition": "Ring", "path": [{"place": "Oven"}], "nested_id": nested,
            "words": f"transition 'Ring' waits for a thread: firing 1 of transition 'Mix' of {named} has one, until it "
                     f"lands",
            "holder": {"firing": 1, "transition": "Mix", "state": "in_flight",
                       **({"path": [{"place": "Bench"}], "nested_id": str(whose.net_id)} if beside else {})},
        }
        assert "waiting" not in result(await h.send("get_state"))
    finally:
        held.gate.set()
    await NetOperations.wait(whose, [mix])
