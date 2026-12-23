"""``NetOperations.cancel_in_flight`` ends the firings under way in its net and the nets
inside it as it asks their cancels, once it has landed what returned, and no others: a
firing another call launches while the cancel gives a turn to an async function it stops
stays, in whichever net it is (rules/firing.md 23). It launches no try.

``Park``, async, gives the cancel its turn, which the test fills by wrapping the call that
gives it. No test waits by time: the clocks stand still or read a source moved by hand."""

import asyncio
import datetime
import threading
from typing import Any, Awaitable, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, Firing, ManualTime, Net, NetOperations, PassOn, Place, Port, SubnetPlace, Timings, Transition,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
KINDS = ["Pour", "Hold"]
NETS = ["Out", "A", "InA", "B"]


async def forever(x: int) -> None:
    await asyncio.Event().wait()


def one(name: str, function: Callable[..., Any], **more: Any) -> list[Any]:
    """The transition ``name``, which takes the one token of a place of its own."""
    return [Place(f"{name} in", int, [1]), Transition(name, function, inputs=[Arcs.take("x", f"{name} in")], **more)]


def nodes(net: str, limit: float = 600) -> list[Any]:
    """Of ``net``'s name: ``Park``, of the real-time ``limit``, and ``Pour``, async, which
    wait until they are cancelled, and ``Hold``, which waits for its launch."""
    return [
        *one(f"Park {net}", forever, real_time_limit=limit), *one(f"Pour {net}", forever),
        *one(f"Hold {net}", lambda x: None, waits_for_launch=True, inline=True),
    ]


async def fired(net: Net, transition: str) -> Firing:
    firing = await NetOperations.fire(net, transition)
    assert firing is not None
    return firing


def in_a_turn_of(
    monkeypatch: pytest.MonkeyPatch, given: str, net: Net, meanwhile: Callable[[], Awaitable[None]],
) -> list[bool]:
    """Fill the first turn a cancel gives a function of ``net`` as it stops it: ``"asked"``,
    once it has asked its cancels, or ``"landing"``, before. Whether it was given."""
    name = "stop" if given == "asked" else "_end_overdue"
    turn, done = getattr(Flights, name), []

    async def turn_then(flights: Any, *arguments: Any) -> Any:
        came = await turn(flights, *arguments)
        if not done and any(flight.net is net for flight in (flights if given == "asked" else [flights])):
            done.append(True)
            await meanwhile()
        return came

    monkeypatch.setattr(Flights, name, staticmethod(turn_then))
    return done


def how(firing: Firing) -> Optional[str]:
    """How it failed, ``None`` while it is under way."""
    return None if firing.outcome is None else firing.outcome.kind


