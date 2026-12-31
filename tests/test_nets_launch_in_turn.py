"""A net and the autonomous nets directly inside it launch in turn, in a fire that leaves the
choice to the net and in both kinds of run, and a driven net launches only for the program
(``rules/nets-inside-nets.md`` 1 and 20 to 23).

``Depot`` has the places ``Vans`` and then ``Lorries``, both of nets, and its own transition
``Check in``. Each vehicle carries a net whose transition is ``Load``. A test reads the names
of the nets that launched, in the order they did. Rust has a test of each name here, without
its ``test_``."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional, Union

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, ExternalState, Failed, Filters, FiringCounts, Launched, NestedNets, Net, NetHeldError, NetOperations, PassOn, Place,
    Port, QuantitativePlace, Results, RunContext, Runner, SubnetPlace, Timings, Transition, TransitionFailedError, petri_net,
)
from petritype.core.events import Reserved, TryLaunched
from petritype.core.net_components import Firable
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

NINE = datetime.datetime(2026, 12, 30, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MANY = 9  # more than any test here fires
ONE_AT_A_TIME = pytest.mark.parametrize("way", ["fires", "a run"])


def same(box: int) -> int:
    return box


def sinks(box: int) -> None:
    pass


class Vehicle(BaseModel):
    """A token that carries ``nets``, in their order."""

    nets: dict[str, Net]

    def __petritype_nets__(self) -> dict[str, Net]:
        return self.nets


def carrying(
    boxes: int = MANY, *more: Any, load: Callable = sinks, filter: Any = None, clock: Optional[Clock] = None, **declared: Any,
) -> Net:
    """A net with ``boxes`` in ``Boxes``, a port, each of which ``Load`` takes, by ``filter`` if
    given; ``more`` are places and transitions declared after it."""
    declared.setdefault("inline", True)
    return NetOperations.build([
        Place("Boxes", int, list(range(boxes)), port=True), *more,
        Transition("Load", load, inputs=[Arcs.take("box", "Boxes", filter=filter)], **declared),
    ], exposed=True, clock=clock)


def depot(
    vans: Any, lorries: Any, papers: int = MANY, *more: Any, autonomous: bool = True, clock: Optional[Clock] = None, **declared: Any,
) -> Net:
    """The depot, with a ``Check in`` for each of ``papers``. ``autonomous`` is of ``Vans``."""
    vans, lorries = list(vans), list(lorries)
    kind = Union[Net, Vehicle] if any(isinstance(each, Vehicle) for each in vans) else Net
    return NetOperations.build([
        Place("Vans", kind, vans, nested=True, autonomous=autonomous), Place("Lorries", kind, lorries, nested=True),
        Place("Papers", int, list(range(papers))), *more,
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")], **declared),
    ], exposed=True, clock=clock or Clock.simulated(NINE))


def listening(net: Net, names: dict[str, Net]) -> list[str]:
    """The name of each net of ``names`` that launches or reserves a firing from now on, ``Depot``
    for ``net`` itself."""
    named = {net.net_id: "Depot", **{inner.net_id: name for name, inner in names.items()}}
    heard: list[str] = []

    def observe(event: Any, _path: Any, where: Net) -> None:
        event = getattr(event, "event", event)
        if isinstance(event, Reserved) or isinstance(event, Launched) and event.tokens is not None:
            heard.append(named[where.net_id])

    NetOperations.observe(net, observe)
    return heard


async def one_at_a_time(net: Net, way: str, firings: int, **options: Any) -> None:
    """``firings`` fires that leave the choice to ``net``, or a run of as many, one at a time."""
    if way == "a run":
        await Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL, **options), stop_after_n_firings=firings)
        return
    for _ in range(firings):
        await NetOperations.fire(net, **options)


async def together(net: Net, firings: Optional[int] = None) -> None:
    await Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=firings)


def fleet(**declared: Any) -> tuple[Net, dict[str, Net]]:
    names = {name: carrying() for name in ("van 1", "van 2", "lorry 1")}
    return depot([names["van 1"], names["van 2"]], [names["lorry 1"]], **declared), names


def in_subnet_places(vans: dict[str, Net], autonomous: bool = True) -> Net:
    """A depot whose places are subnet places, one for each net."""
    return NetOperations.build([
        *[SubnetPlace(name, net, autonomous=autonomous or name.startswith("lorry")) for name, net in vans.items()],
        Place("Papers", int, list(range(MANY))),
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")]),
    ], exposed=True)


def trailing(boxes: int = MANY) -> tuple[Net, Net]:
    """A van's net that carries a trailer's, and the trailer's."""
    trailer = carrying()
    return carrying(boxes, Place("Hitch", Net, [trailer], nested=True)), trailer


# --- the order of turns, one firing at a time ---------------------------------------------------


@ONE_AT_A_TIME
def test_a_net_and_its_nets_launch_in_turn(way: str):
    net, names = fleet()
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 8))
    assert heard == ["Depot", "van 1", "van 2", "lorry 1"] * 2


@ONE_AT_A_TIME
def test_several_nets_of_one_token_have_turns_in_the_order_the_token_gives(way: str):
    names = {name: carrying() for name in ("cab", "hold", "van 2", "lorry 1")}
    van_1 = Vehicle(nets={name: names[name] for name in ("cab", "hold")})
    net = depot([van_1, names["van 2"]], [names["lorry 1"]])
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 6))
    assert heard == ["Depot", "cab", "hold", "van 2", "lorry 1", "Depot"]


