"""A call that can launch first lands every result that has come back, and tells every
return, anywhere in the tree of nets it is in, from the outermost net down, and only
then judges the thread limit (``rules/firing.md`` 2, 15): a ``fire``, by name or the
net's choice, a ``step``, a ``launch``, a ``catch_up``, a ``cancel`` and a ``wait``, on
any net of the tree; a run's round in either mode; and the runner's requests that reach
them. So nothing is refused, and nothing waits, for a thread that a result already back
holds. The landing is told before anything the call launches.

Transition functions wait at gates the test opens. That a function has returned and is
not landed is made certain by ``NetOperations.until_returned``, which lands nothing,
and by a runner's wake the test holds; no test waits by time."""

import asyncio
import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs,
    Clock,
    ControlSpec,
    ExecutionMode,
    Fire,
    Firing,
    Landed,
    Launched,
    Nested,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    Transition,
    TryFailed,
    TryLaunched,
    petri_net,
)
from petritype.core.firings import Flights
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, counted, double
from tests.test_runner_owner import Harness, result

construct = NetOperations.build
UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
WHERE = pytest.mark.parametrize("where", ["subnet", "token", "two levels down"])
# Where the function that holds the one thread has returned: in the net inside, for a
# call on the outermost net, or in the outermost net, for a call on the net inside.
RETURNED_IN = pytest.mark.parametrize("returned_in", ["inside", "outermost"])


def inner_net(gates: Gates, retry: tuple[int, ...] = (), **work: Any) -> Net:
    """``In -(Work)-> Out``, ``Work`` on a thread at ``gates``, declaring ``work``;
    ``Hold``, on a thread, which waits for its launch, from ``Held``; and ``Again``, on a
    thread at ``gates``, of two tries, from ``Retry``."""
    return construct([
        Place("In", int, [1]), Place("Out", int), Place("Held", int, [3]), Place("Retry", int, list(retry)),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **work),
        Transition("Hold", double, inputs=[Arcs.take("x", "Held")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
        Transition("Again", gates.function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", "Out")],
                   tries=2),
    ], exposed=True, record_events=True)


def around(
    where: str, inner: Net, gates: Gates, retry: tuple[int, ...] = (), clock: Optional[Clock] = None, **own: Any,
) -> Net:
    """The outermost net of ``inner``'s tree, on ``clock``, else one that stands still:
    ``Own``, on a thread at ``gates``, from ``Jobs``, declaring ``own``; ``Booked``, on a
    thread, which waits for its launch, from ``Bookings``; ``Again``, on a thread at
    ``gates``, of two tries, from ``Retry``; and ``inner`` in a subnet place, in a
    token, or in a subnet place of a net in a token."""
    holds: Place | SubnetPlace
    if where == "subnet":
        holds = SubnetPlace("Room", inner)
    elif where == "token":
        holds = Place("Desks", Net, [inner], nested=True)
    else:
        holds = Place("Desks", Net, [construct([SubnetPlace("Room", inner)], exposed=True)], nested=True)
    return construct([
        holds, Place("Jobs", int, [5]), Place("Done", int), Place("Bookings", int, [7]), Place("Retry", int, list(retry)),
        Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")], **own),
        Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                   waits_for_launch=True),
        Transition("Again", gates.function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", "Done")],
                   tries=2),
    ], exposed=True, record_events=True, clock=clock if clock is not None else Clock.simulated(NINE))


def moments(outer: Net) -> list[tuple[str, str]]:
    """The launches, landings and tries drained from ``outer``'s log, its own and the
    nets' inside it, by kind and transition, in the order they happened."""
    found = []
    for event in outer.drain_events():
        while isinstance(event, Nested):
            event = event.event
        if isinstance(event, (Launched, Landed, TryFailed, TryLaunched)):
            found.append((type(event).__name__, event.transition))
    return found


