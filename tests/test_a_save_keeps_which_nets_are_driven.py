"""A save says of each subnet place and each place that holds nets whether its nets are autonomous
or driven, and a load sets it (``rules/from-outside.md`` 10 and 13, ``rules/nets-inside-nets.md`` 1):
in the net itself, in a subnet at every depth and in a net a token carries. A form that leaves one
out, that says it of a place that holds no nets, or that gives what is neither true nor false is
refused with every reason, and nothing changes. A marking alone does not say. A copy, a duplicate
and a pickle keep it."""

import asyncio
import copy
import json
import pickle
from functools import partial
from typing import Any, Callable, Iterator

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, IncompleteSaveError, MalformedSaveError, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace,
    Templates, Transition, TypeMismatchError, petri_net,
)
from petritype.core.events import Resynced
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry


class Cart(BaseModel):
    """A token that carries a net, a ``Theatre``."""

    show: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"show": self.show}


def same(n: int) -> int:
    """Named, so that a net can be pickled."""
    return n


def rings(n: int) -> None:
    pass


def stage() -> Net:
    return NetOperations.build([
        Place("Actors", int, [1], port=True), Place("Bowed", int),
        Transition("Bow", same, inputs=[Arcs.take("n", "Actors")], outputs=[Arcs.output("bowed", "Bowed")]),
    ], template="Stage")


def theatre() -> Net:
    """A subnet place, a place that holds nets and a place that holds none."""
    return NetOperations.build([
        SubnetPlace("Stage", Templates.build("Stage")), Place("Queue", int, port=True),
        Place("Props", Net, [Templates.build("Stage")], nested=True, autonomous=False),
    ], template="Theatre")


def town() -> Net:
    """A ``Theatre`` in a subnet place, and one in a token."""
    return NetOperations.build([
        Place("Carts", Cart, [Cart(show=Templates.build("Theatre"))], nested=True, port=True),
        SubnetPlace("Theatre", Templates.build("Theatre")), Place("Square", int, [1]),
        Transition("Ring", rings, inputs=[Arcs.take("n", "Square")]),
    ], template="Town")


@pytest.fixture(autouse=True)
def templates() -> Iterator[None]:
    built = {"Stage": stage, "Theatre": theatre, "Town": town}
    for name, factory in built.items():
        Templates.register(name, factory)
    yield
    for name in built:
        Templates.forget(name)


# Each net of a town, by where its saved form is in the town's.
NETS: dict[tuple, Callable[[Net], Any]] = {
    (): lambda net: net,
    ("marking", "Theatre", 0): lambda net: net.subnet("Theatre"),
    ("marking", "Carts", 0, "show"): lambda net: net.place("Carts").tokens[0].show,
}
# Each place of a town that holds nets, by its net and its name, and whether its definition makes them autonomous.
PLACES = {
    "a place that holds nets": ((), "Carts", True),
    "a subnet place": ((), "Theatre", True),
    "a subnet place of a subnet": (("marking", "Theatre", 0), "Stage", True),
    "a place that holds nets of a subnet": (("marking", "Theatre", 0), "Props", False),
    "a subnet place of a net a token carries": (("marking", "Carts", 0, "show"), "Stage", True),
    "a place that holds nets of a net a token carries": (("marking", "Carts", 0, "show"), "Props", False),
}
WHERE = pytest.mark.parametrize("at, name, declared", PLACES.values(), ids=PLACES)


def form_at(form: dict, at: tuple) -> dict:
    for step in at:
        form = form[step]
    return form


def assign(net: Any, place: str, autonomous: bool) -> None:
    next(each for each in net.places if each.name == place).autonomous = autonomous


def autonomous(net: Net) -> dict[tuple, Any]:
    """Whether the nets of every place of ``PLACES`` are, in ``net``, a town."""
    return {
        (at, name): next(each for each in NETS[at](net).places if each.name == name).autonomous
        for at, name, _declared in PLACES.values()
    }


def changed_town(at: tuple, name: str, given: bool) -> Net:
    net = town()
    assign(NETS[at](net), name, given)
    return net


def as_text(form: dict) -> dict:
    return json.loads(json.dumps(form))


def test_a_save_says_it_of_each_place_that_holds_nets_in_the_order_declared():
    form = NetJson.save(town())
    assert list(form) == ["template", "marking", "params", "switched_on", "autonomous", "counts", "highest_firing"]
    assert list(form["autonomous"].items()) == [("Carts", True), ("Theatre", True)]
    for at in list(NETS)[1:]:
        assert list(form_at(form, at)["autonomous"].items()) == [("Stage", True), ("Props", False)]
        assert form_at(form, at)["marking"]["Stage"][0]["autonomous"] == {}, "a net with no such place gives an empty one"
        assert form_at(form, at)["marking"]["Props"][0]["autonomous"] == {}


