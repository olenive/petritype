"""Within one call a carrier's keys are worked out once, as the call ends, wherever the
call took the carrier meanwhile (``rules/nets-and-tokens.md`` 9, 12): moved to
another place, through a port, or on in another token, after its nets changed as it
landed, they are worked out where it rests, and the call meets a key that fails
there. A token passed back to its place, its nets unchanged, keeps the keys it was
taken with. One a firing holds has them worked out by the first read, once, a failure
met by the call that made the change or, that one having ended, by the call that ends
the firing. One the call used up, and what is inside it, is asked nothing.

Each key function records its place and the crates it counted, ``Bays(2)``, in order:
the moment and the argument of each ask."""

import asyncio
import copy
import dataclasses
import datetime
from typing import Any, Callable, Iterable, Literal, Optional

import pytest

from petritype import (
    Arcs,
    ExecutionMode,
    Filters,
    KeyFailedError,
    Landed,
    Launched,
    ManualTime,
    NestedNets,
    Net,
    NetOperations,
    PassOn,
    Place,
    Query,
    RunContext,
    Runner,
    Timings,
    Transition,
    TransitionFailedError,
    petri_net,
)
from petritype.core.keys import Key
from petritype.core.serialisation import Templates
from tests.firing_helpers import HeldStarts
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire, where

pytestmark = pytest.mark.counts_calls

Act = Literal["moved", "back", "used up", "carried on"]


def run(coroutine):
    return asyncio.run(coroutine)


