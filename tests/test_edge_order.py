"""The order of a topology's edges that a reader may rely on (PROTOCOL.md §5.1,
since 2026-11-28): the same on every read of one net, a reset and a fresh build
included, and among one transition's consuming edges the order in which
``launched.consumed`` and ``failed.consumed`` name the tokens they took.

The whole list is not in declaration order: this library writes every
transition's consuming edges first, then the non-consuming ones by kind, then
the outputs. Each case below names, for the one transition ``T``, its consuming
edges in the order declared and the tokens they take, edge by edge. The last test
holds the same order off the wire, under the library's concurrent driver, which
no runner serves."""

from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from petritype import petri_net
from petritype.core.events import Failed, Fired, Nested
from petritype.core.executable_graph_components import (
    ArgumentEdgeToTransition,
    DrainEdge,
    ExecutableGraph,
    ExecutableGraphOperations,
    FunctionTransitionNode,
    ListPlaceNode,
    MutateEdge,
    ReadEdge,
    ReturnedEdgeFromTransition,
    SnapshotEdge,
    SubnetPlaceNode,
    TransitionFailedError,
)
from petritype.core.keys import Clause, Filter, TakeWhereEdge
from petritype.runner.owner import Owner
from petritype.runtime import ExecutionMode, RunContext, Runner
from petritype.runner.registry import Registry

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)
CONSUMING = {"take", "take_where", "take_all", "drain"}


class Dancer(BaseModel):
    name: str
    role: str


class Ledger(BaseModel):
    dances: int = 0


def role(name: str) -> Filter:
    return Filter((Clause("role", values=(name,)),))


def pair(a: Dancer, b: Dancer) -> str:
    return f"{a.name} and {b.name}"


def gentleman_first(gentleman: Dancer, lady: Dancer) -> str:
    return f"{lady.name} and {gentleman.name}"


def stumble(lady: Dancer, gentleman: Dancer) -> str:
    raise RuntimeError(f"{gentleman.name} treads on {lady.name}'s toes")


def busy(lady: Dancer, ledger: Ledger, hour: int, tune: str, gentleman: Dancer) -> str:
    ledger.dances += 1
    return f"{lady.name} and {gentleman.name} at {hour} to {tune}"


def bond(a: int, b: int, c: int) -> int:
    return a + b + c


def first_and_rest(first: int, rest: list[int]) -> int:
    return first + sum(rest)


def net(function, *edges, output=("Couples", str), restore=False):
    """``T`` running ``function`` over ``edges``, beside a floor with a
    gentleman at its front, so that a keyed take of a lady passes over him."""
    dancers = (("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"))

    @petri_net(name="edge-order")
    def factory() -> ExecutableGraph:
        return ExecutableGraphOperations.construct_graph([
            ListPlaceNode("Floor", Dancer, [Dancer(name=n, role=r) for n, r in dancers], keys=("role",)),
            ListPlaceNode("Radicals", int, [1, 2, 3, 4]),
            ListPlaceNode("Ledger", Ledger, [Ledger()]),
            ListPlaceNode("Clock", int, [9]),
            ListPlaceNode("Band", str, ["waltz"]),
            ListPlaceNode(*output),
            FunctionTransitionNode("T", function),
            *edges,
            ReturnedEdgeFromTransition("T", output[0]),
        ], restore_tokens_on_failure=restore, allow_token_copying=True)
    return factory


