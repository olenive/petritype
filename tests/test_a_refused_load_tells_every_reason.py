"""A refused load tells every reason that holds, the first leading and the others as
``also``, in the order of a refused write (``rules/from-outside.md`` 2): who may load
nothing there, or what is named that is not there, told alone; what is given; the net's
definition; the places as they would stand; what firings hold. The same for a marking
(``import_marking``), a saved form loaded into a net that lives (``load_into``) and a restore,
at every depth: a subnet's reasons are told within its outer load, naming its subnet place.
A refused load changes nothing, and asks a designer's function nothing an accepted one
would not, and nothing twice."""

import asyncio
import json
import math
from typing import Any, Callable, Iterator

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, HeldByFiringError, Key, MalformedSaveError, Net, NetJson, NetOperations, PetritypeError, Place, PlaceFullError, Port,
    SubnetNotSavedError, SubnetPlace, Templates, Transition,
)
from petritype.core.net_components import Questions
from saved_form_helpers import saved_form, with_subnets


ASKED: list[Any] = []
BUILT: list[str] = []


def weight(number: int) -> int:
    ASKED.append(number)
    if number < 0:
        raise ValueError("no weight")
    return number


class Crate(BaseModel):
    """A token that carries a net, a ``Bin``."""

    name: str
    bin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"bin": self.bin}


def lamp(template: str = "Bin", capacity: Any = None) -> Net:
    BUILT.append(template)
    return NetOperations.build([
        Place("In", int, [1, 2], port=True), Place("Slots", int, capacity=capacity),
        Transition("Work", lambda n: None, inputs=[Arcs.take("n", "In")], waits_for_launch=True, auto_concurrency=9),
    ], template=template)


def bay() -> Net:
    return NetOperations.build([
        Place("Rack", int, [1], capacity=2, keys={"weight": Key(weight, kind=int)}), Place("Gate", int, [1, 2], port=True),
        Transition("Lift", lambda n: None, inputs=[Arcs.take("n", "Gate")], waits_for_launch=True, auto_concurrency=9),
    ], params={"heat": 1, "rate": 0.5}, template="Bay")


def yard(exposed: bool = True) -> Net:
    return NetOperations.build([
        Place("Shelf", int, [1, 2], capacity=2, minimum=1, keys={"weight": Key(weight, kind=int)}),
        SubnetPlace("North", Templates.build("Bay")),
        Place("Crates", Crate, nested=True, stepping="passive"),
        SubnetPlace("South", Templates.build("Bay")),
        Transition("Pick", lambda n: None, inputs=[Arcs.take("n", "Shelf")], waits_for_launch=True, auto_concurrency=9),
        Transition("Open", lambda crate: None, inputs=[Arcs.take("crate", "Crates", reaches=("Slots",))]),
        Transition("Call", lambda n: None, inputs=[Arcs.read("n", Port("South", "Gate"))], waits_for_launch=True,
                   auto_concurrency=9),
    ], params={"speed": 3}, template="Yard", exposed=exposed)


@pytest.fixture(autouse=True)
def templates() -> Iterator[None]:
    Templates.register("Bin", lamp)
    Templates.register("Tight Bin", lambda: lamp("Tight Bin", 3))
    Templates.register("Bay", bay)
    Templates.register("Yard", yard)
    yield
    for name in ("Bin", "Tight Bin", "Bay", "Yard"):
        Templates.forget(name)


def refused(load: Callable[[], Any], kind: type[Exception] = PetritypeError) -> Any:
    with pytest.raises(kind) as raised:
        load()
    return raised.value


def told(refusal: Any) -> list[Any]:
    return [refusal, *refusal.also]


def kinds(refusal: Any) -> list[str]:
    return [type(each).__name__ for each in told(refusal)]


def bay_form(marking: Any, **parts: Any) -> dict:
    return saved_form(bay(), marking, **parts)