class Nest:
    """``Out`` holds ``A`` and, after it, ``B``; ``A`` holds ``InA``. ``Park`` runs in each,
    out of real time a minute on where ``overdue``."""

    def __init__(self, overdue: str = "") -> None:
        self.nets: dict[str, Net] = {}
        self.source = ManualTime(NINE)
        for name, inside in (("InA", []), ("A", ["InA"]), ("B", []), ("Out", ["A", "B"])):
            self.nets[name] = NetOperations.build([
                *nodes(name, 60 if name == overdue else 600), *(SubnetPlace(f"{each} place", self.nets[each]) for each in inside),
            ], exposed=True, clock=Clock.simulated(NINE, source=self.source))
        self.parked: dict[str, Firing] = {}

    async def parks(self) -> None:
        for name in NETS:
            self.parked[name] = await fired(self.nets[name], f"Park {name}")
        await asyncio.sleep(0)  # each begins


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("where", NETS)
@pytest.mark.parametrize("turn", NETS)
def test_a_firing_launched_in_a_turn_of_the_cancel_stays_in_whichever_net_it_is(
    turn: str, where: str, kind: str, monkeypatch: pytest.MonkeyPatch,
):
    async def go() -> None:
        nest, late = Nest(), []
        await nest.parks()

        async def meanwhile() -> None:
            late.append(await fired(nest.nets[where], f"{kind} {where}"))

        in_a_turn_of(monkeypatch, "asked", nest.nets[turn], meanwhile)
        handed = await NetOperations.cancel_in_flight(nest.nets["Out"])
        assert handed == list(nest.parked.values()) and {how(each) for each in handed} == {"cancelled"}
        [firing] = late
        assert how(firing) is None and firing._flight.cancel is None, "no cancel of it was asked"
        assert await NetOperations.cancel_in_flight(nest.nets["Out"]) == [firing], "the next cancel's"

    asyncio.run(go())


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("where", NETS)
def test_a_firing_launched_while_the_cancel_still_lands_is_the_cancel_s(
    where: str, kind: str, monkeypatch: pytest.MonkeyPatch,
):
    """``Park`` of ``Out`` is out of time: the cancel fails it, before it asks."""
    async def go() -> None:
        nest, late = Nest(overdue="Out"), []
        await nest.parks()
        nest.source.move_on(MINUTE)

        async def meanwhile() -> None:
            late.append(await fired(nest.nets[where], f"{kind} {where}"))

        in_a_turn_of(monkeypatch, "landing", nest.nets["Out"], meanwhile)
        handed = await NetOperations.cancel_in_flight(nest.nets["Out"])
        [firing] = late
        assert how(nest.parked["Out"]) == "timed_out" and how(firing) == "cancelled" and firing in handed

    asyncio.run(go())


def test_in_a_net_a_firing_held_as_the_cancel_asked_only_what_was_under_way_ends(monkeypatch: pytest.MonkeyPatch):
    """``Move``, reserved, holds ``Bay``'s net, where ``Hold`` is reserved. The cancel ends
    ``Move``, and in the turn of ``Yard``'s net, before it comes to ``Bay``'s, ``Pour`` is
    launched there."""
    async def go() -> None:
        yard, bay = (NetOperations.build(nodes(name), exposed=True) for name in ("Yard", "Bay"))
        net = NetOperations.build([
            SubnetPlace("Yard", yard), Place("Bay", Net, [bay], nested=True, stepping="passive"),
            Transition("Move", lambda bay: PassOn(bay), inputs=[Arcs.take("bay", "Bay")],
                       outputs=[Arcs.output("out", "Bay", passes_on="bay")], waits_for_launch=True, inline=True),
        ], exposed=True)
        hold, move, park = await fired(bay, "Hold Bay"), await fired(net, "Move"), await fired(yard, "Park Yard")
        asked, late = [], []

        async def meanwhile() -> None:
            asked.append(hold._flight.cancel)
            late.append(await fired(bay, "Pour Bay"))

        in_a_turn_of(monkeypatch, "asked", yard, meanwhile)
        assert await NetOperations.cancel_in_flight(net) == [move, park, hold]
        assert asked == [True], "asked with the others, though a firing held its net"
        assert how(hold) == "cancelled" and how(late[0]) is None

    asyncio.run(go())


def test_a_firing_whose_net_another_call_moves_in_a_turn_is_cancelled_where_it_is(monkeypatch: pytest.MonkeyPatch):
    """In ``A``'s turn ``Move`` passes ``Bay``'s net, where ``Hold`` is reserved, out of
    ``A`` through a port into ``Out``, whose nets the cancel looked for before."""
    async def go() -> None:
        bay = NetOperations.build(nodes("Bay"), exposed=True)
        a = NetOperations.build([
            *nodes("A"), Place("Bay", Net, [bay], nested=True, stepping="passive", port=True),
        ], exposed=True)
        net = NetOperations.build([
            SubnetPlace("A", a, stepping="passive"), Place("Moved", Net, nested=True, stepping="passive"),
            Transition("Move", lambda bay: PassOn(bay), inputs=[Arcs.take("bay", Port("A", "Bay"))],
                       outputs=[Arcs.output("out", "Moved", passes_on="bay")], inline=True),
        ], exposed=True)
        hold, park = await fired(bay, "Hold Bay"), await fired(a, "Park A")

        async def meanwhile() -> None:
            assert (await fired(net, "Move")).ended

        in_a_turn_of(monkeypatch, "asked", a, meanwhile)
        assert await NetOperations.cancel_in_flight(net) == [park, hold]
        assert net.place("Moved").tokens == [bay] and how(hold) == "cancelled"

    asyncio.run(go())


