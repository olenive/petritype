"""The order of a topology's arcs (PROTOCOL.md §5.1): transition by transition,
its input arcs as declared with its inhibitor arcs after the others, then its
outputs, as the Rust runner writes them, and the drawing likewise; the same on
every read of one net, a reset and a fresh build included; and the order in
which ``launched.tokens`` names the tokens a firing took and read, input arc by
input arc as declared, and ``failed.put_back`` the tokens it put back.

Each case below names, for the one transition ``T``, its consuming arcs in the
order declared, and what its launch lists, arc by arc: the arc, the token and
whether the arc took or read it. The last test holds the same order off the wire,
under the library's concurrent driver, which no runner serves."""

from unittest.mock import ANY

import pytest
from pydantic import BaseModel

from petritype import Results, petri_net
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken, Nested
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    OutputArc,
    Transition,
    Place,
    SubnetPlace,
    TransitionFailedError,
)
from petritype.core.filters import Filter, Filters
from petritype.runner.owner import Owner
from petritype.runtime import ExecutionMode, RunContext, Runner
from petritype.runner.registry import Registry


class Dancer(BaseModel):
    name: str
    role: str


def role(name: str) -> Filter:
    return Filters.equal("role", name)


def pair(a: Dancer, b: Dancer) -> str:
    return f"{a.name} and {b.name}"


def gentleman_first(gentleman: Dancer, lady: Dancer) -> str:
    return f"{lady.name} and {gentleman.name}"


def stumble(lady: Dancer, gentleman: Dancer) -> str:
    raise RuntimeError(f"{gentleman.name} treads on {lady.name}'s toes")


def busy(lady: Dancer, hour: int, tune: str, gentleman: Dancer) -> str:
    return f"{lady.name} and {gentleman.name} at {hour} to {tune}"


def bond(a: int, b: int, c: int) -> int:
    return a + b + c


def first_and_rest(first: int, rest: list[int]) -> int:
    return first + sum(rest)


def net(function, *arcs, output=("Couples", str)):
    """``T`` running ``function`` over ``arcs``, beside a floor with a
    gentleman at its front, so that a keyed take of a lady passes over him."""
    dancers = (("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"))

    @petri_net(name="arc-order")
    def factory() -> Net:
        return NetOperations.build([
            Place("Floor", Dancer, [Dancer(name=n, role=r) for n, r in dancers], keys=("role",)),
            Place("Radicals", int, [1, 2, 3, 4]),
            Place("Clock", int, [9]),
            Place("Band", str, ["waltz"]),
            Place(*output),
            Transition("T", function, inputs=arcs, outputs=[Arcs.output(output[0].lower(), output[0])]),
        ])
    return factory


def took(*tokens: tuple[str, str]) -> list[tuple[str, str, str]]:
    """What a launch lists for tokens taken, each given as ``(arc, token)``."""
    return [(arc, token, "take") for arc, token in tokens]


