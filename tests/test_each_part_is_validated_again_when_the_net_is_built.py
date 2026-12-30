"""A place, an arc, a reach, a timing, a transition and a control are validated as they are
created, and again as the net is built, by the same rules (``rules/nets-and-tokens.md`` 16,
``rules/in-python.md`` 31). A part made around the first check, or changed behind it, is refused
by the build in the words its own creation refuses it with, among the net's other faults, all
told in the order of ``rules/nets-and-tokens.md`` 2. It is checked against the other parts too, in
everything that does not rest on a value found faulty. A control stands outside its net, and is
validated again as it is read beside it."""

import datetime
from typing import Any, Callable, Iterator

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, ControlSpec, Filters, Guards, NestedNets, Net, NetOperations, Parameter, Place, QuantitativePlace, SubnetPlace, Timing, Timings, Transition,
)
from petritype.core.net_components import _NetFaults, _Parts
from petritype.runner.translate import Controls
from tests.protocol_nets.depot import depot
from tests.protocol_nets.harbour import harbour
from tests.protocol_nets.kiln import kiln


def bake(tray: int) -> int:
    return tray


def bake_four(tray: list[int]) -> int:
    return len(tray)


def around[T: BaseModel](part: T, **changes: Any) -> T:
    """A part like ``part`` but for ``changes``, which no check has seen."""
    return type(part).model_construct(**{name: part.__dict__[name] for name in type(part).model_fields} | changes)


def behind[T: BaseModel](part: T, **changes: Any) -> T:
    """``part`` itself, changed behind its check."""
    part.__dict__.update(changes)
    return part


def reasons(made: Callable[[], Any]) -> list[str]:
    """Each fault ``made`` is refused for, in words."""
    with pytest.raises((TypeError, ValueError, NotImplementedError)) as refused:
        made()
    error = refused.value
    given = error.errors()[0].get("ctx", {}).get("error") if hasattr(error, "errors") else None
    return [each.rstrip(".") for each in str(given or error).split("; also, ")]


def oven(**changes: Any) -> Place:
    return around(Place("Oven", int), **changes)


def baking(**changes: Any) -> Transition:
    return around(Transition(
        "Bake", bake, inputs=[Arcs.take("tray", "Oven")], outputs=[Arcs.output("baked", "Rack")],
    ), **changes)


def bakery(*nodes: Any, **settings: Any) -> Net:
    """``nodes`` in a net that has a fault of its own: ``Sell`` puts into a place that is not there."""
    return NetOperations.build([
        *nodes, Transition("Sell", bake, inputs=[Arcs.take("tray", "Rack")], outputs=[Arcs.output("sold", "Till")]),
    ], **settings)


def refused(*nodes: Any, **settings: Any) -> list[str]:
    """What a bakery of ``nodes`` is refused for, but for its own fault, which is told last."""
    *told, last = reasons(lambda: bakery(*nodes, **settings))
    assert last == "Output arc references unknown place: Till"
    return told


def rack() -> Place:
    return Place("Rack", int)


# --- a place ------------------------------------------------------------------------------------------


def test_a_capacity_of_0_is_refused_as_the_place_is_created_and_as_the_net_is_built():
    [created] = reasons(lambda: Place("Oven", int, capacity=0))
    assert created.startswith("place 'Oven' has capacity 0; a capacity is the most tokens a place may hold, 1 or more")
    assert refused(oven(capacity=0), rack(), baking()) == [created]
    with pytest.raises(ValueError, match="place 'Oven' has capacity 0"):
        NetOperations.build([oven(capacity=0)])


@pytest.mark.parametrize("changes", [
    {"capacity": 0, "minimum": -1}, {"capacity": 1, "minimum": 2}, {"name": ""}, {"type": None}, {"autonomous": False},
    {"capacity": 1, "tokens": [1, 2]}, {"tokens": [1, "two", 3]}, {"group": ""},
])
def test_a_place_made_around_its_check_is_refused_with_its_own_faults(changes: dict[str, Any]):
    created = reasons(lambda: Place(**{"name": "Oven", "type": int, **changes}))
    assert refused(oven(**changes), rack()) == created


def test_a_field_of_the_wrong_kind_is_told_naming_its_part():
    [told] = refused(oven(capacity="many"), rack(), baking())
    assert told == "place 'Oven': capacity: Input should be a valid integer"


def test_a_token_changed_behind_the_place_is_refused():
    place = Place("Oven", int, [1])
    place._tokens.append("two")
    [told] = refused(place, rack(), baking())
    assert told == "Expected token to be of type <class 'int'> in Oven, got <class 'str'>.\nToken: two"


