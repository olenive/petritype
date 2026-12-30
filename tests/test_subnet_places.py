"""Subnet places and port places (PROTOCOL.md §12.7, ``SubnetPlace``, ``Port``).

A subnet place holds a net of its own, its subnet, for the outer net's whole life,
and the outer net reaches it only through the places the subnet's definition marks
as ports, each named from outside by the pair ``Port(subnet place, port)``. A port
has one list of tokens and one set of ids, the subnet's, whichever net looks, and a
change is told once, by the net through which it was made.

These tests are, in turn: takes, reads and surveys, and every way of choosing an
output, on a port; ids and keys across the border both ways; failure; the in-flight rule;
stepping under each rule, two subnets with different rules and a subnet in a
subnet; tokens that carry nets in a port; outside input; the events; naming and the
program's reading and changing; saving, restoring and copying at one and two depths;
the build errors; the concurrent runtime; the Graphviz symbol; and the example. They
follow the Rust core's ``tests/subnet.rs`` where the two cover the same ground, so the
two runtimes behave alike. The protocol runner's service of subnet places is
``tests/test_runner_subnets.py``.
"""

from unittest.mock import ANY
import asyncio
import copy
import json
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Optional, Union

import pytest
from pydantic import BaseModel

from petritype import (
    Counts, FiringCounts, HeldByFiringError, NotEnabledError, PassOn, Placement, Results, TokensBeingReadError,
    TransitionStatuses,
)
from petritype.core.events import (
    Added, ArcToken, Failed, InnerFiring, Landed, Launched, LaunchedToken, Nested, PathStep, Port, Removed,
)
from petritype.core.net_components import (
    Arcs,
    EncapsulatedNetError,
    Net,
    NetOperations,
    Transition,
    Place,
    MapPlaceNames,
    NestedNets,
    SubnetHeldError,
    SubnetPlace,
    TokenIds,
    TransitionFailedError,
)
from petritype.core.filters import Filters
from petritype.core.keys import Query
from petritype.core.serialisation import NetJson, Templates
from petritype.runtime import Extend, ExecutionMode, RunContext, Runner, SetTokens
from firing_helpers import fire_one, landed, run_one
from saved_form_helpers import saved_form

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def run(coroutine):
    return asyncio.run(coroutine)


# --- heroes, levels and worlds -----------------------------------------------------------------


class Hero(BaseModel):
    name: str
    role: str = "Knight"
    hp: int = 10


class Note(BaseModel):
    text: str


def hero(name: str, role: str = "Knight") -> Hero:
    return Hero(name=name, role=role)


def same(hero: Hero) -> Hero:
    return hero


KEYS = ("name", "role", "hp")
LOBBY = Port("Level 3", "Lobby")
HALL = Port("Level 3", "Exit Hall")


def level(walk: bool = False, lobby=(), template: Optional[str] = None, hall=()) -> Net:
    """A level as its definition builds it: ``Lobby`` and ``Exit Hall`` are ports,
    keyed by name, role and hit points, and ``Arena`` is the level's own. With
    ``walk``, ``Walk`` takes the first hero in the lobby into the arena and ``Out``
    the first in the arena to the exit hall."""
    nodes = [
        Place("Lobby", Hero, list(lobby), port=True, keys=KEYS),
        Place("Arena", Hero),
        Place("Exit Hall", Hero, list(hall), port=True, keys=KEYS),
    ]
    if walk:
        nodes += [
            Transition("Walk", same, inputs=[Arcs.take("hero", "Lobby")], outputs=[Arcs.output("arena", "Arena")]),
            Transition(
                "Out", same,
                inputs=[Arcs.take("hero", "Arena")],
                outputs=[Arcs.output("exit_hall", "Exit Hall")],
            ),
        ]
    return NetOperations.build(nodes, template=template)


def world(*nodes, walk: bool = False, lobby=(), door=(), stepping: str = "inner_first", hall=(),
          exposed: bool = False):
    """A world holding one level as ``Level 3``, with a ``Door`` and a ``Gone`` of
    its own, and the given transitions and arcs. Encapsulated unless ``exposed``: from
    outside, only an exposed world takes a write at a port of its level, named by
    the pair."""
    return NetOperations.build([
        Place("Door", Hero, list(door)),
        SubnetPlace("Level 3", level(walk, lobby, hall=hall), stepping=stepping),
        Place("Gone", Hero),
        *nodes,
    ], record_events=True, exposed=exposed)


def names(net: Net, place) -> list[str]:
    return [token.name for token in net.place_named(place).tokens]


def ids(net: Net, place) -> list[int]:
    return list(net.place_named(place).token_ids)


def same_from_both(net: Net, port: Port) -> None:
    """A port reads the same from both nets: one place, so the same tokens and the
    same ids, in the same order."""
    inside = net.subnet(port.place).place_named(port.port)
    assert net.place_named(port) is inside, "one place, one list"
    assert ids(net, port) == list(inside.token_ids)


def fire(net: Net, name: str) -> Optional[str]:
    """Fire the transition ``name`` of ``net`` alone, by name, and land it: its name,
    or ``None`` when it is not enabled (``NotEnabledError``). Any other refusal is
    raised, and so is the error of a firing that fails."""
    try:
        firing = run(NetOperations.fire(net, name, wait=True))
    except NotEnabledError:
        return None
    assert firing is not None
    landed(firing)
    return name


def deep_step(net: Net):
    return run(fire_one(net))


def until_rest(net: Net, budget: int = 200) -> list:
    """Deep steps until nothing fires; what each fired."""
    fired = []
    for _ in range(budget):
        step = deep_step(net)
        if step is None:
            return fired
        fired.append(step)
    raise AssertionError("never came to rest")


def told(events) -> list:
    """The events with each landing's duration set to 0, inside a ``Nested`` too,
    so that a firing's records compare whole."""
    def without_duration(event):
        if isinstance(event, Nested):
            return replace(event, event=without_duration(event.event))
        return replace(event, duration_ms=0.0) if isinstance(event, Landed) else event
    return [without_duration(event) for event in events]


# --- takes, reads and surveys on a port ---------------------------------------------------------


def test_place_finds_a_port_by_its_pair_and_refuses_a_subnet_place_named_alone():
    w = world(lobby=(hero("Ada"),))
    assert [token.name for token in w.place(LOBBY).tokens] == ["Ada"]
    assert w.place(LOBBY) is w.place_named(LOBBY)
    with pytest.raises(KeyError, match="subnet place, which holds no tokens of its own"):
        w.place("Level 3")
    with pytest.raises(KeyError, match="the net has no place"):
        w.place(Port("Level 3", "Cellar"))


def test_a_take_arc_takes_the_front_of_a_port():
    w = world(
        Transition("Leave", same, inputs=[Arcs.take("hero", LOBBY)], outputs=[Arcs.output("gone", "Gone")]),
        lobby=[hero("Ada"), hero("Bo")],
    )
    ada = ids(w, LOBBY)[0]
    assert fire(w, "Leave") == "Leave"
    assert names(w, "Gone") == ["Ada"]
    assert names(w, LOBBY) == ["Bo"]
    same_from_both(w, LOBBY)
    gone = ids(w, "Gone")[0]
    assert told(w.drain_events()) == [
        Launched(1, "Leave", ANY, (LaunchedToken("hero", LOBBY, ada, "take"),)),
        Landed(1, "Leave", (ArcToken("gone", "Gone", gone),), 0.0),
    ]


def everyone(heroes: list[Hero]) -> list[Hero]:
    return heroes


def test_a_take_of_all_and_a_reset_arc_take_every_token_of_a_port():
    w = world(
        Transition(
            "All Out", everyone,
            inputs=[Arcs.take("heroes", LOBBY, list_of="all", at_least=1)],
            outputs=[Arcs.output("gone", "Gone", count=Arcs.as_many_as("heroes"))],
        ),
        Transition(
            "Sweep", everyone,
            inputs=[Arcs.take("heroes", HALL, list_of="all")],
            outputs=[Arcs.output("gone", "Gone", count=Arcs.as_many_as("heroes"))],
        ),
        lobby=[hero("Ada"), hero("Bo")], exposed=True,
    )
    assert fire(w, "All Out") == "All Out"
    assert names(w, "Gone") == ["Ada", "Bo"] and names(w, LOBBY) == []
    # A reset arc fires on an empty port too, and takes whatever is there.
    assert fire(w, "Sweep") == "Sweep"
    NestedNets.put(w, HALL, [hero("Cy")])
    assert fire(w, "Sweep") == "Sweep"
    assert names(w, "Gone") == ["Ada", "Bo", "Cy"] and names(w, HALL) == []
    same_from_both(w, LOBBY)
    same_from_both(w, HALL)