@pytest.mark.parametrize("changed", [False, True])
@WHERE
def test_a_save_keeps_which_nets_are_driven(at: tuple, name: str, declared: bool, changed: bool):
    """In a new net, and in one that lives, whose nets there were the other way."""
    given = declared is not changed
    net = changed_town(at, name, given)
    expected = {**autonomous(town()), (at, name): given}
    assert autonomous(net) == expected
    form = as_text(NetJson.save(net))
    assert form_at(form, at)["autonomous"][name] is given
    assert autonomous(NetJson.restore(form)) == expected
    living = changed_town(at, name, not given)
    NetJson.load_into(living, form)
    assert autonomous(living) == expected and NetJson.save(living) == form


def bows(net: Any) -> int:
    return len(net.place("Bowed").tokens)


def test_the_next_fire_goes_by_what_was_loaded():
    """A net at rest while its subnet is driven is looked at again once a load makes it autonomous."""
    def lone() -> Net:
        return NetOperations.build([SubnetPlace("Stage", Templates.build("Stage"), autonomous=False)])

    net, waking = lone(), lone()
    assign(waking, "Stage", True)
    fires, keeps_still = NetJson.save(waking), NetJson.save(net)
    assert asyncio.run(NetOperations.fire(net)) is None and bows(net.subnet("Stage")) == 0
    NetJson.load_into(net, fires)
    assert asyncio.run(NetOperations.fire(net, wait=True)) is not None and bows(net.subnet("Stage")) == 1
    NetJson.load_into(net, keeps_still)
    assert asyncio.run(NetOperations.fire(net)) is None and bows(net.subnet("Stage")) == 0


# --- what a copy keeps -----------------------------------------------------------------------

COPIES: dict[str, Callable[[Net], Net]] = {
    "a deep copy": copy.deepcopy, "a copy": copy.copy, "a duplicate": NestedNets.duplicate,
    "a pickle": lambda net: pickle.loads(pickle.dumps(net)),
}


@pytest.mark.parametrize("copied", COPIES.values(), ids=COPIES)
@WHERE
def test_a_copy_keeps_a_change_and_its_own(copied: Callable[[Net], Net], at: tuple, name: str, declared: bool):
    net = changed_town(at, name, not declared)
    other = copied(net)
    assert autonomous(other) == autonomous(net) == {**autonomous(town()), (at, name): not declared}
    assert NetJson.save(other) == NetJson.save(net)
    assign(NETS[at](other), name, declared)
    assert autonomous(net)[(at, name)] is not declared, "a change of the copy's is not the original's"


def test_a_duplicate_of_a_token_keeps_it_of_the_net_it_carries():
    cart = Cart(show=theatre())
    assign(cart.show, "Stage", False)
    assert NetJson.save(NestedNets.duplicate(cart).show)["autonomous"] == {"Stage": False, "Props": False}


# --- what refuses a load ---------------------------------------------------------------------

def refused(load: Callable[[], Any], kind: type, words: str) -> Any:
    with pytest.raises(kind) as raised:
        load()
    assert str(raised.value) == words, str(raised.value)
    return raised.value


def changed(change: Callable[[dict], Any]) -> dict:
    """The form of a town each of whose places is the other way than declared, changed by ``change``."""
    net = town()
    for at, name, declared in PLACES.values():
        assign(NETS[at](net), name, not declared)
    form = as_text(NetJson.save(net))
    change(form)
    return form


def test_a_form_that_leaves_out_the_key_or_a_place_is_incomplete_and_changes_nothing():
    inside = ("marking", "Theatre", 0)
    cases: list[tuple[Callable[[dict], Any], str, dict]] = [
        (lambda form: form.pop("autonomous"),
         "the saved net leaves out 'autonomous'; the saved net does not say whether nets are autonomous in place 'Carts', 'Theatre'",
         {(): {"keys": ("autonomous",), "autonomous": ("Carts", "Theatre")}}),
        (lambda form: form["autonomous"].pop("Theatre"),
         "the saved net does not say whether nets are autonomous in place 'Theatre'", {(): {"autonomous": ("Theatre",)}}),
        (lambda form: form_at(form, inside).pop("autonomous"),
         "in subnet place 'Theatre': the saved net leaves out 'autonomous'; "
         "in subnet place 'Theatre': the saved net does not say whether nets are autonomous in place 'Stage', 'Props'",
         {("Theatre",): {"keys": ("autonomous",), "autonomous": ("Stage", "Props")}}),
        (lambda form: form_at(form, inside)["marking"]["Stage"][0].pop("autonomous"),
         "in subnet place 'Theatre': in subnet place 'Stage': the saved net leaves out 'autonomous'",
         {("Theatre", "Stage"): {"keys": ("autonomous",)}}),
    ]
    for change, words, missing in cases:
        form, net = changed(change), town()
        for load in (partial(NetJson.load_into, net, form), partial(NetJson.restore, form)):
            refusal = refused(load, IncompleteSaveError, f"a load is refused: {words}")
            assert refusal.missing == missing and refusal.also == ()
        assert NetJson.save(net) == NetJson.save(town())


