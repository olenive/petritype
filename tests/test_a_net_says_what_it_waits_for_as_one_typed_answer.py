"""What a net waits for is one typed answer, or none (``rules/time.md`` 20):
``NetOperations.waiting`` at any time, ``RunSummary.waiting`` once a run ends short of
quiescence. Each kind is read by its fields, not its words, in the net asked and in a
net inside it: the subnet of a subnet place, a token that is itself a net, and the
second of two nets a token carries, so that a path says which. Its words are checked
too, ending where it is. No test sleeps: clocks stand still, and firings in flight
wait at gates the test opens."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pydantic
import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, ExternalState, Filters, FreeTokenWaiting, Guards, HeldWaiting,
    LaunchWaiting, Net, NetOperations, PathStep, Place, Port, RunContext, Runner, SubnetPlace, SwitchWaiting,
    Timings, Transition, TransitionStatuses, Waiting, WaitingHolder, WaitingToken,
)
from petritype.core.net_components import EnablingDegrees, Firable, HeldTokens, NestedNets
from tests.test_a_hold_is_for_a_firing_in_flight import Gate as WorkGate, boxed

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
SHAPES = ["its own net", "a subnet", "a token that is a net", "a named net of a token"]


def at(seconds: int) -> datetime.datetime:
    return NINE + seconds * SECOND


def same(x: Any) -> Any:
    return x


class Bus:
    """A token that carries two nets, ``cabin`` and ``hold``."""

    def __init__(self, cabin: Net, hold: Net) -> None:
        self.cabin, self.hold = cabin, hold

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin, "hold": self.hold}


def placed(inner: Net, shape: str, *more: Any) -> tuple[Net, tuple[PathStep, ...]]:
    """The net asked, on a clock that stands still at nine, with ``inner`` in it as
    ``shape`` says and ``more`` of its own, and the way down to ``inner``."""
    clock = Clock.simulated(NINE)
    if shape == "its own net":
        NetOperations.set_clock(inner, clock)
        return inner, ()
    if shape == "a subnet":
        return NetOperations.build([SubnetPlace("Desk", inner), *more], clock=clock, exposed=True), (PathStep("Desk"),)
    if shape == "a token that is a net":
        outer = NetOperations.build([Place("Tills", Net, [inner], nested=True), *more], clock=clock, exposed=True)
        return outer, (PathStep("Tills", outer.place_named("Tills").token_ids[0], ""),)
    cabin = NetOperations.build([Place("Seats", int)], exposed=True)
    outer = NetOperations.build([Place("Buses", Bus, [Bus(cabin, inner)], nested=True), *more], clock=clock,
                                exposed=True)
    return outer, (PathStep("Buses", outer.place_named("Buses").token_ids[0], "hold"),)


def said(path: tuple[PathStep, ...]) -> str:
    """Where ``path`` leads, as the words say it, innermost first."""
    words = ""
    for step in reversed(path):
        if step.token is None:
            words += f" (in the net of the subnet place {step.place!r})"
        elif step.net:
            words += f" (in the net {step.net!r} of token {step.token} of place {step.place!r})"
        else:
            words += f" (in the net of token {step.token} of place {step.place!r})"
    return words


class Gate:
    """An async transition function that says it has begun, then waits for ``open``."""

    def __init__(self) -> None:
        self.begun = asyncio.Event()
        self.open = asyncio.Event()

    async def function(self, **handed: Any) -> int:
        self.begun.set()
        await self.open.wait()
        return 1


class ThreadGate:
    """A transition function on a thread that says it has begun, then waits for
    ``open``: cancelled while it waits, it is abandoned until it returns."""

    def __init__(self) -> None:
        self.begun = threading.Event()
        self.open = threading.Event()

    def function(self, **handed: Any) -> int:
        self.begun.set()
        assert self.open.wait(5), "the test never opened the gate"
        return 1


async def returned(net: Net) -> None:
    """Await the return of every function abandoned in ``net``, then tell it."""
    for record in AbandonedFunctions.of(net):
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
    await NetOperations.catch_up(net)


# --- none ---------------------------------------------------------------------------------------------


def test_a_net_with_nothing_enabled_reserved_or_due_waits_for_nothing():
    net = NetOperations.build([Place("A", int), Transition("T", same, inputs=[Arcs.take("x", "A")])], exposed=True)
    assert NetOperations.waiting(net) is None


@pytest.mark.asyncio
async def test_a_net_in_which_something_can_launch_waits_for_nothing_whatever_is_reserved():
    net = NetOperations.build([
        Place("Door", int, [1]), Place("Held", int), Place("Work", int, [1]), Place("Done", int),
        Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                   waits_for_launch=True),
        Transition("Do", same, inputs=[Arcs.take("x", "Work")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    reserved = await NetOperations.fire(net, "Hold")
    assert reserved is not None and reserved.reserved
    assert NetOperations.waiting(net) is None, "Do can launch"
    await NetOperations.fire(net, "Do", wait=True)
    found = NetOperations.waiting(net)
    assert isinstance(found, LaunchWaiting) and found.firing == reserved.id


@pytest.mark.asyncio
async def test_a_net_with_a_try_due_waits_for_nothing_though_something_is_due_later():
    """``Charge``'s next try is due once the clock has been advanced to it, which
    launches nothing: the next call launches it, so the net waits for nothing, ``Ping``
    due later beside it."""
    net = NetOperations.build([*tills(20), *pings(every=30)], exposed=True, clock=Clock.simulated(NINE))
    firing = await NetOperations.fire(net, "Charge")
    assert firing is not None and firing.between_tries
    found = NetOperations.waiting(net)
    assert isinstance(found, ClockWaiting) and (found.what, found.at) == ("try", at(20))
    NetOperations.advance(net, to=at(20))
    assert firing.between_tries and NetOperations.waiting(net) is None, "the try is due"


@pytest.mark.asyncio
async def test_a_net_whose_next_choice_ends_a_hold_waits_for_nothing_where_that_lets_a_launch():
    """The box was held still while ``Work`` was in flight in it; ``Work`` has landed,
    and the hold lasts until the next choice of the net around ends it, ``Ship``
    waiting only for ``Check``'s reservation then, which lets ``Note`` launch: so the
    net waits for nothing, as a run first fires ``Note`` (``rules/time.md`` 20)."""
    gate = WorkGate()
    outer = boxed(gate)
    box = outer.place("Boxes").tokens[0]
    assert (await NetOperations.fire(outer, "Check")).reserved
    work = await NetOperations.fire(box, "Work")
    assert await NetOperations.fire(outer) is None, "the choice holds the box"
    NestedNets.put(box, "Notes", [1])
    gate.open.set()
    await NetOperations.wait(box, [work])
    assert Firable.holder(box) is not None, "held until the next choice"
    assert NetOperations.waiting(outer) is None
    summary = await Runner.run(RunContext(outer))
    assert box.place("Noted").tokens == [1]
    assert isinstance(summary.waiting, LaunchWaiting) and summary.waiting.transition == "Check"
    assert NetOperations.waiting(outer) == summary.waiting


@pytest.mark.asyncio
async def test_a_net_with_a_try_due_in_a_passive_net_waits_for_nothing_beside_a_reservation():
    """``Charge``'s next try is due in the net of a passive place, which a run launches
    though it fires nothing new there: the net waits for nothing, ``Hold`` reserved
    beside it, until the try has landed."""
    lot = till(20)
    net = NetOperations.build([
        Place("Lot", Net, [lot], nested=True, stepping="passive"), Place("Door", int, [1]), Place("Held", int),
        Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                   waits_for_launch=True, inline=True),
    ], exposed=True, clock=Clock.simulated(NINE))
    assert (await NetOperations.fire(net, "Hold")).reserved
    firing = await NetOperations.fire(lot, "Charge")
    assert firing is not None and firing.between_tries
    NetOperations.advance(net, to=at(20))
    assert NetOperations.waiting(net) is None, "the try is due"
    summary = await Runner.run(RunContext(net))
    assert lot.place("Paid").tokens == [7]
    assert isinstance(summary.waiting, LaunchWaiting) and summary.waiting.transition == "Hold"
    assert NetOperations.waiting(net) == summary.waiting


# --- launch -------------------------------------------------------------------------------------------


def hold(ring: bool) -> Net:
    """``Hold`` waits for its launch; with ``ring``, ``Ring``, every 10 seconds."""
    nodes: list[Any] = [
        Place("Door", int, [1]), Place("Held", int),
        Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                   waits_for_launch=True, inline=True),
    ]
    if ring:
        nodes += [
            Place("Bells", int, [1]),
            Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Bells")],
                       inline=True, timing=Timings.every(10 * SECOND)),
        ]
    return NetOperations.build(nodes, exposed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("ring", [False, True], ids=["alone", "beside the clock"])
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_firing_reserved_waits_for_its_launch(shape: str, ring: bool):
    inner = hold(ring)
    outer, path = placed(inner, shape)
    reserved = await NetOperations.fire(inner, "Hold")
    assert reserved is not None and reserved.reserved
    found = NetOperations.waiting(outer)
    assert isinstance(found, LaunchWaiting) and found.kind == "launch"
    assert (found.firing, found.transition, found.path) == (reserved.id, "Hold", path)
    if ring:
        assert found.clock is not None and found.clock.kind == "clock"
        assert (found.clock.at, found.clock.what, found.clock.transition, found.clock.firing, found.clock.path) == (
            at(10), "fire", "Ring", None, path,
        )
    else:
        assert found.clock is None
    assert found.words == f"firing {reserved.id} of transition 'Hold' waits for a launch{said(path)}"
    summary = await Runner.run(RunContext(outer))
    assert not summary.quiesced and summary.waiting == found, "a run that ends says the same"


# --- clock --------------------------------------------------------------------------------------------


class Declined(Exception):
    """The card was declined."""


def declined_once() -> Callable[[int], int]:
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    return charge


def tills(wait: int, deadline: Optional[int] = None) -> list[Any]:
    """``Charge``, inline, two tries ``wait`` seconds apart, its first declined; its
    deadline ``deadline`` seconds after its launch where given; and its places."""
    extra: dict[str, Any] = {} if deadline is None else {"net_time_deadline": Timings.after(deadline * SECOND)}
    return [
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                   wait_between_tries=Timings.after(wait * SECOND), **extra),
    ]


def till(wait: int, deadline: Optional[int] = None) -> Net:
    return NetOperations.build(tills(wait, deadline), exposed=True)


def pings(every: int = 10) -> list[Any]:
    """``Ping``, every ``every`` seconds, and its place."""
    return [
        Place("Pings", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")], inline=True,
                   timing=Timings.every(every * SECOND)),
    ]


def pinging() -> Net:
    return NetOperations.build(pings(), exposed=True)


def looking() -> Net:
    """``Look`` is asked again every 5 seconds and never fires; ``Slow`` is due in 20."""
    return NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int), Place("Q", int, [1]), Place("R", int),
        Transition("Look", same, guard=Guards.function(lambda x: False, name="clear"), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky", recheck_every=5 * SECOND)),
        Transition("Slow", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "R")], inline=True,
                   timing=Timings.after(20 * SECOND)),
    ], exposed=True)


# Each kind of thing due: its net, whether ``Charge`` is fired and switched off first, and its
# fields: the instant, what is due, the transition, the firing, whether switched off, and the words.
DUE: dict[str, tuple[Callable[[], Net], bool, bool, tuple[Any, ...], str]] = {
    "a timed transition": (
        pinging, False, False, (at(10), "fire", "Ping", None, False),
        "transition 'Ping' is due to fire at 2026-12-12T09:00:10.000Z",
    ),
    "a recheck": (
        looking, False, False, (at(5), "recheck", "Look", None, False),
        "transition 'Look' is due to be asked again at 2026-12-12T09:00:05.000Z",
    ),
    "a next try": (
        lambda: till(20), True, False, (at(20), "try", "Charge", 1, False),
        "the next try of firing 1 of transition 'Charge' is due at 2026-12-12T09:00:20.000Z",
    ),
    "a deadline": (
        lambda: till(20, deadline=10), True, False, (at(10), "deadline", "Charge", 1, False),
        "firing 1 of transition 'Charge' reaches its net_time_deadline at 2026-12-12T09:00:10.000Z",
    ),
    "a deadline, switched off": (
        lambda: till(20, deadline=10), True, True, (at(10), "deadline", "Charge", 1, True),
        "firing 1 of transition 'Charge' waits between tries for its transition to be switched on, and reaches its "
        "net_time_deadline at 2026-12-12T09:00:10.000Z",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("due", list(DUE))
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_net_waits_for_the_clock_naming_what_is_due_when_and_where(shape: str, due: str):
    make, fire, switch, fields, words = DUE[due]
    inner = make()
    outer, path = placed(inner, shape)
    if fire:
        firing = await NetOperations.fire(inner, "Charge")
        assert firing is not None and firing.between_tries
        if switch:
            NetOperations.switch_off(inner, "Charge")
    found = NetOperations.waiting(outer)
    assert isinstance(found, ClockWaiting) and found.kind == "clock"
    assert (found.at, found.what, found.transition, found.firing, found.switched_off) == fields
    assert found.path == path
    assert found.words == f"waits for the clock: {words}{said(path)}"
    summary = await Runner.run(RunContext(outer))
    assert not summary.quiesced and summary.waiting == found, "a run that ends says the same"


@pytest.mark.asyncio
async def test_a_run_given_an_instant_that_ends_at_something_late_names_it_at_or_before_the_reading():
    """A timed transition in a passive place's net, which a run does not fire in, comes
    due by the run's instant: the run moves the clock there and ends, waiting for it."""
    inner = pinging()
    outer = NetOperations.build([Place("Lot", Net, [inner], nested=True, stepping="passive")], exposed=True,
                                clock=Clock.simulated(NINE))
    summary = await Runner.run(RunContext(outer), until=at(30))
    found = summary.waiting
    assert isinstance(found, ClockWaiting)
    assert (found.at, found.what, found.transition) == (at(10), "fire", "Ping")
    assert found.at <= NetOperations.now(outer) == at(10)
    assert found.path == (PathStep("Lot", outer.place_named("Lot").token_ids[0], ""),)