def bin_form(template: str = "Bin", marking: Any = None) -> dict:
    """The form of a bin, written out: building one is counted (``BUILT``)."""
    return {"template": template, "marking": marking or {}, "params": {}, "switched_on": {"Work": True}, "stepping": {}}


def yard_form(marking: Any, **parts: Any) -> dict:
    """With each bay ``marking`` does not name empty."""
    return saved_form(yard(), with_subnets(yard(), marking), **parts)


def fire(net: Net, transition: str) -> None:
    asyncio.run(NetOperations.fire(net, transition))


# --- every step at once, in order, at every depth --------------------------------------------------


def every_fault() -> dict:
    """A saved form of ``Yard`` with something wrong at each step and depth."""
    return {
        "template": "Yard",
        "marking": {
            "South": [bay_form({"Gate": ["x"]}, params={"rate": math.inf})],
            "North": [bay_form({"Rack": [1, -2, 3]}, params={"heat": "hot"}, counts={"Lift": {"landed": -1, "failed": 0}})],
            "Shelf": ["y", -1, 5, True],
            "Crates": [{"name": "a", "bin": bin_form("Tight Bin")}],
        },
        "params": {"speed": "fast"},
        "switched_on": {"Pick": "yes", "Open": True, "Call": True},
        "stepping": {"North": "inner_first", "Crates": "passive", "South": "inner_first"},
    }


def test_a_load_tells_every_reason_at_every_depth_in_the_order_of_a_write():
    net = yard()
    around = NetOperations.build([SubnetPlace("Yard", net)])
    fire(net, "Pick")
    fire(net.subnet("South"), "Lift")
    fire(net, "Call")
    before = [(place.name, place.tokens, place.token_ids) for place in net.places if isinstance(place, Place)]
    refusal = refused(lambda: NetJson.load_into(net, every_fault()))
    assert refusal.args[0].startswith("a load is refused: a token of 'Shelf' does not decode as <class 'int'>: ")
    reasons = told(refusal)
    assert [(type(each).__name__, getattr(each, "place", None) or getattr(each, "parameter", None)) for each in reasons] == [
        ("TypeMismatchError", "Shelf"), ("TypeMismatchError", "Shelf"), ("TypeMismatchError", "Gate"),
        ("KeyFailedError", "Shelf"), ("KeyFailedError", "Rack"),
        ("ReachWithoutMostError", "Crates"),
        ("ParamTypeMismatchError", "speed"), ("ParamTypeMismatchError", "heat"), ("ParamNotSerializableError", "rate"),
        ("MalformedSaveError", None), ("MalformedSaveError", None),
        ("EncapsulatedNetError", None),
        ("PlaceFullError", "Shelf"), ("PlaceFullError", "Rack"),
        ("HeldByFiringError", None), ("HeldByFiringError", None), ("HeldByFiringError", None),
    ]
    north, south = "a load of subnet place 'North'", "a load of subnet place 'South'"
    assert [each.act for each in reasons[:14]] == [
        "a load", "a load", south, "a load", north, "a load", "a load", north, south, "a load", north,
        "loading a saved form", "a load", north,
    ]
    assert [(each.what, each.act) for each in reasons[9:11]] == [("switched_on", "a load"), ("counts", north)]
    assert [(each.firing, each.transition) for each in reasons[14:]] == [(1, "Pick"), (2, "Call"), (1, "Lift")]
    said = str(refusal).split("; also, ")
    assert said[2] == "in subnet place 'South': a token of 'Gate' does not decode as <class 'int'>: expected an integer, got \"x\""
    assert said[4].startswith("in subnet place 'North': key 'weight' of a token in 'Rack' cannot be read: ")
    assert said[7].startswith("in subnet place 'North': parameter 'heat' is a whole number, and was given a string")
    assert said[9] == "switched_on must be an object of transition name to boolean, not \"yes\" for 'Pick'"
    assert said[10].startswith("in subnet place 'North': counts must be an object of transition name to ")
    assert said[11].startswith(f"net 'Yard' is inside net '#{around.net_id}', which is encapsulated, and loading replaces")
    assert said[13].startswith("in subnet place 'North': place 'Rack' has a capacity of 2")
    assert said[14:] == [
        "firing 1 of its transition 'Pick' is reserved", "firing 2 of its transition 'Call' is reserved",
        "firing 1 of transition 'Lift' inside subnet place 'South' is reserved",
    ]
    assert before == [(place.name, place.tokens, place.token_ids) for place in net.places if isinstance(place, Place)]
    assert net.params == {"speed": 3} and net.switched_off == set() and net.subnet("North").params["heat"] == 1


