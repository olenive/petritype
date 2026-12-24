"""A run on a clock that moves launches what came due as its round looked, in a net
that holds no nets too (``rules/firing.md`` 4: a run ends once nothing it can launch
remains).

``Peek`` reads external state, so its guard is asked in each round's choice, and once
the test arms it, its first call moves the clock's source of real time
(``ManualTime``) on by ten seconds. Ten seconds after nine, ``Bake``, a timed
transition, is due, or the next try of a firing of ``Charge`` between tries. A round
reads the clock for its choice before it asks any guard, so it finds ``Bake`` not yet
due and fires nothing; by the round's end it is due. The runner's turn launches the
tries due before its choice, so a try that comes due so is the same case there; the
library's round launches the tries due again as it lands, after its choice, and a try
that comes due just after that is the same case there. The library's run takes a
round more, and the runner's started net a turn more, and launches it, the reading
for it asking no designer's function again, where each ended at rest with it left to
launch. A net that holds no nets reads it only on a clock that moves and where a
transition declares a timing or tries more than once.

A net that holds nets reads it where its tree is not kept quiet, and, on a clock that
moves, where a firing in its tree is between tries. A tree is kept quiet once a step
found nothing to launch in it and nothing has changed there since; a firing between
tries, as a reservation, does not stop that, so a try can come due in a tree kept
quiet. ``Tills`` holds a net whose ``Charge`` is between tries; nothing in the tree
reads external state, so a step that fires nothing keeps it quiet. The source moves on
just after the runner's choice, or just after the library's round has landed and
launched the tries due. No test waits by time."""

import datetime
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ExternalState, Guards, ManualTime, Net, NetOperations, Place, RunContext, Runner,
    RunSummary, Timings, Transition, petri_net, runtime,
)
from petritype.core.firings import Launching
from petritype.core.net_components import KeptAnswers
from petritype.core.waiting import Waits
from tests.test_a_hold_is_for_a_firing_in_flight import stopped
from tests.test_runner_owner import methods
from tests.test_the_runner_catches_up_as_a_return_is_told import nested_methods
from tests.test_the_wire_tells_the_clock import AT_NINE, NINE, loaded

TEN = datetime.timedelta(seconds=10)
MODES = pytest.mark.parametrize(
    "mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"],
)


class Declined(Exception):
    """The card was declined."""


class Shop:
    """The designer's functions of ``shop`` and ``tills``, which count their calls:
    ``Peek``'s guard says no, and at its first call once ``armed`` moves ``source`` on
    by ten seconds; ``Look``'s guard says no; ``Charge``'s transition function fails
    its first call."""

    def __init__(self, source: ManualTime) -> None:
        self.source = source
        self.armed = False
        self.moved = False
        self.peeks = 0
        self.looks = 0
        self.charges = 0

    def move(self) -> None:
        if self.armed and not self.moved:
            self.moved = True
            self.source.move_on(TEN)

    def peek(self, crumb: int) -> bool:
        self.peeks += 1
        self.move()
        return False

    def look(self, crumb: int) -> bool:
        self.looks += 1
        return False

    def charge(self, order: int) -> int:
        self.charges += 1
        if self.charges == 1:
            raise Declined("declined")
        return order


def charge(functions: Shop) -> Transition:
    """``Charge``, inline, from ``Orders`` to ``Paid``, tried twice, ten seconds apart."""
    return Transition("Charge", functions.charge, inputs=[Arcs.take("order", "Orders")],
                      outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                      wait_between_tries=Timings.after(TEN))


def shop(case: str, functions: Shop, clock: Optional[Clock] = None, tokens: bool = True) -> Net:
    """``Crumbs [1] -Peek->``, ``Peek`` reading external state, beside, for
    ``"timed"``, ``Dough [1] -Bake-> Bread``, ``Bake`` due ten seconds after it is
    enabled, or, for ``"try"``, ``Orders [7] -Charge-> Paid``, ``Charge`` tried twice,
    ten seconds apart, or, for ``"neither"``, ``Dough [1] -Knead-> Bread``; without
    ``tokens``, ``Dough`` and ``Orders`` start empty. All inline."""
    peek = Transition("Peek", lambda crumb: None, guard=Guards.function(functions.peek),
                      inputs=[Arcs.take("crumb", "Crumbs")], inline=True,
                      reads_external_state=ExternalState(what="the shop window"))
    if case == "try":
        places = [Place("Orders", int, [7] if tokens else []), Place("Paid", int)]
        transition = charge(functions)
    else:
        places = [Place("Dough", int, [1] if tokens else []), Place("Bread", int)]
        transition = Transition("Bake" if case == "timed" else "Knead", lambda dough: dough,
                                inputs=[Arcs.take("dough", "Dough")], outputs=[Arcs.output("bread", "Bread")],
                                inline=True, timing=Timings.after(TEN) if case == "timed" else None)
    return NetOperations.build([*places, Place("Crumbs", int, [1]), transition, peek], **(
        {} if clock is None else {"clock": clock}
    ))