async def holding(returned_in: str, inner: Net, outer: Net, gates: Gates) -> Firing:
    """Launch the function that holds the one thread, ``Work`` inside or ``Own`` in the
    outermost net, and let it return; it is not landed."""
    if returned_in == "inside":
        holder = await NetOperations.fire(inner, "Work", threads=1)
        gates.open[1].set()
    else:
        holder = await NetOperations.fire(outer, "Own", threads=1)
        gates.open[5].set()
    assert holder is not None
    await NetOperations.until_returned(outer)
    assert holder.outcome is None and counted(outer) == {1: 1}, "returned, not landed: it holds the one thread"
    return holder


@WHERE
@RETURNED_IN
@pytest.mark.parametrize("call", ["fire by name", "fire", "step", "launch"])
@pytest.mark.asyncio
async def test_a_fire_a_step_and_a_launch_land_a_result_anywhere_in_the_tree_before_they_judge_the_thread_limit(
    where, returned_in, call,
):
    """With one thread, held by a function that has returned and is not landed, in
    another net of the tree: a fire by name, the net's choice, a step and the launch of
    a reservation land it, told first, and launch on the thread it gave back, on the
    outermost net for a result inside and on the net inside for one in the outermost
    net."""
    gates = Gates(1, 5)
    inner = inner_net(gates)
    outer = around(where, inner, gates)
    for net, reservation in ((outer, "Booked"), (inner, "Hold")):
        reserved = await NetOperations.fire(net, reservation, threads=1)
        assert reserved is not None and reserved.reserved
    holder = await holding(returned_in, inner, outer, gates)
    called, name, reservation = (outer, "Own", "Booked") if returned_in == "inside" else (inner, "Work", "Hold")
    outer.drain_events()
    launched: Optional[Firing]
    if call == "fire by name":
        launched = await NetOperations.fire(called, name, threads=1)
    elif call == "fire":
        launched = await NetOperations.fire(called, threads=1)
    elif call == "step":
        launched = next(iter(await NetOperations.step(called, threads=1)), None)
    else:
        launched = await NetOperations.launch(called, reservation, threads=1)
    assert holder.outcome is not None and holder.outcome.landed, "the call landed it"
    assert launched is not None and launched.transition == (reservation if call == "launch" else name)
    assert moments(outer)[:2] == [("Landed", holder.transition), ("Launched", launched.transition)]
    assert counted(outer) == {1: 1}, "what it launched holds the thread"
    gates.open[1].set()
    gates.open[5].set()
    [outcome] = await NetOperations.wait(called, [launched])
    assert outcome is not None and outcome.landed and counted(outer) == {}


