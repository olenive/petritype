"""A marking is not loaded under a firing reserved or in flight (rules/from-outside.md,
rule 13). Loading a marking or a saved form (``import_marking``, ``NetJson.load_into``)
is refused with ``HeldByFiringError``, its ``holder`` ``"in_flight"``, while a firing is
reserved or in flight in the net or in any net inside it, at any depth: a subnet, which
a load fills, or a net a token carries, which a load replaces, so that the firing would
land in a net in no tree. The refusal says which: "is in flight" or "is reserved". While
a firing of the net around a subnet on one of its ports is reserved or in flight, the
subnet is held still, and a load into it is refused with ``SubnetHeldError``. The protocol runner's ``load`` and ``reset`` do not wait: they cancel the
firings in flight and build a new net."""

import asyncio
from typing import Optional

import pytest

from petritype import petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    HeldByFiringError,
    Place,
    ReadOnlyError,
    SubnetHeldError,
    SubnetPlace,
    TransitionFailedError,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land
from saved_form_helpers import saved_form, with_subnets

construct = NetOperations.build


class Gate:
    """An async transition function that holds its firing in flight until ``release``."""

    def __init__(self) -> None:
        self.release = asyncio.Event()

    async def work(self, a: int) -> int:
        await self.release.wait()
        return a * 10


def worker(gate: Gate, template: str = "Test Worker", **settings) -> Net:
    return construct([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Work", gate.work, inputs=[Arcs.take("a", "In")], outputs=[Arcs.output("out", "Out")]),
    ], template=template, **settings)


LOADS = {
    "import_marking": lambda net, marking: net.import_marking(marking),
    "load_into": lambda net, marking: NetJson.load_into(net, saved_form(net, with_subnets(net, marking))),
}


async def in_flight(net: Net) -> None:
    while not net.in_flight:
        await asyncio.sleep(0.001)


@pytest.mark.parametrize("load", LOADS)
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"])
def test_a_load_is_refused_while_a_firing_of_the_net_is_in_flight_and_lands_after(load, mode):
    async def go():
        gate = Gate()
        net = worker(gate)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
        await in_flight(net)
        with pytest.raises(HeldByFiringError) as refused:
            LOADS[load](net, {"In": [5], "Out": []})
        assert refused.value.holder == "in_flight" and refused.value.whole_state
        assert "a firing of its transition 'Work' is in flight until it lands" in str(refused.value)
        assert net.place("In").tokens == [], "nothing was loaded"
        gate.release.set()
        await run
        assert net.place("Out").tokens == [10]
        LOADS[load](net, {"In": [5], "Out": []})
        assert net.place("In").tokens == [5] and net.place("Out").tokens == []
    asyncio.run(go())


def test_a_transition_function_is_refused_a_load_of_its_own_net():
    """A transition function changes no net of its own tree: that refusal comes
    before the one of a load under a firing in flight, and fails the firing though
    the transition function caught it."""
    net: list[Net] = []

    def reload(a: int) -> int:
        with pytest.raises(ReadOnlyError, match="the transition function of transition 'Reload' asked for it"):
            net[0].import_marking({"In": [], "Out": [99]})
        return a

    net.append(construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("Reload", reload, inputs=[Arcs.take("a", "In")], outputs=[Arcs.output("out", "Out")]),
    ], exposed=True))
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire_and_land(net[0]))
    assert isinstance(failed.value.__cause__, ReadOnlyError)
    assert net[0].place("In").tokens == [1] and net[0].place("Out").tokens == []


def test_a_load_of_the_net_around_a_subnet_is_refused_while_a_firing_of_the_subnet_is_in_flight():
    async def go():
        gate = Gate()
        Templates.register("Test Worker", lambda: worker(gate))
        try:
            world = construct([SubnetPlace("Shop", Templates.build("Test Worker"))], exposed=True)
            shop = world.subnet("Shop")
            run = asyncio.ensure_future(fire_and_land(shop))
            await in_flight(shop)
            saved = saved_form(shop, {"In": [5], "Out": []})
            with pytest.raises(HeldByFiringError, match="'Work' inside subnet place 'Shop' is in flight"):
                world.import_marking({"Shop": [saved]})
            gate.release.set()
            await run
            assert shop.place("Out").tokens == [10]
        finally:
            Templates.forget("Test Worker")
    asyncio.run(go())