def tills(functions: Shop, clock: Optional[Clock] = None, orders: bool = True) -> Net:
    """``Tills`` holds a net, ``Orders [7] -Charge-> Paid`` (``Orders`` empty without
    ``orders``); beside it ``Crumbs [1] -Look->``, inline, ``Look``'s guard saying no.
    Nothing in the tree reads external state."""
    inner = NetOperations.build([Place("Orders", int, [7] if orders else []), Place("Paid", int), charge(functions)])
    look = Transition("Look", lambda crumb: None, guard=Guards.function(functions.look),
                      inputs=[Arcs.take("crumb", "Crumbs")], inline=True)
    return NetOperations.build([Place("Tills", Net, [inner], nested=True), Place("Crumbs", int, [1]), look], **(
        {} if clock is None else {"clock": clock}
    ))


def inside(net: Net) -> Net:
    """The net ``Tills`` holds."""
    [inner] = net.place("Tills").tokens
    return inner


def done(case: str, net: Net) -> bool:
    """Whether ``Bake`` has fired, or ``Charge``'s second try has landed."""
    if case == "timed":
        return net.place("Bread").tokens == [1] and net.place("Dough").tokens == []
    return net.place("Paid").tokens == [7] and net.place("Orders").tokens == []


def asked_while_reading(functions: Shop, monkeypatch: pytest.MonkeyPatch, calls: str = "peeks") -> list[int]:
    """How many times ``Peek``, or with ``calls="looks"`` ``Look``, is asked within each
    reading of whether a round or a turn more would launch something
    (``Waits.would_launch``), in order."""
    asked: list[int] = []
    would_launch = Waits.would_launch

    def counted(net: Net) -> bool:
        before = getattr(functions, calls)
        try:
            return would_launch(net)
        finally:
            asked.append(getattr(functions, calls) - before)

    monkeypatch.setattr(Waits, "would_launch", staticmethod(counted))
    return asked


async def between_tries(net: Net) -> None:
    """A firing of ``Charge`` whose first try failed, its next due ten seconds on."""
    firing = await NetOperations.fire(net, "Charge")
    assert firing is not None and firing.between_tries and firing.next_try_at == NINE + TEN


async def kept_quiet(net: Net, switched_off: bool = False) -> None:
    """``Charge`` between tries in the net ``Tills`` holds, switched off where
    ``switched_off``, and then a step of ``net`` that fires nothing, which keeps the
    tree quiet. A run's sequential round keeps it so too; its concurrent launch phase
    keeps nothing quiet."""
    await between_tries(inside(net))
    if switched_off:
        NetOperations.switch_off(inside(net), "Charge")
    assert await NetOperations.fire(net) is None
    assert KeptAnswers.quiet(net), "a step that fired nothing kept the tree quiet"


