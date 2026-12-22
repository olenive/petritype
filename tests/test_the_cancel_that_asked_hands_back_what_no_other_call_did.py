"""A cancel hands back, beside the firings it ends, each firing whose cancel it asked that
another call ended and handed back to no one: a fire, a step, a launch, a wait, a cancel
of one reservation, a run, or a catch-up of a net inside. A second cancel and a catch-up
hand back what they end themselves, and no cancel or catch-up hands back a firing twice
(rules/firing.md 23).

``Park``, async, gives the cancel its turn, in which ``Paint``'s function, on a thread,
returns and the test makes the second call. No test waits by time."""

import asyncio
import threading
from typing import Any, Awaitable, Callable, Iterable, Optional

import pytest

from petritype import (
    Arcs, ExecutionMode, Failed, Firing, KeyFailedError, NestedNets, Net, NetOperations, Place, RunContext, Runner,
    Transition,
)
from petritype.core.firings import Flights
from tests.test_a_firing_whose_cancel_was_asked_ends_as_cancelled_whoever_lands_it import in_the_turn


class Yard:
    """``Park``, async, waits until it is cancelled. ``Paint``, on a thread, waits at
    ``gate``. ``Sand``, and ``Oil`` in the net a token of ``Lots`` carries, are reserved.
    ``Sweep``, inline, is free to fire."""

    def __init__(self) -> None:
        self.parking, self.gate = asyncio.Event(), threading.Event()
        self.lot = NetOperations.build([Place("Tins", int, [1]), Transition(
            "Oil", lambda x: None, inputs=[Arcs.take("x", "Tins")], inline=True, waits_for_launch=True,
        )])
        self.net = NetOperations.build([
            Place("Cars", int, [1]), Place("Pots", int, [1]), Place("Boards", int, [1]), Place("Floors", int, [1]),
            Place("Lots", Net, [self.lot], nested=True),
            Transition("Park", self.park, inputs=[Arcs.take("x", "Cars")]),
            Transition("Paint", self.paint, inputs=[Arcs.take("x", "Pots")]),
            Transition("Sand", lambda x: None, inputs=[Arcs.take("x", "Boards")], inline=True, waits_for_launch=True),
            Transition("Sweep", lambda x: None, inputs=[Arcs.take("x", "Floors")], inline=True),
        ], record_events=True)
        self.firings: dict[str, Firing] = {}

    async def park(self, x: int) -> None:
        self.parking.set()
        await asyncio.Event().wait()

    def paint(self, x: int) -> None:
        assert self.gate.wait(5), "the test never opened the gate"

    async def launched(self) -> None:
        for net, name in [(self.net, "Park"), (self.net, "Paint"), (self.net, "Sand"), (self.lot, "Oil")]:
            firing = await NetOperations.fire(net, name)
            assert firing is not None
            self.firings[name] = firing
            NetOperations.switch_off(net, name)  # so that nothing fires it again
        await self.parking.wait()

    async def paint_returns(self) -> None:
        self.gate.set()
        await Flights.until_any_returns([self.firings["Paint"]._flight])

    def ends(self) -> dict[str, list[str]]:
        """How each firing cancelled ended, as its net told it: once."""
        told: dict[str, list[str]] = {}
        for event in self.net.drain_events():
            inner = getattr(event, "event", event)
            if isinstance(inner, Failed):
                told.setdefault(inner.transition, []).append(inner.kind)
        return told


def names(firings: Optional[Iterable[Firing]]) -> list[str]:
    return [firing.transition for firing in firings or ()]


async def a_run(net: Net, mode: ExecutionMode) -> list[Firing]:
    await Runner.run(RunContext(net=net, mode=mode))
    return []


async def one(call: Awaitable[Optional[Firing]]) -> list[Firing]:
    found = await call
    return [] if found is None else [found]


async def a_wait(yard: Yard) -> list[Firing]:
    [outcome] = await NetOperations.wait(yard.net, [yard.firings["Paint"]])
    assert outcome is not None and outcome.kind == "cancelled"
    return []


