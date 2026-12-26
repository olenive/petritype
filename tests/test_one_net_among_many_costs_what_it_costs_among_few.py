"""A call that reaches one of many nets the tokens of one place carry costs what it
costs among few: a guard that needs no clock.

The outer net holds ``Depot``, a passive place of vehicles, each carrying one small net
(``Low`` -> ``Up`` -> ``High``), a second such place, ``Yard``, which ``Drive`` moves a
vehicle to, and ``Beat``, which touches neither. Each call is made on the net of 3 vehicles and
on that of 3000, reaching the first vehicle of the place, one in the middle and the last,
and the calls it makes in the library's own code are counted (``counting_calls``): among
3000 it may make ``MORE`` more, however many nets there are. A load, which reaches every
net, makes the same calls for each net whether it loads 30 or 300.

The check of what a net keeps (``--check-kept-answers``) looks at every net again, so it
excuses these tests (``counts_calls``)."""

import asyncio
import datetime
import json
import threading
from typing import Any, Awaitable, Callable, Optional

import pytest
from pydantic import BaseModel

from counting_calls import library_calls
from petritype import Arcs, ManualTime, Net, NestedNets, NetOperations, PathStep, Place, Transition, petri_net
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

pytestmark = pytest.mark.counts_calls

FEW, MANY = 3, 3000
# How many more calls in the library's code a call among many may make than among few.
MORE = 5


def step(x: int) -> int:
    return x + 1


def small() -> Net:
    return NetOperations.build([
        Place("Low", int, port=True),
        Transition("Up", step, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("y", "High")], inline=True),
        Place("High", int, port=True),
    ])


class Vehicle(BaseModel):
    name: int
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


def outer(vehicles: int, wait: Optional[threading.Event] = None) -> Net:
    def slowly(x: int) -> int:
        assert wait is not None and wait.wait(60)
        return x + 1

    return NetOperations.build([
        Place(
            "Depot", Vehicle, [Vehicle(name=i, cabin=small()) for i in range(vehicles)],
            nested=True, stepping="passive", port=True,
        ),
        Place("Yard", Vehicle, nested=True, stepping="passive", port=True),
        Transition(
            "Drive", lambda vehicle: vehicle, inline=True,
            inputs=[Arcs.take("vehicle", "Depot")], outputs=[Arcs.output("same", "Yard")],
        ),
        Transition(
            "Break", lambda vehicle: 1 / 0, inline=True,
            inputs=[Arcs.take("vehicle", "Depot")], outputs=[Arcs.output("same", "Yard")],
        ),
        Place("Ready", int, [0]),
        Transition("Beat", step, inputs=[Arcs.take("x", "Ready")], outputs=[Arcs.output("y", "Ready")], inline=True),
        Place("Slow", int, [0]),
        Transition("Crawl", slowly, inputs=[Arcs.take("x", "Slow")], outputs=[Arcs.output("y", "Slow")]),
    ], exposed=True)


def where(size: int) -> tuple[int, int, int]:
    """The positions reached: the first, one in the middle and the last, as the order of
    arrival has it."""
    return 0, size // 2, size - 1


# --- the library's own calls ---


async def put_nothing(net: Net, inner: Net) -> None:
    assert NestedNets.put(inner, "Low", []) == []


async def put_and_take(net: Net, inner: Net) -> None:
    NestedNets.put(inner, "Low", [5])
    assert NestedNets.take(inner, "Low") == [5]


async def fire_inside(net: Net, inner: Net) -> None:
    NestedNets.put(inner, "Low", [5])
    assert (await NetOperations.fire(inner, "Up")) is not None
    assert NestedNets.take(inner, "High") == [6]


async def fire_outside(net: Net, inner: Net) -> None:
    before = net.place("Ready").tokens[0]
    assert (await NetOperations.fire(net, "Beat")) is not None
    assert net.place("Ready").tokens[0] == before + 1


async def fire_outside_after_a_change_inside(net: Net, inner: Net) -> None:
    await put_and_take(net, inner)
    await fire_outside(net, inner)


async def fire_that_moves_a_carrier_and_back(net: Net, inner: Net) -> None:
    assert (await NetOperations.fire(net, "Drive")) is not None
    [vehicle] = NestedNets.take(net, "Yard")
    NestedNets.put(net, "Depot", [vehicle])


async def fire_that_fails_holding_a_carrier(net: Net, inner: Net) -> None:
    firing = await NetOperations.fire(net, "Break")
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed


async def find_a_net(net: Net, inner: Net) -> None:
    found = NestedNets.find(net, inner.net_id)
    assert found is not None and NestedNets.resolve(net, found[0]) is found[1] is inner


async def put_a_net_in_and_remove_it(net: Net, inner: Net) -> None:
    vehicle = Vehicle(name=-1, cabin=small())
    [token] = NestedNets.put(net, "Depot", [vehicle])
    assert NestedNets.remove(net, "Depot", token) is vehicle


async def replace_the_token_that_carries_it(net: Net, inner: Net) -> None:
    found = NestedNets.find(net, inner.net_id)
    assert found is not None
    [(place, token, _name)] = found[0]
    NestedNets.replace(net, place, token, Vehicle(name=-1, cabin=inner))


async def fire_naming_none(net: Net, inner: Net) -> None:
    others = ("Drive", "Break", "Crawl")
    for each in others:
        NetOperations.switch_off(net, each)
    firing = await NetOperations.fire(net)
    assert firing is not None and firing.transition == "Beat"
    for each in others:
        NetOperations.switch_on(net, each)


async def read_what_it_waits_for(net: Net, inner: Net) -> None:
    NetOperations.waiting(inner)


