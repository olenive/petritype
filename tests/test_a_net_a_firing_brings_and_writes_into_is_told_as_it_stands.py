"""A net that a firing brings to where an observer hears of it is told as it stands also where the same
firing writes into it, or moves it from one net it took into another (rules/from-outside.md 8): all it holds
where it was never told of, each place to be read again where it was. The write alone would say nothing of
the rest, and beside the whole it would be told twice. Whoever heard of the net before hears of the write.

A world that no one observes is around two towns, each with a road that is a port, and a yard."""

from typing import Any, Optional

import pytest

from petritype import Arcs, Net, NestedNets, NetOperations, PassOn, Place, Port, Reach, Results, SubnetPlace, Transition
from petritype.core.events import Added, Event, Landed, Launched, Nested, Removed
from tests.test_a_net_that_arrives_is_told_as_it_stands import (
    HOW, KINDS, around, by_itself_alone, cellar, contents, tavern, the_cellar, to_read_again,
)

pytestmark = pytest.mark.asyncio

Told = list[tuple[tuple[str, ...], Event]]
HERE, ELSEWHERE = Port("Town", "Road"), Port("Elsewhere", "Road")


def listened(net: Net) -> Told:
    """What an observer of ``net`` is told from now on, each event with the places on the way down to it."""
    heard: Told = []
    NetOperations.observe(net, lambda event, path, _net: heard.append((tuple(step.place for step in path), event)))
    return heard


def recorded(net: Net) -> Told:
    return [
        (tuple(step.place for step in each.path), each.event) if isinstance(each, Nested) else ((), each)
        for each in net.drain_events()
    ]


def world(*transitions: Transition) -> tuple[Net, Net, Net]:
    """The world, the town and the other town."""
    def road() -> Place:
        return Place("Road", Net, nested=True, stepping="passive", port=True)

    town, elsewhere = (NetOperations.build([road()], exposed=True) for _ in range(2))
    return NetOperations.build([
        SubnetPlace("Town", town), SubnetPlace("Elsewhere", elsewhere),
        Place("Yard", Net, nested=True, stepping="passive"), *transitions,
    ], exposed=True), town, elsewhere


def writes(does: str, net: Net, place: str) -> None:
    if does == "takes":
        NestedNets.take(net, place)
    else:
        NestedNets.put(net, place, [9])


def brings(does: str, source: Any = "Yard", target: Any = HERE) -> Transition:
    """It takes a tavern from ``source``, writes into its till and passes it on to ``target``."""
    def function(net: Net) -> PassOn:
        writes(does, net, "Till")
        return PassOn(net)

    entry = Reach(place="Till", removes=1) if does == "takes" else Reach(place="Till", count=1)
    return Transition(
        "Bring", function, inline=True, inputs=[Arcs.take("net", source, reaches=[entry])],
        outputs=[Arcs.output("same", target, passes_on="net")],
    )


# --- a firing brings a net and writes into it ---


@pytest.mark.parametrize("does", ["takes", "puts"])
@pytest.mark.parametrize("hears", ["no one", "an observer", "a record", "another town"])
@pytest.mark.parametrize("told_before", [False, True])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("town_hears_by", ["an observer", "a record"])
async def test_a_net_a_firing_brings_and_writes_into_is_told_whole(town_hears_by, how, kind, told_before, hears, does):
    """The cellar, with jobs or an amount, changed out of the town's sight. ``hears`` is who else hears of
    the tavern, before it comes and as it does."""
    source = ELSEWHERE if hears == "another town" else "Yard"
    outer, town, elsewhere = world(brings(does, source))
    net = tavern(kind, how)
    if town_hears_by == "a record":
        town.record_events = True
        heard = None
    else:
        heard = listened(town)

    def drained() -> Told:
        if heard is None:
            return recorded(town)
        told, heard[:] = list(heard), []
        return told

    if told_before:
        await by_itself_alone(the_cellar(net))
        NestedNets.put(outer, HERE, [net])
        assert [each for each in drained() if each[0]] == contents(net)
        NestedNets.take(outer, HERE)
    own = None
    if hears == "an observer":
        own = listened(net)
    elif hears == "a record":
        net.record_events = True
    elif hears == "another town":
        own = listened(elsewhere)
    await by_itself_alone(the_cellar(net))
    NestedNets.put(outer, source, [net])
    drained()
    if own is not None:
        own.clear()
    net.drain_events()
    assert (await NetOperations.fire(outer, "Bring")) is not None
    # Python tells a net told of to anyone before as one to be read again.
    known = told_before or hears == "another town"
    assert [each for each in drained() if each[0]] == (to_read_again(net) if known else contents(net))
    first = Removed if does == "takes" else Added
    if hears == "an observer":
        assert own is not None and (own[0][0], type(own[0][1]), own[0][1].place) == ((), first, "Till"), "its own hears it"
    if hears == "a record":
        assert (type(net.drain_events()[0])) is first