# Each consuming arc as the topology lists it: its name, its count and the role its filter takes.
LADY, GENTLEMAN = ("lady", None, "lady"), ("gentleman", None, "gentleman")
CASES = {
    "a plain take before a keyed take": (
        net(pair, Arcs.take("a", "Floor"), Arcs.take("b", "Floor", filter=role("lady"))),
        [("a", None, None), ("b", None, "lady")], took(("a", "Ben"), ("b", "Ada"))),
    "a keyed take before a plain take": (
        net(pair, Arcs.take("a", "Floor", filter=role("lady")), Arcs.take("b", "Floor")),
        [("a", None, "lady"), ("b", None, None)], took(("a", "Ada"), ("b", "Ben"))),
    "arcs declared in another order than the parameters": (
        net(gentleman_first, Arcs.take("lady", "Floor", filter=role("lady")),
            Arcs.take("gentleman", "Floor", filter=role("gentleman"))),
        [LADY, GENTLEMAN], took(("lady", "Ada"), ("gentleman", "Ben"))),
    "three plain takes": (
        net(bond, Arcs.take("c", "Radicals"), Arcs.take("a", "Radicals"),
            Arcs.take("b", "Radicals"), output=("Molecules", int)),
        [("c", None, None), ("a", None, None), ("b", None, None)], took(("c", "1"), ("a", "2"), ("b", "3"))),
    "a take and a weight behind it on one place": (
        net(first_and_rest, Arcs.take("first", "Radicals"), Arcs.take("rest", "Radicals", list_of=3),
            output=("Molecules", int)),
        [("first", None, None), ("rest", 3, None)], took(("first", "1"), ("rest", "2"), ("rest", "3"), ("rest", "4"))),
    "a failed firing that puts its tokens back": (
        net(stumble, Arcs.take("lady", "Floor", filter=role("lady")),
            Arcs.take("gentleman", "Floor", filter=role("gentleman"))),
        [LADY, GENTLEMAN], took(("lady", "Ada"), ("gentleman", "Ben"))),
    "non-consuming arcs declared between the takes": (
        net(busy, Arcs.take("lady", "Floor", filter=role("lady")),
            Arcs.read("hour", "Clock"), Arcs.read("tune", "Band"),
            Arcs.take("gentleman", "Floor", filter=role("gentleman"))),
        [LADY, GENTLEMAN], [("lady", "Ada", "take"), ("hour", "9", "read"), ("tune", "'waltz'", "read"),
                            ("gentleman", "Ben", "take")]),
}


