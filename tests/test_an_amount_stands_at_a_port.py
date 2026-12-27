"""A quantitative place may be a port: one number and one level, whichever net asks, with what the
firings of both nets hold counted; an arc on it from the net around holds the net inside still, but
for an inhibitor arc. No transition function changes an amount in a net it takes, so a net is refused
as it arrives where an arc that takes it reaches a quantitative place in it (rules/nets-inside-nets.md)."""

import dataclasses
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, AmountBeingReadError, Arcs, BindingFunctions, FreeTokenWaiting, Guards, HeldBack, HeldByFiringError, InputArc, Key,
    Level, Net, NestedNets, NetOperations, NotEnabledError, PassOn, Place, Port, QuantitativePlace, QuantitativePlaceError, Results, SubnetHeldError,
    SubnetPlace, Transition, TransitionStatuses,
)
from petritype.core.events import FiringAmount

pytestmark = pytest.mark.asyncio

KEG = Port("Cellar", "Keg")


def nothing(**_: Any) -> None:
    return None


def move(name: str, *arcs: Any, function: Any = nothing, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)],
        **{"inline": function is not None, "auto_concurrency": 9, **declared},
    )


def waiting(name: str, *arcs: Any, **declared: Any) -> Transition:
    return move(name, *arcs, waits_for_launch=True, **declared)


def cellar(*transitions: Transition, present: Any = 10, kind: Any = "whole", **limits: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Keg", kind, present, port=True, **limits), *transitions,
    ], exposed=True, record_events=True, template="Cellar")


def tavern(inside: Net, *nodes: Any, **declared: Any) -> Net:
    return NetOperations.build([SubnetPlace("Cellar", inside), *nodes], exposed=True, record_events=True, **declared)


def degree(net: Net, name: str) -> tuple[bool, int]:
    enabling = TransitionStatuses.of(net, name).enabling
    return enabling.enabled, enabling.enabling_degree


# --- one place for both nets ---


async def test_the_firings_of_both_nets_are_counted_once_each_whichever_net_asks():
    inside = cellar(waiting("Brew", Arcs.output("beer", "Keg", amount=4)), waiting("Spill", Arcs.take("beer", "Keg", amount=1)),
                    capacity=16)
    net = tavern(inside, waiting("Pour", Arcs.take("beer", KEG, amount=3)))
    await NetOperations.fire(inside, "Brew")
    await NetOperations.fire(inside, "Spill")
    await NetOperations.fire(net, "Pour")
    level = Level(amount=6, out=4, coming=4, capacity=16)
    assert NestedNets.level(net, KEG) == NestedNets.level(inside, "Keg") == level and level.room == 2
    assert degree(net, "Pour") == (True, 2) and degree(inside, "Brew") == (False, 0)
    assert inside.export_marking() == {"Keg": 10}, "a save writes what was there before they began"
    await NetOperations.launch(net, "Pour")
    assert NestedNets.level(net, KEG) == Level(amount=6, out=1, coming=4, capacity=16)
    await NetOperations.launch(inside, "Brew")
    await NetOperations.launch(inside, "Spill")
    assert NestedNets.level(net, KEG) == Level(amount=10, capacity=16)


async def test_each_kind_of_arc_acts_at_a_port_as_at_a_place_of_its_own_net():
    handed = []

    def serve(beer: AmountArc[int], gauge: AmountArc[int], rest: AmountArc[int]) -> Results:
        handed.append((beer.arc_amount, gauge.arc_amount, rest.arc_amount, beer.level.amount))
        return Results(back=1)

    net = tavern(cellar(capacity=20), move(
        "Serve", Arcs.take("beer", KEG, amount=3), Arcs.read("gauge", KEG, amount=2), Arcs.read("rest", KEG, amount="all"),
        Arcs.inhibit("full", KEG, amount=11), Arcs.output("back", KEG, at_most=4), function=serve,
    ))
    await NetOperations.fire(net, "Serve")
    assert handed == [(3, 2, 5, 7)] and NestedNets.level(net, KEG).amount == 8
    NestedNets.add_amount(net, KEG, 3)
    assert degree(net, "Serve") == (False, 0), "11 is there"