@pytest.mark.asyncio
async def test_nothing_in_flight_is_waiting_for_the_clock_while_a_firing_is_in_flight():
    gate = Gate()
    net = NetOperations.build([
        *pings(), Place("In", int, [1]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True, clock=Clock.simulated(NINE))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    assert NetOperations.waiting(net) is None, "it waits for the landing"
    gate.open.set()
    await NetOperations.wait(net, [firing])
    found = NetOperations.waiting(net)
    assert isinstance(found, ClockWaiting) and found.transition == "Ping"


# --- switch -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_firing_between_tries_waits_for_its_transition_to_be_switched_on(shape: str):
    inner = till(20)
    outer, path = placed(inner, shape)
    firing = await NetOperations.fire(inner, "Charge")
    assert firing is not None and firing.between_tries
    NetOperations.switch_off(inner, "Charge")
    found = NetOperations.waiting(outer)
    assert isinstance(found, SwitchWaiting) and found.kind == "switch"
    assert (found.firing, found.transition, found.path) == (firing.id, "Charge", path)
    assert found.words == (
        f"firing {firing.id} of transition 'Charge' waits between tries for its transition to be switched on"
        f"{said(path)}"
    )
    summary = await Runner.run(RunContext(outer))
    assert not summary.quiesced and summary.waiting == found, "a run that ends says the same"


# --- free token ---------------------------------------------------------------------------------------


TAKER_WHY = (
    "a firing that takes a token needs it alone, and one being read is held, shared, until its firing lands. Fire "
    "it again once that firing has landed"
)


def lights(function: Callable[..., int]) -> list[Any]:
    """``Change`` takes the light, which ``Look`` reads with ``function``, and their places."""
    return [
        Place("Light", int, [1]), Place("Looks", int, [1]), Place("Seen", int), Place("Changed", int),
        Transition("Change", same, inputs=[Arcs.take("x", "Light")], outputs=[Arcs.output("y", "Changed")]),
        Transition("Look", function, inputs=[Arcs.take("look", "Looks"), Arcs.read("light", "Light")],
                   outputs=[Arcs.output("y", "Seen")]),
    ]


def light(function: Callable[..., int]) -> Net:
    return NetOperations.build(lights(function), exposed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_transition_waits_for_a_free_token_a_firing_reads(shape: str):
    gate = Gate()
    inner = light(gate.function)
    outer, path = placed(inner, shape)
    looking_at = await NetOperations.fire(inner, "Look")
    assert looking_at is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting) and found.kind == "free_token"
    assert (found.transition, found.path, found.use) == ("Change", path, "take")
    assert found.token == WaitingToken(place="Light", id=inner.place_named("Light").token_ids[0])
    assert found.holder == WaitingHolder(firing=looking_at.id, transition="Look", path=path, state="reads")
    assert found.words == (
        f"transition 'Change' waits for a free token: firing {looking_at.id} of transition 'Look' reads a token it "
        f"would take, until it lands, and {TAKER_WHY}{said(path)}"
    )
    gate.open.set()
    await NetOperations.wait(inner, [looking_at])
    assert NetOperations.waiting(outer) is None, "Change can launch"


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_transition_waits_for_a_free_token_an_abandoned_function_keeps(shape: str):
    gate = ThreadGate()
    inner = light(gate.function)
    outer, path = placed(inner, shape)
    looking_at = await NetOperations.fire(inner, "Look")
    assert looking_at is not None
    assert await asyncio.to_thread(gate.begun.wait, 5)
    await NetOperations.cancel_in_flight(inner)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting)
    assert (found.transition, found.path, found.use) == ("Change", path, "take")
    assert found.token == WaitingToken(place="Light", id=inner.place_named("Light").token_ids[0])
    assert found.holder == WaitingHolder(firing=looking_at.id, transition="Look", path=path, state="keeps")
    assert found.words.startswith(
        f"transition 'Change' waits for a free token: the function of firing {looking_at.id} of transition 'Look', "
        f"abandoned when its firing was cancelled, was handed a token it would take, until it returns, and "
    )
    assert found.words.endswith(f"Make the change once the function has returned{said(path)}")
    gate.open.set()
    await returned(inner)


def post(gate: Gate) -> Net:
    """A post whose ``File``, gated, takes its letter into ``Ledger``."""
    return NetOperations.build([
        Place("Inbox", str, ["x"], port=True), Place("Ledger", int),
        Transition("File", gate.function, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("y", "Ledger")]),
    ], exposed=True)