@pytest.mark.parametrize("state", ["reserved", "in flight"])
@pytest.mark.parametrize("holds", ["reads", "takes"])
@pytest.mark.parametrize("beside", [True, False], ids=["beside the turn's net", "inside it"])
def test_a_firing_whose_net_a_later_one_holds_ends_once_that_one_lets_go(
    beside: bool, holds: str, state: str, monkeypatch: pytest.MonkeyPatch,
):
    """``Move``, launched in the turn of ``Yard``'s net, holds ``Bay``'s, where ``Hold`` was
    reserved as the cancel asked: nothing changes there until ``Move`` has landed, so the
    cancel hands ``Hold`` back under way, its cancel asked (rules/nets-inside-nets.md 20).
    The cancel has looked for ``Bay``'s net where it is beside ``Yard``'s, and looks for it
    later where it is inside. ``Move`` stays, and lands what it took."""
    async def go() -> None:
        bay, gate = NetOperations.build(nodes("Bay"), exposed=True), threading.Event()

        def move(bay: Net) -> Any:
            assert gate.wait(5), "the test never opened the gate"
            return PassOn(bay) if holds == "takes" else None

        moving = [Place("Bay", Net, [bay], nested=True, stepping="passive"), Transition(
            "Move", move, inputs=[Arcs.take("bay", "Bay") if holds == "takes" else Arcs.read("bay", "Bay")],
            outputs=[Arcs.output("out", "Bay", passes_on="bay")] if holds == "takes" else [],
            waits_for_launch=state == "reserved",
        )]
        yard = NetOperations.build([*nodes("Yard"), *([] if beside else moving)], exposed=True)
        net = NetOperations.build([SubnetPlace("Yard", yard), *(moving if beside else [])], exposed=True)
        around = net if beside else yard
        hold, park, late = await fired(bay, "Hold Bay"), await fired(yard, "Park Yard"), []

        async def meanwhile() -> None:
            late.append(await fired(around, "Move"))

        in_a_turn_of(monkeypatch, "asked", yard, meanwhile)
        assert await NetOperations.cancel_in_flight(net) == [park, hold]
        [move_firing] = late
        await NetOperations.catch_up(net)
        assert how(hold) is None and hold.reserved and bay.place("Hold Bay in").tokens == []
        assert move_firing.outcome is None
        if state == "reserved":
            await NetOperations.launch(around, "Move")
        gate.set()
        [outcome] = await NetOperations.wait(around, [move_firing])
        assert outcome is not None and outcome.landed and around.place("Bay").tokens == [bay]
        assert how(hold) == "cancelled" and bay.place("Hold Bay in").tokens == [1], "ended by the call that landed Move"

    asyncio.run(go())


