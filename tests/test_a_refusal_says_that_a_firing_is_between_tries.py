"""A refusal that concerns a firing between tries says so, in its words, in its typed fields
and on the wire, and what ends the hold: it lands, fails for good or is cancelled, and a
launch does not end it (rules/firing.md 26). So does what a net waits for, of the firing that
holds a token or a net (rules/time.md 20).

No test waits by time: the clocks stand still, and every function that ends is inline."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, CarrierBusyError, Filters, FreeTokenWaiting, HeldWaiting, NestedNets, Net, NetHeldError, NetOperations, Place, PlaceFullError,
    Port, SubnetHeldError, SubnetPlace, Transition, petri_net,
)
from petritype.core.net_components import _Refusals
from petritype.runner import protocol as wire
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import Harness, result

ENDS = "until it lands, fails for good or is cancelled"
STATES = ["reserved", "between tries"]


def declined(x: Any) -> Any:
    raise ValueError("declined")


def worker(state: str) -> Net:
    """``Work``, whose firing is reserved, or goes between tries as its first try fails."""
    return NetOperations.build([
        Place("In", int, [1, 2], port=True), Place("Spare", int, [1]),
        Transition("Work", declined, inputs=[Arcs.take("x", "In")], inline=True,
                   **({"waits_for_launch": True} if state == "reserved" else {"tries": 2})),
        Transition("Other", lambda x: None, inputs=[Arcs.take("x", "Spare")], inline=True),
    ], template="Worker", exposed=True)


def dock(work: Net, depth: int = 0, **takes: Any) -> Net:
    """``Eat`` takes the token at ``Dock``, which carries ``work``, or a net around it. A
    firing of ``Stew`` ends only with the test: while one is in flight, the net waits for no
    instant of the clock."""
    async def stews(x: int) -> None:
        await asyncio.Event().wait()

    for _level in range(depth):
        work = NetOperations.build([Place("Seats", Net, [work], nested=True)], template="Middle", exposed=True)
    return NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Transition("Eat", lambda m: None, inputs=[Arcs.take("m", "Dock", **takes)], inline=True),
        Place("Pots", int, [1]), Transition("Stew", stews, inputs=[Arcs.take("x", "Pots")]),
    ], template="Harbour", exposed=True)


def every(ms: list[Net]) -> list[Net]:
    return ms


def eaten(ms: list[Net]) -> None:
    pass


@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
def test_a_take_waits_for_a_firing_between_tries_and_says_so(depth: int):
    async def go() -> None:
        work = worker("between tries")
        net = dock(work, depth)
        [firing] = [await NetOperations.fire(work, "Work")]
        assert firing is not None and firing.between_tries
        with pytest.raises(CarrierBusyError) as refused:
            await NetOperations.fire(net, "Eat")
        inside = ", a net inside net 'Middle'" if depth else ""
        said = (
            f"transition 'Eat' waits for a free token: a firing of transition 'Work' is between tries in net "
            f"'Worker'{inside}, which a token it would take at place 'Dock' carries, {ENDS}, and an arc that takes "
            f"passes over a token whose net, at any depth, has a firing between tries, unless every token the arc takes "
            f"is passed on, so that the firing lands in the tree it began in, or the arc declares that it cancels what "
            f"is reserved. Fire it again once that firing has ended"
        )
        assert str(refused.value) == f"firing 'Eat' by name is refused: {said}."
        assert (refused.value.reserved, refused.value.between_tries) == (False, True)
        await NetOperations.fire(net, "Stew")
        waiting = NetOperations.waiting(net)
        assert isinstance(waiting, FreeTokenWaiting) and waiting.words == said
        assert (waiting.holder.state, waiting.holder.firing) == ("between_tries", firing.id)

    asyncio.run(go())


def test_a_reset_arc_whose_filter_is_handed_the_token_says_so_too():
    async def go() -> None:
        work = worker("between tries")
        net = NetOperations.build([
            Place("Dock", Net, [work], nested=True, stepping="passive"),
            Transition("Eat", eaten, inline=True, inputs=[
                Arcs.take("ms", "Dock", list_of="all", filter=Filters.over_all(every)),
            ]),
        ], exposed=True)
        await NetOperations.fire(work, "Work")
        with pytest.raises(CarrierBusyError, match=f"is between tries in net 'Worker'.*, {ENDS}, .*once that firing has ended"):
            await NetOperations.fire(net, "Eat")

    asyncio.run(go())


@pytest.mark.parametrize("state", STATES)
def test_the_fields_and_the_words_agree(state: str):
    async def go() -> None:
        work = worker(state)
        net = dock(work)
        await NetOperations.fire(work, "Work")
        with pytest.raises(CarrierBusyError, match=f"is {state} in net 'Worker'") as refused:
            await NetOperations.fire(net, "Eat")
        assert (refused.value.reserved, refused.value.between_tries) == (state == "reserved", state == "between tries")

    asyncio.run(go())


@pytest.mark.parametrize("between_first", [True, False])
def test_of_two_firings_the_first_listed_says_what_it_is(between_first: bool):
    """``Work`` waits for its launch and has two tries: one of its firings is reserved, and
    the other between tries."""
    async def go() -> None:
        work = NetOperations.build([
            Place("In", int, [1, 2]),
            Transition("Work", declined, inputs=[Arcs.take("x", "In")], inline=True, waits_for_launch=True, tries=2,
                       auto_concurrency=2),
        ], template="Worker", exposed=True)
        net = dock(work)
        await NetOperations.fire(net, "Stew")
        firings = [await NetOperations.fire(work, "Work") for _each in range(2)]
        assert firings[0] is not None and firings[1] is not None
        await NetOperations.launch(work, firing=firings[0 if between_first else 1].id)
        state = "between tries" if between_first else "reserved"
        with pytest.raises(CarrierBusyError, match=f"is {state} in net 'Worker'"):
            await NetOperations.fire(net, "Eat")
        waiting: Any = NetOperations.waiting(net)
        assert waiting.kind == "launch", "a firing reserved goes first"
        await NetOperations.cancel(work, "Work")
        waiting = NetOperations.waiting(net)
        assert isinstance(waiting, FreeTokenWaiting) and waiting.holder.state == "between_tries"

    asyncio.run(go())


class World:
    """``Enter``, whose firing is as ``state`` says, puts a token at a port of the subnet at
    ``Level``, in which ``inside`` is, the subnet itself or a net ``depth`` levels down."""

    def __init__(self, state: str, depth: int = 0) -> None:
        self.level = NetOperations.build([
            Place("In", int, port=True), Place("Spare", int, [1]),
            Transition("Other", lambda x: None, inputs=[Arcs.take("x", "Spare")], inline=True),
        ], template="Worker", exposed=True)
        self.inside, port = self.level, "In"
        for _level in range(depth):
            self.level = NetOperations.build(
                [Place("Lobby", int, port=True), SubnetPlace("Room", self.level)], template="Middle", exposed=True,
            )
            port = "Lobby"
        self.port = Port("Level", port)
        self.net = NetOperations.build([
            Place("Door", int, [7]), SubnetPlace("Level", self.level),
            Transition("Enter", declined, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", self.port)], inline=True,
                       **({"waits_for_launch": True} if state == "reserved" else {"tries": 2})),
        ], exposed=True)


def scoped(world: World) -> None:
    with NestedNets.subnet_scope(world.net, "Level"):
        pass


ACTS: dict[str, tuple[Callable[[World], Any], str]] = {
    "a write at the port": (lambda world: NestedNets.put(world.net, world.port, [1]), "a put at "),
    "a write in it": (lambda world: NestedNets.put(world.inside, "In", [1]), "a put at "),
    "a fire in it": (lambda world: NetOperations.fire(world.inside, "Other"), ""),
    "a step of it": (lambda world: NetOperations.step(world.inside), ""),
    "a scope": (scoped, ""),
}


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("depth", [0, 1], ids=["the subnet", "a net inside it"])
@pytest.mark.parametrize("act", ACTS)
def test_a_subnet_held_at_its_port_says_which_the_firing_is(act: str, depth: int, state: str):
    async def go() -> None:
        world = World(state, depth)
        enter = await NetOperations.fire(world.net, "Enter")
        assert enter is not None
        with pytest.raises(SubnetHeldError) as refused:
            answer = ACTS[act][0](world)
            if asyncio.iscoroutine(answer):
                await answer
        error = refused.value
        inside = ", which it is inside," if depth and act not in ("a write at the port", "a scope") else ""
        assert str(error).endswith(
            f"the subnet of 'Level'{inside} is held still while firing {enter.id} of transition 'Enter', which has an arc "
            f"on one of its ports, is {'reserved' if state == 'reserved' else f'between tries, {ENDS}'}. "
            f"Make the change once that firing has ended."
        )
        assert error.firing == enter.id
        assert (error.reserved, error.between_tries) == (state == "reserved", state == "between tries")
        if error._nets:
            twin = _Refusals.twin(error)
            assert isinstance(twin, SubnetHeldError) and (str(twin), twin.between_tries) == (str(error), error.between_tries)

    asyncio.run(go())


@pytest.mark.parametrize("state", STATES)
def test_a_held_net_asked_itself_names_what_holds_it(state: str):
    async def go() -> None:
        world = World(state)
        enter = await NetOperations.fire(world.net, "Enter")
        assert enter is not None
        waiting = NetOperations.waiting(world.level)
        assert isinstance(waiting, HeldWaiting)
        assert waiting.holder.state == ("reserved" if state == "reserved" else "between_tries")
        assert waiting.words == (
            f"the net has something enabled and is held by firing {enter.id} of transition 'Enter' of net "
            f"'#{world.net.net_id}', {'until it lands or is cancelled' if state == 'reserved' else ENDS}"
        )

    asyncio.run(go())


@pytest.mark.parametrize("held", ["a token", "a net"])
def test_the_wire_says_so(held: str):
    made: dict[str, Net] = {}

    @petri_net(name="port")
    def port() -> Net:
        if held == "a token":
            made["works"] = worker("between tries")
            return dock(made["works"])
        world = World("between tries")
        made["works"], made["asked"] = world.net, world.level
        return world.net

    async def go() -> None:
        h = Harness(port)
        await h.loaded("port")
        firing = await NetOperations.fire(made["works"], "Work" if held == "a token" else "Enter")
        assert firing is not None
        if held == "a token":
            await NetOperations.fire(h.owner._loaded.outer.net, "Stew")
        asked = {} if held == "a token" else {"nested_id": str(made["asked"].net_id)}
        waiting = result(await h.send("get_state", asked, land=False))["waiting"]
        assert waiting["holder"]["state"] == "between_tries" and waiting["holder"]["firing"] == firing.id
        assert ENDS in waiting["words"]
        assert wire.Waiting.model_validate(waiting).holder is not None
        refused = (await (
            h.send("fire", {"transition": "Eat"}, land=False) if held == "a token"
            else h.send("launch", {**asked, "transition": "Other"}, land=False)
        ))[-1]
        assert refused["error"]["code"] == ("carrier_busy" if held == "a token" else "held_by_firing")
        assert "between tries" in refused["error"]["message"] and ENDS in refused["error"]["message"]
        close(h)

    asyncio.run(go())


def test_what_a_place_s_firings_hold_counts_one_between_tries():
    async def go() -> None:
        net = NetOperations.build([
            Place("In", int, [1]), Place("Out", int, capacity=1),
            Transition("Work", declined, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True, tries=2),
        ], exposed=True)
        await NetOperations.fire(net, "Work")
        with pytest.raises(PlaceFullError, match="1 of them held by firings reserved, in flight or between tries, so it"):
            NestedNets.put(net, "Out", [1])

    asyncio.run(go())


def test_a_net_held_still_says_what_ends_the_hold():
    assert str(NetHeldError("a step", "Eat", "Harbour")).endswith(
        "until that transition has its turn in its net, is no longer firable or waits only for firings reserved or "
        "between tries"
    )