BUSY_WHY = (
    "a token whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens on, "
    "of a transition that has one try and does not wait for its launch. Fire it again once that firing has landed"
)


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["take", "read"])
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_transition_waits_for_a_free_token_whose_net_has_a_firing_in_flight(shape: str, does: str):
    gate = Gate()
    busy = post(gate)
    arc = Arcs.take("post", "Posts") if does == "take" else Arcs.read("post", "Posts")
    inner = NetOperations.build([
        Place("Posts", Net, [busy], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, inputs=[arc], outputs=[Arcs.output("n", "Out")]),
    ], exposed=True)
    outer, path = placed(inner, shape)
    filing = await NetOperations.fire(busy, "File")
    assert filing is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting)
    post_id = inner.place_named("Posts").token_ids[0]
    assert (found.transition, found.path, found.use) == ("Grab", path, does)
    assert found.token == WaitingToken(place="Posts", id=post_id)
    assert found.holder == WaitingHolder(
        firing=filing.id, transition="File", path=(*path, PathStep("Posts", post_id, "")), state="in_flight",
    )
    assert found.words == (
        f"transition 'Grab' waits for a free token: a firing of transition 'File' is in flight in net "
        f"'#{busy.net_id}', which a token it would {does} at place 'Posts' carries, until it lands, and {BUSY_WHY}"
        f"{said(path)}"
    )
    gate.open.set()
    await NetOperations.wait(busy, [filing])


