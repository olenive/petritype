"""A net built from a template keeps the value each of its parameters had as it was built, and
its saved form says so, ``built_with``, where that differs from the values it has. Whatever
builds a net from a saved form hands its template what it was built with, then sets the
values it had: a restore, an inject, a duplicate. So a net whose shape follows a parameter
comes back with the shape it had and the values it had.

The case is ``Rack``: ``pumps``, 2 unless said, and one transition a pump."""

import copy
import datetime
import enum
import pickle
from typing import Any, Callable, Iterator, Optional, Union

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, BuiltOtherwiseError, IncompleteSaveError, MalformedSaveError, NestedNets, Net, NetJson, NetOperations,
    ParamNotSerializableError, ParamTypeMismatchError, Place, SubnetPlace, Templates, Transition, petri_net,
)
from petritype.core.net_components import NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry


def nothing(n: int) -> None:
    return None


def rack(pumps: int = 2) -> Net:
    BUILT.append(pumps)
    return NetOperations.build([
        Place("In", int, port=True),
        *(Transition(f"Pump {number + 1}", nothing, inputs=[Arcs.take("n", "In")]) for number in range(pumps)),
    ], params={"pumps": pumps}, template="Rack")


BUILT: list[Any] = []


class Crate(BaseModel):
    """A token that carries a net, a ``Rack``."""

    rack: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"rack": self.rack}


def yard() -> Net:
    """A yard that takes crates, with a rack of its own in the subnet place ``Rack``."""
    return NetOperations.build([
        Place("Crates", Crate, nested=True, autonomous=False, port=True), SubnetPlace("Rack", Templates.build("Rack")),
    ], template="Yard")


@pytest.fixture(autouse=True)
def templates() -> Iterator[Callable[[str, Callable[..., Net]], None]]:
    names: list[str] = []

    def register(name: str, factory: Callable[..., Net]) -> None:
        Templates.register(name, factory)
        names.append(name)

    register("Rack", rack)
    register("Yard", yard)
    BUILT.clear()
    yield register
    for name in names:
        Templates.forget(name)


def switches(count: int) -> dict[str, bool]:
    return {f"Pump {number + 1}": True for number in range(count)}


def form(pumps: int, transitions: int, **parts: Any) -> dict:
    return {
        "template": "Rack", "marking": {"In": []}, "params": {"pumps": pumps}, **parts,
        "switched_on": switches(transitions), "autonomous": {}, "counts": {}, "highest_firing": 0,
    }


GROWN = form(3, 2, built_with={"pumps": 2})


def grown() -> Net:
    """A rack built with two pumps, its parameter then set to three."""
    net = Templates.build("Rack")
    NetParams.set(net, "pumps", 3)
    return net


def inside(net: Net, name: str) -> Net:
    subnet = net.subnet(name)
    assert subnet is not None
    return subnet


def ensure_grown(net: Net) -> None:
    assert len(net.transitions) == 2 and net.params == {"pumps": 3} and net.built_with == {"pumps": 2}
    assert NetJson.save(net) == GROWN


def refused(load: Callable[[], Any], kind: type[Exception], words: str) -> Any:
    with pytest.raises(kind) as raised:
        load()
    assert str(raised.value) == words
    return raised.value


# --- what a net keeps -----------------------------------------------------------------------


def test_a_net_keeps_what_it_was_built_with_whatever_is_set():
    net = Templates.build("Rack")
    assert net.built_with == {"pumps": 2}
    NetParams.set(net, "pumps", 3)
    NetParams.set(net, "pumps", 4)
    assert net.built_with == {"pumps": 2} and net.params == {"pumps": 4} and len(net.transitions) == 2
    read = net.built_with
    assert read is not None
    read["pumps"] = 9
    assert net.built_with == {"pumps": 2}, "what is read is a copy"
    with pytest.raises(AttributeError):
        net.built_with = {"pumps": 9}  # type: ignore[misc]