class Driver:
    """The net loaded in an ``Owner`` of its own, every launch landed inline."""

    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.count = 0

    async def send(self, method: str, params: dict | None = None) -> list[dict]:
        self.count += 1
        out = await self.owner.handle({"id": str(self.count), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines

    async def state(self) -> dict:
        return (await self.send("get_state"))[-1]["result"]

    @staticmethod
    async def loaded(factory) -> "Driver":
        driver = Driver(factory)
        await driver.send("load", {"net": "arc-order"})
        return driver


def name_of(place: str, label: str) -> str:
    """A dancer by name, anything else (a radical, the hour, the tune) by its label."""
    return Dancer.model_validate_json(label).name if place == "Floor" else label


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=list(CASES))
async def test_a_transitions_consuming_arcs_name_their_tokens_in_the_order_the_topology_lists_them(case):
    factory, entries, listed = CASES[case]
    driver = await Driver.loaded(factory)
    before = await driver.state()
    arcs = before["topology"]["arcs"]
    consuming = [arc for arc in arcs if arc["direction"] == "in" and arc["does"] == "take"]
    assert [
        (arc["name"], arc.get("list_of"), arc["filter"]["value"] if "filter" in arc else None)
        for arc in consuming
    ] == entries, "the consuming arcs, in the order declared"

    names = {
        (place, token["id"]): name_of(place, token["label"])
        for place, entry in before["marking"]["places"].items() for token in entry["tokens"]
    }
    told = [line for line in await driver.send("fire", {"wait": True})
            if line.get("method") in ("launched", "landed", "failed")]
    ending = "failed" if case.startswith("a failed") else "landed"
    assert [line["method"] for line in told] == ["launched", ending]
    launched, ended = (line["params"] for line in told)
    assert (launched["firing"], launched["transition"]) == (ended["firing"], ended["transition"]) == (1, "T")
    assert [(token["arc"], names[(token["place"], token["id"])], token["does"]) for token in launched["tokens"]] \
        == listed, launched
    if ending == "failed":
        assert ended["kind"] == "transition_function"
        assert [(token["arc"], names[(token["place"], token["id"])], "take") for token in ended["put_back"]] == [
            token for token in listed if token[2] == "take"
        ], ended

    assert (await driver.state())["topology"]["arcs"] == arcs, "the same on the next read"
    await driver.send("reset")
    assert (await driver.state())["topology"]["arcs"] == arcs, "and after a reset"
    assert (await (await Driver.loaded(factory)).state())["topology"]["arcs"] == arcs, "and when built afresh"


def prepare(hold: str, lady: Dancer, hour: int, tune: str, gentleman: Dancer) -> str:
    return tune


def pour(glasses: list[str], band: str) -> Results:
    return Results(tunes=band, glasses=band)


@petri_net(name="two-transitions")
def two_transitions() -> Net:
    """Two transitions, each declaring arcs of every kind, an inhibitor arc first."""
    return NetOperations.build([
        Place("Floor", Dancer, [], keys=("role",)),
        Place("Clock", int, [9]), Place("Band", str, ["waltz"]),
        Place("Glasses", str), Place("Holds", str), Place("Couples", str), Place("Tunes", str),
        Transition(
            "Prepare", prepare,
            inputs=[
                Arcs.inhibit("held", "Holds"), Arcs.read("hold", "Band"),
                Arcs.take("lady", "Floor", filter=role("lady")),
                Arcs.read("hour", "Clock"), Arcs.inhibit("full", "Couples", count=3),
                Arcs.take("tune", "Tunes"), Arcs.take("gentleman", "Floor", filter=role("gentleman")),
            ],
            outputs=[Arcs.output("couples", "Couples")],
        ),
        Transition(
            "Pour", pour,
            inputs=[Arcs.inhibit("held", "Holds"), Arcs.read("glasses", "Glasses", list_of="all"),
                    Arcs.take("band", "Band")],
            outputs=[Arcs.output("tunes", "Tunes"), Arcs.output("glasses", "Glasses")],
        ),
    ])


DECLARED = [
    ("Prepare", "in", "hold"), ("Prepare", "in", "lady"), ("Prepare", "in", "hour"),
    ("Prepare", "in", "tune"), ("Prepare", "in", "gentleman"),
    ("Prepare", "in", "held"), ("Prepare", "in", "full"),
    ("Prepare", "out", "couples"),
    ("Pour", "in", "glasses"), ("Pour", "in", "band"), ("Pour", "in", "held"),
    ("Pour", "out", "tunes"), ("Pour", "out", "glasses"),
]


@pytest.mark.asyncio
async def test_the_topology_lists_each_transitions_arcs_as_declared_its_inhibitor_arcs_last_then_its_outputs():
    """Transition by transition, not grouped by what an arc does across them."""
    driver = Driver(two_transitions)
    await driver.send("load", {"net": "two-transitions"})
    arcs = (await driver.state())["topology"]["arcs"]
    assert [(arc["transition"], arc["direction"], arc["name"]) for arc in arcs] == DECLARED


def test_the_drawing_lists_the_arcs_in_the_topologys_order():
    from petritype.plotting.rustworkx_graph import RustworkxGraph

    graph = RustworkxGraph.from_net(two_transitions())
    drawn = [
        (data.transition, "out" if isinstance(data.arc, OutputArc) else "in", data.arc.name)
        for data in graph.edges()
    ]
    assert drawn == DECLARED


# --- off the wire: the library's concurrent driver ------------------------------------------


def dance(lady: Dancer, gentleman: Dancer) -> str:
    """The conformance ballroom's dance (PROTOCOL.md §11), which fails for Fred."""
    if gentleman.name == "Fred":
        raise RuntimeError(f"{gentleman.name} treads on {lady.name}'s toes")
    return f"{lady.name} and {gentleman.name}"


def form_a_set(first: str, second: str) -> str:
    return f"{first} with {second}"


def ballroom(*dancers: tuple[str, str]) -> Net:
    """The conformance ballroom (PROTOCOL.md §11) with ``dancers`` on its floor:
    ``Dance`` takes a lady and then a gentleman through two keyed arcs, and ``Form a
    Set`` two couples through two plain takes."""
    return NetOperations.build([
        Place("Floor", Dancer, [Dancer(name=n, role=r) for n, r in dancers], keys=("role",)),
        Place("Couples", str),
        Place("Sets", str),
        Transition(
            "Form a Set", form_a_set,
            inputs=[Arcs.take("first", "Couples"), Arcs.take("second", "Couples")],
            outputs=[Arcs.output("sets", "Sets")],
        ),
        Transition(
            "Dance", dance,
            inputs=[
                Arcs.take("lady", "Floor", filter=role("lady")),
                Arcs.take("gentleman", "Floor", filter=role("gentleman")),
            ],
            outputs=[Arcs.output("couples", "Couples")],
        ),
    ])


# Where the ballroom stands: the net the driver runs, or a net inside it.
PLACEMENTS = {
    "the net run": lambda room: room,
    "a token's net": lambda room: NetOperations.build([
        Place("Halls", Net, [room], nested=True),
    ]),
    "a subnet": lambda room: NetOperations.build([SubnetPlace("Ballroom", room)]),
}


def placed(where: str, *dancers: tuple[str, str]) -> tuple[Net, dict]:
    """The ballroom with ``dancers``, placed as ``where`` says and recording events,
    and the dancers' names by their ids on its floor."""
    room = ballroom(*dancers)
    floor = room.place_named("Floor")
    names = {("Floor", token_id): dancer.name for token_id, dancer in zip(floor.token_ids, floor.tokens)}
    net = PLACEMENTS[where](room)
    net.record_events = True
    return net, names


def firings(net: Net) -> list:
    """The ``Launched``, ``Landed`` and ``Failed`` records drained from ``net``, in
    the order recorded, an inner net's unwrapped."""
    events = [event.event if isinstance(event, Nested) else event for event in net.drain_events()]
    return [event for event in events if isinstance(event, (Launched, Landed, Failed))]


def paired(events: list) -> list[tuple]:
    """Each firing's ``Launched`` with the ``Landed`` or ``Failed`` that ended it, in
    the order they ended, after checking that every launch ends once and after it began."""
    launches = {event.firing: (index, event) for index, event in enumerate(events) if isinstance(event, Launched)}
    ends = [(index, event) for index, event in enumerate(events) if not isinstance(event, Launched)]
    assert len(launches) == len([event for event in events if isinstance(event, Launched)]), "one launch a firing"
    assert sorted(event.firing for _, event in ends) == sorted(launches), "every launch ends, once"
    pairs = []
    for index, end in ends:
        began, launch = launches[end.firing]
        assert began < index and launch.transition == end.transition
        pairs.append((launch, end))
    return pairs


@pytest.mark.asyncio
@pytest.mark.parametrize("where", PLACEMENTS, ids=list(PLACEMENTS))
async def test_the_concurrent_driver_names_a_firings_tokens_in_the_order_of_its_consuming_arcs(where):
    """The protocol has no concurrent mode, so this holds the order off the wire: under
    ``ExecutionMode.CONCURRENT`` a firing's ``Launched`` names its tokens in the order of
    its consuming arcs (PROTOCOL.md §5.1), and its ``Failed`` puts them back in that
    order, the lady's keyed take before the gentleman's though a gentleman stands in
    front, and of two plain takes the first the front couple; in the net the driver runs
    and in a net inside it."""
    net, names = placed(where, ("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"))
    assert (await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))).quiesced
    fired = paired(firings(net))
    assert all(isinstance(end, Landed) for _, end in fired)
    dances = [(launch, end) for launch, end in fired if launch.transition == "Dance"]
    assert [[(token.arc, names[(token.place, token.id)], token.does) for token in launch.tokens]
            for launch, _ in dances] == [
        [("lady", "Ada", "take"), ("gentleman", "Ben", "take")],
        [("lady", "Cleo", "take"), ("gentleman", "Dan", "take")],
    ]
    (formed,) = [launch for launch, _ in fired if launch.transition == "Form a Set"]
    assert [token.arc for token in formed.tokens] == ["first", "second"]
    assert [(token.place, token.id) for token in formed.tokens] == [
        (couple.place, couple.id) for _, end in dances for couple in end.produced
    ], "the front couple first"

    net, names = placed(where, ("Fred", "gentleman"), ("Eve", "lady"))
    by_name = {name: token_id for (_, token_id), name in names.items()}
    with pytest.raises(TransitionFailedError):
        await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert firings(net) == [
        Launched(1, "Dance", ANY, (
            LaunchedToken("lady", "Floor", by_name["Eve"], "take"),
            LaunchedToken("gentleman", "Floor", by_name["Fred"], "take"),
        )),
        Failed(1, "Dance", "transition_function", "RuntimeError: Fred treads on Eve's toes", (
            ArcToken("lady", "Floor", by_name["Eve"]), ArcToken("gentleman", "Floor", by_name["Fred"]),
        )),
    ]
