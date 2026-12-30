"""A landing judges once, as it begins, which functions have returned, in every net of its
tree: one that returns while the landing goes on is landed by the next landing
(``rules/firing.md`` 2). So for the landing a call begins with, the one a round of a run
begins with, the landing after a round's launches, and that of a call that fails; and
whichever net the function's firing is in.

Every order is the test's choice. A function on a thread waits at a gate of its own. The
key function of ``Done``, which a landing asks as it puts a token there, opens the gates
a test names, and goes on only once the library has what those functions came to: they
return while the landing goes on. No test waits by time."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Firing, FunctionReturned, Key, Landed, Launched, ManualTime, Nested, NestedNets,
    Net, NetOperations, Place, RunContext, Runner, SubnetPlace, TimedOutError, Transition,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 30, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
MODES = pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["one at a time", "concurrent"])


class Gates:
    """A gate for each transition by name, which its function on a thread waits at, and
    whether the library has what its function came to. ``while_landing`` names, by the
    token that lands at ``Done``, the functions let go of as it does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gates: dict[str, threading.Event] = {}
        self.begun: dict[str, threading.Event] = {}
        self.ended: dict[str, threading.Event] = {}
        self.while_landing: dict[str, list[str]] = {}
        returned = Flights._returned

        def watched(flight: Any, *args: Any, **kwargs: Any) -> None:
            returned(flight, *args, **kwargs)
            self.of(self.ended, flight.transition.name).set()

        monkeypatch.setattr(Flights, "_returned", staticmethod(watched))

    @staticmethod
    def of(events: dict[str, threading.Event], name: str) -> threading.Event:
        return events.setdefault(name, threading.Event())

    def held(self, name: str) -> Callable[[str], str]:
        """The transition function of ``name``: it waits at its gate, then gives its token back."""
        self.of(self.gates, name)

        def function(token: str) -> str:
            self.of(self.begun, name).set()
            assert self.of(self.gates, name).wait(10), f"the test never opened the gate of {name}"
            return token
        return function

    def let_return(self, name: str) -> None:
        """Let the function of ``name`` return, and wait until the library has what it came to."""
        self.of(self.gates, name).set()
        assert self.of(self.ended, name).wait(10), f"the function of {name} never ended"

    def has_begun(self, *names: str) -> None:
        """Wait until the function of each has begun: one a limit passes before it begins never does."""
        for name in names:
            assert self.of(self.begun, name).wait(10), f"the function of {name} never began"

    def landing(self, token: str) -> str:
        """The key function of ``Done``, asked as ``token`` lands there."""
        for name in self.while_landing.pop(token, []):
            self.let_return(name)
        return token

    def end(self) -> None:
        """Let every function left return, and wait until its thread has ended: one that returned
        during the next test would be taken there for one of that test's."""
        for gate in list(self.gates.values()):
            gate.set()
        for thread in threading.enumerate():
            if thread.name.startswith("petritype call of "):
                thread.join(10)
                assert not thread.is_alive(), f"{thread.name} runs on"


@pytest.fixture
def gates(monkeypatch: pytest.MonkeyPatch):
    made = Gates(monkeypatch)
    yield made
    made.end()


def moves(gates: Gates, name: str, take: str, put: str, **more: Any) -> Transition:
    """``name``, on a thread at its gate, which moves one token from ``take`` to ``put``."""
    return Transition(name, gates.held(name), inputs=[Arcs.take("token", take)], outputs=[Arcs.output("moved", put)], **more)


def ring(gates: Gates, name: str = "WA", tokens: tuple[str, ...] = ("wa",), **more: Any) -> Net:
    """``In -(name)-> Out``."""
    return NetOperations.build([
        Place("In", str, list(tokens)), Place("Out", str), moves(gates, name, "In", "Out", **more),
    ], exposed=True)


def around(gates: Gates, *own: str, inside: Optional[Net] = None, **more: Any) -> Net:
    """The outermost net: for each name in ``own`` a transition from a place of its own,
    which holds one token, to ``Done``, and the net ``inside``, a ring by default, in the
    place ``Ring A``."""
    parts: list[Any] = [Place("Done", str, keys={"token": Key(gates.landing, kind=str)})]
    for name in own:
        parts += [Place(f"For {name}", str, [name.lower()]), moves(gates, name, f"For {name}", "Done")]
    return NetOperations.build(
        [*parts, SubnetPlace("Ring A", ring(gates) if inside is None else inside)], record_events=True, **more,
    )


