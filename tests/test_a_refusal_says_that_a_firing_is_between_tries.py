"""A refusal that concerns a firing between tries says so, in its words, in its typed fields
and on the wire, and what ends the hold: it lands, fails for good or is cancelled, and a
launch does not end it (rules/firing.md 26). So does what a net waits for, of the firing that
holds a token or a net (rules/time.md 20).

No test waits by time: the clocks stand still, and every function that ends is inline."""

import asyncio
import datetime
from typing import Any, Callable

import pytest

from petritype import (
    AmountBeingReadError, Arcs, BeingReadError, CarrierBusyError, Clock, Filters, FiringInfo, FreeTokenWaiting, HeldByFiringError,
    HeldWaiting, ManualTime, NestedNets, Net, NetHeldError, NetOperations, Place, PlaceFullError, Port, QuantitativePlace,
    SubnetHeldError, SubnetPlace, Timings, TokensBeingReadError, Transition, petri_net,
)
from petritype.core.net_components import _Refusals
from petritype.runner import protocol as wire
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_a_firing_is_tried_again import NINE, Gate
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


# --- a token a firing between tries took or reads ---


HOLDS = {"has": Arcs.take, "reads": Arcs.read}


def quay(work: Net, does: str, state: str = "between tries") -> Net:
    """``Look`` takes or reads the token at ``Dock``, which carries ``work``, or a net around it, and its
    firing is as ``state`` says. ``Eat`` would take that token, and ``Stew`` as in ``dock``."""
    async def stews(x: int) -> None:
        await asyncio.Event().wait()

    return NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Transition("Look", declined, inputs=[HOLDS[does]("x", "Dock")], inline=True,
                   **({"waits_for_launch": True} if state == "reserved" else {"tries": 2})),
        Transition("Eat", lambda m: None, inputs=[Arcs.take("m", "Dock")], inline=True),
        Place("Pots", int, [1]), Transition("Stew", stews, inputs=[Arcs.take("x", "Pots")]),
    ], exposed=True)


def plain() -> Net:
    return NetOperations.build([
        Place("In", int, port=True), Place("Spare", int, [1]),
        Transition("Other", lambda x: None, inputs=[Arcs.take("x", "Spare")], inline=True),
    ], template="Worker", exposed=True)


@pytest.mark.parametrize("does", HOLDS)
@pytest.mark.parametrize("depth", [0, 1], ids=["the carried net", "a net inside it"])
@pytest.mark.parametrize("act", ["a write", "a step"])
def test_a_net_whose_token_such_a_firing_holds_is_refused_and_says_so(act: str, depth: int, does: str):
    async def go() -> None:
        work = plain()
        around = NetOperations.build([Place("Seats", Net, [work], nested=True)], template="Middle", exposed=True) if depth else work
        net = quay(around, does)
        look = await NetOperations.fire(net, "Look")
        assert look is not None and look.between_tries
        with pytest.raises(HeldByFiringError) as refused:
            if act == "a write":
                NestedNets.put(work, "In", [1])
            else:
                await NetOperations.step(work)
        what = "the token that carries a net it is inside" if depth else "the token that carries the net"
        assert str(refused.value).endswith(
            f"on net 'Worker' is refused: firing {look.id} of transition 'Look' of net '#{net.net_id}', between tries, {does} "
            f"{what}, {ENDS}, and a firing holds the token it reads, shared, and the token it takes, alone, until it lands, so "
            f"that what it read or took is still true when it lands. Make the change once that firing has ended."
        ), str(refused.value)
        assert (refused.value.firing, refused.value.between_tries) == (look.id, True)
        twin = _Refusals.twin(refused.value)
        assert isinstance(twin, HeldByFiringError) and twin.between_tries

    asyncio.run(go())


@pytest.mark.parametrize("does", HOLDS)
def test_a_switch_of_such_a_net_says_so_too(does: str):
    async def go() -> None:
        work = plain()
        await NetOperations.fire(quay(work, does), "Look")
        with pytest.raises(HeldByFiringError, match=f"is refused: a firing, between tries, holds the net {ENDS}, and ") as refused:
            NetOperations.switch_off(work, "Other")
        assert refused.value.between_tries

    asyncio.run(go())


@pytest.mark.parametrize("does", HOLDS)
def test_a_firing_reserved_that_holds_the_token_is_not_between_tries(does: str):
    async def go() -> None:
        work = plain()
        net = quay(work, does, "reserved")
        look = await NetOperations.fire(net, "Look")
        assert look is not None and look.reserved
        with pytest.raises(HeldByFiringError) as refused:
            NestedNets.put(work, "In", [1])
        assert f"of net '#{net.net_id}' {does} the token that carries the net, until it lands, and" in str(refused.value)
        assert not refused.value.between_tries

    asyncio.run(go())


def test_so_does_a_refusal_of_what_would_take_the_token_it_reads():
    async def go() -> None:
        net = quay(plain(), "reads")
        look = await NetOperations.fire(net, "Look")
        assert look is not None
        with pytest.raises(BeingReadError) as moved:
            NestedNets.take(net, "Dock", 1)
        assert f"firing {look.id} of transition 'Look', between tries, reads a token there, {ENDS}, and" in str(moved.value)
        assert str(moved.value).endswith("Make the change once that firing has ended.") and moved.value.between_tries
        with pytest.raises(TokensBeingReadError) as fired:
            await NetOperations.fire(net, "Eat")
        assert f"firing {look.id} of transition 'Look', between tries, reads a token it would take, {ENDS}, and" in str(fired.value)
        assert str(fired.value).endswith("Fire it again once that firing has ended.") and fired.value.between_tries
        await NetOperations.fire(net, "Stew")
        waiting = NetOperations.waiting(net)
        assert waiting is not None
        assert f"firing {look.id} of transition 'Look', between tries, reads " in waiting.words and ENDS in waiting.words

    asyncio.run(go())


