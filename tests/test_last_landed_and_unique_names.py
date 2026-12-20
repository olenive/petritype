"""``Net.last_landed`` and the unique-name guarantees it relies on.

``last_landed`` names the transition of the net whose firing landed most recently,
without inferring it from token-count diffs (which is ambiguous for self-loops).
A failed firing, or an attempt that fires nothing, leaves it as it was. It stores
the transition *name*, which is only a sound identifier because names are
required to be unique — so we also pin that the model rejects duplicates.

Sync transition functions + ``asyncio.run`` (no pytest-asyncio auto-mode; matches
the other core tests).
"""

import asyncio
import copy

import pytest

from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NestedNets,
    NetOperations,
    Transition,
    TransitionFailedError,
    Place,
)
from petritype.core.serialisation import NetJson
from petritype.runtime import RunContext
from firing_helpers import fire_and_land, run_one


def _chain_net(initial):
    """Input -> Inc -> Output."""
    return NetOperations.build([
        Place("Input", int, list(initial)),
        Transition("Inc", lambda x: x + 1, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
    ])


def _self_loop_net():
    """Loop -> SelfLoop -> Loop: a fire that leaves token counts unchanged."""
    return NetOperations.build([
        Place("Loop", int, [0]),
        Transition("SelfLoop", lambda x: x + 1, inputs=[Arcs.take("x", "Loop")], outputs=[Arcs.output("loop", "Loop")]),
    ])


# -- last_landed --

def _boom(x: int) -> int:
    raise ValueError(f"cannot take {x}")


def _landing_then_failing_net(exposed=False):
    """Input -> Inc -> Mid -> Boom -> Output: Inc lands, then Boom fails."""
    return NetOperations.build([
        Place("Input", int, [1]),
        Transition("Inc", lambda x: x + 1, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("mid", "Mid")]),
        Place("Mid", int),
        Transition("Boom", _boom, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
    ], exposed=exposed)


def _two_step_net():
    """Input -> First -> Mid -> Second -> Output."""
    return NetOperations.build([
        Place("Input", int, [1]),
        Transition("First", lambda x: x + 1, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("mid", "Mid")]),
        Place("Mid", int),
        Transition("Second", lambda x: x + 1, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("out", "Output")]),
        Place("Output", int),
    ])


def test_last_landed_defaults_to_none():
    assert _chain_net([]).last_landed is None


def test_last_landed_records_the_landed_transition():
    net = _chain_net([1])
    fired = asyncio.run(
        fire_and_land(net, times=1)
    )
    assert fired == 1
    assert net.last_landed == "Inc"


def test_last_landed_is_set_for_self_loops():
    """The whole point: a self-loop (unchanged token counts) is still
    attributed correctly."""
    net = _self_loop_net()
    _ = asyncio.run(
        fire_and_land(net, times=1)
    )
    assert net.last_landed == "SelfLoop"
    assert net.place_named("Loop").tokens == [1]


def test_a_call_that_fires_nothing_leaves_last_landed_as_it_was():
    net = _chain_net([1])
    asyncio.run(fire_and_land(net, times=1))
    assert net.last_landed == "Inc"
    # Input is now empty: the next call fires nothing, and the last landing stands.
    fired = asyncio.run(fire_and_land(net, times=1))
    assert fired == 0
    assert net.last_landed == "Inc"


def test_a_load_into_a_net_that_has_run_clears_last_landed():
    """A save does not keep it, so the loaded state has none, even in a net that had one."""
    net = _chain_net([1])
    saved = NetJson.save(net)
    asyncio.run(fire_and_land(net, times=1))
    assert net.last_landed == "Inc"
    assert "last_landed" not in saved
    assert NetJson.load_into(net, saved).last_landed is None


def test_last_landed_holds_the_most_recent_of_a_multi_fire_call():
    net = _chain_net([1, 2, 3])
    fired = asyncio.run(
        fire_and_land(net, times=3)
    )
    assert fired == 3
    assert net.last_landed == "Inc"  # same transition fired thrice
    net = _two_step_net()
    fired = asyncio.run(fire_and_land(net, times=None))
    assert fired == 2
    assert net.last_landed == "Second"


def test_a_failed_firing_leaves_last_landed_as_it_was():
    net = _landing_then_failing_net()
    asyncio.run(fire_and_land(net, times=1))
    assert net.last_landed == "Inc"
    with pytest.raises(TransitionFailedError):
        asyncio.run(fire_and_land(net, times=1))
    assert FiringCounts.of_transition(net, "Boom") == Counts(reserved=1, launched=1, failed=1)
    assert net.last_landed == "Inc"


def test_a_one_at_a_time_run_keeps_last_landed_through_a_failure_and_an_attempt_that_fires_nothing():
    """The Runner's sequential attempts clear nothing: only a landing moves it."""
    net = _landing_then_failing_net(exposed=True)
    ctx = RunContext(net=net)
    assert asyncio.run(run_one(ctx)) == 1 and net.last_landed == "Inc"
    with pytest.raises(TransitionFailedError):
        asyncio.run(run_one(ctx))
    assert net.last_landed == "Inc"
    NestedNets.take(net, "Mid", len(net.place_named("Mid").tokens))
    assert asyncio.run(run_one(ctx)) == 0
    assert net.last_landed == "Inc"