def test_a_load_of_a_marking_and_a_restore_tell_every_reason_alike():
    marking = {"Shelf": [1, 2, 3, "x"], "North": [bay_form({"Rack": ["y"]})]}
    expected = ["TypeMismatchError", "TypeMismatchError", "PlaceFullError"]
    for load in (
        lambda: yard().import_marking(marking), lambda: NetJson.import_marking(yard(), marking),
        lambda: NetJson.load_into(yard(), yard_form(marking)),
        lambda: NetJson.restore(yard_form(marking)),
    ):
        assert kinds(refused(load)) == expected
    with pytest.raises(ValueError, match="not a saved net: a load is refused: a token of 'Shelf' .*; also, in subnet place 'North'"):
        Net.model_validate(yard_form(marking))


def test_one_reason_many_times_is_each_in_the_fields_and_three_in_the_words():
    refusal = refused(lambda: yard().import_marking({"Shelf": [], "North": [bay_form({"Gate": list("abcde")})]}))
    assert kinds(refusal) == ["TypeMismatchError"] * 5
    assert str(refusal).endswith('got "c", and 2 more') and str(refusal).count("; also, ") == 2


def test_a_reason_two_subnets_down_names_both_subnet_places():
    net = NetOperations.build([SubnetPlace("Home", Templates.build("Yard"))], template="Town")
    fire(net.subnet("Home").subnet("North"), "Lift")
    crate = {"name": "a", "bin": bin_form("Tight Bin")}
    refusal = refused(lambda: net.import_marking({"Home": [yard_form({
        "North": [bay_form({"Gate": ["x", "y"]})], "Crates": [crate, crate],
    })]}))
    assert kinds(refusal) == ["TypeMismatchError"] * 2 + ["ReachWithoutMostError"] * 2 + ["HeldByFiringError"]
    assert refusal.act == "a load of subnet place 'North' of subnet place 'Home'"
    said = str(refusal).split("; also, ")
    assert said[1].startswith("in subnet place 'Home': in subnet place 'North': a token of 'Gate' does not decode")
    assert said[2].startswith("in subnet place 'Home': a token given carries net 'Tight Bin'")
    assert said[4] == "firing 1 of transition 'Lift' inside subnet place 'Home' is reserved"


# --- told alone --------------------------------------------------------------------------------------


def test_every_name_that_is_not_there_is_told_alone_in_one_refusal_at_every_depth():
    net = yard()
    fire(net, "Pick")
    saved = every_fault()
    saved["marking"]["Cellar"] = saved["marking"]["Attic"] = []
    saved["params"]["colour"] = 1
    saved["switched_on"]["Fly"] = True
    saved["counts"] = {"Fly": {}, "Swim": {}}
    saved["extra"] = 1
    saved["marking"]["North"][0]["marking"]["Roof"] = []
    saved["marking"]["South"][0]["params"]["age"] = 1
    refusal = refused(lambda: NetJson.load_into(net, saved), KeyError)
    assert type(refusal) is KeyError and not hasattr(refusal, "also")
    assert refusal.args[0] == (
        "a saved net has no key 'extra'; the net declares no parameter 'colour'; the net has no transition 'Fly', 'Swim'; "
        "the net has no place 'Attic', 'Cellar'; in subnet place 'North': the net has no place 'Roof'; "
        "in subnet place 'South': the net declares no parameter 'age'"
    )