@ONE_AT_A_TIME
def test_a_net_inside_passes_its_turn_on_by_its_own_round(way: str):
    van_1, trailer = trailing()
    names = {"van 1": van_1, "trailer": trailer, "van 2": carrying(), "lorry 1": carrying()}
    net = depot([van_1, names["van 2"]], [names["lorry 1"]], papers=MANY)
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 16))
    assert heard == ["Depot", "van 1", "van 2", "lorry 1", "Depot", "trailer", "van 2", "lorry 1"] * 2


@ONE_AT_A_TIME
def test_a_net_inside_that_can_launch_nothing_itself_passes_its_turn_on(way: str):
    van_1, trailer = trailing(boxes=0)
    names = {"van 1": van_1, "trailer": trailer, "van 2": carrying(), "lorry 1": carrying()}
    net = depot([van_1, names["van 2"]], [names["lorry 1"]])
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 8))
    assert heard == ["Depot", "trailer", "van 2", "lorry 1"] * 2


@ONE_AT_A_TIME
def test_a_member_that_can_launch_nothing_is_passed_over_and_keeps_its_place(way: str):
    names = {"van 1": carrying(0), "van 2": carrying(), "lorry 1": carrying()}
    net = depot([names["van 1"], names["van 2"]], [names["lorry 1"]])
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 3))
    NestedNets.put(names["van 1"], "Boxes", [1, 2])
    asyncio.run(one_at_a_time(net, way, 3))
    assert heard == ["Depot", "van 2", "lorry 1", "Depot", "van 1", "van 2"]


async def _not_yet_due(way: str) -> list[str]:
    names = {"van 1": carrying(timing=Timings.after(MINUTE)), "van 2": carrying(), "lorry 1": carrying()}
    net = depot([names["van 1"], names["van 2"]], [names["lorry 1"]])
    heard = listening(net, names)
    await one_at_a_time(net, way, 3)
    NetOperations.advance(net, by=MINUTE)
    await one_at_a_time(net, way, 3)
    return heard


async def _short_of_a_thread(way: str) -> list[str]:
    """``Sweep``, in the driven net of ``Yard``, has the one thread until lorry 1 has launched."""
    gate = threading.Event()
    sweeps = NetOperations.build([
        Place("Leaves", int, [1]),
        Transition("Sweep", lambda leaf: None if gate.wait(10) else 1 / 0, inputs=[Arcs.take("leaf", "Leaves")]),
    ])
    names = {"van 1": carrying(inline=False), "van 2": carrying(), "lorry 1": carrying(), "yard": sweeps}
    net = depot(
        [names["van 1"], names["van 2"]], [names["lorry 1"]], MANY, Place("Yard", Net, [sweeps], nested=True, autonomous=False),
    )
    sweeping = await NetOperations.fire(sweeps, "Sweep", threads=1)
    assert sweeping is not None
    heard = listening(net, names)
    NetOperations.observe(net, lambda *_told: gate.set() if len(heard) == 3 else None)
    await one_at_a_time(net, way, 3, threads=1)
    await NetOperations.wait(net, [sweeping])
    await one_at_a_time(net, way, 3, threads=1)
    return heard


async def _held_still(way: str) -> list[str]:
    """``Scrap`` waits for van 1, in which ``Refuel`` is in flight, and holds its net still. It is
    switched off once lorry 1 has launched."""
    gate = asyncio.Event()

    async def refuels(tank: int) -> None:
        await asyncio.wait_for(gate.wait(), 10)

    van_1 = carrying(MANY, Place("Tank", int, [1]), Transition("Refuel", refuels, inputs=[Arcs.take("tank", "Tank")]))
    names = {"van 1": van_1, "van 2": carrying(), "lorry 1": carrying()}
    net = depot(
        [van_1, names["van 2"]], [names["lorry 1"]], MANY,
        Transition("Scrap", lambda van: None, inline=True, inputs=[
            Arcs.take("van", "Vans", filter=Filters.function(lambda van: van is van_1, name="is van 1")),
        ]),
    )
    refuelling = await NetOperations.fire(van_1, "Refuel")
    assert refuelling is not None
    heard = listening(net, names)
    NetOperations.observe(net, lambda *_told: gate.set() if len(heard) == 3 else None)
    await one_at_a_time(net, way, 3)
    NetOperations.switch_off(net, "Scrap")
    await NetOperations.wait(net, [refuelling])
    await one_at_a_time(net, way, 3)
    return heard


@ONE_AT_A_TIME
@pytest.mark.parametrize("why", [_held_still, _short_of_a_thread, _not_yet_due], ids=lambda why: why.__name__.strip("_"))
def test_a_net_that_is_held_or_waits_for_a_thread_or_its_time_is_passed_over(why: Callable, way: str):
    assert asyncio.run(why(way)) == ["Depot", "van 2", "lorry 1", "Depot", "van 1", "van 2"]


# --- a net that a fire's own offer lets go -------------------------------------------------------


def held_by_scrap(vans: dict[str, Net], held: str, papers: int, *more: Any) -> Net:
    """A depot of ``vans`` whose ``Scrap`` waits for the one named ``held``, a van of ``refuelling``."""
    return depot(vans.values(), [], papers, *more, Transition("Scrap", lambda van: None, inline=True, inputs=[
        Arcs.take("van", "Vans", filter=Filters.function(lambda van: van is vans[held], name="is the one to scrap")),
    ]))