async def test_a_binding_function_no_function_and_a_batch_move_an_amount_there():
    net = tavern(
        cellar(), QuantitativePlace("Jug", "whole", capacity=4),
        move("Fill", Arcs.take("beer", KEG, amount="x"), Arcs.output("jug", "Jug", amount="x"), function=None,
             binding_function=BindingFunctions.as_much_as_fits("x")),
        move("Bottle", Arcs.take("beer", KEG, amount=2), function=None, batch=True),
    )
    await NetOperations.fire(net, "Fill")
    assert (NestedNets.level(net, KEG).amount, NestedNets.level(net, "Jug").amount) == (6, 4)
    await NetOperations.fire(net, "Bottle")
    assert NestedNets.level(net, KEG).amount == 0
    assert TransitionStatuses.of(net, "Bottle").held_back == HeldBack(limit="minimum", arc="beer", place=KEG, asked=2, had=0)
    with pytest.raises(NotEnabledError, match="port 'Keg' of subnet place 'Cellar' keeps 0 and holds 0"):
        await NetOperations.fire(net, "Bottle")


async def test_what_each_net_keeps_is_worked_out_again_as_the_other_changes_the_number():
    inside = cellar(move("Brew", Arcs.output("beer", "Keg", amount=4)), move("Tap", Arcs.take("beer", "Keg", amount=2)), present=0)
    net = tavern(inside, move("Pour", Arcs.take("beer", KEG, amount=3)))
    assert degree(net, "Pour") == (False, 0) and degree(inside, "Tap") == (False, 0)
    await NetOperations.fire(inside, "Brew")
    assert degree(net, "Pour") == (True, 1) and degree(inside, "Tap") == (True, 2)
    await NetOperations.fire(net, "Pour")
    assert degree(net, "Pour") == degree(inside, "Tap") == (False, 0)


async def test_an_event_names_the_port_as_its_firing_s_net_does():
    inside = cellar()
    net = tavern(inside, move("Pour", Arcs.take("beer", KEG, amount=3)))
    await NetOperations.fire(net, "Pour")
    launched, landed = net.drain_events()
    assert launched.amounts == (FiringAmount("beer", KEG, "take", 3, Level(amount=7, out=3)),)
    assert landed.amounts == (FiringAmount("beer", KEG, "take", 3, Level(amount=7)),)
    assert inside.drain_events() == []


async def test_a_failure_gives_the_amount_back_and_a_save_has_it_in():
    def fails(**_: Any) -> None:
        raise RuntimeError("the tap is stuck")

    net = tavern(cellar(), waiting("Pour", Arcs.take("beer", KEG, amount=3), function=fails))
    await NetOperations.fire(net, "Pour")
    assert NestedNets.level(net, KEG).out == 3
    assert (await NetOperations.launch(net, "Pour")).outcome.landed is False
    assert NestedNets.level(net, KEG) == Level(amount=10)


async def test_reals_are_added_up_with_the_firings_of_the_port_s_own_net_first():
    """0.3 and 0.2 of the net inside, then 0.1 of the net around: 0.6 and not 0.6000000000000001."""
    inside = cellar(waiting("Tap", Arcs.take("beer", "Keg", amount=0.3)), waiting("Leak", Arcs.take("beer", "Keg", amount=0.2)),
                    kind="real", present=0.9)
    net = tavern(inside, waiting("Pour", Arcs.take("beer", KEG, amount=0.1)))
    await NetOperations.fire(inside, "Tap")
    await NetOperations.fire(inside, "Leak")
    await NetOperations.fire(net, "Pour")
    assert NestedNets.level(net, KEG).out == 0.3 + 0.2 + 0.1 == 0.6 != 0.1 + 0.3 + 0.2
    assert NestedNets.level(net, KEG).amount == 0.9 - 0.6


async def test_a_count_of_firings_inside_puts_them_before_those_of_the_net_around():
    """Of 1.4 with 0.2 out around, 4 firings of 0.3 fit counted before it, and 3 counted after."""
    inside = cellar(waiting("Tap", Arcs.take("beer", "Keg", amount=0.3)), kind="real", present=1.4)
    net = tavern(inside, waiting("Pour", Arcs.take("beer", KEG, amount=0.2)))
    await NetOperations.fire(net, "Pour")
    assert 0.3 <= 1.4 - (0.3 + 0.3 + 0.3 + 0.2) and not 0.3 <= 1.4 - (0.2 + 0.3 + 0.3 + 0.3)
    assert degree(inside, "Tap") == (True, 4)


async def test_the_net_inside_has_changed_as_a_firing_around_begins_and_as_it_ends():
    inside = cellar()
    net = tavern(inside, waiting("Pour", Arcs.take("beer", KEG, amount=3)))
    versions = [inside._version]
    for act in (NetOperations.fire, NetOperations.launch):
        await act(net, "Pour")
        versions.append(inside._version)
    assert versions[0] < versions[1] < versions[2]


# --- it holds the net inside still ---


