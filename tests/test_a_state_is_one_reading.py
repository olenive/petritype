"""A runner's ``get_state`` is one reading (PROTOCOL.md §4): each guard, filter and
priority of a transition that reads external state is asked once and its answer kept
for that reading, ``waiting`` and ``next_due`` included, also where a place's limit
bears on a transition that is not enabled and the state says why it holds it back
(``held_back``). Counted, never timed: each function counts its askings, on a clock
that stands still."""

from collections import Counter
from datetime import timedelta
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, ExternalState, NestedNets, Net, NetOperations, Place, Timings, Transition, TransitionStatuses,
    petri_net,
)
from petritype.core.filters import Filters, Guards
from petritype.core.net_components import HeldBack, NotEnabledError
from petritype.core.priorities import Priorities
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, loaded

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]


def asks(capacity: Optional[int]) -> tuple[Any, Counter]:
    """The net Rust measured, a factory and the count of each function's askings:
    ``Ring``, timed ten seconds on, whose priority reads external state; ``Look``,
    whose guard does and says no; ``Sort``, whose filter does and refuses every token;
    each with one token in its own place, and ``capacity`` on ``Lamp`` and ``Tray``,
    the places of the two that are not enabled."""
    asked: Counter = Counter()

    def ring_priority(bell: int) -> float:
        asked["priority"] += 1
        return 0.0

    def dark(lamp: int) -> bool:
        asked["guard"] += 1
        return False

    def fits(item: int) -> bool:
        asked["filter"] += 1
        return False

    def ring(bell: int) -> None:
        return None

    def look(lamp: int) -> None:
        return None

    def sort(item: int) -> None:
        return None

    @petri_net(name="asks")
    def build() -> Net:
        return NetOperations.build([
            Place("Bell", int, [1]), Place("Lamp", int, [1], capacity=capacity),
            Place("Tray", int, [1], capacity=capacity),
            Transition("Ring", ring, inputs=[Arcs.take("bell", "Bell")], inline=True,
                       timing=Timings.after(timedelta(seconds=10)), priority=Priorities.function(ring_priority),
                       reads_external_state=ExternalState()),
            Transition("Look", look, inputs=[Arcs.take("lamp", "Lamp")], inline=True, guard=Guards.function(dark),
                       reads_external_state=ExternalState()),
            Transition("Sort", sort, inputs=[Arcs.take("item", "Tray", filter=Filters.function(fits))], inline=True,
                       reads_external_state=ExternalState()),
        ])

    return build, asked


async def asked_by_one_state(capacity: Optional[int]) -> tuple[Counter, dict]:
    """What one ``get_state`` asks, on a net loaded and read once before, and the state."""
    build, asked = asks(capacity)
    h = await loaded(build, clock=STILL, net="asks")
    result(await h.send("get_state"))
    asked.clear()
    state = result(await h.send("get_state"))
    return asked, state


async def test_a_state_asks_each_function_once_without_a_place_limit():
    asked, state = await asked_by_one_state(None)
    assert asked == Counter({"priority": 1, "guard": 1, "filter": 1})
    assert state["waiting"]["kind"] == "clock" and "held_back" not in state["transitions"]["Look"]


async def test_a_state_asks_each_function_once_where_a_place_limit_bears_on_a_transition_not_enabled():
    asked, state = await asked_by_one_state(5)
    assert asked == Counter({"priority": 1, "guard": 1, "filter": 1}), "one reading: held back, waiting and next due"
    assert state["waiting"]["kind"] == "clock" and state["clock"]["next_due"] == state["waiting"]["at"]


def full(asked: Counter) -> Net:
    """``Look``, which reads external state, and whose guard, filters and inhibitor
    arc's filter pass, would put into ``Out``, which is full: its place's limit alone
    holds it back. Each function counts its askings."""

    def bright(lamp: int) -> bool:
        asked["guard"] += 1
        return True

    def fits(item: int) -> bool:
        asked["filter"] += 1
        return True

    def some(items: list[int]) -> list[int]:
        asked["over all"] += 1
        return items

    def stops(stop: int) -> bool:
        asked["inhibitor"] += 1
        return False

    def look(lamp: int, item: int, bin: list[int]) -> int:
        return lamp

    return NetOperations.build([
        Place("Lamp", int, [1]), Place("Tray", int, [2]), Place("Bin", int, [3, 4]), Place("Stop", int, [5]),
        Place("Out", int, [7], capacity=1),
        Transition("Look", look, inputs=[
            Arcs.take("lamp", "Lamp"), Arcs.take("item", "Tray", filter=Filters.function(fits)),
            Arcs.take("bin", "Bin", list_of="all", filter=Filters.over_all(some)),
            Arcs.inhibit("stop", "Stop", filter=Filters.function(stops)),
        ], outputs=[Arcs.output("out", "Out")], inline=True, guard=Guards.function(bright),
            reads_external_state=ExternalState()),
    ], exposed=True)