class Keys:
    """Key functions that count the crates in a net, at any depth: ``asked`` what they
    were asked, in order, and ``fails`` the asks that raise, by the words they are
    recorded with or their place alone."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.fails: set[str] = set()

    def counted(self, where: str) -> Key:
        def crates(token: Any) -> int:
            found = crates_in(token)
            call = f"{where}({found})"
            self.asked.append(call)
            if where in self.fails or call in self.fails:
                raise RuntimeError(f"{call} broke")
            return found

        return Key(crates, kind=int)

    def take(self) -> list[str]:
        """What was asked since the last take."""
        asked, self.asked[:] = list(self.asked), []
        return asked


@dataclasses.dataclass
class Barge:
    """A token that carries nets by name."""

    nets: dict[str, Net]

    def __petritype_nets__(self) -> dict[str, Net]:
        return self.nets


def crates_in(token: Any) -> int:
    """The crates in the ``Crates`` of the nets a token carries and of the nets in
    their ``Bays``."""
    if isinstance(token, Barge):
        return sum(crates_in(net) for net in token.nets.values())
    crates, bays = token.place_named("Crates"), token.place_named("Bays")
    return (len(crates.tokens) if crates is not None else 0) + sum(crates_in(bay) for bay in (bays.tokens if bays else ()))


def the_crate(crate: int) -> int:
    return crate


def bay(crates: int, waits: bool = False) -> Net:
    """A bay whose ``Load`` moves a crate to ``Loaded``, on a thread, or waiting for its
    launch."""
    return NetOperations.build([
        Place("Crates", int, list(range(crates))), Place("Loaded", int),
        Transition("Load", the_crate, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")],
                   waits_for_launch=waits),
    ], exposed=True)


def port(
    keys: Keys, bays: Iterable[Net], act: Act = "moved", *, cancels: bool = False, function: Optional[Callable] = None,
    inline: bool = True,
) -> tuple[Net, Net]:
    """A port whose ``Yards`` holds a yard whose ``Bays`` holds ``bays``, each place that
    holds nets keyed by the crates inside, and the yard; no step enters either.
    ``Take`` takes the yard, cancelling what is reserved in it where ``cancels``, and
    moves it to ``Moved``, passes it back, uses it up, or carries its net on in a new
    token in ``Barges``."""
    yard = NetOperations.build([
        Place("Bays", Net, list(bays), nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Crates", int),
    ], exposed=True)

    def passed_on(yard: Net) -> PassOn:
        return PassOn(yard)

    def used_up(yard: Net) -> int:
        return 1

    def carried_on(yard: Net) -> Barge:
        return Barge({"yard": yard})

    functions: dict[str, Callable] = {
        "moved": passed_on, "back": passed_on, "used up": used_up, "carried on": carried_on,
    }
    to = {"moved": "Moved", "back": "Yards", "used up": "Used", "carried on": "Barges"}[act]
    net = NetOperations.build([
        *(Place(name, Net, tokens, nested=True, stepping="passive", keys={"crates": keys.counted(name)})
          for name, tokens in (("Yards", [yard]), ("Moved", []))),
        Place("Barges", Barge, nested=True, stepping="passive", keys={"crates": keys.counted("Barges")}),
        Place("Used", int),
        Transition(
            "Take", function or functions[act], inline=inline,
            inputs=[Arcs.take("yard", "Yards", cancels_reserved=cancels, reaches=("Crates",) if function else ())],
            outputs=[Arcs.output("out", to, passes_on="yard" if act in ("moved", "back") else None)],
        ),
    ], exposed=True)
    keys.take()
    return net, yard


def keys_of(net: Net, place: str) -> list[dict]:
    """The keys of each token of ``place``, as a query reads them."""
    return [match.keys for match in Query.matches(net, places=[place])]


async def met(call: Any) -> list[tuple[str, str]]:
    """The place of each key ``call`` met a failure of and what its function raised, the
    first raised and then those noted on it, none for a call that raises none."""
    try:
        await call
    except KeyFailedError as error:
        first = [(error.place, str(error.__cause__))]
        noted = [note.split("RuntimeError: ")[1] for note in getattr(error, "__notes__", [])]
        return first + [(words.split("(")[0], words) for words in noted]
    return []


# --- a carrier whose nets change as it lands ------------------------------------------------------


@pytest.mark.parametrize("fails", [(), ("Bays",), ("own",), ("Bays", "own")])
@pytest.mark.parametrize("act", ["moved", "back", "used up", "carried on"])
def test_a_carrier_whose_reservation_is_cancelled_as_it_lands_is_asked_where_it_rests(act, fails):
    """The cancel puts a crate back in the bay, after the landing asked the yard's key
    for the place it goes to: the bay's key and then the yard's own are asked as the
    call ends. Used up, neither is."""
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)], act, cancels=True)
    [held] = yard.place_named("Bays").tokens
    own = {"moved": "Moved", "back": "Yards", "used up": None, "carried on": "Barges"}[act]

    async def go():
        reserved = await NetOperations.fire(held, "Load")
        assert reserved.reserved and keys.take() == ["Bays(2)", "Yards(2)"]
        keys.fails.update(f"{own}(3)" if each == "own" else each for each in fails)
        return await met(NetOperations.fire(net, "Take", wait=True))

    told = run(go())
    assert keys.take() == {
        "moved": ["Moved(2)", "Bays(3)", "Moved(3)"], "back": ["Bays(3)", "Yards(3)"], "used up": [],
        "carried on": ["Barges(2)", "Bays(3)", "Barges(3)"],
    }[act]
    assert held.place_named("Crates").tokens == [0, 1, 2], "the reservation was cancelled"
    if own is None:
        assert told == []
        return
    failed = [("Bays", "Bays(3) broke")] * ("Bays" in fails) + [(own, f"{own}(3) broke")] * ("own" in fails)
    assert told == failed
    assert keys_of(net, own) == [{} if "own" in fails else {"crates": 3}]
    assert keys_of(yard, "Bays") == [{} if "Bays" in fails else {"crates": 3}]
    assert keys.take() == [], "no read asks"


def test_a_failure_names_the_place_the_carrier_rests_in():
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)], cancels=True)
    [held] = yard.place_named("Bays").tokens

    async def go():
        await NetOperations.fire(held, "Load")
        keys.fails.add("Moved(3)")
        with pytest.raises(KeyFailedError) as raised:
            await NetOperations.fire(net, "Take", wait=True)
        return raised.value

    error = run(go())
    assert (error.key, error.place, error.token_id) == ("crates", "Moved", net.place_named("Moved").token_ids[0])


def test_an_observer_of_the_landing_reads_a_moved_carrier_s_keys_for_the_call_once():
    """The first read before the call ends works them out, and the call meets what failed
    there first."""
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)], cancels=True)
    [held] = yard.place_named("Bays").tokens
    seen: list = []
    NetOperations.observe(net, lambda event, _path, _net: isinstance(event, Landed) and seen.extend(keys_of(net, "Moved") * 2))

    async def go():
        await NetOperations.fire(held, "Load")
        keys.take()
        keys.fails.update({"Moved(3)", "Bays"})
        return await met(NetOperations.fire(net, "Take", wait=True))

    assert run(go()) == [("Moved", "Moved(3) broke"), ("Bays", "Bays(3) broke")]
    assert seen == [{}, {}] and keys.take() == ["Moved(2)", "Moved(3)", "Bays(3)"]


@pytest.mark.parametrize("act", ["moved", "back"])
def test_a_cancel_in_several_nets_of_a_carrier_asks_it_once_after_them_all(act):
    """Two bays of the yard have a firing reserved, and both are cancelled: the yard is
    asked after both, once."""
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True), bay(5, waits=True)], act, cancels=True)

    async def go():
        for held in yard.place_named("Bays").tokens:
            await NetOperations.fire(held, "Load")
        keys.take()
        await NetOperations.fire(net, "Take", wait=True)

    run(go())
    assert keys.take() == (
        ["Moved(6)", "Bays(3)", "Bays(5)", "Moved(8)"] if act == "moved" else ["Bays(3)", "Bays(5)", "Yards(8)"]
    )


def test_a_cancel_in_two_nets_one_token_carries_asks_it_once():
    keys = Keys()

    def passed_on(barge: Barge) -> PassOn:
        return PassOn(barge)

    barge = Barge({"fore": bay(3, waits=True), "aft": bay(5, waits=True)})
    net = NetOperations.build([
        *(Place(name, Barge, tokens, nested=True, stepping="passive", keys={"crates": keys.counted(name)})
          for name, tokens in (("Quay", [barge]), ("Sea", []))),
        Transition("Sail", passed_on, inline=True, inputs=[Arcs.take("barge", "Quay", cancels_reserved=True)],
                   outputs=[Arcs.output("out", "Sea", passes_on="barge")]),
    ], exposed=True)

    async def go():
        for held in barge.nets.values():
            await NetOperations.fire(held, "Load")
        keys.take()
        await NetOperations.fire(net, "Sail", wait=True)

    run(go())
    assert keys.take() == ["Sea(6)", "Sea(8)"]
    assert keys_of(net, "Sea") == [{"crates": 8}]


def add_a_crate(yard: Net) -> PassOn:
    NestedNets.put(yard, "Crates", [9])
    return PassOn(yard)


@pytest.mark.parametrize(("act", "fails", "asked", "rests"), [
    ("moved", None, ["Moved(1)", "Moved(2)"], {"crates": 2}),
    ("moved", "Moved(2)", ["Moved(1)", "Moved(2)"], {}),
    ("moved", "Moved(1)", ["Moved(1)"], None),
    ("back", None, ["Yards(2)"], {"crates": 2}),
    ("back", "Yards(2)", ["Yards(2)"], {}),
])
def test_a_carrier_its_transition_function_wrote_into_is_asked_once_the_write_is_made(act, fails, asked, rests):
    """A key that fails before the write refuses the landing; one that fails after it
    leaves the yard where it landed, without keys, and the call meets it."""
    keys = Keys()
    net, yard = port(keys, [bay(1)], act, function=add_a_crate)
    keys.fails.update([fails] if fails else [])

    async def go():
        fired: list = []

        async def fire():
            fired.append(await NetOperations.fire(net, "Take", wait=True))

        return await met(fire()), fired

    told, fired = run(go())
    assert keys.take() == asked
    if rests is None:
        assert told == [] and not fired[0].outcome.landed, "the landing is refused"
        assert keys_of(net, "Yards") == [{"crates": 1}]
        return
    place = "Moved" if act == "moved" else "Yards"
    assert told == ([(place, f"{fails} broke")] if fails else [])
    assert yard.place_named("Crates").tokens == [9] and keys_of(net, place) == [rests]
    assert keys.take() == [], "no read asks"


@pytest.mark.parametrize("fails", [False, True])
def test_a_cancelled_carrier_that_moves_into_a_port_is_asked_there(fails):
    """``Enter`` takes a bay, cancelling what is reserved in it, and its function puts it
    through the port of the dock it took beside it."""
    keys = Keys()
    dock = NetOperations.build([
        Place("Berth", Net, nested=True, stepping="passive", port=True, keys={"crates": keys.counted("Berth")}),
    ])
    entering = bay(3, waits=True)

    def enter(bay: Net, dock: Net) -> PassOn:
        NestedNets.put(dock, "Berth", [PassOn(bay)])
        return PassOn(dock)

    net = NetOperations.build([
        Place("Bays", Net, [entering], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Docks", Net, [dock], nested=True, stepping="passive"),
        Place("Full", Net, nested=True, stepping="passive"),
        Transition("Enter", enter, inline=True, inputs=[
            Arcs.take("bay", "Bays", cancels_reserved=True),
            Arcs.take("dock", "Docks", reaches=(Arcs.reach("Berth", passes_on="bay"),)),
        ], outputs=[Arcs.output("out", "Full", passes_on="dock")]),
    ], exposed=True)

    async def go():
        await NetOperations.fire(entering, "Load")
        keys.take()
        keys.fails.update({"Berth(3)"} if fails else ())
        return await met(NetOperations.fire(net, "Enter", wait=True))

    assert run(go()) == ([("Berth", "Berth(3) broke")] if fails else [])
    assert keys.take() == ["Berth(2)", "Berth(3)"]
    assert net.place_named("Full").tokens == [dock] and dock.place_named("Berth").tokens == [entering]
    assert keys_of(dock, "Berth") == [{} if fails else {"crates": 3}]


def harbour(keys: Keys, cancels: bool, inline: bool) -> tuple[Net, Net]:
    """A harbour whose ``Enter`` takes a bay, which it changes, a crate put into it or,
    where it ``cancels``, its reservation cancelled, and moves it through the port ``Bays``
    of the dock it passes on to ``Full``, both places keyed; and the bay."""
    dock = NetOperations.build([
        Place("Bays", Net, nested=True, stepping="passive", port=True, keys={"crates": keys.counted("Bays")}),
    ])
    entering = bay(3, waits=cancels)

    def enter(bay: Net, dock: Net) -> PassOn:
        if not cancels:
            NestedNets.put(bay, "Crates", [9])
        NestedNets.put(dock, "Bays", [PassOn(bay)])
        return PassOn(dock)

    async def enter_async(bay: Net, dock: Net) -> PassOn:
        return enter(bay, dock)

    return NetOperations.build([
        Place("Quay", Net, [entering], nested=True, stepping="passive"),
        Place("Docks", Net, [dock], nested=True, stepping="passive"),
        Place("Full", Net, nested=True, stepping="passive", keys={"crates": keys.counted("Full")}),
        Transition("Enter", enter if inline else enter_async, inline=inline, inputs=[
            Arcs.take("bay", "Quay", cancels_reserved=cancels, reaches=("Crates",)),
            Arcs.take("dock", "Docks", reaches=(Arcs.reach("Bays", passes_on="bay"),)),
        ], outputs=[Arcs.output("out", "Full", passes_on="dock")]),
    ], exposed=True), entering


@pytest.mark.parametrize("fails", [False, True], ids=["none fails", "each fails"])
@pytest.mark.parametrize("cancels", [False, True], ids=["written", "cancelled"])
@pytest.mark.parametrize("depth", [0, 1, 2], ids=["alone", "carried", "carried twice"])
def test_of_the_carriers_a_call_changed_the_innermost_is_asked_first(depth: int, cancels: bool, fails: bool):
    """The bay, then the dock it is in, then each carrier around the harbour, outward,
    though those around changed first, and each once: the call raises the bay's failure,
    and tells the others in that order beside it (PROTOCOL.md §13.1)."""
    keys = Keys()
    net, entering = harbour(keys, cancels, inline=False)
    inner, around = net, ["Harbours", "Seas"][:depth]
    for name in around:
        net = NetOperations.build([
            Place(name, Net, [net], nested=True, stepping="passive", keys={"crates": keys.counted(name)}),
        ], exposed=True)

    async def go():
        if cancels:
            await NetOperations.fire(entering, "Load")
        firing = await NetOperations.fire(inner, "Enter")
        await asyncio.wait({firing._flight.task})
        keys.take()
        crates = 3 if cancels else 4
        asked = [f"Bays({crates})", f"Full({crates})", *(f"{name}(0)" for name in around)]
        keys.fails.update(asked if fails else ())
        return asked, await met(NetOperations.catch_up(net))

    asked, told = run(go())
    assert keys.take() == ["Full(0)", *asked], "the first as the landing is made ready"
    assert told == ([(each.split("(")[0], f"{each} broke") for each in asked] if fails else [])


def test_a_run_asks_the_innermost_first_too_and_ends_with_its_failure():
    """A sequential one, which launches and lands as one part of its change."""
    keys = Keys()
    inner, _bay = harbour(keys, cancels=False, inline=True)
    net = NetOperations.build([
        Place("Harbours", Net, [inner], nested=True, keys={"crates": keys.counted("Harbours")}),
    ], exposed=True)
    keys.take()
    keys.fails.update({"Bays(4)", "Full(4)", "Harbours(0)"})
    assert run(met(Runner.run(RunContext(net=net)))) == [
        (name, f"{name}({crates}) broke") for name, crates in (("Bays", 4), ("Full", 4), ("Harbours", 0))
    ]
    assert keys.take() == ["Bays(3)", "Full(0)", "Bays(4)", "Full(4)", "Harbours(0)"]


@pytest.mark.asyncio
@pytest.mark.parametrize("carried", [False, True], ids=["the loaded net's", "a carried net's"])
async def test_the_wire_names_the_innermost_key_that_failed(carried: bool):
    """The answer of the ``fire`` that moves the bay, in the loaded net or in one it
    carries: ``data`` names the bay's key, and the message then the others."""
    keys, inner = Keys(), []

    @petri_net(name="harbour")
    def loaded_net() -> Net:
        net, _bay = harbour(keys, cancels=False, inline=True)
        inner.append(net)
        if not carried:
            return net
        return NetOperations.build([
            Place("Harbours", Net, [net], nested=True, keys={"crates": keys.counted("Harbours")}),
        ], exposed=True)

    wire = Wire(loaded_net)
    await wire.send("load", {"net": "harbour"})
    keys.fails.update({"Bays(4)", "Full(4)", "Harbours(0)"})
    keys.take()
    error = (await wire.answer("fire", {} if carried else {"transition": "Enter"}))["error"]
    [dock] = inner[0].place_named("Full").tokens
    place = where(wire.owner, dock)
    assert error["code"] == "key_failed"
    assert error["data"] == {"key": "crates", "place": "Bays", "token": str(dock.place_named("Bays").token_ids[0]), **place}
    said = [error["message"].index(f"{each} broke") for each in ("Bays(4)", "Full(4)", *(["Harbours(0)"] if carried else []))]
    assert said == sorted(said)