@pytest.mark.parametrize("holds", ["reads", "takes"])
def test_a_firing_left_as_its_own_net_was_cancelled_ends_once_the_one_that_holds_it_is_cancelled(
    holds: str, monkeypatch: pytest.MonkeyPatch,
):
    """The program cancels all under way in ``Bay``'s net, and in ``Park``'s turn there
    reserves ``Move``, which holds that net. Its own cancel lets go, and the next call that
    lands ends ``Hold``."""
    async def go() -> None:
        bay = NetOperations.build(nodes("Bay"), exposed=True)
        net = NetOperations.build([Place("Bay", Net, [bay], nested=True, stepping="passive"), Transition(
            "Move", lambda bay: PassOn(bay) if holds == "takes" else None, inline=True, waits_for_launch=True,
            inputs=[Arcs.take("bay", "Bay") if holds == "takes" else Arcs.read("bay", "Bay")],
            outputs=[Arcs.output("out", "Bay", passes_on="bay")] if holds == "takes" else [],
        )], exposed=True)
        park, hold, late = await fired(bay, "Park Bay"), await fired(bay, "Hold Bay"), []
        await asyncio.sleep(0)  # ``Park`` begins

        async def meanwhile() -> None:
            late.append(await fired(net, "Move"))

        in_a_turn_of(monkeypatch, "asked", bay, meanwhile)
        assert await NetOperations.cancel_in_flight(bay) == [park, hold]
        assert how(park) == "cancelled" and how(hold) is None and hold.reserved
        await NetOperations.cancel(net, "Move")
        assert how(late[0]) == "cancelled" and how(hold) is None, "the cancel had looked before it let the net go"
        assert await NetOperations.catch_up(bay) == [hold] and how(hold) == "cancelled"

    asyncio.run(go())


def test_a_later_firing_that_failed_between_tries_is_not_the_cancel_s(monkeypatch: pytest.MonkeyPatch):
    """``Charge``, launched in ``A``'s turn, waits between tries past its deadline as the
    cancel comes to ``B``, its net: it fails at the next call that lands."""
    async def go() -> None:
        def declined(x: int) -> None:
            raise ValueError("declined")

        a = NetOperations.build(nodes("A"), exposed=True)
        b = NetOperations.build([*nodes("B"), *one(
            "Charge", declined, inline=True, tries=2, wait_between_tries=Timings.after(2 * MINUTE),
            net_time_deadline=Timings.after(MINUTE),
        )], exposed=True)
        net = NetOperations.build([SubnetPlace("A", a), SubnetPlace("B", b)], exposed=True, clock=Clock.simulated(NINE))
        parked, late = [await fired(a, "Park A"), await fired(b, "Park B")], []

        async def meanwhile() -> None:
            late.append(await fired(b, "Charge"))
            NetOperations.advance(net, by=MINUTE)

        in_a_turn_of(monkeypatch, "asked", a, meanwhile)
        assert await NetOperations.cancel_in_flight(net) == parked and late[0].outcome is None
        assert await NetOperations.catch_up(b) == late and how(late[0]) == "deadline_passed"

    asyncio.run(go())


@pytest.mark.parametrize("of", ["Till", "Out"])
def test_a_cancel_of_all_under_way_launches_no_try(of: str):
    """``Charge``'s next try is due in both nets: the cancel ends it in the nets it cancels,
    and in the net around it stays due, for the next call that lands."""
    async def go() -> None:
        tried: list[str] = []

        def charge(name: str) -> list[Any]:
            def declined(x: int) -> None:
                tried.append(name)
                raise ValueError("declined")
            return one(f"Charge {name}", declined, inline=True, tries=3, wait_between_tries=Timings.after(MINUTE))

        till = NetOperations.build(charge("Till"), exposed=True)
        net = NetOperations.build([*charge("Out"), SubnetPlace("Till", till)], exposed=True, clock=Clock.simulated(NINE))
        nets = {"Till": till, "Out": net}
        firings = {name: await fired(nets[name], f"Charge {name}") for name in nets}
        NetOperations.advance(net, by=MINUTE)
        await NetOperations.cancel_in_flight(nets[of])
        assert tried == ["Till", "Out"] and how(firings["Till"]) == "cancelled"
        if of == "Till":
            assert how(firings["Out"]) is None
            await NetOperations.catch_up(net)
            assert tried == ["Till", "Out", "Out"]
        else:
            assert how(firings["Out"]) == "cancelled"

    asyncio.run(go())