def test_a_load_of_a_subnet_is_refused_while_a_firing_of_the_net_around_on_its_port_is_in_flight():
    async def go():
        gate = Gate()
        shop = construct([Place("In", int, port=True), Place("Out", int, port=True)])
        world = construct([
            Place("Orders", int, [1]),
            SubnetPlace("Shop", shop),
            Transition(
                "Work", gate.work,
                inputs=[Arcs.take("a", "Orders")],
                outputs=[Arcs.output("in", Port("Shop", "In"))],
            ),
        ], exposed=True)
        run = asyncio.ensure_future(fire_and_land(world))
        await in_flight(world)
        with pytest.raises(SubnetHeldError, match=(
            "is refused: the subnet of 'Shop' is held still while firing 1 of transition 'Work', which has an arc on "
            "one of its ports, is in flight"
        )):
            shop.import_marking({"In": [], "Out": [7]})
        gate.release.set()
        await run
        assert shop.place("In").tokens == [10] and shop.place("Out").tokens == []
    asyncio.run(go())


GATES: list[Gate] = []


@petri_net(name="gated-worker", description="A worker whose transition function waits for a gate")
def gated_worker() -> Net:
    GATES.append(Gate())
    return worker(GATES[-1], exposed=True)


@pytest.mark.parametrize("method", ["load", "reset"])
def test_the_protocol_runners_load_and_reset_cancel_the_firing_in_flight_and_build_a_new_net(method):
    async def go():
        owner = Owner(Registry.from_factories([gated_worker]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "gated-worker"}})
        first = owner._loaded.outer.net
        fired = await owner.handle({"id": "2", "method": "fire", "params": {}})
        [launch] = fired.launches
        landing = asyncio.ensure_future(launch.coroutine)
        await in_flight(first)
        params = {"net": "gated-worker"} if method == "load" else {}
        done = await owner.handle({"id": "3", "method": method, "params": params})
        methods = [line.get("method") or line.get("id") for line in done.lines]
        assert methods.index("failed") < methods.index("reloaded") < methods.index("3"), "at once"
        [failed] = [line["params"] for line in done.lines if line.get("method") == "failed"]
        assert failed["kind"] == "cancelled" and failed["put_back"] == [{"arc": "a", "place": "In", "id": "1"}]
        assert done.lines[-1]["result"]["status"] == ("loaded" if method == "load" else "reset")
        assert first.place("In").tokens == [1] and first.place("Out").tokens == [], "nothing landed"
        assert owner._loaded.outer.net is not first and owner._loaded.outer.net.place("In").tokens == [1]
        assert (await owner.completed(await landing)).lines == [], "its wait ends, telling nothing"
        assert owner._loaded.outer.net.place("Out").tokens == []
    asyncio.run(go())


def double(a: int) -> int:
    return a * 2


def desk(template: str = "Test Desk", **settings) -> Net:
    """``Work`` waits for its launch."""
    return construct([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Work", double, inputs=[Arcs.take("a", "In")], outputs=[Arcs.output("out", "Out")],
                   waits_for_launch=True),
    ], template=template, **settings)


@pytest.mark.parametrize("load", LOADS)
def test_a_load_is_refused_while_a_reservation_of_the_net_stands_and_once_cancelled_it_loads(load):
    async def go():
        net = desk()
        await NetOperations.fire(net, "Work")
        with pytest.raises(HeldByFiringError) as refused:
            LOADS[load](net, {"In": [5], "Out": []})
        assert refused.value.holder == "in_flight" and refused.value.whole_state
        said = str(refused.value)
        assert said.endswith(
            "is refused: a firing of its transition 'Work' is reserved, and loading replaces the tokens of every "
            "place. Cancel the firing, or load once it has landed."
        ), said
        assert "in flight" not in said and "until" not in said, "a reservation ends at its launch or a cancel"
        assert net.place("In").tokens == [], "nothing was loaded"
        await NetOperations.cancel_in_flight(net)
        LOADS[load](net, {"In": [5], "Out": []})
        assert net.place("In").tokens == [5] and NetOperations.firings_reserved(net) == ()
    asyncio.run(go())


def test_a_load_of_the_net_around_a_subnet_is_refused_while_a_reservation_of_the_subnet_stands():
    async def go():
        Templates.register("Test Desk", desk)
        try:
            world = construct([SubnetPlace("Shop", Templates.build("Test Desk"))], exposed=True)
            await NetOperations.fire(world.subnet("Shop"), "Work")
            saved = saved_form(world.subnet("Shop"), {"In": [5], "Out": []})
            with pytest.raises(
                HeldByFiringError, match="'Work' inside subnet place 'Shop' is reserved, and loading .* Cancel the firing",
            ):
                world.import_marking({"Shop": [saved]})
        finally:
            Templates.forget("Test Desk")
    asyncio.run(go())