def test_a_form_saved_from_another_template_is_told_alone_and_none_of_its_names():
    saved = every_fault()
    saved["marking"]["North"][0].update(template="Bin", marking={"Roof": []}, params={})
    refusal = refused(lambda: NetJson.load_into(yard(), saved), ValueError)
    assert type(refusal) is ValueError
    assert str(refusal) == "in subnet place 'North': the saved net is a 'Bin', this net a 'Bay'"
    saved["marking"]["Attic"] = []
    refusal = refused(lambda: NetJson.load_into(yard(), saved), KeyError)
    assert refusal.args[0] == (
        "in subnet place 'North': the saved net is a 'Bin', this net a 'Bay'; the net has no place 'Attic'"
    )
    unknown = refused(lambda: NetJson.restore({**saved, "template": "Zeppelin"}), LookupError)
    assert "no template named 'Zeppelin' is registered" in str(unknown)


def test_who_may_load_nothing_there_is_told_that_alone_whatever_else_is_wrong():
    net = yard()
    wrong = {"marking": {"Attic": [], "Shelf": ["x"]}}  # it leaves out its parameters, switches and stepping rules too
    refusal = refused(lambda: Questions.ask("guard", "Pick", lambda: NetJson.load_into(net, wrong)))
    assert kinds(refusal) == ["ReadOnlyError"]

    met: list[Exception] = []

    def load(crate: Crate) -> None:
        met.append(refused(lambda: NetJson.load_into(crate.bin, wrong)))

    around = NetOperations.build([
        Place("Crates", Crate, [Crate(name="a", bin=lamp())], nested=True, stepping="passive"),
        Transition("Open", load, inputs=[Arcs.take("crate", "Crates")]),
    ])
    firing = asyncio.run(NetOperations.fire(around, "Open", wait=True))
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    assert [kinds(each) for each in met] == [["HeldByFiringError"]] and met[0].holder == "caller"  # type: ignore[attr-defined]


# --- what is given --------------------------------------------------------------------------------------


@pytest.mark.parametrize("saved, words", [
    (7, "a saved net is an object with marking, params, switched_on, stepping and counts, not int"),
    ({"marking": []}, "a marking is an object of place name to list of tokens, not list"),
    ({"marking": {"Shelf": 5}}, "the tokens of 'Shelf' must be a list, not int"),
    ({"marking": {"North": {}}}, "the entry of subnet place 'North' is a list of one, its subnet in its saved form"),
    ({"marking": {"North": [{}, {}]}}, "the entry of subnet place 'North' is a list of one, its subnet in its saved form"),
    ({"marking": {"North": [bay_form({"Rack": 5})]}}, "in subnet place 'North': the tokens of 'Rack' must be a list, not int"),
    ({"template": 5}, "a saved net names the template that rebuilds it"),
    ({"marking": {"North": [{**bay_form({}), "template": ["Bay"]}]}}, "a saved net names the template that rebuilds it"),
    ({"params": []}, "params must be an object"),
    ({"switched_on": []}, "switched_on must be an object of transition name to boolean"),
    ({"stepping": []},
     'stepping must be an object of place name to "inner_first", "take_turns", "outer_first" or "passive"'),
    ({"counts": []}, 'counts must be an object of transition name to {"landed": n, "failed": n}'),
    ({"counts": {"Pick": 3}}, 'counts must be an object of transition name to {"landed": n, "failed": n}, not 3 for \'Pick\''),
])
def test_a_malformed_part_is_told_beside_what_else_is_wrong(saved, words):
    net = yard()
    fire(net, "Pick")
    form = saved if not isinstance(saved, dict) else {**yard_form({}), **saved}
    if isinstance(saved, dict) and isinstance(saved.get("marking"), dict):
        form["marking"] = with_subnets(net, saved["marking"])
    refusal = refused(lambda: NetJson.load_into(net, form))
    assert isinstance(refusal, MalformedSaveError) and isinstance(refusal, TypeError) and isinstance(refusal, ValueError)
    assert kinds(refusal) == ["MalformedSaveError", "HeldByFiringError"]
    assert str(refusal).endswith("; also, firing 1 of its transition 'Pick' is reserved")
    refusal.also = ()
    assert words.removeprefix("in subnet place 'North': ") in str(refusal)


