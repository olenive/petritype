"""No number names two firings of a net (``rules/firing.md`` 6). A save keeps the highest
number its net has given, each net inside by its own, and a restored net, a duplicate, a deep
copy and a net loaded by ``pickle`` number their next firing one more than that
(``rules/from-outside.md`` 12, 15). A firing reserved, in flight or between tries as the save
was made is not in them, and its number is never given again. A net a save is loaded into goes
on from the larger of its own next number and one more than the save's. A form that keeps no
such number, written by hand or by an older version, goes by the landed and failed firings its
counts record, summed over the net's transitions. A net built in place of another, as
the runner builds one at a reset, goes on where the other stopped."""

import asyncio
import copy
import datetime
import functools
import json
import pickle
import re
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Counts, FiringCounts, MalformedSaveError, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace, Templates,
    Timings, Transition, TypeMismatchError, petri_net,
)
from petritype.core.net_components import FiringIds
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from firing_helpers import land_in_flight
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


AIRED = threading.Event()  # what ``Air`` waits for, cleared by the test that uses it


def wet(jar: int) -> int:
    raise ValueError("wet")


def aired(jar: int) -> int:
    assert AIRED.wait(5)
    return jar


def rack() -> Net:
    """``Wipe`` fails, and is tried again an hour later; ``Air`` is in flight until told."""
    dry = [Arcs.output("dry", "Dry")]
    return NetOperations.build([
        Place("Wet", int, [1, 2, 3]), Place("Dry", int),
        Transition("Wipe", wet, inputs=[Arcs.take("jar", "Wet")], outputs=dry, inline=True, tries=2,
                   wait_between_tries=Timings.after(datetime.timedelta(hours=1))),
        Transition("Air", aired, inputs=[Arcs.take("jar", "Wet")], outputs=dry, auto_concurrency=2),
    ])


TEMPLATES = {"Numbered Rack": rack, "Numbered Shop": shop, "Numbered Stirred Shop": stirred, "Numbered Street": street}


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
    assert fired(copied(twin), "Weigh") == 8, "6 and 7 are not in a copy of it, and are not given again"


@every_copy
def test_a_net_that_never_fired_begins_at_one(copied: Callable[[Net], Net]):
    assert fired(copied(Templates.build("Numbered Shop")), "Sell") == 1


@every_copy
def test_a_reservation_is_not_in_a_copy_and_its_number_is_never_given_again(copied: Callable[[Net], Net]):
    """1 landed, 2 waits for its launch, 3 landed: the next is 4, and the counts are of the
    two that landed."""
    net = Templates.build("Numbered Shop")
    assert [fired(net, "Sell"), fired(net, "Weigh"), fired(net, "Sell")] == [1, 2, 3], "2 waits for its launch"
    twin = copied(net)
    assert FiringCounts.of_net(twin) == Counts(reserved=2, launched=2, landed=2)
    assert fired(twin, "Weigh") == 4


@every_copy
def test_the_last_number_given_is_kept_where_its_firing_has_not_ended(copied: Callable[[Net], Net]):
    """The highest is the reservation's own."""
    net = Templates.build("Numbered Shop")
    assert [fired(net, "Sell"), fired(net, "Weigh")] == [1, 2]
    assert fired(copied(net), "Weigh") == 3


@every_copy
def test_the_number_of_a_firing_in_flight_or_between_tries_is_never_given_again(copied: Callable[[Net], Net]):
    """1 failed its first try and waits for the next; 2 is in flight as the net is copied."""
    AIRED.clear()
    try:
        net = Templates.build("Numbered Rack")

        async def copied_meanwhile() -> Net:
            assert await NetOperations.fire(net, "Wipe") is not None and await NetOperations.fire(net, "Air") is not None
            [waiting], [flying] = NetOperations.firings_between_tries(net), NetOperations.firings_in_flight(net)
            assert (waiting.firing, flying.firing) == (1, 2)
            twin = copied(net)
            AIRED.set()
            await land_in_flight(net)
            return twin

        assert fired(asyncio.run(copied_meanwhile()), "Air") == 3
    finally:
        AIRED.set()