def test_a_keyed_take_finds_its_token_in_a_port():
    w = world(
        Transition(
            "Pick a Mage", same,
            inputs=[Arcs.take("hero", LOBBY, filter=Filters.equal("role", "Mage"))],
            outputs=[Arcs.output("gone", "Gone")],
        ),
        lobby=[hero("Ada"), hero("Bo", "Mage"), hero("Cy")],
    )
    ada, bo, cy = ids(w, LOBBY)
    assert fire(w, "Pick a Mage") == "Pick a Mage"
    assert names(w, "Gone") == ["Bo"]
    assert ids(w, LOBBY) == [ada, cy], "every other token where it was, with its id"
    assert fire(w, "Pick a Mage") is None, "no mage left"


def look(tick: int, first: Hero, hall: list[Hero]) -> int:
    return len(hall)


def test_a_read_arc_and_a_survey_arc_read_a_port_and_leave_it_alone():
    w = world(
        Place("Ticks", int, [1]),
        Place("Counts", int),
        Transition(
            "Look", look,
            inputs=[
                Arcs.take("tick", "Ticks"),
                Arcs.read("first", LOBBY),
                Arcs.read("hall", HALL, list_of="all"),
            ],
            outputs=[Arcs.output("counts", "Counts")],
        ),
        lobby=[hero("Ada")],
    )
    before = ids(w, LOBBY)
    assert fire(w, "Look") == "Look"
    assert w.place_named("Counts").tokens == [0], "the survey read an empty port"
    assert ids(w, LOBBY) == before
    assert told(w.drain_events()) == [
        Launched(1, "Look", ANY, (LaunchedToken("tick", "Ticks", 1, "take"), LaunchedToken("first", LOBBY, before[0], "read"))),
        Landed(1, "Look", (ArcToken("counts", "Counts", ids(w, "Counts")[0]),), 0.0),
    ], "nothing taken from a port: its lobby read, its empty hall surveyed"


def heal(tick: int, hero: Hero, mage: Hero) -> Results:
    return Results(hero=hero.model_copy(update={"hp": 99}), mage=PassOn(mage))


def test_a_token_taken_from_a_port_comes_back_new_or_passed_on():
    """Changed, a token comes back to its port as a new token, under the subnet's
    next id and the newest there; passed on, it keeps its id and its position."""
    w = world(
        Place("Ticks", int, [1]),
        Transition(
            "Heal", heal,
            inputs=[
                Arcs.take("tick", "Ticks"),
                Arcs.take("hero", LOBBY),
                Arcs.take("mage", HALL, filter=Filters.equal("role", "Mage")),
            ],
            outputs=[Arcs.output("hero", LOBBY), Arcs.output("mage", HALL, passes_on="mage")],
        ),
        lobby=[hero("Ada"), hero("Dee")], exposed=True,
    )
    NestedNets.put(w, HALL, [hero("Bo"), hero("Cy", "Mage"), hero("Eve")])
    w.drain_events()
    [tick], (ada, dee), hall = ids(w, "Ticks"), ids(w, LOBBY), ids(w, HALL)
    counter = w.subnet("Level 3").next_token_id
    assert fire(w, "Heal") == "Heal"
    assert [(h.name, h.hp) for h in w.place_named(LOBBY).tokens] == [("Dee", 10), ("Ada", 99)]
    assert ids(w, LOBBY) == [dee, counter], "a new token, under the subnet's next id"
    assert names(w, HALL) == ["Bo", "Cy", "Eve"] and ids(w, HALL) == hall, "the mage where it was, with its id"
    same_from_both(w, LOBBY)
    same_from_both(w, HALL)
    assert told(w.drain_events()) == [
        Launched(1, "Heal", ANY, (
            LaunchedToken("tick", "Ticks", tick, "take"),
            LaunchedToken("hero", LOBBY, ada, "take"),
            LaunchedToken("mage", HALL, hall[1], "take"),
        )),
        Landed(1, "Heal", (ArcToken("hero", LOBBY, counter), ArcToken("mage", HALL, hall[1])), 0.0),
    ]


# --- every way of choosing an output onto a port -----------------------------------------------


def split(a: Hero, b: Hero) -> Results:
    return Results(lobby=a, hall=b)


def split_between_levels(a: Hero, b: Hero) -> Results:
    return Results(lobby=a, lobby_2=b)


def route(hero: Hero) -> Union[Hero, Note]:
    return hero if hero.role != "Bard" else Note(text=hero.name)


def send_to_the_hall(hero: Hero) -> Placement:
    return Placement([("hall", hero)])


def test_every_way_of_choosing_an_output_can_choose_a_port():
    w = world(
        Place("Notes", Note),
        Place("Pairs", Hero, [hero("Ada"), hero("Bo")]),
        Transition(
            "Split", split,
            inputs=[Arcs.take("a", "Pairs"), Arcs.take("b", "Pairs")],
            outputs=[Arcs.output("lobby", LOBBY), Arcs.output("hall", HALL)],
        ),
        Transition(
            "Route", route,
            inputs=[Arcs.take("hero", "Door")],
            outputs=[
                Arcs.output("lobby", LOBBY, at_least=0, at_most=1),
                Arcs.output("notes", "Notes", at_least=0, at_most=1),
            ],
        ),
        Transition(
            "Send", same, placement_function=send_to_the_hall,
            inputs=[Arcs.take("hero", "Gone")],
            outputs=[
                Arcs.output("lobby", LOBBY, at_least=0, at_most=1),
                Arcs.output("hall", HALL, at_least=0, at_most=1),
            ],
        ),
        door=[hero("Cy"), hero("Di", "Bard")], exposed=True,
    )
    NestedNets.put(w, "Gone", [hero("Ed")])
    assert fire(w, "Split") == "Split"  # by arc name
    assert names(w, LOBBY) == ["Ada"] and names(w, HALL) == ["Bo"]
    assert fire(w, "Route") == "Route"  # by type: a hero to the lobby
    assert fire(w, "Route") == "Route"  # by type: a bard's note to Notes
    assert names(w, LOBBY) == ["Ada", "Cy"] and w.place_named("Notes").tokens == [Note(text="Di")]
    assert fire(w, "Send") == "Send"  # by a placement function that names the arc to a port
    assert names(w, HALL) == ["Bo", "Ed"]
    same_from_both(w, LOBBY)
    same_from_both(w, HALL)


def test_two_ports_with_one_name_are_two_places():
    w = NetOperations.build([
        Place("Pairs", Hero, [hero("Ada"), hero("Bo")]),
        SubnetPlace("Level 1", level()),
        SubnetPlace("Level 2", level()),
        Transition(
            "Split", split_between_levels,
            inputs=[Arcs.take("a", "Pairs"), Arcs.take("b", "Pairs")],
            outputs=[
                Arcs.output("lobby", Port("Level 1", "Lobby")),
                Arcs.output("lobby_2", Port("Level 2", "Lobby")),
            ],
        ),
    ])
    assert fire(w, "Split") == "Split"
    assert names(w, Port("Level 1", "Lobby")) == ["Ada"]
    assert names(w, Port("Level 2", "Lobby")) == ["Bo"]


# --- ids and keys across the border ------------------------------------------------------------


def test_a_token_keeps_one_id_across_the_border_both_ways():
    w = world(
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        Transition("Leave", same, inputs=[Arcs.take("hero", HALL)], outputs=[Arcs.output("gone", "Gone")]),
        walk=True, door=[hero("Ada")],
    )
    level_id = w.subnet("Level 3").net_id
    inside = (PathStep("Level 3"),)
    assert until_rest(w) == [
        "Enter", InnerFiring(inside, "Walk"), InnerFiring(inside, "Out"), "Leave",
    ]
    assert names(w, "Gone") == ["Ada"]
    events = w.drain_events()
    enter, entered, walk, walked, out, went_out, leave, _left = events
    assert [
        (type(event.event), event.event.firing) if isinstance(event, Nested) else (type(event), event.firing)
        for event in events
    ] == [(Launched, 1), (Landed, 1)] * 2 + [(Launched, 2), (Landed, 2)] * 2, "each firing at both its moments"
    assert all(isinstance(event, Nested) for event in (walk, walked, out, went_out))
    assert [(event.path, event.nested_id) for event in (walk, walked, out, went_out)] == [(inside, level_id)] * 4
    # Into the port from outside, out of it inside: one id.
    assert entered.produced == (ArcToken("lobby", LOBBY, walk.event.tokens[0].id),)
    assert walk.event.tokens == (LaunchedToken("hero", "Lobby", entered.produced[0].id, "take"),)
    # Into the port inside, out of it from outside: one id.
    assert went_out.event.produced == (ArcToken("exit_hall", "Exit Hall", leave.tokens[0].id),)
    assert leave.tokens == (LaunchedToken("hero", HALL, went_out.event.produced[0].id, "take"),)