def test_a_quantitative_place_and_a_subnet_place():
    created = reasons(lambda: QuantitativePlace("Gas", "real", 1.0, capacity=2.0, minimum=3.0))
    assert refused(rack(), behind(QuantitativePlace("Gas", "real", 1.0, capacity=2.0), minimum=3.0)) == created
    level = NetOperations.build([Place("Lobby", int, port=True)])
    created = reasons(lambda: SubnetPlace("", level))
    assert refused(rack(), behind(SubnetPlace("Level", level), name="")) == created


# --- an arc, a reach, a timing, a transition ----------------------------------------------------------


def test_an_input_arc():
    arc = Arcs.take("tray", "Oven", list_of=2)
    [created] = reasons(lambda: Arcs.take("tray", "Oven", list_of=0))
    assert refused(Place("Oven", int), rack(), baking(inputs=(around(arc, list_of=0),))) == [f"transition 'Bake': {created}"]


def test_an_output_arc():
    arc = Arcs.output("baked", "Rack")
    [created] = reasons(lambda: Arcs.output("baked", "Rack", count=0))
    assert refused(Place("Oven", int), rack(), baking(outputs=(around(arc, count=0),))) == [f"transition 'Bake': {created}"]


def test_a_reach():
    entry = Arcs.reach("Shelf", removes=1)
    [created] = reasons(lambda: Arcs.reach("Shelf", removes=0))
    arc = around(Arcs.take("tray", "Oven"), reaches=(around(entry, removes=0),))
    assert refused(Place("Oven", int), rack(), baking(inputs=(arc,))) == [
        f"transition 'Bake': input arc 'tray' on 'Oven': {created}"
    ]


@pytest.mark.parametrize("setting, said", [
    ("timing", "the timing"), ("net_time_deadline", "the net-time deadline"), ("wait_between_tries", "the wait_between_tries"),
])
def test_a_timing(setting: str, said: str):
    back = datetime.timedelta(seconds=-1)
    [created] = reasons(lambda: Timing(function="after", length=back))
    timing = behind(Timings.after(datetime.timedelta(seconds=1)), length=back)
    assert refused(Place("Oven", int), rack(), baking(**{setting: timing})) == [f"{said} of transition 'Bake': {created}"]


def test_the_net_s_own_wait_between_tries():
    back = datetime.timedelta(seconds=-1)
    [created] = reasons(lambda: Timing(function="after", length=back))
    wait = behind(Timings.after(datetime.timedelta(seconds=1)), length=back)
    assert refused(rack(), tries=2, wait_between_tries=wait) == [f"the wait_between_tries of the net: {created}"]


@pytest.mark.parametrize("changes", [
    {"auto_concurrency": 0}, {"tries": 0, "auto_concurrency": 0}, {"name": ""}, {"real_time_limit": -1.0}, {"priority": "high"},
    {"batch": True, "batch_at_least": 3, "batch_at_most": 2, "inputs": (Arcs.take("tray", "Oven", list_of=1),)},
    {"outputs": (Arcs.output("baked", "Rack", at_most=Arcs.as_many_as("cup")),)}, {"kwargs": {"heat": bake}},
])
def test_a_transition_made_around_its_check_is_refused_with_its_own_faults(changes: dict[str, Any]):
    sound = {"name": "Bake", "function": bake, "inputs": [Arcs.take("tray", "Oven")], "outputs": [Arcs.output("baked", "Rack")]}
    created = reasons(lambda: Transition(**{**sound, **changes}))
    assert refused(Place("Oven", int), rack(), baking(**changes)) == created


def test_faults_of_every_part_and_of_the_net_come_in_one_list_in_the_order_declared():
    """The net's setting; ``Oven``; a place whose name two have; ``Bake``'s setting, its input arc,
    the reach of its next, its output arc; and ``Sell``'s, which is sound itself."""
    second = datetime.timedelta(seconds=1)
    net = [
        oven(capacity=0, minimum=-1), Place("Bin", int), Place("Bin", int), rack(),
        baking(
            timing=behind(Timings.after(second), length=-second),
            inputs=(
                around(Arcs.take("tray", "Oven", list_of=2), list_of=0),
                around(Arcs.take("cup", "Bin"), reaches=(around(Arcs.reach("Shelf", removes=1), removes=0),)),
            ),
            outputs=(around(Arcs.output("baked", "Rack"), count=0),), tries=0,
        ),
    ]
    told = refused(*net, params={"": 1})
    marks = [
        "a parameter of the net is named by the empty string", "place 'Oven' has capacity 0", "place 'Oven' has minimum -1",
        "Place names must be unique", "the timing of transition 'Bake'", "the tries of transition 'Bake'",
        "transition 'Bake': input arc 'tray' on 'Oven' has list_of=0",
        "transition 'Bake': input arc 'cup' on 'Bin': the reach of 'Shelf' has removes=0",
        "transition 'Bake': output arc 'baked' to 'Rack' has count 0",
    ]
    assert [mark for mark, each in zip(marks, told, strict=True) if mark not in each] == []


