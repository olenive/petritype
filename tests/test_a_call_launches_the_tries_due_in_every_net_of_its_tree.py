"""A call that lands across its tree launches the tries due in every net of that tree,
the nets around the one called and the nets inside, before anything new is chosen: a
``fire``, by name or the net's choice, a ``step``, a ``launch``, a ``catch_up``, a
``cancel`` and a ``wait``, on any net of the tree (``rules/firing.md`` 2, 27). The
earliest due launches first, the tree going by one clock; tries due together launch
from the outermost net down, then by the lower firing id. A run's round and the
runner's wake launch in the same order.

Transition functions are inline, or wait on threads at gates the test opens. That a
function has returned is made certain by ``NetOperations.until_returned``, which lands
nothing, and by a runner's wake the test holds; the clock stands still or reads real
time moved by hand. No test waits by time."""

import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs,
    Clock,
    ExecutionMode,
    Firing,
    Landed,
    Launched,
    ManualTime,
    Nested,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    Timings,
    Transition,
    TryFailed,
    TryLaunched,
    petri_net,
)
from petritype import runtime
from petritype.core.firings import Flights, Launching
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, counted, double
from tests.test_runner_owner import Harness
from firing_helpers import after_its_turn

construct = NetOperations.build
UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
WHERE = pytest.mark.parametrize("where", ["subnet", "token", "two levels down"])
CALLED = pytest.mark.parametrize("called", ["outermost", "inside"])
MODES = pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])


class Calls:
    """An inline transition function that notes the token of each call, in order; the
    first call handed a token in ``fails`` raises."""

    def __init__(self, *fails: int) -> None:
        self.fails = set(fails)
        self.order: list[int] = []

    def function(self, x: int) -> int:
        self.order.append(x)
        if x in self.fails:
            self.fails.discard(x)
            raise ValueError(f"cannot take {x} yet")
        return x * 10


def again(function: Callable[[int], int], wait: int, *, inline: bool, output: str) -> Transition:
    """``Again``, of two tries, ``wait`` seconds between them, from ``Retry``."""
    return Transition(
        "Again", function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", output)], inline=inline,
        tries=2, wait_between_tries=Timings.after(wait * SECOND),
    )