def test_ids_in_a_port_are_the_subnets_and_stay_in_increasing_order():
    w = world(
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        lobby=[hero("Ada")], door=[hero("Bo"), hero("Cy")], exposed=True,
    )
    outer_next = w.next_token_id
    # The subnet mints, wherever the token comes from: the outer net's firing, the
    # program through the outer net (exposed, so that it takes a write at the pair),
    # the program inside the subnet.
    fire(w, "Enter")
    ctx = RunContext(net=w, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(Extend(LOBBY, [hero("Di")]))
    assert Runner.drain_inbox(ctx) == 1
    with NestedNets.subnet_scope(w, "Level 3") as inside:
        NestedNets.put(inside, "Lobby", [hero("Ed")])
    fire(w, "Enter")
    assert names(w, LOBBY) == ["Ada", "Bo", "Di", "Ed", "Cy"]
    assert ids(w, LOBBY) == [1, 2, 3, 4, 5], "one set of ids, in increasing order"
    assert w.next_token_id == outer_next, "the outer net minted none of them"
    assert w.subnet("Level 3").next_token_id == 6
    same_from_both(w, LOBBY)


def train(hero: Hero) -> Hero:
    return hero.model_copy(update={"hp": 99})


def test_keyed_arcs_and_queries_see_across_the_border_both_ways():
    # The level picks mages out of its lobby, whoever put them there.
    trainer = NetOperations.build([
        Place("Lobby", Hero, port=True, keys=KEYS),
        Place("Exit Hall", Hero, port=True, keys=KEYS),
        Transition(
            "Train a Mage", train,
            inputs=[Arcs.take("hero", "Lobby", filter=Filters.equal("role", "Mage"))],
            outputs=[Arcs.output("exit_hall", "Exit Hall")],
        ),
    ])
    # The world picks trained heroes out of the hall.
    w = NetOperations.build([
        Place("Door", Hero, [hero("Ada"), hero("Bo", "Mage")]),
        SubnetPlace("Level 3", trainer),
        Place("Gone", Hero),
        Transition(
            "Enter", everyone,
            inputs=[Arcs.take("heroes", "Door", list_of="all", at_least=1)],
            outputs=[Arcs.output("lobby", LOBBY, count=Arcs.as_many_as("heroes"))],
        ),
        Transition(
            "Take the Trained", same,
            inputs=[Arcs.take("hero", HALL, filter=Filters.equal("hp", 99))],
            outputs=[Arcs.output("gone", "Gone")],
        ),
    ])
    until_rest(w)
    assert names(w, "Gone") == ["Bo"], "trained inside, taken outside"
    assert names(w, LOBBY) == ["Ada"]
    # Queries from out here read the port, named by its pair.
    ada = ids(w, LOBBY)[0]
    found = Query.matches(w, Filters.equal("role", "Knight"))
    assert [(match.place, match.token_id) for match in found] == [(LOBBY, ada)]
    assert found[0].keys["name"] == "Ada"
    assert Query.distinct(w, "role") == ["Knight"], "the lobby's Ada; Bo has gone, and Gone declares no keys"
    assert [m.place for m in Query.matches(w, places=[LOBBY])] == [LOBBY]
    assert [m.place for m in Query.matches(w, prefix="Lob")] == [LOBBY], "a port by its own name"
    assert Query.matches(w, places=["Level 3"]) == [], "a subnet place holds no tokens"
    assert Query.distinct(w, "name", places=[HALL]) == []


# --- failure -----------------------------------------------------------------------------------


def ambush(hero: Hero, heroes: list[Hero]) -> Hero:
    raise RuntimeError("an ambush")


def test_a_failed_outer_firing_puts_back_what_it_took_from_two_ports():
    w = world(
        Transition(
            "Ambush", ambush,
            inputs=[Arcs.take("hero", LOBBY), Arcs.take("heroes", HALL, list_of="all", at_least=1)],
            outputs=[Arcs.output("gone", "Gone")],
        ),
        lobby=[hero("Ada"), hero("Bo")], hall=[hero("Cy"), hero("Di")],
    )
    lobby, hall = ids(w, LOBBY), ids(w, HALL)
    w.drain_events()
    with pytest.raises(TransitionFailedError) as failed:
        fire(w, "Ambush")
    assert set(failed.value.consumed) == {"hero", "heroes"}
    assert ids(w, LOBBY) == lobby and ids(w, HALL) == hall, "in the places and order they came from"
    same_from_both(w, LOBBY)
    same_from_both(w, HALL)
    taken = (("hero", LOBBY, lobby[0]), ("heroes", HALL, hall[0]), ("heroes", HALL, hall[1]))
    assert w.drain_events() == [
        Launched(1, "Ambush", ANY, tuple(LaunchedToken(arc, place, id, "take") for arc, place, id in taken)),
        Failed(1, "Ambush", "transition_function", "RuntimeError: an ambush", tuple(ArcToken(*token) for token in taken)),
    ]
    # The subnet finds the tokens put back as its own.
    assert len(Query.matches(w.subnet("Level 3"), Filters.equal("name", "Ada"))) == 1


def stumble(hero: Hero) -> Hero:
    raise RuntimeError("a stumble")


def test_a_failed_outer_firing_puts_nothing_into_a_port():
    w = world(
        Transition("Stumble In", stumble, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        lobby=[hero("Ada")], door=[hero("Bo")],
    )
    before = ids(w, LOBBY)
    with pytest.raises(TransitionFailedError):
        fire(w, "Stumble In")
    assert ids(w, LOBBY) == before, "nothing delivered"
    assert names(w, "Door") == ["Bo"], "and Bo is back"
    events = w.drain_events()
    assert [type(event) for event in events] == [Launched, Failed], "the subnet was not touched"


def test_a_failed_firing_inside_a_subnet_is_told_as_an_inner_failure():
    broken = NetOperations.build([
        Place("Lobby", Hero, [hero("Ada")], port=True),
        Place("Arena", Hero),
        Transition("Trip", stumble, inputs=[Arcs.take("hero", "Lobby")], outputs=[Arcs.output("arena", "Arena")]),
    ])
    w = NetOperations.build([SubnetPlace("Level 3", broken)], record_events=True)
    with pytest.raises(TransitionFailedError) as failed:
        deep_step(w)
    assert failed.value.transition_name == "Trip"
    launched, failure = w.drain_events()
    assert all(isinstance(event, Nested) and event.path == (PathStep("Level 3"),) for event in (launched, failure))
    assert launched.event == Launched(1, "Trip", ANY, (LaunchedToken("hero", "Lobby", 1, "take"),))
    assert isinstance(failure.event, Failed)
    assert (failure.event.firing, failure.event.kind, failure.event.put_back) == (1, "transition_function", (ArcToken("hero", "Lobby", 1),))
    assert names(w, LOBBY) == ["Ada"]


# --- the in-flight rule ------------------------------------------------------------------------


def walking_world(door=(), lobby=None, enter=same):
    if lobby is None:
        lobby = (hero("Ada"),)
    return world(
        Transition("Enter", enter, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        walk=True, lobby=lobby, door=door,
    )


class Gate:
    """A transition function that runs on its thread until the gate opens, so that
    its firing is in flight until the test lands it."""

    def __init__(self) -> None:
        self.open = threading.Event()

    def function(self, hero: Hero) -> Hero:
        self.open.wait(5)
        return hero

    def lands(self, net: Net, *firings) -> None:
        self.open.set()
        run(NetOperations.wait(net, list(firings)))


def test_a_firing_in_flight_on_a_port_holds_its_subnet_still():
    gate = Gate()
    w = walking_world(door=[hero("Bo")], enter=gate.function)
    # Enter launched and not landed: its hero out of the door, its transition function
    # running.
    enter = run(NetOperations.fire(w, "Enter"))
    assert w.in_flight == {"Enter"}
    assert NestedNets.held_subnets(w) == {"Level 3": "Enter"}
    assert deep_step(w) is None, "the level has work, but Enter is in flight with a token for its lobby"
    with pytest.raises(SubnetHeldError) as held:
        with NestedNets.subnet_scope(w, "Level 3"):
            pass
    assert (held.value.place, held.value.transition_name) == ("Level 3", "Enter")
    gate.lands(w, enter)
    assert deep_step(w) == InnerFiring((PathStep("Level 3"),), "Walk")
    with NestedNets.subnet_scope(w, "Level 3"):
        pass


@pytest.mark.parametrize("end", ["launch", "cancel"])
def test_a_firing_reserved_on_a_port_holds_its_subnet_still_until_it_ends(end):
    """A firing that waits for its launch holds its tokens from its reservation, so
    the subnet it has an arc on is held still from then: it takes no turn in a deep
    step and refuses a scope, until the firing lands or is cancelled."""
    w = world(
        Transition(
            "Enter", same, waits_for_launch=True,
            inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)],
        ),
        walk=True, lobby=[hero("Ada")], door=[hero("Bo")],
    )
    enter = run(NetOperations.fire(w, "Enter"))
    assert enter.reserved and w.in_flight == set()
    assert NestedNets.held_subnets(w) == {"Level 3": "Enter"}
    assert deep_step(w) is None, "the level has work, but Enter is reserved with a token for its lobby"
    assert names(w, LOBBY) == ["Ada"]
    with pytest.raises(SubnetHeldError) as held:
        with NestedNets.subnet_scope(w, "Level 3"):
            pass
    assert (held.value.place, held.value.transition_name, held.value.reserved) == ("Level 3", "Enter", True)
    assert str(held.value) == (
        f"the subnet of 'Level 3' is held still while firing {enter.id} of transition 'Enter', which has an arc on one "
        f"of its ports, is reserved. Make the change once that firing has ended."
    )
    if end == "launch":
        landed(run(NetOperations.launch(w, "Enter", wait=True)))
    else:
        run(NetOperations.cancel(w, "Enter"))
    assert NestedNets.held_subnets(w) == {}
    assert deep_step(w) == InnerFiring((PathStep("Level 3"),), "Walk")
    with NestedNets.subnet_scope(w, "Level 3"):
        pass


@pytest.mark.parametrize("reserved", [False, True], ids=["in flight", "reserved"])
def test_a_port_token_a_subnet_firing_reads_waits_for_a_taker_of_the_net_around(reserved):
    """A token a firing reads, reserved or in flight, is in use to an arc that takes,
    whichever of the two nets at a port the reader and the taker are in: the taker
    waits for it, and the reader holds nothing else back in the net around."""
    gate = Gate()
    w = NetOperations.build([
        SubnetPlace("Level 3", NetOperations.build([
            Place("Lobby", Hero, [hero("Ada")], port=True),
            Place("Seen", Hero),
            Transition(
                "Look", gate.function, waits_for_launch=reserved,
                inputs=[Arcs.read("hero", "Lobby")], outputs=[Arcs.output("seen", "Seen")],
            ),
        ], template="Level")),
        Place("Door", Hero, [hero("Bo")]),
        Place("Gone", Hero),
        Place("Hall", Hero),
        Transition("Leave", same, inputs=[Arcs.take("hero", LOBBY)], outputs=[Arcs.output("gone", "Gone")]),
        Transition("Greet", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("hall", "Hall")]),
    ], exposed=True)
    level = w.subnet("Level 3")
    assert level is not None
    look = run(NetOperations.fire(level, "Look"))
    assert look.reserved is reserved
    with pytest.raises(TokensBeingReadError, match=(
        "transition 'Leave' waits for a free token: firing 1 of transition 'Look' of net 'Level' reads a token it "
        "would take, until it lands"
    )):
        run(NetOperations.fire(w, "Leave"))
    with pytest.raises(HeldByFiringError, match="firing 1 of transition 'Look' of net 'Level' reads a token there"):
        NestedNets.remove(w, LOBBY, ids(w, LOBBY)[0])
    assert deep_step(w) == "Greet", "Leave waits for Ada, and nothing else is held back"
    assert deep_step(w) is None
    if reserved:
        gate.open.set()
        landed(run(NetOperations.launch(level, "Look", wait=True)))
    else:
        gate.lands(level, look)
    assert fire(w, "Leave") == "Leave"
    assert (names(w, "Gone"), names(w, "Hall"), names(w, LOBBY)) == (["Ada"], ["Bo"], [])