def test_a_part_s_own_faults_go_before_and_after_those_of_a_part_it_holds():
    """The transition's name, its timing, and its tries, each of its own."""
    timing = behind(Timings.after(datetime.timedelta(seconds=1)), length=datetime.timedelta(seconds=-1))
    named, timed, tried = refused(Place("Oven", int), rack(), baking(name="", timing=timing, tries=0))
    assert "named by the empty string" in named and "the length of timing 'after'" in timed and "the tries of" in tried


def test_a_place_refused_for_itself_is_told_after_the_faults_of_the_places_before_it():
    twice, own = refused(Place("Bin", int), Place("Bin", int), oven(capacity=0), rack())
    assert twice == "Place names must be unique" and own.startswith("place 'Oven' has capacity 0")


# --- a part with a fault of its own beside the other parts --------------------------------------------


CAPACITY = "place 'Oven' has capacity 0"
CONCURRENCY = "the auto_concurrency of transition 'Bake' is 0"
NO_OVEN = "Input arc references unknown place: Oven"
TWO_PLACES = "Place names must be unique"


def begins(told: list[str], *marks: str) -> bool:
    """Whether ``told`` are as many as ``marks`` and each begins with its own."""
    return len(told) == len(marks) and all(each.startswith(mark) for each, mark in zip(told, marks))


def test_a_place_with_a_capacity_of_0_and_a_name_another_has_is_told_for_both():
    assert begins(refused(Place("Oven", int), oven(capacity=0), rack()), TWO_PLACES, CAPACITY)
    assert begins(refused(oven(capacity=0), Place("Oven", int), rack()), CAPACITY, TWO_PLACES)
    assert begins(refused(oven(type=None), Place("Oven", int), rack()), "Unclear at the time of writing", TWO_PLACES)


def test_a_quantitative_place_and_a_subnet_place_are_checked_beside_the_rest_too():
    gas = behind(QuantitativePlace("Oven", "real", 1.0, capacity=2.0), minimum=3.0)
    assert begins(refused(Place("Oven", int), gas, rack()), "2 places of the net are named 'Oven', one of them a quantitative", "")
    level = NetOperations.build([Place("Lobby", int, port=True)])
    unsound = around(SubnetPlace("Oven", level), autonomous="sometimes")
    assert begins(refused(SubnetPlace("Level", level), unsound, rack()), "subnet places 'Level' and 'Oven' are given the same net", "")


def test_a_transition_with_a_fault_of_its_own_is_told_for_its_arcs_too():
    assert begins(refused(rack(), baking(auto_concurrency=0)), CONCURRENCY, NO_OVEN)
    takes = (Arcs.take("tray", "Oven", list_of=4),)
    told = refused(Place("Oven", int, capacity=3), rack(), baking(auto_concurrency=0, function=bake_four, inputs=takes))
    assert begins(told, CONCURRENCY, "") and "tray" in told[1] and "3" in told[1]


def test_two_transitions_with_no_name_are_not_told_that_they_share_it():
    [own] = refused(Place("Oven", int), rack(), baking(name=""), baking(name=""))
    assert own.startswith("a transition is named by the empty string")


def test_a_net_a_token_of_a_faulty_place_carries_is_in_one_place_too():
    tray = NetOperations.build([Place("Buns", int)])
    shelf, cart = Place("Shelf", Net, nested=True), Place("Cart", Net, nested=True)
    shelf._tokens.append(tray)
    cart._tokens.append(tray)
    assert begins(refused(shelf, behind(cart, capacity=0), rack()), "", "place 'Cart' has capacity 0")


def test_an_arc_s_number_is_told_before_its_filter():
    arc = around(Arcs.take("tray", "Oven", list_of="all", at_most=2, filter=Filters.present("size")), at_most=-1)
    told = refused(Place("Oven", int), rack(), baking(function=bake_four, inputs=(arc,)))
    assert len(told) == 2 and "at_most" in told[0] and "names key 'size'" in told[1]