def refuelling(boxes: int = MANY, first: bool = False, **declared: Any) -> tuple[Net, asyncio.Event]:
    """A van in which ``Refuel`` waits, once fired, at the gate handed back. The van chooses it before
    ``Load`` where it is to come ``first``."""
    gate = asyncio.Event()

    async def refuels(tank: int) -> None:
        await asyncio.wait_for(gate.wait(), 10)

    refuel = Transition("Refuel", refuels, priority=int(first), inputs=[Arcs.take("tank", "Tank")])
    return carrying(boxes, Place("Tank", int, [1]), refuel, **declared), gate


async def let_go(net: Net, van: Net, gate: asyncio.Event, fires: int, around: Optional[Net] = None) -> None:
    """``fires`` fires that leave the choice to ``net``, or to the net ``around`` it, with ``Refuel`` in
    flight in ``van``. The first launches in ``net`` itself, whose ``Scrap`` holds the van still from
    then on. ``Refuel`` then lands and ``Scrap`` is switched off, so that nothing but the next offer of
    ``net`` is left to let go of the van."""
    refuel = await NetOperations.fire(van, "Refuel")
    assert refuel is not None
    await one_at_a_time(around or net, "fires", fires)
    assert Firable.holder(van) is not None
    gate.set()
    await NetOperations.wait(net, [refuel])
    NetOperations.switch_off(net, "Scrap")


async def _in_the_library(way: str, levels: int) -> list[str]:
    van_1, gate = refuelling()
    net = held_by_scrap({"van 1": van_1}, "van 1", 1)
    outer = NetOperations.build([Place("Depots", Net, [net], nested=True)], exposed=True) if levels == 2 else net
    await let_go(net, van_1, gate, 1, outer)
    heard = listening(outer, {"van 1": van_1, "Depot": net})
    await one_at_a_time(outer, way, 1)
    NestedNets.put(net, "Papers", [2])
    await one_at_a_time(outer, way, 1)
    return heard


async def _in_the_runner() -> list[str]:
    """The requests fire ``Check in``, ``Refuel`` and ``Check in`` first, since a ``fire`` of the runner
    names no transition of a net inside."""
    van_1, gate = refuelling(first=True)
    net = held_by_scrap({"van 1": van_1}, "van 1", 2)

    @petri_net(name="depot")
    def factory() -> Net:
        return net

    owner = Owner(Registry.from_factories([factory]))
    heard: list[str] = []

    async def ask(method: str, **params: Any) -> Any:
        out = await owner.handle({"id": "1", "method": method, "params": params})
        [answer] = [line for line in out.lines if "id" in line]
        assert "result" in answer, answer
        if method == "fire" and not params:
            firings = answer["result"]["firings"]
            heard.extend("van 1" if firing.get("path") else "Depot" for firing in firings)
        return out

    await ask("load", net="depot")
    await ask("switch_off", transition="Scrap")
    await ask("fire")
    [refuel] = (await ask("fire")).launches
    await ask("switch_on", transition="Scrap")
    await ask("fire")
    assert heard == ["Depot", "van 1", "Depot"] and Firable.holder(van_1) is not None
    heard.clear()
    gate.set()
    await owner.completed(await refuel.coroutine)
    await ask("switch_off", transition="Scrap")
    await ask("fire")
    await ask("inject", place="Papers", token=2)
    await ask("fire")
    return heard


@pytest.mark.parametrize("told", [
    lambda: _in_the_library("fires", 1), lambda: _in_the_library("a run", 1), lambda: _in_the_library("fires", 2), _in_the_runner,
], ids=["a fire", "a run", "two levels down", "the runner"])
def test_a_fire_launches_in_a_net_that_its_own_first_offer_let_go(told: Callable):
    """The depot comes after van 1 in the round and has nothing to launch itself. The turn is van
    1's, so the depot has the next one."""
    assert asyncio.run(told()) == ["van 1", "Depot"]


@ONE_AT_A_TIME
def test_a_net_let_go_launches_before_the_nets_behind_the_net_around_it(way: str):
    """Van 1 had the last turn, so the round goes on with van 2, then the depot, then van 1. The offer
    of the depot, which has nothing to launch, lets go of van 2."""
    van_2, gate = refuelling()
    names = {"van 1": carrying(), "van 2": van_2}
    net = held_by_scrap(names, "van 2", 1)

    async def main() -> list[str]:
        await let_go(net, van_2, gate, 2)
        heard = listening(net, names)
        await one_at_a_time(net, way, 2)
        return heard

    assert asyncio.run(main()) == ["van 2", "van 1"]


@ONE_AT_A_TIME
def test_nets_let_go_by_one_offer_launch_in_the_order_of_the_round(way: str):
    van_1, gate = refuelling()
    van_2, other_gate = refuelling()
    vans = {"van 1": van_1, "van 2": van_2}
    net = held_by_scrap(vans, "van 1", 1, Transition("Tow", lambda van: None, inline=True, inputs=[
        Arcs.take("van", "Vans", filter=Filters.function(lambda van: van is van_2, name="is van 2")),
    ]))

    async def main() -> list[str]:
        refuel = await NetOperations.fire(van_2, "Refuel")
        assert refuel is not None
        await let_go(net, van_1, gate, 1)
        assert Firable.holder(van_2) is not None
        other_gate.set()
        await NetOperations.wait(net, [refuel])
        NetOperations.switch_off(net, "Tow")
        heard = listening(net, vans)
        await one_at_a_time(net, way, 2)
        return heard

    assert asyncio.run(main()) == ["van 1", "van 2"]