def test_the_wire_says_so_of_an_inject():
    made: dict[str, Net] = {}

    @petri_net(name="port")
    def port() -> Net:
        made["work"] = plain()
        return quay(made["work"], "reads")

    async def go() -> None:
        h = Harness(port)
        await h.loaded("port")
        await h.send("fire", {"transition": "Look"}, land=False)
        refused = (await h.send("inject", {"nested_id": str(made["work"].net_id), "place": "In", "token": 1}, land=False))[-1]
        assert refused["error"]["code"] == "held_by_firing"
        assert f"of transition 'Look' of net 'port', between tries, reads the token that carries the net, {ENDS}, and" \
            in refused["error"]["message"]
        close(h)

    asyncio.run(go())


# --- an amount a firing between tries reads ---


def vat(state: str) -> Net:
    """``Look`` reads 5 of the 6 at ``Vat``, its firing as ``state`` says; ``Pour`` would take 3."""
    return NetOperations.build([
        QuantitativePlace("Vat", "whole", 6),
        Transition("Look", declined, inputs=[Arcs.read("x", "Vat", amount=5)], inline=True,
                   **({"waits_for_launch": True} if state == "reserved" else {"tries": 2})),
        Transition("Pour", lambda x: None, inputs=[Arcs.take("x", "Vat", amount=3)], inline=True),
    ], exposed=True)


@pytest.mark.parametrize("state", STATES)
def test_a_take_that_waits_for_an_amount_such_a_firing_reads_says_so(state: str):
    async def go() -> None:
        net, between = vat(state), state == "between tries"
        look = await NetOperations.fire(net, "Look")
        assert look is not None and look.between_tries is between
        reads = "reads 5 of the 6 that place 'Vat' holds"
        said = f", between tries, {reads}, {ENDS}" if between else f" {reads}, until it lands"
        with pytest.raises(AmountBeingReadError) as fired:
            await NetOperations.fire(net, "Pour")
        assert str(fired.value) == (
            f"firing 'Pour' by name is refused: transition 'Pour' waits for a read to end: firing {look.id} of transition "
            f"'Look'{said}, so 1 may be taken and not the 3 of input arc 'x'. Fire it again once that firing has "
            f"{'ended' if between else 'landed'}."
        )
        assert fired.value.between_tries is between
        with pytest.raises(AmountBeingReadError) as removed:
            NestedNets.remove_amount(net, "Vat", 3)
        assert (removed.value.firing, removed.value.between_tries) == (look.id, between)

    asyncio.run(go())


# --- a firing between tries whose last try's function runs on ---


def test_a_token_that_such_a_firing_reads_and_its_abandoned_function_keeps_is_told_as_held_by_both():
    """The function of the first try runs on, and the firing reads the token after it returns too."""
    source = ManualTime(NINE)
    gate = Gate(source, datetime.timedelta(seconds=2))

    def look(box: Net, firing: FiringInfo) -> None:
        gate(1, firing)

    work = plain()
    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Transition("Look", look, inputs=[Arcs.read("box", "Dock")], inline=False, tries=3, real_time_limit=1.0,
                   wait_between_tries=Timings.after(datetime.timedelta(seconds=5))),
        Transition("Eat", lambda m: None, inputs=[Arcs.take("m", "Dock")], inline=True),
    ], clock=Clock.simulated(NINE, rate=0, source=source), exposed=True)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Look")
        assert firing is not None and gate.entered.acquire(timeout=5)
        assert await NetOperations.catch_up(net) == [] and firing.between_tries

        def both(what: str, of: str = "") -> str:
            return (
                f"the function of firing {firing.id} of transition 'Look'{of}, abandoned when its firing ran out of time, was handed "
                f"{what}, until it returns, and the firing, between tries, reads it, {ENDS}, and"
            )

        once = "once the function has returned and that firing has ended."
        with pytest.raises(HeldByFiringError) as written:
            NestedNets.put(work, "In", [1])
        assert both("the token that carries the net", f" of net '#{net.net_id}'") in str(written.value)
        assert str(written.value).endswith(f"Make the change {once}") and written.value.between_tries
        assert written.value.also == ()  # one firing is one reason
        assert [each.firing for each in NetOperations.net_held_by(work)] == [firing.id]
        with pytest.raises(BeingReadError) as moved:
            NestedNets.take(net, "Dock", 1)
        assert both("a token there") in str(moved.value)
        assert str(moved.value).endswith(f"Make the change {once}") and moved.value.between_tries

        waiting = NetOperations.waiting(work)
        assert waiting is not None and waiting.words.endswith(
            f"is held by the function of firing {firing.id} of transition 'Look' of net '#{net.net_id}', abandoned when its firing "
            f"ran out of time, until it returns, and by the firing, between tries, {ENDS}"
        )

        gate.open.set()
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
        assert firing.between_tries
        with pytest.raises(BeingReadError) as still:
            NestedNets.take(net, "Dock", 1)
        assert f"firing {firing.id} of transition 'Look', between tries, reads a token there, {ENDS}, and" in str(still.value)
        await NetOperations.cancel_in_flight(net)
        assert len(NestedNets.take(net, "Dock", 1)) == 1

    try:
        asyncio.run(go())
    finally:
        gate.open.set()
