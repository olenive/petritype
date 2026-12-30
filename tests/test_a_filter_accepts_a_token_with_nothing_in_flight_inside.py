"""The standard filter ``Filters.nothing_in_flight_inside`` (rules/arcs.md 12): an arc takes
only a token none of whose nets has a firing in flight, at any depth, so that a transition
that only passes its tokens on waits for the work inside. Its transition's status names the
firing waited for; it is refused where a place holds no nets, drawn at its arc and told on
the wire. No test sleeps: functions wait at gates."""

import asyncio
import json
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, ExecutionMode, Filter, Filters, Firable, Guards, Key, Net, NetOperations, PassOn, PathStep, Place, Port, Query,
    RunContext, Runner, SubnetPlace, Transition, TransitionStatuses, petri_net,
)
from petritype.core.filters import FilterJson
from petritype.core.net_components import NotEnabledError
from petritype.plotting.rustworkx_to_graphviz import ArcMarks, NodeLabel
from petritype.runner.protocol import ErrorCode
from tests.test_a_token_is_moved_while_a_function_runs_in_its_net import Work, deeper, hall, how_many, pass_on, player, tokens
from tests.test_runner_owner import Harness, result
from firing_helpers import after_its_turn

NOTHING = Filters.nothing_in_flight_inside()


def moves(filter: Filter = NOTHING, **declared: Any) -> Transition:
    return Transition("Assign", pass_on, inline=True, inputs=[Arcs.take("x", "Waiting", filter=filter)],
                      outputs=[Arcs.output("q", "Lobby", passes_on="x")], **declared)


def two(first: Net, second: Net, *transitions: Transition, **place: Any) -> Net:
    return NetOperations.build([
        Place("Waiting", Net, [first, second], nested=True, autonomous=False, **place),
        Place("Lobby", Net, nested=True, autonomous=False), Place("Out", int), *transitions,
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1, 2])
async def test_the_transition_waits_for_the_work_inside_and_its_status_names_the_firing(depth):
    load = Work()
    work = player(load)
    net = hall(deeper(work, depth), moves())
    loading = await NetOperations.fire(work, "Load")
    status = TransitionStatuses.of(net, "Assign")
    assert not status.enabling.enabled and status.held_back is None and not status.firable
    waited = status.waiting_for_work_inside
    assert waited is not None and waited == TransitionStatuses.of_net(net)["Assign"].waiting_for_work_inside
    assert (waited.arc, waited.token.place, waited.token.id) == ("x", "Waiting", 1)
    assert (waited.holder.firing, waited.holder.transition, waited.holder.state) == (loading.id, "Load", "in_flight")
    assert waited.holder.path == (PathStep("Waiting", 1, ""), *[PathStep("Seats", 1, "")] * depth)
    assert await NetOperations.fire(net) is None
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(net, "Assign")
    inside = ", a net inside net 'Team'" if depth else ""
    assert (
        f"it waits for work inside a token to end: a firing of transition 'Load' is in flight in net 'Player'{inside}, "
        f"which token 1 at place 'Waiting' carries, until it lands"
    ) in str(refused.value)
    assert refused.value.waiting_for_work_inside == waited and refused.value.held_back is None
    load.go.release()
    await NetOperations.wait(work, [loading])
    status = TransitionStatuses.of(net, "Assign")
    assert status.enabling.enabling_degree == 1 and status.waiting_for_work_inside is None
    assert (await NetOperations.fire(net, "Assign")).outcome.landed


@pytest.mark.asyncio
async def test_a_token_refused_is_passed_over_and_the_next_is_taken():
    load = Work()
    busy, free = player(load), player(load)
    net = two(busy, free, moves())
    loading = await NetOperations.fire(busy, "Load")
    status = TransitionStatuses.of(net, "Assign")
    assert status.enabling.enabling_degree == 1 and status.waiting_for_work_inside is None
    await NetOperations.fire(net, "Assign")
    assert tokens(net, "Lobby") == [free] and tokens(net, "Waiting") == [busy]
    assert TransitionStatuses.of(net, "Assign").waiting_for_work_inside is not None
    load.go.release()
    await NetOperations.wait(busy, [loading])