def test_a_load_of_a_subnet_is_refused_while_a_reservation_of_the_net_around_on_its_port_stands():
    async def go():
        shop = construct([Place("In", int, port=True), Place("Out", int, port=True)])
        world = construct([
            Place("Orders", int, [1]),
            SubnetPlace("Shop", shop),
            Transition("Work", double, inputs=[Arcs.take("a", "Orders")], outputs=[Arcs.output("in", Port("Shop", "In"))],
                       waits_for_launch=True),
        ], exposed=True)
        await NetOperations.fire(world, "Work")
        with pytest.raises(SubnetHeldError, match=(
            "is refused: the subnet of 'Shop' is held still while firing 1 of transition 'Work', which has an arc on "
            "one of its ports, is reserved"
        )):
            shop.import_marking({"In": [], "Out": [7]})
        assert shop.place("Out").tokens == []
    asyncio.run(go())


# --- a firing in a net inside, at any depth ---------------------------------------------------------


def waiting_worker(gate: Gate) -> Net:
    """``In -(Work)-> Out``, ``Work`` waiting for its launch, its transition
    function held until ``gate`` opens."""
    return construct([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Work", gate.work, inputs=[Arcs.take("a", "In")], outputs=[Arcs.output("out", "Out")],
                   waits_for_launch=True),
    ], template="Worker")


def seated(inner: Net) -> Net:
    """A net whose one token at ``Seats`` carries ``inner``."""
    return construct([Place("Seats", Net, [inner], nested=True, stepping="passive")], template="Middle", exposed=True)


def docked(inner: Net) -> Net:
    """A net whose one token at ``Dock`` carries ``inner``."""
    return construct([Place("Dock", Net, [inner], nested=True, stepping="passive")], exposed=True)


TREES = [
    "a net a token carries", "two levels down", "a subnet of a net a token carries", "a net a token of a subnet carries",
]


def tree(where: str, work: Net) -> tuple[Net, str, Optional[str], Optional[Net]]:
    """The net loaded, with the worker ``where`` in it; the place that holds the token
    that carries the worker or a net it is in, the subnet place that place is inside,
    if any, and the net that token carries, if it is not the worker."""
    if where == "a net a token carries":
        return docked(work), "Dock", None, None
    if where == "two levels down":
        middle = seated(work)
        return docked(middle), "Dock", None, middle
    if where == "a subnet of a net a token carries":
        cabin = construct([SubnetPlace("Bench", work)], template="Cabin", exposed=True)
        return docked(cabin), "Dock", None, cabin
    return construct([SubnetPlace("Bench", seated(work))], exposed=True), "Seats", "Bench", None


def holding(net: Net, place: str, subnet: Optional[str]) -> Place:
    """The place of ``net``, or of its subnet at ``subnet``, that holds the carrier."""
    found = (net if subnet is None else net.subnet(subnet)).place(place)
    assert isinstance(found, Place)
    return found


def standing(net: Net, work: Net, place: Place) -> tuple:
    """What a refused load must leave as it was: the carriers and their ids, the
    worker's marking and its firings."""
    return (
        list(place.tokens), place.token_ids, work.place("In").tokens, work.place("Out").tokens,
        NetOperations.firings_reserved(work), NetOperations.firings_in_flight(work),
    )


