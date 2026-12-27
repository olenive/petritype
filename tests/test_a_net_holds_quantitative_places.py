"""A net with quantitative places beside its token places, its ports and its groups, and a
quantitative place inside a net inside it: the net runs as it would without them, and each
one's level is read from outside (``NestedNets.level``)."""

import asyncio

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, Level, NestedNets, Net, NetOperations, Place, Port, QuantitativePlace, SubnetPlace, Transition,
)
from petritype.core.quantities import QuantityHolds


def carry(order: str) -> str:
    return order


def cellar() -> Net:
    return NetOperations.build([
        QuantitativePlace("Keg", "real", 1.5, capacity=2.0, minimum=0.5, port=True),
        Place("Orders", str, port=True),
        QuantitativePlace("Spilt", "real"),
    ])


def tavern(*more) -> Net:
    return NetOperations.build([
        Place("Orders", str, ["ale", "stout"], group="Bar"),
        QuantitativePlace("Till", "whole", 20, group="Money"),
        Place("Served", str),
        SubnetPlace("Cellar", cellar()),
        Transition(
            "Serve", carry, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("served", "Served")], group="Bar",
        ),
        *more,
    ])


def build_refusal(*nodes) -> str:
    with pytest.raises(ValidationError) as refused:
        NetOperations.build(nodes)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def test_the_places_of_both_kinds_are_the_net_s_in_the_order_declared():
    net = tavern()
    assert [place.name for place in net.places] == ["Orders", "Till", "Served", "Cellar"]
    assert net.place_named("Till") is net.places[1]
    assert net.groups == ("Bar", "Money")


def test_the_net_runs_as_it_would_without_them():
    net = tavern()

    async def run() -> None:
        while await NetOperations.fire(net, wait=True):
            pass

    asyncio.run(run())
    assert list(net.place("Served").tokens) == ["ale", "stout"]
    assert NestedNets.level(net, "Till").amount == 20
    assert NestedNets.token_count(net) == 2


def test_a_level_is_read_by_the_place_s_name():
    assert NestedNets.level(tavern(), "Till") == Level(
        amount=20, out=0, coming=0, minimum=0, capacity=None, available=20, room=None, reading=None,
    )
    level = NestedNets.level(cellar(), "Keg")
    assert level == Level[float](
        amount=1.5, out=0.0, coming=0.0, minimum=0.5, capacity=2.0, available=1.0, room=0.5, reading=None,
    )
    assert {type(figure) for _, figure in level if figure is not None} == {float}


def test_a_level_in_a_net_inside_a_net_is_read_by_its_way_there():
    street = NetOperations.build([SubnetPlace("Tavern", tavern())])
    inner = street.subnet("Tavern")
    assert NestedNets.level(inner, Port("Cellar", "Keg")).amount == 1.5, "a port, by its pair"
    assert NestedNets.level(inner.subnet("Cellar"), "Spilt").amount == 0.0, "any place, of the net it is in"
    carrier = NetOperations.build([Place("Taverns", Net, [tavern()], nested=True)])
    [(step, carried)] = NestedNets.walk(carrier)
    assert NestedNets.level(NestedNets.resolve(carrier, [step]), "Till").amount == 20


def test_a_port_has_one_level_whichever_net_asks():
    """What the firings of both nets hold is counted, those of the port's own net first."""
    net = tavern()
    keg = net.subnet("Cellar").place_named("Keg")
    of_firing = QuantityHolds.of_firing
    keg._holds = {(1, 1): of_firing("real", take=0.1), (0, 7): of_firing("real", take=0.2), (0, 2): of_firing("real", take=0.3)}
    level = NestedNets.level(net, Port("Cellar", "Keg"))
    assert level == NestedNets.level(net.subnet("Cellar"), "Keg")
    assert level.out == (0.3 + 0.2) + 0.1 == 0.6 != (0.1 + 0.2) + 0.3
    assert level.amount == 1.5 - 0.6