@WHERE
@RETURNED_IN
@pytest.mark.parametrize("call", ["catch_up", "cancel", "wait"])
@pytest.mark.asyncio
async def test_a_catch_up_a_cancel_and_a_wait_land_anywhere_in_the_tree_before_they_launch_a_try_due(
    where, returned_in, call,
):
    """With one thread, held by a function that has returned and is not landed, in
    another net of the tree, the next try of ``Again`` is due in the net called. A
    catch-up, the cancel of a reservation and a wait there land that result, told first,
    and launch the try on the thread it gave back."""
    gates = Gates(1, 2, 4, 5, fails=(2, 4))
    gates.open[2].set()
    gates.open[4].set()
    inner = inner_net(gates, retry=(2,) if returned_in == "outermost" else ())
    outer = around(where, inner, gates, retry=(4,) if returned_in == "inside" else ())
    called, reservation = (outer, "Booked") if returned_in == "inside" else (inner, "Hold")
    reserved = await NetOperations.fire(called, reservation, threads=1)
    again = await NetOperations.fire(called, "Again", threads=1)
    assert reserved is not None and reserved.reserved and again is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(called)
    assert again.between_tries, "its first call raised"
    holder = await holding(returned_in, inner, outer, gates)
    NetOperations.advance(outer, by=datetime.timedelta(seconds=1))
    assert again.between_tries and again.next_try_at is not None and again.next_try_at <= NetOperations.now(outer)
    outer.drain_events()
    if call == "catch_up":
        await NetOperations.catch_up(called)
    elif call == "cancel":
        cancelled = await NetOperations.cancel(called, reservation)
        assert cancelled.outcome is not None and cancelled.outcome.kind == "cancelled"
    else:
        [outcome] = await NetOperations.wait(called, [again])
        assert outcome is not None and outcome.landed, "the wait launched the try and waited for it"
    assert holder.outcome is not None and holder.outcome.landed, "the call landed it"
    assert moments(outer)[:2] == [("Landed", holder.transition), ("TryLaunched", "Again")]
    await NetOperations.wait(called, [again])
    assert again.outcome is not None and again.outcome.landed and again.try_number == 2
    assert counted(outer) == {}


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@RETURNED_IN
@pytest.mark.asyncio
async def test_a_run_s_round_lands_anywhere_in_the_tree_before_it_judges_the_thread_limit(mode, returned_in):
    """With one thread, held by a function that has returned and is not landed, in
    another net of the tree, a strict run given a ``Fire`` of a transition on a thread
    lands that result in its first round, told first, and launches the ``Fire`` on the
    thread it gave back: a run on the outermost net with the result inside, and a run
    on the net inside with the result in the outermost net, which the run's tree does
    not reach otherwise."""
    gates = Gates(1, 5)
    inner = inner_net(gates)
    outer = around("subnet", inner, gates)
    holder = await holding(returned_in, inner, outer, gates)
    net, name = (outer, "Own") if returned_in == "inside" else (inner, "Work")
    gates.open[1].set()
    gates.open[5].set()
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(Fire(name))
    outer.drain_events()
    ctx = RunContext(net=net, mode=mode, threads=1, strict=True, inbox=inbox)
    await asyncio.wait_for(Runner.run(ctx), 5)
    assert holder.outcome is not None and holder.outcome.landed, "the round landed it"
    assert moments(outer)[:2] == [("Landed", holder.transition), ("Launched", name)]
    assert counted(outer) == {}


# --- the runner -----------------------------------------------------------------------------------


def room_and_jobs(gates: Gates):
    """The loaded net: ``Own``, on a thread at ``gates``, from ``Jobs``, which the
    control ``go`` fires; ``Booked``, on a thread, which waits for its launch; and a
    subnet at ``Room`` whose ``Work``, on a thread at ``gates``, the net's choice
    launches first, the place's stepping rule being inner first, and whose ``Hold``,
    on a thread, waits for its launch."""

    @petri_net(name="room-and-jobs", controls={"go": ControlSpec.fire("Own", "Go")})
    def room() -> Net:
        inner = construct([
            Place("In", int, [1]), Place("Out", int), Place("Held", int, [3]),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Hold", double, inputs=[Arcs.take("x", "Held")], outputs=[Arcs.output("y", "Out")],
                       waits_for_launch=True),
        ], exposed=True)
        return construct([
            SubnetPlace("Room", inner), Place("Jobs", int, [5]), Place("Done", int), Place("Bookings", int, [7]),
            Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
            Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                       waits_for_launch=True),
        ], exposed=True)

    return room


def told_moments(lines: list[dict]) -> list[tuple[str, str]]:
    """The ``launched`` and ``landed`` the lines tell, the loaded net's and the nets'
    inside it, by kind and transition, in order."""
    found = []
    for line in lines:
        method, params = line.get("method"), line.get("params") or {}
        if method == "nested":
            method, params = params["event"]["method"], params["event"]["params"]
        if method in ("launched", "landed"):
            found.append((method, params["transition"]))
    return found


ROOM = [{"place": "Room"}]