@pytest.mark.asyncio
@pytest.mark.parametrize("told", ["an answer", "a stop", "a notification"])
async def test_the_wire_names_the_innermost_key_though_an_event_read_the_outer_first(told: str):
    """The landing's event tells the key of the yard it moved, asked then, before the bay's,
    inside it, whose reservation the landing cancelled."""
    keys, made = Keys(), []

    @petri_net(name="yards")
    def loaded_net() -> Net:
        made[:] = port(keys, [bay(3, waits=True)], cancels=True, inline=told != "a notification")
        return made[0]

    wire = Wire(loaded_net)
    await wire.send("load", {"net": "yards"})
    yard = made[1]
    await NetOperations.fire(yard.place_named("Bays").tokens[0], "Load")
    keys.fails.update({"Bays(3)", "Moved(3)"})
    keys.take()
    out = await wire.send("start" if told == "a stop" else "fire")
    lines = [*out.lines, *await wire.woken(out)]
    assert keys.take() == ["Moved(2)", "Moved(3)", "Bays(3)"]
    [found] = [line.get("error") or line["params"] for line in lines
               if "data" in (line.get("error") or line.get("params") or {})]
    assert found["data"] == {"key": "crates", "place": "Bays", "token": str(yard.place_named("Bays").token_ids[0]),
                             **where(wire.owner, yard)}
    assert found["message"].index("Bays(3) broke") < found["message"].index("Moved(3) broke")


