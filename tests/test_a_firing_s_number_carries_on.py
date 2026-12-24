"""A firing's number is a count: a restored net, a duplicate, a deep copy and a net loaded by
``pickle`` each number their next firing one more than the landed and failed firings their
counts record, summed over the net's transitions, each net inside by its own counts
(``rules/from-outside.md`` 12, 15). A firing reserved, in flight or between tries as the save
was made was never made, so its number is given again. A net a save is loaded into goes on from the
larger of its own next number and that sum's. A net built in place of another, as
the runner builds one at a reset, goes on where the other stopped."""

import asyncio
import copy
import json
import pickle
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, FiringCounts, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace, Templates, Transition,
    petri_net,
)
from petritype.core.net_components import FiringIds
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from saved_form_helpers import saved_form


def sold(jar: int) -> int:
    if jar < 0:
        raise ValueError("cracked")
    return jar


def weighed(jar: int) -> int:
    return jar


def ticks(day: int) -> None:
    return None


def shop() -> Net:
    """``Sell`` sells a jar and fails on a cracked one; ``Weigh`` waits for its launch."""
    return NetOperations.build([
        Place("Shelf", int, [1, 2, 3, -4, 5]), Place("Sold", int), Place("Weighed", int),
        Transition("Sell", sold, inputs=[Arcs.take("jar", "Shelf")], outputs=[Arcs.output("sold", "Sold")], inline=True),
        Transition("Weigh", weighed, inputs=[Arcs.take("jar", "Sold")], outputs=[Arcs.output("out", "Weighed")],
                   waits_for_launch=True, inline=True, auto_concurrency=3),
    ])


def stirred() -> Net:
    """A shop whose factory sold two jars as it built it."""
    built = shop()
    assert [fired(built, "Sell"), fired(built, "Sell")] == [1, 2]
    return built


def street() -> Net:
    """A shop as a subnet and another in a token, beside ``Tick``."""
    return NetOperations.build([
        SubnetPlace("Corner", Templates.build("Numbered Shop")),
        Place("Shops", Net, [Templates.build("Numbered Shop")], nested=True, stepping="passive"),
        Place("Days", int, [1, 2, 3]), Transition("Tick", ticks, inputs=[Arcs.take("day", "Days")], inline=True),
    ])


TEMPLATES = {"Numbered Shop": shop, "Numbered Stirred Shop": stirred, "Numbered Street": street}


@pytest.fixture(autouse=True)
def templates():
    for name, factory in TEMPLATES.items():
        Templates.register(name, factory)
    yield
    for name in TEMPLATES:
        Templates.forget(name)


def fired(net: Net, transition: str) -> int:
    """The number of a firing of ``transition``, landed, failed or reserved."""
    firing = asyncio.run(NetOperations.fire(net, transition))
    assert firing is not None
    return firing.id


def restored(net: Net) -> Net:
    return NetJson.restore(json.loads(json.dumps(NetJson.save(net))))


COPIES: dict[str, Callable[[Net], Net]] = {
    "a restore": restored, "a duplicate": NestedNets.duplicate, "a deep copy": copy.deepcopy, "a copy": copy.copy,
    "a model copy": lambda net: net.model_copy(), "a pickle": lambda net: pickle.loads(pickle.dumps(net)),
}
every_copy = pytest.mark.parametrize("copied", COPIES.values(), ids=COPIES)


@every_copy
def test_the_next_number_is_one_more_than_the_landed_and_the_failed(copied: Callable[[Net], Net]):
    """Three sold, one weighed and one that failed: the next is 6."""
    net = Templates.build("Numbered Shop")
    assert [fired(net, "Sell") for _ in range(3)] == [1, 2, 3] and fired(net, "Weigh") == 4
    asyncio.run(NetOperations.launch(net, "Weigh"))
    assert fired(net, "Sell") == 5
    counts = FiringCounts.of_net(net)
    assert (counts.landed, counts.failed) == (4, 1)
    twin = copied(net)
    assert [fired(twin, "Weigh"), fired(twin, "Weigh")] == [6, 7]
    assert fired(net, "Weigh") == 6, "the net copied goes on as it was"
    assert fired(copied(twin), "Weigh") == 6, "those reserved in it were never made in a copy of it"


@every_copy
def test_a_net_that_never_fired_begins_at_one(copied: Callable[[Net], Net]):
    assert fired(copied(Templates.build("Numbered Shop")), "Sell") == 1


@every_copy
def test_a_reservation_was_never_made_so_its_number_is_given_again(copied: Callable[[Net], Net]):
    net = Templates.build("Numbered Shop")
    assert [fired(net, "Sell"), fired(net, "Weigh"), fired(net, "Sell")] == [1, 2, 3], "2 waits for its launch"
    assert fired(copied(net), "Weigh") == 3


def test_a_restore_does_not_count_what_its_template_s_factory_fired():
    """The factory left the counter at 3; the save records the two it sold and one more."""
    net = Templates.build("Numbered Stirred Shop")
    fresh = NetJson.save(net)
    assert fired(net, "Weigh") == 3
    asyncio.run(NetOperations.launch(net, "Weigh"))
    assert fired(restored(net), "Weigh") == 4
    fresh["counts"] = {}
    assert fired(NetJson.restore(fresh), "Weigh") == 1, "a save that records none begins at one"