def the_ring(net: Net) -> Net:
    return next(place.subnet for place in net.places if isinstance(place, SubnetPlace))


def told(net: Net, *kinds: type) -> list[str]:
    """The transitions of the events of ``kinds`` drained from the log of ``net``, its own and
    those of the nets inside it, in the order they happened."""
    found = []
    for event in net.drain_events():
        while isinstance(event, Nested):
            event = event.event
        if isinstance(event, kinds):
            found.append(event.transition)
    return found


async def fired(net: Net, name: str) -> Firing:
    firing = await NetOperations.fire(net, name)
    assert firing is not None and not firing.ended
    return firing


async def carry_on(net: Net, call: str, quick: Firing) -> None:
    """A ``call`` the program makes that begins with a landing, and launches nothing."""
    if call == "catch up":
        await NetOperations.catch_up(net)
    elif call == "wait":
        await NetOperations.wait(net, [quick])
    elif call == "fire":
        assert await NetOperations.fire(net) is None
    elif call == "step":
        assert await NetOperations.step(net) == []
    elif call == "launch":
        await NetOperations.launch(net, "Booked", wait=False)
    else:
        await NetOperations.cancel(net, "Booked")


CALLS = pytest.mark.parametrize("call", ["catch up", "wait", "fire", "step", "launch", "cancel"])


def with_a_booking(gates: Gates, *own: str) -> Net:
    """``around``, with ``Booked`` beside it, inline, which waits for its launch."""
    parts: list[Any] = [
        Place("Done", str, keys={"token": Key(gates.landing, kind=str)}),
        Place("Bookings", str, ["booked"]), Place("Kept", str),
        Transition("Booked", lambda token: token, inline=True, inputs=[Arcs.take("token", "Bookings")],
                   outputs=[Arcs.output("kept", "Kept")], waits_for_launch=True),
    ]
    for name in own:
        parts += [Place(f"For {name}", str, [name.lower()]), moves(gates, name, f"For {name}", "Done")]
    return NetOperations.build([*parts, SubnetPlace("Ring A", ring(gates))], record_events=True)


@CALLS
@pytest.mark.parametrize("returns", ["WA", "Own", "Last"])
@pytest.mark.asyncio
async def test_a_function_that_returns_while_a_call_lands_is_landed_by_the_next_landing(returns, call, gates):
    """``Quick`` has returned as the call begins, and lands. As it lands, ``returns`` returns:
    ``WA`` in the net inside, which the landing has yet to come to; ``Own`` in the outermost
    net, launched before ``Quick``, which it has passed; or ``Last`` there, launched after,
    which it has yet to come to. The call leaves it, and the next one lands it."""
    net = with_a_booking(gates, "Own", "Quick", "Last")
    booked = await NetOperations.fire(net, "Booked")
    assert booked is not None and booked.reserved
    firings = {name: await fired(net, name) for name in ("Own", "Quick", "Last")}
    firings["WA"] = await fired(the_ring(net), "WA")
    gates.let_return("Quick")
    gates.while_landing = {"quick": [returns]}
    net.drain_events()
    await carry_on(net, call, firings["Quick"])
    assert not gates.while_landing, "it returned while the landing went on"
    assert [name for name in told(net, Landed) if name != "Booked"] == ["Quick"]
    assert not firings[returns].ended
    await NetOperations.catch_up(net)
    assert told(net, Landed) == [returns], "the next landing lands it"