def docks(keys: Keys) -> tuple[Net, list[Net]]:
    """A net whose ``Docks`` holds a dock whose ``Bays`` holds a bay, both places keyed, and
    the dock and the bay, in each of which ``Load`` moves a crate as a task."""
    async def loads(crate: int) -> int:
        return crate

    def load(*more: Any) -> Net:
        return NetOperations.build([
            Place("Crates", int, [1, 2]), Place("Loaded", int), *more,
            Transition("Load", loads, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")]),
        ], exposed=True)

    inside = load()
    dock = load(Place("Bays", Net, [inside], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}))
    return NetOperations.build([
        Place("Docks", Net, [dock], nested=True, stepping="passive", keys={"crates": keys.counted("Docks")}),
        Place("Bells", int, [1]), Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True),
    ], exposed=True), [dock, inside]


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["a call", "a request"])
async def test_a_call_that_lands_around_a_carrier_and_then_in_it_asks_the_inner_key_first(by: str):
    """It lands from the outermost net down, so the dock changed first."""
    keys, made = Keys(), []

    @petri_net(name="docks")
    def loaded_net() -> Net:
        made[:] = docks(keys)
        return made[0]

    wire = Wire(loaded_net)
    await wire.send("load", {"net": "docks"})
    net, (dock, inside) = made
    firings = [await NetOperations.fire(each, "Load") for each in (dock, inside)]
    await asyncio.wait({firing._flight.task for firing in firings})
    keys.take()
    keys.fails.update({"Bays", "Docks"})
    if by == "a call":
        assert await met(NetOperations.catch_up(net)) == [("Bays", "Bays(1) broke"), ("Docks", "Docks(2) broke")]
    else:
        lines = list((await wire.send("fire", {"transition": "Ring"})).lines)
        order = [line.get("method") for line in lines]
        assert "result" in lines[-1] and order.index("key_failed") < order.index("launched"), "landed before it is served"
        notification = lines[order.index("key_failed")]
        error = notification["params"]
        assert error["data"] == {"key": "crates", "place": "Bays", "token": str(dock.place_named("Bays").token_ids[0]),
                                 **where(wire.owner, dock)}
        assert error["message"].index("Bays(1) broke") < error["message"].index("Docks(2) broke")
    assert keys.take() == ["Bays(1)", "Docks(2)"]


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_run_ends_with_the_key_of_a_carrier_its_firing_moved(mode):
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)], cancels=True)
    [held] = yard.place_named("Bays").tokens
    run(NetOperations.fire(held, "Load"))
    keys.take()
    keys.fails.add("Moved(3)")
    assert run(met(Runner.run(RunContext(net=net, mode=mode)))) == [("Moved", "Moved(3) broke")]
    assert keys.take() == ["Moved(2)", "Bays(3)", "Moved(3)"]
    assert keys_of(net, "Moved") == [{}]