@pytest.mark.asyncio
async def test_a_holder_in_a_named_net_of_a_token_at_a_port_is_said_by_the_way_down_to_it():
    """``Grab`` takes from the port ``Posts`` of the subnet ``Desk`` a bus whose second
    net, ``hold``, has ``File`` in flight: the way to the holder goes through the
    subnet, then the port's token, naming which of its nets."""
    gate = Gate()
    busy = post(gate)
    sub = NetOperations.build([
        Place("Posts", Bus, [Bus(NetOperations.build([Place("Seats", int)], exposed=True), busy)], nested=True,
              port=True, stepping="passive"),
    ], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Desk", sub, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, inputs=[Arcs.take("post", Port("Desk", "Posts"))],
                   outputs=[Arcs.output("n", "Out")]),
    ], exposed=True)
    filing = await NetOperations.fire(busy, "File")
    assert filing is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(net)
    assert isinstance(found, FreeTokenWaiting)
    bus_id = sub.place_named("Posts").token_ids[0]
    assert found.token == WaitingToken(place=Port("Desk", "Posts"), id=bus_id)
    assert found.holder == WaitingHolder(
        firing=filing.id, transition="File", path=(PathStep("Desk"), PathStep("Posts", bus_id, "hold")),
        state="in_flight",
    )
    gate.open.set()
    await NetOperations.wait(busy, [filing])