def test_a_transition_with_a_fault_of_its_own_and_a_name_another_has_is_told_for_both():
    told = refused(Place("Oven", int), rack(), baking(), baking(auto_concurrency=0))
    assert begins(told, "Transition names must be unique", CONCURRENCY)


def test_an_arc_with_a_fault_of_its_own_is_told_for_its_place_and_its_name_too():
    """And in the order of the arc: its name, its place, its number."""
    arc = around(Arcs.take("cup", "Oven", list_of=2), list_of=0)
    own = "transition 'Bake': input arc 'cup' on 'Oven' has list_of=0"
    assert begins(refused(rack(), baking(inputs=(arc,)), params={"cup": 1}), "input arc 'cup' of transition 'Bake' is named as", NO_OVEN, own)
    out = around(Arcs.output("baked", "Shelf"), count=0)
    assert begins(refused(Place("Oven", int), rack(), baking(outputs=(out,))), "Output arc references unknown place: Shelf",
                  "transition 'Bake': output arc 'baked' to 'Shelf' has count 0")


def test_an_arc_on_a_place_with_a_fault_of_its_own_is_checked_against_the_rest_of_the_place():
    shelf = around(Place("Shelf", str), capacity=0)
    told = refused(Place("Oven", int), shelf, rack(), baking(outputs=(Arcs.output("baked", "Shelf"),)))
    assert begins(told, "place 'Shelf' has capacity 0", "") and "Shelf" in told[1] and "int" in told[1]
    filtered = (Arcs.take("tray", "Oven", filter=Filters.present("size")),)
    told = refused(oven(capacity=0), rack(), baking(inputs=filtered))
    assert begins(told, CAPACITY, "") and "names key 'size'" in told[1]


@pytest.mark.parametrize("place, transition", [
    ({"capacity": 0}, {}), ({"capacity": 0}, {"inputs": (Arcs.take("tray", "Oven", list_of=4),), "function": bake_four}),
    ({"type": None}, {}), ({"type": None}, {"guard": Guards.function(lambda tray: True, name="any")}),
    ({"keys": {"size": 3}}, {"inputs": (Arcs.take("tray", "Oven", filter=Filters.present("size")),)}),
    ({"keys": {"size": 3}}, {
        "guard": Guards.same_key(("tray", "size"), ("cup", "size")), "function": lambda tray, cup: 1,
        "inputs": (Arcs.take("tray", "Oven"), Arcs.take("cup", "Oven")),
    }),
    ({"name": ""}, {}), ({"minimum": -1, "capacity": 0}, {}),
])
def test_what_rests_on_the_value_of_a_place_found_faulty_is_not_told(place, transition):
    """Nor that the place is not there: it is, and mending it mends the arc."""
    own = reasons(lambda: Place(**{"name": "Oven", "type": int, **place}))
    told = refused(oven(**place), rack(), baking(**transition))
    assert told == ([*own, NO_OVEN] if place.get("name") == "" else own)  # no place is named so there


@pytest.mark.parametrize("changes", [
    {"function": None}, {"function": None, "guard": Guards.function(lambda other: True, name="other")}, {"kwargs": {"heat": bake}},
    {"tries": 0, "wait_between_tries": Timings.after(datetime.timedelta(seconds=1))}, {"batch": "yes"},
    {"inputs": (around(Arcs.take("tray", "Oven"), does="gives"),)}, {"outputs": (around(Arcs.output("baked", "Rack"), count=0),)},
    {"inputs": (around(Arcs.take("tray", "Oven"), name=""),)}, {"guard": "always"}, {"binding_function": bake},
])
def test_what_rests_on_the_value_of_a_transition_found_faulty_is_not_told(changes: dict[str, Any]):
    """The transition is refused by the net for no more than its own creation tells."""
    sound = {"name": "Bake", "function": bake, "inputs": [Arcs.take("tray", "Oven")], "outputs": [Arcs.output("baked", "Rack")]}
    arcs = [each for name in ("inputs", "outputs") for each in changes.get(name, ())]
    told = refused(Place("Oven", int), rack(), baking(**changes))
    if arcs:
        assert len(told) == 1 and told[0].startswith("transition 'Bake': ")
    else:
        assert told == reasons(lambda: Transition(**{**sound, **changes}))