@pytest.mark.parametrize("key, error, words", [
    ("Vat", KeyError, "the net has no place 'Vat'"),
    (Port("Cellar", "Spilt"), KeyError, "the net has no place"),
    ("Cellar", KeyError, "is a subnet place"),
    ("Orders", ValueError, "reading the level of place 'Orders' is refused: place 'Orders' holds tokens"),
])
def test_only_a_quantitative_place_the_net_reaches_has_its_level_read_so(key, error, words):
    with pytest.raises(error, match=words):
        NestedNets.level(tavern(), key)


def test_a_name_is_unique_among_the_places_of_both_kinds():
    words = "2 places of the net are named 'Keg', one of them a quantitative place: a place's name is unique among all "
    for other in (Place("Keg", int), QuantitativePlace("Keg", "whole"), SubnetPlace("Keg", cellar())):
        assert build_refusal(QuantitativePlace("Keg", "real"), other).startswith(words)


def test_a_place_belongs_to_one_net():
    place = QuantitativePlace("Keg", "real")
    NetOperations.build([place])
    assert build_refusal(place).startswith("quantitative place 'Keg' belongs to net")


def test_every_arc_on_a_quantitative_place_is_refused_at_once():
    def mix(water: float, keg: float) -> tuple[float, float]:
        return water, keg

    assert build_refusal(
        QuantitativePlace("Water", "real"), SubnetPlace("Cellar", cellar()), Place("Mixed", float),
        Transition(
            "Mix", mix,
            inputs=[Arcs.take("water", "Water"), Arcs.read("keg", Port("Cellar", "Keg"))],
            outputs=[Arcs.output("mixed", "Mixed"), Arcs.output("back", "Water")],
        ),
    ) == (
        "input arc 'water' of transition 'Mix' on place 'Water': it declares no amount, and the place holds a number and no "
        "tokens: declare one, amount=2.0; also, input arc 'keg' of transition 'Mix' on port 'Keg' of subnet place 'Cellar': "
        "it declares no amount, and the place holds a number and no tokens: declare one, amount=2.0, or amount=\"all\" for a "
        "survey; also, output arc 'back' of transition 'Mix' on "
        "place 'Water': it declares no amount, and the place holds a number and no tokens: declare one, amount=2.0"
    )


def test_an_inhibitor_arc_on_one_of_reals_that_declares_no_amount_is_refused_too():
    assert "input arc 'full' of transition 'Serve' on place 'Till': it declares no amount" in build_refusal(
        QuantitativePlace("Till", "real"), Place("Orders", str), Place("Served", str),
        Transition(
            "Serve", carry, inputs=[Arcs.take("order", "Orders"), Arcs.inhibit("full", "Till")],
            outputs=[Arcs.output("served", "Served")],
        ),
    )


def test_what_is_under_way_in_a_carried_net_is_found_beside_a_quantitative_place():
    """A quantitative place beside a place whose tokens carry nets: a firing reserved in a
    carried net is found from the net around, which counts it, fires and cancels it as it
    would without the stock."""
    table = NetOperations.build([
        Place("In", str, ["ale"], port=True), Place("Out", str, port=True),
        Transition(
            "Wait", carry, inputs=[Arcs.take("order", "In")], outputs=[Arcs.output("served", "Out")],
            waits_for_launch=True, inline=True,
        ),
    ], exposed=True)
    net = NetOperations.build([
        QuantitativePlace("Till", "whole", 20),
        Place("Tables", Net, [table], nested=True, stepping="passive", port=True),
        Place("Orders", str, ["stout"]),
        Place("Served", str),
        Transition(
            "Serve", carry, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("served", "Served")], inline=True,
        ),
    ], exposed=True)

    async def run() -> None:
        await NetOperations.fire(table, "Wait")
        assert NetOperations.in_flight_summary(net).reserved == 1
        assert await NetOperations.fire(net, "Serve")
        assert len(await NetOperations.cancel_in_flight(net)) == 1
        assert NetOperations.in_flight_summary(net).reserved == 0

    asyncio.run(run())
    assert list(net.place_named("Served").tokens) == ["stout"]
    assert list(table.place_named("In").tokens) == ["ale"]
    assert NestedNets.level(net, "Till").amount == 20