def worker(gate: Gate, jobs: int) -> Net:
    """``Todo -(Work)-> Done``, ``Work`` gated, ``Todo`` holding ``jobs`` jobs."""
    return NetOperations.build([
        Place("Todo", int, list(range(1, jobs + 1)), port=True), Place("Done", int, port=True),
        Transition("Work", gate.function, inputs=[Arcs.take("job", "Todo")], outputs=[Arcs.output("done", "Done")]),
    ], template="Worker")


def two_to_do(workers: list[Net]) -> list[Net]:
    return [each for each in workers if len(each.place_named("Todo").tokens) == 2]


def counted(nets: list[Net]) -> int:
    return len(nets)


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_transition_waits_for_a_token_its_filter_over_all_would_be_handed(shape: str):
    """``Sweep`` takes the workers with two jobs to do; the first, with one left and
    ``Work`` in flight, is one its filter would be handed."""
    gate = Gate()
    first, second = worker(gate, 2), worker(Gate(), 2)
    inner = NetOperations.build([
        Place("Yard", Net, [first, second], nested=True, stepping="passive"), Place("Swept", int),
        Transition("Sweep", counted, outputs=[Arcs.output("n", "Swept")],
                   inputs=[Arcs.take("nets", "Yard", list_of="all", filter=Filters.over_all(two_to_do))]),
    ], exposed=True)
    outer, path = placed(inner, shape)
    working = await NetOperations.fire(first, "Work")
    assert working is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting)
    first_id = inner.place_named("Yard").token_ids[0]
    assert (found.transition, found.path, found.use) == ("Sweep", path, "handed")
    assert found.token == WaitingToken(place="Yard", id=first_id)
    assert found.holder == WaitingHolder(
        firing=working.id, transition="Work", path=(*path, PathStep("Yard", first_id, "")), state="in_flight",
    )
    gate.open.set()
    await NetOperations.wait(first, [working])


