"""A run launches a try that comes due in the net of a passive place
(rules/firing.md 27, rules/nets-inside-nets.md 22). A retry is the same firing
carrying on, as its landing is: a run launches a due try wherever it lands it, the
nets of passive places included, at any depth, and fires nothing new there. The try
waits, due, while rule 27 says so: its transition switched off, no thread free for it,
a function abandoned in the tree, or its net held still. A run sleeps to its due
instant, and neither ends at rest nor says it does while one is due there or still to
come due. A run that ends before it, at rest on a clock that stands still or at the
instant it was given, says it waits for the clock and what is first due, and when, as
``next_due`` says: the next try or the deadline of the firing between tries, whichever
its transition lets come first, said as the Rust library says it, and where the firing
is; where that is the deadline of a firing held by its switch it says so, as it does
for one with no deadline.

``Till`` is the net of the tries' examples: ``Charge`` takes an order from ``Orders``
and puts it in ``Paid``, two tries a second apart. The program fires it by name on the
net inside, and its first try fails. No test sleeps: clocks stand still or read a
source moved by hand, and transition functions wait on gates."""

import asyncio
import datetime
import threading
from typing import Any, Callable

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ExecutionMode, Landed, ManualTime, Net, NetOperations, Place, RunContext, Runner,
    SubnetPlace, Timings, Transition, TransitionFailedError,
)
from petritype.core.net_components import Firable

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]
SHAPES = ["passive subnet", "passive place of nets", "inside a net in a passive place", "in a passive place inside"]


class Declined(Exception):
    """The card was declined."""


class Script:
    """``Charge``'s function: each call does what the script says next, ``"fail"``
    raising ``Declined`` and anything else charging the order; past its end it
    charges. Notes what each call was handed."""

    def __init__(self, *steps: str) -> None:
        self.steps = list(steps)
        self.handed: list[Any] = []

    def __call__(self, order: int) -> int:
        self.handed.append(order)
        step = self.steps.pop(0) if self.steps else "charge"
        if step == "fail":
            raise Declined(f"declined, call {len(self.handed)}")
        return order