@pytest.mark.parametrize("settled", ["cancelled", "landed"])
@pytest.mark.parametrize("state", ["reserved", "in flight"])
@pytest.mark.parametrize("where", TREES)
@pytest.mark.parametrize("load", LOADS)
def test_a_load_is_refused_while_a_firing_of_a_net_inside_is_reserved_or_in_flight(load, where, state, settled):
    async def go():
        gate = Gate()
        work = waiting_worker(gate)
        net, place_name, subnet, carried = tree(where, work)
        place = holding(net, place_name, subnet)
        reservation = await NetOperations.fire(work, "Work")
        handle = await NetOperations.launch(work, "Work") if state == "in flight" else reservation
        before = standing(net, work, place)
        with pytest.raises(HeldByFiringError) as refused:
            LOADS[load](net, {})
        assert refused.value.holder == "in_flight" and refused.value.whole_state
        within = "" if carried is None else f", a net inside net {carried.template!r}"
        at = f"place {place_name!r}" + ("" if subnet is None else f" inside subnet place {subnet!r}")
        act = "loading a marking" if load == "import_marking" else "loading a saved form"
        what = (
            "is reserved in net 'Worker'{within}, which token {token} at {at} carries, and loading replaces the "
            "tokens of every place. Cancel the firing, or load once it has landed."
            if state == "reserved" else
            "is in flight in net 'Worker'{within}, which token {token} at {at} carries, until it lands, and loading "
            "replaces the tokens of every place, so it stays with the program and the runner, between firings. "
            "Load the net before the firing or after it has landed."
        ).format(within=within, token=place.token_ids[0], at=at)
        assert str(refused.value) == (
            f"{act} on net '#{net.net_id}' is refused: a firing of transition 'Work' {what}"
        )
        assert standing(net, work, place) == before, "nothing changed"
        if settled == "cancelled":
            await NetOperations.cancel_in_flight(net)
            assert handle.outcome is not None and handle.outcome.kind == "cancelled"
        else:
            if state == "reserved":
                handle = await NetOperations.launch(work, "Work")
            gate.release.set()
            await NetOperations.wait(work, [handle])
            assert handle.outcome is not None and handle.outcome.landed
        LOADS[load](net, {})
        assert holding(net, place_name, subnet).tokens == [], "loaded"
    asyncio.run(go())


@pytest.mark.parametrize("state", ["reserved", "in flight"])
def test_a_load_of_the_net_around_a_subnet_names_the_subnet_place_as_before(state):
    """A firing of a subnet was refused before nets a token carries were: the same
    refusal, naming the subnet place."""
    async def go():
        gate = Gate()
        work = waiting_worker(gate)
        world = construct([SubnetPlace("Bench", work)], exposed=True)
        await NetOperations.fire(work, "Work")
        if state == "in flight":
            await NetOperations.launch(work, "Work")
        with pytest.raises(HeldByFiringError) as refused:
            world.import_marking({})
        said = "is reserved, and loading" if state == "reserved" else "is in flight until it lands, and loading"
        assert f"is refused: a firing of transition 'Work' inside subnet place 'Bench' {said}" in str(refused.value)
        await NetOperations.cancel_in_flight(world)
        world.import_marking({})
        assert work.place("In").tokens == []
    asyncio.run(go())


DEEP: list[Net] = []


@petri_net(name="deep-dock", description="A worker two levels down, its firings held until a gate opens")
def deep_dock() -> Net:
    gate = Gate()
    GATES.append(gate)
    work = construct([
        Place("In", int, [1, 2], port=True), Place("Out", int, port=True),
        Transition("Work", gate.work, inputs=[Arcs.take("a", "In")], outputs=[Arcs.output("out", "Out")],
                   waits_for_launch=True, auto_concurrency=2),
    ], template="Worker")
    DEEP.append(work)
    return docked(seated(work))


@pytest.mark.parametrize("method", ["load", "reset"])
def test_the_protocol_runners_load_and_reset_cancel_the_firings_of_a_net_inside_and_build_a_new_net(method):
    async def go():
        owner = Owner(Registry.from_factories([deep_dock]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "deep-dock"}})
        first = owner._loaded.outer.net
        work = DEEP[-1]
        await NetOperations.fire(work, "Work")
        flying = await NetOperations.launch(work, "Work")
        reserved = await NetOperations.fire(work, "Work")
        params = {"net": "deep-dock"} if method == "load" else {}
        done = await owner.handle({"id": "2", "method": method, "params": params})
        told = [
            (line["params"]["event"]["params"]["firing"], line["params"]["event"]["params"]["kind"])
            for line in done.lines
            if line.get("method") == "nested" and line["params"]["event"]["method"] == "failed"
        ]
        assert told == [(flying.id, "cancelled"), (reserved.id, "cancelled")]
        methods = [line.get("method") or line.get("id") for line in done.lines]
        assert methods.index("nested") < methods.index("reloaded") < methods.index("2")
        assert done.lines[-1]["result"]["status"] == ("loaded" if method == "load" else "reset")
        assert NetOperations.firings_reserved(work) == () and NetOperations.firings_in_flight(work) == ()
        assert owner._loaded.outer.net is not first and DEEP[-1] is not work
    asyncio.run(go())