@pytest.mark.parametrize("request_", [
    ("fire", {"transition": "Own"}, "Own"),
    ("fire", {}, "Own"),
    ("step", {}, "Own"),
    ("launch", {"transition": "Booked"}, "Booked"),
    ("press", {"control": "go"}, "Own"),
    ("start", {}, "Own"),
    ("launch", {"transition": "Hold", "path": ROOM}, "Hold"),
])
@pytest.mark.asyncio
async def test_the_runner_s_requests_land_across_the_tree_before_they_judge_the_thread_limit(request_):
    """Loaded with one thread, held by a function that has returned while the runner's
    wake is held, in another net of the tree than the one a request launches in:
    ``Work``, in the subnet, for a ``fire``, by name or the net's choice, a ``step``, a
    ``launch``, a press of a control that fires and a ``start`` in the loaded net; and
    ``Own``, in the loaded net, for a ``launch`` in the subnet. Each lands it, its
    ``landed`` told first, and launches on the thread it gave back; none is refused
    ``waiting_for_thread``. What it launches lands by the one wake then handed out."""
    method, params, name = request_
    gates = Gates(1, 5)
    h = Harness(room_and_jobs(gates))
    await h.loaded("room-and-jobs", threads=1)
    lines = await h.send("fire", {}, land=False)
    assert told_moments(lines) == [("launched", "Work")], "the net's choice, inside first"
    wake = h.pending.pop(0)
    assert result(await h.send("fire", {}, land=False))["reserved"][0]["transition"] == "Hold"
    assert result(await h.send("fire", {"transition": "Booked"}, land=False))["reserved"][0]["transition"] == "Booked"
    gates.open[1].set()
    holder = "Work"
    if "path" in params:
        h.pending.insert(0, wake)
        await h.land()  # Work lands
        assert told_moments(await h.send("fire", {"transition": "Own"}, land=False)) == [("launched", "Own")]
        wake = h.pending.pop(0)
        gates.open[5].set()
        holder = "Own"
    await wake.coroutine  # the holder has returned; its landing waits for the wake the test holds
    gates.open[5].set()
    lines = await h.send(method, params, land=False)
    assert "error" not in lines[-1], lines[-1]
    assert told_moments(lines)[:2] == [("landed", holder), ("launched", name)], lines
    assert len(h.pending) == 1, "the wake for the holder has come, so what the request launched is given its own"
    assert ("landed", name) in told_moments(await h.land())


# --- a turn inside that another call has landed ---------------------------------------------------


async def ten_times(x: int) -> int:
    """It takes a few turns of the loop, so that a concurrent run waits for it."""
    for _ in range(5):
        await asyncio.sleep(0)
    return x * 10


@pytest.mark.parametrize("by", ["sequential run", "concurrent run", "fire"])
@pytest.mark.parametrize("lands", ["outermost", "inside"])
@pytest.mark.asyncio
async def test_a_firing_inside_that_another_call_landed_meanwhile_lands_no_more(by, lands, monkeypatch):
    """A turn that falls to the subnet, a sequential run's or a fire's that names nothing,
    waits for its firing's transition function to end, and a concurrent run whose round
    changed nothing for any in its tree. Meanwhile the program's catch-up, on the
    net around or on the subnet, lands it, as every call that lands may anywhere in its
    tree. The turn, or the run, lands it no more: it lands once, its result placed once."""
    inner = construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", ten_times, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True, record_events=True)
    outer = construct([SubnetPlace("Room", inner)], exposed=True)
    waits = "until_any_returns_or_starts" if by == "concurrent run" else "function_ended"
    original = getattr(Flights, waits)
    meanwhile: list[Firing] = []

    async def ended(*args, **kwargs) -> None:
        flights = list(inner._live.values())
        await original(*args, **kwargs)
        if not meanwhile:
            meanwhile.extend(flight.handle for flight in flights)
            await NetOperations.catch_up(outer if lands == "outermost" else inner)  # the program's call

    monkeypatch.setattr(Flights, waits, staticmethod(ended))
    if by == "fire":
        fired = await NetOperations.fire(outer)
        assert fired is not None and fired.outcome is not None and fired.outcome.landed
    else:
        mode = ExecutionMode.SEQUENTIAL if by == "sequential run" else ExecutionMode.CONCURRENT
        summary = await asyncio.wait_for(Runner.run(RunContext(net=outer, mode=mode)), 5)
        assert summary.quiesced and summary.counts.landed == 1
    [firing] = meanwhile
    assert firing.outcome is not None and firing.outcome.landed
    assert inner.place("Out").tokens == [10], "placed once"
    assert [type(event).__name__ for event in inner.drain_events()] == ["Launched", "Landed"]
