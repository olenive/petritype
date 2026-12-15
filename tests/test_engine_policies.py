"""The engine's scheduling settings, as the library's own drivers honour them
(``NetOperations.fire`` naming none, the sequential ``Runner``): the
round-robin tie-break (``tie_break="round_robin"``), and the stepping rule of a
place that holds nets (``stepping``), shown here at one level. The rules themselves
are in ``tests/test_stepping_rules.py``, the protocol runner's side in
``tests/test_runner_protocol_gaps.py``.
"""

import asyncio
import copy
import pickle

import pytest
from pydantic import BaseModel

from petritype.core.events import InnerFiring, PathStep
from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    TransitionFailedError,
)
from petritype.core.priorities import Selectors
from petritype.core.serialisation import NetJson
from petritype.runtime import RunContext, Runner
from firing_helpers import fire_and_land, fire_one


def run(coroutine):
    return asyncio.run(coroutine)


async def deep_steps(net: Net, count: int) -> list:
    """``count`` deep steps, each the engine's own choice; what each fired."""
    return [await fire_one(net) for _ in range(count)]


def passing(x: int) -> int:
    return x


# --- the round-robin tie-break ------------------------------------------------------------------


def two_stages(**kwargs) -> Net:
    """Source -(Stage1)-> A -(Stage2)-> Sink, with tokens waiting at both stages, so
    both are live at once for a while."""
    return NetOperations.build([
        Place("Source", int, [1, 2, 3]),
        Transition("Stage1", passing, inputs=[Arcs.take("x", "Source")], outputs=[Arcs.output("a", "A")]),
        Place("A", int, [10, 20, 30]),
        Transition("Stage2", passing, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("sink", "Sink")]),
        Place("Sink", int),
    ], **kwargs)