@pytest.mark.asyncio
async def test_a_firing_reserved_or_between_tries_is_not_counted():
    def fails(x: int) -> int:
        raise ValueError("no")

    for declared, function in (({"waits_for_launch": True}, lambda x: x), ({"tries": 2, "inline": True}, fails)):
        work = player(function, **declared)
        net = hall(work, moves())
        firing = await NetOperations.fire(work, "Load")
        assert firing.reserved or firing.between_tries
        assert TransitionStatuses.of(net, "Assign").enabling.enabling_degree == 1
        assert (await NetOperations.fire(net, "Assign")).outcome.landed and tokens(net, "Lobby") == [work]


@pytest.mark.asyncio
@pytest.mark.parametrize("join", [
    lambda key: Filters.all_of(NOTHING, key), lambda key: Filters.all_of(Filters.all_of(key, NOTHING)),
], ids=["before", "within"])
async def test_joined_with_a_key_only_a_token_the_other_filter_accepts_is_waited_for(join):
    """Both nets are at work, and the first has no more to load: the second is waited for."""
    load = Work()
    first, second = player(load), player(load, asks=(1, 2))
    net = two(first, second, moves(join(Filters.equal("asks", 1))),
              keys={"asks": Key(lambda net: len(net.place("Ask").tokens), int)})
    loads = [await NetOperations.fire(each, "Load") for each in (first, second)]
    waited = TransitionStatuses.of(net, "Assign").waiting_for_work_inside
    assert waited is not None and waited.token.id == 2
    load.go.release(2)
    await NetOperations.wait(first, loads[:1])
    await NetOperations.wait(second, loads[1:])
    await NetOperations.fire(net, "Assign")
    assert tokens(net, "Lobby") == [second] and tokens(net, "Waiting") == [first]


@pytest.mark.asyncio
@pytest.mark.counts_calls
async def test_a_designer_s_filter_joined_is_asked_once_of_a_token_and_the_status_asks_no_more():
    asked: list[Net] = []

    def known(net: Net) -> bool:
        asked.append(net)
        return net is second

    load = Work()
    first, second = player(load), player(load)
    net = two(first, second, moves(Filters.all_of(NOTHING, Filters.function(known))))
    loads = [await NetOperations.fire(each, "Load") for each in (first, second)]
    del asked[:]
    waited = TransitionStatuses.of(net, "Assign").waiting_for_work_inside
    assert waited is not None and waited.token.id == 2 and asked == [first, second]
    assert TransitionStatuses.of(net, "Assign").waiting_for_work_inside == waited and asked == [first, second]
    load.go.release(2)
    await NetOperations.wait(first, loads[:1])
    await NetOperations.wait(second, loads[1:])


@pytest.mark.asyncio
async def test_an_arc_of_all_takes_those_with_nothing_in_flight_and_waits_for_its_least():
    load = Work()
    busy, free = player(load), player(load)

    def all_of_them(at_least: int) -> Transition:
        return Transition(f"Take {at_least}", how_many, inline=True, outputs=[Arcs.output("n", "Out")], inputs=[
            Arcs.take("x", "Waiting", list_of="all", at_least=at_least, filter=NOTHING)])

    net = two(busy, free, all_of_them(0), all_of_them(1))
    loading = await NetOperations.fire(busy, "Load")
    assert (await NetOperations.fire(net, "Take 1")).outcome.landed
    assert tokens(net, "Waiting") == [busy] and tokens(net, "Out") == [1]
    statuses = TransitionStatuses.of_net(net)
    assert statuses["Take 1"].waiting_for_work_inside is not None
    assert statuses["Take 0"].enabling.enabled and statuses["Take 0"].waiting_for_work_inside is None
    load.go.release()
    await NetOperations.wait(busy, [loading])


@pytest.mark.asyncio
async def test_a_status_tells_nothing_where_the_transition_waits_for_nothing_inside():
    """Where it is switched off, its place is empty, its guard refuses the token, or the
    filter is an inhibitor arc's."""
    load = Work()
    work = player(load)
    net = hall(work, moves(), Transition("Guarded", lambda x: 1, guard=Guards.function(lambda x: False, name="never"),
                                         inputs=[Arcs.take("x", "Waiting")], outputs=[Arcs.output("n", "Out")]),
               Transition("Empty", lambda x: 1, inputs=[Arcs.take("x", "Lobby", filter=NOTHING)], outputs=[Arcs.output("n", "Out")]),
               Place("Go", int, [1]),
               Transition("Unless", lambda go: go, inputs=[Arcs.take("go", "Go"), Arcs.inhibit("x", "Waiting", filter=NOTHING)],
                          outputs=[Arcs.output("n", "Out")]))
    assert not TransitionStatuses.of(net, "Unless").enabling.enabled
    loading = await NetOperations.fire(work, "Load")
    NetOperations.switch_off(net, "Assign")
    statuses = TransitionStatuses.of_net(net)
    assert [status.waiting_for_work_inside for status in statuses.values()] == [None] * 4
    assert statuses["Unless"].enabling.enabled, "it counts the tokens the filter accepts, none now"
    load.go.release()
    await NetOperations.wait(work, [loading])