@ONE_AT_A_TIME
def test_a_net_that_lets_another_go_and_can_launch_itself_has_its_turn(way: str):
    van_1, gate = refuelling()
    net = held_by_scrap({"van 1": van_1}, "van 1", MANY)

    async def main() -> list[str]:
        await let_go(net, van_1, gate, 1)
        heard = listening(net, {"van 1": van_1})
        await one_at_a_time(net, way, 2)
        return heard

    assert asyncio.run(main()) == ["Depot", "van 1"]


def test_a_fire_asks_no_net_twice_though_its_offer_lets_another_go():
    """``Load`` of every van reads outside state, so the library keeps no answer of its filter. Van 1
    can launch nothing, van 2 is let go and can launch nothing either, and van 3 stays held."""
    asked: list[str] = []

    def loading(name: str) -> dict[str, Any]:
        return {"reads_external_state": ExternalState(what="the weather"), "filter": Filters.function(
            lambda box: asked.append(name) is not None, name=f"the weather allows {name}",
        )}

    van_2, gate = refuelling(1, **loading("van 2"))
    van_3, other_gate = refuelling(1, **loading("van 3"))
    vans = {"van 1": carrying(1, **loading("van 1")), "van 2": van_2, "van 3": van_3}
    net = held_by_scrap(vans, "van 2", 1, Transition("Tow", lambda van: None, inline=True, inputs=[
        Arcs.take("van", "Vans", filter=Filters.function(lambda van: van is van_3, name="is van 3")),
    ]))

    async def main() -> Optional[Any]:
        refuel = await NetOperations.fire(van_3, "Refuel")
        await let_go(net, van_2, gate, 1)
        asked.clear()
        found = await NetOperations.fire(net)
        other_gate.set()
        await NetOperations.wait(net, [refuel])
        return found

    assert asyncio.run(main()) is None
    assert asked == ["van 1", "van 2"]


@ONE_AT_A_TIME
@pytest.mark.parametrize("closes", [False, True])
def test_a_net_waits_first_for_what_is_due_in_the_net_that_its_next_offer_lets_go(way: str, closes: bool):
    """Van 1 had the last turn, and ``Load`` is due in both vans at one instant. The next offer of the
    depot lets go of van 2, whose turn then comes before van 1's. So the depot waits for van 2's
    ``Load``, or for ``Close``, its own, where that is due then too."""
    timing = Timings.after(MINUTE)
    van_2, gate = refuelling(timing=timing)
    van_1 = carrying(MANY, Place("Horn", int, [1]), Transition(
        "Hoot", sinks, inline=True, inputs=[Arcs.take("box", "Horn")],
    ), timing=timing)
    names = {"van 1": van_1, "van 2": van_2}
    close = [Place("Door", int, [1]), Transition(
        "Close", sinks, inline=True, timing=timing, inputs=[Arcs.take("box", "Door")],
    )] if closes else []
    net = held_by_scrap(names, "van 2", 1, *close)

    async def main() -> tuple[Any, list[str]]:
        await let_go(net, van_2, gate, 2)
        waits = NetOperations.waiting(net)
        NetOperations.advance(net, by=MINUTE)
        heard = listening(net, names)
        await one_at_a_time(net, way, 1)
        return waits, heard

    waits, heard = asyncio.run(main())
    assert isinstance(waits, ClockWaiting)
    assert (waits.transition, heard) == (("Close", ["Depot"]) if closes else ("Load", ["van 2"]))
    assert [step.token for step in waits.path] == ([] if closes else [net.place("Vans").token_ids[1]])


# --- a net let go two levels down ----------------------------------------------------------------


def yard_of(vans: dict[str, Net], held: str, papers: int, *in_the_yard: Any) -> tuple[Net, Net]:
    """A depot whose subnet ``Yard`` has ``vans`` at its port ``Bays``, and the yard. ``Scrap``, of the
    depot, waits for the van named ``held``."""
    yard = NetOperations.build([
        Place("Bays", Net, list(vans.values()), nested=True, port=True), *in_the_yard,
    ], exposed=True)
    return NetOperations.build([
        SubnetPlace("Yard", yard), Place("Papers", int, list(range(papers))),
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")]),
        Transition("Scrap", lambda van: None, inline=True, inputs=[
            Arcs.take("van", Port("Yard", "Bays"), filter=Filters.function(lambda van: van is vans[held], name="is the one")),
        ]),
    ], exposed=True), yard


@pytest.mark.parametrize("way", ["fires", "a run", "a concurrent run"])
def test_a_transition_that_waits_for_a_net_at_a_port_holds_that_net_still(way: str):
    """``Scrap`` waits for the van at the port of the yard, and nothing else is left to launch but ``Load``
    in that van, which would load for ever: each round of the yard comes to it."""
    van_1, gate = refuelling()
    net, _yard = yard_of({"van 1": van_1}, "van 1", 1)

    async def main() -> list[str]:
        refuel = await NetOperations.fire(van_1, "Refuel")
        assert refuel is not None
        heard = listening(net, {"van 1": van_1})
        await NetOperations.fire(net)
        with pytest.raises(NetHeldError, match="'Scrap'"):
            await NetOperations.fire(van_1)
        assert await NetOperations.fire(net) is None
        gate.set()
        await NetOperations.wait(net, [refuel])
        if way == "a concurrent run":
            await together(net, 1)
        else:
            await one_at_a_time(net, way, 1)
        return heard

    assert asyncio.run(main()) == ["Depot", "Depot"]


async def _yard_in_the_library(way: str) -> list[str]:
    van_1, gate = refuelling()
    vans = {"van 1": van_1, "van 2": carrying(0)}
    net, yard = yard_of(vans, "van 1", 1)
    await let_go(net, van_1, gate, 1)
    heard = listening(net, {**vans, "Yard": yard})
    await one_at_a_time(net, way, 1)
    NestedNets.put(net, "Papers", [2])
    NestedNets.put(vans["van 2"], "Boxes", [1])
    await one_at_a_time(net, way, 3)
    return heard


