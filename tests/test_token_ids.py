"""Stable token ids on ``Net`` (DESIGN_RUNNER.md, "Token ids and events").

Every token gets a monotonic integer id from ``net.next_token_id`` when it
enters a place; ``place.token_ids`` runs parallel to ``place.tokens``. Ids move
with their tokens, are retired when a token is consumed or removed, and are
never reused. A firing reports the ids it took or read in its ``Launched`` event
and the ids it produced in its ``Landed`` event (or those it put back in its
``Failed`` event), which these tests read back to check that the reports match
what actually left and arrived.
"""

from unittest.mock import ANY
import asyncio
from dataclasses import dataclass, replace

import pytest

from petritype import Results
from petritype.core.events import Added, ArcToken, Landed, Launched, LaunchedToken, Removed
from petritype.core.net_components import (
    Arcs,
    NetOperations,
    Transition,
    Place,
    TokenIds,
    TransitionFailedError,
    TypeMismatchError,
)
from petritype.runtime import Extend, RunContext, Runner, SetTokens
from firing_helpers import fire_and_land, refusals_told


def increment(x: int) -> int:
    return x + 1


def _chain(tokens=(1, 2, 3), **net_options):
    """``In`` -(Inc)-> ``Out``, both ports, which the program's commands write."""
    return NetOperations.build([
        Place("In", int, list(tokens), port=True),
        Transition("Inc", increment, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int, port=True),
    ], **net_options)


def _fire(net, n=1):
    return asyncio.run(fire_and_land(net, times=n))


def _apply(net, *commands):
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    for command in commands:
        ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)
    return ctx


def _all_ids(net):
    return [token_id for place in net.places for token_id in place.token_ids]


def _timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


class TestSeeds:

    def test_seed_tokens_are_numbered_from_one_in_place_order(self):
        net = NetOperations.build([
            Place("A", int, [10, 20]),
            Place("B", str, ["x"]),
            Place("C", int, [30, 40, 50]),
        ])
        assert net.place_named("A").token_ids == (1, 2)
        assert net.place_named("B").token_ids == (3,)
        assert net.place_named("C").token_ids == (4, 5, 6)
        assert net.next_token_id == 7

    def test_empty_net_starts_the_counter_at_one(self):
        assert _chain(tokens=()).next_token_id == 1

    def test_token_ids_is_a_read_only_tuple(self):
        ids = _chain().place_named("In").token_ids
        assert isinstance(ids, tuple)