@pytest.mark.asyncio
@pytest.mark.parametrize("arc", [
    Arcs.take("x", "Waiting", list_of="all", filter=NOTHING), Arcs.inhibit("busy", "Waiting", filter=NOTHING),
    Arcs.take("x", "Waiting", filter=NOTHING),
], ids=["an arc that needs no token", "an inhibitor arc", "an arc that has accepted one"])
async def test_a_status_tells_nothing_of_an_arc_that_keeps_its_transition_waiting_for_nothing(arc):
    """The transition has no binding for want of a token in an empty place."""
    load = Work()
    busy, free = player(load), player(load)

    def one(go: int, x: Any = None) -> int:
        return go

    def every(go: int, x: list[Net]) -> int:
        return go

    net = NetOperations.build([
        Place("Waiting", Net, [busy, free] if arc.list_of is None and arc.does == "take" else [busy], nested=True, autonomous=False),
        Place("Go", int), Place("Out", int),
        Transition("Take", every if arc.list_of == "all" else one, inputs=[Arcs.take("go", "Go"), arc], outputs=[Arcs.output("n", "Out")]),
    ])
    loading = await NetOperations.fire(busy, "Load")
    status = TransitionStatuses.of(net, "Take")
    assert not status.enabling.enabled and status.waiting_for_work_inside is None
    load.go.release()
    await NetOperations.wait(busy, [loading])


@pytest.mark.asyncio
async def test_it_holds_no_net_still():
    load = Work()
    work = player(load, asks=(1, 2), auto_concurrency=2)
    net = hall(work, moves())
    loads = [await NetOperations.fire(work, "Load")]
    assert await NetOperations.step(net) == [] and Firable.holder(work) is None
    loads.append(await NetOperations.fire(work, "Load"))
    load.go.release(2)
    await NetOperations.wait(work, loads)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
async def test_a_run_moves_the_token_once_the_work_inside_has_landed(mode):
    work = player(lambda x: x)
    net = after_its_turn(hall(work, moves(), autonomous=True, lobby=False))
    await asyncio.wait_for(Runner.run(RunContext(net, mode=mode)), 10)
    assert tokens(net, "Lobby") == [work] and tokens(work, "Data") == [1]


@pytest.mark.asyncio
async def test_at_a_port_the_status_names_the_token_by_the_pair():
    load = Work()
    work = player(load)
    room = NetOperations.build([Place("Door", Net, [work], nested=True, port=True, autonomous=False)])
    net = NetOperations.build([
        SubnetPlace("Room", room), Place("Lobby", Net, nested=True),
        Transition("Assign", pass_on, inputs=[Arcs.take("x", Port("Room", "Door"), filter=NOTHING)],
                   outputs=[Arcs.output("q", "Lobby", passes_on="x")]),
    ])
    loading = await NetOperations.fire(work, "Load")
    waited = TransitionStatuses.of(net, "Assign").waiting_for_work_inside
    assert waited is not None and waited.token.place == Port("Room", "Door")
    assert waited.holder.path == (PathStep("Room"), PathStep("Door", 1, ""))
    load.go.release()
    await NetOperations.wait(work, [loading])


# --- declared, drawn, asked elsewhere -------------------------------------------------------------------


@pytest.mark.parametrize("filter", [NOTHING, Filters.all_of(Filters.present("zone"), NOTHING)])
def test_it_is_refused_at_a_place_that_holds_no_nets(filter):
    with pytest.raises(ValueError, match=(
        "input arc 'x' of transition 'Go': filter 'nothing_in_flight_inside' asks of the nets a token carries, and "
        "'In' holds no nets"
    )):
        NetOperations.build([
            Place("In", int, keys={"zone": Key(lambda x: x, int)}), Place("Out", int),
            Transition("Go", lambda x: x, inputs=[Arcs.take("x", "In", filter=filter)], outputs=[Arcs.output("y", "Out")]),
        ])