async def _yard_in_the_runner() -> list[str]:
    """The requests fire ``Check in``, ``Refuel`` and ``Check in`` first (``_in_the_runner``)."""
    van_1, gate = refuelling(first=True)
    vans = {"van 1": van_1, "van 2": carrying(0)}
    net, _yard = yard_of(vans, "van 1", 2)
    ids = {str(token): name for token, name in zip(net.place(Port("Yard", "Bays")).token_ids, vans)}

    @petri_net(name="depot")
    def factory() -> Net:
        return net

    owner = Owner(Registry.from_factories([factory]))
    heard: list[str] = []

    async def ask(method: str, **params: Any) -> Any:
        out = await owner.handle({"id": "1", "method": method, "params": params})
        [answer] = [line for line in out.lines if "id" in line]
        assert "result" in answer, answer
        if method == "fire" and not params:
            for firing in answer["result"]["firings"]:
                heard.append(ids[firing["path"][1]["token"]] if firing.get("path") else "Depot")
        return out

    await ask("load", net="depot")
    await ask("switch_off", transition="Scrap")
    await ask("fire")
    [refuel] = (await ask("fire")).launches
    await ask("switch_on", transition="Scrap")
    await ask("fire")
    assert heard == ["Depot", "van 1", "Depot"] and Firable.holder(van_1) is not None
    heard.clear()
    gate.set()
    await owner.completed(await refuel.coroutine)
    await ask("switch_off", transition="Scrap")
    await ask("fire")
    await ask("inject", place="Papers", token=2)
    NestedNets.put(vans["van 2"], "Boxes", [1])
    for _ in range(3):
        await ask("fire")
    return heard


@pytest.mark.parametrize("told", [
    lambda: _yard_in_the_library("fires"), lambda: _yard_in_the_library("a run"), _yard_in_the_runner,
], ids=["a fire", "a run", "the runner"])
def test_a_fire_launches_in_a_net_two_levels_down_that_its_offer_let_go(told: Callable):
    """The yard comes before the depot in the round, and passes van 1 over in its own round. The
    turn is the yard's in the depot's round, so the depot has the next one, and van 1's in the yard's, so
    van 2 comes after it there."""
    assert asyncio.run(told()) == ["van 1", "Depot", "van 2", "van 1"]


@ONE_AT_A_TIME
def test_nets_let_go_at_both_levels_launch_in_the_order_of_the_round(way: str):
    """``Yard``, ``Vans`` and ``Lorries`` come in that order. The offer of the depot lets go of van 1, in
    the yard, and of the van in ``Vans``, and the lorry comes after the depot, since it had the last turn."""
    van_1, gate = refuelling()
    van_2, other_gate = refuelling()
    lorry = carrying()
    names = {"van 1": van_1, "van 2": van_2, "lorry 1": lorry}
    yard = NetOperations.build([Place("Bays", Net, [van_1], nested=True, port=True)], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Yard", yard), Place("Vans", Net, [van_2], nested=True), Place("Lorries", Net, [lorry], nested=True),
        Place("Papers", int, [1]),
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")]),
        Transition("Scrap", lambda van: None, inline=True, inputs=[Arcs.take("van", Port("Yard", "Bays"))]),
        Transition("Tow", lambda van: None, inline=True, inputs=[Arcs.take("van", "Vans")]),
    ], exposed=True)

    async def main() -> list[str]:
        refuel = await NetOperations.fire(van_2, "Refuel")
        await let_go(net, van_1, gate, 2)
        other_gate.set()
        await NetOperations.wait(net, [refuel])
        NetOperations.switch_off(net, "Tow")
        heard = listening(net, names)
        await one_at_a_time(net, way, 3)
        return heard

    assert asyncio.run(main()) == ["van 1", "van 2", "lorry 1"]


def test_a_net_two_levels_down_that_is_still_held_is_passed_over_again():
    """The depot's offer ends the hold on van 1, in which nothing is left to load, and not that on van
    2, for which ``Tow`` waits. Van 2 launches once ``Tow`` is switched off."""
    van_1, gate = refuelling(0)
    van_2, other_gate = refuelling()
    vans = {"van 1": van_1, "van 2": van_2}
    yard = NetOperations.build([Place("Bays", Net, list(vans.values()), nested=True, port=True)], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Yard", yard), Place("Papers", int, [1]),
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")]),
        *[Transition(name, lambda van: None, inline=True, inputs=[
            Arcs.take("van", Port("Yard", "Bays"), filter=Filters.function(lambda van, on=on: van is vans[on], name=f"is {on}")),
        ]) for name, on in (("Scrap", "van 1"), ("Tow", "van 2"))],
    ], exposed=True)

    async def main() -> None:
        refuel = await NetOperations.fire(van_2, "Refuel")
        await let_go(net, van_1, gate, 1)
        heard = listening(net, vans)
        assert await NetOperations.fire(net) is None
        assert Firable.holder(van_1) is None and Firable.holder(van_2) is not None
        other_gate.set()
        await NetOperations.wait(net, [refuel])
        NetOperations.switch_off(net, "Tow")
        assert await NetOperations.fire(net) is not None
        assert heard == ["van 2"]

    asyncio.run(main())