# The second call, what it hands back, and what the cancel that asked does.
SECOND: dict[str, tuple[Callable[[Yard], Awaitable[list[Firing]]], list[str], list[str]]] = {
    "a catch-up": (lambda yard: NetOperations.catch_up(yard.net), ["Park", "Paint"], ["Sand", "Oil"]),
    "a cancel": (lambda yard: NetOperations.cancel_in_flight(yard.net), ["Park", "Paint", "Sand", "Oil"], []),
    "a catch-up of the net inside": (lambda yard: NetOperations.catch_up(yard.lot), [], ["Park", "Paint", "Sand", "Oil"]),
    "a cancel of the net inside": (
        lambda yard: NetOperations.cancel_in_flight(yard.lot), ["Oil"], ["Park", "Paint", "Sand"],
    ),
    "a cancel of one reservation": (
        lambda yard: one(NetOperations.cancel(yard.net, "Sand")), ["Sand"], ["Park", "Paint", "Oil"],
    ),
    "a fire": (lambda yard: one(NetOperations.fire(yard.net, "Sweep")), ["Sweep"], ["Park", "Paint", "Sand", "Oil"]),
    "a step": (lambda yard: NetOperations.step(yard.net), ["Sweep"], ["Park", "Paint", "Sand", "Oil"]),
    "a wait": (a_wait, [], ["Park", "Paint", "Sand", "Oil"]),
    "a sequential run": (lambda yard: a_run(yard.net, ExecutionMode.SEQUENTIAL), [], ["Park", "Paint", "Sand", "Oil"]),
    "a concurrent run": (lambda yard: a_run(yard.net, ExecutionMode.CONCURRENT), [], ["Park", "Paint", "Sand", "Oil"]),
    "a run of the net inside": (lambda yard: a_run(yard.lot, ExecutionMode.CONCURRENT), [], ["Park", "Paint", "Sand", "Oil"]),
}


@pytest.mark.parametrize("second", SECOND)
def test_the_cancel_that_asked_hands_back_what_the_second_call_ended_and_did_not(
    second: str, monkeypatch: pytest.MonkeyPatch,
):
    call, by_second, by_first = SECOND[second]
    yard = Yard()
    handed: dict[str, list[str]] = {}

    async def meanwhile() -> None:
        await yard.paint_returns()
        handed["second"] = names(await call(yard))
        assert yard.firings["Paint"].ended == (second != "a cancel of the net inside")

    async def go() -> None:
        in_the_turn(monkeypatch, meanwhile)
        await yard.launched()
        handed["first"] = names(await NetOperations.cancel_in_flight(yard.net))

    asyncio.run(go())
    assert handed == {"second": by_second, "first": by_first}
    assert yard.ends() == {name: ["cancelled"] for name in ("Park", "Paint", "Sand", "Oil")}


class Lots:
    """A net around two nets its tokens carry: ``Soak`` in the first and ``Rinse`` in the
    second wait until they are cancelled, and ``Paint``, beside ``Soak``, waits at ``gate``.
    ``Park`` waits so in the net around, or, ``parks_on_a_thread``, as ``Paint`` does. The key
    of a token of ``Lots`` is the number of pots its net has, and fails while ``keyless``."""

    def __init__(self, parks_on_a_thread: bool = False) -> None:
        self.gate, self.keyless = threading.Event(), False
        first = NetOperations.build([
            Place("Pots", int, [1]), Place("Tubs", int, [1]),
            Transition("Soak", self.waits, inputs=[Arcs.take("x", "Tubs")]),
            Transition("Paint", self.paint, inputs=[Arcs.take("x", "Pots")]),
        ])
        second = NetOperations.build([
            Place("Tubs", int, [1]), Transition("Rinse", self.waits, inputs=[Arcs.take("x", "Tubs")]),
        ])
        self.first = first
        self.net = NetOperations.build([
            Place("Cars", int, [1]), Place("Lots", Net, [first, second], nested=True, keys={"pots": self.pots}),
            Transition("Park", self.paint if parks_on_a_thread else self.waits, inputs=[Arcs.take("x", "Cars")]),
        ], exposed=True)
        self.at = [(self.net, "Park"), (first, "Soak"), (first, "Paint"), (second, "Rinse")]
        self.firings: dict[str, Firing] = {}

    async def waits(self, x: int) -> None:
        await asyncio.Event().wait()

    def paint(self, x: int) -> None:
        assert self.gate.wait(5), "the test never opened the gate"

    def pots(self, lot: Net) -> int:
        if self.keyless:
            raise ValueError("no key")
        return 0 if lot.place_named("Pots") is None else len(lot.place("Pots").tokens)

    async def launched(self) -> None:
        for net, name in self.at:
            firing = await NetOperations.fire(net, name)
            assert firing is not None
            self.firings[name] = firing
        await asyncio.sleep(0)  # each async function begins

    async def paint_returns(self) -> None:
        self.gate.set()
        await Flights.until_any_returns([self.firings["Paint"]._flight])