# --- a carrier the call takes after its nets changed ----------------------------------------------


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize(("act", "asked"), [
    ("moved", ["Moved(2)", "Bays(2)"]), ("back", ["Yards(2)", "Bays(2)"]), ("used up", []),
    ("carried on", ["Barges(2)", "Bays(2)"]),
])
def test_a_carrier_a_fire_takes_after_a_landing_in_it_is_asked_where_it_rests(act, asked, fails):
    """A fire lands the bay's ``Load``, then takes the yard, in one call. The yard's key
    is asked as it lands, and the bay's as the call ends; used up, neither."""
    keys = Keys()
    net, yard = port(keys, [bay(3)], act)
    [held] = yard.place_named("Bays").tokens

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        keys.take()
        keys.fails.update({"Bays"} if fails else ())
        return await met(NetOperations.fire(net, "Take", wait=True))

    told = run(go())
    assert held.place_named("Loaded").tokens == [0], "it landed"
    assert keys.take() == asked
    assert told == ([("Bays", "Bays(2) broke")] if fails and act != "used up" else [])


def test_nothing_inside_a_used_up_carrier_is_asked_at_any_depth():
    """The dock used up holds the port, which holds the yard and its bay."""
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)])
    [held] = yard.place_named("Bays").tokens
    dock = NetOperations.build([Place("Ports", Net, [net], nested=True, stepping="passive")], exposed=True)
    sea = NetOperations.build([
        Place("Docks", Net, [dock], nested=True, stepping="passive"), Place("Used", int),
        Transition("Scrap", lambda dock: 1, inline=True, inputs=[Arcs.take("dock", "Docks", cancels_reserved=True)],
                   outputs=[Arcs.output("out", "Used")]),
    ], exposed=True)
    run(NetOperations.fire(held, "Load"))
    assert keys.take() == ["Bays(2)", "Yards(2)"], "each rests in a net that rests"
    run(NetOperations.fire(sea, "Scrap", wait=True))
    assert held.place_named("Crates").tokens == [0, 1, 2] and keys.take() == []