class TestFiring:

    def test_consumed_and_produced_match_what_left_and_arrived(self):
        net = _chain(record_events=False)
        net.record_events = True
        before_in = net.place_named("In").token_ids
        _fire(net)
        launched, landed = _timeless(net.drain_events())
        assert launched == Launched(1, "Inc", ANY, (LaunchedToken("x", "In", before_in[0], "take"),))
        assert net.place_named("In").token_ids == before_in[1:]
        assert landed == Landed(1, "Inc", (ArcToken("out", "Out", net.place_named("Out").token_ids[-1]),), 0.0)
        assert landed.produced[0].id == 4  # the next id after the three seeds

    def test_ids_are_never_reused(self):
        net = _chain(tokens=(1, 2, 3))
        seen = set(_all_ids(net))
        for _ in range(3):
            _fire(net)
            current = set(_all_ids(net))
            fresh = current - seen
            assert fresh, "a firing produced no new id"
            seen |= current
        _apply(net, SetTokens("Out", [7, 8]), Extend("In", [9]))
        current = set(_all_ids(net))
        assert not (current - set(range(1, net.next_token_id)))
        assert current.isdisjoint(seen)
        assert net.next_token_id == 10  # 3 seeds + 3 deposits + 2 + 1

    def test_whole_list_argument_consumes_every_id_in_order(self):
        def total(xs: list[int]) -> int:
            return sum(xs)

        net = NetOperations.build([
            Place("In", int, [1, 2, 3]),
            Transition(
                "Sum", total,
                inputs=[Arcs.take("xs", "In", list_of="all", at_least=1)],
                outputs=[Arcs.output("out", "Out")],
            ),
            Place("Out", int),
        ], record_events=True)
        _fire(net)
        assert _timeless(net.drain_events()) == [
            Launched(1, "Sum", ANY, (
                LaunchedToken("xs", "In", 1, "take"),
                LaunchedToken("xs", "In", 2, "take"),
                LaunchedToken("xs", "In", 3, "take"),
            )),
            Landed(1, "Sum", (ArcToken("out", "Out", 4),), 0.0),
        ]
        assert net.place_named("In").token_ids == ()

    def test_batch_deposit_gives_each_token_its_own_id(self):
        def split(x: int) -> list[int]:
            return [x, x, x]

        net = NetOperations.build([
            Place("In", int, [5]),
            Transition("Split", split, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out", count=3)]),
            Place("Out", int),
        ], record_events=True)
        _fire(net)
        assert _timeless(net.drain_events()) == [
            Launched(1, "Split", ANY, (LaunchedToken("x", "In", 1, "take"),)),
            Landed(1, "Split", (ArcToken("out", "Out", 2), ArcToken("out", "Out", 3), ArcToken("out", "Out", 4)), 0.0),
        ]
        assert net.place_named("Out").token_ids == (2, 3, 4)

    def test_one_value_named_for_two_arcs_lands_as_a_new_token_with_an_id_on_each(self):
        def both(x: int) -> Results:
            value = increment(x)
            return Results(left=value, right=value)

        net = NetOperations.build([
            Place("In", int, [1]),
            Transition(
                "Inc", both,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("left", "Left"), Arcs.output("right", "Right")],
            ),
            Place("Left", int),
            Place("Right", int),
        ], record_events=True)
        _fire(net)
        assert _timeless(net.drain_events()) == [
            Launched(1, "Inc", ANY, (LaunchedToken("x", "In", 1, "take"),)),
            Landed(1, "Inc", (ArcToken("left", "Left", 2), ArcToken("right", "Right", 3)), 0.0),
        ]
        assert net.place_named("Left").token_ids == (2,)
        assert net.place_named("Right").token_ids == (3,)


def _exploding_net(**net_options):
    def explode(a: int, b: int) -> int:
        raise ValueError("boom")

    return NetOperations.build([
        Place("A", int, [1, 2]),
        Place("B", int, [3, 4]),
        Transition(
            "Explode", explode,
            inputs=[Arcs.take("a", "A"), Arcs.take("b", "B")],
            outputs=[Arcs.output("out", "Out")],
        ),
        Place("Out", int),
    ], **net_options)


class TestAFailedFiring:

    def test_it_puts_the_same_ids_back(self):
        net = _exploding_net()
        with pytest.raises(TransitionFailedError):
            _fire(net)
        assert net.place_named("A").tokens == [1, 2]
        assert net.place_named("A").token_ids == (1, 2)
        assert net.place_named("B").token_ids == (3, 4)
        assert net.next_token_id == 5

    def test_a_whole_list_goes_back_in_the_order_taken(self):
        def explode(xs: list[int]) -> int:
            raise ValueError("boom")

        net = NetOperations.build([
            Place("In", int, [1, 2, 3]),
            Transition(
                "Explode", explode,
                inputs=[Arcs.take("xs", "In", list_of="all", at_least=1)],
                outputs=[Arcs.output("out", "Out")],
            ),
            Place("Out", int),
        ])
        with pytest.raises(TransitionFailedError):
            _fire(net)
        assert net.place_named("In").token_ids == (1, 2, 3)

    def test_the_taken_ids_are_found_again_and_no_id_is_spent(self):
        net = _exploding_net()
        with pytest.raises(TransitionFailedError):
            _fire(net)
        assert TokenIds.locate(net, 1) == ("A", 1) and TokenIds.locate(net, 3) == ("B", 3)
        assert net.next_token_id == 5


@dataclass
class Box:
    items: list


def _non_consuming_arc_net():
    def bump(boxes: list[Box], x: int) -> int:
        boxes[0].items.append(x)
        return x

    return NetOperations.build([
        Place("Shared", Box, [Box([0]), Box([1])]),
        Place("In", int, [7]),
        Transition(
            "Bump", bump,
            inputs=[Arcs.read("boxes", "Shared", list_of="all", at_least=1), Arcs.take("x", "In")],
            outputs=[Arcs.output("out", "Out")],
        ),
        Place("Out", int),
    ], record_events=True)