ONCE = Counter({"guard": 1, "filter": 1, "over all": 1, "inhibitor": 1})


async def test_a_state_asks_each_function_once_where_a_place_limit_holds_its_transition_back():
    asked: Counter = Counter()

    @petri_net(name="full")
    def build() -> Net:
        return full(asked)

    h = await loaded(build, clock=STILL, net="full")
    result(await h.send("get_state"))
    asked.clear()
    state = result(await h.send("get_state"))
    assert asked == ONCE, "the search without the limits reads the answers the reading kept"
    assert state["transitions"]["Look"]["held_back"] == {"limit": "room", "arc": "out", "place": "Out"}


async def test_why_a_place_limit_holds_a_transition_back_is_one_reading():
    asked: Counter = Counter()
    net = full(asked)
    assert TransitionStatuses.of(net, "Look").held_back == HeldBack(limit="room", arc="out", place="Out", asked=1, had=0)
    assert asked == ONCE
    assert TransitionStatuses.of(net, "Look").held_back is not None and asked == ONCE + ONCE, "a reading of its own"


async def test_the_listing_carries_why_a_place_limit_holds_a_transition_back_in_its_one_reading():
    asked: Counter = Counter()
    net = full(asked)
    status = TransitionStatuses.of_net(net)["Look"]
    assert status.held_back == HeldBack(limit="room", arc="out", place="Out", asked=1, had=0) and not status.enabling.enabled
    assert asked == ONCE, "the listing and what holds it back are one working out"
    NestedNets.take(net, "Out")
    assert TransitionStatuses.of_net(net)["Look"].held_back is None and TransitionStatuses.of_net(net)["Look"].enabling.enabled


async def test_a_fire_refused_for_a_place_limit_asks_each_function_once_and_says_why():
    asked: Counter = Counter()
    net = full(asked)
    with pytest.raises(NotEnabledError, match="no room in place 'Out'"):
        await NetOperations.fire(net, "Look")
    assert asked == ONCE


async def test_what_a_reading_keeps_of_a_filter_is_dropped_at_a_change():
    """A step's second launch, in the same choice, searches a place the first changed:
    the filter is asked of the token now at the index, not answered for the one that
    left."""
    asked: Counter = Counter()

    def odd(x: int) -> bool:
        asked[x] += 1
        return x % 2 == 1

    def keep(x: int) -> int:
        return x

    net = NetOperations.build([
        Place("P", int, [1, 2, 3]), Place("Q", int),
        Transition("T", keep, inputs=[Arcs.take("x", "P", filter=Filters.function(odd))],
                   outputs=[Arcs.output("y", "Q")], inline=True, auto_concurrency=2,
                   reads_external_state=ExternalState()),
    ], exposed=True)
    assert len(await NetOperations.step(net)) == 2
    assert list(net.place("Q").tokens) == [1, 3] and asked == Counter({1: 1, 2: 1, 3: 1})


def letter_post() -> Net:
    return NetOperations.build([Place("Inbox", str, ["x"], port=True)], exposed=True)


def grab(post: Net) -> int:
    return 1


def grab_each(post: list[Net]) -> list[int]:
    return [1]


@pytest.mark.parametrize("batch", [False, True])
async def test_the_search_that_counts_tokens_in_use_asks_nothing_the_search_for_a_launch_asked(batch: bool):
    """Where a token it could use may be in use, the search that counts those tokens is
    a stage of the same working out: a door that refuses the post, and would let it
    through if asked again, is asked once, and ``Grab`` is not enabled in that reading,
    a batch transition too. What a limit holds it back by is read from the same answer."""
    answers: list[bool] = []

    def door(post: Any) -> bool:
        return answers.pop(0)

    def posts(room: Optional[int]) -> Net:
        return NetOperations.build([
            Place("Posts", Net, [letter_post()], nested=True, stepping="passive"),
            Place("Out", int, [1] if room else [], capacity=room),
            Transition("Grab", grab_each if batch else grab, guard=Guards.function(door),
                       inputs=[Arcs.take("post", "Posts", list_of=1 if batch else None)],
                       outputs=[Arcs.output("n", "Out")],
                       reads_external_state=ExternalState(what="a door"), batch=batch),
        ], exposed=True)

    answers.extend([False, True])
    assert NetOperations.waiting(posts(None)) is None and answers == [True]
    answers[:] = [False, True]
    assert TransitionStatuses.of(posts(1), "Grab").held_back is None and answers == [True], "its tokens hold it back"
    answers[:] = [True, False]
    assert TransitionStatuses.of(posts(1), "Grab").held_back == HeldBack(limit="room", arc="n", place="Out", asked=1, had=0)
    assert answers == [False]