@pytest.mark.parametrize("arc, holds", [
    (Arcs.take("beer", KEG, amount=1), True), (Arcs.read("beer", KEG, amount=1), True),
    (Arcs.read("beer", KEG, amount="all"), True), (Arcs.output("beer", KEG, amount=1), True),
    (Arcs.inhibit("beer", KEG, amount=50), False),
])
async def test_an_arc_there_holds_the_net_inside_still_but_for_an_inhibitor(arc, holds):
    inside = cellar(move("Brew", Arcs.output("beer", "Keg", amount=4)))
    net = tavern(inside, Place("Orders", str, ["ale"]), waiting("Pour", Arcs.take("order", "Orders"), arc, function=lambda order, **_: None))
    await NetOperations.fire(net, "Pour")
    if holds:
        with pytest.raises(SubnetHeldError):
            await NetOperations.fire(inside, "Brew")
        with pytest.raises(HeldByFiringError):
            NestedNets.add_amount(inside, "Keg", 1)
        with pytest.raises(HeldByFiringError):
            NestedNets.add_amount(net, KEG, 1)
        await NetOperations.launch(net, "Pour")
    await NetOperations.fire(inside, "Brew")


# --- a take that waits for a read of the other net ---


async def test_a_read_across_the_port_is_named_with_its_net_and_the_way_to_it():
    inside = cellar(*(waiting(name, Arcs.read("gauge", "Keg", amount=8), auto_concurrency=1) for name in ("Taste", "Try")))
    net = tavern(inside, move("Pour", Arcs.take("beer", KEG, amount=3)))
    await NetOperations.fire(inside, "Try")
    await NetOperations.fire(inside, "Taste")
    assert degree(net, "Pour") == (True, 0)
    with pytest.raises(AmountBeingReadError) as refused:
        await NetOperations.fire(net, "Pour")
    assert (refused.value.firing, refused.value.holder, refused.value.place) == (1, "Try", KEG)
    assert "firing 1 of transition 'Try' of net 'Cellar'" in str(refused.value)
    for reader in inside._live.values():
        reader.cancel = True  # neither waits for its launch any more
    waits = NetOperations.waiting(net)
    assert isinstance(waits, FreeTokenWaiting) and waits.holder.transition == "Try"
    assert [step.place for step in waits.holder.path] == ["Cellar"]


async def test_a_refused_removal_names_the_firing_that_reads_the_most_whichever_net_it_is_of():
    inside = cellar(waiting("Taste", Arcs.read("gauge", "Keg", amount=8)), move("Tap", Arcs.take("beer", "Keg", amount=3)))
    net = tavern(inside, waiting("Look", Arcs.read("gauge", KEG, amount=8)), waiting("Peer", Arcs.read("gauge", KEG, amount=9)))

    def most() -> tuple:
        with pytest.raises(HeldByFiringError) as refused:
            NestedNets.remove_amount(net, KEG, 3)
        [read] = [each for each in (refused.value, *refused.value.also) if isinstance(each, AmountBeingReadError)]
        return read.holder, read.firing

    await NetOperations.fire(inside, "Taste")
    await NetOperations.fire(net, "Look")
    assert most() == ("Taste", 1), "of two as large, that of the port's own net"
    await NetOperations.fire(net, "Peer")
    assert most() == ("Peer", 2)
    assert degree(inside, "Tap") == (True, 0)


# --- a net a firing holds ---


@dataclasses.dataclass
class Barge:
    net: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"hold": self.net}


def hold(present: int = 5, **declared: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Grain", "whole", present, port=True), Place("Notes", str, port=True),
    ], exposed=True, template="Hold", **declared)


def harbour(function: Any, *barges: Barge, reaches: Any = (), keys: Optional[dict] = None, taking: bool = True) -> Net:
    arc = Arcs.take("barge", "Quay", reaches=reaches) if taking else Arcs.read("barge", "Quay")
    return NetOperations.build([
        Place("Quay", Barge, list(barges), nested=True, keys=keys or {}), Place("Sea", Barge, nested=True),
        Transition("Sail", function, inline=True, inputs=[arc],
                   outputs=[Arcs.output("out", "Sea", passes_on="barge")] if taking else []),
    ], exposed=True)


REACHED = (
    "input arc 'barge' of transition 'Sail' takes from there and reaches place 'Grain' of that net, a quantitative place, and "
    "no transition function changes an amount in a net it takes. Leave the place out of the reach, and put what is to change it "
    "at another place there, as a token"
)


def sails(barge: Barge) -> PassOn[Barge]:
    return PassOn(barge)


