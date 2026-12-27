"""A net that arrives inside an observed net is told as it stands, whoever changed it out of
sight: itself, a net inside it or a firing around it (rules/from-outside.md). The first time all
it holds is told, a subnet's and what its tokens' nets hold included; a net told of before, taken out,
changed and put back tells that each of its places is to be read again, those of its subnets included,
and so does each net its tokens carry that changed too; one that has not changed since it was told tells
nothing.

The cellar stands in the tavern, as its subnet or carried by a token there, and the tavern arrives
on the road of an observed town."""

import asyncio
import copy
import gc
import pickle
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Level, Net, NestedNets, NetOperations, PassOn, Place, Port, QuantitativePlace, Reach, SubnetPlace, Templates, Transition,
)
from petritype.core.events import (
    Added, AmountAdded, Event, Landed, Launched, Mutated, Nested, Resynced,
)

from petritype.core.serialisation import NetJson
from petritype.runtime import Extend, RunContext, Runner, SetTokens
from tests.test_runner_nested import Harness

pytestmark = pytest.mark.asyncio

# What the cellar holds, tokens or an amount, and how it stands in the tavern.
KINDS = ["tokens", "amount"]
HOW = ["subnet", "carried"]


def nothing(**_: Any) -> None:
    return None


def cellar(kind: str = "tokens") -> Net:
    """Nine jobs, or the amount 9 in a keg, and ``Tap``, a transition of its own that takes 1."""
    if kind == "tokens":
        held, take = Place("Jobs", int, list(range(9)), port=True), Arcs.take("job", "Jobs")
    else:
        held, take = QuantitativePlace("Keg", "whole", 9, port=True), Arcs.take("beer", "Keg", amount=1)
    return NetOperations.build([
        held, Transition("Tap", nothing, inputs=[take], inline=True),
    ], exposed=True, template="Cellar")


def take_a_job(cellar: Net) -> None:
    NestedNets.take(cellar, "Jobs")


def tavern(kind: str = "tokens", how: str = "subnet") -> Net:
    """A coin in the till, the cellar, and ``Pour``, which takes 1 of what the cellar holds: at the
    cellar's port, or in the net of the token it takes, which goes back to its place."""
    inside = cellar(kind)
    if how == "subnet":
        port = Port("Cellar", "Jobs" if kind == "tokens" else "Keg")
        return NetOperations.build([
            Place("Till", int, [7]), SubnetPlace("Cellar", inside),
            Transition(
                "Pour", nothing, inline=True,
                inputs=[Arcs.take("job", port) if kind == "tokens" else Arcs.take("beer", port, amount=1)],
            ),
        ], exposed=True)

    def pour(cellar: Net) -> PassOn:
        take_a_job(cellar)
        return PassOn(cellar)

    return NetOperations.build([
        Place("Till", int, [7]), Place("Cellar", Net, [inside], nested=True, stepping="passive"),
        *([] if kind == "amount" else [Transition(
            "Pour", pour, inline=True,
            inputs=[Arcs.take("cellar", "Cellar", reaches=[Reach(place="Jobs", removes=1)])],
            outputs=[Arcs.output("same", "Cellar", passes_on="cellar")],
        )]),
    ], exposed=True)


def the_cellar(net: Net) -> Net:
    """The cellar of the tavern ``net``."""
    [(_step, inside)] = list(NestedNets.walk(net))
    return inside


async def by_itself(net: Net) -> None:
    assert (await NetOperations.fire(the_cellar(net), "Tap")) is not None


async def from_around(net: Net) -> None:
    assert (await NetOperations.fire(net, "Pour")) is not None


async def by_both(net: Net) -> None:
    await by_itself(net)
    await from_around(net)


CHANGES: dict[str, Callable] = {"itself": by_itself, "around": from_around, "both": by_both}
# Each way a change is made, for each kind and standing it can be made in: a transition function
# changes no amount in a net it took.
CASES = [
    pytest.param(kind, how, change, id=f"{kind}-{how}-{change}")
    for kind in KINDS for how in HOW for change in CHANGES
    if not (kind == "amount" and how == "carried" and change != "itself")
]


