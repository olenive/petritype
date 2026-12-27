"""The topology of a net with quantitative places (PROTOCOL.md §5.1): each such place by its
``quantity``, its limits and its tolerances; each arc there by its ``amount`` or the limits it
declares; a transition with no transition function, ``"runs": "none"``; and a binding function that
gives an amount. A reader takes each form back as it was sent, and refuses what is none."""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from petritype import (
    AmountArc, Arcs, BindingFunctions, InputArc, Net, NetOperations, Parameter, Place, PlaceStyle,
    QuantitativePlace, Results, SubnetPlace, Transition,
)
from petritype.core.events import Port
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies


def build(*nodes: Any, **declared: Any) -> Net:
    return NetOperations.build(list(nodes), **declared)


def move(name: str, *arcs: Any, function: Any = None, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)], **declared,
    )


def sent(net: Net) -> dict:
    """The topology of ``net`` as its line is read: the text JSON writes, decoded."""
    return json.loads(json.dumps(Topologies.of(net).wire(), allow_nan=False))


def place(net: Net, name: str) -> dict:
    [found] = [each for each in sent(net)["places"] if each["name"] == name]
    return found


def arc(net: Net, name: str) -> dict:
    """What the arc ``name`` carries beside its name, its place, its transition and its direction."""
    [found] = [each for each in sent(net)["arcs"] if each["name"] == name]
    return {key: value for key, value in found.items() if key not in ("name", "place", "transition", "direction")}


def transition(net: Net, name: str) -> dict:
    [found] = [each for each in sent(net)["transitions"] if each["name"] == name]
    return found


def written(value: Any) -> str:
    """``value`` as its text, by which 1 and 1.0 differ."""
    return json.dumps(value)


# --- a place ---


@pytest.mark.parametrize("declared, told", [
    (QuantitativePlace("Water", "real", 1.5),
     {"quantity": "real", "absolute_tolerance": 0.0, "relative_tolerance": 1e-9}),
    (QuantitativePlace("Water", "whole", 3), {"quantity": "whole"}),
    (QuantitativePlace("Water", "real", capacity=2, minimum=0.5, absolute_tolerance=0.01),
     {"quantity": "real", "capacity": 2.0, "minimum": 0.5, "absolute_tolerance": 0.01, "relative_tolerance": 1e-9}),
    (QuantitativePlace("Water", "real", relative_tolerance=1e-6),
     {"quantity": "real", "absolute_tolerance": 0.0, "relative_tolerance": 1e-6}),
    (QuantitativePlace("Water", "whole", 0, capacity=0, minimum=-30, port=True, group="Tanks"),
     {"quantity": "whole", "port": True, "capacity": 0, "minimum": -30, "group": "Tanks"}),
])
def test_a_quantitative_place_tells_its_kind_and_what_it_declares(declared, told):
    assert written(place(build(declared), "Water")) == written({"name": "Water", **told})


def test_a_port_that_holds_an_amount_is_listed_in_its_subnet_place():
    cellar = build(QuantitativePlace("Keg", "real", 1.0, capacity=2, port=True), template="Cellar")
    net = build(
        SubnetPlace("Cellar", cellar), QuantitativePlace("Glass", "real"),
        move("Pour", Arcs.take("beer", Port("Cellar", "Keg"), amount=1), Arcs.output("glass", "Glass", amount=1)),
    )
    assert written(place(net, "Cellar")["ports"]) == written([{
        "name": "Keg", "quantity": "real", "capacity": 2.0, "absolute_tolerance": 0.0, "relative_tolerance": 1e-9,
    }])
    assert written(arc(net, "beer")) == written({"port": "Keg", "does": "take", "amount": 1.0})


def test_a_style_fills_no_quantitative_place():
    with pytest.raises(ValueError, match="'Water', a quantitative place, which holds no tokens to fill it"):
        Topologies.declare(Topologies.of(build(QuantitativePlace("Water", "real"))), [], {"Water": PlaceStyle(fill="token")})


# --- an arc ---