def test_a_value_that_can_change_is_kept_and_read_as_a_copy(templates):
    templates("Shelf", lambda labels=("a",): NetOperations.build(
        [Place("In", int)], params={"labels": list(labels)}, template="Shelf",
    ))
    net = Templates.build("Shelf")
    net.built_with["labels"].append("b")
    NetParams.set(net, "labels", ["c"])
    assert net.built_with == {"labels": ["a"]}


def test_a_net_built_without_a_template_says_nothing_of_what_it_was_built_with():
    net = NetOperations.build([Place("In", int)], params={"heat": 1})
    assert net.built_with is None
    NetParams.set(net, "heat", 2)
    assert "built_with" not in NetJson.save(net)


def test_a_parameter_the_factory_sets_after_its_build_is_not_what_the_net_was_built_with(templates):
    def set_up(pumps: int = 2) -> Net:
        net = rack(pumps)
        NetParams.set(net, "pumps", 5)
        return net

    templates("Rack", set_up)
    net = Templates.build("Rack")
    assert net.built_with == {"pumps": 2} and net.params == {"pumps": 5}
    restored = NetJson.restore(NetJson.save(net))
    assert len(restored.transitions) == 2 and restored.params == {"pumps": 5}


# --- a save and a restore ---------------------------------------------------------------------


def test_a_save_says_what_the_net_was_built_with_only_where_a_value_differs():
    net = Templates.build("Rack")
    assert NetJson.save(net) == form(2, 2)
    NetParams.set(net, "pumps", 3)
    assert NetJson.save(net) == GROWN
    assert list(NetJson.save(net)) == ["template", "marking", "params", "built_with", "switched_on", "autonomous", "counts", "highest_firing"]
    NetParams.set(net, "pumps", 2)
    assert NetJson.save(net) == form(2, 2), "set back, there is nothing to say"


def test_built_with_gives_every_parameter_where_one_differs(templates):
    templates("Two", lambda a=1, b=2: NetOperations.build([Place("In", int)], params={"a": a, "b": b}, template="Two"))
    net = Templates.build("Two")
    NetParams.set(net, "b", 5)
    assert NetJson.save(net)["built_with"] == {"a": 1, "b": 2}


def test_a_restore_gives_the_shape_and_the_values_and_asks_the_factory_once():
    saved = NetJson.save(grown())
    BUILT.clear()
    ensure_grown(NetJson.restore(saved))
    assert BUILT == [2]


@pytest.mark.parametrize("built", [1, 3, 5])
def test_a_net_built_with_a_value_from_the_start_restores_with_its_shape(built):
    net = rack(built)
    assert NetJson.save(net) == form(built, built)
    restored = NetJson.restore(NetJson.save(net))
    assert len(restored.transitions) == built and restored.built_with == {"pumps": built}
    NetParams.set(restored, "pumps", 2)
    assert NetJson.save(restored) == form(2, built, built_with={"pumps": built})
    assert len(NetJson.restore(NetJson.save(restored)).transitions) == built


@pytest.mark.parametrize("copied", [
    copy.deepcopy, copy.copy, Net.model_copy, NestedNets.duplicate, lambda net: pickle.loads(pickle.dumps(net)),
    lambda net: Net.model_validate_json(net.model_dump_json()),
], ids=["a deep copy", "a copy", "a model copy", "a duplicate", "a pickle", "its JSON"])
def test_every_copy_has_the_shape_the_values_and_what_the_net_was_built_with(copied):
    ensure_grown(copied(grown()))
    NetParams.set(other := copied(grown()), "pumps", 4)
    assert other.built_with == {"pumps": 2}, "and keeps it"