def test_a_net_that_a_net_further_out_holds_is_let_go_by_that_net_alone():
    """The depot is in a region, whose ``Close`` waits for a van in the depot's yard, through no arc of the
    depot. So neither the yard's offer nor the depot's ends the hold on the depot, which a fire of the
    region ends."""
    van_1, gate = refuelling()
    net, _yard = yard_of({"van 1": van_1}, "van 1", 0)
    region = NetOperations.build([
        Place("Depots", Net, [net], nested=True), Place("Stamps", int, [1]),
        Transition("Stamp", sinks, inline=True, inputs=[Arcs.take("box", "Stamps")]),
        Transition("Close", lambda depot: None, inline=True, inputs=[Arcs.take("depot", "Depots")]),
    ], exposed=True)
    NetOperations.switch_off(net, "Scrap")

    async def main() -> None:
        refuel = await NetOperations.fire(van_1, "Refuel")
        await NetOperations.fire(region)
        assert Firable.holder(net) is not None
        gate.set()
        await NetOperations.wait(region, [refuel])
        NetOperations.switch_off(region, "Close")
        heard = listening(region, {"van 1": van_1})
        assert await NetOperations.fire(region) is not None
        assert heard == ["van 1"]

    asyncio.run(main())


def test_a_fire_asks_no_net_twice_though_a_net_two_levels_down_is_let_go():
    """``Load`` of every van and ``Sweep`` of the yard read outside state, so the library keeps no answer of
    their filters. None of them can launch, and van 3 stays held."""
    asked: list[str] = []

    def loading(name: str) -> dict[str, Any]:
        return {"reads_external_state": ExternalState(what="the weather"), "filter": Filters.function(
            lambda box: asked.append(name) is not None, name=f"the weather allows {name}",
        )}

    van_2, gate = refuelling(1, **loading("van 2"))
    van_3, other_gate = refuelling(1, **loading("van 3"))
    vans = {"van 1": carrying(1, **loading("van 1")), "van 2": van_2, "van 3": van_3}
    sweep = loading("the yard")
    yard = NetOperations.build([
        Place("Bays", Net, list(vans.values()), nested=True, port=True), Place("Leaves", int, [1]),
        Transition("Sweep", sinks, inline=True, reads_external_state=sweep["reads_external_state"],
                   inputs=[Arcs.take("box", "Leaves", filter=sweep["filter"])]),
    ], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Yard", yard), Place("Papers", int, [1]),
        Transition("Check in", sinks, inline=True, inputs=[Arcs.take("box", "Papers")]),
        *[Transition(name, lambda van: None, inline=True, inputs=[
            Arcs.take("van", Port("Yard", "Bays"), filter=Filters.function(lambda van, on=on: van is vans[on], name=f"is {on}")),
        ]) for name, on in (("Scrap", "van 2"), ("Tow", "van 3"))],
    ], exposed=True)

    async def main() -> Optional[Any]:
        refuel = await NetOperations.fire(van_3, "Refuel")
        await let_go(net, van_2, gate, 1)
        asked.clear()
        found = await NetOperations.fire(net)
        other_gate.set()
        await NetOperations.wait(net, [refuel])
        return found

    assert asyncio.run(main()) is None
    assert asked == ["the yard", "van 1", "van 2"]


# --- where a round resumes ----------------------------------------------------------------------


@ONE_AT_A_TIME
def test_a_round_begins_with_the_net_itself_when_the_member_of_the_last_turn_has_left(way: str):
    net, names = fleet()
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 2))
    NestedNets.take(net, "Vans", 1)
    asyncio.run(one_at_a_time(net, way, 3))
    assert heard == ["Depot", "van 1", "Depot", "van 2", "lorry 1"]


@ONE_AT_A_TIME
def test_a_round_resumes_after_a_member_that_moved(way: str):
    names = {name: carrying() for name in ("van 1", "van 2", "lorry 1")}
    net = depot(
        [names["van 1"], names["van 2"]], [names["lorry 1"]], MANY,
        Transition("Move", lambda van: PassOn(van), inline=True, priority=-1, inputs=[Arcs.take("van", "Vans")],
                   outputs=[Arcs.output("van", "Lorries", passes_on="van")]),
    )

    async def main() -> list[str]:
        heard = listening(net, names)
        await one_at_a_time(net, way, 2)
        assert heard == ["Depot", "van 1"]
        NetOperations.switch_off(net, "Check in")
        await NetOperations.fire(net, "Move")
        NetOperations.switch_off(net, "Move")
        NetOperations.switch_on(net, "Check in")
        heard.clear()
        await one_at_a_time(net, way, 5)
        return heard

    assert asyncio.run(main()) == ["Depot", "van 2", "lorry 1", "van 1", "Depot"]


@ONE_AT_A_TIME
def test_a_firing_that_fails_has_used_its_turn(way: str):
    names = {"van 1": carrying(load=lambda box: 1 / 0), "van 2": carrying(), "lorry 1": carrying()}
    net = depot([names["van 1"], names["van 2"]], [names["lorry 1"]])

    async def main() -> list[str]:
        heard = listening(net, names)
        if way == "a run":
            with pytest.raises(TransitionFailedError):
                await one_at_a_time(net, way, 2)
        else:  # whose handles tell the failure
            await one_at_a_time(net, way, 2)
        assert FiringCounts.of_net(names["van 1"]).failed == 1
        await one_at_a_time(net, way, 1)
        return heard

    assert asyncio.run(main()) == ["Depot", "van 1", "van 2"]


