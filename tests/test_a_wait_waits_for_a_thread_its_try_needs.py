"""A wait for a firing between tries, whose next try is due and cannot launch for want
of a thread, goes on waiting until the thread is given back, on a clock that stands
still as on one that moves, and itself lands what held the thread, anywhere in the
tree (``rules/firing.md`` 2, 27): then the try launches and the wait answers with the
firing's end. It never waits where nothing can give the thread back: a function that
holds it runs out of its real-time limit at the latest, and its abandonment then ends
the wait with ``FunctionStillRunningError``, or, where its transition is switched off
when it fails, is waited for until it returns (rule 19).

Transition functions wait at gates the test opens; time moves only by ``advance`` and
by a source of real time moved by hand. That the wait waits is known from the wait it
enters (``Flights.until_any_returns``), not from time."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs,
    Clock,
    FunctionStillRunningError,
    ManualTime,
    Net,
    NetOperations,
    Place,
    Port,
    SubnetPlace,
    Transition,
)
from petritype.core.firings import Flights
from tests.test_a_call_lands_across_its_tree_before_it_judges_the_thread_limit import (
    NINE,
    RETURNED_IN,
    WHERE,
    around,
    inner_net,
    moments,
)
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, counted, double

construct = NetOperations.build

SECOND = datetime.timedelta(seconds=1)
CLOCK = pytest.mark.parametrize("clock", ["still", "moving"])


class Begun(Gates):
    """``Gates`` that say when a call has begun, at the gate of its token (``began``)."""

    def __init__(self, *tokens: int, fails: tuple[int, ...] = ()) -> None:
        super().__init__(*tokens, fails=fails)
        self.began = {token: threading.Event() for token in tokens}

    def function(self, x: int) -> int:
        self.began[x].set()
        return super().function(x)


def entering(monkeypatch) -> asyncio.Event:
    """An event set each time a wait at a transition function's return begins
    (``Flights.until_any_returns``), which a wait of the net enters when it has
    nothing to do but wait."""
    entered = asyncio.Event()
    original = Flights.until_any_returns

    async def marked(flights, also=()):
        entered.set()
        return await original(flights, also)

    monkeypatch.setattr(Flights, "until_any_returns", staticmethod(marked))
    return entered


async def waits(task: asyncio.Future, entered: asyncio.Event) -> None:
    """``task`` has gone on to wait, not answered."""
    entered.clear()
    marker = asyncio.ensure_future(entered.wait())
    await asyncio.wait({task, marker}, return_when=asyncio.FIRST_COMPLETED)
    marker.cancel()
    assert not task.done(), f"the wait answered at once: {task.result() if not task.cancelled() else None}"


async def due_held(
    where: str, returned_in: str, clock: str, gates: Gates, *, work: Optional[dict] = None,
    source: Optional[ManualTime] = None,
) -> tuple[Net, Net, Net, Any, Any]:
    """With one thread: ``Again`` in the net called (the outermost net for a holder
    inside, the net inside for a holder in the outermost net) fails its first try and
    its next is due, while the holder, ``Work`` inside or ``Own`` in the outermost net,
    runs on the one thread, not returned. Hands back the outermost net, the net inside,
    the net called, ``Again``'s firing and the holder's."""
    source = source or ManualTime(NINE)
    on = Clock.simulated(NINE, source=source) if clock == "still" else Clock.simulated(NINE, rate=1, source=source)
    inner = inner_net(gates, retry=(2,) if returned_in == "outermost" else (), **(work or {}))
    outer = around(where, inner, gates, retry=(4,) if returned_in == "inside" else (), clock=on, **(work or {}))
    called = outer if returned_in == "inside" else inner
    again = await NetOperations.fire(called, "Again", threads=1)
    assert again is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(called)
    assert again.between_tries, "its first call raised"
    if returned_in == "inside":
        holder = await NetOperations.fire(inner, "Work", threads=1)
    else:
        holder = await NetOperations.fire(outer, "Own", threads=1)
    assert holder is not None and counted(outer) == {1: 1}
    if clock == "still":
        NetOperations.advance(outer, by=SECOND)
    else:
        source.move_on(SECOND)
    assert again.next_try_at is not None and again.next_try_at <= NetOperations.now(outer), "its try is due"
    return outer, inner, called, again, holder


@WHERE
@RETURNED_IN
@CLOCK
@pytest.mark.asyncio
async def test_a_wait_whose_due_try_waits_for_a_thread_waits_until_it_is_given_back(
    where, returned_in, clock, monkeypatch,
):
    """With one thread, held by a function in another net of the tree that runs on, a
    wait for ``Again``, between tries and due, waits. Once the function returns, the
    wait lands it, told first, launches the try on the thread it gave back, and
    answers with ``Again`` landed."""
    gates = Gates(1, 2, 4, 5, fails=(2, 4))
    gates.open[2].set()
    gates.open[4].set()
    outer, _inner, called, again, holder = await due_held(where, returned_in, clock, gates)
    entered = entering(monkeypatch)
    outer.drain_events()
    wait = asyncio.ensure_future(NetOperations.wait(called, [again]))
    await waits(wait, entered)
    assert again.between_tries and holder.outcome is None and counted(outer) == {1: 1}
    gates.open[1 if returned_in == "inside" else 5].set()
    [outcome] = await asyncio.wait_for(wait, 5)
    assert outcome is not None and outcome.landed and again.try_number == 2
    assert holder.outcome is not None and holder.outcome.landed, "the wait landed what held the thread"
    assert moments(outer)[:3] == [("Landed", holder.transition), ("TryLaunched", "Again"), ("Landed", "Again")]
    assert counted(outer) == {}


@RETURNED_IN
@pytest.mark.parametrize("switched_off", [False, True], ids=["ends the wait", "waited for"])
@pytest.mark.asyncio
async def test_a_wait_for_a_thread_ends_at_the_limit_of_the_function_that_holds_it(
    returned_in, switched_off, monkeypatch,
):
    """With one thread, held by a function in another net of the tree whose real-time
    limit is 5 s, a wait for ``Again``, between tries and due, waits, and wakes as the
    limit passes: the function is abandoned, and nothing launches while it runs. Where
    its transition is not switched off when it fails, the wait ends with
    ``FunctionStillRunningError`` naming it; where it is, the wait waits for its
    return, and then launches the try and answers with ``Again`` landed."""
    source = ManualTime(NINE)
    gates = Begun(1, 2, 4, 5, fails=(2, 4))
    gates.open[2].set()
    gates.open[4].set()
    work = {"real_time_limit": 5, **({"switched_off_when_failed": True} if switched_off else {})}
    outer, _inner, called, again, holder = await due_held(
        "subnet", returned_in, "still", gates, work=work, source=source,
    )
    began = gates.began[1 if returned_in == "inside" else 5]
    assert await asyncio.to_thread(began.wait, 5), "the function that holds the thread has begun, so runs on"
    entered = entering(monkeypatch)
    wait = asyncio.ensure_future(NetOperations.wait(called, [again]))
    await waits(wait, entered)
    source.move_on(6 * SECOND)
    if not switched_off:
        with pytest.raises(FunctionStillRunningError) as still:
            await asyncio.wait_for(wait, 5)
        assert [name for name, _firing in still.value.firings] == [holder.transition]
        assert holder.outcome is not None and holder.outcome.kind == "timed_out" and again.between_tries
        gates.open[1 if returned_in == "inside" else 5].set()
        await NetOperations.until_returned(outer)
        [outcome] = await NetOperations.wait(called, [again])
    else:
        await waits(wait, entered)
        assert holder.outcome is not None and holder.outcome.kind == "timed_out" and again.between_tries
        gates.open[1 if returned_in == "inside" else 5].set()
        [outcome] = await asyncio.wait_for(wait, 5)
    assert outcome is not None and outcome.landed and again.try_number == 2
    assert counted(outer) == {}


@RETURNED_IN
@pytest.mark.asyncio
async def test_a_wait_whose_due_try_waits_for_its_transition_to_be_switched_on_answers_at_once(returned_in):
    """With one thread, held by a function in another net of the tree that runs on,
    ``Again``'s try is due and its transition is switched off: no thread would launch
    it, so a wait on a clock that stands still waits for nothing and answers with the
    firing between tries."""
    gates = Gates(1, 2, 4, 5, fails=(2, 4))
    gates.open[2].set()
    gates.open[4].set()
    outer, inner, called, again, holder = await due_held("subnet", returned_in, "still", gates)
    NetOperations.switch_off(called, "Again")
    assert await asyncio.wait_for(NetOperations.wait(called, [again]), 5) == [None]
    assert again.between_tries and holder.outcome is None and counted(outer) == {1: 1}
    gates.open[1 if returned_in == "inside" else 5].set()
    await NetOperations.wait(outer if returned_in == "outermost" else inner, [holder])
    NetOperations.switch_on(called, "Again")
    [outcome] = await NetOperations.wait(called, [again])
    assert outcome is not None and outcome.landed and counted(outer) == {}


@pytest.mark.asyncio
async def test_a_wait_whose_due_try_is_held_at_a_port_answers_at_once():
    """With one thread, held by ``Own`` in the net around, which runs on, ``Again``'s try
    is due in the subnet, which a reservation of ``Enter``, with an arc on its port,
    holds still: the try waits for that hold, not for a thread alone, so a wait on the
    subnet on a clock that stands still answers with the firing between tries."""
    gates = Gates(2, 5, fails=(2,))
    gates.open[2].set()
    inner = construct([
        Place("Dock", int, port=True), Place("Retry", int, [2]), Place("Out", int),
        Transition("Again", gates.function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", "Out")],
                   tries=2),
    ], exposed=True)
    outer = construct([
        SubnetPlace("Room", inner), Place("Door", int, [7]), Place("Jobs", int, [5]), Place("Done", int),
        Transition("Enter", double, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", Port("Room", "Dock"))],
                   waits_for_launch=True),
        Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True, clock=Clock.simulated(NINE))
    again = await NetOperations.fire(inner, "Again", threads=1)
    assert again is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(inner)
    assert again.between_tries, "its first call raised"
    own = await NetOperations.fire(outer, "Own", threads=1)
    enter = await NetOperations.fire(outer, "Enter", threads=1)
    assert own is not None and enter is not None and enter.reserved and counted(outer) == {1: 1}
    NetOperations.advance(outer, by=SECOND)
    assert await asyncio.wait_for(NetOperations.wait(inner, [again]), 5) == [None]
    assert again.between_tries and own.outcome is None
    gates.open[5].set()
    await NetOperations.wait(outer, [own])
    await NetOperations.cancel(outer, "Enter")
    [outcome] = await NetOperations.wait(inner, [again])
    assert outcome is not None and outcome.landed and counted(outer) == {}