def test_a_net_a_token_carries_and_a_subnet_come_back_as_they_were():
    net = yard()
    net.import_marking({"Crates": [{"rack": GROWN}], "Rack": [form(2, 2)]})
    NestedNets.set_param(inside(net, "Rack"), "pumps", 3)
    saved = NetJson.save(net)
    assert saved["marking"] == {"Crates": [{"rack": GROWN}], "Rack": [GROWN]}
    for other in (NetJson.restore(saved), NestedNets.duplicate(net), pickle.loads(pickle.dumps(net))):
        ensure_grown(other.place("Crates").tokens[0].rack)
        ensure_grown(inside(other, "Rack"))
        assert NetJson.save(other) == saved
    crate = NestedNets.duplicate(net.place("Crates").tokens[0])
    ensure_grown(crate.rack)


def test_a_subnet_built_from_a_parameter_of_the_net_around_comes_back(templates):
    templates("Site", lambda pumps=2: NetOperations.build(
        [SubnetPlace("Rack", rack(pumps))], params={"pumps": pumps}, template="Site",
    ))
    net = Templates.build("Site", {"pumps": 4})
    NetParams.set(net, "pumps", 1)
    NestedNets.set_param(inside(net, "Rack"), "pumps", 7)
    restored = NetJson.restore(NetJson.save(net))
    assert len(inside(restored, "Rack").transitions) == 4 and NetJson.save(restored) == NetJson.save(net)


# --- what the factory is handed -----------------------------------------------------------------


class Colour(str, enum.Enum):
    RED = "red"
    BLUE = "blue"


class Size(BaseModel):
    wide: int


NOON = datetime.datetime(2026, 1, 5, 12, tzinfo=datetime.timezone.utc)
ONE = NOON.replace(hour=13)
LISTED = [1]
VALUES: dict[str, Any] = {
    "length": datetime.timedelta(seconds=90), "instant": NOON, "pair": (3, 4), "colour": Colour.BLUE, "size": Size(wide=2),
    "label": None, "code": "x", "rate": 3.0, "plain": (5,), "loose": {"a": [1]}, "listed": [2, 3],
}


def test_the_factory_is_handed_each_value_as_the_parameter_it_declares(templates):
    handed: list[dict[str, Any]] = []

    def every(
        length: datetime.timedelta = datetime.timedelta(seconds=1), instant: datetime.datetime = ONE,
        pair: tuple[int, int] = (1, 2), colour: Colour = Colour.RED, size: Optional[Size] = None,
        label: Optional[str] = "Ada", code: Union[int, str] = 3, rate: float = 1.5, plain=(1,), loose=None,
        *, listed: list[int] = LISTED,
    ) -> Net:
        given = {name: value for name, value in locals().items() if name in VALUES}
        handed.append(given)
        return NetOperations.build([Place("In", int)], params=given, template="Every")

    templates("Every", every)
    net = every(**VALUES)
    restored = NetJson.restore(NetJson.save(net))
    assert handed[1] == VALUES and [type(each) for each in handed[1].values()] == [type(each) for each in VALUES.values()]
    assert restored.built_with == VALUES and "built_with" not in NetJson.save(restored)


def test_a_factory_is_handed_only_what_it_takes_by_name(templates):
    def pod(seats: int = 4, riders: int = 0) -> Net:
        return NetOperations.build(
            [Place("Seats", int, [1] * riders)], params={"seats": seats, "capacity": seats}, template="Riders Pod",
        )

    templates("Riders Pod", pod)
    net = pod(6, 2)
    NetParams.set(net, "capacity", 5)
    saved = NetJson.save(net)
    assert saved["params"] == {"seats": 6, "capacity": 5} and saved["built_with"] == {"seats": 6, "capacity": 6}
    assert NetJson.save(NetJson.restore(saved)) == saved


def test_a_factory_that_takes_no_argument_builds_as_it_does(templates):
    templates("Fixed", lambda: NetOperations.build([Place("In", int)], params={"heat": 900}, template="Fixed"))
    net = Templates.build("Fixed")
    NetParams.set(net, "heat", 5)
    saved = NetJson.save(net)
    assert saved["built_with"] == {"heat": 900} and NetJson.save(NetJson.restore(saved)) == saved