LADY, GENTLEMAN = ("take_where", "lady"), ("take_where", "gentleman")
CASES = {
    "a plain take before a keyed take": (
        net(pair, ArgumentEdgeToTransition("Floor", "T", "a"), TakeWhereEdge("Floor", "T", "b", where=role("lady"))),
        [("take", None), LADY], ["Ben", "Ada"]),
    "a keyed take before a plain take": (
        net(pair, TakeWhereEdge("Floor", "T", "a", where=role("lady")), ArgumentEdgeToTransition("Floor", "T", "b")),
        [LADY, ("take", None)], ["Ada", "Ben"]),
    "edges declared in another order than the parameters": (
        net(gentleman_first, TakeWhereEdge("Floor", "T", "lady", where=role("lady")),
            TakeWhereEdge("Floor", "T", "gentleman", where=role("gentleman"))),
        [LADY, GENTLEMAN], ["Ada", "Ben"]),
    "three plain takes": (
        net(bond, ArgumentEdgeToTransition("Radicals", "T", "c"), ArgumentEdgeToTransition("Radicals", "T", "a"),
            ArgumentEdgeToTransition("Radicals", "T", "b"), output=("Molecules", int)),
        [("take", None)] * 3, ["1", "2", "3"]),
    "a take and a drain behind it on one place": (
        net(first_and_rest, ArgumentEdgeToTransition("Radicals", "T", "first"), DrainEdge("Radicals", "T", "rest"),
            output=("Molecules", int)),
        [("take", None), ("drain", None)], ["1", "2", "3", "4"]),
    "a failed firing that puts its tokens back": (
        net(stumble, TakeWhereEdge("Floor", "T", "lady", where=role("lady")),
            TakeWhereEdge("Floor", "T", "gentleman", where=role("gentleman")), restore=True),
        [LADY, GENTLEMAN], ["Ada", "Ben"]),
    "non-consuming edges declared between the takes": (
        net(busy, TakeWhereEdge("Floor", "T", "lady", where=role("lady")), MutateEdge("Ledger", "T", "ledger"),
            SnapshotEdge("Clock", "T", "hour"), ReadEdge("Band", "T", "tune"),
            TakeWhereEdge("Floor", "T", "gentleman", where=role("gentleman"))),
        [LADY, GENTLEMAN], ["Ada", "Ben"]),
}


class Driver:
    """The net loaded in an ``Owner`` of its own, every launch landed inline."""

    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.count = 0

    async def send(self, method: str, params: dict | None = None) -> list[dict]:
        self.count += 1
        out = await self.owner.handle({"id": str(self.count), "method": method, "params": params or {}}, NOW)
        lines = list(out.lines)
        while out.launch is not None:
            out = await self.owner.completed(await out.launch.coroutine, NOW)
            lines.extend(out.lines)
        return lines

    async def state(self) -> dict:
        return (await self.send("get_state"))[-1]["result"]

    @staticmethod
    async def loaded(factory) -> "Driver":
        driver = Driver(factory)
        await driver.send("load", {"net": "edge-order"})
        return driver


def name_of(place: str, label: str) -> str:
    """A dancer by name, a radical by its number."""
    return Dancer.model_validate_json(label).name if place == "Floor" else label


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=list(CASES))
async def test_a_transitions_consuming_edges_name_their_tokens_in_the_order_the_topology_lists_them(case):
    factory, entries, taken = CASES[case]
    driver = await Driver.loaded(factory)
    before = await driver.state()
    edges = before["topology"]["edges"]
    consuming = [edge for edge in edges if edge["direction"] == "in" and edge.get("kind") in CONSUMING]
    assert [
        (edge["kind"], edge["filter"]["clauses"][0]["values"][0] if "filter" in edge else None) for edge in consuming
    ] == entries, "the consuming edges, in the order declared"

    names = {
        (place, token["id"]): name_of(place, token["label"])
        for place, entry in before["marking"]["places"].items() for token in entry["tokens"]
    }
    told = [line for line in await driver.send("step") if line.get("method") in ("launched", "failed")]
    assert [line["method"] for line in told] == ["launched", "failed"] if case.startswith("a failed") else ["launched"]
    for line in told:
        assert [names[(place, token)] for place, token in line["params"]["consumed"]] == taken, line

    assert (await driver.state())["topology"]["edges"] == edges, "the same on the next read"
    await driver.send("reset")
    assert (await driver.state())["topology"]["edges"] == edges, "and after a reset"
    assert (await (await Driver.loaded(factory)).state())["topology"]["edges"] == edges, "and when built afresh"


# --- off the wire: the library's concurrent driver ------------------------------------------


def dance(lady: Dancer, gentleman: Dancer) -> str:
    """The conformance ballroom's dance (PROTOCOL.md §11), which fails for Fred."""
    if gentleman.name == "Fred":
        raise RuntimeError(f"{gentleman.name} treads on {lady.name}'s toes")
    return f"{lady.name} and {gentleman.name}"