@pytest.mark.parametrize("hears", [False, True])
async def test_one_unchanged_since_it_was_built_is_told_whole_as_the_firing_changes_it(hears):
    outer, town, _elsewhere = world(brings("puts"))
    net, heard = tavern(), listened(town)
    if hears:
        listened(net)
    NestedNets.put(outer, "Yard", [net])
    assert (await NetOperations.fire(outer, "Bring")) is not None
    assert heard == contents(net)


async def test_it_is_told_whole_too_where_the_world_hears_of_its_own_firings_alone():
    outer, town, _elsewhere = world(brings("puts"))
    net, heard = tavern(), listened(town)
    listened(net)
    firings: list[Event] = []
    NetOperations.observe(outer, lambda event, _path, _net: firings.append(event), inside=False)
    NestedNets.put(outer, "Yard", [net])
    assert (await NetOperations.fire(outer, "Bring")) is not None
    assert heard == contents(net) and [type(event) for event in firings] == [Added, Launched, Landed]


@pytest.mark.parametrize("does", ["takes", "puts"])
@pytest.mark.parametrize("hears", ["the town", "the world"])
async def test_a_write_into_a_net_that_stays_in_hearing_is_told_alone(hears, does):
    """Taken from the town's road and passed back to it: nothing but the write is news."""
    outer, town, _elsewhere = world(brings(does, HERE, HERE))
    net, heard = tavern(), listened(town if hears == "the town" else outer)
    await by_itself_alone(the_cellar(net))
    NestedNets.put(outer, HERE, [net])
    heard.clear()
    assert (await NetOperations.fire(outer, "Bring")) is not None
    [(way, event)] = [each for each in heard if each[0]]  # less the world's own launch and landing
    assert way == (("Road",) if hears == "the town" else ("Town", "Road")) and isinstance(event, Removed if does == "takes" else Added) and event.place == "Till"


# --- a transition function moves a net from one net it took into another ---


def moves(first: Any, second: Any, target: Any) -> Transition:
    """It takes an inn from ``first`` and one from ``second``, moves the cellar of the first into the second
    and passes both on, the second to ``target``."""
    def function(source: Net, inn: Net) -> Results:
        NestedNets.put(inn, "Cellar", NestedNets.take(source, "Cellar"))
        return Results(empty=PassOn(source), full=PassOn(inn))

    return Transition(
        "Move", function, inline=True,
        inputs=[
            Arcs.take("source", first, reaches=[Reach(place="Cellar", removes=1)]),
            Arcs.take("inn", second, reaches=[Reach(place="Cellar", count=1)]),
        ],
        outputs=[
            Arcs.output("empty", "Yard", passes_on="source"), Arcs.output("full", target, passes_on="inn"),
        ],
    )


def inn(inside: Optional[Net] = None) -> Net:
    net = around(cellar() if inside is None else inside)
    if inside is None:
        NestedNets.take(net, "Cellar")
    return net