@pytest.mark.asyncio
async def test_a_cancel_of_all_in_flight_cancels_what_returns_while_it_lands(gates):
    """The cancel lands what had returned as it began, ``Quick``, and ends every other firing
    as cancelled (``rules/firing.md`` 23), whichever net it is in: ``WA`` and ``Own``, whose
    functions return as ``Quick`` lands."""
    net = around(gates, "Own", "Quick")
    firings = [await fired(net, "Own"), await fired(net, "Quick"), await fired(the_ring(net), "WA")]
    gates.let_return("Quick")
    gates.while_landing = {"quick": ["Own", "WA"]}
    ended = await NetOperations.cancel_in_flight(net)
    assert not gates.while_landing and len(ended) == 3
    outcomes = [firing.outcome for firing in firings]
    assert [each is not None and each.landed for each in outcomes] == [False, True, False]
    assert [each.kind for each in outcomes if each is not None] == ["cancelled", None, "cancelled"]
    assert the_ring(net).place("In").tokens == ["wa"] and net.place("For Own").tokens == ["own"]


@MODES
@pytest.mark.asyncio
async def test_a_run_lands_what_returns_as_its_round_begins_at_its_next_landing_a_net_before_those_inside(mode, gates):
    """The study's ``d03b``: ``Own`` and ``WA`` return as ``Quick`` lands, in the landing the
    run's first round begins with. The next landing has both, and lands ``Own``, in the
    outermost net, before ``WA`` inside it."""
    net = around(gates, "Own", "Quick")
    await fired(net, "Own")
    await fired(net, "Quick")
    await fired(the_ring(net), "WA")
    gates.let_return("Quick")
    gates.while_landing = {"quick": ["Own", "WA"]}
    net.drain_events()
    summary = await Runner.run(RunContext(net=net, mode=mode))
    assert summary.quiesced and not gates.while_landing
    assert told(net, Landed) == ["Quick", "Own", "WA"]


@pytest.mark.asyncio
async def test_the_landing_after_a_round_s_launches_judges_once_too(gates):
    """``d03b`` as a concurrent run launches it: ``Quick`` is inline and lands after the
    round's launches, and ``Own`` and ``WA``, launched in the same round, return as it does."""
    net = NetOperations.build([
        Place("Done", str, keys={"token": Key(gates.landing, kind=str)}),
        Place("For Own", str, ["own"]), moves(gates, "Own", "For Own", "Done"),
        Place("For Quick", str, ["quick"]),
        Transition("Quick", lambda token: token, inline=True, inputs=[Arcs.take("token", "For Quick")],
                   outputs=[Arcs.output("moved", "Done")]),
        SubnetPlace("Ring A", ring(gates)),
    ], record_events=True)
    gates.while_landing = {"quick": ["Own", "WA"]}
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced and not gates.while_landing
    assert told(net, Landed) == ["Quick", "Own", "WA"]


@pytest.mark.asyncio
async def test_what_returns_as_a_round_begins_makes_way_for_no_launch_of_that_round(gates):
    """The study's ``d14``: two tokens each for ``Own`` and ``WA``, one firing of each at a
    time, and a run of 3 launches. ``Own`` has returned as the second round begins, and ``WA``
    returns as it lands. ``WA`` is not landed, so ``Own`` has the third launch, though the
    net inside fires first."""
    inside = ring(gates, tokens=("wa 1", "wa 2"), auto_concurrency=1)
    net = NetOperations.build([
        Place("Done", str, keys={"token": Key(gates.landing, kind=str)}), Place("For Own", str, ["own 1", "own 2"]),
        moves(gates, "Own", "For Own", "Done", auto_concurrency=1), SubnetPlace("Ring A", inside),
    ], record_events=True)
    gates.while_landing = {"own 1": ["WA"]}

    def own_returns(event: Any, _path: Any, _net: Any) -> None:
        # Told of the round's last launch: ``Own`` returns once the round is over, before the next begins.
        if isinstance(event, Launched) and event.transition == "Own" and not gates.of(gates.gates, "Own").is_set():
            asyncio.get_running_loop().call_soon(gates.let_return, "Own")

    NetOperations.observe(net, own_returns)
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=3)
    assert not summary.quiesced and not gates.while_landing
    assert sorted(told(net, Launched)) == ["Own", "Own", "WA"]
    assert net.place("Done").tokens == ["own 1", "own 2"]
    assert (inside.place("In").tokens, inside.place("Out").tokens) == (["wa 2"], ["wa 1"])