def test_it_has_no_members_and_is_written_and_read_by_its_name():
    assert FilterJson.write(NOTHING) == {"function": "nothing_in_flight_inside"}
    assert FilterJson.read({"function": "nothing_in_flight_inside"}, by_name=False) == NOTHING and NOTHING.is_standard
    with pytest.raises(ValueError, match="filter 'nothing_in_flight_inside' has no key"):
        FilterJson.read({"function": "nothing_in_flight_inside", "key": "zone"}, by_name=False)
    with pytest.raises(ValueError, match="'nothing_in_flight_inside' is a standard filter's or guard's name"):
        Filters.function(lambda x: True, name="nothing_in_flight_inside")


def test_it_is_drawn_dashed_with_its_words_at_the_arc():
    alone = ArcMarks.of(Arcs.take("x", "Waiting", filter=NOTHING))
    assert alone["style"] == "dashed" and alone["taillabel"] == '"nothing in flight inside"'
    joined = Filters.all_of(Filters.equal("zone", 7), NOTHING)
    every = ArcMarks.of(Arcs.take("x", "Waiting", list_of="all", at_most=5, filter=joined, cancels_reserved=True), chosen=True)
    assert every["taillabel"] == '"cancels reserved\\nchosen\\nnothing in flight inside\\n0..5"'
    assert every["tooltip"].startswith("zone = 7 and nothing in flight inside")
    assert "taillabel" not in ArcMarks.of(Arcs.take("x", "Waiting", filter=Filters.equal("zone", 7)))
    assert NodeLabel.filter_label(NOTHING) == "nothing in flight inside"


def test_a_query_does_not_take_it():
    net = hall(player(lambda x: x))
    with pytest.raises(ValueError, match="is for an arc, whose transition waits for work inside a token to end"):
        Query.matches(net, NOTHING)


GATE = threading.Event()


def held(x: int) -> int:
    assert GATE.wait(10), "the test never opened the gate"
    return x


@petri_net(name="waiting hall")
def waiting_hall() -> Net:
    return after_its_turn(hall(player(held), Transition(
        "Assign", lambda x: PassOn(x), inputs=[Arcs.take("x", "Waiting", filter=NOTHING)],
        outputs=[Arcs.output("q", "Lobby", passes_on="x")]), autonomous=True))


@pytest.mark.asyncio
async def test_the_wire_tells_the_filter_and_what_the_transition_waits_for():
    GATE.clear()
    harness = Harness(waiting_hall)
    await harness.loaded("waiting hall")
    state = result(await harness.send("get_state"))
    [arc] = [arc for arc in state["topology"]["arcs"] if arc["name"] == "x"]
    assert arc["filter"] == {"function": "nothing_in_flight_inside"}
    nested_id = state["marking"]["places"]["Waiting"]["tokens"][0]["nets"][0]["nested_id"]
    lines = await harness.send("fire", land=False)
    waited = {
        "arc": "x", "token": {"place": "Waiting", "id": "1"},
        "holder": {"firing": 1, "transition": "Load", "path": [{"place": "Waiting", "token": "1", "net": ""}],
                   "nested_id": nested_id, "state": "in_flight"},
    }
    [told] = [line["params"]["transitions"] for line in lines if line.get("method") == "enabled" and line["params"]["transitions"]]
    assert told["Assign"]["waiting_for_work_inside"] == waited and told["Assign"]["enabling_degree"] == 0
    state = result(await harness.send("get_state", land=False))
    assert state["transitions"]["Assign"]["waiting_for_work_inside"] == waited
    refused = (await harness.send("fire", {"transition": "Assign"}, land=False))[-1]["error"]
    assert refused["code"] == "not_enabled" and f"in flight in net 'Player' (nested_id {nested_id})" in refused["message"], refused
    GATE.set()
    lines = await harness.land()
    [told] = [line["params"]["transitions"] for line in lines if line.get("method") == "enabled" and line["params"]["transitions"]]
    assert told["Assign"]["enabling_degree"] == 1 and "waiting_for_work_inside" not in told["Assign"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["query", "set_filter"])
async def test_a_query_and_a_connection_s_filter_over_the_wire_do_not_take_it(method):
    harness = Harness(waiting_hall)
    await harness.loaded("waiting hall")
    [refused] = await harness.send(method, {"filter": json.loads('{"function": "nothing_in_flight_inside"}')})
    assert refused["error"]["code"] == ErrorCode.INVALID_PARAMS.value
    assert "'nothing_in_flight_inside' is an arc's filter" in refused["error"]["message"]
