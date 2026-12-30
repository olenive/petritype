"""A saved form never takes a value from the template (``rules/from-outside.md`` 13): it gives
every parameter its net declares, the switch of every transition and whether the nets are autonomous of every
place that has one, and a subnet place's entry its template and its marking too. One that
leaves any out is refused with everything it leaves out, told alone with the other names that
do not fit, and nothing changes. The same for a restore, a load into a net that lives, a subnet
place's entry, a net a token carries, and over the runner. A place left out loads empty, and a
transition left out of the counts has none."""

import copy
from typing import Any, Callable, Iterator

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, IncompleteSaveError, MalformedSaveError, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace, Templates, Transition,
    petri_net,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry


def pump(name: str) -> Transition:
    return Transition(name, lambda n: None, inputs=[Arcs.take("n", "In")])


class Crate(BaseModel):
    """A token that carries a net, a ``Kiln``."""

    kiln: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"kiln": self.kiln}


def kiln() -> Net:
    return NetOperations.build(
        [Place("In", int, port=True), pump("Fire"), pump("Cool")], params={"heat": 900, "hours": 8}, template="Kiln",
    )


def pottery() -> Net:
    return NetOperations.build([
        Place("In", int, [1]), SubnetPlace("Kiln", Templates.build("Kiln")),
        Place("Crates", Crate, nested=True, autonomous=False, port=True), pump("Throw"), pump("Glaze"),
    ], params={"clay": "red"}, template="Pottery")


def bare() -> Net:
    return NetOperations.build([Place("In", int)])


@pytest.fixture(autouse=True)
def templates() -> Iterator[None]:
    Templates.register("Kiln", kiln)
    Templates.register("Pottery", pottery)
    yield
    Templates.forget("Kiln")
    Templates.forget("Pottery")


def without(form: dict, *path: Any) -> dict:
    """``form`` copied, without what ``path`` leads to."""
    changed = copy.deepcopy(form)
    at: Any = changed
    for step in path[:-1]:
        at = at[step]
    del at[path[-1]]
    return changed


def whole() -> dict:
    return NetJson.save(pottery())


def told(load: Callable[[], Any], words: str) -> IncompleteSaveError:
    with pytest.raises(IncompleteSaveError) as raised:
        load()
    assert str(raised.value) == f"a load is refused: {words}"
    assert raised.value.act == "a load" and raised.value.also == () and isinstance(raised.value, KeyError)
    return raised.value


ENTRY = ("marking", "Kiln", 0)
SHORT = {
    "no params": (("params",), "the saved net leaves out 'params'; the saved net gives no parameter 'clay'",
                  {(): {"keys": ("params",), "params": ("clay",)}}),
    "no marking": (("marking",), "the saved net leaves out 'marking'; the saved net gives no entry for subnet place 'Kiln'",
                   {(): {"keys": ("marking",), "marking": ("Kiln",)}}),
    "no switches": (("switched_on",),
                    "the saved net leaves out 'switched_on'; the saved net gives no switch for transition 'Throw', 'Glaze'",
                    {(): {"keys": ("switched_on",), "switched_on": ("Throw", "Glaze")}}),
    "a parameter": (("params", "clay"), "the saved net gives no parameter 'clay'", {(): {"params": ("clay",)}}),
    "a switch": (("switched_on", "Glaze"), "the saved net gives no switch for transition 'Glaze'",
                 {(): {"switched_on": ("Glaze",)}}),
    "a subnet's params": ((*ENTRY, "params"),
                          "in subnet place 'Kiln': the saved net leaves out 'params'; "
                          "in subnet place 'Kiln': the saved net gives no parameter 'heat', 'hours'",
                          {("Kiln",): {"keys": ("params",), "params": ("heat", "hours")}}),
    "a subnet's switch": ((*ENTRY, "switched_on", "Fire"),
                          "in subnet place 'Kiln': the saved net gives no switch for transition 'Fire'",
                          {("Kiln",): {"switched_on": ("Fire",)}}),
    "a subnet's template": ((*ENTRY, "template"), "in subnet place 'Kiln': the saved net leaves out 'template'",
                            {("Kiln",): {"keys": ("template",)}}),
    "a subnet place": (ENTRY[:2], "the saved net gives no entry for subnet place 'Kiln'", {(): {"marking": ("Kiln",)}}),
    "a subnet's marking": ((*ENTRY, "marking"), "in subnet place 'Kiln': the saved net leaves out 'marking'",
                           {("Kiln",): {"keys": ("marking",)}}),
}


