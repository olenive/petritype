"""The order of a topology's edges that a reader may rely on (PROTOCOL.md §5.1,
since 2026-11-28): the same on every read of one net, a reset and a fresh build
included, and among one transition's consuming edges the order in which
``launched.consumed`` and ``failed.consumed`` name the tokens they took.

The whole list is not in declaration order: this library writes every
transition's consuming edges first, then the non-consuming ones by kind, then
the outputs. Each case below names, for the one transition ``T``, its consuming
edges in the order declared and the tokens they take, edge by edge."""

from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from petritype import petri_net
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
)
from petritype.core.keys import Clause, Filter, TakeWhereEdge
from petritype.runner.owner import Owner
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