class Gate:
    """A transition function on a thread that waits until the test opens the gate,
    then hands back what it took."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def __call__(self, job: int) -> int:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return job


def till(
    function: Callable[..., Any], *, inline: bool = True, wait: datetime.timedelta = SECOND, **charge: Any,
) -> Net:
    """``Till``: ``Charge`` takes one order from ``Orders``, which holds 7 and 8, and
    puts it in ``Paid``, two tries ``wait`` apart, declaring ``charge`` besides."""
    return NetOperations.build([
        Place("Orders", int, [7, 8]), Place("Paid", int),
        Transition(
            "Charge", function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
            inline=inline, tries=2, wait_between_tries=Timings.after(wait), **charge,
        ),
    ], exposed=True)


def placed(inner: Net, shape: str, clock: Clock, *more: Any) -> Net:
    """The net around ``inner``, on ``clock``, with ``more`` places and transitions of
    its own: ``inner`` in a passive subnet place, in a passive place of nets, in a
    place of a net that sits in a passive place, or in a passive place of a net that
    sits in a place the step enters."""
    if shape == "passive subnet":
        held: list[Any] = [SubnetPlace("Till", inner, stepping="passive")]
    elif shape == "passive place of nets":
        held = [Place("Tills", Net, [inner], nested=True, stepping="passive")]
    elif shape == "inside a net in a passive place":
        shop = NetOperations.build([Place("Tills", Net, [inner], nested=True)], exposed=True)
        held = [Place("Shops", Net, [shop], nested=True, stepping="passive")]
    else:
        shop = NetOperations.build([Place("Tills", Net, [inner], nested=True, stepping="passive")], exposed=True)
        held = [Place("Shops", Net, [shop], nested=True)]
    return NetOperations.build([*held, *more], clock=clock, exposed=True)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


async def failed_once(inner: Net, on_a_thread: bool = False) -> Any:
    """``Charge`` fired by name on ``inner``: its first try fails, and it waits between
    tries. A transition function on a thread is waited for, on a clock that stands
    still, where the wait answers with the firing between tries."""
    firing = await NetOperations.fire(inner, "Charge", wait=on_a_thread)
    assert firing is not None and firing.between_tries and firing.try_number == 1
    return firing


def landed_second(firing: Any, inner: Net, script: Script) -> None:
    """The firing's second try landed: one order paid, the other untouched, since the
    run fires nothing new in the net."""
    assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 2
    assert tokens(inner, "Paid") == [7] and script.handed == [7, 7]
    assert tokens(inner, "Orders") == [8], "the run fires nothing new in the passive net"


async def turns() -> None:
    """Let a run that goes beside the test take every turn it can."""
    for _ in range(100):
        await asyncio.sleep(0)


# --- the run launches it and lands it -------------------------------------------------------------------


@pytest.mark.parametrize("on_a_thread", [False, True], ids=["inline", "on a thread"])
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("mode", MODES)
def test_a_run_launches_a_try_in_a_net_no_step_enters(mode: ExecutionMode, shape: str, on_a_thread: bool):
    script = Script("fail")
    inner = till(script, inline=not on_a_thread)
    outer = placed(inner, shape, Clock.simulated(NINE))

    async def go():
        firing = await failed_once(inner, on_a_thread)
        summary = await Runner.run(RunContext(outer, mode=mode), until=NINE + 5 * SECOND)
        landed_second(firing, inner, script)
        assert summary.counts.landed == 1 and summary.counts.launched == 0, "a try is no new launch"
        assert summary.quiesced and summary.waiting is None
        assert NetOperations.now(outer) == NINE + 5 * SECOND

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_on_a_clock_that_stands_still_says_it_waits_for_a_try_due_in_a_passive_net(mode: ExecutionMode):
    script = Script("fail")
    inner = till(script)
    outer = placed(inner, "passive place of nets", Clock.simulated(NINE))

    async def go():
        firing = await failed_once(inner)
        summary = await Runner.run(RunContext(outer, mode=mode))
        assert not summary.quiesced and firing.between_tries
        assert summary.waiting == (
            "waits for the clock: the next try of firing 1 of transition 'Charge' is due at 2026-12-14T09:00:01.000Z "
            "(in the net of token 1 of place 'Tills')"
        )
        assert NetOperations.next_due(outer) == NINE + SECOND
        NetOperations.advance(outer)
        summary = await Runner.run(RunContext(outer, mode=mode))
        landed_second(firing, inner, script)
        assert summary.quiesced and summary.waiting is None and summary.counts.landed == 1

    asyncio.run(go())


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("mode", MODES)
def test_a_run_on_a_clock_that_moves_ends_only_after_a_try_due_in_a_passive_net(mode: ExecutionMode, shape: str):
    source = ManualTime(NINE)
    script = Script("fail")
    inner = till(script)
    outer = placed(inner, shape, Clock.simulated(NINE, rate=1, source=source))

    async def go():
        firing = await failed_once(inner)
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode)))
        await turns()
        assert not run.done() and firing.between_tries, "the run sleeps to the try's due instant"
        source.move_on(SECOND)
        summary = await asyncio.wait_for(run, 5)
        landed_second(firing, inner, script)
        assert summary.quiesced and summary.waiting is None and summary.counts.landed == 1

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_goes_on_until_stopped_launches_a_try_due_in_a_passive_net(mode: ExecutionMode):
    source = ManualTime(NINE)
    script = Script("fail")
    inner = till(script)
    outer = placed(inner, "passive subnet", Clock.simulated(NINE, rate=1, source=source))

    async def go():
        firing = await failed_once(inner)
        landed = asyncio.Event()
        NetOperations.observe(outer, lambda event, _path, _net: landed.set() if isinstance(event, Landed) else None)
        stop = asyncio.Event()
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(outer, mode=mode, stop=stop)))
        await turns()
        assert firing.between_tries and not landed.is_set(), "the run sleeps to the try's due instant"
        source.move_on(SECOND)
        await asyncio.wait_for(landed.wait(), 5)
        stop.set()
        await asyncio.wait_for(run, 5)
        landed_second(firing, inner, script)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_wakes_at_the_deadline_of_a_firing_between_tries_in_a_passive_net(mode: ExecutionMode):
    source = ManualTime(NINE)
    inner = till(Script("fail"), wait=5 * SECOND, net_time_deadline=Timings.after(SECOND))
    outer = placed(inner, "passive place of nets", Clock.simulated(NINE, rate=1, source=source))

    async def go():
        firing = await failed_once(inner)
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode)))
        await turns()
        assert not run.done() and firing.between_tries, "the run sleeps to the firing's deadline"
        source.move_on(SECOND)
        with pytest.raises(TransitionFailedError):
            await asyncio.wait_for(run, 5)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert tokens(inner, "Orders") == [7, 8]

    asyncio.run(go())


# --- what holds the try back still holds it back --------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a_try_in_a_passive_net_waits_while_its_transition_is_switched_off(mode: ExecutionMode):
    script = Script("fail")
    inner = till(script)
    outer = placed(inner, "passive subnet", Clock.simulated(NINE))

    async def go():
        firing = await failed_once(inner)
        NetOperations.switch_off(inner, "Charge")
        NetOperations.advance(outer, by=2 * SECOND)
        summary = await Runner.run(RunContext(outer, mode=mode))
        assert firing.between_tries and script.handed == [7]
        assert not summary.quiesced and summary.waiting == (
            f"firing {firing.id} of transition 'Charge' waits between tries for its transition to be switched on "
            f"(in the net of the subnet place 'Till')"
        )
        NetOperations.switch_on(inner, "Charge")
        summary = await Runner.run(RunContext(outer, mode=mode))
        landed_second(firing, inner, script)
        assert summary.quiesced and summary.counts.landed == 1

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_try_in_a_passive_net_waits_while_no_thread_is_free_for_it(mode: ExecutionMode):
    script = Script("fail")
    inner = till(script, inline=False)
    gate = Gate()
    outer = placed(
        inner, "passive place of nets", Clock.simulated(NINE),
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Busy", gate, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")]),
    )

    async def go():
        firing = await failed_once(inner, on_a_thread=True)
        busy = await NetOperations.fire(outer, "Busy")
        assert busy is not None and gate.entered.wait(5)
        NetOperations.advance(outer)
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode, threads=1)))
        await turns()
        assert not run.done() and firing.between_tries and script.handed == [7], "Busy has the only thread"
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert busy.outcome is not None and busy.outcome.landed
        landed_second(firing, inner, script)
        assert summary.quiesced and summary.counts.landed == 2

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_try_in_a_passive_net_waits_while_a_function_abandoned_in_the_tree_runs(mode: ExecutionMode):
    source = ManualTime(NINE)
    gate = Gate()

    def hang(job: int) -> int:
        source.move_on(2 * SECOND)  # past its real-time limit
        return gate(job)

    script = Script("fail")
    inner = till(script)
    outer = placed(
        inner, "passive subnet", Clock.simulated(NINE, source=source),
        Place("Jobs", int, [1]), Place("Done", int),
        Transition(
            "Hang", hang, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
            real_time_limit=1.0, switched_off_when_failed=True,
        ),
    )

    async def go():
        firing = await failed_once(inner)
        hung = await NetOperations.fire(outer, "Hang")
        assert hung is not None and gate.entered.wait(5)
        await NetOperations.catch_up(outer)
        assert hung.outcome is not None and hung.outcome.kind == "timed_out"
        [record] = AbandonedFunctions.in_tree(outer)
        NetOperations.advance(outer)
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode)))
        await turns()
        assert not run.done() and firing.between_tries and script.handed == [7], "the run waits for the function"
        gate.open.set()
        await AbandonedFunctions.returned(record)
        summary = await asyncio.wait_for(run, 5)
        landed_second(firing, inner, script)
        assert summary.counts.landed == 1

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_try_in_a_passive_net_waits_while_the_net_is_held_still(mode: ExecutionMode):
    script = Script("fail")
    gate = Gate()
    inner = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Jobs", int, [1]), Place("Done", int),
        Transition(
            "Charge", script, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
            inline=True, tries=2, wait_between_tries=Timings.after(SECOND),
        ),
        Transition("Work", gate, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")]),
    ], exposed=True)
    outer = placed(
        inner, "passive place of nets", Clock.simulated(NINE),
        Place("Gone", int),
        Transition("Eat", lambda till: 1, inputs=[Arcs.take("till", "Tills")], outputs=[Arcs.output("gone", "Gone")]),
    )

    async def go():
        firing = await failed_once(inner)
        work = await NetOperations.fire(inner, "Work")
        assert work is not None and gate.entered.wait(5)
        NetOperations.advance(outer)
        assert await NetOperations.fire(outer) is None, "Eat waits for the token Work keeps in use"
        assert Firable.holder(inner) is not None, "the choice holds the net still"
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode)))
        await turns()
        assert not run.done() and firing.between_tries and script.handed == [7], "the held net launches nothing"
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert work.outcome is not None and work.outcome.landed
        assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 2
        assert script.handed == [7, 7] and tokens(outer, "Gone") == [1], "Eat takes the net once its firing lands"
        assert summary.quiesced and summary.counts.landed == 3

    asyncio.run(go())


# --- what a run that ends says it waits for -------------------------------------------------------------


async def ended_with(outer: Net, mode: ExecutionMode, source: ManualTime, moving: bool) -> Any:
    """The summary of a run that ends with a firing between tries left: at rest on a
    clock that stands still, or, on one that moves, at an instant five seconds on, before
    anything is due, the source moved there by hand."""
    if not moving:
        return await Runner.run(RunContext(outer, mode=mode))
    run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=NINE + 5 * SECOND))
    await turns()
    assert not run.done(), "the run sleeps to its instant"
    source.move_on(5 * SECOND)
    return await asyncio.wait_for(run, 5)


# Where each shape's till is, as what a run says of a firing in it names it, innermost first.
WHERE = {
    "its own net": "",
    "passive subnet": " (in the net of the subnet place 'Till')",
    "passive place of nets": " (in the net of token 1 of place 'Tills')",
    "inside a net in a passive place": " (in the net of token 1 of place 'Tills') (in the net of token 1 of place 'Shops')",
    "in a passive place inside": " (in the net of token 1 of place 'Tills') (in the net of token 1 of place 'Shops')",
}
SWITCH = "firing 1 of transition 'Charge' waits between tries for its transition to be switched on"


def till_in(where: str, clock: Clock, **charge: Any) -> tuple[Net, Net]:
    """``Till`` with a first try that fails and a next try 20 seconds after it,
    declaring ``charge`` besides, and the net a run goes through: the till itself, on
    ``clock``, or the net around it in the shape ``where`` names."""
    inner = till(Script("fail"), wait=20 * SECOND, **charge)
    if where == "its own net":
        NetOperations.set_clock(inner, clock)
        return inner, inner
    return inner, placed(inner, where, clock)


@pytest.mark.parametrize("what", ["try", "deadline", "deadline, switched off"])
@pytest.mark.parametrize("where", list(WHERE))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_says_it_waits_for_the_clock_for_the_next_try_or_the_deadline_of_a_firing_between_tries(
    mode: ExecutionMode, moving: bool, where: str, what: str,
):
    """A firing between tries, its next try due 20 seconds on and, but for ``"try"``,
    its deadline 10 seconds on, its transition switched off for ``"deadline, switched
    off"``, in the net run or in a passive place's net. A run that ends before either
    says it waits for the clock for the first of the two its transition lets come, as
    ``next_due`` gives it: the try, or the deadline it would sleep to and fail the
    firing at, and where the firing is. Where that is the deadline of a firing held by
    its switch, it says that too."""
    source = ManualTime(NINE)
    clock = Clock.simulated(NINE, rate=1 if moving else 0, source=source)
    deadline = {} if what == "try" else {"net_time_deadline": Timings.after(10 * SECOND)}
    inner, outer = till_in(where, clock, **deadline)

    async def go() -> None:
        firing = await failed_once(inner)
        if what == "deadline, switched off":
            NetOperations.switch_off(inner, "Charge")
        summary = await ended_with(outer, mode, source, moving)
        assert not summary.quiesced and firing.between_tries and firing.id == 1
        first_due = {
            "try": "the next try of firing 1 of transition 'Charge' is due at 2026-12-14T09:00:20.000Z",
            "deadline": "firing 1 of transition 'Charge' reaches its net_time_deadline at 2026-12-14T09:00:10.000Z",
            "deadline, switched off": f"{SWITCH}, and reaches its net_time_deadline at 2026-12-14T09:00:10.000Z",
        }[what]
        assert summary.waiting == f"waits for the clock: {first_due}{WHERE[where]}"
        assert NetOperations.next_due(outer) == NINE + (20 if what == "try" else 10) * SECOND

    asyncio.run(go())


@pytest.mark.parametrize("where", list(WHERE))
@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_with_a_try_held_by_its_switch_and_no_deadline_says_so_and_where(
    mode: ExecutionMode, where: str,
):
    """A firing between tries whose transition is switched off and that has no
    deadline is due nowhere: a run on a clock that moves ends at once, saying it waits
    for its transition to be switched on, and where it is, and nothing is next due."""
    inner, outer = till_in(where, Clock.simulated(NINE, rate=1, source=ManualTime(NINE)))

    async def go() -> None:
        firing = await failed_once(inner)
        NetOperations.switch_off(inner, "Charge")
        summary = await Runner.run(RunContext(outer, mode=mode))
        assert not summary.quiesced and firing.between_tries and firing.id == 1
        assert summary.waiting == f"{SWITCH}{WHERE[where]}"
        assert NetOperations.next_due(outer) is None

    asyncio.run(go())