@pytest.mark.parametrize("template", [5, True, [], {"Bay": 1}], ids=repr)
@pytest.mark.parametrize("make", [bay, lambda: NetOperations.build([Place("Rack", int, [1])])], ids=["a template's", "by code"])
def test_a_template_that_is_no_text_is_malformed_whether_a_template_built_the_net_or_not(make, template):
    """And it is told with what else is wrong, since the form may be of no other template."""
    net = make()
    form = {**NetJson.save(net), "template": template, "marking": {"Rack": ["x"]}, "stepping": 3}
    refusal = refused(lambda: NetJson.load_into(net, form))
    assert [getattr(each, "what", None) for each in told(refusal)] == ["template", None, "stepping"]
    assert kinds(refusal) == ["MalformedSaveError", "TypeMismatchError", "MalformedSaveError"]
    assert net.place("Rack").tokens == [1]


def test_a_failed_firing_names_a_malformed_form_s_error():
    """A transition function that restores a net from a form of its own."""
    net = NetOperations.build([
        Place("Forms", dict, [bay_form({}, counts=3)]),
        Transition("Unpack", lambda form: NetJson.restore(form) and None, inputs=[Arcs.take("form", "Forms")], inline=True),
    ])
    firing = asyncio.run(NetOperations.fire(net, "Unpack"))
    assert firing is not None and isinstance(firing.outcome.error.__cause__, MalformedSaveError)
    assert type(firing.outcome.error.__cause__).__name__ == "MalformedSaveError"


def test_the_malformed_parts_of_a_form_are_told_each_after_what_is_given():
    refusal = refused(lambda: NetJson.load_into(yard(), {
        "marking": with_subnets(yard(), {"Shelf": 5}), "params": 1, "switched_on": {"Pick": 1, "Open": 0, "Call": True},
        "stepping": {"North": "passive", "Crates": 0, "South": None}, "counts": {"Pick": {}, "Open": {}},
        "highest_firing": "x",
    }))
    assert [each.what for each in told(refusal)] == [
        "Shelf", "params", "switched_on", "switched_on", "stepping", "stepping", "counts", "counts",
        "highest_firing",
    ]


def test_the_error_that_a_token_or_a_key_met_is_its_reasons_cause():
    refusal = refused(lambda: yard().import_marking({"Shelf": ["x", -1]}))
    assert [str(each.__cause__) for each in told(refusal)] == ["expected an integer, got \"x\"", "no weight"]
    assert refusal.expected is int and refusal.found is str


def test_malformed_switches_stepping_rules_and_counts_are_three_reasons_in_the_words_each_the_first_three_of_many():
    names = [f"Pick {number}" for number in range(4)]
    net = NetOperations.build([
        Place("In", int), *(Transition(name, lambda n: None, inputs=[Arcs.take("n", "In")]) for name in names),
        *(Place(f"Bins {number}", Net, nested=True) for number in range(4)),
    ])
    stepping = {f"Bins {number}": "no" for number in range(4)}
    saved = {"marking": {}, "params": {}, "switched_on": dict.fromkeys(names, "no"), "stepping": stepping, "counts": dict.fromkeys(names, 1)}
    said = str(refused(lambda: NetJson.load_into(net, saved))).split("; also, ")
    assert [each.split(" must")[0].split()[-1] for each in said] == ["switched_on"] * 3 + ["stepping"] * 3 + ["counts"] * 3
    assert said[2].endswith("\"no\" for 'Pick 2', and 1 more") and said[5].endswith("\"no\" for 'Bins 2', and 1 more")
    assert said[8].endswith("1 for 'Pick 2', and 1 more")