def form_a_set(first: str, second: str) -> str:
    return f"{first} with {second}"


def ballroom(*dancers: tuple[str, str]) -> ExecutableGraph:
    """The conformance ballroom (PROTOCOL.md §11) with ``dancers`` on its floor:
    ``Dance`` takes a lady and then a gentleman through two keyed edges, and ``Form a
    Set`` two couples through two plain takes."""
    return ExecutableGraphOperations.construct_graph([
        ListPlaceNode("Floor", Dancer, [Dancer(name=n, role=r) for n, r in dancers], keys=("role",)),
        ListPlaceNode("Couples", str),
        ListPlaceNode("Sets", str),
        FunctionTransitionNode("Form a Set", form_a_set),
        ArgumentEdgeToTransition("Couples", "Form a Set", "first"),
        ArgumentEdgeToTransition("Couples", "Form a Set", "second"),
        ReturnedEdgeFromTransition("Form a Set", "Sets"),
        FunctionTransitionNode("Dance", dance),
        TakeWhereEdge("Floor", "Dance", "lady", where=role("lady")),
        TakeWhereEdge("Floor", "Dance", "gentleman", where=role("gentleman")),
        ReturnedEdgeFromTransition("Dance", "Couples"),
    ], restore_tokens_on_failure=True)


# Where the ballroom stands: the net the driver runs, or a net inside it.
PLACEMENTS = {
    "the net run": lambda room: room,
    "a token's net": lambda room: ExecutableGraphOperations.construct_graph([
        ListPlaceNode("Halls", ExecutableGraph, [room], nested=True),
    ]),
    "a subnet": lambda room: ExecutableGraphOperations.construct_graph([SubnetPlaceNode("Ballroom", room)]),
}


def placed(where: str, *dancers: tuple[str, str]) -> tuple[ExecutableGraph, dict]:
    """The ballroom with ``dancers``, placed as ``where`` says and recording events,
    and the dancers' names by their ids on its floor."""
    room = ballroom(*dancers)
    floor = room.place_named("Floor")
    names = {("Floor", token_id): dancer.name for token_id, dancer in zip(floor.token_ids, floor.tokens)}
    graph = PLACEMENTS[where](room)
    graph.record_events = True
    return graph, names


def firings(graph: ExecutableGraph) -> list:
    """The ``Fired`` and ``Failed`` records drained from ``graph``, an inner net's unwrapped."""
    events = [event.event if isinstance(event, Nested) else event for event in graph.drain_events()]
    return [event for event in events if isinstance(event, (Fired, Failed))]


@pytest.mark.asyncio
@pytest.mark.parametrize("where", PLACEMENTS, ids=list(PLACEMENTS))
async def test_the_concurrent_driver_names_a_firings_tokens_in_the_order_of_its_consuming_edges(where):
    """The protocol has no concurrent mode, so this holds the order off the wire: under
    ``ExecutionMode.CONCURRENT`` a firing's ``Fired`` and ``Failed`` name its tokens in
    the order of its consuming edges (PROTOCOL.md §5.1), the lady's keyed take before the
    gentleman's though a gentleman stands in front, and of two plain takes the first the
    front couple; in the net the driver runs and in a net inside it."""
    graph, names = placed(where, ("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"))
    assert (await Runner.run(RunContext(graph=graph, mode=ExecutionMode.CONCURRENT))).quiesced
    fired = firings(graph)
    dances = [event for event in fired if event.transition == "Dance"]
    assert [[names[pair] for pair in event.consumed] for event in dances] == [["Ada", "Ben"], ["Cleo", "Dan"]]
    (formed,) = [event for event in fired if event.transition == "Form a Set"]
    assert formed.consumed == tuple(pair for event in dances for pair in event.produced), "the front couple first"

    graph, names = placed(where, ("Fred", "gentleman"), ("Eve", "lady"))
    with pytest.raises(TransitionFailedError):
        await Runner.run(RunContext(graph=graph, mode=ExecutionMode.CONCURRENT))
    (failed,) = firings(graph)
    assert isinstance(failed, Failed) and failed.restored
    assert [names[pair] for pair in failed.consumed] == ["Eve", "Fred"]