def shared_input(names, priorities=None, **kwargs) -> Net:
    """Transitions all drawing from one place of many tokens, so all are live for good."""
    priorities = priorities or {}
    nodes = [Place("In", int, list(range(20))), Place("Out", int)]
    for name in names:
        nodes += [
            Transition(
                name, passing, priority=priorities.get(name, 0),
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    return NetOperations.build(nodes, **kwargs)


class TestRoundRobin:

    def test_a_pipeline_alternates_its_stages_while_both_are_live(self):
        orders = {}
        for policy in ("first_declared", "last_declared", "round_robin"):
            net = two_stages(tie_break=policy)
            orders[policy] = run(deep_steps(net, 9))
        assert orders["first_declared"] == ["Stage1"] * 3 + ["Stage2"] * 6
        assert orders["last_declared"] == ["Stage2"] * 3 + ["Stage1", "Stage2"] * 3
        assert orders["round_robin"] == ["Stage1", "Stage2"] * 3 + ["Stage2"] * 3, "in turn while both can fire"

    def test_the_turn_wraps_round_and_starts_at_the_first_declared(self):
        net = shared_input(["A", "B", "C"], tie_break="round_robin")
        assert net._last_pick is None
        assert run(deep_steps(net, 7)) == ["A", "B", "C", "A", "B", "C", "A"]
        assert net._last_pick == 0, "the declaration index of the last pick"

    def test_only_the_top_priority_takes_turns(self):
        net = shared_input(["A", "B", "C"], priorities={"B": 1, "C": 1},
                             tie_break="round_robin")
        assert run(deep_steps(net, 4)) == ["B", "C", "B", "C"]

    def test_the_nets_selector_chooses_in_place_of_the_tie_break_and_moves_no_cursor(self):
        """A net's selector chooses where its tie-break would have: round robin would
        take ``A`` then ``B``, and no pick moves the tie-break's cursor."""
        net = shared_input(
            ["A", "B", "C"], tie_break="round_robin",
            transition_selector=Selectors.function(lambda names: names[-1], name="last"),
        )
        assert run(deep_steps(net, 2)) == ["C", "C"]
        assert net._last_pick is None, "no pick of the net's selector moves the cursor"

    def test_a_switched_off_transition_is_never_a_candidate(self):
        net = shared_input(["A", "B", "C"], tie_break="round_robin")
        NetOperations.switch_off(net, "B")
        ctx = RunContext(net=net)
        summary = run(Runner.run(ctx, stop_after_n_firings=4))
        twice = Counts(reserved=2, launched=2, landed=2)
        assert summary.transition_counts == {"A": twice, "C": twice}
        assert net.last_landed == "C"

    def test_each_net_has_its_own_cursor_and_a_loaded_net_none(self):
        net = shared_input(["A", "B"], tie_break="round_robin")
        other = shared_input(["A", "B"], tie_break="round_robin")
        run(deep_steps(net, 1))
        assert (net._last_pick, other._last_pick) == (0, None)
        NetJson.load_into(net, NetJson.save(net))
        assert net._last_pick is None, "the cursor is not saved: a loaded net starts its round afresh"
        assert run(deep_steps(net, 1)) == ["A"]

    @pytest.mark.parametrize("duplicate", [
        copy.deepcopy, copy.copy, lambda net: net.model_copy(), NestedNets.duplicate,
        lambda net: pickle.loads(pickle.dumps(net)),
    ], ids=["deepcopy", "copy", "model_copy", "NestedNets.duplicate", "pickle"])
    def test_a_duplicate_starts_its_turns_afresh_and_the_original_keeps_its_cursors(self, duplicate):
        net = shared_input(["A", "B", "C"], tie_break="round_robin")
        assert run(deep_steps(net, 2)) == ["A", "B"]
        assert (net._last_pick, net._ring_cursor) == (1, net.net_id)
        other = duplicate(net)
        assert (other._last_pick, other._ring_cursor) == (None, None), "neither cursor is copied"
        assert run(deep_steps(other, 1)) == ["A"], "the round robin starts at the first declared"
        assert run(deep_steps(net, 1)) == ["C"], "the original goes on after B"

    def test_fire_and_the_runner_take_the_same_turns(self):
        assert run(deep_steps(shared_input(["A", "B"], tie_break="round_robin"), 4)) == ["A", "B", "A", "B"]
        net = shared_input(["A", "B"], tie_break="round_robin")
        summary = run(Runner.run(RunContext(net=net), stop_after_n_firings=3))
        assert summary.transition_counts == {"A": Counts(reserved=2, launched=2, landed=2), "B": Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.parametrize("field, value", [
        ("tie_break", "round_robin"), ("transition_selector", Selectors.function(lambda names: names[-1], name="last")),
    ])
    def test_how_a_net_settles_a_conflict_is_fixed_when_it_is_built(self, field, value):
        """A tie-break cannot be switched mid-run, nor a selector given
        after the build: the net goes on choosing as it was built, its round robin's
        cursor running state as before."""
        net = shared_input(["A", "B", "C"], tie_break="round_robin")
        assert run(deep_steps(net, 2)) == ["A", "B"]
        with pytest.raises(AttributeError) as refused:
            setattr(net, field, value)
        assert str(refused.value) == (
            f"how a net settles a conflict is fixed when it is built, as its topology sends it and its drawing "
            f"shows it, so {field!r} cannot be set on it: build a new net with it, NetOperations.build(..., "
            f"{field}=...)"
        )
        with pytest.raises(AttributeError, match=f"{field!r} cannot be deleted from it"):
            delattr(net, field)
        assert (net.tie_break, net.transition_selector) == ("round_robin", None)
        assert run(deep_steps(net, 2)) == ["C", "A"], "after C, wrapping round"
        net.forget_cursors()
        assert run(deep_steps(net, 1)) == ["A"]

    def test_a_net_set_to_record_events_records_and_a_transition_switched_off_does_not_fire(self):
        net = shared_input(["A", "B"])
        net.record_events = True
        NetOperations.switch_off(net, "B")
        assert run(deep_steps(net, 2)) == ["A", "A"] and net.drain_events()

    def test_the_setting_is_checked(self):
        with pytest.raises(ValueError):
            shared_input(["A"], tie_break="random")
        assert shared_input(["A"]).tie_break == "first_declared"


# --- one level of nets, outer first and take turns -------------------------------------------


def tick(x: int) -> int:
    return x + 1


def build_counter(low=()) -> Net:
    """A counter whose ``Low`` is a port, where the program feeds it more when the
    net around it is declared exposed."""
    return NetOperations.build([
        Place("Low", int, list(low), port=True),
        Transition("Up", tick, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
        Place("High", int),
    ])


class Box(BaseModel):
    label: str
    counter: Net

    def __petritype_nets__(self):
        return {"counter": self.counter}


def keep_time(clock: int) -> int:
    return clock + 1


def clockwork(boxes, live_outer: bool = True, stepping=None, **kwargs) -> Net:
    """A shelf of boxes holding counters under ``stepping`` (the default when
    ``None``), and, when ``live_outer``, an outer ``Tick`` that can always fire (it
    takes the clock token and puts it back)."""
    nodes = [Place("Shelf", Box, list(boxes), nested=True, stepping=stepping)]
    if live_outer:
        nodes += [
            Place("Clock", int, [0]),
            Transition(
                "Tick", keep_time,
                inputs=[Arcs.take("clock", "Clock")],
                outputs=[Arcs.output("clock", "Clock")],
            ),
        ]
    return NetOperations.build(nodes, **kwargs)


def box(label: str, low) -> Box:
    return Box(label=label, counter=build_counter(low))


def up(token: int, place: str = "Shelf") -> InnerFiring:
    """The ``Up`` of the counter in the box with this token id."""
    return InnerFiring((PathStep(place, token, "counter"),), "Up")


class TestOneLevel:

    def test_outer_first_starves_an_inner_net_under_a_live_outer_net(self):
        net = clockwork([box("a", [1, 2])], stepping="outer_first")
        assert run(deep_steps(net, 5)) == ["Tick"] * 5
        assert net.place_named("Shelf").tokens[0].counter.place_named("High").tokens == [], "starved"

    def test_take_turns_gives_the_inner_net_its_turn(self):
        net = clockwork([box("a", [1, 2])], stepping="take_turns")
        fired = run(deep_steps(net, 6))
        assert fired == ["Tick", up(1), "Tick", up(1), "Tick", "Tick"]
        assert net.place_named("Shelf").tokens[0].counter.place_named("High").tokens == [2, 3]
        assert FiringCounts.by_transition(net) == {"Tick": Counts(reserved=4, launched=4, landed=4)}, "Up is the counter's"
        counter = net.place_named("Shelf").tokens[0].counter
        assert FiringCounts.by_transition(counter) == {"Up": Counts(reserved=2, launched=2, landed=2)}

    def test_two_live_inner_nets_alternate(self):
        under = {}
        for stepping in ("outer_first", "take_turns"):
            net = clockwork([box("a", [1, 2, 3]), box("b", [4, 5, 6])], live_outer=False, stepping=stepping)
            under[stepping] = [fired.path[0].token for fired in run(deep_steps(net, 6))]
        assert under["outer_first"] == [1] * 3 + [2] * 3
        assert under["take_turns"] == [1, 2] * 3

    def test_quiescence_is_the_same_and_the_turn_starts_after_the_last(self):
        # Declared exposed, so that the program reaches the counters' ports: an encapsulated net
        # shields the nets inside it.
        net = clockwork([box("a", [1]), box("b", [2])], live_outer=False, stepping="take_turns", exposed=True)
        first, second = (b.counter for b in net.place_named("Shelf").tokens)
        assert run(deep_steps(net, 3)) == [up(1), up(2), None]
        assert net._ring_cursor == second.net_id, "the cursor: the member that fired last"
        NestedNets.put(first, "Low", [7])
        NestedNets.put(second, "Low", [8])
        assert run(deep_steps(net, 1)) == [up(1)], "round from after b: the outer net, then a"

    def test_the_cursor_is_forgotten_by_a_load_and_a_gone_net_starts_the_round_at_the_outer_net(self):
        net = clockwork([box("a", [1, 2])], stepping="take_turns", exposed=True)
        assert run(deep_steps(net, 2)) == ["Tick", up(1)]
        NestedNets.take(net, "Shelf", 1)  # the box is gone
        assert run(deep_steps(net, 1)) == ["Tick"]
        net = clockwork([box("a", [1, 2])], stepping="take_turns")
        run(deep_steps(net, 1))
        net.forget_cursors()
        assert net._ring_cursor is None and run(deep_steps(net, 1)) == ["Tick"]

    def test_a_member_s_turn_is_a_deep_step_and_only_the_net_it_fires_in_counts_it(self):
        def holder(label: str, inner_boxes) -> Box:
            return Box(label=label, counter=NetOperations.build([
                Place("Inside", Box, list(inner_boxes), nested=True),
            ]))
        net = clockwork([holder("outer box", [box("inner box", [1])])], stepping="take_turns")
        middle = net.place_named("Shelf").tokens[0].counter
        assert [member.step for member in NestedNets.members(net)] == [PathStep("Shelf", 1, "counter")]
        assert run(deep_steps(net, 3)) == [
            "Tick", InnerFiring((PathStep("Shelf", 1, "counter"), PathStep("Inside", 1, "counter")), "Up"), "Tick",
        ]
        inner = middle.place_named("Inside").tokens[0].counter
        assert FiringCounts.by_transition(inner) == {"Up": Counts(reserved=1, launched=1, landed=1)}
        assert FiringCounts.of_net(middle) == Counts(), "the net between does not count it"
        assert FiringCounts.by_transition(net) == {"Tick": Counts(reserved=2, launched=2, landed=2)}

    def test_the_rule_of_the_place_the_nets_stand_in_governs_them(self):
        for stepping, order in (("outer_first", [1, 1, 2, 2]), ("take_turns", [1, 2, 1, 2])):
            middle = NetOperations.build([
                Place("Inside", Box, [box("a", [1, 2]), box("b", [3, 4])], nested=True, stepping=stepping),
            ])
            net = clockwork([Box(label="holder", counter=middle)], live_outer=False)
            assert [fired.path[1].token for fired in run(deep_steps(net, 4))] == order, stepping

    def test_a_failing_inner_firing_took_its_turn(self):
        def explode(x: int) -> int:
            raise RuntimeError("boom")
        fragile = NetOperations.build([
            Place("Low", int, [1]),
            Transition("Up", explode, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
            Place("High", int),
        ])
        net = clockwork([Box(label="f", counter=fragile)], stepping="take_turns")
        assert run(deep_steps(net, 1)) == ["Tick"]
        with pytest.raises(TransitionFailedError):
            run(deep_steps(net, 1))
        assert net._ring_cursor == fragile.net_id
        assert run(deep_steps(net, 1)) == ["Tick"]

    def test_an_outer_first_firing_leaves_the_ring_s_cursor_where_it_is(self):
        net = clockwork([box("a", [1, 2]), box("b", [3, 4])], live_outer=False, stepping="outer_first")
        assert run(deep_steps(net, 1)) == [up(1)]
        assert net._ring_cursor is None, "no ring turn yet"
        net.place_named("Shelf").stepping = "take_turns"
        assert run(deep_steps(net, 2)) == [up(1), up(2)], "the ring starts at the net, then goes round"
        net = clockwork([box("a", [1])], stepping="outer_first")
        assert run(deep_steps(net, 1)) == ["Tick"] and net._ring_cursor == net.net_id
        net.place_named("Shelf").stepping = "take_turns"
        assert run(deep_steps(net, 1)) == [up(1)], "after the outer net: the box"

    def test_execute_net_and_the_sequential_runner_honour_it(self):
        net = clockwork([box("a", [1, 2])], stepping="take_turns")
        fired = run(fire_and_land(net, times=4))
        twice = Counts(reserved=2, launched=2, landed=2)
        assert fired == 4 and FiringCounts.by_transition(net) == {"Tick": twice}
        assert FiringCounts.by_transition(net.place_named("Shelf").tokens[0].counter) == {"Up": twice}
        net = clockwork([box("a", [1, 2])], stepping="take_turns")
        summary = run(Runner.run(RunContext(net=net), stop_after_n_firings=4))
        assert summary.transition_counts == {"Tick": twice}, "the inner firings are the counter's"
        assert summary.counts == Counts(reserved=4, launched=4, landed=4), "and the run's"
        assert FiringCounts.by_transition(net.place_named("Shelf").tokens[0].counter) == {"Up": twice}
        net = clockwork([box("a", [1, 2]), box("b", [3])], live_outer=False, stepping="take_turns")
        summary = run(Runner.run(RunContext(net=net)))
        assert summary.quiesced and summary.transition_counts == {}
        assert summary.counts == Counts(reserved=3, launched=3, landed=3), "the run's counts are every depth's"
        a, b = (held.counter for held in net.place_named("Shelf").tokens)
        assert FiringCounts.of_net(a) == twice and FiringCounts.of_net(b) == Counts(reserved=1, launched=1, landed=1)

    def test_the_setting_is_checked(self):
        with pytest.raises(ValueError):
            clockwork([], stepping="interleaved")
        with pytest.raises(TypeError):
            NetOperations.build([], deep_policy="outer_first")