@pytest.mark.parametrize("taken_out", [False, True], ids=["stays", "is taken out"])
def test_a_net_whose_firings_another_call_ended_keeps_its_place_in_the_order(
    taken_out: bool, monkeypatch: pytest.MonkeyPatch,
):
    """In the turn of ``Park``, the program cancels ``Soak``'s task, and a catch-up of the
    net around ends ``Soak`` and ``Paint``, all its net has in flight. The cancel hands them
    back before ``Rinse``, though their net has nothing left to cancel; or last, where the
    program then takes their net out of the tree."""
    lots = Lots()

    async def meanwhile() -> None:
        await lots.paint_returns()
        soak = lots.firings["Soak"]._flight
        assert soak is not None and soak.task is not None
        soak.task.cancel()
        await asyncio.wait([soak.task])
        assert names(await NetOperations.catch_up(lots.net)) == ["Park"], "its own net's alone"
        if taken_out:
            place = lots.net.place("Lots")
            NestedNets.remove(lots.net, "Lots", place.token_ids[0])

    async def go() -> list[str]:
        in_the_turn(monkeypatch, meanwhile)
        await lots.launched()
        return names(await NetOperations.cancel_in_flight(lots.net))

    assert asyncio.run(go()) == (["Rinse", "Soak", "Paint"] if taken_out else ["Soak", "Paint", "Rinse"])


def raises_once(name: str) -> tuple[Callable[..., None], list[str]]:
    """An observer that raises as it is told the first failure of ``name``."""
    raised: list[str] = []

    def observer(event: Any, *_where: Any) -> None:
        if isinstance(event, Failed) and event.transition == name and not raised:
            raised.append(name)
            raise ValueError("the observer raised")

    return observer, raised


async def in_a_task_of_its_own(monkeypatch: pytest.MonkeyPatch, first: Callable[[], Awaitable[Any]],
                               returns: Callable[[], Awaitable[None]], second: Callable[[], Awaitable[Any]]) -> Any:
    """``first``, a cancel, with ``second`` made in its turn by another task, which another
    caller's call is: what is raised there leaves that call. What each came to."""
    turn = asyncio.Event()

    async def other() -> Any:
        await turn.wait()
        return await second()

    task = asyncio.ensure_future(other())
    await asyncio.sleep(0)

    async def meanwhile() -> None:
        await returns()
        turn.set()
        await asyncio.wait([task])

    in_the_turn(monkeypatch, meanwhile)
    return await first(), task


@pytest.mark.parametrize("second", ["catch_up", "cancel_in_flight"])
def test_what_a_call_that_raised_did_not_hand_back_the_cancel_that_asked_does(
    second: str, monkeypatch: pytest.MonkeyPatch,
):
    """The second call ends ``Park`` and ``Paint``, and an observer raises as it is told
    ``Paint``'s end: that call hands back nothing, and the first cancel all of them."""
    yard = Yard()
    observer, raised = raises_once("Paint")
    NetOperations.observe(yard.net, observer, stop_on_failure=True)

    async def go() -> tuple[list[Firing], asyncio.Task]:
        await yard.launched()
        return await in_a_task_of_its_own(
            monkeypatch, lambda: NetOperations.cancel_in_flight(yard.net), yard.paint_returns,
            lambda: getattr(NetOperations, second)(yard.net),
        )

    handed, task = asyncio.run(go())
    assert raised and isinstance(task.exception(), ValueError)
    assert names(handed) == ["Park", "Paint", "Sand", "Oil"]


