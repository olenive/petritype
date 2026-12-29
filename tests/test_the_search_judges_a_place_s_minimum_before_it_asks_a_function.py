"""Whether a place keeps its minimum once a transition's arcs of a number have taken
from it depends on how many they take, not which: the search judges it before it
asks a designer's function, an inhibitor arc's filter included, as the Rust library
does. Where a firing would leave a place below its minimum, no guard or filter is
asked in the search for a binding; what a place's limit holds the transition back by
is worked out by the search without the limits, which asks them, as before
(``rules/enabling.md`` 3, ``rules/places.md`` 13). Where the take depends on an
answer, that of an arc of all or of an arc a binding function decides, the functions
are asked first; beside a binding function, a place that only arcs of a number it does
not decide take from is judged first all the same.

``Take`` takes from ``Stock``, which keeps 2 and holds 2, through a filter, its guard
asked of what it takes, and while ``Gate`` holds no token its filter accepts; each
function records its calls in order. Every transition function is inline."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, HeldBack, NestedNets, Net, NetOperations, NotEnabledError,
    Place,
    RunContext, Runner, Transition, TransitionStatuses,
)

pytestmark = pytest.mark.counts_calls


def taking(asked: list[str], arc: str = "one", binding: bool = False) -> Net:
    """``Take`` along ``arc``: ``one`` token, a list of ``two`` or ``all`` of
    ``Stock``; with ``binding``, its binding function decides ``all``."""

    def keeps(x: int) -> bool:
        asked.append(f"filter({x})")
        return True

    def blocks(x: int) -> bool:
        asked.append(f"gate({x})")
        return False

    def fits(x: Any) -> bool:
        asked.append(f"guard({x})")
        return True

    def every(x: Candidates[int]) -> Optional[dict[str, list[int]]]:
        asked.append(f"bind({list(x)})")
        return {"x": list(x)}

    def take(x: int) -> int:
        asked.append(f"take({x})")
        return 0

    def take_list(x: list[int]) -> int:
        asked.append(f"take({x})")
        return 0

    of = {"one": {}, "two": {"list_of": 2}, "all": {"list_of": "all", "at_least": 1}}[arc]
    return NetOperations.build([
        Place("Stock", int, [1, 2], minimum=2), Place("Gate", int, [9]), Place("Out", int),
        Transition(
            "Take", take if arc == "one" else take_list, inline=True, guard=Guards.function(fits),
            binding_function=BindingFunctions.function(every) if binding else None,
            inputs=[Arcs.inhibit("gate", "Gate", filter=Filters.function(blocks)),
                    Arcs.take("x", "Stock", filter=Filters.function(keeps), **of)],
            outputs=[Arcs.output("y", "Out")],
        ),
    ], exposed=True)


HELD = HeldBack(limit="minimum", arc="x", place="Stock", asked=1, had=0)
# What each act asks: the search for a binding asks nothing; the search without the
# limits, which works out what holds it back, asks the inhibitor's filter, the filter
# and the guard.
UNLIMITED = ["gate(9)", "filter(1)", "guard(1)"]
ASKED = {"listing": UNLIMITED, "one": UNLIMITED, "named fire": UNLIMITED, "fire": [], "step": [], "run": []}


async def asked_by(act: str, net: Net, name: str = "Take") -> Optional[HeldBack]:
    """Do ``act`` on ``net``, handing back what holds its transition ``name`` back where
    it says."""
    if act == "listing":
        return TransitionStatuses.of_net(net)[name].held_back
    if act == "one":
        return TransitionStatuses.of(net, name).held_back
    if act == "named fire":
        with pytest.raises(NotEnabledError, match="place 'Stock' keeps 2: 2 are present and the firing would take 1"):
            await NetOperations.fire(net, name)
        return HELD
    if act == "fire":
        assert await NetOperations.fire(net) is None
    elif act == "step":
        assert await NetOperations.step(net) == []
    else:
        await Runner.run(RunContext(net=net))
    return None


@pytest.mark.parametrize("act", list(ASKED))
def test_a_take_below_the_minimum_asks_nothing_in_the_search_for_a_binding(act: str):
    asked: list[str] = []
    net = taking(asked)
    held = asyncio.run(asked_by(act, net))
    assert asked == ASKED[act]
    assert held in (None, HELD)
    assert list(net.place("Stock").tokens) == [1, 2]


def test_a_list_of_two_is_judged_alike():
    asked: list[str] = []
    net = taking(asked, "two")
    assert asyncio.run(NetOperations.step(net)) == [] and asked == []
    assert TransitionStatuses.of_net(net)["Take"].held_back == HELD.model_copy(update={"asked": 2})
    assert asked == ["gate(9)", "filter(1)", "filter(2)", "guard([1, 2])"]


@pytest.mark.parametrize("binding", [False, True], ids=["by the default", "by its binding function"])
def test_where_an_arc_of_all_takes_the_functions_are_asked_first(binding: bool):
    """The arc of all takes what is left above the minimum, and is short of its least
    of 1: which tokens its filter accepts, or what the binding function answers, says
    how many it takes."""
    asked: list[str] = []
    net = taking(asked, "all", binding)
    assert asyncio.run(NetOperations.step(net)) == []
    assert asked == ["gate(9)", "filter(1)", "filter(2)", *(["bind([1, 2])"] if binding else [])]


def packing(asked: list[str], stock: str) -> Net:
    """``Pack`` takes ``x`` from ``Stock``, which holds 1 and 2 and keeps 2, and the
    parcels its binding function chooses from ``Parcels``, 5 and 6, each arc with a
    filter, ``x`` with a guard too, while ``Gate`` holds no token its filter accepts.
    What takes from ``Stock``: ``engine``, one token along ``x`` alone, which the
    engine picks; ``decided``, that arc decided by the function; ``beside decided``,
    ``x`` and ``p`` both, ``p`` the function's; ``beside all``, ``x`` and ``rest``, an
    arc of all left to the default. ``Pack`` may fire twice at once."""

    def keeps(token: int) -> bool:
        asked.append(f"filter({token})")
        return True

    def blocks(token: int) -> bool:
        asked.append(f"gate({token})")
        return False

    def fits(x: int) -> bool:
        asked.append(f"guard({x})")
        return True

    def bind(p: Candidates[int]) -> dict[str, list[int]]:
        asked.append(f"bind({list(p)})")
        return {"p": list(p)[:1]}

    def bind_both(x: Candidates[int], p: Candidates[int]) -> dict[str, list[int]]:
        asked.append(f"bind({list(x)}, {list(p)})")
        return {"x": list(x)[:1], "p": list(p)[:1]}

    def pack(x: int, p: list[int]) -> int:
        return x

    def pack_rest(x: int, p: list[int], rest: list[int]) -> int:
        return x

    kept = Filters.function(keeps)
    parcels = "Stock" if stock == "beside decided" else "Parcels"
    rest = [Arcs.take("rest", "Stock", list_of="all", at_least=0)] if stock == "beside all" else []
    return NetOperations.build([
        Place("Stock", int, [1, 2], minimum=2), Place("Parcels", int, [5, 6]), Place("Gate", int, [9]), Place("Out", int),
        Transition(
            "Pack", pack_rest if rest else pack, inline=True, auto_concurrency=2, guard=Guards.function(fits),
            binding_function=BindingFunctions.function(bind_both if stock == "decided" else bind),
            inputs=[Arcs.inhibit("gate", "Gate", filter=Filters.function(blocks)),
                    Arcs.take("x", "Stock", filter=kept),
                    Arcs.take("p", parcels, list_of=1, filter=kept), *rest],
            outputs=[Arcs.output("y", "Out")],
        ),
    ], exposed=True)


# What the search without the limits asks, for a status and a refusal, which say why.
UNLIMITED_PACK = ["gate(9)", "filter(1)", "guard(1)", "filter(5)", "filter(6)", "bind([5, 6])"]


@pytest.mark.parametrize("act", ["listing", "one", "fire", "step", "run"])
def test_beside_a_binding_function_a_place_only_the_engine_s_arcs_take_from_is_judged_first(act: str):
    """The function's answer cannot change what ``x`` takes from ``Stock``: nothing is
    asked, the binding function included, but by what says why."""
    asked: list[str] = []
    net = packing(asked, "engine")
    held = asyncio.run(asked_by(act, net, "Pack"))
    assert asked == (UNLIMITED_PACK if act in ("listing", "one") else [])
    assert held == (HELD if act in ("listing", "one") else None)


@pytest.mark.parametrize(("stock", "calls"), [
    ("decided", ["gate(9)", "filter(1)", "filter(2)", "filter(5)", "filter(6)", "bind([1, 2], [5, 6])"]),
    ("beside decided", ["gate(9)", "filter(1)", "guard(1)", "filter(2)", "bind([2])", "guard(2)", "bind([1])"]),
    ("beside all", [*UNLIMITED_PACK, "filter(2)", "guard(2)"]),
])
def test_where_an_arc_the_function_decides_or_an_arc_of_all_takes_there_they_are_asked_first(stock: str, calls: list[str]):
    asked: list[str] = []
    net = packing(asked, stock)
    assert asyncio.run(NetOperations.step(net)) == []
    assert asked == calls


def test_beside_a_binding_function_the_enabling_degree_asks_nothing_of_a_firing_below_the_minimum():
    """``Stock`` holds 3 and keeps 2: one firing fits, and the count of a second asks
    nothing."""
    asked: list[str] = []
    net = packing(asked, "engine")
    NestedNets.put(net, "Stock", [3])
    status = TransitionStatuses.of(net, "Pack")
    assert (status.enabling.enabled, status.enabling.enabling_degree) == (True, 1)
    assert asked == UNLIMITED_PACK


def test_a_batch_firing_s_next_time_is_judged_before_it_asks():
    """``Batch`` takes one token a time from ``Stock``, which holds 4 and keeps 2: its
    third time would leave 1, so nothing is asked of the third token."""
    asked: list[str] = []

    def keeps(x: int) -> bool:
        asked.append(f"filter({x})")
        return True

    def fits(x: list[int]) -> bool:
        asked.append(f"guard({x})")
        return True

    def take(x: list[int]) -> list[int]:
        asked.append(f"take({x})")
        return x

    net = NetOperations.build([
        Place("Stock", int, [1, 2, 3, 4], minimum=2), Place("Out", int),
        Transition("Batch", take, inline=True, batch=True, guard=Guards.function(fits),
                   inputs=[Arcs.take("x", "Stock", list_of=1, filter=Filters.function(keeps))],
                   outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)
    asyncio.run(NetOperations.step(net))
    assert asked == ["filter(1)", "guard([1])", "filter(2)", "guard([2])", "take([1, 2])"]
    assert list(net.place("Stock").tokens) == [3, 4] and list(net.place("Out").tokens) == [1, 2]