def with_a_wrong_value(part: BaseModel) -> Iterator[BaseModel]:
    """``part`` with one field of it, but its name, wrong, for each field and several values."""
    for field in type(part).model_fields:
        for value in (None, -1, "", object()):
            if field not in ("name", "amount"):  # an arc of an amount is another arc, whatever the amount
                try:
                    yield around(part, **{field: value})
                except (TypeError, ValueError):  # not made even around its check
                    continue


@pytest.mark.parametrize("build", [depot, kiln, harbour], ids=lambda build: build.__name__)
def test_a_wrong_value_in_a_sound_net_is_told_for_itself_alone(build: Callable[[], Net]):
    """A shared conformance net, each field of each place, transition and arc wrong in turn: nothing that follows
    from it is told of another part."""
    net = build()
    transitions = [
        *((index, wrong) for index, each in enumerate(net.transitions) for wrong in with_a_wrong_value(each)),
        *(
            (index, around(each, **{way: (*arcs[:at], wrong, *arcs[at + 1:])}))
            for index, each in enumerate(net.transitions) for way in ("inputs", "outputs") for arcs in (getattr(each, way),)
            for at, arc in enumerate(arcs) for wrong in with_a_wrong_value(arc)
        ),
    ]
    places = [(index, wrong) for index, each in enumerate(net.places) for wrong in with_a_wrong_value(each)]
    asked, others = 0, {str(fault.error) for fault in _NetFaults.of(dict(net.__dict__))}  # its places are a net's already
    for name, given in (("places", places), ("transitions", transitions)):
        for index, wrong in given:
            parts = list(getattr(net, name))
            parts[index] = wrong
            own = {str(fault.error) for fault in _Parts.faults(wrong)}
            if not own:  # a value it may have, which is another net
                continue
            found = _NetFaults.of({**net.__dict__, name: tuple(parts)})
            assert {str(fault.error) for fault in found} <= own | others, (type(wrong), own)
            assert own <= {str(fault.error) for fault in found}
            asked += 1
    assert asked > 100


# --- a control ----------------------------------------------------------------------------------------


def test_a_control_is_validated_again_beside_its_net():
    net = NetOperations.build([Place("Oven", int), rack(), baking()])
    config = {"start": 0, "stop": 10}
    heat = ControlSpec("Oven", "slider", "Heat", lambda _value: None, config)
    heat.config["start"] = 20
    created = reasons(lambda: ControlSpec("Oven", "slider", "Heat", lambda _value: None, {"start": 20, "stop": 10}))
    lost = ControlSpec.fire("Fry", "Fry")
    assert reasons(lambda: Controls.wire({"heat": heat, "fry": lost}, net)) == [
        *created, "control 'fry' names 'Fry', no place or transition of the net",
    ]


def test_a_control_that_is_none_is_told_beside_the_others():
    net = NetOperations.build([rack()])
    ring: Any = "ring"
    assert reasons(lambda: Controls.wire({"ring": ring, "fry": ControlSpec.fire("Fry", "Fry")}, net)) == [
        "control 'ring' is a ControlSpec, not str", "control 'fry' names 'Fry', no place or transition of the net",
    ]


# --- a sound part is taken as it is -------------------------------------------------------------------


def test_a_sound_part_is_the_net_s_own_and_its_key_function_is_asked_once():
    asked: list[int] = []

    def size(tray: int) -> int:
        asked.append(tray)
        return tray

    place, transition = Place("Oven", int, [1, 2], keys={"size": size}), baking()
    net = NetOperations.build([place, rack(), transition], params={"grace": datetime.timedelta(seconds=1)})
    assert net.place("Oven") is place and net.transitions[0] is transition
    assert asked == [1, 2]


def test_a_timing_that_names_a_parameter_is_sound():
    net = NetOperations.build(
        [Place("Oven", int), rack(), baking(timing=Timings.after(Parameter("grace")))], params={"grace": datetime.timedelta(seconds=1)},
    )
    assert net.transitions[0].timing is not None


def test_a_sound_part_made_around_its_check_holds_what_the_check_makes_of_it():
    """Its tokens are a place's own from then on, as those of one created are."""
    place = Place.model_construct(name="Oven", type=int, tokens=[1])
    transition = Transition.model_construct(
        name="Bake", function=bake, inputs=[Arcs.take("tray", "Oven")], outputs=[Arcs.output("baked", "Rack")], batch_at_most=None,
    )
    net = NetOperations.build([place, rack(), transition], exposed=True)
    assert net.place("Oven") is place and type(place.tokens) is type(rack().tokens)
    NestedNets.put(net, "Oven", [2])
    assert place.tokens == [1, 2] and transition.inputs == (Arcs.take("tray", "Oven"),)