class Town:
    """A town with a road, which an observer watches, and what it was told: each event with the names
    of the places on the way down to it."""

    def __init__(self, *nodes: Any, record_events: bool = False, observed: bool = True) -> None:
        self.net = NetOperations.build(
            [Place("Road", Net, nested=True, stepping="passive"), *nodes], exposed=True, record_events=record_events,
        )
        self.heard: list[tuple[tuple[str, ...], Event]] = []
        if observed:
            NetOperations.observe(
                self.net, lambda event, path, _net: self.heard.append((tuple(step.place for step in path), event)),
            )

    def drained(self) -> list[tuple[tuple[str, ...], Event]]:
        told, self.heard[:] = list(self.heard), []
        return told

    def arrives(self, net: Net) -> list[tuple[tuple[str, ...], Event]]:
        """Put ``net`` on the road: what is told beside the token's own ``Added``."""
        self.drained()
        NestedNets.put(self.net, "Road", [net])
        (way, added), *told = self.drained()
        assert way == () and isinstance(added, Added) and added.place == "Road"
        return told

    def leaves(self) -> Net:
        [net] = NestedNets.take(self.net, "Road")
        self.drained()
        return net


def contents(net: Net, way: tuple[str, ...] = ("Road",)) -> list[tuple[tuple[str, ...], Event]]:
    """All ``net`` and the nets inside it hold, as they are told where none was told before."""
    told: list[tuple[tuple[str, ...], Event]] = []
    for place in net.places:
        if isinstance(place, SubnetPlace):
            told += contents(place.subnet, (*way, place.name))
        elif isinstance(place, QuantitativePlace):
            level = NestedNets.level(net, place.name)
            told.append((way, AmountAdded(place.name, level.amount, level)))
        else:
            for token_id, token in zip(place.token_ids, place.tokens):
                told.append((way, Added(place.name, token_id)))
                if place.nested:
                    told += contents(token, (*way, place.name))
    return told


def to_read_again(net: Net, way: tuple[str, ...] = ("Road",)) -> list[tuple[tuple[str, ...], Event]]:
    """Every place of ``net`` and of the nets inside it, told as one to be read again."""
    told: list[tuple[tuple[str, ...], Event]] = []
    for place in net.places:
        if isinstance(place, SubnetPlace):
            told += to_read_again(place.subnet, (*way, place.name))
            continue
        told.append((way, Resynced(place.name)))
        if isinstance(place, Place) and place.nested:
            for token in place.tokens:
                told += to_read_again(token, (*way, place.name))
    return told


async def told_of_once(town: Town, net: Net) -> None:
    """The town's observer is told all of ``net``, which leaves again."""
    NestedNets.put(net, "Till", [8])  # changed out of sight, so told
    assert town.arrives(net) == contents(net)
    town.leaves()


# --- the first time ---


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_a_net_changed_out_of_sight_tells_all_it_and_the_nets_inside_it_hold(kind, how, change):
    net, town = tavern(kind, how), Town()
    await CHANGES[change](net)
    left = {"itself": 8, "around": 8, "both": 7}[change]
    told = town.arrives(net)
    assert told == contents(net)
    inside = [event for way, event in told if way == ("Road", "Cellar")]
    if kind == "tokens":
        assert [type(event) for event in inside] == [Added] * left
    else:
        assert inside == [AmountAdded("Keg", left, Level(amount=left))]
    assert [event.place for way, event in told if way == ("Road",)] == (["Till"] if how == "subnet" else ["Till", "Cellar"])
    assert town.arrives(tavern()) == []


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_a_firing_puts_out_is_told_as_one_put_there(kind, how, change):
    net = tavern(kind, how)
    await CHANGES[change](net)
    town = Town(Place("Orders", str, ["a tavern"]), Transition(
        "Build", lambda order: net, inline=True,
        inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("tavern", "Road")],
    ))
    assert (await NetOperations.fire(town.net, "Build")) is not None
    launched, landed, *told = town.drained()
    assert (type(launched[1]), type(landed[1])) == (Launched, Landed)
    assert told == contents(net)


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_that_takes_another_s_place_is_told_as_one_put_there(kind, how, change):
    net, town = tavern(kind, how), Town()
    await CHANGES[change](net)
    town.arrives(tavern())
    [token_id] = town.net.place("Road").token_ids
    NestedNets.replace(town.net, "Road", token_id, net)
    assert town.drained() == [((), Mutated("Road", token_id)), *contents(net)]