def inner_net(
    function: Callable[[int], int], wait: int = 1, *, inline: bool = True, own: bool = True,
    work: Optional[Callable[[int], int]] = None,
) -> Net:
    """``Again`` from ``Retry`` [2]; with ``own``, ``Own``, inline, from ``Jobs`` [1],
    and ``Hold``, which waits for its launch, from ``Held`` [3]; and, given ``work``,
    ``Work``, on a thread, from ``In`` [1]."""
    return construct([
        Place("Retry", int, [2]), Place("Out", int), Place("Jobs", int, [1] if own else []),
        Place("Held", int, [3] if own else []), Place("In", int, [1] if work else []),
        again(function, wait, inline=inline, output="Out"),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Out")], inline=True),
        Transition("Hold", double, inputs=[Arcs.take("x", "Held")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
        Transition("Work", work or double, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True, record_events=True)


def around(
    where: str, inner: Net, function: Callable[[int], int], wait: int = 1, *, inline: bool = True,
    own: bool = True, clock: Optional[Clock] = None,
) -> Net:
    """The outermost net of ``inner``'s tree, on ``clock``, else one that stands still: ``Again``
    from ``Retry`` [4]; ``Own``, inline, from ``Jobs`` [5], with ``own``; ``Booked``,
    which waits for its launch, from ``Bookings`` [7]; and ``inner`` in a subnet place,
    in a token, or in a subnet place of a net in a token."""
    holds: Place | SubnetPlace
    if where == "subnet":
        holds = SubnetPlace("Room", inner)
    elif where == "token":
        holds = Place("Desks", Net, [inner], nested=True)
    else:
        holds = Place("Desks", Net, [construct([SubnetPlace("Room", inner)], exposed=True)], nested=True)
    return construct([
        holds, Place("Retry", int, [4]), Place("Done", int), Place("Jobs", int, [5] if own else []),
        Place("Bookings", int, [7]),
        again(function, wait, inline=inline, output="Done"),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")], inline=True),
        Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                   waits_for_launch=True),
    ], exposed=True, record_events=True, clock=clock or Clock.simulated(NINE))


def moments(outer: Net) -> list[tuple[str, str, str]]:
    """The launches, landings and tries drained from ``outer``'s log, its own and the
    nets' inside it, by kind, transition and net, in the order they happened."""
    found = []
    for event in outer.drain_events():
        where = "inside" if isinstance(event, Nested) else "outermost"
        while isinstance(event, Nested):
            event = event.event
        if isinstance(event, (Launched, Landed, TryFailed, TryLaunched)):
            found.append((type(event).__name__, event.transition, where))
    return found


def tries_launched(outer: Net) -> list[str]:
    """Where each ``TryLaunched`` drained from ``outer``'s log was told, in order."""
    return [where for kind, _transition, where in moments(outer) if kind == "TryLaunched"]


# --- every call, on any net of the tree ----------------------------------------------------------


@WHERE
@CALLED
@pytest.mark.parametrize("call", ["fire by name", "fire", "step", "launch", "catch_up", "cancel", "wait"])
@pytest.mark.asyncio
async def test_a_call_launches_the_tries_due_in_every_net_of_its_tree_before_anything_new(where, called, call):
    """The first call of ``Again`` raises in the outermost net and in the net inside,
    and their next tries come due together. A fire by name, the net's choice, a step,
    the launch of a reservation, a catch-up, the cancel of a reservation and a wait,
    on the outermost net or on the net inside, launch both tries, the outermost net's
    first, and both land, before the call launches anything of its own."""
    calls = Calls(2, 4)
    inner = inner_net(calls.function)
    outer = around(where, inner, calls.function)
    net, reservation = (outer, "Booked") if called == "outermost" else (inner, "Hold")
    reserved = await NetOperations.fire(net, reservation)
    assert reserved is not None and reserved.reserved
    tries = [await NetOperations.fire(each, "Again") for each in (outer, inner)]
    assert all(each is not None and each.between_tries for each in tries), "each first call raised"
    NetOperations.advance(outer, by=SECOND)
    outer.drain_events()
    calls.order.clear()
    launched: Optional[Firing] = None
    if call == "fire by name":
        launched = await NetOperations.fire(net, "Own")
    elif call == "fire":
        launched = await NetOperations.fire(net)
    elif call == "step":
        launched = next(iter(await NetOperations.step(net)), None)
    elif call == "launch":
        launched = await NetOperations.launch(net, reservation)
    elif call == "catch_up":
        own = tries[0] if called == "outermost" else tries[1]
        assert await NetOperations.catch_up(net) == [own], "it hands back the firings of its own net that ended"
    elif call == "cancel":
        cancelled = await NetOperations.cancel(net, reservation)
        assert cancelled.outcome is not None and cancelled.outcome.kind == "cancelled"
    else:
        own = tries[0] if called == "outermost" else tries[1]
        assert own is not None
        [outcome] = await NetOperations.wait(net, [own])
        assert outcome is not None and outcome.landed
    for each in tries:
        assert each is not None and each.outcome is not None and each.outcome.landed and each.try_number == 2, \
            "the call launched the try due in every net of its tree"
    assert calls.order == [4, 2], "the outermost net's first"
    told = moments(outer)
    assert told[:4] == [
        ("TryLaunched", "Again", "outermost"), ("Landed", "Again", "outermost"),
        ("TryLaunched", "Again", "inside"), ("Landed", "Again", "inside"),
    ]
    if call in ("fire by name", "fire", "step", "launch"):
        assert launched is not None and told[4][0] == "Launched", "anything new is chosen after the tries due"
        if launched.outcome is None:
            await NetOperations.wait(net, [launched])


@CALLED
@pytest.mark.asyncio
async def test_the_log_tells_the_tries_due_in_the_order_they_launch(called):
    """The next try of ``Again``, inline, comes due inside a second before the one in
    the outermost net: a catch-up of either net launches and lands the one inside
    first, and the outermost net's log tells them so."""
    calls, source = Calls(2, 4), ManualTime(NINE)
    inner = inner_net(calls.function, 1, own=False)
    outer = around("token", inner, calls.function, 2, own=False, clock=Clock.simulated(NINE, rate=1, source=source))
    tries = [await NetOperations.fire(each, "Again") for each in (outer, inner)]
    assert all(each is not None and each.between_tries for each in tries)
    source.move_on(2 * SECOND)
    outer.drain_events()
    calls.order.clear()
    await NetOperations.catch_up(outer if called == "outermost" else inner)
    assert calls.order == [2, 4]
    assert moments(outer) == [
        ("TryLaunched", "Again", "inside"), ("Landed", "Again", "inside"),
        ("TryLaunched", "Again", "outermost"), ("Landed", "Again", "outermost"),
    ]


@pytest.mark.asyncio
async def test_the_order_is_judged_afresh_once_a_try_lands_within_the_call():
    """``WorkA`` and ``WorkB`` inside, and ``Peek`` in the outermost net, which reads
    the token that carries the net inside: each fails its first try, their next tries
    due one, three and two seconds on, on a clock that moves. Between tries ``Peek``
    holds the net inside still, so a catch-up finds ``WorkA``'s try, due first,
    waiting; ``Peek``'s launches and lands, letting go of the net, and the order is
    judged afresh: ``WorkA``'s try launches before ``WorkB``'s, in the same call."""
    calls, source = Calls(1, 7, 8), ManualTime(NINE)
    inner = construct([
        Place("A", int, [7]), Place("B", int, [8]), Place("Out", int),
        Transition("WorkA", calls.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")],
                   inline=True, tries=2, wait_between_tries=Timings.after(SECOND)),
        Transition("WorkB", calls.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")],
                   inline=True, tries=2, wait_between_tries=Timings.after(3 * SECOND)),
    ], exposed=True, record_events=True)
    outer = construct([
        Place("Carriers", Net, [inner], nested=True), Place("Seen", int, [1]), Place("Done", int),
        Transition("Peek", lambda c, x: calls.function(x), inputs=[Arcs.read("c", "Carriers"), Arcs.take("x", "Seen")],
                   outputs=[Arcs.output("y", "Done")], inline=True, tries=2,
                   wait_between_tries=Timings.after(2 * SECOND)),
    ], exposed=True, record_events=True, clock=Clock.simulated(NINE, rate=1, source=source))
    tries = [await NetOperations.fire(inner, "WorkA"), await NetOperations.fire(inner, "WorkB"),
             await NetOperations.fire(outer, "Peek")]
    assert all(each is not None and each.between_tries for each in tries)
    source.move_on(3 * SECOND)
    calls.order.clear()
    await NetOperations.catch_up(outer)
    assert calls.order == [1, 7, 8], "Peek, which lets go of the net, then WorkA, due before WorkB"
    assert all(each is not None and each.outcome is not None and each.outcome.landed for each in tries)


# --- the order across the tree -------------------------------------------------------------------


ORDER = pytest.mark.parametrize(("waits", "called", "first"), [
    ((2, 1), "outermost", "inside"),
    ((1, 2), "inside", "outermost"),
    ((1, 1), "inside", "outermost"),
], ids=["due first inside", "due first in the outermost net", "due together"])


async def two_tries_between(
    gates: Gates, source: ManualTime, where: str, waits: tuple[int, int], work: Optional[Callable[[int], int]] = None,
) -> tuple[Net, Net, Firing, Firing]:
    """``Again``, on a thread at ``gates``, waiting ``waits`` seconds, in the outermost
    net and in the net inside, on a clock that reads real time from ``source``, each
    with its first call raised and recorded, with one thread stated. ``Booked`` is
    reserved first in the outermost net, so its ``Again`` has the higher firing id. No
    other transition can fire but ``Work``, given."""
    gates.open[2].set()
    gates.open[4].set()
    inner = inner_net(gates.function, waits[1], inline=False, own=False, work=work)
    outer = around(
        where, inner, gates.function, waits[0], inline=False, own=False,
        clock=Clock.simulated(NINE, rate=1, source=source),
    )
    assert await NetOperations.fire(outer, "Booked", threads=1) is not None
    found = []
    for net in (outer, inner):
        firing = await NetOperations.fire(net, "Again", threads=1)
        assert firing is not None
        await NetOperations.until_returned(outer)
        await NetOperations.catch_up(net)
        assert firing.between_tries, "its first call raised"
        found.append(firing)
    outermost, inside = found
    assert inside.id < outermost.id
    return outer, inner, outermost, inside


@WHERE
@ORDER
@pytest.mark.asyncio
async def test_the_try_due_first_in_the_tree_takes_the_one_thread(where, waits, called, first):
    """With one thread and the next try of ``Again`` due in the outermost net and in
    the net inside, a catch-up of either net launches the one due first, and of two
    due together the outermost net's; the other waits for the thread, and launches
    once the first has landed."""
    gates, source = Gates(2, 4, fails=(2, 4)), ManualTime(NINE)
    outer, inner, outermost, inside = await two_tries_between(gates, source, where, waits)
    source.move_on(2 * SECOND)
    outer.drain_events()
    net = outer if called == "outermost" else inner
    await NetOperations.catch_up(net)
    taken, waiting = (inside, outermost) if first == "inside" else (outermost, inside)
    assert tries_launched(outer) == [first]
    assert not taken.between_tries and waiting.between_tries and counted(outer) == {1: 1}
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(net)
    assert taken.outcome is not None and taken.outcome.landed
    assert tries_launched(outer) == ["outermost" if first == "inside" else "inside"]
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(net)
    assert waiting.outcome is not None and waiting.outcome.landed and counted(outer) == {}


# --- a run's round ------------------------------------------------------------------------------


@WHERE
@MODES
@pytest.mark.asyncio
async def test_a_run_s_round_launches_the_try_due_first_in_its_tree(where, mode):
    """With one thread, the next try of ``Again`` due inside a second before the one in
    the outermost net: a run of the outermost net launches the one inside first, though
    its net is walked later."""
    gates, source = Gates(2, 4, fails=(2, 4)), ManualTime(NINE)
    outer, _inner, outermost, inside = await two_tries_between(gates, source, where, (2, 1))
    source.move_on(2 * SECOND)
    outer.drain_events()
    await Runner.run(RunContext(outer, mode=mode, threads=1))
    assert tries_launched(outer) == ["inside", "outermost"]
    assert all(each.outcome is not None and each.outcome.landed for each in (outermost, inside))


@WHERE
@MODES
@pytest.mark.asyncio
async def test_a_run_s_land_phase_lands_every_net_before_it_launches_a_try_due(where, mode, monkeypatch):
    """With one thread, held by ``Work`` inside, the next try of ``Again`` is due in
    the outermost net a second before the one inside. ``Work`` returns as the run's
    first round chooses, after the round looked at its tries due: its land phase lands
    ``Work`` first, and then the try due first, the outermost net's, takes the thread
    it gave back, though the net inside is walked after it."""
    gates, source = Gates(1, 2, 4, fails=(2, 4)), ManualTime(NINE)
    outer, inner, outermost, inside = await two_tries_between(gates, source, where, (1, 2), work=gates.function)
    work = await NetOperations.fire(inner, "Work", threads=1)
    assert work is not None
    source.move_on(2 * SECOND)
    outer.drain_events()
    returned: list[bool] = []

    async def returns_first(original: Callable, *args: Any, **kwargs: Any) -> Any:
        if not returned:
            returned.append(True)
            assert outermost.between_tries and inside.between_tries, "the tries due wait for the thread Work holds"
            gates.open[1].set()
            await NetOperations.until_returned(outer)
            assert work.outcome is None, "returned, not landed"
        return await original(*args, **kwargs)

    if mode is ExecutionMode.SEQUENTIAL:
        choice = Launching.choice
        monkeypatch.setattr(Launching, "choice", staticmethod(
            lambda *args, **kwargs: returns_first(choice, *args, **kwargs)))
    else:
        launch_new, came, back = runtime._launch_new, Flights._returned, threading.Event()

        def told_back(*args: Any) -> None:
            came(*args)
            back.set()

        def back_first(*args: Any, **kwargs: Any) -> int:
            """The launch phase gives no other task a turn: ``Work``, on its thread, returns in it."""
            if not returned:
                returned.append(True)
                assert outermost.between_tries and inside.between_tries, "the tries due wait for the thread Work holds"
                gates.open[1].set()
                assert back.wait(5) and work.outcome is None, "returned, not landed"
            return launch_new(*args, **kwargs)

        monkeypatch.setattr(Flights, "_returned", staticmethod(told_back))
        monkeypatch.setattr(runtime, "_launch_new", back_first)
    await Runner.run(RunContext(outer, mode=mode, threads=1))
    assert returned
    assert tries_launched(outer) == ["outermost", "inside"]
    assert all(each.outcome is not None and each.outcome.landed for each in (work, outermost, inside))


# --- the runner's wake ---------------------------------------------------------------------------


def two_tills(gates: Gates):
    """The loaded net: ``Again``, on a thread at ``gates``, of two tries two seconds
    apart, from ``Retry``; ``Work``, on a thread at ``gates``; and in a token at
    ``Tills`` a net whose ``Again``, the same but a second apart, has the first turn."""

    @petri_net(name="two-tills")
    def tills() -> Net:
        inner = construct([
            Place("Retry", int, [2]), Place("Out", int),
            again(gates.function, 1, inline=False, output="Out"),
        ])
        return after_its_turn(construct([
            Place("Tills", Net, [inner], nested=True), Place("Retry", int, [4]), Place("WorkIn", int, [5]),
            Place("Done", int),
            again(gates.function, 2, inline=False, output="Done"),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "WorkIn")], outputs=[Arcs.output("y", "Done")]),
        ]))

    return tills