@pytest.mark.parametrize("watched", ["by its own observer", "on the town's road", "by both"])
@pytest.mark.parametrize("told_before", [False, True])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_changed_net_moved_into_a_watched_net_is_told_whole(kind, told_before, watched):
    """The observer is told the token that carries the cellar, and all the cellar holds."""
    where = "Yard" if watched == "by its own observer" else HERE
    # The inn that is emptied comes from the other town, which no one observes.
    outer, town, _elsewhere = world(moves(ELSEWHERE, where, where))
    moved, target = cellar(kind), inn()
    NestedNets.put(outer, where, [target])
    heard, way = (listened(target), ()) if where == "Yard" else (listened(town), ("Road",))
    own = listened(target) if watched == "by both" else None
    if told_before:
        await by_itself_alone(moved)
        NestedNets.put(target, "Cellar", [moved])
        assert heard[1:] == contents(moved, (*way, "Cellar"))
        NestedNets.take(target, "Cellar")
    source = inn(moved)
    await by_itself_alone(moved)
    NestedNets.put(outer, ELSEWHERE, [source])
    heard.clear()
    assert (await NetOperations.fire(outer, "Move")) is not None
    whole = to_read_again if told_before else contents
    (at, token), *rest = [each for each in heard if each[0] or where == "Yard"]
    assert at == way and isinstance(token, Added) and token.place == "Cellar"
    assert rest == whole(moved, (*way, "Cellar"))
    if own is not None:
        assert own[-len(rest):] == whole(moved, ("Cellar",))


@pytest.mark.parametrize("inn_hears", [False, True])
@pytest.mark.parametrize("world_hears", [False, True])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_net_moved_into_one_that_the_firing_brings_is_told_once_within_it(kind, world_hears, inn_hears):
    """Also where the world hears of its own firings alone."""
    outer, town, _elsewhere = world(moves(ELSEWHERE, "Yard", HERE))
    moved, target, heard = cellar(kind), inn(), listened(town)
    await by_itself_alone(moved)
    NestedNets.put(outer, "Yard", [target])
    NestedNets.put(outer, ELSEWHERE, [inn(moved)])
    own = listened(target) if inn_hears else None
    if world_hears:
        NetOperations.observe(outer, lambda *_told: None, inside=False)
    assert (await NetOperations.fire(outer, "Move")) is not None
    assert heard == contents(target) and len(heard) > 2
    if own is not None:
        assert [each for each in own if each[0]] == contents(moved, ("Cellar",)), "its own observer too, once"


@pytest.mark.parametrize("order", ["written, then moved", "moved, then written"])
@pytest.mark.parametrize("does", ["takes", "puts"])
@pytest.mark.parametrize("cellar_hears", [False, True])
async def test_a_net_taken_by_itself_written_into_and_moved_into_a_watched_net_is_told_once(cellar_hears, does, order):
    def function(moved: Net, inn: Net) -> PassOn:
        if order == "written, then moved":
            writes(does, moved, "Jobs")
        NestedNets.put(inn, "Cellar", [PassOn(moved)])
        if order == "moved, then written":
            writes(does, moved, "Jobs")
        return PassOn(inn)

    entry = Reach(place="Jobs", removes=1) if does == "takes" else Reach(place="Jobs", count=1)
    outer, town, _elsewhere = world(Transition(
        "Stock", function, inline=True,
        inputs=[
            Arcs.take("moved", "Yard", reaches=[entry]),
            Arcs.take("inn", HERE, reaches=[Reach(place="Cellar", passes_on="moved")]),
        ],
        outputs=[Arcs.output("same", HERE, passes_on="inn")],
    ))
    moved, target, heard = cellar(), inn(), listened(town)
    NestedNets.put(outer, HERE, [target])
    await by_itself_alone(moved)
    NestedNets.put(outer, "Yard", [moved])
    own = listened(moved) if cellar_hears else None
    heard.clear()
    assert (await NetOperations.fire(outer, "Stock")) is not None
    (at, token), *rest = heard
    assert at == ("Road",) and isinstance(token, Added) and token.place == "Cellar"
    assert rest == contents(moved, ("Road", "Cellar"))
    if own is not None:
        assert [each for each in own if isinstance(each[1], Removed if does == "takes" else Added)], "it hears the write"