def all_but_the_oldest_of_three(posts: list[Net]) -> list[Net]:
    return posts[1:] if len(posts) == 3 else []


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_transition_waits_for_another_token_at_its_place_in_use(shape: str):
    """``Count`` surveys three posts with a filter over all that, handed three, returns
    all but the oldest; with the first busy, a launch is handed the other two, and its
    filter returns none: it waits for the busy one, a token at its place."""
    gate = Gate()
    busy = post(gate)
    inner = NetOperations.build([
        Place("Posts", Net, [busy, post(Gate()), post(Gate())], nested=True, stepping="passive"), Place("Out", int),
        Transition("Count", counted, outputs=[Arcs.output("n", "Out")], inputs=[
            Arcs.read("nets", "Posts", list_of="all", at_least=1, filter=Filters.over_all(all_but_the_oldest_of_three)),
        ]),
    ], exposed=True)
    outer, path = placed(inner, shape)
    filing = await NetOperations.fire(busy, "File")
    assert filing is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting)
    busy_id = inner.place_named("Posts").token_ids[0]
    assert (found.transition, found.path, found.use) == ("Count", path, "at_place")
    assert found.token == WaitingToken(place="Posts", id=busy_id)
    assert found.holder == WaitingHolder(
        firing=filing.id, transition="File", path=(*path, PathStep("Posts", busy_id, "")), state="in_flight",
    )
    gate.open.set()
    await NetOperations.wait(busy, [filing])


def filed(letter: str) -> str:
    return letter


def desk(gate: Gate, reader: str) -> tuple[Net, Net]:
    """The net around a subnet ``Desk`` whose port ``Inbox`` holds a letter: with
    ``reader`` ``"the subnet"``, the subnet's ``Peek`` reads it and the net around's
    ``Grab`` takes it; with ``"the net around"``, the other way round."""
    peek: list[Any] = [Transition("Peek", gate.function, inputs=[Arcs.read("letter", "Inbox")],
                                  outputs=[Arcs.output("n", "Peeked")]), Place("Peeked", int)]
    grab: list[Any] = [Transition("Grab", filed, inputs=[Arcs.take("letter", "Inbox")],
                                  outputs=[Arcs.output("n", "Grabbed")]), Place("Grabbed", str)]
    sub = NetOperations.build([Place("Inbox", str, ["x"], port=True), *(peek if reader == "the subnet" else grab)],
                              exposed=True)
    port = Port("Desk", "Inbox")
    around = [
        Transition("Peek", gate.function, inputs=[Arcs.read("letter", port)], outputs=[Arcs.output("n", "Peeked")]),
        Place("Peeked", int),
    ] if reader == "the net around" else [
        Transition("Grab", filed, inputs=[Arcs.take("letter", port)], outputs=[Arcs.output("n", "Grabbed")]),
        Place("Grabbed", str),
    ]
    outer = NetOperations.build([SubnetPlace("Desk", sub), *around], exposed=True, clock=Clock.simulated(NINE))
    return outer, sub


@pytest.mark.asyncio
async def test_a_reader_in_a_subnet_across_a_port_is_said_where_it_is():
    gate = Gate()
    outer, sub = desk(gate, "the subnet")
    peeking = await NetOperations.fire(sub, "Peek")
    assert peeking is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting)
    assert (found.transition, found.path, found.use) == ("Grab", (), "take")
    assert found.token == WaitingToken(place=Port("Desk", "Inbox"), id=sub.place_named("Inbox").token_ids[0])
    assert found.holder == WaitingHolder(firing=peeking.id, transition="Peek", path=(PathStep("Desk"),), state="reads")
    gate.open.set()
    await NetOperations.wait(sub, [peeking])


@pytest.mark.asyncio
async def test_a_reader_in_the_net_around_across_a_port_has_no_way_down_to_it():
    """It holds the net asked at its port, so that is the answer, whatever token ``Grab`` waits for."""
    gate = Gate()
    outer, sub = desk(gate, "the net around")
    peeking = await NetOperations.fire(outer, "Peek")
    assert peeking is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(sub)
    assert isinstance(found, HeldWaiting) and (found.path, found.token) == ((), None)
    assert found.holder == WaitingHolder(firing=peeking.id, transition="Peek", path=None, state="in_flight")
    gate.open.set()
    await NetOperations.wait(outer, [peeking])