def test_neither_a_save_nor_a_copy_keeps_last_landed():
    net = _chain_net([1, 2])
    asyncio.run(fire_and_land(net, times=1))
    assert net.last_landed == "Inc"
    assert copy.deepcopy(net).last_landed is None, "a copy is what a save and a restore give"
    saved = NetJson.save(net)
    assert NetJson.load_into(_chain_net([]), saved).last_landed is None


# -- the counts (FiringCounts: cumulative, never trimmed) --

def test_the_counts_start_at_zero():
    net = _chain_net([])
    assert FiringCounts.by_transition(net) == {"Inc": Counts()}
    assert FiringCounts.of_net(net) == Counts()


def test_the_counts_accumulate_across_calls():
    """``last_landed`` names only the last landing; the counts say how many times
    each transition fired, across calls."""
    net = _chain_net([1, 2, 3])
    asyncio.run(fire_and_land(net, times=2))
    assert FiringCounts.by_transition(net) == {"Inc": Counts(reserved=2, launched=2, landed=2)}
    assert net.last_landed == "Inc"

    asyncio.run(fire_and_land(net, times=1))
    assert FiringCounts.by_transition(net) == {"Inc": Counts(reserved=3, launched=3, landed=3)}  # cumulative, not reset per call


def test_each_transition_has_its_own_counts():
    """Two transitions in sequence: A -> Mid -> B -> Out."""
    net = NetOperations.build([
        Place("A", int, [1]),
        Transition("First", lambda x: x + 1, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("mid", "Mid")]),
        Place("Mid", int),
        Transition("Second", lambda x: x + 1, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])
    fired = asyncio.run(
        fire_and_land(net, times=10)
    )
    assert fired == 2
    once = Counts(reserved=1, launched=1, landed=1)
    assert FiringCounts.by_transition(net) == {"First": once, "Second": once}


def test_the_counts_are_independent_per_net_instance():
    """Guards against a shared mutable default leaking counts across nets."""
    g1 = _chain_net([1])
    g2 = _chain_net([1])
    asyncio.run(fire_and_land(g1, times=1))
    assert FiringCounts.by_transition(g1) == {"Inc": Counts(reserved=1, launched=1, landed=1)}
    assert FiringCounts.by_transition(g2) == {"Inc": Counts()}  # untouched


# -- unique-name enforcement (relied on by last_landed / arcs / find-by-name) --

def test_duplicate_transition_names_rejected():
    with pytest.raises(ValueError, match="Transition names must be unique"):
        NetOperations.build([
            Place("A", int, [1]),
            Place("B", int),
            Place("C", int),
            Transition("T", lambda x: x, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("b", "B")]),
            # second transition, same name
            Transition("T", lambda x: x, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("c", "C")]),
        ])


def test_duplicate_place_names_rejected():
    with pytest.raises(ValueError, match="Place names must be unique"):
        NetOperations.build([
            Place("Dup", int, [1]),
            Place("Dup", int),  # duplicate place name
            Transition("T", lambda x: x, inputs=[Arcs.take("x", "Dup")]),
        ])


def test_unique_names_accepted():
    net = _chain_net([1])
    assert {t.name for t in net.transitions} == {"Inc"}
    assert {p.name for p in net.places} == {"Input", "Output"}


def test_lookups_by_name_and_maps_are_independent_per_net_copy():
    """A copy of a net whose lookups and maps were built before the copy
    answers with its own nodes, and firing it moves its own tokens only."""
    def inc(x: int) -> int:
        return x + 1

    g1 = NetOperations.build(
        [
            Place("A", int, tokens=[1]),
            Place("B", int),
            Transition("Inc", inc, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("b", "B")]),
        ]
    )
    assert g1.place_named("A") is g1.places[0]
    assert g1.transition_named("Inc") is g1.transitions[0]
    assert NetOperations.maps(g1)[0]["A"] is g1.places[0]

    g2 = copy.deepcopy(g1)
    assert g2.place_named("A") is g2.places[0]
    assert g2.transition_named("Inc") is g2.transitions[0]
    assert NetOperations.maps(g2)[0]["A"] is g2.places[0]
    asyncio.run(fire_and_land(g2))
    assert (g2.places[0].tokens, g2.places[1].tokens) == ([], [2])
    assert (g1.places[0].tokens, g1.places[1].tokens) == ([1], [])


def _doubling_net():
    def double(x: int) -> int:
        return x * 2

    return NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("Out", int),
            Transition("Double", double, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        ]
    )


def test_no_place_is_added_to_a_net_once_built():
    """A net's places are fixed when it is built: a tuple, which no edit changes."""
    net = _doubling_net()
    assert isinstance(net.places, tuple) and isinstance(net.transitions, tuple)
    with pytest.raises(AttributeError):
        net.places.append(Place("Spare", int))  # type: ignore[attr-defined]
    assert net.place_named("Spare") is None


def test_place_gives_the_place_that_holds_tokens_and_names_one_the_net_lacks():
    net = _doubling_net()
    assert net.place("In") is net.place_named("In")
    assert net.place("In").tokens == [1]
    with pytest.raises(KeyError, match="the net has no place 'Ni'"):
        net.place("Ni")
    assert net.place_named("Ni") is None, "place_named still answers None"