class TestNonConsumingArcs:

    def test_an_arc_that_leaves_its_tokens_changes_nothing(self):
        """The transition function changed a copy: the tokens keep their values and
        their ids, and the firing takes only the token of its taking arc: its launch
        lists the boxes as read and its landing puts back nothing of theirs."""
        net = _non_consuming_arc_net()
        _fire(net)
        assert net.place_named("Shared").tokens == [Box([0]), Box([1])]
        assert net.place_named("Shared").token_ids == (1, 2)
        assert _timeless(net.drain_events()) == [
            Launched(1, "Bump", ANY, (
                LaunchedToken("boxes", "Shared", 1, "read"),
                LaunchedToken("boxes", "Shared", 2, "read"),
                LaunchedToken("x", "In", 3, "take"),
            )),
            Landed(1, "Bump", (ArcToken("out", "Out", 4),), 0.0),
        ]


class TestCommands:

    def test_extend_gives_fresh_ids(self):
        net = _chain(tokens=(1,), record_events=True)
        _apply(net, Extend("In", [2, 3]))
        assert net.place_named("In").token_ids == (1, 2, 3)
        assert net.drain_events() == [Added("In", 2), Added("In", 3)]

    def test_set_tokens_removes_every_old_id_and_adds_new_ones(self):
        net = _chain(tokens=(1, 2), record_events=True)
        _apply(net, SetTokens("In", [1, 2, 3]))
        assert net.place_named("In").token_ids == (3, 4, 5)
        assert net.drain_events() == [
            Removed("In", 1), Removed("In", 2),
            Added("In", 3), Added("In", 4), Added("In", 5),
        ]

    def test_set_tokens_empty_list_clears_the_ids(self):
        net = _chain(tokens=(1, 2))
        _apply(net, SetTokens("In", []))
        assert net.place_named("In").token_ids == ()

    def test_rejected_command_assigns_nothing(self):
        net = _chain(tokens=(1,), record_events=True)
        _apply(net, Extend("In", ["not an int"]))
        assert net.place_named("In").token_ids == (1,)
        assert net.next_token_id == 2
        assert [type(refusal) for refusal in refusals_told(net)] == [TypeMismatchError]


class TestADirectEditIsRefused:
    """A program changes a place's tokens only through the library, so the ids
    never fall out of step with the tokens."""

    def test_an_assignment_is_refused_and_the_ids_stay(self):
        net = _chain(tokens=(1, 2), record_events=True)
        with pytest.raises(AttributeError, match="change only through the library"):
            net.place_named("In").tokens = [5, 6, 7]
        _fire(net)
        assert _timeless(net.drain_events()) == [
            Launched(1, "Inc", ANY, (LaunchedToken("x", "In", 1, "take"),)),
            Landed(1, "Inc", (ArcToken("out", "Out", 3),), 0.0),
        ]
        assert net.place_named("In").token_ids == (2,)

    def test_an_append_is_refused_and_a_command_goes_on_with_the_ids(self):
        net = _chain(tokens=(1,), record_events=True)
        with pytest.raises(TypeError, match="change only through the library"):
            net.place_named("Out").tokens.append(9)
        _apply(net, Extend("In", [2]))
        assert net.drain_events() == [Added("In", 2)]
        assert net.place_named("Out").tokens == [] and net.place_named("Out").token_ids == ()


class TestLocate:

    def test_finds_the_place_and_token(self):
        net = _chain(tokens=(10, 20))
        assert TokenIds.locate(net, 2) == ("In", 20)

    def test_none_for_a_retired_id(self):
        net = _chain(tokens=(10, 20))
        _fire(net)
        assert TokenIds.locate(net, 1) is None
        assert TokenIds.locate(net, 3) == ("Out", 11)

    def test_none_for_an_id_never_issued(self):
        assert TokenIds.locate(_chain(), 999) is None