async def test_a_token_put_at_a_port_through_the_net_around_is_a_change_of_both():
    net, town = tavern(), Town()
    NestedNets.put(net, Port("Cellar", "Jobs"), [4])
    told = town.arrives(net)
    assert told == contents(net) and len(told) == 11


# --- as it comes back ---


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_told_of_before_and_changed_out_of_sight_tells_each_place_of_its_tree(kind, how, change):
    net, town = tavern(kind, how), Town()
    await told_of_once(town, net)
    await CHANGES[change](net)
    told = town.arrives(net)
    assert told == to_read_again(net)
    assert (("Road", "Cellar"), Resynced("Jobs" if kind == "tokens" else "Keg")) in told
    town.leaves()
    assert town.arrives(net) == [], "told up to here: nothing again"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("how", HOW)
async def test_one_that_did_not_change_tells_nothing(kind, how):
    net, town = tavern(kind, how), Town()
    assert town.arrives(net) == [], "as it was built"
    town.leaves()
    await told_of_once(town, net)
    assert town.arrives(net) == [], "as it was told"


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_what_was_told_as_it_happened_is_not_told_again(kind, how, change):
    net, town = tavern(kind, how), Town()
    town.arrives(net)
    await CHANGES[change](net)
    assert town.drained() != []
    town.leaves()
    assert town.arrives(net) == []


@pytest.mark.parametrize("how", HOW)
async def test_one_of_whose_inner_net_alone_the_observer_was_told_is_to_be_read_again(how):
    """The observer read the tavern as it arrived, and heard of the cellar's firing: no token is added twice."""
    net, town = tavern(how=how), Town()
    town.arrives(net)
    await by_itself(net)
    assert {way for way, _event in town.drained()} == {("Road", "Cellar")}
    town.leaves()
    NestedNets.put(net, "Till", [8])
    told = town.arrives(net)
    assert told[0] == (("Road",), Resynced("Till")) and all(isinstance(event, Resynced) for _way, event in told)


async def test_a_net_in_a_token_that_did_not_change_tells_nothing_as_the_one_around_it_comes_back():
    net, town = tavern(how="carried"), Town()
    await told_of_once(town, net)
    NestedNets.put(net, "Till", [9])
    assert town.arrives(net) == [(("Road",), Resynced("Till")), (("Road",), Resynced("Cellar"))]


@pytest.mark.parametrize("hears", ["an observer", "a record"])
async def test_what_the_tavern_s_own_observer_or_record_heard_was_not_told_to_the_town(hears):
    net, town = tavern(how="carried"), Town()
    await told_of_once(town, net)
    if hears == "a record":
        net.record_events = True
    else:
        NetOperations.observe(net, lambda *_told: None)
    await by_itself(net)
    assert town.arrives(net) == to_read_again(net)


async def test_a_net_told_of_before_that_arrives_in_another_is_to_be_read_again():
    """The cellar, told of with nine jobs, is empty as it arrives in a tavern never told of: with no job to
    tell, only this says so."""
    first, second, town = tavern(how="carried"), tavern(how="carried"), Town()
    await told_of_once(town, first)
    [moved] = NestedNets.take(first, "Cellar")
    NestedNets.take(moved, "Jobs", 9)
    NestedNets.take(second, "Cellar")
    NestedNets.put(second, "Cellar", [moved])
    assert town.arrives(second) == [
        (("Road",), Added("Till", 1)), (("Road",), Added("Cellar", second.place("Cellar").token_ids[0])),
        (("Road", "Cellar"), Resynced("Jobs")),
    ]


@pytest.mark.parametrize("told_before", [False, True])
@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_a_firing_took_out_is_told_as_one_taken_out(kind, how, change, told_before):
    """What changed in it after the firing that took it had landed was told to no one."""
    net = tavern(kind, how)
    town = Town(Place("Gone", str), Transition(
        "Leave", lambda tavern: "gone", inline=True,
        inputs=[Arcs.take("tavern", "Road")], outputs=[Arcs.output("word", "Gone")],
    ))
    if told_before:
        NestedNets.put(net, "Till", [8])
    town.arrives(net)
    assert (await NetOperations.fire(town.net, "Leave")) is not None
    town.drained()
    await CHANGES[change](net)
    assert town.drained() == []
    assert town.arrives(net) == (to_read_again(net) if told_before else contents(net))