@pytest.mark.parametrize("key", ["params", "built_with"])
def test_a_factory_is_never_handed_a_value_that_is_none_of_its_parameters(key):
    saved = {**copy.deepcopy(GROWN), key: {"pumps": "three"}}
    with pytest.raises(ParamTypeMismatchError):
        NetJson.restore(saved)
    assert BUILT == [2]


# --- what is refused ----------------------------------------------------------------------------


def test_a_built_with_that_leaves_a_parameter_out_or_names_one_the_net_lacks_is_refused_with_every_reason():
    lacks = {**GROWN, "built_with": {}}
    words = "a load is refused: in 'built_with': the saved net gives no parameter 'pumps'"
    for load in (lambda: NetJson.restore(lacks), lambda: NetJson.load_into(grown(), lacks)):
        assert refused(load, IncompleteSaveError, words).missing == {(): {"built_with": ("pumps",)}}
    unknown = {**GROWN, "built_with": {"pumps": 2, "hoses": 1}}
    for load in (lambda: NetJson.restore(unknown), lambda: NetJson.load_into(grown(), unknown)):
        refused(load, KeyError, repr("in 'built_with': the net declares no parameter 'hoses'"))
    both = {**GROWN, "params": {"taps": 1}, "built_with": {"hoses": 1}}
    refusal = refused(
        lambda: NetJson.restore(both), IncompleteSaveError,
        "a load is refused: the net declares no parameter 'taps'; in 'built_with': the net declares no parameter 'hoses'; "
        "the saved net gives no parameter 'pumps'; in 'built_with': the saved net gives no parameter 'pumps'",
    )
    assert refusal.missing == {(): {"params": ("pumps",), "built_with": ("pumps",)}}


def test_a_built_with_in_a_subnets_entry_is_refused_naming_the_subnet_place():
    saved = NetJson.save(yard())
    saved["marking"]["Rack"] = [{**GROWN, "built_with": {"hoses": 1}}]
    net = yard()
    words = (
        "a load is refused: in subnet place 'Rack': in 'built_with': the net declares no parameter 'hoses'; "
        "in subnet place 'Rack': in 'built_with': the saved net gives no parameter 'pumps'"
    )
    for load in (lambda: NetJson.restore(saved), lambda: net.import_marking(saved["marking"])):
        assert refused(load, IncompleteSaveError, words).missing == {("Rack",): {"built_with": ("pumps",)}}


def test_a_value_that_is_no_value_of_its_parameter_is_refused_as_one_of_params_is():
    kinds = "parameter 'pumps' is a whole number, and was given a string: a parameter keeps the kind it was declared or built with"
    wrong = {**GROWN, "built_with": {"pumps": "two"}}
    net = grown()
    for load in (lambda: NetJson.restore(wrong), lambda: NetJson.load_into(net, wrong)):
        refusal = refused(load, ParamTypeMismatchError, f"a load is refused: in 'built_with': {kinds}")
        assert refusal.parameter == "pumps" and refusal.act == "a load"
    both = {**wrong, "params": {"pumps": "three"}}
    with pytest.raises(ParamTypeMismatchError) as raised:
        NetJson.load_into(net, both)
    assert str(raised.value).startswith(f"a load is refused: {kinds}")
    [other] = raised.value.also
    assert str(other) == f"a load is refused: in 'built_with': {kinds}"
    ensure_grown(net)


def test_a_value_that_is_no_data_is_refused(templates):
    templates("Any", lambda note=None: NetOperations.build([Place("In", int)], params={"note": note}, template="Any"))
    net = Templates.build("Any")
    with pytest.raises(ParamNotSerializableError, match="in 'built_with': parameter 'note' cannot be saved"):
        NetJson.load_into(net, {**NetJson.save(net), "built_with": {"note": float("inf")}})


@pytest.mark.parametrize("given", [None, [], 3])
def test_a_built_with_that_is_no_object_is_malformed(given):
    for load in (lambda: NetJson.restore({**GROWN, "params": {"pumps": 2}, "built_with": given}),
                 lambda: NetJson.load_into(grown(), {**GROWN, "built_with": given})):
        refusal = refused(load, MalformedSaveError, "a load is refused: built_with must be an object")
        assert refusal.what == "built_with"