def test_many_places_left_out_are_three_in_the_words_and_all_in_the_fields():
    names = tuple(f"Stage {number}" for number in range(5))
    net = NetOperations.build([SubnetPlace(name, Templates.build("Stage")) for name in names])
    form = {**NetJson.save(net), "autonomous": {}}
    refusal = refused(
        lambda: NetJson.load_into(net, form), IncompleteSaveError,
        "a load is refused: the saved net does not say whether nets are autonomous in place 'Stage 0', 'Stage 1', 'Stage 2', and 2 more",
    )
    assert refusal.missing == {(): {"autonomous": names}}


def test_a_place_that_holds_no_nets_is_told_with_every_other_name_that_is_not_there():
    def change(form: dict) -> None:
        form["autonomous"].update({"Square": False, "Attic": "sideways"})
        form["switched_on"]["Sing"] = True
        form["marking"]["Cellar"] = []
        form_at(form, ("marking", "Theatre", 0))["autonomous"]["Queue"] = False

    form, net = changed(change), town()
    words = (
        "the net has no transition 'Sing'; the net holds no nets in place 'Attic', 'Square'; "
        "the net has no place 'Cellar'; in subnet place 'Theatre': the net holds no nets in place 'Queue'"
    )
    refused(lambda: NetJson.load_into(net, form), KeyError, repr(words))
    del form["autonomous"]["Carts"]
    refusal = refused(
        lambda: NetJson.load_into(net, form), IncompleteSaveError,
        f"a load is refused: {words}; the saved net does not say whether nets are autonomous in place 'Carts'",
    )
    assert refusal.missing == {(): {"autonomous": ("Carts",)}}
    assert NetJson.save(net) == NetJson.save(town())


SHAPE = "autonomous must be an object of place name to boolean"


@pytest.mark.parametrize("given, shown", [
    ("passive", '"passive"'), ("true", '"true"'), (None, "null"), (1, "1"), (0, "0"), ([True], "[true]"),
])
def test_what_is_neither_true_nor_false_is_malformed(given: Any, shown: str):
    form, net = changed(lambda form: form["autonomous"].update(Carts=given)), town()
    for load in (lambda: NetJson.load_into(net, form), lambda: NetJson.restore(form)):
        refusal = refused(load, MalformedSaveError, f"a load is refused: {SHAPE}, not {shown} for 'Carts'")
        assert (refusal.what, refusal.act, refusal.also) == ("autonomous", "a load", ())
    assert NetJson.save(net) == NetJson.save(town())


@pytest.mark.parametrize("given", [None, [], True, 1])
def test_what_is_no_object_of_places_is_malformed_and_not_left_out(given: Any):
    form, net = changed(lambda form: form.update(autonomous=given)), town()
    refusal = refused(lambda: NetJson.load_into(net, form), MalformedSaveError, f"a load is refused: {SHAPE}")
    assert refusal.what == "autonomous" and NetJson.save(net) == NetJson.save(town())


def test_every_reason_is_told_at_once_at_every_depth_and_nothing_changes():
    def change(form: dict) -> None:
        inside = form_at(form, ("marking", "Theatre", 0))
        form["marking"]["Square"] = ["one"]
        form["switched_on"]["Ring"] = "yes"
        form["autonomous"].update(Carts="sideways", Theatre=3)
        form["counts"] = 1
        inside["autonomous"].update(Stage="up", Props="down")

    form, net = changed(change), town()
    refusal = refused(
        lambda: NetJson.load_into(net, form), TypeMismatchError,
        "a load is refused: a token of 'Square' does not decode as <class 'int'>: expected an integer, got \"one\"; also, "
        "switched_on must be an object of transition name to boolean, not \"yes\" for 'Ring'; also, "
        f"{SHAPE}, not \"sideways\" for 'Carts'; also, {SHAPE}, not 3 for 'Theatre'; also, "
        'counts must be an object of transition name to {"landed": n, "failed": n}; also, '
        f"in subnet place 'Theatre': {SHAPE}, not \"up\" for 'Stage', and 1 more",
    )
    assert [(each.what, each.act) for each in refusal.also] == [
        ("switched_on", "a load"), ("autonomous", "a load"), ("autonomous", "a load"), ("counts", "a load"),
        ("autonomous", "a load of subnet place 'Theatre'"), ("autonomous", "a load of subnet place 'Theatre'"),
    ]
    assert NetJson.save(net) == NetJson.save(town())