@pytest.mark.parametrize("fails", [False, True])
def test_a_read_of_what_the_call_then_uses_up_is_met_by_the_call(fails):
    """What a read asked during the call was asked: its failure is met, though the
    carrier is gone as the call ends, and nothing more is asked."""
    keys = Keys()
    net, yard = port(keys, [bay(3)], "used up")
    [held] = yard.place_named("Bays").tokens
    NetOperations.observe(net, lambda event, _path, _net: isinstance(event, Launched) and keys_of(yard, "Bays"))

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        keys.take()
        keys.fails.update({"Bays"} if fails else ())
        return await met(NetOperations.fire(net, "Take", wait=True))

    assert run(go()) == ([("Bays", "Bays(2) broke")] if fails else [])
    assert keys.take() == ["Bays(2)"]


def test_a_carrier_a_failed_firing_puts_back_in_the_call_is_asked_where_it_went_back():
    """The landing in ``Moved`` is refused for its key, so the yard is back, its keys
    still to be worked out."""
    keys = Keys()
    net, yard = port(keys, [bay(3)])
    [held] = yard.place_named("Bays").tokens

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        keys.take()
        keys.fails.add("Moved")
        return await NetOperations.fire(net, "Take", wait=True)

    fired = run(go())
    assert fired is not None and fired.outcome is not None and not fired.outcome.landed
    assert keys.take() == ["Moved(2)", "Bays(2)", "Yards(2)"]
    assert keys_of(net, "Yards") == [{"crates": 2}] and keys.take() == []


# --- a token passed back to its place, its nets unchanged ------------------------------------------


def test_a_token_passed_back_to_its_place_keeps_its_keys_and_one_moved_is_asked():
    keys = Keys()
    net, _yard = port(keys, [bay(3)], "back")
    run(NetOperations.fire(net, "Take", wait=True))
    assert keys.take() == [] and keys_of(net, "Yards") == [{"crates": 3}]
    net, _yard = port(keys, [bay(3)])
    run(NetOperations.fire(net, "Take", wait=True))
    assert keys.take() == ["Moved(3)"] and keys_of(net, "Moved") == [{"crates": 3}]


def test_of_several_tokens_along_an_arc_only_those_new_to_the_place_are_asked():
    """``Turn`` takes two crates of one place, both keyed, and passes them back; a new
    crate lands beside them along another arc."""
    asked: list[int] = []

    def size(crate: int) -> int:
        asked.append(crate)
        return crate

    def turn(crates: list[int]) -> Any:
        from petritype import Results

        return Results(back=[PassOn(crate) for crate in crates], new=9)

    net = NetOperations.build([
        Place("Crates", int, [1, 2], keys={"size": size}),
        Transition("Turn", turn, inline=True, inputs=[Arcs.take("crates", "Crates", list_of=2)], outputs=[
            Arcs.output("back", "Crates", count=2, passes_on="crates"), Arcs.output("new", "Crates"),
        ]),
    ], exposed=True)
    del asked[:]
    run(NetOperations.fire(net, "Turn", wait=True))
    assert asked == [9]
    assert keys_of(net, "Crates") == [{"size": 1}, {"size": 2}, {"size": 9}]


def test_a_token_without_keys_passed_back_to_its_place_has_them_worked_out_as_it_lands():
    """It rests without keys: a key that fails still refuses the landing, and the yard is
    back without keys; one that is lawful again gives them back."""
    keys = Keys()
    net, yard = port(keys, [bay(3)], "back")
    keys.fails.add("Yards")
    with pytest.raises(KeyFailedError):
        NestedNets.put(yard, "Crates", [1])
    assert keys.take() == ["Yards(4)"]
    fired = run(NetOperations.fire(net, "Take", wait=True))
    assert fired is not None and fired.outcome is not None
    assert isinstance(fired.outcome.error, TransitionFailedError) and keys.take() == ["Yards(4)"]
    assert keys_of(net, "Yards") == [{}] and keys.take() == []
    keys.fails.clear()
    run(NetOperations.fire(net, "Take", wait=True))
    assert keys.take() == ["Yards(4)"] and keys_of(net, "Yards") == [{"crates": 4}]


# --- a carrier in a firing's hold ------------------------------------------------------------------