@pytest.mark.parametrize("path, words, missing", SHORT.values(), ids=SHORT)
def test_a_form_that_leaves_something_out_is_refused_and_changes_nothing(path, words, missing):
    form = without(whole(), *path)
    net = pottery()
    for load in (lambda: NetJson.load_into(net, form), lambda: NetJson.restore(form)):
        assert told(load, words).missing == missing
    with pytest.raises(ValueError) as raised:
        Net.model_validate(form)  # with no marking, it is not taken for a saved form
    assert path == ("marking",) or f"not a saved net: a load is refused: {words}" in str(raised.value)
    assert NetJson.save(net) == whole()
    if path[:2] == ENTRY[:2] and path != ENTRY[:2]:
        assert told(lambda: net.import_marking(form["marking"]), words).missing == missing, "a marking holds its subnets' forms"


def test_everything_left_out_at_every_depth_is_told_after_the_names_that_are_not_there():
    form = whole()
    form["marking"]["Kiln"] = [{"params": {"heat": 900, "size": 2}}]
    form["marking"]["Attic"] = form["marking"]["Crates"] = ["never read"]
    form["switched_on"] = {"Throw": True, "Dry": True}
    del form["params"]
    form["extra"] = 1
    refusal = told(
        lambda: NetJson.load_into(pottery(), form),
        "a saved net has no key 'extra'; the net has no transition 'Dry'; the net has no place 'Attic'; "
        "in subnet place 'Kiln': the net declares no parameter 'size'; "
        "the saved net leaves out 'params'; the saved net gives no parameter 'clay'; "
        "the saved net gives no switch for transition 'Glaze'; "
        "in subnet place 'Kiln': the saved net leaves out 'template', 'marking', 'switched_on', 'autonomous'; "
        "in subnet place 'Kiln': the saved net gives no parameter 'hours'; "
        "in subnet place 'Kiln': the saved net gives no switch for transition 'Fire', 'Cool'",
    )
    assert refusal.missing == {
        (): {"keys": ("params",), "params": ("clay",), "switched_on": ("Glaze",)},
        ("Kiln",): {"keys": ("template", "marking", "switched_on", "autonomous"), "params": ("hours",), "switched_on": ("Fire", "Cool")},
    }


def test_a_form_of_another_template_is_told_with_what_is_left_out_elsewhere_and_its_own_keys():
    form = whole()
    form["marking"]["Kiln"] = [{"template": "Oven", "marking": {}, "params": {}}]
    del form["params"]["clay"]
    told(
        lambda: NetJson.load_into(pottery(), form),
        "in subnet place 'Kiln': the saved net is a 'Oven', this net a 'Kiln'; the saved net gives no parameter 'clay'; "
        "in subnet place 'Kiln': the saved net leaves out 'switched_on', 'autonomous'",
    )


def test_many_left_out_are_three_in_the_words_and_all_in_the_fields():
    names = tuple(f"Pump {number}" for number in range(5))
    net = NetOperations.build([Place("In", int), *map(pump, names)], params=dict.fromkeys("abcd", 1))
    refusal = told(
        lambda: NetJson.load_into(net, {"marking": {}, "params": {}, "switched_on": {}, "autonomous": {}}),
        "the saved net gives no parameter 'a', 'b', 'c', and 1 more; "
        "the saved net gives no switch for transition 'Pump 0', 'Pump 1', 'Pump 2', and 2 more",
    )
    assert refusal.missing == {(): {"params": tuple("abcd"), "switched_on": names}}


def test_a_net_that_declares_nothing_still_gives_every_key():
    told(lambda: NetJson.load_into(bare(), {}), "the saved net leaves out 'marking', 'params', 'switched_on', 'autonomous'")
    told(lambda: NetJson.load_into(bare(), {"marking": {}}), "the saved net leaves out 'params', 'switched_on', 'autonomous'")
    NetJson.load_into(bare(), {"marking": {}, "params": {}, "switched_on": {}, "autonomous": {}})


def test_a_part_that_is_malformed_is_told_as_malformed_and_not_as_left_out():
    for part in ("params", "switched_on", "autonomous"):
        with pytest.raises(MalformedSaveError, match=f"{part} must be an object"):
            NetJson.load_into(pottery(), {**whole(), part: None})


def test_an_entry_whose_template_is_nothing_leaves_it_out():
    form = whole()
    form["marking"]["Kiln"][0]["template"] = None
    told(lambda: NetJson.load_into(pottery(), form), "in subnet place 'Kiln': the saved net leaves out 'template'")