def mill() -> Net:
    """Every kind of arc of an amount, at places of reals and of whole numbers."""
    def grind(order: str, till: AmountArc[int]) -> Results:
        return Results(flour=0.5)

    return build(
        Place("Orders", str), QuantitativePlace("Water", "real", 8.0, capacity=10.0), QuantitativePlace("Flour", "real", capacity=4.0),
        QuantitativePlace("Till", "whole", 20), QuantitativePlace("Bran", "real"),
        move(
            "Grind", Arcs.take("order", "Orders"), Arcs.take("water", "Water", amount=1), Arcs.read("gauge", "Water", amount=0.5),
            Arcs.inhibit("full", "Flour", amount=3), Arcs.read("till", "Till", amount="all", at_least=-2),
            Arcs.take("fee", "Till", amount=2), Arcs.inhibit("rich", "Till"), Arcs.read("bran", "Bran", amount="all"),
            Arcs.output("flour", "Flour", at_most=Parameter("load")), Arcs.output("chaff", "Bran", at_least=0, at_most="any"),
            function=grind, inline=True,
        ),
        move(
            "Rinse", Arcs.take("in", "Water", amount="extent", at_least=Parameter("few"), at_most=2),
            Arcs.output("out", "Bran", amount="extent"), binding_function=BindingFunctions.as_much_as_fits("extent"),
        ),
        params={"load": 2.0, "few": 0.5},
    )


@pytest.mark.parametrize("name, told", [
    ("water", {"does": "take", "amount": 1.0}),
    ("fee", {"does": "take", "amount": 2}),
    ("gauge", {"does": "read", "amount": 0.5}),
    ("till", {"does": "read", "amount": "all", "at_least": -2}),
    ("bran", {"does": "read", "amount": "all"}),
    ("full", {"does": "inhibit", "amount": 3.0}),
    ("rich", {"does": "inhibit", "amount": 1}),
    ("in", {"does": "take", "amount": "extent", "at_least": {"parameter": "few"}, "at_most": 2.0}),
    ("out", {"amount": "extent"}),
    ("flour", {"at_least": 0.0, "at_most": {"parameter": "load"}}),
    ("chaff", {"at_least": 0.0, "at_most": "any"}),
])
def test_an_arc_of_an_amount_tells_what_it_declares(name, told):
    assert written(arc(mill(), name)) == written(told)


@pytest.mark.parametrize("limits, told", [
    ({}, {}),
    ({"at_most": 1.0}, {"at_most": 1.0}),
    ({"at_least": 0.5}, {"at_least": 0.5}),
    ({"at_least": 0.5, "at_most": 1.0}, {"at_least": 0.5, "at_most": 1.0}),
    ({"at_least": Parameter("few")}, {"at_least": {"parameter": "few"}}),
    ({"at_most": Parameter("few")}, {"at_most": {"parameter": "few"}}),
])
def test_an_arc_of_a_named_amount_tells_no_limit_that_it_does_not_declare(limits, told):
    net = build(
        QuantitativePlace("Acid", "real", 4.0), QuantitativePlace("Salt", "real"),
        move("React", Arcs.take("acid", "Acid", amount="extent", **limits), Arcs.output("salt", "Salt", amount="extent", **limits),
             binding_function=BindingFunctions.as_much_as_fits("extent")),
        params={"few": 0.5},
    )
    assert written(arc(net, "acid")) == written({"does": "take", "amount": "extent", **told})
    assert written(arc(net, "salt")) == written({"amount": "extent", **told})


def test_a_survey_that_declares_the_least_0_tells_it():
    """A place may stand below 0, where such a survey holds its transition back and one with no least does not."""
    net = build(
        QuantitativePlace("Till", "whole", 20, minimum=-30), Place("Notes", int),
        move("Count", Arcs.read("till", "Till", amount="all", at_least=0), Arcs.output("note", "Notes"),
             function=lambda till: 1, inline=True),
    )
    assert written(arc(net, "till")) == written({"does": "read", "amount": "all", "at_least": 0})


# --- a transition ---


def test_a_transition_with_no_transition_function_says_that_none_runs():
    told = transition(mill(), "Rinse")
    assert told["runs"] == "none"
    assert "detail" not in told and "real_time_limit" not in told, "there is no function to describe, nor to time"
    assert (told["tries"], told["switched_off_when_failed"], told["per_thread"]) == (1, False, 1)
    assert transition(mill(), "Grind")["runs"] == "inline"


def test_a_binding_function_that_gives_an_amount_names_the_amount():
    assert transition(mill(), "Rinse")["binding_function"] == {"function": "as_much_as_fits", "amount": "extent"}