@every_copy
def test_each_net_inside_goes_by_its_own_counts(copied: Callable[[Net], Net]):
    net = Templates.build("Numbered Street")
    corner, in_a_token = net.subnet("Corner"), net.place("Shops").tokens[0]
    assert corner is not None
    assert fired(net, "Tick") == 1 and [fired(corner, "Sell"), fired(corner, "Sell")] == [1, 2]
    assert [fired(in_a_token, "Sell") for _ in range(3)] == [1, 2, 3]
    twin = copied(net)
    twin_corner = twin.subnet("Corner")
    assert twin_corner is not None
    assert [fired(twin, "Tick"), fired(twin_corner, "Weigh"), fired(twin.place("Shops").tokens[0], "Weigh")] == [2, 3, 4]


def test_no_number_is_given_twice_by_a_restored_net():
    net = Templates.build("Numbered Shop")
    for _ in range(3):
        fired(net, "Sell")
    twin = restored(net)
    given = [fired(twin, "Weigh"), fired(twin, "Sell"), fired(twin, "Weigh"), fired(twin, "Sell")]
    assert given == [4, 5, 6, 7]


# --- a load into a net that lives ------------------------------------------------------------------------


@pytest.mark.parametrize("before, landed, failed, next_number", [(0, 20, 0, 21), (3, 1, 0, 4), (3, 2, 1, 4), (2, 1, 2, 4), (1, 0, 0, 2)])
def test_a_net_loaded_into_goes_on_from_the_larger(before: int, landed: int, failed: int, next_number: int):
    """Of its own next number and one more than the landed and the failed it loads."""
    net = Templates.build("Numbered Shop")
    for _ in range(before):
        fired(net, "Sell")
    saved = saved_form(net, {"Shelf": [1, 2]}, counts={"Sell": {"landed": landed, "failed": failed}})
    assert fired(NetJson.load_into(net, saved), "Sell") == next_number


def test_the_loaded_counts_are_summed_over_the_transitions_and_a_marking_alone_moves_no_number():
    net = Templates.build("Numbered Shop")
    counts = {"Sell": {"landed": 4, "failed": 1}, "Weigh": {"landed": 2, "failed": 0}}
    NetJson.load_into(net, saved_form(net, {"Shelf": [1]}, counts=counts))
    assert fired(net, "Sell") == 8
    net.import_marking({"Shelf": [1]})
    assert fired(net, "Sell") == 9


def test_each_net_inside_a_net_loaded_into_goes_on_by_its_own():
    """The subnet that lives by the larger, one the marking leaves out as it was, and the
    net a loaded token carries, a new net, by the counts of its save."""
    net = Templates.build("Numbered Street")
    corner = net.subnet("Corner")
    assert corner is not None and [fired(corner, "Sell"), fired(corner, "Sell")] == [1, 2]

    def loaded(corner_landed: int) -> dict:
        shop_saved = saved_form(corner, {"Shelf": [1, 2]})
        return saved_form(net, counts={"Tick": {"landed": 5, "failed": 0}}, marking={
            "Days": [1], "Corner": [{**shop_saved, "counts": {"Sell": {"landed": corner_landed, "failed": 0}}}],
            "Shops": [{**shop_saved, "counts": {"Sell": {"landed": 8, "failed": 1}}}],
        })

    NetJson.load_into(net, loaded(1))
    assert [fired(net, "Tick"), fired(corner, "Sell"), fired(net.place("Shops").tokens[0], "Sell")] == [6, 3, 10]
    NetJson.load_into(net, loaded(6))
    assert [fired(net, "Tick"), fired(corner, "Sell")] == [7, 7]
    NetJson.load_into(net, saved_form(net, {}))
    assert corner._next_firing_id == 8, "left out, its counts and its number stay"


def test_a_refused_load_moves_no_number():
    net = Templates.build("Numbered Shop")
    with pytest.raises(ValueError):
        NetJson.load_into(net, saved_form(net, {"Shelf": ["x"]}, counts={"Sell": {"landed": 9, "failed": 0}}))
    assert fired(net, "Sell") == 1


# --- a reset ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("before, built, next_number", [(3, 1, 4), (1, 3, 4), (0, 0, 1)])
def test_a_net_built_in_place_of_another_goes_on_from_the_larger(before: int, built: int, next_number: int):
    """The factory may have fired more than the net it replaces."""
    old, new = Templates.build("Numbered Shop"), Templates.build("Numbered Shop")
    for net, times in ((old, before), (new, built)):
        for _ in range(times):
            fired(net, "Sell")
    FiringIds.carry_over(old, new)
    assert fired(new, "Sell") == next_number


@pytest.mark.asyncio
async def test_the_runner_goes_on_after_a_reset_and_a_loaded_restored_net_by_its_counts():
    saved = NetJson.save(Templates.build("Numbered Shop"))
    saved["counts"] = {"Sell": {"landed": 6, "failed": 1}}

    @petri_net(name="market")
    def market() -> Net:
        return NetJson.restore(saved)

    owner = Owner(Registry.from_factories([market]))

    async def numbers(method: str, **params: Any) -> list[int]:
        out = await owner.handle({"id": "1", "method": method, "params": params})
        lines, launches = list(out.lines), list(out.launches)
        while launches:
            out = await owner.completed(await launches.pop(0).coroutine)
            lines += out.lines
            launches += out.launches
        return [line["params"]["firing"] for line in lines if line.get("method") == "launched"]

    await numbers("load", net="market")
    assert await numbers("fire", transition="Sell", wait=True) == [8]
    await numbers("reset")
    assert await numbers("fire", transition="Sell", wait=True) == [9], "the larger of the two"