@pytest.mark.asyncio
async def test_a_carrier_with_a_firing_reserved_is_held_so_and_the_answer_is_its_launch():
    """``Grab`` takes a post with one firing of ``File`` reserved and one in flight: the
    token is in use for the one in flight, named by its id. With only the reservation,
    it is in use, held so, but a reservation anywhere in the tree comes first."""
    gate = Gate()
    busy = NetOperations.build([
        Place("Inbox", str, ["x", "y", "z"], port=True), Place("Ledger", int),
        Transition("File", gate.function, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("y", "Ledger")],
                   waits_for_launch=True, auto_concurrency=2),
    ], exposed=True)
    net = NetOperations.build([
        Place("Posts", Net, [busy], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, inputs=[Arcs.take("post", "Posts")], outputs=[Arcs.output("n", "Out")]),
    ], exposed=True)
    filing = await NetOperations.fire(busy, "File")
    assert filing is not None and filing.reserved
    flying = await NetOperations.fire(busy, "File")
    assert flying is not None and flying.reserved
    await NetOperations.launch(busy, firing=flying.id)
    grab = net.transition_named("Grab")
    assert grab is not None
    binding, launchable = EnablingDegrees.oldest(net, grab)
    assert binding is not None and not launchable
    found = HeldTokens.in_use(net, grab, binding)
    assert found is not None and (found.state, found.busy, found.use) == ("in_flight", flying.id, "take")
    gate.open.set()
    await NetOperations.wait(busy, [flying])
    binding, launchable = EnablingDegrees.oldest(net, grab)
    assert binding is not None and not launchable
    found = HeldTokens.in_use(net, grab, binding)
    assert found is not None and (found.state, found.busy, found.use) == ("reserved", filing.id, "take")
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, LaunchWaiting) and waiting.path == (PathStep("Posts", net.place_named("Posts").token_ids[0], ""),)


# --- a guard that says no -----------------------------------------------------------------------------


def letter_post() -> Net:
    return NetOperations.build([Place("Inbox", str, ["x"], port=True), Place("Ledger", str)], exposed=True)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_net_waits_for_nothing_where_a_guard_says_no_and_no_token_is_in_use(shape: str):
    """``Grab``'s guard reads external state: it refuses the post, and would accept it
    if asked again. It is asked once in the reading, its no stands, and with nothing
    at its place in use the net waits for nothing."""
    answers = [False]

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    inner = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
    ], exposed=True)
    outer, _path = placed(inner, shape)
    assert NetOperations.waiting(outer) is None and answers == []


def test_a_reading_of_what_a_net_waits_for_asks_external_state_again():
    """``Grab``'s guard reads external state: kept as able to launch by a reading before,
    it is asked again by this one, once, and refuses the post."""
    answers: list[bool] = []

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    net = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
    ], exposed=True)
    assert NetOperations.waiting(net) is None and TransitionStatuses.of(net, "Grab").enabling.enabled
    answers.extend([False, False])
    assert NetOperations.waiting(net) is None and answers == [False], "asked again, once"
    assert not TransitionStatuses.of(net, "Grab").enabling.enabled and answers == []


# --- held still ---------------------------------------------------------------------------------------


def shelf(function: Callable[..., int]) -> tuple[Net, Net]:
    """``Read`` reads the net on ``Shelf``, whose ``Tick`` is enabled, with ``function``."""
    ticking = NetOperations.build([
        Place("P", int, [1]), Place("Q", int),
        Transition("Tick", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Q")]),
    ], exposed=True)
    net = NetOperations.build([
        Place("Shelf", Net, [ticking], nested=True), Place("Go", int, [1]), Place("Spent", int),
        Transition("Read", function, inputs=[Arcs.read("shelf", "Shelf"), Arcs.take("go", "Go")],
                   outputs=[Arcs.output("n", "Spent")]),
    ], exposed=True)
    return net, ticking


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_net_held_still_by_a_firing_that_reads_its_token_has_something_enabled(shape: str):
    gate = Gate()
    inner, _ticking = shelf(gate.function)
    outer, path = placed(inner, shape)
    reading = await NetOperations.fire(inner, "Read")
    assert reading is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, HeldWaiting) and found.kind == "held"
    token = inner.place_named("Shelf").token_ids[0]
    assert found.path == path
    assert found.token == WaitingToken(place="Shelf", id=token)
    assert found.holder == WaitingHolder(firing=reading.id, transition="Read", path=path, state="reads")
    assert found.words == (
        f"a net of token {token} of place 'Shelf' has something enabled and is held still: firing {reading.id} of "
        f"transition 'Read' reads the token that carries it, until it lands{said(path)}"
    )
    gate.open.set()
    await NetOperations.wait(inner, [reading])
    assert NetOperations.waiting(outer) is None, "Tick can launch"


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_a_net_held_still_by_an_abandoned_function_that_keeps_its_token_has_something_enabled(shape: str):
    gate = ThreadGate()
    inner, _ticking = shelf(gate.function)
    outer, path = placed(inner, shape)
    reading = await NetOperations.fire(inner, "Read")
    assert reading is not None
    assert await asyncio.to_thread(gate.begun.wait, 5)
    await NetOperations.cancel_in_flight(inner)
    NetOperations.switch_off(inner, "Read")  # else it waits for its own Go, kept
    found = NetOperations.waiting(outer)
    assert isinstance(found, HeldWaiting)
    token = inner.place_named("Shelf").token_ids[0]
    assert (found.path, found.token) == (path, WaitingToken(place="Shelf", id=token))
    assert found.holder == WaitingHolder(firing=reading.id, transition="Read", path=path, state="keeps")
    assert found.words == (
        f"a net of token {token} of place 'Shelf' has something enabled and is held still: the function of firing "
        f"{reading.id} of transition 'Read', abandoned when its firing was cancelled, was handed the token that "
        f"carries it, until it returns{said(path)}"
    )
    gate.open.set()
    await returned(inner)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["nothing is enabled in it", "its place is passive"])