def test_a_form_of_a_net_built_otherwise_is_refused_alone_by_a_net_that_lives():
    net = rack(3)
    before = NetJson.save(net)
    words = "the saved net was built with another value of parameter 'pumps' than this net"
    refused(lambda: NetJson.load_into(net, GROWN), ValueError, words)
    refused(lambda: NetJson.load_into(net, {**GROWN, "params": {"pumps": "x"}, "marking": {"Attic": []}}), ValueError, words)
    assert NetJson.save(net) == before
    around = yard()
    entry = {"Rack": [form(2, 3, built_with={"pumps": 3})]}
    refused(lambda: around.import_marking(entry), ValueError, f"in subnet place 'Rack': {words}")
    NetJson.load_into(net := grown(), form(8, 2, built_with={"pumps": 2}))
    assert net.params == {"pumps": 8} and net.built_with == {"pumps": 2}, "one built alike loads"


# --- a form that gives no ``built_with`` was built with its ``params`` ---------------------------------


OTHERWISE = "the saved net was built with another value of parameter 'pumps' than this net"


def tank(size: int = 5) -> Net:
    """A net whose parameter shapes no name: one built with another ``size`` has the same places
    and transitions."""
    return NetOperations.build([Place("In", int, port=True, capacity=size)], params={"pumps": size}, template="Tank")


def test_a_form_with_no_built_with_is_held_to_its_params_by_a_net_that_lives(templates):
    templates("Tank", tank)
    net, saved = tank(5), NetJson.save(tank(3))
    assert "built_with" not in saved
    before = NetJson.save(net)
    refused(lambda: NetJson.load_into(net, saved), ValueError, OTHERWISE)
    assert NetJson.save(net) == before
    NetJson.load_into(net, {**saved, "built_with": {"pumps": 5}})
    assert net.params == {"pumps": 3} and net.built_with == {"pumps": 5}


def test_a_net_that_lives_takes_a_form_of_what_it_was_built_with_whatever_it_has_now():
    net = grown()
    NetJson.load_into(net, form(2, 2))
    assert net.params == {"pumps": 2} and net.built_with == {"pumps": 2}
    refused(lambda: NetJson.load_into(grown(), form(3, 2)), ValueError, OTHERWISE)


def test_a_form_that_names_no_template_and_gives_no_built_with_is_refused_in_true_words(templates):
    """It does not say what its net was built with, which may have been what this one was: it loads
    into a net of a template only where its parameters are what that net was built with
    (``rules/from-outside.md`` 10)."""
    def nameless(pumps: int, **parts: Any) -> dict:
        return {name: value for name, value in {**form(pumps, 2), **parts}.items() if name != "template"}

    words = (
        "the saved net gives parameter 'pumps' another value than this net was built with, and does not say what its own "
        "was built with"
    )
    net = grown()
    refused(lambda: NetJson.load_into(net, nameless(3)), BuiltOtherwiseError, words)
    assert NetJson.save(net) == GROWN
    NetJson.load_into(net, nameless(2))
    assert net.params == {"pumps": 2}
    refused(lambda: NetJson.load_into(grown(), nameless(3, built_with={"pumps": 4})), BuiltOtherwiseError, OTHERWISE)
    refused(lambda: NetJson.load_into(grown(), form(3, 2)), BuiltOtherwiseError, OTHERWISE)


def test_a_subnet_places_entry_with_no_built_with_is_held_to_its_params(templates):
    templates("Tank", tank)
    templates("Depot", lambda: NetOperations.build([SubnetPlace("Tank", tank(5))], template="Depot"))
    net = Templates.build("Depot")
    marking = {"Tank": [NetJson.save(tank(3))]}
    words = f"in subnet place 'Tank': {OTHERWISE}"
    refused(lambda: net.import_marking(marking), ValueError, words)
    refused(lambda: NetJson.load_into(net, {**NetJson.save(net), "marking": marking}), ValueError, words)
    refused(lambda: NetJson.restore({**NetJson.save(net), "marking": marking}), ValueError, words)
    net.import_marking({"Tank": [{**NetJson.save(tank(3)), "built_with": {"pumps": 5}}]})
    assert inside(net, "Tank").params == {"pumps": 3}