def test_a_designer_s_binding_function_of_amounts_is_its_name_alone():
    def share(water: AmountArc[float]) -> dict[str, float]:
        return {"extent": 1.0}

    net = build(
        QuantitativePlace("Water", "real", 1.0),
        move("Drain", Arcs.take("water", "Water", amount="extent"), binding_function=BindingFunctions.function(share)),
    )
    assert transition(net, "Drain")["binding_function"] == {"function": "share"}


def test_a_batch_transition_tells_the_amounts_of_one_time():
    net = build(
        QuantitativePlace("Syrup", "whole", 20), QuantitativePlace("Crates", "whole", 4, capacity=9),
        move("Bottle", Arcs.take("syrup", "Syrup", amount=3), Arcs.output("crate", "Crates", amount=2), batch=True, batch_at_most=5),
    )
    assert arc(net, "syrup") == {"does": "take", "amount": 3} and arc(net, "crate") == {"amount": 2}
    told = transition(net, "Bottle")
    assert (told["batch_at_least"], told["batch_at_most"]) == (1, 5)


# --- a reader ---


def test_a_reader_takes_the_topology_back_as_it_was_sent():
    for net in (mill(), build(QuantitativePlace("Water", "real", capacity=2, minimum=-1, absolute_tolerance=0.5))):
        assert written(wire.Topology.model_validate(sent(net)).wire()) == written(sent(net))