def test_a_sequential_firing_holds_its_subnet_still_while_its_transition_function_runs():
    w = walking_world(door=[hero("Bo")])
    seen = []

    def observe(event, _path, net):
        if net.in_flight:
            seen.append(NestedNets.held_subnets(net).get("Level 3", "free"))

    # Told of each launch of the world's own transitions (``inside`` off: not of the level's).
    NetOperations.observe(w, observe, inside=False)
    ctx = RunContext(net=w)
    while run(run_one(ctx)):
        pass
    assert seen == ["Enter"], "at Enter's launch the level was held"
    assert names(w, HALL) == ["Ada", "Bo"]


def test_a_firing_in_flight_holds_only_the_subnet_it_reaches():
    gate = Gate()
    w = NetOperations.build([
        Place("Door", Hero, [hero("Cy")]),
        SubnetPlace("Level 1", level(walk=True, lobby=[hero("Ada")])),
        SubnetPlace("Level 2", level(walk=True, lobby=[hero("Bo")])),
        Transition(
            "Enter", gate.function,
            inputs=[Arcs.take("hero", "Door")],
            outputs=[Arcs.output("lobby", Port("Level 1", "Lobby"))],
        ),
    ])
    enter = run(NetOperations.fire(w, "Enter"))
    assert deep_step(w) == InnerFiring((PathStep("Level 2"),), "Walk")
    gate.lands(w, enter)


def test_one_firing_on_ports_of_two_subnets_holds_both_still():
    gate = Gate()
    w = NetOperations.build([
        SubnetPlace("Level 1", level(walk=True, lobby=[hero("Ada")], hall=[hero("Cy")])),
        SubnetPlace("Level 2", level(walk=True, lobby=[hero("Bo")])),
        Transition(
            "Transfer", gate.function,
            inputs=[Arcs.take("hero", Port("Level 1", "Exit Hall"))],
            outputs=[Arcs.output("lobby", Port("Level 2", "Lobby"))],
        ),
    ])
    transfer = run(NetOperations.fire(w, "Transfer"))
    assert NestedNets.held_subnets(w) == {"Level 1": "Transfer", "Level 2": "Transfer"}
    assert deep_step(w) is None, "both levels held"
    gate.lands(w, transfer)
    until_rest(w)
    assert names(w, Port("Level 2", "Exit Hall")) == ["Bo", "Cy", "Ada"], (
        "Cy carried over, then Ada walked out of level 1, and over"
    )


# --- stepping ----------------------------------------------------------------------------------


def forward(n: int) -> int:
    return n


def where_fired(step, names: dict) -> str:
    """Where a deep step fired: ``outer`` for the net stepped, else the name of the
    innermost subnet it fired in, ``-`` for nothing."""
    if step is None:
        return "-"
    if isinstance(step, InnerFiring):
        return names[step.path[-1].place]
    return "outer"


def story(net: Net, n: int, names: dict) -> list[str]:
    return [where_fired(deep_step(net), names) for _ in range(n)]


def guild(stepping: Optional[str]) -> Net:
    """An outer net with two jobs of its own (``Inbox -Forward-> Outbox``) and, at
    ``Level``, a level whose lobby holds one hero: two inner firings."""
    subnet = SubnetPlace("Level", level(walk=True, lobby=[hero("Ada")]))
    if stepping is not None:
        subnet = SubnetPlace("Level", subnet.subnet, stepping=stepping)
    return NetOperations.build([
        subnet,
        Place("Inbox", int, [1, 2]),
        Place("Outbox", int),
        Transition("Forward", forward, inputs=[Arcs.take("n", "Inbox")], outputs=[Arcs.output("outbox", "Outbox")]),
    ], record_events=True)


@pytest.mark.parametrize(("stepping", "expected"), [
    (None, ["level", "level", "outer", "outer", "-"]),
    ("inner_first", ["level", "level", "outer", "outer", "-"]),
    ("take_turns", ["outer", "level", "outer", "level", "-"]),
    ("outer_first", ["outer", "outer", "level", "level", "-"]),
    ("passive", ["outer", "outer", "-", "-", "-"]),
])
def test_a_subnet_steps_under_each_rule(stepping, expected):
    g = guild(stepping)
    assert g.place_named("Level").stepping == (stepping or "inner_first")
    assert story(g, 5, {"Level": "level"}) == expected