def due_after_landing(functions: Shop, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Once armed, the source moves on just after a round's landing has launched the
    tries due. Hands back whether the run's net was kept quiet as it moved."""
    quiet: list[bool] = []
    land_returned = runtime._land_returned

    async def then_due(ctx, *args, first: bool = False, **kwargs):
        landed = await land_returned(ctx, *args, first=first, **kwargs)
        if not first and functions.armed and not functions.moved:
            quiet.append(KeptAnswers.quiet(ctx.net))
            functions.move()
        return landed

    monkeypatch.setattr(runtime, "_land_returned", then_due)
    return quiet


def due_after_choice(functions: Shop, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Once armed, the source moves on just after the runner's turn has made its
    choice (``Launching.fire``). Hands back whether the net was kept quiet as it
    moved."""
    quiet: list[bool] = []
    fire = Launching.fire

    async def then_due(net: Net, *args, **kwargs):
        found = await fire(net, *args, **kwargs)
        if functions.armed and not functions.moved:
            quiet.append(KeptAnswers.quiet(net))
            functions.move()
        return found

    monkeypatch.setattr(Launching, "fire", staticmethod(then_due))
    return quiet


# --- the library's run -------------------------------------------------------------------------------


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("case", ["timed", "try"])
async def test_a_run_launches_what_came_due_as_its_choice_looked(case, mode, monkeypatch):
    """``Bake``'s run takes a round more; ``Charge``'s launches its try as the first
    round lands, after its choice, as before."""
    functions = Shop(ManualTime(NINE))
    net = shop(case, functions, Clock.simulated(NINE, rate=1, source=functions.source))
    if case == "try":
        await between_tries(net)
    asked = asked_while_reading(functions, monkeypatch)
    functions.armed = True
    summary = await Runner.run(RunContext(net, mode=mode))
    assert functions.moved, "the guard moved the clock in the run's first round"
    assert done(case, net), "the run ended with it due and not launched"
    assert summary.quiesced and summary.waiting is None
    assert asked and not any(asked), "a reading asked the guard again"
    assert functions.charges == (2 if case == "try" else 0)


@pytest.mark.asyncio
@MODES
async def test_a_run_launches_a_try_that_came_due_as_its_round_landed(mode, monkeypatch):
    """The source moves on just after the round's landing has launched the tries
    due, none: a round more launches the try."""
    functions = Shop(ManualTime(NINE))
    net = shop("try", functions, Clock.simulated(NINE, rate=1, source=functions.source))
    await between_tries(net)
    due_after_landing(functions, monkeypatch)
    asked = asked_while_reading(functions, monkeypatch)
    functions.armed = True
    summary = await Runner.run(RunContext(net, mode=mode))
    assert functions.moved
    assert done("try", net), "the run ended with the try due and not launched"
    assert summary.quiesced and summary.waiting is None
    assert asked and not any(asked), "a reading asked the guard again"
    assert functions.charges == 2


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("case, moves, reads", [
    ("timed", True, 1), ("try", True, 1), ("timed", False, 0), ("neither", True, 0),
], ids=["timed on a clock that moves", "tries on a clock that moves", "timed on a clock that stands still",
        "neither on a clock that moves"])
async def test_a_run_of_a_net_that_holds_no_nets_reads_a_round_more_where_something_can_come_due(
    case, moves, reads, mode, monkeypatch,
):
    """Were the reading to say a round more would launch something where the next
    round launches nothing, the run goes on once and then ends: it never spins. It is
    read only on a clock that moves, where a transition declares a timing or tries
    more than once; ``Dough`` and ``Orders`` are empty, so nothing comes due."""
    read: list[Net] = []

    def always(net: Net) -> bool:
        read.append(net)
        return True

    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    functions = Shop(ManualTime(NINE))
    net = shop(case, functions, Clock.simulated(NINE, rate=1 if moves else 0, source=functions.source), tokens=False)
    summary = await Runner.run(RunContext(net, mode=mode))
    assert summary.quiesced and summary.waiting is None
    assert read == [net] * reads


async def run_in_a_quiet_tree(mode: ExecutionMode, functions: Shop, monkeypatch) -> tuple[Net, RunSummary]:
    """A run of ``tills``, its tree kept quiet, the source moving on just after its
    first round has landed; the net and the run's summary."""
    net = tills(functions, Clock.simulated(NINE, rate=1, source=functions.source))
    await kept_quiet(net)
    quiet = due_after_landing(functions, monkeypatch)
    functions.armed = True
    summary = await Runner.run(RunContext(net, mode=mode))
    assert quiet == [True], "the source moved on once, the tree kept quiet"
    return net, summary


@pytest.mark.asyncio
@MODES
async def test_a_run_launches_a_try_that_came_due_in_a_tree_kept_quiet(mode, monkeypatch):
    """The source moves on just after the round's landing has launched the tries due,
    none, the tree kept quiet: a round more launches the try."""
    functions = Shop(ManualTime(NINE))
    net, summary = await run_in_a_quiet_tree(mode, functions, monkeypatch)
    assert done("try", inside(net)), "the run ended with the try due and not launched"
    assert summary.quiesced and summary.waiting is None
    assert functions.charges == 2


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("case, moves, reads", [
    ("between tries", True, 1), ("between tries", False, 0), ("none between tries", True, 0),
], ids=["between tries on a clock that moves", "between tries on a clock that stands still",
        "none between tries on a clock that moves"])
async def test_a_run_of_a_tree_kept_quiet_reads_a_round_more_where_a_firing_is_between_tries(
    case, moves, reads, mode, monkeypatch,
):
    """Were the reading to say a round more would launch something, the run goes on
    once and then ends. With its tree kept quiet, a net that holds nets reads it only
    on a clock that moves, where a firing in the tree is between tries. ``Charge`` is
    switched off, so its next try is due nowhere and the run ends waiting for its
    switch; without a firing, ``Orders`` is empty."""
    read: list[Net] = []

    def always(net: Net) -> bool:
        read.append(net)
        return True

    functions = Shop(ManualTime(NINE))
    net = tills(functions, Clock.simulated(NINE, rate=1 if moves else 0, source=functions.source),
                orders=case == "between tries")
    if case == "between tries":
        await kept_quiet(net, switched_off=True)
    else:
        assert await NetOperations.fire(net) is None and KeptAnswers.quiet(net)
    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    summary = await Runner.run(RunContext(net, mode=mode))
    if case == "between tries":
        assert not summary.quiesced and summary.waiting is not None and summary.waiting.kind == "switch"
    else:
        assert summary.quiesced and summary.waiting is None
    assert read == [net] * reads


# --- the runner's started net --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["timed", "try"])
async def test_a_started_net_launches_what_came_due_as_its_turn_looked(case, monkeypatch):
    """The run takes a turn more, which fires ``Bake`` or launches ``Charge``'s try
    as it begins."""
    functions = Shop(ManualTime(NINE))

    @petri_net(name="shop")
    def factory() -> Net:
        return shop(case, functions)

    clock = {"kind": "simulated", "start": AT_NINE, "rate": 1}
    h = await loaded(factory, clock=clock, real_time=functions.source, net="shop")
    net = h.owner._loaded.outer.net
    if case == "try":
        # The runner's wake at the next try never ends, the source moving only as the
        # guard moves it: it is dropped, and the run's turns go on without it.
        assert "try_failed" in methods(await h.send("fire", {"transition": "Charge"}, land=False))
        assert net.place("Orders").tokens == [] and functions.charges == 1
        [wake] = h.pending
        h.pending.clear()
        wake.coroutine.close()
    asked = asked_while_reading(functions, monkeypatch)
    functions.armed = True
    found = stopped(await h.send("start"))
    assert functions.moved, "the guard moved the clock in the run's first turn"
    assert done(case, net), "the run stopped with it due and not launched"
    assert found["reason"] == "no_enabled_transitions" and "waiting" not in found
    assert asked and not any(asked), "a reading asked the guard again"
    assert functions.charges == (2 if case == "try" else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("case, moves, reads", [
    ("timed", True, 1), ("try", True, 1), ("timed", False, 0), ("neither", True, 0),
], ids=["timed on a clock that moves", "tries on a clock that moves", "timed on a clock that stands still",
        "neither on a clock that moves"])
async def test_a_started_net_that_holds_no_nets_reads_a_turn_more_where_something_can_come_due(
    case, moves, reads, monkeypatch,
):
    """As for the library's run: read once at most, and only on a clock that moves,
    where a transition declares a timing or tries more than once."""
    read: list[Net] = []

    def always(net: Net) -> bool:
        read.append(net)
        if len(read) > 3:
            raise RuntimeError("the run spins")  # stops it, failed, rather than hang the test
        return True

    functions = Shop(ManualTime(NINE))

    @petri_net(name="shop")
    def factory() -> Net:
        return shop(case, functions, tokens=False)

    clock = {"kind": "simulated", "start": AT_NINE, **({"rate": 1} if moves else {})}
    h = await loaded(factory, clock=clock, real_time=functions.source, net="shop")
    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    found = stopped(await h.send("start"))
    assert found["reason"] == "no_enabled_transitions" and "waiting" not in found
    assert read == [h.owner._loaded.outer.net] * reads


async def loaded_tills(functions: Shop, moves: bool = True, orders: bool = True):
    """The runner with ``tills`` loaded, on a clock that moves where ``moves``, and its
    net."""

    @petri_net(name="tills")
    def factory() -> Net:
        return tills(functions, orders=orders)

    clock = {"kind": "simulated", "start": AT_NINE, **({"rate": 1} if moves else {})}
    h = await loaded(factory, clock=clock, real_time=functions.source, net="tills")
    return h, h.owner._loaded.outer.net


async def charged_once(h) -> None:
    """A step of the loaded net fires ``Charge`` inside, its first try failing. On a
    clock that moves, the runner's wake at the next try never ends, the source moving
    only as the test moves it: it is dropped, and the run's turns go on without it."""
    assert "try_failed" in nested_methods(await h.send("fire", {}, land=False))
    for wake in h.pending:
        wake.coroutine.close()
    h.pending.clear()


async def start_in_a_quiet_tree(functions: Shop, monkeypatch) -> tuple[Net, list[dict]]:
    """``tills`` started, ``Charge`` between tries, the source moving on just after
    the run's first choice, which fires nothing and keeps the tree quiet; the net and
    what ``start`` told."""
    h, net = await loaded_tills(functions)
    await charged_once(h)
    assert functions.charges == 1 and inside(net).place("Orders").tokens == []
    quiet = due_after_choice(functions, monkeypatch)
    functions.armed = True
    lines = await h.send("start")
    assert quiet == [True], "the source moved on once, the tree kept quiet"
    return net, lines


@pytest.mark.asyncio
async def test_a_started_net_launches_a_try_that_came_due_in_a_tree_kept_quiet(monkeypatch):
    """The run takes a turn more, which launches ``Charge``'s try as it begins."""
    functions = Shop(ManualTime(NINE))
    net, lines = await start_in_a_quiet_tree(functions, monkeypatch)
    found = stopped(lines)
    assert done("try", inside(net)), "the run stopped with the try due and not launched"
    assert found["reason"] == "no_enabled_transitions" and "waiting" not in found
    assert functions.charges == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("case, moves, reads", [
    ("between tries", True, 1), ("between tries", False, 0), ("none between tries", True, 0),
], ids=["between tries on a clock that moves", "between tries on a clock that stands still",
        "none between tries on a clock that moves"])
async def test_a_started_net_whose_tree_is_kept_quiet_reads_a_turn_more_where_a_firing_is_between_tries(
    case, moves, reads, monkeypatch,
):
    """As for the library's run: read once at most, and with the tree kept quiet only
    on a clock that moves, where a firing in the tree is between tries."""
    read: list[Net] = []

    def always(net: Net) -> bool:
        read.append(net)
        if len(read) > 3:
            raise RuntimeError("the run spins")  # stops it, failed, rather than hang the test
        return True

    functions = Shop(ManualTime(NINE))
    h, net = await loaded_tills(functions, moves=moves, orders=case == "between tries")
    if case == "between tries":
        await charged_once(h)
        NetOperations.switch_off(inside(net), "Charge")
    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    found = stopped(await h.send("start"))
    if case == "between tries":
        assert found["reason"] == "waiting" and found["waiting"]["kind"] == "switch"
    else:
        assert found["reason"] == "no_enabled_transitions" and "waiting" not in found
    assert read == [net] * reads


# --- what a reading of a tree kept quiet asks ------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.counts_calls
@pytest.mark.parametrize("where", ["sequential", "concurrent", "runner"])
async def test_a_reading_of_a_tree_kept_quiet_asks_no_function_again(where, monkeypatch):
    """The reading of a tree kept quiet, which only a firing between tries leads to,
    asks ``Look`` nothing: its one answer, given at its first step, stands."""
    functions = Shop(ManualTime(NINE))
    asked = asked_while_reading(functions, monkeypatch, "looks")
    if where == "runner":
        net, _lines = await start_in_a_quiet_tree(functions, monkeypatch)
    else:
        mode = ExecutionMode.SEQUENTIAL if where == "sequential" else ExecutionMode.CONCURRENT
        net, _summary = await run_in_a_quiet_tree(mode, functions, monkeypatch)
    assert done("try", inside(net))
    assert asked and not any(asked), "a reading asked the guard again"
    assert functions.looks == 1