@pytest.mark.parametrize("factory", [
    lambda: tank(5), lambda pumps=5: tank(pumps * 2), lambda pumps="5": tank(int(pumps)),
], ids=["takes no argument for it", "alters what it is handed", "takes another type"])
def test_a_net_built_for_a_form_is_held_to_what_the_form_says(templates, factory):
    templates("Tank", factory)
    saved = NetJson.save(tank(3))
    for said in (saved, {**saved, "built_with": {"pumps": 3}}):
        refused(lambda said=said: NetJson.restore(said), ValueError, OTHERWISE)


def test_a_restore_is_refused_where_the_template_has_changed_what_it_builds_with(templates):
    templates("Fixed", lambda: NetOperations.build([Place("In", int)], params={"heat": 900}, template="Fixed"))
    saved = NetJson.save(Templates.build("Fixed"))
    assert NetJson.save(NetJson.restore(saved)) == saved
    templates("Fixed", lambda: NetOperations.build([Place("In", int)], params={"heat": 800}, template="Fixed"))
    refused(lambda: NetJson.restore(saved), ValueError,
            "the saved net was built with another value of parameter 'heat' than this net")


def test_a_param_that_is_no_value_of_its_kind_is_refused_as_that_and_once():
    refusal = refused(lambda: NetJson.load_into(grown(), {**form(2, 2), "params": {"pumps": "two"}}), ParamTypeMismatchError,
                      "a load is refused: parameter 'pumps' is a whole number, and was given a string: "
                      "a parameter keeps the kind it was declared or built with")
    assert refusal.also == ()


def test_a_net_built_without_a_template_is_held_only_to_a_built_with_that_is_given():
    def plain(heat: int) -> Net:
        return NetOperations.build([Place("In", int)], params={"heat": heat})

    net, saved = plain(1), NetJson.save(plain(2))
    NetJson.load_into(net, saved)
    assert net.params == {"heat": 2}
    refused(lambda: NetJson.load_into(net, {**saved, "built_with": {"heat": 2}}), ValueError,
            "the saved net was built with another value of parameter 'heat' than this net")


def test_a_form_of_a_net_built_otherwise_tells_its_own_keys_and_names_and_what_is_wrong_elsewhere():
    saved = NetJson.save(yard())
    saved["marking"]["Rack"] = [{**GROWN, "built_with": {"pumps": 3, "hoses": 1}, "extra": 1}]
    saved["marking"]["Attic"] = []
    with pytest.raises(KeyError) as raised:
        NetJson.restore(saved)
    assert raised.value.args == (
        "in subnet place 'Rack': the saved net was built with another value of parameter 'pumps' than this net; "
        "the net has no place 'Attic'; in subnet place 'Rack': a saved net has no key 'extra'; "
        "in subnet place 'Rack': in 'built_with': the net declares no parameter 'hoses'",
    )


def test_many_values_built_otherwise_are_three_in_the_words(templates):
    templates("Many", lambda: NetOperations.build([Place("In", int)], params=dict.fromkeys("abcde", 1), template="Many"))
    net = Templates.build("Many")
    saved = {**NetJson.save(net), "built_with": dict.fromkeys("abcde", 2)}
    refused(lambda: NetJson.load_into(net, saved), ValueError,
            "the saved net was built with another value of parameter 'a', 'b', 'c', and 2 more than this net")