async def test_a_net_is_refused_as_it_arrives_where_an_arc_that_takes_it_reaches_an_amount():
    for reach in ("Grain", Arcs.reach("Grain", at_most=1), Arcs.reach("Grain", removes=1)):
        with pytest.raises(ValueError) as built:
            harbour(sails, Barge(hold()), reaches=[reach])
        assert REACHED in str(built.value)
        net = harbour(sails, reaches=[reach])
        with pytest.raises(ValueError) as put:
            NestedNets.put(net, "Quay", [Barge(hold())])
        assert REACHED.replace("from there", "from place 'Quay'") in str(put.value)
        assert isinstance(put.value, QuantitativePlaceError) and put.value.place == "Grain"
        assert net.place("Quay").tokens == []


async def test_it_is_refused_on_every_way_in():
    net = harbour(sails, reaches=["Grain"])
    free = NetOperations.build([
        Place("Yard", Barge, [Barge(hold())], nested=True), SubnetPlace("Harbour", NetOperations.build([
            Place("Quay", Barge, nested=True, port=True), Place("Sea", Barge, nested=True),
            Transition("Sail", sails, inputs=[Arcs.take("barge", "Quay", reaches=["Grain"])],
                       outputs=[Arcs.output("out", "Sea", passes_on="barge")]),
        ])),
        Transition("Moor", sails, inline=True, inputs=[Arcs.take("barge", "Yard")],
                   outputs=[Arcs.output("out", Port("Harbour", "Quay"), passes_on="barge")]),
    ])
    firing = await NetOperations.fire(free, "Moor")
    assert firing.outcome.landed is False and "a quantitative place, and no transition function changes" in str(firing.outcome.error)
    assert len(free.place("Yard").tokens) == 1
    [empty] = NestedNets.put(net, "Quay", [Barge(NetOperations.build([Place("Notes", str)]))])
    with pytest.raises(QuantitativePlaceError, match="no transition function changes an amount"):
        NestedNets.replace(net, "Quay", empty, Barge(hold()))


async def test_a_reach_that_names_no_amount_lets_the_net_in():
    def notes(barge: Barge) -> PassOn[Barge]:
        NestedNets.put(barge.net, "Notes", ["sailed"])
        return PassOn(barge)

    net = harbour(notes, Barge(hold()), reaches=["Notes"])
    assert (await NetOperations.fire(net, "Sail")).outcome.landed


async def test_a_function_reads_the_levels_of_a_net_it_holds_and_changes_none():
    seen, refused = [], []

    def tries(barge: Barge) -> Any:
        seen.append(NestedNets.level(barge.net, "Grain"))
        for write in (NestedNets.add_amount, NestedNets.remove_amount, NestedNets.set_amount):
            try:
                write(barge.net, "Grain", 1)
            except Exception as error:
                refused.append(type(error).__name__)
                raise

    for taking in (True, False):
        barge = Barge(hold())
        firing = await NetOperations.fire(harbour(tries, barge, taking=taking), "Sail")
        assert firing.outcome.landed is False
        assert NestedNets.level(barge.net, "Grain") == Level(amount=5)
    assert seen == [Level(amount=5)] * 2 and len(refused) == 2


async def test_a_key_worked_out_from_a_carried_net_follows_an_amount_in_it():
    """``Match`` pairs a barge with the slip of the grain it holds: 7, and it holds 5 at first."""
    def grain(barge: Barge) -> int:
        return NestedNets.level(barge.net, "Grain").amount

    barge = Barge(hold())
    net = NetOperations.build([
        Place("Quay", Barge, [barge], nested=True, keys={"grain": Key(grain, int)}),
        Place("Slips", int, [7], keys={"grain": Key(lambda slip: slip, int)}),
        move("Match", Arcs.read("barge", "Quay"), Arcs.take("slip", "Slips"), function=lambda barge, slip: None,
             guard=Guards.same_key(("barge", "grain"), ("slip", "grain"))),
    ], exposed=True)
    assert degree(net, "Match") == (False, 0)
    NestedNets.add_amount(barge.net, "Grain", 2)
    assert degree(net, "Match") == (True, 1)
    NestedNets.remove_amount(barge.net, "Grain", 1)
    assert degree(net, "Match") == (False, 0)


async def test_a_duplicate_of_a_net_with_a_port_counts_no_firing():
    net = tavern(cellar(), waiting("Pour", Arcs.take("beer", KEG, amount=3)))
    await NetOperations.fire(net, "Pour")
    copy = net.model_copy(deep=True)
    assert NestedNets.level(copy, KEG) == Level(amount=10) and NestedNets.level(net, KEG).out == 3