def test_a_restore_does_not_count_what_its_template_s_factory_fired():
    """The factory sold two; the save keeps the numbers of those and of one more."""
    net = Templates.build("Numbered Stirred Shop")
    fresh = NetJson.save(net)
    assert fired(net, "Weigh") == 3
    asyncio.run(NetOperations.launch(net, "Weigh"))
    assert fired(restored(net), "Weigh") == 4
    fresh["counts"] = {}
    assert fired(NetJson.restore(fresh), "Weigh") == 3, "the numbers were given all the same"
    fresh["highest_firing"] = 0
    assert fired(NetJson.restore(fresh), "Weigh") == 1, "a save that has given none begins at one"
    del fresh["highest_firing"]
    assert fired(NetJson.restore(fresh), "Weigh") == 1, "and so does one that keeps none and counts none"


def test_a_restored_subnet_goes_by_its_save_whatever_its_template_s_factory_fired():
    Templates.register("Numbered Stirred Street", lambda: NetOperations.build([
        SubnetPlace("Corner", Templates.build("Numbered Stirred Shop")),
    ]))
    try:
        saved = NetJson.save(Templates.build("Numbered Stirred Street"))
        [corner] = saved["marking"]["Corner"]
        assert corner["highest_firing"] == 2
        corner["counts"], corner["highest_firing"] = {}, 0
        restored_corner = NetJson.restore(saved).subnet("Corner")
        assert restored_corner is not None and fired(restored_corner, "Sell") == 1
    finally:
        Templates.forget("Numbered Stirred Street")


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


@every_copy
def test_a_reservation_in_a_net_inside_is_not_in_a_copy_and_its_number_is_never_given_again(copied: Callable[[Net], Net]):
    """In a subnet and in a net a token carries: 1 landed, 2 reserved, 3 landed; the net around has fired once."""
    net = Templates.build("Numbered Street")
    corner, in_a_token = net.subnet("Corner"), net.place("Shops").tokens[0]
    assert corner is not None and fired(net, "Tick") == 1
    for each in (corner, in_a_token):
        assert [fired(each, "Sell"), fired(each, "Weigh"), fired(each, "Sell")] == [1, 2, 3]
    twin = copied(net)
    twin_corner = twin.subnet("Corner")
    assert twin_corner is not None
    assert [fired(twin, "Tick"), fired(twin_corner, "Weigh"), fired(twin.place("Shops").tokens[0], "Weigh")] == [2, 4, 4]


def test_a_save_keeps_the_highest_number_each_net_has_given():
    """Beside the counts, 0 for a net that has given none, each net inside by its own."""
    net = Templates.build("Numbered Street")
    corner = net.subnet("Corner")
    assert corner is not None
    assert [fired(corner, "Sell"), fired(corner, "Weigh")] == [1, 2]
    saved = NetJson.save(net)
    assert list(saved)[-2:] == ["counts", "highest_firing"]
    assert saved["highest_firing"] == 0
    assert saved["marking"]["Corner"][0]["highest_firing"] == 2
    assert saved["marking"]["Corner"][0]["counts"] == {"Sell": {"landed": 1, "failed": 0}}
    assert saved["marking"]["Shops"][0]["highest_firing"] == 0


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


@pytest.mark.parametrize("before, highest, next_number", [(0, 7, 8), (3, 7, 8), (3, 2, 4), (3, 3, 4), (2, 4, 5)])
def test_a_net_loaded_into_goes_on_from_the_larger_of_its_own_and_the_highest_the_save_keeps(
    before: int, highest: int, next_number: int,
):
    """The save counts one landed, whatever numbers its net had given."""
    net = Templates.build("Numbered Shop")
    for _ in range(before):
        fired(net, "Sell")
    saved = saved_form(net, {"Shelf": [1, 2]}, counts={"Sell": {"landed": 1, "failed": 0}}, highest_firing=highest)
    assert fired(NetJson.load_into(net, saved), "Sell") == next_number
    assert NetJson.save(net)["highest_firing"] == next_number, "what it saves next is the highest it has given since"