def test_a_subnet_place_left_out_at_any_depth_is_told_with_the_rest():
    Templates.register("Yard", lambda: NetOperations.build([
        SubnetPlace("Pottery", Templates.build("Pottery")), SubnetPlace("Shed", Templates.build("Kiln")),
    ], template="Yard"))
    try:
        form = NetJson.save(Templates.build("Yard"))
        del form["marking"]["Shed"], form["marking"]["Pottery"][0]["marking"]["Kiln"], form["params"]
        refusal = told(
            lambda: NetJson.restore(form),
            "the saved net leaves out 'params'; the saved net gives no entry for subnet place 'Shed'; "
            "in subnet place 'Pottery': the saved net gives no entry for subnet place 'Kiln'",
        )
        assert refusal.missing == {(): {"keys": ("params",), "marking": ("Shed",)}, ("Pottery",): {"marking": ("Kiln",)}}
        entry = {"Pottery": form["marking"]["Pottery"]}
        told(lambda: Templates.build("Yard").import_marking(entry),
             "in subnet place 'Pottery': the saved net gives no entry for subnet place 'Kiln'")
    finally:
        Templates.forget("Yard")


def test_a_subnet_place_left_out_of_a_marking_alone_is_emptied_and_keeps_its_parameters_and_switches():
    net = NetOperations.build([SubnetPlace("Kiln", Templates.build("Kiln"))], exposed=True)
    inside = net.subnet("Kiln")
    assert inside is not None
    inside.import_marking({"In": [7]})
    NestedNets.set_param(inside, "heat", 5)
    NetOperations.switch_off(inside, "Cool")
    net.import_marking({})
    assert inside.place("In").tokens == []
    assert inside.params == {"heat": 5, "hours": 8} and inside.switched_off == {"Cool"}


def test_a_whole_form_loads_and_so_does_one_without_counts_or_a_place():
    assert NetJson.save(NetJson.restore(whole())) == whole()
    form = whole()
    del form["counts"], form["marking"]["In"], form["marking"]["Kiln"][0]["counts"], form["marking"]["Kiln"][0]["marking"]["In"]
    restored = NetJson.restore(form)
    assert restored.place("In").tokens == [] and NetJson.save(restored)["counts"] == {}
    net = pottery()
    net.import_marking({})
    assert net.place("In").tokens == [] and net.params == {"clay": "red"}, "a marking alone gives no parameter and no switch"


def test_a_net_a_token_carries_is_refused_and_tells_what_it_leaves_out():
    for path, words, _missing in (each for name, each in SHORT.items() if "subnet" not in name and name != "no marking"):
        path = tuple({"clay": "heat", "Glaze": "Cool"}.get(step, step) for step in path)
        words = words.replace("'clay'", "'heat'" if path[-1] == "heat" else "'heat', 'hours'")
        words = words.replace("'Throw', 'Glaze'", "'Fire', 'Cool'").replace("'Glaze'", "'Cool'")
        crate = {"kiln": without(NetJson.save(kiln()), *path)}
        net = pottery()
        with pytest.raises(ValueError) as raised:
            net.import_marking({"Crates": [crate]})
        assert f"not a saved net: a load is refused: {words}" in str(raised.value)
        assert net.place("In").tokens == [1]


@pytest.mark.asyncio
async def test_an_inject_of_a_token_whose_net_leaves_something_out_is_invalid_token():
    @petri_net(name="works")
    def works() -> Net:
        return pottery()

    owner, lines = Owner(Registry.from_factories([works])), []

    async def send(method: str, **params: Any) -> dict:
        lines.append(method)
        return (await owner.handle({"id": str(len(lines)), "method": method, "params": params})).lines[-1]

    await send("load", net="works")
    form = NetJson.save(kiln())
    short = {**without(form, "params", "hours"), "switched_on": {"Fire": True, "Bake": True}}
    refused = (await send("inject", place="Crates", token={"kiln": short}))["error"]
    assert refused["code"] == "invalid_token"
    assert (
        "the net has no transition 'Bake'; the saved net gives no parameter 'hours'; "
        "the saved net gives no switch for transition 'Cool'"
    ) in refused["message"]
    refused = (await send("inject", place="Crates", token={"kiln": {"template": "Kiln", "marking": {}}}))["error"]
    assert refused["code"] == "invalid_token" and "leaves out 'params', 'switched_on', 'autonomous'" in refused["message"]
    assert (await send("inject", place="Crates", token={"kiln": form}))["result"]["status"] == "injected"


def test_the_schema_of_a_net_asks_for_what_a_load_does():
    assert Net.model_json_schema()["required"] == ["marking", "params", "switched_on", "autonomous"]