def test_a_passive_subnet_is_the_programs_to_step():
    g = guild("passive")
    until_rest(g)
    g.drain_events()
    with NestedNets.subnet_scope(g, "Level") as inside:
        fired = deep_step(inside)
    assert fired == "Walk"
    launched, landed = g.drain_events()
    assert [(event.path, type(event.event), event.event.firing, event.event.transition) for event in (launched, landed)] == [
        ((PathStep("Level"),), Launched, 1, "Walk"),
        ((PathStep("Level"),), Landed, 1, "Walk"),
    ], "told by the subnet, lifted"


def test_assigning_stepping_changes_a_subnet_places_rule():
    g = guild(None)
    g.place_named("Level").stepping = "outer_first"
    assert story(g, 5, {"Level": "level"}) == ["outer", "outer", "level", "level", "-"]


def test_two_subnets_with_different_rules_take_their_bands():
    g = NetOperations.build([
        # Declared against the bands' order, as the stepping tests do.
        SubnetPlace("Late", level(walk=True, lobby=[hero("Bo")]), stepping="outer_first"),
        SubnetPlace("Ring", level(walk=True, lobby=[hero("Cy")]), stepping="take_turns"),
        SubnetPlace("Early", level(walk=True, lobby=[hero("Ada")])),
        Place("Inbox", int, [1, 2, 3]),
        Place("Outbox", int),
        Transition("Forward", forward, inputs=[Arcs.take("n", "Inbox")], outputs=[Arcs.output("outbox", "Outbox")]),
    ])
    names = {"Late": "late", "Ring": "ring", "Early": "early"}
    assert story(g, 10, names) == [
        "early", "early", "outer", "ring", "outer", "ring", "outer", "late", "late", "-",
    ]


def sit(hero: Hero) -> Hero:
    return hero


def room_level_world():
    room = NetOperations.build([
        Place("Den", Hero, port=True),
        Place("Seat", Hero),
        Transition("Sit", sit, inputs=[Arcs.take("hero", "Den")], outputs=[Arcs.output("seat", "Seat")]),
    ], template="Test Room")
    a_level = NetOperations.build([
        Place("Lobby", Hero, port=True),
        SubnetPlace("Room", room),
        Transition(
            "Go to the Room", same,
            inputs=[Arcs.take("hero", "Lobby")],
            outputs=[Arcs.output("den", Port("Room", "Den"))],
        ),
    ], template="Test Floor")
    return NetOperations.build([
        Place("Door", Hero, [hero("Ada")]),
        SubnetPlace("Level 3", a_level),
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
    ], record_events=True, template="Test Tower")


def test_a_subnet_inside_a_subnet():
    w = room_level_world()
    room = w.subnet("Level 3").subnet("Room")
    down = (PathStep("Level 3"), PathStep("Room"))
    assert until_rest(w) == [
        "Enter",
        InnerFiring((PathStep("Level 3"),), "Go to the Room"),
        InnerFiring(down, "Sit"),
    ]
    events = w.drain_events()
    _enter, _entered, go, gone, sit_event, sat = events
    assert [
        (type(event.event), event.event.firing) if isinstance(event, Nested) else (type(event), event.firing)
        for event in events
    ] == [(Launched, 1), (Landed, 1)] * 3, "each firing at both its moments, each net counting its own"
    assert go.path == gone.path == (PathStep("Level 3"),)
    assert gone.event.produced == (ArcToken("den", Port("Room", "Den"), 1),), "the level tells its own firing, naming the pair"
    assert (sit_event.path, sit_event.nested_id) == (sat.path, sat.nested_id) == (down, room.net_id)
    assert sit_event.event.tokens == (LaunchedToken("hero", "Den", 1, "take"),)
    assert names(room, "Seat") == ["Ada"]
    assert NestedNets.resolve(w, down) is room
    assert NestedNets.find(w, room.net_id) == (down, room)
    once = Counts(reserved=1, launched=1, landed=1)
    assert FiringCounts.by_transition(room) == {"Sit": once}
    assert FiringCounts.by_transition(w.subnet("Level 3")) == {"Go to the Room": once}
    assert FiringCounts.by_transition(w) == {"Enter": once}, "each net counts its own firings alone"


# --- tokens that carry nets in a port ----------------------------------------------------------


def work(n: int) -> int:
    return n


def hire(worker: Net) -> Net:
    return worker


def test_a_port_may_hold_tokens_that_carry_nets():
    worker = NetOperations.build([
        Place("Todo", int, [1]),
        Place("Done", int),
        Transition("Work", work, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("done", "Done")]),
    ])
    workshop = NetOperations.build([
        Place("Bench", Net, nested=True, port=True),
    ])
    w = NetOperations.build([
        # The yard's worker waits for the hire: the yard is passive.
        Place("Yard", Net, [worker], nested=True, stepping="passive"),
        SubnetPlace("Workshop", workshop),
        Transition(
            "Hire", hire,
            inputs=[Arcs.take("worker", "Yard")],
            outputs=[Arcs.output("bench", Port("Workshop", "Bench"))],
        ),
    ], record_events=True)
    fired = until_rest(w)
    [token] = ids(w, Port("Workshop", "Bench"))
    path = (PathStep("Workshop"), PathStep("Bench", token, ""))
    assert fired == ["Hire", InnerFiring(path, "Work")], "the workshop stepped it, under its own rule for Bench"
    assert FiringCounts.by_transition(worker) == {"Work": Counts(reserved=1, launched=1, landed=1)}
    events = w.drain_events()
    assert [
        (type(e.event), e.event.firing) for e in events
        if isinstance(e, Nested) and e.path == path and e.event.transition == "Work"
    ] == [(Launched, 1), (Landed, 1)]
    assert NestedNets.resolve(w, path) is worker


# --- outside input -----------------------------------------------------------------------------