@pytest.mark.parametrize("breaks", [False, True], ids=["lands", "fails"])
@pytest.mark.parametrize("fails", [False, True])
def test_a_carrier_a_firing_holds_is_asked_by_the_first_read_once(fails, breaks, monkeypatch):
    """The fire lands the bay's ``Load`` and takes the bay on a thread, in flight as the
    call ends: it rests nowhere, and its key is not asked. The first read asks it,
    once; a key that fails gives that reader none, and the call that ends the firing,
    by landing it or failing it, meets the failure."""
    keys = Keys()
    held = bay(3)

    def leave(bay: Net) -> PassOn:
        if breaks:
            raise ValueError("the tug broke")
        return PassOn(bay)

    net = NetOperations.build([
        Place("Bays", Net, [held], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Gone", Net, nested=True, stepping="passive"),
        Transition("Leave", leave, inputs=[Arcs.take("bay", "Bays")],
                   outputs=[Arcs.output("out", "Gone", passes_on="bay")]),
    ], exposed=True)

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        starts = HeldStarts(monkeypatch)
        keys.take()
        left = await NetOperations.fire(net, "Leave")
        assert left is not None and keys.take() == [], "it rests nowhere"
        keys.fails.update({"Bays"} if fails else ())
        read = [NetOperations.firings_in_flight(net)[0].keys for _ in range(2)]
        assert read == [({} if fails else {"crates": 2},)] * 2
        assert keys.take() == ["Bays(2)"], "worked out as it is read, once"
        await starts.at_the_gate()
        await starts.let_through(1)
        told = await met(NetOperations.wait(net, [left]))
        assert left.outcome is not None and left.outcome.landed is not breaks
        return told

    assert run(go()) == ([("Bays", "Bays(2) broke")] if fails else [])
    assert keys.take() == [], "asked no more"
    if breaks:
        assert keys_of(net, "Bays") == [{} if fails else {"crates": 2}] and keys.take() == []


def test_a_carrier_a_firing_holds_unread_is_asked_as_the_call_that_puts_it_back_ends(monkeypatch):
    keys = Keys()
    held = bay(3)

    def leave(bay: Net) -> int:
        raise ValueError("the tug broke")

    net = NetOperations.build([
        Place("Bays", Net, [held], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Used", int),
        Transition("Leave", leave, inputs=[Arcs.take("bay", "Bays")], outputs=[Arcs.output("out", "Used")]),
    ], exposed=True)

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        starts = HeldStarts(monkeypatch)
        keys.take()
        left = await NetOperations.fire(net, "Leave")
        assert left is not None and keys.take() == []
        await starts.at_the_gate()
        await starts.let_through(1)
        keys.fails.add("Bays")
        return await met(NetOperations.wait(net, [left]))

    assert run(go()) == [("Bays", "Bays(2) broke")]
    assert keys.take() == ["Bays(2)"]
    assert keys_of(net, "Bays") == [{}] and keys.take() == []


@pytest.mark.parametrize("fails", [False, True])
def test_a_read_in_the_call_that_changed_a_carrier_a_firing_holds_is_met_by_that_call(fails):
    """An observer told of the reservation reads the yard's keys as the firing holds it:
    the call that changed the yard meets the failure, and not the one that ends the
    firing."""
    keys = Keys()
    held = bay(3)
    net = NetOperations.build([
        Place("Bays", Net, [held], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Used", int),
        Transition("Leave", lambda bay: 1, waits_for_launch=True, inputs=[Arcs.take("bay", "Bays")],
                   outputs=[Arcs.output("out", "Used")]),
    ], exposed=True)
    read: list = []

    def see(event, _path, _net) -> None:
        if type(event).__name__ == "Reserved" and event.transition == "Leave":
            read.extend(NetOperations.firings_reserved(net)[0].keys)

    NetOperations.observe(net, see)

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        keys.take()
        keys.fails.update({"Bays"} if fails else ())
        first = await met(NetOperations.fire(net, "Leave"))
        assert keys.take() == ["Bays(2)"]
        assert await met(NetOperations.cancel(net, "Leave")) == [], "told once"
        return first

    assert run(go()) == ([("Bays", "Bays(2) broke")] if fails else [])
    assert read == [{} if fails else {"crates": 2}]
    assert keys_of(net, "Bays") == [{} if fails else {"crates": 2}] and keys.take() == []


def test_what_is_inside_a_carrier_a_firing_holds_is_asked_as_the_call_ends(monkeypatch):
    """The yard is in a firing's hold, not used up: its bay rests in it, and its function
    may read the bay's keys."""
    keys = Keys()
    net, yard = port(keys, [bay(3)], inline=False)
    [held] = yard.place_named("Bays").tokens

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        starts = HeldStarts(monkeypatch)
        keys.take()
        left = await NetOperations.fire(net, "Take")
        assert left is not None and keys.take() == ["Bays(2)"]
        await starts.at_the_gate()
        await starts.let_through(1)
        await NetOperations.wait(net, [left])

    run(go())
    assert keys.take() == ["Moved(2)"]
    assert keys_of(net, "Moved") == [{"crates": 2}] and keys_of(yard, "Bays") == [{"crates": 2}]


def test_a_copy_made_in_the_middle_of_a_call_is_no_part_of_it():
    """An observer copies the net while a firing holds a bay the call changed: the copy
    has the bay back in its place, and its keys, asked once as it is made, as a restore asks them."""
    keys = Keys()
    held = Templates.build("held-bay")
    net = NetOperations.build([
        Place("Bays", Net, [held], nested=True, stepping="passive", keys={"crates": keys.counted("Bays")}),
        Place("Used", int),
        Transition("Leave", lambda bay: 1, waits_for_launch=True, inputs=[Arcs.take("bay", "Bays")],
                   outputs=[Arcs.output("out", "Used")]),
    ], exposed=True)
    copies: list[Net] = []

    def copied(event, _path, _net) -> None:
        if type(event).__name__ == "Reserved":
            copies.append(copy.deepcopy(net))

    NetOperations.observe(net, copied)

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.until_returned(held)
        keys.take()
        await NetOperations.fire(net, "Leave")

    run(go())
    assert len(copies) == 1 and keys.take() == ["Bays(2)"], "the copy's alone"
    assert keys_of(copies[0], "Bays") == [{"crates": 2}] and keys.take() == []


@pytest.fixture(autouse=True)
def _held_bay():
    Templates.register("held-bay", lambda: bay(3))
    yield
    Templates.forget("held-bay")


def test_a_filter_and_a_query_read_a_moved_carrier_s_keys_as_the_call_left_them():
    keys = Keys()
    net, yard = port(keys, [bay(3, waits=True)], cancels=True)
    [held] = yard.place_named("Bays").tokens

    async def go():
        await NetOperations.fire(held, "Load")
        await NetOperations.fire(net, "Take", wait=True)

    run(go())
    keys.take()
    assert [match.token for match in Query.matches(net, Filters.equal("crates", 3), places=["Moved"])] == [yard]
    assert Query.distinct(net, "crates") == [3] and keys.take() == []


# --- the protocol runner ---------------------------------------------------------------------------


@pytest.mark.parametrize("fails", [False, True])
def test_a_state_that_lists_a_held_carrier_asks_its_key_once_and_the_landing_tells_a_failure(fails, monkeypatch):
    """``Leave`` holds the bay a due try of ``Load`` landed in, in the same request. A read of the
    bay's own net asks nothing of its key; the loaded net's state shows the keys, asked
    once however many states are read, none where the key fails; and the landing at the
    wake, which no request waits for, tells the failure by a ``key_failed``
    notification."""
    keys = Keys()

    time, tries = ManualTime(datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)), []

    def leave(bay: Net) -> int:
        return 1

    def load(crate: int) -> int:
        tries.append(crate)
        if len(tries) == 1:
            raise ValueError("dropped")
        return crate

    def loading() -> Net:
        return NetOperations.build([
            Place("Crates", int, [0, 1, 2]), Place("Loaded", int),
            Transition("Load", load, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")],
                       inline=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(seconds=60))),
        ], exposed=True)

    @petri_net(name="held-in-a-state")
    def factory() -> Net:
        return NetOperations.build([
            Place("Bays", Net, [loading()], nested=True, stepping="inner_first", keys={"crates": keys.counted("Bays")}),
            Place("Used", int),
            Transition("Leave", leave, inputs=[Arcs.take("bay", "Bays")], outputs=[Arcs.output("out", "Used")]),
        ], exposed=True)

    wire = Wire(factory, time)

    async def go():
        await wire.send("load", {"net": "held-in-a-state"})
        bays = (await wire.answer("get_state"))["result"]["marking"]["places"]["Bays"]["tokens"]
        inside = {"nested_id": bays[0]["nets"][0]["nested_id"]}
        [wake] = (await wire.send("fire")).launches
        time.move_on(datetime.timedelta(seconds=60))
        due = await wake.coroutine  # the next try of Load, which no call has launched
        starts = HeldStarts(monkeypatch)
        keys.take()
        left = await wire.send("fire", {"transition": "Leave"})
        assert "result" in list(left.lines)[-1] and keys.take() == [], "the bay rests nowhere"
        keys.fails.update({"Bays"} if fails else ())
        assert (await wire.answer("get_state", inside))["result"]["marking"]["places"]["Loaded"]["count"] == 1
        assert keys.take() == [], "a read that shows none of its keys"
        for _ in range(2):
            state = (await wire.answer("get_state"))["result"]
            [flying] = state["transitions"]["Leave"]["in_flight"]
            assert flying["tokens"][0]["keys"] == ({} if fails else {"crates": 2})
        assert keys.take() == ["Bays(2)"]
        await starts.at_the_gate()
        await starts.let_through(1)
        woken = await wire.owner.completed(due)
        return [*woken.lines, *await wire.woken(woken), *await wire.woken(left)]

    lines = run(go())
    told = [line["params"] for line in lines if line.get("method") == "key_failed"]
    assert [each["data"] for each in told] == ([{"key": "crates", "place": "Bays", "token": "1"}] if fails else [])
    assert keys.take() == []


def test_a_failure_a_firing_s_end_finds_no_call_to_raise_is_logged(caplog):
    """Every call that ends a firing is a change to raise it; none is dropped without one."""
    from petritype.core.net_components import FiringTokenIds, _KeptKeys, _KeyFailure

    failure = KeyFailedError("crates", "Bays", 1, RuntimeError("Bays(2) broke"))
    ended = FiringTokenIds(keys_failed=[_KeyFailure(failure, "crates", Place("Bays", int), 1)])
    with caplog.at_level("WARNING", logger="petritype.core.net_components"):
        _KeptKeys.told(ended)
    assert ended.keys_failed == [] and [str(failure) in record.getMessage() for record in caplog.records] == [True]