async def test_a_net_held_still_waits_for_nothing_where_nothing_in_it_is_enabled_or_its_place_is_passive(why: str):
    gate = Gate()
    ticking = NetOperations.build([
        Place("P", int, [] if why == "nothing is enabled in it" else [1]), Place("Q", int),
        Transition("Tick", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Q")]),
    ], exposed=True)
    net = NetOperations.build([
        Place("Shelf", Net, [ticking], nested=True, stepping="passive" if why == "its place is passive" else "inner_first"),
        Place("Go", int, [1]), Place("Spent", int),
        Transition("Read", gate.function, inputs=[Arcs.read("shelf", "Shelf"), Arcs.take("go", "Go")],
                   outputs=[Arcs.output("n", "Spent")]),
    ], exposed=True)
    reading = await NetOperations.fire(net, "Read")
    assert reading is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    assert NetOperations.waiting(net) is None
    gate.open.set()
    await NetOperations.wait(net, [reading])


# --- the order of the kinds ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_clock_comes_before_a_firing_that_waits_for_its_switch():
    net = NetOperations.build([*tills(20), *pings()], exposed=True, clock=Clock.simulated(NINE))
    firing = await NetOperations.fire(net, "Charge")
    assert firing is not None and firing.between_tries
    NetOperations.switch_off(net, "Charge")
    found = NetOperations.waiting(net)
    assert isinstance(found, ClockWaiting) and found.transition == "Ping"


@pytest.mark.asyncio
async def test_a_token_in_use_inside_is_told_where_a_guard_in_the_net_asked_says_no():
    """The net asked has ``Grab``, whose guard says no and would say yes if asked again;
    a net inside has ``Change``, which waits for a token ``Look`` reads."""
    answers = [False]

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    gate = Gate()
    inner = light(gate.function)
    outer = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
        SubnetPlace("Desk", inner),
    ], exposed=True)
    looking_at = await NetOperations.fire(inner, "Look")
    assert looking_at is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting) and (found.transition, found.path) == ("Change", (PathStep("Desk"),))
    gate.open.set()
    await NetOperations.wait(inner, [looking_at])


@pytest.mark.asyncio
async def test_a_token_in_use_is_told_where_a_guard_declared_before_says_no():
    """``Grab``, declared first, has a guard that says no and would say yes if asked
    again; ``Change`` waits for a token ``Look`` reads."""
    answers: list[bool] = []

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    gate = Gate()
    net = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", lambda post: 1, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
        *lights(gate.function),
    ], exposed=True)
    looking_at = await NetOperations.fire(net, "Look")
    assert looking_at is not None
    await asyncio.wait_for(gate.begun.wait(), 5)
    answers.append(False)
    found = NetOperations.waiting(net)
    assert answers == [] and isinstance(found, FreeTokenWaiting) and found.transition == "Change"
    gate.open.set()
    await NetOperations.wait(net, [looking_at])


def test_the_answer_is_a_value_of_one_of_the_kinds_told_apart_by_kind():
    """``Waiting`` is the union of the kinds; each is frozen and compares by value."""
    import typing
    kinds = typing.get_args(typing.get_args(Waiting)[0])
    assert {kind.model_fields["kind"].default for kind in kinds} == {
        "launch", "thread", "clock", "switch", "free_token", "held",
    }
    first = SwitchWaiting(words="w", firing=1, transition="T", path=(PathStep("Desk"),))
    assert first == SwitchWaiting(words="w", firing=1, transition="T", path=(PathStep("Desk"),))
    with pytest.raises(pydantic.ValidationError, match="frozen"):
        first.transition = "U"  # type: ignore[misc]