def test_a_net_given_twice_is_refused_and_a_net_inside_is_told_with_all_its_own_reasons():
    shared = lamp("Shared")
    Templates.register("Shared", lambda: shared)
    try:
        crate = {"name": "a", "bin": bin_form("Shared")}
        refusal = refused(lambda: yard().import_marking({"Crates": [crate, crate], "Shelf": [1, 2, 3]}))
        assert kinds(refusal) == ["NetInTwoPlacesError", "PlaceFullError"]
    finally:
        Templates.forget("Shared")
    refusal = refused(lambda: yard().import_marking({"Crates": [
        {"name": "a", "bin": bin_form("Tight Bin", {"In": ["x"], "Slots": [1, 2, 3, 4]})},
    ]}))
    assert kinds(refusal) == ["TypeMismatchError"]
    assert "a token of 'In' does not decode" in str(refusal) and "place 'Slots' has a capacity of 3" in str(refusal)


def test_a_token_that_is_not_the_place_s_is_told_for_that_alone_whatever_it_carries():
    """Its net has a place that an arc reaches with no most, which a crate is refused for."""
    tight = bin_form("Tight Bin")
    assert kinds(refused(lambda: yard().import_marking({"Crates": [{"name": "a", "bin": tight}]}))) == ["ReachWithoutMostError"]
    assert kinds(refused(lambda: yard().import_marking({"Crates": [{"name": 5, "bin": tight}]}))) == ["TypeMismatchError"]


# --- the net's definition, the places and the firings ------------------------------------------------------


def test_a_subnet_with_no_saved_form_and_each_encapsulated_net_around_are_told_together():
    inner = NetOperations.build([
        Place("In", int), SubnetPlace("Shed", NetOperations.build([Place("Tools", int)])),
    ])
    middle = NetOperations.build([SubnetPlace("Yard", inner)], template="Middle")
    outer = NetOperations.build([SubnetPlace("Middle", middle)], template="Outer")
    refusal = refused(lambda: inner.import_marking({"In": ["x"], "Shed": [{"marking": {"Attic": []}}]}))
    assert kinds(refusal) == ["TypeMismatchError", "SubnetNotSavedError", "EncapsulatedNetError", "EncapsulatedNetError"]
    reasons = told(refusal)
    assert isinstance(reasons[1], SubnetNotSavedError) and isinstance(reasons[1], TypeError)
    assert (reasons[1].place, reasons[1].act) == ("Shed", "a load") and [each.around for each in reasons[2:]] == ["Middle", outer.template]
    assert "subnet place 'Shed' holds a net built without a template, so it has no saved form to load" in str(refusal)


def test_a_marking_below_a_minimum_loads_and_a_capacity_counts_what_is_given_alone():
    net = yard()
    net.import_marking({"Shelf": []})
    assert net.place_named("Shelf").tokens == []
    net.import_marking({"Shelf": [1, 2]})
    fire(net, "Pick")
    assert kinds(refused(lambda: net.import_marking({"Shelf": [1, 2]}))) == ["HeldByFiringError"]
    full = told(refused(lambda: net.import_marking({"Shelf": [1, 2, 3]})))
    assert [type(each) for each in full] == [PlaceFullError, HeldByFiringError]
    assert (full[0].place, full[0].capacity, full[0].act) == ("Shelf", 2, "a load")