@MODES
@pytest.mark.asyncio
async def test_each_landing_of_a_run_that_has_come_to_its_instant_judges_once(mode, gates):
    """The run's instant has come, and it waits for what is in flight. ``Quick`` returns as it
    waits, and ``Own`` and ``WA`` return as ``Quick`` lands."""
    net = around(gates, "Own", "Quick", clock=Clock.real(ManualTime(NINE)))
    await fired(net, "Own")
    await fired(net, "Quick")
    await fired(the_ring(net), "WA")
    gates.while_landing = {"quick": ["Own", "WA"]}
    net.drain_events()
    asyncio.get_running_loop().call_soon(gates.let_return, "Quick")  # at the first turn the run gives: its wait
    await Runner.run(RunContext(net=net, mode=mode), until=NINE)
    assert not gates.while_landing
    assert told(net, Landed) == ["Quick", "Own", "WA"]


@pytest.mark.asyncio
async def test_a_run_that_ends_at_once_lands_only_what_had_returned_as_it_ended(gates):
    """``Leave``, inline, raises ``SystemExit``, ``Quick`` having returned: the run lands
    ``Quick`` before the error leaves it. ``WA`` returns as it does, and ends as cancelled
    with whatever else the run leaves in flight."""
    def leave(token: str) -> str:
        gates.let_return("Quick")
        raise SystemExit("closing time")

    net = NetOperations.build([
        Place("Done", str, keys={"token": Key(gates.landing, kind=str)}),
        Place("For Quick", str, ["quick"]), moves(gates, "Quick", "For Quick", "Done"),
        Place("For Leave", str, ["leave"]),
        Transition("Leave", leave, inline=True, inputs=[Arcs.take("token", "For Leave")],
                   outputs=[Arcs.output("moved", "Done")]),
        SubnetPlace("Ring A", ring(gates)),
    ], record_events=True)
    await fired(net, "Quick")
    firing = await fired(the_ring(net), "WA")
    gates.while_landing = {"quick": ["WA"]}
    with pytest.raises(SystemExit, match="closing time"):
        await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert not gates.while_landing
    assert told(net, Landed) == ["Quick"]
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"
    assert the_ring(net).place("In").tokens == ["wa"]


@pytest.mark.asyncio
async def test_a_call_that_fails_lands_only_what_had_returned_as_it_failed(gates):
    """A step launches ``Quick``, ``Last`` and ``Third``, and an observer raises as it is told
    of the third launch. ``Quick`` has returned by then and lands before the error leaves the
    step; ``Last`` returns as it does, and is landed by the next call."""
    names = ("Quick", "Last", "Third")
    net = NetOperations.build([
        Place("Done", str, keys={"token": Key(gates.landing, kind=str)}),
        *(Place(f"For {name}", str, [name.lower()]) for name in names),
        *(moves(gates, name, f"For {name}", "Done") for name in names),
    ], record_events=True)

    def raises(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Launched) and event.transition == "Third":
            gates.let_return("Quick")
            raise ValueError("no more today")

    NetOperations.observe(net, raises, stop_on_failure=True)
    gates.while_landing = {"quick": ["Last"]}
    with pytest.raises(ValueError, match="no more today"):
        await NetOperations.step(net)
    assert not gates.while_landing
    assert told(net, Landed) == ["Quick"]
    await NetOperations.catch_up(net)
    assert told(net, Landed) == ["Last"]


@pytest.mark.asyncio
async def test_an_async_function_that_ends_in_a_turn_the_landing_gives_is_landed_by_the_next(gates):
    """``Slow``, async, is out of time, and the landing gives its task a turn to stop, in which
    ``WA``, async too, in the net inside, returns."""
    released, begun = asyncio.Event(), asyncio.Event()

    async def slow(token: str) -> str:
        begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            released.set()
        return token

    async def wa(token: str) -> str:
        await released.wait()
        return token

    time = ManualTime(NINE)
    inside = NetOperations.build([
        Place("In", str, ["wa"]), Place("Out", str),
        Transition("WA", wa, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("moved", "Out")]),
    ], exposed=True)
    net = NetOperations.build([
        Place("For Slow", str, ["slow"]), Place("Done", str),
        Transition("Slow", slow, inputs=[Arcs.take("token", "For Slow")], outputs=[Arcs.output("moved", "Done")],
                   real_time_limit=5),
        SubnetPlace("Ring A", inside),
    ], record_events=True, clock=Clock.real(time))
    await fired(net, "Slow")
    firing = await fired(inside, "WA")
    await begun.wait()
    time.move_on(9 * SECOND)
    await NetOperations.catch_up(net)
    assert released.is_set() and not firing.ended
    assert told(net, Landed, Failed) == ["Slow"]
    await NetOperations.catch_up(net)
    assert told(net, Landed) == ["WA"]