CALLS: dict[str, Callable[[Net, Net], Awaitable[None]]] = {
    call.__name__: call for call in (
        put_nothing, put_and_take, fire_inside, fire_outside, fire_outside_after_a_change_inside,
        fire_that_moves_a_carrier_and_back, fire_that_fails_holding_a_carrier, find_a_net,
        put_a_net_in_and_remove_it, replace_the_token_that_carries_it, fire_naming_none, read_what_it_waits_for,
    )
}


async def counts(call: Callable[[Net, Net], Awaitable[None]], net: Net) -> list[int]:
    """What ``call`` makes on each of the positions reached, what a first call works out
    and keeps not counted."""
    inners = [vehicle.cabin for vehicle in net.place("Depot").tokens]
    found = []
    for at in where(len(inners)):
        await call(net, inners[at])
        await call(net, inners[at])
        with library_calls() as count:
            await call(net, inners[at])
        found.append(count.calls)
    return found


@pytest.fixture(scope="module")
def nets() -> dict[int, Net]:
    return {size: outer(size) for size in (FEW, MANY)}


@pytest.mark.parametrize("name", CALLS)
def test_a_call_on_one_net_among_many_makes_the_calls_it_makes_among_few(name: str, nets: dict[int, Net]):
    few, many = (asyncio.run(counts(CALLS[name], nets[size])) for size in (FEW, MANY))
    assert max(many) <= max(few) + MORE, f"{name}: {many} calls among {MANY} nets, {few} among {FEW}"


@pytest.mark.parametrize("name", ["put_and_take", "fire_inside", "fire_outside"])
def test_so_does_one_made_while_a_firing_of_another_net_is_in_flight(name: str):
    async def go(size: int) -> list[int]:
        over = threading.Event()
        net, slow = outer(size, over), None
        try:
            slow = await NetOperations.fire(net, "Crawl", wait=False)
            assert slow is not None and net.in_flight == {"Crawl"}
            return await counts(CALLS[name], net)
        finally:
            over.set()
            if slow is not None:
                await NetOperations.wait(net, [slow])

    few, many = (asyncio.run(go(size)) for size in (FEW, MANY))
    assert max(many) <= max(few) + MORE, f"{name}: {many} calls among {MANY} nets, {few} among {FEW}"


# --- the runner's requests ---


@petri_net(name="fleet")
def fleet(vehicles: int = FEW) -> Net:
    return outer(vehicles)


class Served:
    """The outer net loaded in the runner's owner, driven in this process, and how many
    calls its load made."""

    def __init__(self, vehicles: int) -> None:
        self.owner = Owner(
            Registry.from_factories([fleet]),
            real_time=ManualTime(datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)),
        )
        self.asked = 0
        with library_calls() as count:
            asyncio.run(self.send("load", net="fleet", params={"vehicles": vehicles}))
        self.load = count.calls
        assert self.owner._loaded is not None
        self.net = self.owner._loaded.outer.net

    async def send(self, method: str, **params: Any) -> dict:
        self.asked += 1
        out = await self.owner.handle({"id": str(self.asked), "method": method, "params": params})
        for launch in out.launches:
            launch.coroutine.close()
        answer = json.loads(json.dumps(out.lines[-1]))
        assert "result" in answer, answer
        return answer["result"]


def way(net: Net, inner: Net) -> dict[str, Any]:
    found = NestedNets.find(net, inner.net_id)
    assert found is not None
    [(place, token, name)] = found[0]
    return {"path": [PathStep(place, token, name)._asdict() | {"token": str(token)}]}


async def ask_its_state(served: Served, inner: Net) -> None:
    assert (await served.send("get_state", **way(served.net, inner)))["nested_id"] == str(inner.net_id)


async def inject_by_path(served: Served, inner: Net) -> None:
    await served.send("inject", place="Low", token=5, **way(served.net, inner))
    assert NestedNets.take(inner, "Low") == [5]


async def inject_by_its_id(served: Served, inner: Net) -> None:
    await served.send("inject", place="Low", token=5, nested_id=str(inner.net_id))
    assert NestedNets.take(inner, "Low") == [5]


async def fire_it_outside(served: Served, inner: Net) -> None:
    before = served.net.place("Ready").tokens[0]
    await served.send("fire", transition="Beat")
    assert served.net.place("Ready").tokens[0] == before + 1


async def fire_what_moves_a_carrier(served: Served, inner: Net) -> None:
    await served.send("fire", transition="Drive")
    [vehicle] = NestedNets.take(served.net, "Yard")
    NestedNets.put(served.net, "Depot", [vehicle])


REQUESTS: dict[str, Callable[[Served, Net], Awaitable[None]]] = {
    request.__name__: request for request in (
        ask_its_state, inject_by_path, inject_by_its_id, fire_it_outside, fire_what_moves_a_carrier,
    )
}


@pytest.fixture(scope="module")
def served() -> dict[int, Served]:
    return {size: Served(size) for size in (FEW, MANY)}


@pytest.mark.parametrize("name", REQUESTS)
def test_so_does_a_request_to_the_runner(name: str, served: dict[int, Served]):
    async def go(size: int) -> list[int]:
        one = served[size]
        return await counts(lambda _net, inner: REQUESTS[name](one, inner), one.net)

    few, many = (asyncio.run(go(size)) for size in (FEW, MANY))
    assert max(many) <= max(few) + MORE, f"{name}: {many} calls among {MANY} nets, {few} among {FEW}"


def test_the_runners_load_makes_as_many_calls_for_each_net_however_many_it_loads():
    Served(FEW)  # what a first load works out and keeps is not counted
    three, thirty, three_hundred = (Served(size).load for size in (3, 30, 300))
    among_few, among_many = (thirty - three) / 27, (three_hundred - thirty) / 270
    assert among_many <= among_few + 1, f"{among_many:g} calls for each net, against {among_few:g}"
