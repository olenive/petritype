"""Whether a place keeps its minimum once a transition's arcs of a number have taken
from it depends on how many they take, not which: the search judges it before it
asks a designer's function, an inhibitor arc's filter included, as the Rust library
does. Where a firing would leave a place below its minimum, no guard or filter is
asked in the search for a binding; what a place's limit holds the transition back by
is worked out by the search without the limits, which asks them, as before
(``rules/enabling.md`` 3, ``rules/places.md`` 13). Where the take depends on an
answer, that of an arc of all or of a binding function, the functions are asked
first, as before.

``Take`` takes from ``Stock``, which keeps 2 and holds 2, through a filter, its guard
asked of what it takes, and while ``Gate`` holds no token its filter accepts; each
function records its calls in order. Every transition function is inline."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, HeldBack, Net, NetOperations, NotEnabledError, Place,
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


HELD = HeldBack(limit="minimum", arc="x", place="Stock")
# What each act asks: the search for a binding asks nothing; the search without the
# limits, which works out what holds it back, asks the inhibitor's filter, the filter
# and the guard.
UNLIMITED = ["gate(9)", "filter(1)", "guard(1)"]
ASKED = {"listing": UNLIMITED, "one": UNLIMITED, "named fire": UNLIMITED, "fire": [], "step": [], "run": []}


async def asked_by(act: str, net: Net) -> Optional[HeldBack]:
    """Do ``act`` on ``net``, handing back what holds ``Take`` back where it says."""
    if act == "listing":
        return TransitionStatuses.of_net(net)["Take"].held_back
    if act == "one":
        return TransitionStatuses.of(net, "Take").held_back
    if act == "named fire":
        with pytest.raises(NotEnabledError, match="place 'Stock' keeps 2: 2 are present and the firing would take 1"):
            await NetOperations.fire(net, "Take")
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
    assert TransitionStatuses.of_net(net)["Take"].held_back == HELD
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
