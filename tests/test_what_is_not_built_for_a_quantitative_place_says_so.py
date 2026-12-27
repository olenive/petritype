"""Sending a net with a quantitative place over the wire is not built yet, and the protocol
runner says so, naming the place, rather than leave the place's number out: also where it is
in a subnet, or in a net a token carries. Saving, loading and copying one are
(``test_a_net_with_a_quantitative_place_is_saved_and_duplicated``)."""

import asyncio

import pytest

from petritype import Arcs, Net, NetJson, NetOperations, Place, QuantitativePlace, SubnetPlace, Templates, Transition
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


OWN, INSIDE = "'Keg', 'Till'", "'Keg' of subnet place 'Cellar', 'Till' of subnet place 'Cellar'"
SENDING = "sending over the wire"


@pytest.mark.parametrize("build, places", [(cellar, OWN), (tavern, INSIDE)])
def test_the_whole_net_is_refused(build, places):
    with pytest.raises(NotImplementedError) as refused:
        Topologies.ensure_each_is_sent(build())
    assert str(refused.value) == words(SENDING, places)


def test_a_place_deeper_down_is_named_by_its_way_there():
    street = NetOperations.build([SubnetPlace("Tavern", tavern())])
    with pytest.raises(NotImplementedError, match="this one has 'Keg' of subnet place 'Cellar' of subnet place 'Tavern', "):
        Topologies.ensure_each_is_sent(street)


def test_a_net_without_one_is_sent_as_ever():
    net = NetOperations.build([Place("Orders", str, ["ale"])])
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


def test_an_inject_of_a_token_that_carries_one_is_refused_and_nothing_enters():
    def street() -> Net:
        return NetOperations.build([Place("Cellars", Net, nested=True, port=True)])

    async def inject() -> list:
        harness = Harness(street)
        await harness.send("load", {"net": "street"})
        return [await harness.send(*request) for request in (
            ("inject", {"place": "Cellars", "token": NetJson.save(Templates.build(TEMPLATE))}), ("get_state", {}),
        )]

    injected, read = asyncio.run(inject())
    [answer] = injected
    assert answer["error"]["code"] == "invalid_token" and words(SENDING, OWN) in answer["error"]["message"]
    assert read[0]["result"]["marking_stamp"] == 0, "nothing entered"