@pytest.mark.parametrize("returns", [False, True], ids=["running", "returns"])
@pytest.mark.asyncio
async def test_a_function_that_returns_late_while_the_landing_goes_on_fails_by_its_limit_in_that_landing(returns, gates):
    """The landing fails every firing that is out of time (``rules/firing.md`` 2): ``WA``'s
    limit had passed as it began, and that its function returns before the landing comes to
    it does not put the failure off. So it goes whether the function returns or runs on."""
    time = ManualTime(NINE)
    net = around(gates, "Quick", inside=ring(gates, real_time_limit=5), clock=Clock.real(time))
    await fired(net, "Quick")
    firing = await fired(the_ring(net), "WA")
    gates.has_begun("Quick", "WA")
    gates.let_return("Quick")
    time.move_on(9 * SECOND)
    gates.while_landing = {"quick": ["WA"]} if returns else {}
    await NetOperations.catch_up(net)
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == "timed_out"
    assert outcome.error is not None and isinstance(outcome.error.__cause__, TimedOutError)


@pytest.mark.asyncio
async def test_the_return_of_an_abandoned_function_while_a_landing_goes_on_is_told_by_the_next(gates):
    """``WA`` ran out of time, abandoned, and ``Sit`` beside it is in flight still. ``WA``'s
    function returns as ``Quick`` lands, before the landing comes to its net."""
    time = ManualTime(NINE)
    inside = NetOperations.build([
        Place("In", str, ["wa"]), Place("Out", str), Place("Seat", str, ["sit"]),
        moves(gates, "WA", "In", "Out", real_time_limit=5), moves(gates, "Sit", "Seat", "Out", real_time_limit=600),
    ], exposed=True)
    net = around(gates, "Quick", inside=inside, clock=Clock.real(time))
    await fired(net, "Quick")
    await fired(inside, "WA")
    await fired(inside, "Sit")
    gates.has_begun("Quick", "WA", "Sit")
    time.move_on(9 * SECOND)
    await NetOperations.catch_up(net)
    assert told(net, Failed) == ["WA"]
    gates.let_return("Quick")
    gates.while_landing = {"quick": ["WA"]}
    await NetOperations.catch_up(net)
    assert not gates.while_landing
    assert told(net, Landed, FunctionReturned) == ["Quick"]
    await NetOperations.catch_up(net)
    assert told(net, FunctionReturned) == ["WA"]


@pytest.mark.asyncio
async def test_a_net_that_enters_a_tree_tells_the_return_of_the_function_abandoned_in_it(gates):
    """Two functions of ``cart`` have returned as it enters a tree in which none has, the
    second of them abandoned, its return not yet told. The first landing in the tree tells it."""
    time = ManualTime(NINE)
    cart = NetOperations.build([
        Place("In", str, ["a"]), Place("Seat", str, ["b"]), Place("Out", str),
        moves(gates, "First", "In", "Out"), moves(gates, "Second", "Seat", "Out", real_time_limit=5),
    ], exposed=True, record_events=True, clock=Clock.real(time))
    first = await fired(cart, "First")
    await fired(cart, "Second")
    gates.has_begun("First", "Second")
    gates.let_return("First")
    await NetOperations.wait(cart, [first])
    time.move_on(9 * SECOND)
    await NetOperations.catch_up(cart)
    gates.let_return("Second")
    net = NetOperations.build([
        Place("Yard", Net, nested=True), Place("Done", str), Place("For Own", str, ["own"]),
        moves(gates, "Own", "For Own", "Done"),
    ], exposed=True)
    await fired(net, "Own")
    assert told(cart, Landed, Failed, FunctionReturned) == ["First", "Second"]
    NestedNets.put(net, "Yard", [cart])
    await NetOperations.catch_up(net)
    assert told(cart, FunctionReturned) == ["Second"]