def test_a_call_whose_change_leaves_a_token_without_keys_hands_back_nothing(monkeypatch: pytest.MonkeyPatch):
    """A catch-up of the net around ends ``Park``, its own, and ``Paint`` inside, whose pot
    comes back: the key of the token around it fails, so the catch-up raises once whole."""
    lots = Lots()

    async def catches_up() -> None:
        lots.keyless = True
        try:
            await NetOperations.catch_up(lots.net)
        finally:
            lots.keyless = False

    async def go() -> tuple[list[Firing], asyncio.Task]:
        await lots.launched()
        return await in_a_task_of_its_own(
            monkeypatch, lambda: NetOperations.cancel_in_flight(lots.net), lots.paint_returns, catches_up,
        )

    handed, task = asyncio.run(go())
    assert isinstance(task.exception(), KeyFailedError)
    assert names(handed) == ["Park", "Soak", "Paint", "Rinse"]


def test_two_cancels_that_overlap_hand_back_each_firing_once(monkeypatch: pytest.MonkeyPatch):
    """Both ask every firing's cancel. The first ends ``Park``, and while it stops ``Soak``
    and ``Paint`` the second goes on, ends those and ``Rinse`` and answers: it hands back
    the three, and the first ``Park`` alone, which it had ended before the second looked."""
    lots = Lots(parks_on_a_thread=True)
    stop = Flights.stop
    turns: list[str] = []

    async def go() -> dict[str, list[str]]:
        on_its_way, goes_on = asyncio.Event(), asyncio.Event()
        second: list[asyncio.Task] = []

        async def cancels() -> list[str]:
            return names(await NetOperations.cancel_in_flight(lots.net))

        async def stop_then(flights: Any) -> None:
            await stop(flights)
            who = "second" if second and asyncio.current_task() is second[0] else "first"
            turns.append(who)
            if turns == ["first"]:  # ``Park``: the second begins, asks, and stops in its own turn
                second.append(asyncio.ensure_future(cancels()))
                await on_its_way.wait()
            elif turns == ["first", "second"]:
                on_its_way.set()
                await goes_on.wait()
            elif turns == ["first", "second", "first"]:  # ``Soak`` and ``Paint``: the second ends, first
                goes_on.set()
                await second[0]

        monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))
        await lots.launched()
        handed = {"first": await cancels()}
        lots.gate.set()
        return {**handed, "second": second[0].result()}

    assert asyncio.run(go()) == {"first": ["Park"], "second": ["Soak", "Paint", "Rinse"]}


def test_a_call_still_going_on_hands_back_what_it_ended(monkeypatch: pytest.MonkeyPatch):
    """The second cancel lands ``Park`` and ``Paint``, then gives a turn of its own, in which
    the first goes on and answers: the first leaves those two to the second."""
    yard = Yard()
    stop = Flights.stop

    async def go() -> dict[str, list[str]]:
        second: list[asyncio.Task] = []
        landed, first_done = asyncio.Event(), asyncio.Event()

        async def cancels() -> list[str]:
            return names(await NetOperations.cancel_in_flight(yard.net))

        async def stop_then(flights: Any) -> None:
            await stop(flights)
            if not second:
                await yard.paint_returns()
                second.append(asyncio.ensure_future(cancels()))
                await landed.wait()
            elif asyncio.current_task() is second[0]:
                landed.set()
                await first_done.wait()

        monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))
        await yard.launched()
        first = await cancels()
        first_done.set()
        return {"first": first, "second": await second[0]}

    assert asyncio.run(go()) == {"first": ["Sand", "Oil"], "second": ["Park", "Paint"]}