async def test_a_net_put_in_out_of_sight_is_to_be_read_as_the_one_around_it_comes_back():
    net, town = tavern(how="carried"), Town()
    await told_of_once(town, net)
    NestedNets.put(net, "Cellar", [cellar()])
    assert town.arrives(net) == [
        (("Road",), Resynced("Till")), (("Road",), Resynced("Cellar")), (("Road", "Cellar"), Resynced("Jobs")),
    ], "the cellar put in; the one there before is known"


async def test_one_that_was_empty_as_it_came_is_to_be_read_again_once_it_holds_something():
    net, town = NetOperations.build([Place("Till", int, [7])], exposed=True), Town()
    NestedNets.take(net, "Till")
    assert town.arrives(net) == [], "it holds nothing to tell"
    town.leaves()
    NestedNets.put(net, "Till", [8])
    assert town.arrives(net) == [(("Road",), Resynced("Till"))]


COPIES: dict[str, Callable[[Net], Net]] = {
    "a deep copy": copy.deepcopy, "a pickle": lambda net: pickle.loads(pickle.dumps(net)),
    "a restore": lambda net: NetJson.restore(NetJson.save(net)),
}


@pytest.mark.parametrize("how", COPIES)
async def test_a_copy_of_a_net_told_of_was_never_told_of(how):
    name = "a tavern that is copied, for this test"
    Templates.register(name, lambda: NetOperations.build([Place("Till", int, [7])], exposed=True))
    try:
        net, town = Templates.build(name), Town()
        await told_of_once(town, net)
        copied = COPIES[how](net)
        assert town.arrives(copied) == [], "as it was made"
        town.leaves()
        NestedNets.put(copied, "Till", [9])
        assert town.arrives(copied) == contents(copied)
    finally:
        Templates.forget(name)


# --- heard by another observer, or a record, out of the town's sight ---


HEARS = ["an observer", "a record"]


def heard_by(net: Net, hears: str) -> None:
    """``net`` hears of itself and of the nets inside it from now on."""
    if hears == "a record":
        net.record_events = True
    else:
        NetOperations.observe(net, lambda *_told: None)


def around(inside: Net, how: str = "carried") -> Net:
    """A tavern with a coin in its till built around ``inside``, its cellar."""
    return NetOperations.build([
        Place("Till", int, [7]),
        SubnetPlace("Cellar", inside) if how == "subnet"
        else Place("Cellar", Net, [inside], nested=True, stepping="passive"),
    ], exposed=True)


def emptied(net: Net) -> None:
    """All the cellar ``net`` holds is taken out."""
    if "Jobs" in [place.name for place in net.places]:
        NestedNets.take(net, "Jobs", len(net.place("Jobs").tokens))
    else:
        NestedNets.remove_amount(net, "Keg", NestedNets.level(net, "Keg").amount)