def test_a_subnet_loaded_into_goes_on_from_the_larger_by_its_own():
    net = Templates.build("Numbered Street")
    corner = net.subnet("Corner")
    assert corner is not None and [fired(corner, "Sell"), fired(corner, "Sell")] == [1, 2]
    shop_saved = saved_form(corner, {"Shelf": [1, 2]})

    def loaded(corner_highest: int) -> dict:
        return saved_form(net, highest_firing=4, marking={
            "Days": [1], "Corner": [{**shop_saved, "highest_firing": corner_highest}],
            "Shops": [{**shop_saved, "highest_firing": 9}],
        })

    NetJson.load_into(net, loaded(1))
    assert [fired(net, "Tick"), fired(corner, "Sell"), fired(net.place("Shops").tokens[0], "Sell")] == [5, 3, 10]
    NetJson.load_into(net, loaded(6))
    assert [fired(net, "Tick"), fired(corner, "Sell")] == [6, 7]


NO_NUMBER = "highest_firing must be a whole number from 0, the highest number the saved net has given a firing, not "


@pytest.mark.parametrize("given, words", [
    (-1, NO_NUMBER + "-1"), (1.5, NO_NUMBER + "1.5"), (3.0, NO_NUMBER + "3.0"), (True, NO_NUMBER + "true"),
    ("3", NO_NUMBER + '"3"'), (None, NO_NUMBER + "null"),
    (4, "highest_firing is 4, less than the 5 firings that counts says landed or failed, each of which had a number of its own"),
])
def test_a_highest_number_that_cannot_be_is_malformed(given: Any, words: str):
    """No whole number from 0, or fewer than the firings that ended: 4 landed and 1 failed."""
    net = Templates.build("Numbered Shop")
    counts = {"Sell": {"landed": 3, "failed": 1}, "Weigh": {"landed": 1, "failed": 0}}
    form = saved_form(net, {"Shelf": [1]}, counts=counts, highest_firing=given)
    for load in (functools.partial(NetJson.load_into, net), NetJson.restore):
        with pytest.raises(MalformedSaveError, match=re.escape(words)) as refused:
            load(form)
        assert refused.value.what == "highest_firing"
    form["highest_firing"] = 5
    assert fired(NetJson.restore(form), "Sell") == 6


def test_one_firing_that_ended_is_told_as_one():
    net = Templates.build("Numbered Shop")
    form = saved_form(net, {"Shelf": [1]}, counts={"Sell": {"landed": 1, "failed": 0}}, highest_firing=0)
    with pytest.raises(MalformedSaveError) as refused:
        NetJson.load_into(net, form)
    assert str(refused.value) == (
        "a load is refused: highest_firing is 0, less than the 1 firing that counts says landed or failed, which had a "
        "number of its own"
    )


def test_a_highest_number_that_cannot_be_is_told_with_the_other_faults():
    """After the counts, and compared with them only where they can be read; in a subnet, naming it."""
    net = Templates.build("Numbered Street")
    corner = net.subnet("Corner")
    assert corner is not None
    shop_saved = saved_form(corner, {"Shelf": ["x"]}, counts={"Sell": 5}, highest_firing=-2)
    form = saved_form(net, highest_firing=0, counts={"Tick": {"landed": 1, "failed": 0}}, marking={
        "Corner": [shop_saved], "Shops": [],
    })
    with pytest.raises(TypeMismatchError) as refused:
        NetJson.load_into(net, form)
    reasons = [refused.value, *refused.value.also]
    assert [getattr(each, "what", None) for each in reasons] == [None, "highest_firing", "counts", "highest_firing"]
    assert fired(net, "Tick") == 1, "nothing changed"


def test_the_loaded_counts_are_summed_over_the_transitions_and_a_marking_alone_moves_no_number():
    net = Templates.build("Numbered Shop")
    counts = {"Sell": {"landed": 4, "failed": 1}, "Weigh": {"landed": 2, "failed": 0}}
    NetJson.load_into(net, saved_form(net, {"Shelf": [1]}, counts=counts))
    assert fired(net, "Sell") == 8
    net.import_marking({"Shelf": [1]})
    assert fired(net, "Sell") == 9


def test_each_net_inside_a_net_loaded_into_goes_on_by_its_own():
    """The subnet that lives by the larger, one a marking alone leaves out as it was, and the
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
    net.import_marking({})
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
async def test_the_runner_goes_on_after_a_reset_and_a_loaded_restored_net_by_its_save():
    saved = NetJson.save(Templates.build("Numbered Shop"))
    saved["counts"], saved["highest_firing"] = {"Sell": {"landed": 5, "failed": 1}}, 7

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