def test_malformed_places_are_a_kind_of_their_own_of_which_the_words_say_three():
    """Told beside two malformed entries of the marking, none of the four is left to be counted."""
    def change(form: dict) -> None:
        form["marking"].update(Carts=1, Square=2)
        form["autonomous"].update(Carts="up", Theatre="down")

    refusal = refused(
        lambda: NetJson.load_into(town(), changed(change)), MalformedSaveError,
        "a load is refused: the tokens of 'Carts' must be a list, not int; also, the tokens of 'Square' must be a list, "
        f"not int; also, {SHAPE}, not \"up\" for 'Carts'; also, {SHAPE}, not \"down\" for 'Theatre'",
    )
    assert [refusal.what, *(each.what for each in refusal.also)] == ["Carts", "Square", "autonomous", "autonomous"]


def test_a_net_a_token_carries_is_refused_for_them():
    at = ("marking", "Carts", 0, "show")
    for change, words in [
        (lambda form: form_at(form, at).pop("autonomous"),
         "the saved net leaves out 'autonomous'; the saved net does not say whether nets are autonomous in place 'Stage', 'Props'"),
        (lambda form: form_at(form, at)["autonomous"].update(Queue=False), "the net holds no nets in place 'Queue'"),
        (lambda form: form_at(form, at)["autonomous"].update(Stage="up"), f"{SHAPE}, not \"up\" for 'Stage'"),
    ]:
        net = town()
        with pytest.raises(ValueError) as raised:
            NetJson.load_into(net, changed(change))
        assert words in str(raised.value)
        assert NetJson.save(net) == NetJson.save(town())


# --- a marking alone, and what is told -------------------------------------------------------

def test_a_marking_alone_does_not_say_and_its_subnets_forms_do():
    net, marking = town(), changed(lambda form: None)["marking"]
    net.import_marking(marking)
    assert autonomous(net) == {
        (at, name): declared is not bool(at) for at, name, declared in PLACES.values()
    }, "as a switch: the net's own stay, and a subnet's form gives its own"
    del marking["Theatre"]
    assign(net.subnet("Theatre"), "Stage", True)
    net.import_marking(marking)
    assert autonomous(net)[(("marking", "Theatre", 0), "Stage")] is True, "a subnet place left out keeps its own"


def test_a_load_that_changes_it_tells_what_any_load_tells():
    """A change that the program makes tells no event, and a load tells ``Resynced`` of each place."""
    def told(act: Callable[[Net], Any]) -> list:
        net, met = town(), []
        NetOperations.observe(net, lambda event, path, _net: met.append((event, len(path))))
        act(net)
        return met

    assert told(lambda net: assign(net, "Theatre", False)) == []
    form = changed(lambda form: None)
    whole = told(lambda net: NetJson.load_into(net, form))
    assert whole == told(lambda net: NetJson.load_into(net, NetJson.save(town())))
    assert whole and all(isinstance(event, Resynced) for event, _depth in whole)


def test_the_schema_of_a_net_tells_it_and_asks_for_it():
    schema = Net.model_json_schema()
    assert schema["properties"]["autonomous"] == {
        "type": "object", "additionalProperties": {"type": "boolean"},
    }
    assert schema["required"] == ["marking", "params", "switched_on", "autonomous"]


# --- over the wire ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_token_goes_over_the_wire_with_which_nets_are_driven():
    @petri_net(name="town")
    def loaded() -> Net:
        net = town()
        assign(net.place("Carts").tokens[0].show, "Stage", False)
        return net

    owner, sent = Owner(Registry.from_factories([loaded])), []

    async def send(method: str, **params: Any) -> dict:
        sent.append(method)
        return (await owner.handle({"id": str(len(sent)), "method": method, "params": params})).lines[-1]

    async def tokens() -> list[str]:
        state = (await send("get_state"))["result"]
        return [each["id"] for each in state["marking"]["places"]["Carts"]["tokens"]]

    await send("load", net="town")
    [first] = await tokens()
    got = (await send("get_token", id=first))["result"]["value"]
    assert got["show"]["autonomous"] == {"Stage": False, "Props": False}
    got["show"]["autonomous"]["Props"] = True
    assert (await send("inject", place="Carts", token=got))["result"]["status"] == "injected"
    _first, second = await tokens()
    path = [{"place": "Carts", "token": second, "net": "show"}]
    topology = (await send("get_state", path=path))["result"]["topology"]
    assert {each["name"]: each["autonomous"] for each in topology["places"] if "autonomous" in each} == {
        "Stage": False, "Props": True,
    }
    del got["show"]["autonomous"]["Props"]
    error = (await send("inject", place="Carts", token=got))["error"]
    assert error["code"] == "invalid_token"
    assert "a load is refused: the saved net does not say whether nets are autonomous in place 'Props'" in error["message"]
    assert len(await tokens()) == 2