@ONE_AT_A_TIME
def test_a_firing_that_is_reserved_has_used_its_turn(way: str):
    names = {"van 1": carrying(waits_for_launch=True), "van 2": carrying(), "lorry 1": carrying()}
    net = depot([names["van 1"], names["van 2"]], [names["lorry 1"]])
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 3 if way == "fires" else 2))  # a run's limit counts launches
    assert heard == ["Depot", "van 1", "van 2"]


@ONE_AT_A_TIME
def test_a_step_and_a_fire_by_name_take_no_turn(way: str):
    net, names = fleet()

    async def main() -> list[str]:
        heard = listening(net, names)
        await one_at_a_time(net, way, 2)
        assert len(await NetOperations.step(net)) == 1
        assert await NetOperations.fire(net, "Check in") is not None
        await one_at_a_time(net, way, 1)
        return heard

    assert asyncio.run(main()) == ["Depot", "van 1", "Depot", "Depot", "van 2"]


def test_a_fire_and_both_kinds_of_run_continue_one_record():
    net, names = fleet()

    async def main() -> list[str]:
        heard = listening(net, names)
        await one_at_a_time(net, "fires", 1)
        await one_at_a_time(net, "a run", 1)
        await together(net, 3)
        await one_at_a_time(net, "fires", 1)
        return heard

    assert asyncio.run(main()) == ["Depot", "van 1", "van 2", "lorry 1", "Depot", "van 1"]


# --- a concurrent run ---------------------------------------------------------------------------


def test_a_round_of_a_concurrent_run_gives_every_member_a_turn():
    """``Check out`` is in the maximal step beside ``Check in``."""
    names = {name: carrying(1) for name in ("van 1", "van 2", "lorry 1")}
    net = depot(
        [names["van 1"], names["van 2"]], [names["lorry 1"]], 2, Place("Keys", int, [1, 2]),
        Transition("Check out", sinks, inline=True, inputs=[Arcs.take("box", "Keys")]),
    )
    NetOperations.switch_off(net, "Check out")

    async def main() -> list[str]:
        await NetOperations.fire(net)
        NetOperations.switch_on(net, "Check out")
        heard = listening(net, names)
        await together(net)
        return heard

    assert asyncio.run(main()) == ["van 1", "van 2", "lorry 1", "Depot", "Depot", "Depot"]


def test_a_round_of_a_concurrent_run_visits_again_until_nothing_launches():
    """``Close gate`` waits until no lorry has a box left, so the launch of lorry 1's last ``Load``
    lets it launch, in the next visit of the round. It is the net around that shows this: two nets
    inside share no place, so a launch in one lets nothing launch in the other."""
    lorry_1 = carrying(1)
    net = depot(
        [], [lorry_1], 0, Place("Gate", int, [1]),
        Transition("Close gate", sinks, inline=True, inputs=[
            Arcs.take("box", "Gate"),
            Arcs.inhibit("loaded", "Lorries", filter=Filters.function(lambda lorry: bool(lorry.place("Boxes").tokens), name="has a box")),
        ]),
    )
    told: list[tuple[str, str]] = []
    NetOperations.observe(net, lambda event, _path, _net: told.append((type(event).__name__, event.transition)) if hasattr(
        event, "transition") else None)
    asyncio.run(together(net))
    launched = [(kind, name) for kind, name in told if kind in ("Launched", "Landed")]
    assert launched == [("Launched", "Load"), ("Launched", "Close gate"), ("Landed", "Close gate"), ("Landed", "Load")]


@pytest.mark.parametrize("way", ["fires", "a run", "a concurrent run"])
def test_a_net_inside_that_never_rests_does_not_starve_the_net_around_it(way: str):
    van_1 = NetOperations.build([
        Place("Wheel", int, [0]),
        Transition("Load", same, inline=True, inputs=[Arcs.take("box", "Wheel")], outputs=[Arcs.output("box", "Wheel")]),
    ])
    net = depot([van_1], [], papers=3)
    heard = listening(net, {"van 1": van_1})
    asyncio.run(together(net, 6) if way == "a concurrent run" else one_at_a_time(net, way, 6))
    assert heard == ["Depot", "van 1"] * 3 and FiringCounts.of_transition(net, "Check in").landed == 3


# --- driven nets --------------------------------------------------------------------------------


async def _only_the_program_fires(net: Net, van_1: Net, names: dict[str, Net]) -> None:
    heard = listening(net, names)
    await one_at_a_time(net, "fires", 3)
    await NetOperations.step(net)
    await one_at_a_time(net, "a run", 3)
    await together(net, 3)
    assert set(heard) == {"Depot", "lorry 1"}
    heard.clear()
    for _ in range(3):
        assert await NetOperations.fire(van_1) is not None
    assert heard == ["van 1", "trailer", "van 1"], "its own round, by a fire that leaves the choice to it"


def test_a_driven_net_and_the_nets_inside_it_fire_only_for_the_program():
    van_1, trailer = trailing()
    names = {"van 1": van_1, "trailer": trailer, "lorry 1": carrying()}
    asyncio.run(_only_the_program_fires(depot([van_1], [names["lorry 1"]], autonomous=False), van_1, names))


