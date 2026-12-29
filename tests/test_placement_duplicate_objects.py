"""Duplicate object references named for several output arcs.

Covers the case where a transition's placement function names the *same*
object for several output arcs, across two different token types.
Every destination must receive exactly one token — none may be silently
dropped — and, since the tokens are not frozen, each its own copy, as a rule
and not an option.

The concurrent runtime does the same, and refuses one object given by type
that fits two places.

Sync transition functions + ``asyncio.run`` because ``execute_net`` is async and
this repo doesn't turn on pytest-asyncio auto-mode (matches
test_the_three_counts.py).
"""

import asyncio
from datetime import date

import pytest
from pydantic import BaseModel

from petritype import PassOn, Placement, Results
from petritype.core.net_components import (
    Arcs,
    Counts,
    Net,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


class Span(BaseModel):
    """A token type with non-JSON-primitive (``date``) fields."""
    label: str
    start: date
    end: date


class Count(BaseModel):
    """A token type with only JSON-primitive fields."""
    label: str
    value: int = 0


# Two destinations of the first type, three of the second — mirroring a fan-out
# where the transition returns the same object reference multiple times.
_SPAN_PLACES = ["SpanA", "SpanB"]
_COUNT_PLACES = ["CountA", "CountB", "CountC"]
_ALL_DESTINATIONS = _SPAN_PLACES + _COUNT_PLACES


def _build_fanout_net():
    span = Span(label="x", start=date(2026, 1, 1), end=date(2026, 6, 1))
    count = Count(label="y")

    def fan_out(span_in: Span, count_in: Count) -> tuple:
        # Return the SAME object reference repeatedly — the case that exercises
        # the id(token)-based copy path in add_tokens_to_places.
        return (span_in, span_in, count_in, count_in, count_in)

    def place_each(result: tuple) -> Placement:
        span_a, span_b, count_a, count_b, count_c = result
        return Placement([
            ("spana", span_a), ("spanb", span_b), ("counta", count_a), ("countb", count_b), ("countc", count_c),
        ])

    nodes = [
        Place("SpanSource", Span, [span]),
        Place("CountSource", Count, [count]),
        Place("SpanA", Span),
        Place("SpanB", Span),
        Place("CountA", Count),
        Place("CountB", Count),
        Place("CountC", Count),
        Transition(
            "Fan Out", fan_out, placement_function=place_each,
            inputs=[Arcs.take("span_in", "SpanSource"), Arcs.take("count_in", "CountSource")],
            outputs=[
                Arcs.output("spana", "SpanA"),
                Arcs.output("spanb", "SpanB"),
                Arcs.output("counta", "CountA"),
                Arcs.output("countb", "CountB"),
                Arcs.output("countc", "CountC"),
            ],
        ),
    ]
    return NetOperations.build(nodes)


def _place(net, name):
    return next(p for p in net.places if p.name == name)


def test_a_placement_populates_every_destination():
    """Firing once must give every destination place exactly one token, even
    though the same object reference was routed to two of them."""
    net = _build_fanout_net()
    fired = asyncio.run(
        fire_and_land(net, times=1)
    )
    assert fired == 1
    assert _place(net, "SpanSource").tokens == []
    assert _place(net, "CountSource").tokens == []

    counts = {name: len(_place(net, name).tokens) for name in _ALL_DESTINATIONS}
    missing = {n: c for n, c in counts.items() if c != 1}
    assert not missing, f"destinations did not each get exactly one token: {counts}"

    for name in _SPAN_PLACES:
        assert isinstance(_place(net, name).tokens[0], Span)
    for name in _COUNT_PLACES:
        assert isinstance(_place(net, name).tokens[0], Count)
    landed = [_place(net, name).tokens[0] for name in _ALL_DESTINATIONS]
    assert len({id(token) for token in landed}) == len(landed), "each destination has its own copy"


def test_a_placement_function_with_a_single_destination():
    """A placement function that names a SINGLE arc must place the token.

    Regression: that case, on a net that allowed token copying, once fell
    through to "Unexpected branch: no output places found for the result of the
    transition."
    """
    def produce(x: int) -> Count:
        return Count(label="only", value=x)

    def place_one(result: Count) -> Placement:
        return Placement([("out", result)])  # single destination

    net = NetOperations.build([
        Place("In", int, [7]),
        Place("Out", Count),
        Transition(
            "Produce", produce, placement_function=place_one,
            inputs=[Arcs.take("x", "In")],
            outputs=[Arcs.output("out", "Out")],
        ),
    ])

    fired = asyncio.run(
        fire_and_land(net, times=1)
    )
    assert fired == 1
    out = _place(net, "Out").tokens
    assert len(out) == 1 and out[0].value == 7


# --- one object for two places, in the concurrent runtime ---------------------------------


def _typed_fanout_net(by_name: bool) -> Net:
    def dup(x: list[int]) -> Results:
        return Results(outa=x, outb=x)

    def by_type(x):
        return x

    return NetOperations.build(
        [
            Place("In", list[int], tokens=[[1, 2]]),
            Place("OutA", list[int]),
            Place("OutB", list[int]),
            Transition(
                "Dup", dup if by_name else by_type,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("outa", "OutA"), Arcs.output("outb", "OutB")],
            ),
        ],
    )