def respelt(value: Any) -> Any:
    """``value`` with every real that is a whole number spelt without a fraction, as JavaScript writes it."""
    if isinstance(value, dict):
        return {name: respelt(each) for name, each in value.items()}
    if isinstance(value, list):
        return [respelt(each) for each in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def test_a_reader_takes_a_real_however_it_is_spelt():
    read = wire.Topology.model_validate(respelt(sent(mill())))
    assert written(read.wire()["places"]) == written(sent(mill())["places"])
    assert written(read.wire()["arcs"]) == written(sent(mill())["arcs"])


@pytest.mark.parametrize("text", ["123456789012345680000", "9007199254740993", "1.2345678901234568e+20", "1e-7", "-0"])
def test_a_real_is_read_as_the_number_nearest_to_its_text(text):
    """JavaScript writes the real 1.2345678901234568e+20 so, in digits that no real holds exactly."""
    read = wire.TopologyQuantitativePlace.model_validate({
        "name": "Sea", "quantity": "real", "minimum": json.loads(text), "absolute_tolerance": 0, "relative_tolerance": 1e-9,
    })
    assert isinstance(read.minimum, float) and read.minimum == float(text)


def changed(where: str, name: str, **fields: Any) -> dict:
    """The topology of ``mill`` with ``fields`` of one of its parts changed, a ``None`` taken away."""
    told = sent(mill())
    [part] = [each for each in told[where] if each["name"] == name]
    for field, value in fields.items():
        part.pop(field, None)
        if value is not None:
            part[field] = value
    return told


@pytest.mark.parametrize("where, name, fields, why", [
    ("places", "Water", {"quantity": "litres"}, "'whole' or 'real'"),
    ("places", "Water", {"minimum": 11.0}, "the minimum 11.0 is above the capacity 10.0"),
    ("places", "Till", {"capacity": 2.5}, "the capacity is 2.5, a float, not a whole number"),
    ("places", "Till", {"absolute_tolerance": 0.5}, "only a real place may declare one"),
    ("places", "Water", {"relative_tolerance": None}, "a real place carries its relative_tolerance"),
    ("places", "Water", {"absolute_tolerance": None, "relative_tolerance": None, "tolerance": 0.5},
     "a real place carries its absolute_tolerance and its relative_tolerance"),
    ("places", "Water", {"relative_tolerance": 1e-10}, "the relative tolerance is 1e-10: it is no less than 1e-09"),
    ("places", "Water", {"type_name": "int"}, "a quantitative place carries no type_name"),
    ("places", "Water", {"serializable": True}, "a quantitative place carries no serializable"),
    ("arcs", "water", {"list_of": 1}, "input arc 'water' carries an amount and list_of"),
    ("arcs", "water", {"count": 1}, "input arc 'water' carries an amount and count"),
    ("arcs", "water", {"chosen_by": "binding_function"}, "input arc 'water' carries an amount and chosen_by"),
    ("arcs", "out", {"count": 1}, "output arc 'out' carries an amount and count"),
    ("arcs", "water", {"amount": None}, "input arc 'water' is on quantitative place 'Water' and carries no amount"),
    ("arcs", "flour", {"at_least": None, "at_most": None, "count": 1}, "output arc 'flour' is on quantitative place 'Flour' and carries count"),
    ("arcs", "order", {"amount": 1}, "input arc 'order' carries an amount, and place 'Orders' holds tokens"),
    ("arcs", "fee", {"amount": 0.5}, "input arc 'fee': the amount is 0.5, a float, not a whole number"),
    ("arcs", "water", {"amount": 0}, "input arc 'water' has amount 0"),
    ("arcs", "water", {"amount": "all"}, "input arc 'water' takes and has amount \"all\""),
    ("arcs", "full", {"amount": "all"}, "input arc 'full' inhibits and has amount \"all\""),
    ("arcs", "gauge", {"amount": "extent"}, "input arc 'gauge' reads and has amount \"extent\""),
    ("arcs", "out", {"amount": "all"}, "output arc 'out' has amount \"all\""),
    ("arcs", "water", {"at_most": 2.0}, "input arc 'water' has a fixed amount and at_most"),
    ("arcs", "bran", {"at_most": 2.0}, "input arc 'bran' surveys and has at_most"),
    ("arcs", "in", {"at_least": 3.0}, "input arc 'in' has at_least 3.0 above at_most 2.0"),
    ("arcs", "in", {"at_least": -1.0}, "input arc 'in' has at_least -1.0; a least is 0 or more"),
    ("arcs", "in", {"at_most": 0.0}, "input arc 'in' has at_most 0.0; a most is above 0"),
    ("arcs", "flour", {"at_least": 1.5, "at_most": 1.25}, "output arc 'flour' has at_least 1.5 above at_most 1.25"),
    ("arcs", "flour", {"at_most": 0.0}, "output arc 'flour' has at_most 0.0; a most is above 0"),
    ("arcs", "flour", {"at_least": -1.0}, "output arc 'flour' has at_least -1.0; a least is 0 or more"),
    ("arcs", "in", {"at_most": "any"}, "input arc 'in' has at_most \"any\""),
    ("arcs", "flour", {"at_most": None}, "output arc 'flour' carries a range without both at_least and at_most"),
    ("transitions", "Rinse", {"real_time_limit": 300.0}, "no transition function"),
    ("transitions", "Rinse", {"tries": 3}, "no transition function"),
    ("transitions", "Grind", {"real_time_limit": None}, "real_time_limit"),
    ("transitions", "Rinse", {"binding_function": {"function": "as_much_as_fits", "amount": "extent", "arc": "in"}}, "amount"),
    ("transitions", "Rinse", {"binding_function": {"function": "as_much_as_fits", "amount": 1}}, "does not fit it"),
    ("transitions", "Rinse", {"binding_function": {"function": "as_much_as_fits", "amount": "extent", "most": 1}}, "has no most"),
])
def test_a_reader_refuses_what_no_net_declares(where, name, fields, why):
    with pytest.raises(ValidationError) as refused:
        wire.Topology.model_validate(changed(where, name, **fields))
    assert why in str(refused.value)


def test_a_reader_judges_an_arc_on_a_port_by_the_port():
    cellar = build(QuantitativePlace("Keg", "whole", 1, port=True), template="Cellar")
    told = sent(build(SubnetPlace("Cellar", cellar), move("Pour", Arcs.take("beer", Port("Cellar", "Keg"), amount=1))))
    told["arcs"][0]["amount"] = 1.5
    with pytest.raises(ValidationError, match="input arc 'beer': the amount is 1.5, a float, not a whole number"):
        wire.Topology.model_validate(told)


def test_an_arc_that_takes_all_tokens_counts_them_in_whole_numbers():
    arc = {"name": "x", "place": "In", "transition": "T", "direction": "in", "does": "take", "list_of": "all"}
    for limits in ({"at_least": 0.5}, {"at_least": 0, "at_most": 1.5}):
        with pytest.raises(ValidationError, match="input arc 'x' has a limit that is no whole number; tokens are counted"):
            wire.Arc.model_validate({**arc, **limits})


def test_a_capacity_of_nothing_is_still_refused_at_a_place_of_tokens():
    told = sent(mill())
    told["places"][0]["capacity"] = 0
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        wire.Topology.model_validate(told)