def test_a_whole_number_set_to_the_fraction_it_served_for_has_not_changed(templates):
    def rated(rate: float = 2) -> Net:
        return NetOperations.build([Place("In", int)], params={"rate": rate}, template="Rated")

    templates("Rated", rated)
    net = Templates.build("Rated")
    NetParams.set(net, "rate", 2.0)
    assert "built_with" not in NetJson.save(net)
    NetParams.set(net, "rate", 2.5)
    assert NetJson.save(NetJson.restore(NetJson.save(net))) == NetJson.save(net)


def test_a_whole_number_serves_for_a_fraction_and_false_is_not_nothing(templates):
    templates("Rated", lambda rate=2.0, on=None: NetOperations.build(
        [Place("In", int)], params={"rate": rate, "on": on}, template="Rated",
    ))
    net = Templates.build("Rated")
    NetJson.load_into(net, {**NetJson.save(net), "built_with": {"rate": 2, "on": None}})
    refused(lambda: NetJson.load_into(net, {**NetJson.save(net), "built_with": {"rate": 2, "on": False}}), ValueError,
            "the saved net was built with another value of parameter 'on' than this net")


def test_the_schema_of_a_net_names_the_key_and_does_not_ask_for_it():
    schema = Net.model_json_schema()
    assert schema["properties"]["built_with"] == {"type": "object"} and "built_with" not in schema["required"]


# --- over the runner ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_wire_carries_what_a_carried_net_was_built_with(templates):
    @petri_net(name="works")
    def works() -> Net:
        return yard()

    owner, sent = Owner(Registry.from_factories([works])), []

    async def send(method: str, **params: Any) -> dict:
        sent.append(method)
        return (await owner.handle({"id": str(len(sent)), "method": method, "params": params})).lines[-1]

    await send("load", net="works")
    injected = (await send("inject", place="Crates", token={"rack": GROWN}))["result"]
    told = (await send("get_token", id=injected["id"]))["result"]
    assert told["kind"] == "json" and told["value"] == {"rack": GROWN}
    plain = (await send("inject", place="Crates", token={"rack": form(3, 3)}))["result"]
    assert (await send("get_token", id=plain["id"]))["result"]["value"] == {"rack": form(3, 3)}
    for built_with, said in (
        ({}, "in 'built_with': the saved net gives no parameter 'pumps'"),
        ({"pumps": 2, "hoses": 1}, "in 'built_with': the net declares no parameter 'hoses'"),
        ({"pumps": True}, "in 'built_with': parameter 'pumps' is a whole number, and was given true or false"),
    ):
        error = (await send("inject", place="Crates", token={"rack": {**GROWN, "built_with": built_with}}))["error"]
        assert error["code"] == "invalid_token" and said in error["message"]
    templates("Rack", lambda: rack(2))
    error = (await send("inject", place="Crates", token={"rack": form(3, 2)}))["error"]
    assert error["code"] == "invalid_token" and OTHERWISE in error["message"]
    taken = (await send("inject", place="Crates", token={"rack": GROWN}))["result"]
    assert (await send("get_token", id=taken["id"]))["result"]["value"] == {"rack": GROWN}


@pytest.mark.asyncio
async def test_a_factory_that_fails_at_what_it_is_handed_refuses_the_token(templates):
    def split(ways: int = 1) -> Net:
        return NetOperations.build([Place("In", int)], params={"ways": ways, "share": 12 // ways}, template="Rack")

    templates("Rack", split)

    @petri_net(name="works")
    def works() -> Net:
        return NetOperations.build([Place("Crates", Crate, nested=True, autonomous=False, port=True)])

    owner = Owner(Registry.from_factories([works]))
    await owner.handle({"id": "1", "method": "load", "params": {"net": "works"}})
    token = {"rack": {"template": "Rack", "marking": {}, "params": {"ways": 0, "share": 1}, "switched_on": {}, "autonomous": {}}}
    answer = await owner.handle({"id": "2", "method": "inject", "params": {"place": "Crates", "token": token}})
    error = answer.lines[-1]["error"]
    assert error["code"] == "invalid_token" and "ZeroDivisionError" in error["message"]