def test_each_firing_that_holds_the_net_and_each_inside_is_a_reason_of_its_own():
    bin_ = lamp()
    net = NetOperations.build([
        Place("Crates", Crate, [Crate(name="a", bin=bin_)], nested=True, stepping="passive"), Place("Days", int, [1, 2]),
        Transition("Look", lambda crate, day: None, inputs=[Arcs.read("crate", "Crates"), Arcs.take("day", "Days")],
                   waits_for_launch=True, auto_concurrency=9),
    ], exposed=True, template="Hall")
    fire(bin_, "Work")
    fire(bin_, "Work")
    refusal = refused(lambda: net.import_marking({}))
    assert [(each.firing, each.transition, each.holder) for each in told(refusal)] == [(1, "Work", "in_flight"), (2, "Work", "in_flight")]
    assert str(refusal).endswith(
        "; also, firing 2 of transition 'Work' is reserved in net 'Bin', which token 1 at place 'Crates' carries"
    )
    fire(net, "Look")
    fire(net, "Look")
    refusal = refused(lambda: bin_.import_marking({}))
    assert [(each.firing, each.transition, each.holder) for each in told(refusal)] == [
        (1, "Look", "other"), (2, "Look", "other"), (1, "Work", "in_flight"), (2, "Work", "in_flight"),
    ]
    said = str(refusal).split("; also, ")
    assert len(said) == 4, "holding the net and going on inside it are two reasons, each told up to three times"
    assert said[0].startswith("loading a marking on net 'Bin' is refused: a firing holds the net until it lands")


def test_a_firing_that_took_a_net_out_with_its_token_is_told_and_one_waiting_in_that_net():
    bin_ = lamp()
    net = NetOperations.build([
        Place("Crates", Crate, [Crate(name="a", bin=bin_)], nested=True, stepping="passive"),
        Place("Road", Crate, nested=True, stepping="passive"),
        Transition("Go", lambda crate: crate, inputs=[Arcs.take("crate", "Crates")],
                   outputs=[Arcs.output("out", "Road", passes_on="crate")], waits_for_launch=True),
    ], exposed=True)
    fire(bin_, "Work")
    fire(net, "Go")
    refusal = refused(lambda: net.import_marking({}))
    assert [(each.transition, each.firing) for each in told(refusal)] == [("Go", 1), ("Work", 1)]
    assert str(refusal).endswith("is reserved in net 'Bin', which token 1 taken from place 'Crates' carries")


def test_a_subnet_held_at_a_port_is_told_for_each_firing():
    net = yard()
    fire(net, "Call")
    fire(net, "Call")
    refusal = refused(lambda: net.subnet("South").import_marking({"Gate": ["x"]}))
    assert kinds(refusal) == ["TypeMismatchError", "SubnetHeldError", "SubnetHeldError"]
    assert [each.firing for each in refusal.also] == [1, 2]


# --- what is asked, and how a net is named --------------------------------------------------------------------


def test_a_refused_load_asks_what_an_accepted_one_asks_and_nothing_twice():
    good = {"Shelf": [4, 5], "North": [bay_form({"Rack": [6]})], "Crates": [{"name": "a", "bin": bin_form()}]}
    net = yard()
    ASKED.clear(), BUILT.clear()
    net.import_marking(json.loads(json.dumps(good)))
    asked, built = list(ASKED), list(BUILT)
    assert sorted(asked) == [4, 5, 6] and built == ["Bin"]
    bad = {**good, "South": [bay_form({"Gate": ["x"]}, params={"heat": "hot"})]}
    ASKED.clear(), BUILT.clear()
    refused(lambda: net.import_marking(bad))
    assert (ASKED, BUILT) == (asked, built)
    ASKED.clear(), BUILT.clear()
    refused(lambda: net.import_marking({**bad, "Attic": []}), KeyError)
    assert not ASKED and not BUILT, "a name that is not there is told before anything is asked"


def test_every_reason_is_said_with_its_nets_named_as_the_caller_names_them():
    from petritype.core.net_components import _Refusals

    net = yard()
    around = NetOperations.build([SubnetPlace("Yard", net)])
    names = {net.net_id: "the yard", around.net_id: "the office"}
    crate = {"name": "a", "bin": bin_form("Tight Bin")}
    refusal = refused(lambda: net.import_marking({"Shelf": ["x"], "Crates": [crate]}))
    said = _Refusals.words(refusal, lambda each, _around: (names.get(each.net_id, "a bin"),) * 2)
    assert said is not None and "a token given carries a bin, and input arc 'crate'" in said
    assert said.split("; also, ")[2].startswith("the yard is inside the office, which is encapsulated, and loading")
    assert "Yard" not in said and "#" not in said

