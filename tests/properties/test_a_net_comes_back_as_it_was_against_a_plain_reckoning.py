"""A net whose shape follows its parameters, held to a plain reckoning of what it was built
with and what it was set to since (``rules/from-outside.md`` 6, 10, 15).

``Rack`` has one transition for each of ``pumps`` and a place for spares where ``label`` is
given. A drawn rack is a net of its own, carried by a token of a yard, and the subnet of the
yard, built with values drawn. Then parameters and the stepping rules of the yard's two places
that hold nets are set, and the yard or a rack replaced by a
restore of its save, a duplicate or a pickle, in an order drawn. The reckoning is two dicts a
rack, and the rules of the yard: the shape is worked out from the first, the values are the second, and a save says
``built_with`` where the two differ. A form loaded into a net that lives, or into the subnet of
one, is refused where that net was built with other values than the form says: its
``built_with``, or its ``params`` where it gives none."""

import json
import pickle
from collections.abc import Iterator
from typing import Any, Callable, Optional

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import Arcs, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace, Templates, Transition

pytestmark = pytest.mark.property

VALUES = {
    "pumps": st.integers(0, 3), "label": st.sampled_from([None, "", "a"]), "rate": st.sampled_from([0.5, 1.0, 2.0]),
    "pair": st.sampled_from([(1, 2), (2, 1)]),
}


def nothing(n: int) -> None:
    return None


def made(template: str, **values: Any) -> Net:
    """A net of ``template``'s factory called with ``values``, as a program calls it."""
    factory = Templates.get(template)
    assert factory is not None
    return factory(**values)


def rack(pumps: int = 2, label: Optional[str] = None, rate: float = 1.0, pair: tuple[int, int] = (1, 2)) -> Net:
    return NetOperations.build([
        Place("In", int), *([] if label is None else [Place("Spares", int)]),
        *(Transition(f"Pump {number}", nothing, inputs=[Arcs.take("n", "In")]) for number in range(pumps)),
    ], params={"pumps": pumps, "label": label, "rate": rate, "pair": pair}, template="Rack", exposed=True)


def yard(pumps: int = 2, label: Optional[str] = None, rate: float = 1.0, pair: tuple[int, int] = (1, 2)) -> Net:
    """A yard that builds the rack in its subnet place with the parameters of its own."""
    given: dict[str, Any] = {"pumps": pumps, "label": label, "rate": rate, "pair": pair}
    return NetOperations.build([
        Place("Racks", Net, nested=True, stepping="passive"), SubnetPlace("Rack", made("Rack", **given)),
    ], params=given, template="Yard", exposed=True)


@pytest.fixture(scope="module", autouse=True)
def templates() -> Iterator[None]:
    Templates.register("Rack", rack)
    Templates.register("Yard", yard)
    yield
    Templates.forget("Rack")
    Templates.forget("Yard")


REMAKES: dict[str, Callable[[Net], Net]] = {
    "restore": lambda net: NetJson.restore(json.loads(json.dumps(NetJson.save(net)))),
    "duplicate": NestedNets.duplicate, "pickle": lambda net: pickle.loads(pickle.dumps(net)),
}
WHERE = ("yard", "subnet", "carried")
PARTS = st.fixed_dictionaries(VALUES)
SETTINGS = st.sampled_from(sorted(VALUES)).flatmap(lambda name: st.tuples(st.sampled_from(WHERE), st.just(name), VALUES[name]))
RULES = ("inner_first", "take_turns", "outer_first", "passive")
STEPPING = st.tuples(st.sampled_from(["Racks", "Rack"]), st.sampled_from(RULES))
STEPS = st.lists(st.one_of(SETTINGS, STEPPING, st.sampled_from(sorted(REMAKES))), max_size=8)


def subnet_of(outer: Net) -> Net:
    subnet = outer.subnet("Rack")
    assert subnet is not None
    return subnet


def nets(outer: Net) -> dict[str, Net]:
    return {"yard": outer, "subnet": subnet_of(outer), "carried": outer.place("Racks").tokens[0]}


def ensure_as_reckoned(outer: Net, built: dict[str, dict], present: dict[str, dict], rules: dict[str, str]) -> None:
    assert NetJson.save(outer)["stepping"] == {place.name: place.stepping for place in outer.places} == rules
    for where, net in nets(outer).items():
        saved = NetJson.save(net)
        assert net.built_with == built[where] and net.params == present[where]
        said = {**built[where], "pair": list(built[where]["pair"])}
        assert saved.get("built_with") == (None if built[where] == present[where] else said)
        if where != "yard":
            assert [each.name for each in net.transitions] == [f"Pump {number}" for number in range(built[where]["pumps"])]
            assert [each.name for each in net.places] == ["In"] + ["Spares"] * (built[where]["label"] is not None)


@given(PARTS, PARTS, STEPS)
def test_a_net_with_any_parameters_set_after_its_build_comes_back_with_its_shape_and_its_values(whole, carried, steps):
    outer = made("Yard", **whole)
    NestedNets.put(outer, "Racks", [made("Rack", **carried)])
    built = {"yard": whole, "subnet": whole, "carried": carried}
    present = {where: dict(values) for where, values in built.items()}
    rules = {"Racks": "passive", "Rack": "inner_first"}
    for step in steps:
        if isinstance(step, str):
            outer = REMAKES[step](outer)
        elif len(step) == 2:
            place, rule = step
            next(each for each in outer.places if each.name == place).stepping = rule
            rules[place] = rule
        else:
            where, name, value = step
            NestedNets.set_param(nets(outer)[where], name, value)
            present[where][name] = value
        ensure_as_reckoned(outer, built, present, rules)
    for remake in REMAKES.values():
        remade = remake(outer)
        ensure_as_reckoned(remade, built, present, rules)
        assert NetJson.save(remade) == NetJson.save(outer)


@given(PARTS, PARTS, PARTS, st.booleans(), st.booleans())
def test_a_form_is_taken_only_by_a_net_built_with_what_the_form_says(living, carried, present, kept, in_subnet):
    """``kept``: whether the form keeps the ``built_with`` its save wrote, if any."""
    origin = made("Rack", **carried)
    for name, value in present.items():
        NestedNets.set_param(origin, name, value)
    form = json.loads(json.dumps(NetJson.save(origin)))
    if not kept:
        form.pop("built_with", None)
    said = carried if kept else present
    otherwise = [name for name in VALUES if said[name] != living[name]]
    outer = made("Yard", **living)
    net = subnet_of(outer) if in_subnet else made("Rack", **living)
    before = NetJson.save(net)

    def load() -> None:
        if in_subnet:
            outer.import_marking({"Rack": [form]})
        else:
            NetJson.load_into(net, form)

    if otherwise:
        with pytest.raises(ValueError) as raised:
            load()
        listed = ", ".join(map(repr, otherwise[:3])) + (", and 1 more" if len(otherwise) == 4 else "")
        where = "in subnet place 'Rack': " if in_subnet else ""
        assert str(raised.value) == f"{where}the saved net was built with another value of parameter {listed} than this net"
        assert NetJson.save(net) == before
    elif carried["pumps"] == living["pumps"] and (carried["label"] is None or living["label"] is not None):
        load()
        assert net.params == present and net.built_with == living
    else:  # stripped of ``built_with``, it says what is not so, and names what the net lacks or leaves some out
        with pytest.raises(KeyError):
            load()
