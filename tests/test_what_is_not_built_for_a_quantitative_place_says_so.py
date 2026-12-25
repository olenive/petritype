"""Saving, loading, copying, pickling and sending a net with a quantitative place are not
built yet, and each says so, naming the place, rather than leave the place's number out:
also where it is in a subnet, or in a net a token carries."""

import asyncio
import copy
import pickle

import pytest

from petritype import (
    Arcs, NestedNets, Net, NetJson, NetOperations, Place, QuantitativePlace, SubnetPlace, Templates, Transition,
)
from petritype.runner.translate import Topologies
from tests.test_runner_owner import Harness

TEMPLATE = "a cellar with a keg"


@pytest.fixture(autouse=True)
def template():
    Templates.register(TEMPLATE, cellar)
    yield
    Templates.forget(TEMPLATE)


def cellar() -> Net:
    return NetOperations.build([
        Place("Orders", str, ["ale"]), QuantitativePlace("Keg", "real", 1.5), QuantitativePlace("Till", "whole", 20),
    ])


def tavern() -> Net:
    return NetOperations.build([Place("Orders", str), SubnetPlace("Cellar", Templates.build(TEMPLATE))])


def carrier() -> Net:
    return NetOperations.build([Place("Cellars", Net, [Templates.build(TEMPLATE)], nested=True)])


def words(act: str, places: str) -> str:
    return (
        f"{act} is not built yet for a net with a quantitative place, whose number would be left out: this one has "
        f"{places}"
    )


FORM = {"template": TEMPLATE, "marking": {"Orders": ["ale"]}, "params": {}, "switched_on": {}}
OWN, INSIDE = "'Keg', 'Till'", "'Keg' of subnet place 'Cellar', 'Till' of subnet place 'Cellar'"
ACTS = [
    (NetJson.save, "saving"),
    (NetJson.export_marking, "saving the marking"),
    (lambda net: net.export_marking(), "saving the marking"),
    (lambda net: NetJson.load_into(net, FORM), "loading a saved form"),
    (lambda net: NetJson.import_marking(net, {}), "loading a marking"),
    (lambda net: net.import_marking({}), "loading a marking"),
    (copy.deepcopy, "copying"),
    (copy.copy, "copying"),
    (lambda net: net.model_copy(), "copying"),
    (NestedNets.duplicate, "copying"),
    (pickle.dumps, "pickling"),
    (Topologies.of, "sending over the wire"),
]


@pytest.mark.parametrize("build, places", [(cellar, OWN), (tavern, INSIDE)])
@pytest.mark.parametrize("act, said", ACTS)
def test_each_act_on_the_whole_net_is_refused(build, places, act, said):
    net = build()
    before = list(net.place("Orders").tokens)
    with pytest.raises(NotImplementedError) as refused:
        act(net)
    assert str(refused.value) == words(said, places)
    assert list(net.place("Orders").tokens) == before


def test_a_place_deeper_down_is_named_by_its_way_there():
    street = NetOperations.build([SubnetPlace("Tavern", tavern())])
    with pytest.raises(NotImplementedError, match="this one has 'Keg' of subnet place 'Cellar' of subnet place 'Tavern', "):
        NetJson.save(street)


def test_a_restore_of_a_form_whose_template_has_one_is_refused():
    with pytest.raises(NotImplementedError) as refused:
        NetJson.restore(FORM)
    assert str(refused.value) == words("loading a saved form", OWN)


@pytest.mark.parametrize("act, said", [
    (NetJson.save, "saving"), (copy.deepcopy, "copying"), (pickle.dumps, "pickling"),
])
def test_a_net_a_token_carries_is_refused_with_the_net_that_holds_it(act, said):
    with pytest.raises(Exception) as refused:
        act(carrier())
    assert words(said, OWN) in str(refused.value)


def test_a_net_dumped_as_json_is_refused():
    with pytest.raises(Exception) as refused:
        cellar().model_dump_json()
    assert words("saving", OWN) in str(refused.value)


def test_a_net_without_one_is_saved_loaded_and_copied_as_ever():
    net = NetOperations.build([Place("Orders", str, ["ale"])])
    assert NetJson.export_marking(copy.deepcopy(net)) == {"Orders": ["ale"]}
    assert len(Topologies.of(net).places) == 1


@pytest.mark.parametrize("build, places", [(cellar, OWN), (tavern, INSIDE), (carrier, OWN)])
def test_the_runner_refuses_to_load_it(build, places):
    async def load() -> list:
        harness = Harness(build)
        return await harness.send("load", {"net": build.__name__})

    [error] = [line["error"] for line in asyncio.run(load()) if "error" in line]
    assert error["code"] == "load_failed"
    assert error["message"] == f"NotImplementedError: {words('sending over the wire', places)}"


def test_a_net_that_arrives_as_the_runner_s_net_runs_is_refused_too():
    def dig(order: str) -> Net:
        return cellar()

    def street() -> Net:
        return NetOperations.build([
            Place("Orders", str, ["dig"]), Place("Cellars", Net, nested=True),
            Transition("Dig", dig, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("cellar", "Cellars")], inline=True),
        ])

    async def fire() -> list:
        harness = Harness(street)
        await harness.send("load", {"net": "street"})
        return [await harness.send(*request) for request in (
            ("fire", {"transition": "Dig"}), ("get_state", {"path": [{"place": "Cellars", "token": "2", "net": ""}]}),
        )]

    for answered in asyncio.run(fire()):
        [error] = [line["error"] for line in answered if "error" in line]
        assert words("sending over the wire", OWN) in error["message"]