def told_where(lines: list[dict], method: str) -> list[str]:
    """Where each line of ``method`` was told: ``inside`` for one in a ``nested``,
    else ``outermost``."""
    found = []
    for line in lines:
        if line.get("method") == method:
            found.append("outermost")
        elif line.get("method") == "nested" and line["params"]["event"]["method"] == method:
            found.append("inside")
    return found


@pytest.mark.asyncio
async def test_the_runner_s_wake_launches_the_try_due_first_in_the_tree():
    """Loaded with one thread, ``Work`` in the loaded net holds it while the try inside
    comes due a second before the loaded net's. The wake that lands ``Work`` launches
    the try inside first, though the loaded net, where ``Work`` was, is caught up
    first."""
    source = ManualTime(NINE)
    gates = Gates(2, 4, 5, fails=(2, 4))
    gates.open[2].set()
    gates.open[4].set()
    h = Harness(two_tills(gates), real_time=source)
    await h.loaded("two-tills", threads=1)
    lines = await h.send("fire", {}, land=False)
    assert told_where(lines, "launched") == ["inside"], "the net's choice: inside first"
    lines = await h.land(again=False)
    assert told_where(lines, "try_failed") == ["inside"]
    lines = await h.send("fire", {"transition": "Again"}, land=False)
    assert told_where(lines, "launched") == ["outermost"]
    lines = await h.land(again=False)  # the wake out wakes at its return
    assert told_where(lines, "try_failed") == ["outermost"]
    lines = await h.send("fire", {"transition": "Work"}, land=False)
    assert told_where(lines, "launched") == ["outermost"]
    source.move_on(2 * SECOND)
    lines = await h.land(again=False)  # woken as the tries come due
    assert told_where(lines, "try_launched") == [], "Work holds the one thread"
    gates.open[5].set()
    lines = await h.land(again=False)  # woken at Work's return
    assert told_where(lines, "landed") == ["outermost"], "the wake landed Work"
    assert told_where(lines, "try_launched") == ["inside"], "the try due first takes the one thread"
    lines = await h.land()
    assert told_where(lines, "landed") == ["inside", "outermost"]
    assert told_where(lines, "try_launched") == ["outermost"]