@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_try_or_a_deadline_in_a_driven_net_is_served(mode: ExecutionMode):
    """Van 1's first try fails, its second is due after a minute, and its deadline passes half a
    minute later, before the third is due."""
    told: list[tuple[str, Any]] = []
    van_1 = carrying(
        1, load=lambda box: 1 / 0, tries=3, wait_between_tries=Timings.after(MINUTE), net_time_deadline=Timings.after(1.5 * MINUTE),
        switched_off_when_failed=True,
    )
    net = depot([van_1], [], papers=0, autonomous=False)

    async def main() -> None:
        await NetOperations.fire(van_1)
        NetOperations.observe(net, lambda event, _path, _net: told.append(
            (type(event).__name__, getattr(event, "kind", None))) if isinstance(event, (TryLaunched, Failed)) else None)
        await Runner.run(RunContext(net, mode=mode), until=NINE + MINUTE)
        assert told == [("TryLaunched", None)]
        await Runner.run(RunContext(net, mode=mode), until=NINE + 2 * MINUTE)

    asyncio.run(main())
    assert told == [("TryLaunched", None), ("Failed", "deadline_passed")]


@ONE_AT_A_TIME
def test_whether_nets_are_autonomous_is_changed_while_the_net_lives(way: str):
    """Van 1 leaves the round as its place becomes driven, so the round begins with Depot."""
    net, names = fleet()
    heard = listening(net, names)
    asyncio.run(one_at_a_time(net, way, 2))
    net.place("Vans").autonomous = False
    asyncio.run(one_at_a_time(net, way, 4))
    net.place("Vans").autonomous = True
    asyncio.run(one_at_a_time(net, way, 3))
    assert heard == ["Depot", "van 1", *["Depot", "lorry 1"] * 2, "Depot", "van 1", "van 2"]


# --- subnet places ------------------------------------------------------------------------------


@ONE_AT_A_TIME
@pytest.mark.parametrize("trailer", [False, True])
def test_a_subnet_place_has_turns_as_a_place_of_nets_does(trailer: bool, way: str):
    van_1, trailer_1 = trailing()
    names = {"van 1": van_1 if trailer else carrying(), "van 2": carrying(), "lorry 1": carrying()}
    net = in_subnet_places(names)
    heard = listening(net, {**names, "trailer": trailer_1})
    asyncio.run(one_at_a_time(net, way, 8))
    second = "trailer" if trailer else "van 1"
    assert heard == ["Depot", "van 1", "van 2", "lorry 1", "Depot", second, "van 2", "lorry 1"]


def test_a_driven_subnet_and_the_nets_inside_it_fire_only_for_the_program():
    van_1, trailer = trailing()
    names = {"van 1": van_1, "lorry 1": carrying()}
    asyncio.run(_only_the_program_fires(in_subnet_places(names, autonomous=False), van_1, {**names, "trailer": trailer}))


# --- who waits for whom, said by an arc ---------------------------------------------------------


WAYS: dict[str, Callable[[Net], Any]] = {
    "fires": lambda net: one_at_a_time(net, "fires", MANY), "a run": lambda net: Runner.run(RunContext(net)),
    "a concurrent run": lambda net: together(net),
}


async def _steps(net: Net) -> None:
    """Steps of the depot, and of the nets inside it, until nothing launches."""
    while [firing for each in (net, *[inner for _step, inner in NestedNets.walk(net)]) for firing in await NetOperations.step(each)]:
        pass


@pytest.mark.parametrize("way", [*WAYS, "steps"])
def test_an_arc_on_quiescent_lets_the_net_inside_finish_first(way: str):
    van_1 = carrying(3)
    left: list[int] = []

    def drives_off(van: Net) -> None:
        left.append(len(van.place("Boxes").tokens))

    net = depot([van_1], [], 0, Transition("Drive off", drives_off, inline=True, inputs=[
        Arcs.take("van", "Vans", filter=Filters.equal("quiescent", True)),
    ]))
    asyncio.run(_steps(net) if way == "steps" else WAYS[way](net))
    assert left == [0] and FiringCounts.of_transition(van_1, "Load").landed == 3


@pytest.mark.parametrize("way", WAYS)
def test_a_go_on_token_lets_the_net_around_finish_first(way: str):
    """``Send off``, of the lowest priority, puts the token that ``Load`` needs into the van's net."""
    van_1 = NetOperations.build([
        Place("Boxes", int, [1, 2]), Place("Go on", int, port=True),
        Transition("Load", lambda box, go: Results(go=go), inline=True, inputs=[Arcs.take("box", "Boxes"), Arcs.take("go", "Go on")],
                   outputs=[Arcs.output("go", "Go on")]),
    ])

    def sends_off(van: Net, order: int) -> PassOn[Net]:
        NestedNets.put(van, "Go on", [1])
        return PassOn(van)

    net = depot([van_1], [], 3, Place("Orders", int, [1]), Transition(
        "Send off", sends_off, inline=True, priority=-1,
        inputs=[Arcs.take("van", "Vans", reaches=("Go on",)), Arcs.take("order", "Orders")],
        outputs=[Arcs.output("van", "Vans", passes_on="van")],
    ))
    heard = listening(net, {"van 1": van_1})
    asyncio.run(WAYS[way](net))
    assert heard == ["Depot"] * 4 + ["van 1"] * 2


@pytest.mark.parametrize("place", ["a place of tokens", "a quantitative place"])
def test_a_place_that_holds_no_nets_declares_nothing_of_the_kind(place: str):
    if place == "a quantitative place":
        with pytest.raises(TypeError, match="autonomous"):
            QuantitativePlace("Water", "real", autonomous=True)  # type: ignore[call-arg]
        return
    for autonomous in (True, False):
        with pytest.raises(ValueError) as refused:
            Place("Papers", int, capacity=0, group="", autonomous=autonomous)
        told = str(refused.value)
        assert "Place 'Papers' holds no nets, so it cannot say whether they are autonomous" in told
        assert "capacity" in told and "group" in told, "beside every other fault"
    assert Place("Papers", int).autonomous is None
