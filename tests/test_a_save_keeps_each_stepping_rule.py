"""A save writes the stepping rule of each subnet place and each place that holds nets, and a
load sets it (``rules/from-outside.md`` 10 and 13, ``rules/nets-inside-nets.md`` 23): in the net
itself, in a subnet at every depth and in a net a token carries. A form that leaves one out, that
gives one to a place that has none, or that gives what is no rule is refused with every reason,
and nothing changes. A marking alone gives none. A copy, a duplicate and a pickle keep them."""

import asyncio
import copy
import json
import pickle
from functools import partial
from typing import Any, Callable, Iterator, get_args

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, IncompleteSaveError, MalformedSaveError, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace,
    Templates, Transition, TypeMismatchError, petri_net,
)
from petritype.core.events import Resynced
from petritype.core.net_components import Stepping
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

RULES = get_args(Stepping)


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
        Place("Props", Net, [Templates.build("Stage")], nested=True, stepping="take_turns"),
    ], template="Theatre")


def town() -> Net:
    """A ``Theatre`` in a subnet place, and one in a token."""
    return NetOperations.build([
        Place("Carts", Cart, [Cart(show=Templates.build("Theatre"))], nested=True, stepping="outer_first", port=True),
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
# Each place of a town that holds nets, by its net and its name, with the rule its definition gives.
PLACES = {
    "a place that holds nets": ((), "Carts", "outer_first"),
    "a subnet place": ((), "Theatre", "inner_first"),
    "a subnet place of a subnet": (("marking", "Theatre", 0), "Stage", "inner_first"),
    "a place that holds nets of a subnet": (("marking", "Theatre", 0), "Props", "take_turns"),
    "a subnet place of a net a token carries": (("marking", "Carts", 0, "show"), "Stage", "inner_first"),
    "a place that holds nets of a net a token carries": (("marking", "Carts", 0, "show"), "Props", "take_turns"),
}
WHERE = pytest.mark.parametrize("at, name, declared", PLACES.values(), ids=PLACES)


def form_at(form: dict, at: tuple) -> dict:
    for step in at:
        form = form[step]
    return form


def assign(net: Any, place: str, rule: str) -> None:
    next(each for each in net.places if each.name == place).stepping = rule


def rules(net: Net) -> dict[tuple, Any]:
    """The rule of every place of ``PLACES`` in ``net``, a town."""
    return {
        (at, name): next(each for each in NETS[at](net).places if each.name == name).stepping
        for at, name, _declared in PLACES.values()
    }


def changed_town(at: tuple, name: str, rule: str) -> Net:
    net = town()
    assign(NETS[at](net), name, rule)
    return net


def as_text(form: dict) -> dict:
    return json.loads(json.dumps(form))


def test_a_save_gives_the_rule_of_each_place_that_has_one_in_the_order_declared():
    form = NetJson.save(town())
    assert list(form) == ["template", "marking", "params", "switched_on", "stepping", "counts", "highest_firing"]
    assert list(form["stepping"].items()) == [("Carts", "outer_first"), ("Theatre", "inner_first")]
    for at in list(NETS)[1:]:
        assert list(form_at(form, at)["stepping"].items()) == [("Stage", "inner_first"), ("Props", "take_turns")]
        assert form_at(form, at)["marking"]["Stage"][0]["stepping"] == {}, "a net with no such place gives an empty one"
        assert form_at(form, at)["marking"]["Props"][0]["stepping"] == {}


@pytest.mark.parametrize("rule", RULES)
@WHERE
def test_a_changed_rule_comes_back_in_a_new_net_and_in_one_that_lives(at: tuple, name: str, declared: str, rule: str):
    net = changed_town(at, name, rule)
    expected = {**rules(town()), (at, name): rule}
    assert rules(net) == expected
    form = as_text(NetJson.save(net))
    assert form_at(form, at)["stepping"][name] == rule
    assert rules(NetJson.restore(form)) == expected
    other = next(each for each in RULES if each not in (rule, declared))
    living = changed_town(at, name, other)
    NetJson.load_into(living, form)
    assert rules(living) == expected and NetJson.save(living) == form


def bows(net: Any) -> int:
    return len(net.place("Bowed").tokens)


def test_a_loaded_rule_is_the_one_the_next_fire_goes_by():
    """A net at rest under its old rule is looked at again under the one it is given."""
    def lone() -> Net:
        return NetOperations.build([SubnetPlace("Stage", Templates.build("Stage"), stepping="passive")])

    net, waking = lone(), lone()
    assign(waking, "Stage", "inner_first")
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
def test_a_copy_keeps_a_changed_rule_and_its_own(copied: Callable[[Net], Net], at: tuple, name: str, declared: str):
    net = changed_town(at, name, "passive")
    other = copied(net)
    assert rules(other) == rules(net) == {**rules(town()), (at, name): "passive"}
    assert NetJson.save(other) == NetJson.save(net)
    assign(NETS[at](other), name, "outer_first")
    assert rules(net)[(at, name)] == "passive", "a change of the copy's is not the original's"


def test_a_duplicate_of_a_token_keeps_the_rules_of_the_net_it_carries():
    cart = Cart(show=theatre())
    assign(cart.show, "Stage", "passive")
    assert NetJson.save(NestedNets.duplicate(cart).show)["stepping"] == {"Stage": "passive", "Props": "take_turns"}


# --- what refuses a load ---------------------------------------------------------------------

def refused(load: Callable[[], Any], kind: type, words: str) -> Any:
    with pytest.raises(kind) as raised:
        load()
    assert str(raised.value) == words, str(raised.value)
    return raised.value


def changed(change: Callable[[dict], Any]) -> dict:
    """A town's form, every rule passive, changed by ``change``."""
    net = town()
    for at, name, _declared in PLACES.values():
        assign(NETS[at](net), name, "passive")
    form = as_text(NetJson.save(net))
    change(form)
    return form


def test_a_form_that_leaves_out_the_key_or_a_rule_is_incomplete_and_changes_nothing():
    inside = ("marking", "Theatre", 0)
    cases: list[tuple[Callable[[dict], Any], str, dict]] = [
        (lambda form: form.pop("stepping"),
         "the saved net leaves out 'stepping'; the saved net gives no stepping rule for place 'Carts', 'Theatre'",
         {(): {"keys": ("stepping",), "stepping": ("Carts", "Theatre")}}),
        (lambda form: form["stepping"].pop("Theatre"),
         "the saved net gives no stepping rule for place 'Theatre'", {(): {"stepping": ("Theatre",)}}),
        (lambda form: form_at(form, inside).pop("stepping"),
         "in subnet place 'Theatre': the saved net leaves out 'stepping'; "
         "in subnet place 'Theatre': the saved net gives no stepping rule for place 'Stage', 'Props'",
         {("Theatre",): {"keys": ("stepping",), "stepping": ("Stage", "Props")}}),
        (lambda form: form_at(form, inside)["marking"]["Stage"][0].pop("stepping"),
         "in subnet place 'Theatre': in subnet place 'Stage': the saved net leaves out 'stepping'",
         {("Theatre", "Stage"): {"keys": ("stepping",)}}),
    ]
    for change, words, missing in cases:
        form, net = changed(change), town()
        for load in (partial(NetJson.load_into, net, form), partial(NetJson.restore, form)):
            refusal = refused(load, IncompleteSaveError, f"a load is refused: {words}")
            assert refusal.missing == missing and refusal.also == ()
        assert NetJson.save(net) == NetJson.save(town())


def test_many_rules_left_out_are_three_in_the_words_and_all_in_the_fields():
    names = tuple(f"Stage {number}" for number in range(5))
    net = NetOperations.build([SubnetPlace(name, Templates.build("Stage")) for name in names])
    form = {**NetJson.save(net), "stepping": {}}
    refusal = refused(
        lambda: NetJson.load_into(net, form), IncompleteSaveError,
        "a load is refused: the saved net gives no stepping rule for place 'Stage 0', 'Stage 1', 'Stage 2', and 2 more",
    )
    assert refusal.missing == {(): {"stepping": names}}


def test_a_rule_for_a_place_that_has_none_is_told_with_every_other_name_that_is_not_there():
    def change(form: dict) -> None:
        form["stepping"].update({"Square": "passive", "Attic": "sideways"})
        form["switched_on"]["Sing"] = True
        form["marking"]["Cellar"] = []
        form_at(form, ("marking", "Theatre", 0))["stepping"]["Queue"] = "passive"

    form, net = changed(change), town()
    words = (
        "the net has no transition 'Sing'; the net has no stepping rule for place 'Attic', 'Square'; "
        "the net has no place 'Cellar'; in subnet place 'Theatre': the net has no stepping rule for place 'Queue'"
    )
    refused(lambda: NetJson.load_into(net, form), KeyError, repr(words))
    del form["stepping"]["Carts"]
    refusal = refused(
        lambda: NetJson.load_into(net, form), IncompleteSaveError,
        f"a load is refused: {words}; the saved net gives no stepping rule for place 'Carts'",
    )
    assert refusal.missing == {(): {"stepping": ("Carts",)}}
    assert NetJson.save(net) == NetJson.save(town())


SHAPE = 'stepping must be an object of place name to "inner_first", "take_turns", "outer_first" or "passive"'


@pytest.mark.parametrize("given, shown", [
    ("sideways", '"sideways"'), ("Passive", '"Passive"'), (None, "null"), (True, "true"), (0, "0"), (["passive"], '["passive"]'),
])
def test_what_is_no_stepping_rule_is_malformed(given: Any, shown: str):
    form, net = changed(lambda form: form["stepping"].update(Carts=given)), town()
    for load in (lambda: NetJson.load_into(net, form), lambda: NetJson.restore(form)):
        refusal = refused(load, MalformedSaveError, f"a load is refused: {SHAPE}, not {shown} for 'Carts'")
        assert (refusal.what, refusal.act, refusal.also) == ("stepping", "a load", ())
    assert NetJson.save(net) == NetJson.save(town())


@pytest.mark.parametrize("given", [None, [], "passive", 1])
def test_rules_that_are_no_object_are_malformed_and_not_left_out(given: Any):
    form, net = changed(lambda form: form.update(stepping=given)), town()
    refusal = refused(lambda: NetJson.load_into(net, form), MalformedSaveError, f"a load is refused: {SHAPE}")
    assert refusal.what == "stepping" and NetJson.save(net) == NetJson.save(town())


def test_every_reason_is_told_at_once_at_every_depth_and_nothing_changes():
    def change(form: dict) -> None:
        inside = form_at(form, ("marking", "Theatre", 0))
        form["marking"]["Square"] = ["one"]
        form["switched_on"]["Ring"] = "yes"
        form["stepping"].update(Carts="sideways", Theatre=3)
        form["counts"] = 1
        inside["stepping"].update(Stage="up", Props="down")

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
        ("switched_on", "a load"), ("stepping", "a load"), ("stepping", "a load"), ("counts", "a load"),
        ("stepping", "a load of subnet place 'Theatre'"), ("stepping", "a load of subnet place 'Theatre'"),
    ]
    assert NetJson.save(net) == NetJson.save(town())


def test_malformed_rules_are_a_kind_of_their_own_of_which_the_words_say_three():
    """Told beside two malformed entries of the marking, none of the four is left to be counted."""
    def change(form: dict) -> None:
        form["marking"].update(Carts=1, Square=2)
        form["stepping"].update(Carts="up", Theatre="down")

    refusal = refused(
        lambda: NetJson.load_into(town(), changed(change)), MalformedSaveError,
        "a load is refused: the tokens of 'Carts' must be a list, not int; also, the tokens of 'Square' must be a list, "
        f"not int; also, {SHAPE}, not \"up\" for 'Carts'; also, {SHAPE}, not \"down\" for 'Theatre'",
    )
    assert [refusal.what, *(each.what for each in refusal.also)] == ["Carts", "Square", "stepping", "stepping"]


def test_a_net_a_token_carries_is_refused_for_its_rules():
    at = ("marking", "Carts", 0, "show")
    for change, words in [
        (lambda form: form_at(form, at).pop("stepping"),
         "the saved net leaves out 'stepping'; the saved net gives no stepping rule for place 'Stage', 'Props'"),
        (lambda form: form_at(form, at)["stepping"].update(Queue="passive"), "the net has no stepping rule for place 'Queue'"),
        (lambda form: form_at(form, at)["stepping"].update(Stage="up"), f"{SHAPE}, not \"up\" for 'Stage'"),
    ]:
        net = town()
        with pytest.raises(ValueError) as raised:
            NetJson.load_into(net, changed(change))
        assert words in str(raised.value)
        assert NetJson.save(net) == NetJson.save(town())


# --- a marking alone, and what is told -------------------------------------------------------

def test_a_marking_alone_gives_no_rule_and_its_subnets_forms_give_theirs():
    net, marking = town(), changed(lambda form: None)["marking"]
    net.import_marking(marking)
    assert rules(net) == {
        (at, name): "passive" if at else declared for at, name, declared in PLACES.values()
    }, "as a switch: the net's own stay, and a subnet's form gives its own"
    del marking["Theatre"]
    assign(net.subnet("Theatre"), "Stage", "outer_first")
    net.import_marking(marking)
    assert rules(net)[(("marking", "Theatre", 0), "Stage")] == "outer_first", "a subnet place left out keeps its rules"


def test_a_load_that_changes_a_rule_tells_what_any_load_tells():
    """A change of a rule the program makes tells no event, and a load tells ``Resynced`` of each place."""
    def told(act: Callable[[Net], Any]) -> list:
        net, met = town(), []
        NetOperations.observe(net, lambda event, path, _net: met.append((event, len(path))))
        act(net)
        return met

    assert told(lambda net: assign(net, "Theatre", "passive")) == []
    form = changed(lambda form: None)
    whole = told(lambda net: NetJson.load_into(net, form))
    assert whole == told(lambda net: NetJson.load_into(net, NetJson.save(town())))
    assert whole and all(isinstance(event, Resynced) for event, _depth in whole)


def test_the_schema_of_a_net_tells_the_rules_and_asks_for_them():
    schema = Net.model_json_schema()
    assert schema["properties"]["stepping"] == {
        "type": "object", "additionalProperties": {"type": "string", "enum": list(RULES)},
    }
    assert schema["required"] == ["marking", "params", "switched_on", "stepping"]


# --- over the wire ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_token_goes_over_the_wire_with_the_rules_of_the_net_it_carries():
    @petri_net(name="town")
    def loaded() -> Net:
        net = town()
        assign(net.place("Carts").tokens[0].show, "Stage", "passive")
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
    assert got["show"]["stepping"] == {"Stage": "passive", "Props": "take_turns"}
    got["show"]["stepping"]["Props"] = "outer_first"
    assert (await send("inject", place="Carts", token=got))["result"]["status"] == "injected"
    _first, second = await tokens()
    path = [{"place": "Carts", "token": second, "net": "show"}]
    topology = (await send("get_state", path=path))["result"]["topology"]
    assert {each["name"]: each["stepping"] for each in topology["places"] if "stepping" in each} == {
        "Stage": "passive", "Props": "outer_first",
    }
    del got["show"]["stepping"]["Props"]
    error = (await send("inject", place="Carts", token=got))["error"]
    assert error["code"] == "invalid_token"
    assert "a load is refused: the saved net gives no stepping rule for place 'Props'" in error["message"]
    assert len(await tokens()) == 2