def test_outside_input_reaches_a_port_through_the_outer_net():
    """Through an exposed outer net: an encapsulated one refuses a write at a pair, since a port
    of its subnet place is none of its own (``tests/test_encapsulated_nets.py``)."""
    encapsulated = world(lobby=[hero("Ada")])
    encapsulated_ctx = RunContext(net=encapsulated, inbox=asyncio.Queue(), strict=True)
    encapsulated_ctx.inbox.put_nowait(Extend(LOBBY, [hero("Bo")]))
    with pytest.raises(EncapsulatedNetError):
        Runner.drain_inbox(encapsulated_ctx)
    assert names(encapsulated, LOBBY) == ["Ada"]
    w = world(lobby=[hero("Ada")], exposed=True)
    w.drain_events()
    ctx = RunContext(net=w, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(Extend(LOBBY, [hero("Bo"), hero("Cy")]))
    ctx.inbox.put_nowait(SetTokens(HALL, [hero("Di")]))
    ctx.inbox.put_nowait(SetTokens(HALL, [hero("Ed")]))
    assert Runner.drain_inbox(ctx) == 3
    assert names(w, LOBBY) == ["Ada", "Bo", "Cy"] and names(w, HALL) == ["Ed"]
    same_from_both(w, LOBBY)
    same_from_both(w, HALL)
    assert w.drain_events() == [
        Added(LOBBY, 2), Added(LOBBY, 3), Added(HALL, 4), Removed(HALL, 4), Added(HALL, 5),
    ], "each change once, in the outer log, naming the pair, with the subnet's ids"
    ctx.inbox.put_nowait(Extend(LOBBY, [7]))
    with pytest.raises(ValueError, match="does not match"):
        Runner.drain_inbox(ctx)
    ctx.inbox.put_nowait(Extend("Level 3", [hero("Fy")]))
    with pytest.raises(ValueError, match="holds no tokens of its own"):
        Runner.drain_inbox(ctx)
    ctx.inbox.put_nowait(Extend(Port("Level 3", "Arena"), [hero("Fy")]))
    with pytest.raises(ValueError, match="unknown place"):
        Runner.drain_inbox(ctx)


def test_nested_nets_put_and_take_reach_a_port_through_an_exposed_outer_net():
    """The program's ``NestedNets.put`` and ``take`` by the pair, through an exposed
    outer net, which takes a write there; an encapsulated one refuses it
    (``test_outside_input_reaches_a_port_through_the_outer_net``)."""
    w = world(exposed=True)
    NestedNets.put(w, LOBBY, [hero("Ada")])
    assert NestedNets.take(w, LOBBY) == [hero("Ada")]
    assert w.drain_events() == [Added(LOBBY, 1), Removed(LOBBY, 1)]
    with pytest.raises(KeyError, match="holds no tokens of its own"):
        NestedNets.put(w, "Level 3", [hero("Bo")])


# --- the events --------------------------------------------------------------------------------


def test_each_change_is_told_once_by_the_net_that_made_it():
    w = walking_world(door=[hero("Bo")], lobby=())
    assert deep_step(w) == "Enter"
    assert w.subnet("Level 3").drain_events() == [], "the subnet told nothing of Enter"
    assert deep_step(w) == InnerFiring((PathStep("Level 3"),), "Walk")
    bo = ids(w.subnet("Level 3"), "Arena")[0]
    inside, level_id = (PathStep("Level 3"),), w.subnet("Level 3").net_id
    assert told(w.drain_events()) == [
        Launched(1, "Enter", ANY, (LaunchedToken("hero", "Door", 1, "take"),)),
        Landed(1, "Enter", (ArcToken("lobby", LOBBY, 1),), 0.0),
        Nested(inside, level_id, Launched(1, "Walk", ANY, (LaunchedToken("hero", "Lobby", 1, "take"),))),
        Nested(inside, level_id, Landed(1, "Walk", (ArcToken("arena", "Arena", bo),), 0.0)),
    ]
    assert w.drain_events() == []


# --- naming, reading and changing --------------------------------------------------------------


def test_a_port_is_named_by_its_subnet_place_and_its_name():
    w = NetOperations.build([
        Place("Lobby", Hero),
        SubnetPlace("Level 1", level()),
        SubnetPlace("Level 2", level(lobby=[hero("Ada")])),
    ])
    own = w.place_named("Lobby")
    assert own is w.places[0], "a name alone finds only the net's own place"
    assert w.place_named(Port("Level 2", "Lobby")) is w.subnet("Level 2").place_named("Lobby")
    assert w.place_named(Port("Level 2", "Arena")) is None, "only ports are reached from outside"
    assert w.place_named(Port("Lobby", "Lobby")) is None
    assert list(MapPlaceNames.to_places(w)) == [
        "Lobby", Port("Level 1", "Lobby"), Port("Level 1", "Exit Hall"),
        Port("Level 2", "Lobby"), Port("Level 2", "Exit Hall"),
    ]
    assert isinstance(w.place_named("Level 1"), SubnetPlace)
    assert w.place_named("Level 1").tokens == ()
    assert w.subnet("Lobby") is None and w.subnet("Nowhere") is None
    with pytest.raises(LookupError):
        with NestedNets.subnet_scope(w, "Lobby"):
            pass
    assert TokenIds.locate(w, 1) is None, "a port's ids are its subnet's, located through it"
    assert TokenIds.locate(w.subnet("Level 2"), 1) == ("Lobby", hero("Ada"))
    assert NestedNets.token_count(w) == 0 and NestedNets.token_count(w.subnet("Level 2")) == 1


# --- saving, restoring and copying -------------------------------------------------------------


@Templates.template("Test Level")
def build_test_level(lobby=()) -> Net:
    return level(walk=True, lobby=lobby, template="Test Level")


@Templates.template("Test World")
def build_test_world(door=(), lobby=()) -> Net:
    """The heroes at its door and in its level's lobby start it."""
    return NetOperations.build([
        Place("Door", Hero, list(door)),
        SubnetPlace("Level 3", build_test_level(lobby)),
        Place("Gone", Hero),
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        Transition("Leave", same, inputs=[Arcs.take("hero", HALL)], outputs=[Arcs.output("gone", "Gone")]),
    ], record_events=True, template="Test World")


Templates.register("Test Room", lambda: room_level_world().subnet("Level 3").subnet("Room"))
Templates.register("Test Floor", lambda: room_level_world().subnet("Level 3"))
Templates.register("Test Tower", room_level_world)


def test_saving_and_restoring_a_net_with_a_subnet():
    w = build_test_world(door=[hero("Ada"), hero("Bo")])
    deep_step(w)  # Ada enters
    deep_step(w)  # and walks into the arena
    saved = NetJson.save(w)
    assert saved["marking"]["Level 3"] == [{
        "template": "Test Level",
        "marking": {"Lobby": [], "Arena": [hero("Ada").model_dump()], "Exit Hall": []},
        "params": {},
        "switched_on": {"Walk": True, "Out": True},
        "stepping": {},
        "counts": {"Walk": {"landed": 1, "failed": 0}},
        "highest_firing": 1,
    }], "a list of one, the subnet in its saved form, and nothing of the ports outside it"
    assert saved["counts"] == {"Enter": {"landed": 1, "failed": 0}}, "the level's Walk is the level's"
    assert set(saved["marking"]) == {"Door", "Level 3", "Gone"}
    again = NetJson.restore(json.loads(json.dumps(saved)))
    assert NetJson.save(again) == saved
    assert again.subnet("Level 3").net_id != w.subnet("Level 3").net_id
    assert saved["stepping"] == {"Level 3": "inner_first"} and again.place_named("Level 3").stepping == "inner_first"
    until_rest(again)
    assert names(again, "Gone") == ["Ada", "Bo"]
    assert w.model_dump(mode="json") == saved, "a net dumps as its saved form"


def test_saving_and_restoring_at_two_depths():
    w = room_level_world()
    deep_step(w)
    deep_step(w)  # Ada at the room's door
    saved = NetJson.save(w)
    floor = saved["marking"]["Level 3"][0]
    assert floor["marking"]["Room"][0]["marking"] == {"Den": [hero("Ada").model_dump()], "Seat": []}
    again = NetJson.restore(json.loads(json.dumps(saved)))
    assert NetJson.save(again) == saved
    until_rest(again)
    assert names(again.subnet("Level 3").subnet("Room"), "Seat") == ["Ada"]


def test_copying_a_net_copies_its_subnets():
    w = room_level_world()
    deep_step(w)
    twin = copy.deepcopy(w)
    assert twin.subnet("Level 3").net_id != w.subnet("Level 3").net_id
    assert twin.subnet("Level 3").subnet("Room").net_id != w.subnet("Level 3").subnet("Room").net_id
    until_rest(twin)
    assert names(twin.subnet("Level 3").subnet("Room"), "Seat") == ["Ada"]
    assert names(w, LOBBY) == ["Ada"], "the original stays where it was"
    assert NetJson.save(NestedNets.duplicate(w)) == NetJson.save(w)


def test_a_subnet_without_a_template_cannot_be_saved():
    w = world(lobby=[hero("Ada")])
    with pytest.raises(TypeError, match="subnet place 'Level 3' holds a net built without a template"):
        NetJson.save(w)
    with pytest.raises(TypeError, match="subnet place 'Level 3'"):
        w.import_marking({})
    assert names(w, LOBBY) == ["Ada"]


def test_loading_a_marking_checks_every_depth_before_changing_anything():
    w = build_test_world(door=[hero("Ada")], lobby=[hero("Bo")])
    for bad, kind in [
        ({"Level 3": {"marking": {}}}, ValueError),
        ({"Level 3": [{"marking": {}}, {"marking": {}}]}, ValueError),
        ({"Level 3": [saved_form(w.subnet("Level 3"), {"Kitchen": []})]}, KeyError),
        ({"Level 3": [saved_form(w.subnet("Level 3"), {"Lobby": [7]})]}, ValueError),
        ({"Level 3": [{**saved_form(w.subnet("Level 3"), {}), "template": "Cabin"}]}, ValueError),
    ]:
        with pytest.raises(kind, match="subnet place 'Level 3'"):
            w.import_marking({"Door": [], **bad})
        assert names(w, "Door") == ["Ada"] and names(w, LOBBY) == ["Bo"], bad
    w.import_marking({"Door": [hero("Cy").model_dump()]})
    assert names(w, "Door") == ["Cy"] and names(w, LOBBY) == [], "a subnet place left out loads empty"


# --- the build errors --------------------------------------------------------------------------


def arc_to(place, argument_type=Hero):
    def function(hero: argument_type) -> Hero:  # type: ignore[valid-type]
        return hero
    return [
        Transition("Leave", function, inputs=[Arcs.take("hero", place)], outputs=[Arcs.output("gone", "Gone")]),
    ]


@pytest.mark.parametrize(("place", "message"), [
    (Port("Level 3", "Kitchen"), "subnet place 'Level 3' has no port 'Kitchen'"),
    (Port("Level 3", "Arena"), "subnet place 'Level 3' has no port 'Arena'"),
    (Port("Door", "Lobby"), "names Port\\('Door', 'Lobby'\\), but 'Door' is not a subnet place"),
    (Port("Nowhere", "Lobby"), "unknown place: Nowhere"),
    ("Level 3", "transition 'Leave' has an arc on subnet place 'Level 3', which holds no tokens of its own"),
])
def test_an_arc_must_name_a_place_or_a_port_the_subnet_has(place, message):
    with pytest.raises(ValueError, match=message):
        world(*arc_to(place))


def test_an_arc_must_fit_its_ports_type():
    with pytest.raises(TypeError, match="from port 'Lobby' of subnet place 'Level 3'"):
        world(*arc_to(LOBBY, int))


def test_a_subnet_place_cannot_be_a_port():
    with pytest.raises(ValueError, match="subnet place 'Room' cannot be a port"):
        SubnetPlace("Room", level(), port=True)


def test_one_net_cannot_stand_in_two_subnet_places():
    shared = level()
    with pytest.raises(ValueError, match="the same net"):
        NetOperations.build([SubnetPlace("A", shared), SubnetPlace("B", shared)])


def test_a_subnet_place_has_a_stepping_rule_of_the_four():
    with pytest.raises(ValueError):
        SubnetPlace("Level 3", level(), stepping="sometimes")


# --- the concurrent runtime --------------------------------------------------------------------


def test_the_concurrent_runtime_runs_a_world_with_a_subnet():
    w = world(
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        Transition("Leave", same, inputs=[Arcs.take("hero", HALL)], outputs=[Arcs.output("gone", "Gone")]),
        walk=True, door=[hero(f"Hero {n}") for n in range(5)],
    )
    summary = run(Runner.run(RunContext(net=w, mode=ExecutionMode.CONCURRENT)))
    assert summary.quiesced
    assert len(names(w, "Gone")) == 5 and names(w, LOBBY) == [] and names(w, HALL) == []
    five = Counts(reserved=5, launched=5, landed=5)
    assert summary.transition_counts == {"Enter": five, "Leave": five}
    assert FiringCounts.by_transition(w.subnet("Level 3")) == {"Walk": five, "Out": five}


def test_the_concurrent_runtime_holds_a_subnet_still_while_a_transition_function_on_its_port_runs():
    inside = level(walk=True)
    quick_landed = asyncio.Event()

    async def slow_enter(hero: Hero) -> Hero:
        await asyncio.wait_for(quick_landed.wait(), 5)
        for _ in range(50):  # rounds enough for a run that did not hold the level still to fire in it
            await asyncio.sleep(0)
        return hero

    w = world(
        Place("Bench", Hero, [hero("Cy")]),
        Transition("Enter", slow_enter, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        Transition("Quick", same, inputs=[Arcs.take("hero", "Bench")], outputs=[Arcs.output("lobby", LOBBY)]),
        door=[hero("Ada")],
    )
    # The world's level is the one the transition functions reach.
    w = NetOperations.build(
        [place.model_copy() if place.name != "Level 3" else SubnetPlace("Level 3", inside) for place in w.places]
        + list(w.transitions),
        record_events=True,
    )
    # The program watches the world: a transition function reads no net of its tree.
    told: list[tuple[str, str, bool]] = []

    def observer(event, path, _net) -> None:
        told.append((type(event).__name__, getattr(event, "transition", ""), bool(path)))
        if told[-1] == ("Landed", "Quick", False):
            quick_landed.set()

    NetOperations.observe(w, observer)
    run(Runner.run(RunContext(net=w, mode=ExecutionMode.CONCURRENT)))
    # Quick lands while Enter is still in flight, so the level has work, Cy in its
    # lobby, and is held still until Enter lands: it launches nothing meanwhile.
    enter = told.index(("Launched", "Enter", False)), told.index(("Landed", "Enter", False))
    assert ("Landed", "Quick", False) in told[enter[0]:enter[1]]
    assert not [each for each in told[enter[0]:enter[1]] if each[0] == "Launched" and each[2]]
    assert [each for each in told[enter[1]:] if each[0] == "Launched" and each[2]], "the level fires after"
    assert names(w, HALL) == ["Cy", "Ada"]


# --- the Graphviz symbol -----------------------------------------------------------------------


def dot_of(net: Net) -> str:
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    return RustworkxGraph.from_net(net).to_dot(node_attr_fn, edge_attr_fn)


def test_a_closed_subnet_place_is_one_rounded_box_with_a_cell_per_port():
    w = NetOperations.build([
        Place("Door", Hero),
        SubnetPlace("Level 3", level(lobby=[hero("Ada"), hero("Bo")], template="Test Level")),
        Place("Gone", Hero),
        Transition("Enter", same, inputs=[Arcs.take("hero", "Door")], outputs=[Arcs.output("lobby", LOBBY)]),
        Transition("Leave", same, inputs=[Arcs.take("hero", HALL)], outputs=[Arcs.output("gone", "Gone")]),
    ])
    dot = dot_of(w)
    assert dot.count("shape=Mrecord") == 1, "one node for the subnet place, none for its ports"
    assert 'label="{Level 3\\n(Test Level)|{<port0> Lobby\\n2|<port1> Exit Hall\\n0}}"' in dot
    assert "Arena" not in dot, "the subnet's own places are not drawn outside"
    lines = dot.splitlines()
    nodes = {line.split(" ")[0]: line for line in lines if " [" in line and "->" not in line}
    index = {name: key for key, line in nodes.items() for name in ("Door", "Level 3", "Gone", "Enter", "Leave")
             if f'label="{name}' in line or f'label="{{{name}' in line}
    assert any(line.startswith(f"{index['Enter']} -> {index['Level 3']} ") and "headport=port0" in line
               for line in lines), "Enter's arrow ends at the lobby's cell"
    assert any(line.startswith(f"{index['Level 3']} -> {index['Leave']} ") and "tailport=port1" in line
               for line in lines), "Leave's arrow starts at the exit hall's cell"


def test_a_port_seen_from_inside_has_one_dotted_ring():
    """One ring, since a second would look like a place inside a place."""
    dot = dot_of(level())
    assert "peripheries" not in dot
    # A label may hold line breaks, so a node's statement runs to its "];".
    nodes = [statement for statement in dot.split("];") if "label=" in statement and "->" not in statement]
    assert [('style="filled,dotted"' in node) for node in nodes] == [True, False, True], "Lobby, Arena, Exit Hall"
    assert "style=filled" in nodes[1] and "dotted" not in nodes[1], "Arena, plainly filled"


def test_a_cell_draws_any_name_as_it_is():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    odd = NetOperations.build([Place('A|b {c} <d> "e"\\', int, [1], port=True)])
    label = NodeLabel.subnet_place(SubnetPlace("x|y", odd))
    assert label == '{x\\|y|{<port0> A\\|b \\{c\\} \\<d\\> \\"e\\"\\\\\\n1}}'


# --- the example: the net ``levels`` ------------------------------------------------------------


def test_the_levels_example_runs_its_own_journey():
    from examples.subnet_places.levels import describe_log, journey, levels
    w = levels()
    events = run(journey(w))
    assert len(describe_log(events)) == 27
    assert [(h.name, h.xp, h.fought) for h in w.place_named("Outside").tokens] == [
        ("Ada", 3, True), ("Bram", 3, True), ("Cato", 3, True),
    ], "1 xp from level 1 and 2 from level 2"
    assert names(w, "Door") == []
    for level_name in ("Level 1", "Level 2"):
        assert NestedNets.token_count(w.subnet(level_name)) == 1 and w.subnet(level_name).place("Gate").tokens == ["open"]
    # The world is built by a plain function, its levels by the registered template:
    # it loads into a world built the same way, and a level is rebuilt by its name.
    again = NetJson.load_into(levels(), json.loads(json.dumps(NetJson.save(w))))
    assert again.subnet("Level 2").params == {"reward": 2}
    assert [h.name for h in again.place_named("Outside").tokens] == ["Ada", "Bram", "Cato"]
    rebuilt = NetJson.restore(json.loads(json.dumps(NetJson.save(w.subnet("Level 2")))))
    assert (rebuilt.template, rebuilt.params) == ("Level", {"reward": 2})


# The one stated run the Python and Rust levels are both held to: the engine's own, the world
# and its two levels in turn, and the world trying its transitions in declared order. A hero is
# ``(name, xp, fought)``; a level's place is ``(level, place)``. Each step is the net that
# fires (``None`` for the world), the transition, the transitions enabled before it
# (the world's, then level 1's, then level 2's), whether the hero it moves keeps its id,
# and the places it changes.
ADA, BRAM, CATO = (("Ada", 0, False), ("Bram", 0, False), ("Cato", 0, False))
L1_LOBBY, L1_ARENA, L1_HALL = ("Level 1", "Lobby"), ("Level 1", "Arena"), ("Level 1", "Exit Hall")
L2_LOBBY, L2_ARENA, L2_HALL = ("Level 2", "Lobby"), ("Level 2", "Arena"), ("Level 2", "Exit Hall")
LEVELS_START = {
    "Door": [ADA, BRAM, CATO], L1_LOBBY: [], L1_ARENA: [], L1_HALL: [],
    L2_LOBBY: [], L2_ARENA: [], L2_HALL: [], "Outside": [],
}
LEVELS_RUN = (
    (None, "Enter", ["Enter"], False, {"Door": [BRAM, CATO], L1_LOBBY: [ADA]}),
    ("Level 1", "Walk In", ["Level 1: Walk In"], True, {L1_LOBBY: [], L1_ARENA: [ADA]}),
    ("Level 1", "Fight", ["Level 1: Fight"], False, {L1_ARENA: [("Ada", 1, True)]}),
    ("Level 1", "Win", ["Level 1: Win"], True, {L1_ARENA: [], L1_HALL: [("Ada", 1, True)]}),
    (None, "Enter", ["Enter"], False, {"Door": [CATO], L1_LOBBY: [BRAM]}),
    ("Level 1", "Walk In", ["Level 1: Walk In"], True, {L1_LOBBY: [], L1_ARENA: [BRAM]}),
    ("Level 1", "Fight", ["Level 1: Fight"], False, {L1_ARENA: [("Bram", 1, True)]}),
    ("Level 1", "Win", ["Level 1: Win"], True, {L1_ARENA: [], L1_HALL: [("Ada", 1, True), ("Bram", 1, True)]}),
    (None, "Enter", ["Enter"], False, {"Door": [], L1_LOBBY: [CATO]}),
    ("Level 1", "Walk In", ["Level 1: Walk In"], True, {L1_LOBBY: [], L1_ARENA: [CATO]}),
    ("Level 1", "Fight", ["Level 1: Fight"], False, {L1_ARENA: [("Cato", 1, True)]}),
    ("Level 1", "Win", ["Level 1: Win"], True,
     {L1_ARENA: [], L1_HALL: [("Ada", 1, True), ("Bram", 1, True), ("Cato", 1, True)]}),
    (None, "Climb", ["Climb"], False,
     {L1_HALL: [("Bram", 1, True), ("Cato", 1, True)], L2_LOBBY: [("Ada", 1, False)]}),
    ("Level 2", "Walk In", ["Level 2: Walk In"], True, {L2_LOBBY: [], L2_ARENA: [("Ada", 1, False)]}),
    ("Level 2", "Fight", ["Level 2: Fight"], False, {L2_ARENA: [("Ada", 3, True)]}),
    ("Level 2", "Win", ["Level 2: Win"], True, {L2_ARENA: [], L2_HALL: [("Ada", 3, True)]}),
    (None, "Climb", ["Climb", "Leave"], False, {L1_HALL: [("Cato", 1, True)], L2_LOBBY: [("Bram", 1, False)]}),
    ("Level 2", "Walk In", ["Leave", "Level 2: Walk In"], True, {L2_LOBBY: [], L2_ARENA: [("Bram", 1, False)]}),
    (None, "Leave", ["Leave", "Level 2: Fight"], False, {L2_HALL: [], "Outside": [("Ada", 3, True)]}),
    ("Level 2", "Fight", ["Level 2: Fight"], False, {L2_ARENA: [("Bram", 3, True)]}),
    ("Level 2", "Win", ["Level 2: Win"], True, {L2_ARENA: [], L2_HALL: [("Bram", 3, True)]}),
    (None, "Climb", ["Climb", "Leave"], False, {L1_HALL: [], L2_LOBBY: [("Cato", 1, False)]}),
    ("Level 2", "Walk In", ["Leave", "Level 2: Walk In"], True, {L2_LOBBY: [], L2_ARENA: [("Cato", 1, False)]}),
    (None, "Leave", ["Leave", "Level 2: Fight"], False,
     {L2_HALL: [], "Outside": [("Ada", 3, True), ("Bram", 3, True)]}),
    ("Level 2", "Fight", ["Level 2: Fight"], False, {L2_ARENA: [("Cato", 3, True)]}),
    ("Level 2", "Win", ["Level 2: Win"], True, {L2_ARENA: [], L2_HALL: [("Cato", 3, True)]}),
    (None, "Leave", ["Leave"], False,
     {L2_HALL: [], "Outside": [("Ada", 3, True), ("Bram", 3, True), ("Cato", 3, True)]}),
)
# Where each transition takes its hero from and puts it.
LEVELS_MOVES = {
    "Enter": ("Door", L1_LOBBY), "Climb": (L1_HALL, L2_LOBBY), "Leave": (L2_HALL, "Outside"),
    "Walk In": ("Lobby", "Arena"), "Fight": ("Arena", "Arena"), "Win": ("Arena", "Exit Hall"),
}


def test_the_levels_follow_their_stated_run():
    """Each transition of the stated run, fired by name in its own net, leaves the
    stated marking. At some markings more than one transition is enabled, the world's
    ``Leave`` beside its ``Climb`` or a level's: the run fires them in the engine's own
    order, and the test checks which are enabled before each firing. The gate of a level is
    open while nobody is in its lobby or its arena. A hero passed on
    within its net keeps its id; a new hero, or one passed on into another net, takes
    an id newer than any that net holds. Then nothing is enabled."""
    from examples.subnet_places.levels import levels
    world = levels()

    def net_of(where: Optional[str]) -> Net:
        return world if where is None else world.subnet(where)

    def place_of(key):
        return world.subnet(key[0]).place_named(key[1]) if isinstance(key, tuple) else world.place_named(key)

    def marking() -> dict:
        return {key: [(h.name, h.xp, h.fought) for h in place_of(key).tokens] for key in LEVELS_START}

    def enabled() -> list[str]:
        names_ = []
        for where in (None, "Level 1", "Level 2"):
            names_ += [
                name if where is None else f"{where}: {name}"
                for name, status in TransitionStatuses.of_net(net_of(where)).items() if status.enabling.enabled
            ]
        return names_

    def newest(net: Net) -> int:
        return max((i for place in net.places if isinstance(place, Place) for i in place.token_ids), default=0)

    assert marking() == LEVELS_START
    expected = dict(LEVELS_START)
    for where, name, enabled_before, keeps_id, changed in LEVELS_RUN:
        assert enabled() == enabled_before, f"enabled before {name}"
        source, target = (part if where is None else (where, part) for part in LEVELS_MOVES[name])
        taken_id = place_of(source).token_ids[0]
        target_net = world.subnet(target[0]) if isinstance(target, tuple) else world
        before = newest(target_net)

        if where is None:
            fired = fire(world, name)
        else:
            with NestedNets.subnet_scope(world, where) as inner:
                fired = fire(inner, name)
        assert fired == name
        expected.update(changed)
        assert marking() == expected, f"the marking after {name}"
        for lobby, arena in ((L1_LOBBY, L1_ARENA), (L2_LOBBY, L2_ARENA)):
            open_ = [] if expected[lobby] or expected[arena] else ["open"]
            assert list(world.subnet(lobby[0]).place("Gate").tokens) == open_, f"the gate of {lobby[0]} after {name}"
        landed_id = place_of(target).token_ids[-1]
        if keeps_id:
            assert landed_id == taken_id, f"{name} passes the hero on under its id"
        else:
            assert landed_id > before, f"{name} gives the hero an id newer than any its net held"
    assert enabled() == [] and deep_step(world) is None, "nothing is enabled at the end"


def test_the_engine_steps_the_levels_through_the_stated_run():
    from examples.subnet_places.levels import levels
    fired = until_rest(levels())
    assert [
        (step.path[0].place, step.transition) if isinstance(step, InnerFiring) else (None, step) for step in fired
    ] == [(where, name) for where, name, *_ in LEVELS_RUN]