def test_concurrent_mode_copies_one_object_named_for_two_arcs():
    net = _typed_fanout_net(by_name=True)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
    summary = asyncio.run(Runner.run(ctx))
    assert summary.quiesced is True
    assert summary.counts == Counts(reserved=1, launched=1, landed=1)
    out_a = net.place_named("OutA").tokens
    out_b = net.place_named("OutB").tokens
    assert out_a == [[1, 2]]
    assert out_b == [[1, 2]]
    assert out_a[0] is not out_b[0]


def test_concurrent_mode_refuses_one_value_that_fits_two_places_by_type():
    net = _typed_fanout_net(by_name=False)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
    with pytest.raises(TransitionFailedError) as raised:
        asyncio.run(Runner.run_to_completion(ctx))
    assert "fits more than one of its output arcs" in str(raised.value.__cause__)
    assert net.place_named("In").tokens == [[1, 2]] and net.place_named("OutA").tokens == []


# --- one object twice in one list along one arc ----------------------------------------------------------------


class Frozen(BaseModel):
    model_config = {"frozen": True}
    label: str


def _lands(value, placed=None, batch=False, kind=Count):
    """What ``Write`` lands in ``Notes`` along its one arc, as it gives ``value``."""
    def write(order):
        return value

    write.__annotations__ = {"order": list[int] if batch else int}
    net = NetOperations.build([
        Place("Orders", int, [1, 2, 3]), Place("Notes", kind), Place("Boards", list[Count]),
        Transition(
            "Write", write, placement_function=placed, batch=batch, inline=True,
            inputs=[Arcs.take("order", "Orders", list_of=1 if batch else None)],
            outputs=[
                Arcs.output("notes", "Notes", at_least=0, at_most=9), Arcs.output("boards", "Boards", at_least=0, at_most=9),
            ],
        ),
    ])
    asyncio.run(fire_and_land(net))
    return net


def _all_apart(tokens):
    return len({id(token) for token in tokens}) == len(tokens)


def test_one_object_given_twice_in_one_list_lands_as_itself_and_then_as_a_copy():
    """As along two arcs (``rules/in-python.md`` 14): the first is the object, each other a copy of its own."""
    note = Count(label="note")
    notes = _lands(Results(notes=[note, note, Count(label="other"), note])).place("Notes").tokens
    assert notes == [note, note, Count(label="other"), note]
    assert notes[0] is note and _all_apart(notes)


def test_a_copy_of_one_given_twice_shares_nothing_with_the_other():
    lists = [[Count(label="a")]] * 3
    boards = _lands(Results(boards=lists)).place("Boards").tokens
    assert boards == lists and _all_apart(boards) and _all_apart([board[0] for board in boards])


def test_one_given_twice_along_a_second_arc_is_copied_each_time():
    board = [Count(label="a")]
    net = NetOperations.build([
        Place("Orders", int, [1]), Place("Wall", list[Count]), Place("Boards", list[Count]),
        Transition(
            "Write", lambda order: Results(wall=[board, board], boards=[board, board]), inline=True,
            inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("wall", "Wall", count=2), Arcs.output("boards", "Boards", count=2)],
        ),
    ])
    asyncio.run(fire_and_land(net))
    boards = [*net.place("Wall").tokens, *net.place("Boards").tokens]
    assert boards == [board] * 4 and boards[0] is board and _all_apart(boards) and _all_apart([each[0] for each in boards])


def test_so_it_is_in_a_batch():
    note = Count(label="note")
    notes = _lands(Results(notes=[note, note, note]), batch=True).place("Notes").tokens
    assert len(notes) == 3 and _all_apart(notes)


def test_a_frozen_object_given_twice_in_one_list_lands_as_itself_twice():
    note = Frozen(label="note")
    notes = _lands(Results(notes=[note, note]), kind=Frozen).place("Notes").tokens
    assert notes[0] is note and notes[1] is note


def test_a_placement_that_gives_one_object_twice_along_one_arc_copies_it_too():
    def placed(note):
        return Placement([("notes", note), ("notes", note), ("notes", note)])

    notes = _lands(Count(label="note"), placed=placed).place("Notes").tokens
    assert len(notes) == 3 and _all_apart(notes)


def test_a_token_passed_on_twice_in_one_list_is_refused_as_that_and_not_copied():
    def on(x: str) -> Results:
        passed = PassOn(x)
        return Results(y=[passed, passed])

    net = NetOperations.build([
        Place("A", str, ["a"]), Place("B", str),
        Transition("Move", on, inline=True, inputs=[Arcs.take("x", "A")],
                   outputs=[Arcs.output("y", "B", passes_on="x", at_least=0, at_most=1)]),
    ])
    firing = asyncio.run(NetOperations.fire(net, "Move", wait=True))
    assert not firing.outcome.landed
    assert str(firing.outcome.error.__cause__) == "PassOn of 'a' a second time: a token taken once is passed on once, along one arc"
    assert net.place("A").tokens == ["a"] and net.place("B").tokens == []