@pytest.mark.parametrize("hears", HEARS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("how", HOW)
async def test_one_changed_since_where_another_observer_heard_it_is_to_be_read_again(kind, how, hears):
    """The town was told of the cellar, which then changed where only a tavern's own observer or record
    heard it, and comes back without that tavern: alone, or as the subnet of the net a token carries."""
    town, inside = Town(), cellar(kind)
    moved = inside if how == "carried" else around(inside, "subnet")
    await by_itself_alone(inside)
    assert town.arrives(moved) == contents(moved) != []
    net = around(town.leaves())
    heard_by(net, hears)
    await by_itself_alone(inside)
    assert town.drained() == []
    [back] = NestedNets.take(net, "Cellar")
    assert town.arrives(back) == to_read_again(back)
    town.leaves()
    assert town.arrives(back) == [], "told up to here"


async def by_itself_alone(cellar: Net) -> None:
    assert (await NetOperations.fire(cellar, "Tap")) is not None


@pytest.mark.parametrize("kind", KINDS)
async def test_one_that_changed_in_another_town_is_to_be_read_again_as_it_comes_back(kind):
    first, second, net = Town(), Town(), cellar(kind)
    await by_itself_alone(net)
    first.arrives(net)
    first.leaves()
    second.arrives(net)
    await by_itself_alone(net)
    second.leaves()
    assert first.arrives(net) == to_read_again(net)
    first.leaves()
    assert second.arrives(net) == [], "it heard of every change"


@pytest.mark.parametrize("kind", KINDS)
async def test_a_net_told_of_alone_that_became_a_subnet_is_to_be_read_again(kind):
    """The cellar is empty as it comes back as the subnet of a tavern never told of: only this says so."""
    town, inside = Town(), cellar(kind)
    await by_itself_alone(inside)
    town.arrives(inside)
    town.leaves()
    emptied(inside)
    net = around(inside, "subnet")
    NestedNets.put(net, "Till", [8])
    coins = [(("Road",), Added("Till", token_id)) for token_id in net.place("Till").token_ids]
    assert town.arrives(net) == [*coins, *to_read_again(inside, ("Road", "Cellar"))]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_net_told_of_alone_and_emptied_is_to_be_read_again_as_it_comes_back_alone(kind):
    town, net = Town(), cellar(kind)
    await by_itself_alone(net)
    town.arrives(net)
    town.leaves()
    emptied(net)
    assert town.arrives(net) == to_read_again(net)


@pytest.mark.parametrize("kind", KINDS)
async def test_a_net_changed_before_it_was_built_into_another_is_told_as_it_arrives_alone(kind):
    inside = cellar(kind)
    await by_itself_alone(inside)
    [alone] = NestedNets.take(around(inside), "Cellar")
    assert Town().arrives(alone) == contents(alone) != []


@pytest.mark.parametrize("hears", HEARS)
@pytest.mark.parametrize("told_before", [False, True])
@pytest.mark.parametrize("kind, how, change", CASES)
async def test_what_only_its_own_observer_or_record_heard_is_told_to_the_town(kind, how, change, told_before, hears):
    net, town = tavern(kind, how), Town()
    if told_before:
        await told_of_once(town, net)
    heard_by(net, hears)
    await CHANGES[change](net)
    assert town.arrives(net) == (to_read_again(net) if told_before else contents(net))


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_on_a_road_no_one_watched_is_told_whole_once_someone_does(kind, how, change):
    net, quiet = tavern(kind, how), Town(observed=False)
    heard_by(net, "an observer")
    NestedNets.put(quiet.net, "Road", [net])
    await CHANGES[change](net)
    assert Town().arrives(quiet.leaves()) == contents(net)


@pytest.mark.parametrize("told_before", [False, True])
@pytest.mark.parametrize("kind, how, change", CASES)
async def test_one_a_firing_around_the_town_took_out_is_told_as_one_taken_out(kind, how, change, told_before):
    """A world around the town takes the tavern from the town's road, a port, and puts it back."""
    net = tavern(kind, how)
    if told_before:
        NestedNets.put(net, "Till", [8])
    town = NetOperations.build([Place("Road", Net, nested=True, stepping="passive", port=True)], exposed=True)
    heard: list = []
    NetOperations.observe(
        town, lambda event, path, _net: heard.append((tuple(step.place for step in path), event)) if path else None,
    )
    NestedNets.put(town, "Road", [net])

    def moves(name: str, source: Any, target: Any) -> Transition:
        return Transition(
            name, lambda tavern: PassOn(tavern), inline=True, inputs=[Arcs.take("tavern", source)],
            outputs=[Arcs.output("same", target, passes_on="tavern")],
        )

    road = Port("Town", "Road")
    world = NetOperations.build([
        SubnetPlace("Town", town), Place("Yard", Net, nested=True, stepping="passive"),
        moves("Leave", road, "Yard"), moves("Come", "Yard", road),
    ], exposed=True)
    assert (await NetOperations.fire(world, "Leave")) is not None
    heard.clear()
    await CHANGES[change](net)
    assert heard == [], "out of its hearing"
    assert (await NetOperations.fire(world, "Come")) is not None
    assert heard == (to_read_again(net) if told_before else contents(net))
    assert (await NetOperations.fire(world, "Leave")) is not None
    heard.clear()
    assert (await NetOperations.fire(world, "Come")) is not None
    assert heard == [], "told up to here"


def port_town() -> tuple[Net, Net, list]:
    """A town whose road is a port, the unobserved world around it, and what the town's observer heard
    of the nets inside the town."""
    town = NetOperations.build([Place("Road", Net, nested=True, stepping="passive", port=True)], exposed=True)
    heard: list = []
    NetOperations.observe(
        town, lambda event, path, _net: heard.append((tuple(step.place for step in path), event)) if path else None,
    )
    return town, NetOperations.build([SubnetPlace("Town", town)], exposed=True), heard


@pytest.mark.parametrize("way", ["put", "command", "set", "replace"])
async def test_one_put_at_a_port_through_a_net_no_one_watches_is_told_to_the_observer_of_the_subnet(way):
    town, world, heard = port_town()
    road, first, second = Port("Town", "Road"), tavern(), tavern()
    await by_itself(first)
    await by_itself(second)
    if way == "put":
        NestedNets.put(world, road, [first, second])
    elif way == "replace":
        [token_id] = NestedNets.put(world, road, [tavern()])
        assert heard == []
        NestedNets.replace(world, road, token_id, first)
    else:
        ctx = RunContext(net=world, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait((Extend if way == "command" else SetTokens)(road, [first, second]))
        assert Runner.drain_inbox(ctx) == 1
    assert heard == [*contents(first), *([] if way == "replace" else contents(second))]
    heard.clear()
    plain, _world, told = port_town()
    NestedNets.put(plain, "Road", [cellar()])
    assert told == [], "one unchanged since it was built"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("how", HOW)
async def test_one_told_to_another_town_and_unchanged_since_tells_nothing(kind, how):
    net, first = tavern(kind, how), Town()
    await told_of_once(first, net)
    assert Town().arrives(net) == []


@pytest.mark.parametrize("kind", KINDS)
async def test_nor_does_one_two_towns_heard_of_and_only_one_knows_as_it_stands(kind):
    net, first, second = cellar(kind), Town(), Town()
    for town in (first, second):
        await by_itself_alone(net)
        assert town.arrives(net) != []
        town.leaves()
    assert Town().arrives(net) == []


async def test_a_town_that_is_gone_is_forgotten_as_another_hears():
    net = cellar()
    for _ in range(5):
        town = Town()
        await by_itself_alone(net)
        assert town.arrives(net) != []
        town.leaves()
        del town
        gc.collect()
    assert len(net._told) == 1


# --- by a load ---


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("before", [False, True])
async def test_a_change_after_a_load_out_of_sight_is_told_as_any(change, before):
    """A load is a change of the net too."""
    net, town, other = tavern(), Town(), tavern()
    if before:
        await told_of_once(town, net)
    await CHANGES[change](other)
    net.import_marking(other.export_marking())
    assert town.arrives(net) == (to_read_again(net) if before else contents(net))


@pytest.mark.parametrize("change", CHANGES)
async def test_a_load_into_the_cellar_alone_is_told(change):
    net, town, other = tavern(), Town(), tavern()
    await told_of_once(town, net)
    await CHANGES[change](other)
    the_cellar(net).import_marking(the_cellar(other).export_marking())
    assert town.arrives(net) == to_read_again(net)


async def test_a_net_a_load_builds_has_nothing_to_tell_beside_the_place_it_is_in():
    """It is as a net just built, and the place that holds it is to be read again."""
    name = "a tavern on the road, for this test"
    Templates.register(name, tavern)
    try:
        net = Templates.build(name)
        await by_itself(net)
        saved = Town(observed=False)
        NestedNets.put(saved.net, "Road", [net])
        town = Town()
        town.net.import_marking(saved.net.export_marking())
        assert town.drained() == [((), Resynced("Road"))]
        await by_itself(town.net.place("Road").tokens[0])
        assert {way for way, _event in town.drained()} == {("Road", "Cellar")}
    finally:
        Templates.forget(name)


# --- at any depth, by a record too ---


def three_deep(how: str) -> tuple[Net, Net]:
    """An inn that holds a tavern that holds a cellar, and the cellar."""
    inner = tavern(how=how)
    middle: Any = SubnetPlace("Tavern", inner) if how == "subnet" else Place(
        "Tavern", Net, [inner], nested=True, stepping="passive",
    )
    return NetOperations.build([Place("Till", int, [1]), middle], exposed=True), the_cellar(inner)


@pytest.mark.parametrize("how", HOW)
async def test_a_change_two_nets_down_is_told_the_first_time_and_as_it_comes_back(how):
    (inn, deep), town = three_deep(how), Town()
    assert (await NetOperations.fire(deep, "Tap")) is not None
    told = town.arrives(inn)
    assert told == contents(inn) and [way for way, _event in told].count(("Road", "Tavern", "Cellar")) == 8
    town.leaves()
    assert (await NetOperations.fire(deep, "Tap")) is not None
    assert town.arrives(inn) == to_read_again(inn)
    town.leaves()
    assert town.arrives(inn) == []


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_a_record_holds_what_an_observer_would_be_told(kind, how, change):
    def recorded(town: Town) -> list[tuple[tuple[str, ...], Event]]:
        return [
            (tuple(step.place for step in each.path), each.event) if isinstance(each, Nested) else ((), each)
            for each in town.net.drain_events()
        ]

    net, town = tavern(kind, how), Town(record_events=True, observed=False)
    await CHANGES[change](net)
    NestedNets.put(town.net, "Road", [net])
    assert recorded(town)[1:] == contents(net)
    NestedNets.take(town.net, "Road")
    await CHANGES[change](net)
    recorded(town)
    NestedNets.put(town.net, "Road", [net])
    assert recorded(town)[1:] == to_read_again(net)
    await CHANGES[change](net)
    assert recorded(town) != [], "as it happens"
    NestedNets.take(town.net, "Road")
    recorded(town)
    NestedNets.put(town.net, "Road", [net])
    assert len(recorded(town)) == 1


async def test_what_is_recorded_and_not_yet_drained_as_a_net_leaves_was_told():
    net, town = tavern(), Town(record_events=True, observed=False)
    NestedNets.put(town.net, "Road", [net])
    await by_itself(net)
    NestedNets.take(town.net, "Road")
    NestedNets.put(town.net, "Road", [net])
    told = [each.event if isinstance(each, Nested) else each for each in town.net.drain_events()]
    assert sorted(type(event).__name__ for event in told) == ["Added", "Added", "Landed", "Launched", "Removed"]


async def test_a_net_that_keeps_its_own_record_still_tells_the_nets_around_what_they_were_not_told():
    """What its record holds of the net inside it, the town was never told."""
    net, town = tavern(), Town()
    net.record_events = True
    await by_itself(net)
    assert net.drain_events() != []
    assert town.arrives(net) == contents(net)


# --- over the wire ---


@pytest.mark.parametrize("kind, how, change", CASES)
async def test_a_viewer_is_sent_what_the_nets_of_the_arriving_token_hold_and_which_to_read_again(kind, how, change):
    net, built = tavern(kind, how), []

    async def build(order: str) -> Net:
        if built:
            await CHANGES[change](net)
        else:
            NestedNets.put(net, "Till", [8])
        built.append(order)
        return net

    def town() -> Net:
        return NetOperations.build([
            Place("Road", Net, nested=True, stepping="passive"), Place("Orders", str, ["build", "bring back"]), Place("Gone", int),
            Transition("Build", build, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("tavern", "Road")],
                       waits_for_launch=True),
            Transition("Leave", lambda tavern: 1, inputs=[Arcs.take("tavern", "Road")], outputs=[Arcs.output("one", "Gone")],
                       waits_for_launch=True),
        ], exposed=True)

    viewer = Harness(town)

    async def nested_lines(transition: str) -> list[tuple[str, str]]:
        """Each ``nested`` line of one firing: the places on its way and its event's method."""
        await viewer.send("fire", {"transition": transition})
        return [
            ("/".join(step["place"] for step in line["params"]["path"]), line["params"]["event"]["method"])
            for line in await viewer.send("launch", {"transition": transition}) if line.get("method") == "nested"
        ]

    await viewer.send("load", {"net": "town"})
    shelf = [("Road", "added")] if how == "carried" else []  # the token that carries the cellar
    inside = [("Road/Cellar", "added")] * 9 if kind == "tokens" else [("Road/Cellar", "amount_added")]
    assert await nested_lines("Build") == [("Road", "added"), ("Road", "added"), *shelf, *inside]
    await nested_lines("Leave")
    again = [("Road", "reloaded")] * (1 if how == "subnet" else 2)
    assert await nested_lines("Build") == [*again, ("Road/Cellar", "reloaded")]
