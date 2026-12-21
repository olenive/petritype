"""A net keeps, per transition, what it last worked out, and works it out again only
where a change can reach (``KeptAnswers``). Counted, never timed:
each guard and priority here counts its askings, and the tree tests count the nets a
choice enters. A run that waits is shown waking for ``recheck_every``, 30
milliseconds of a clock whose source the test moves by hand (``ManualTime``); what
is asserted is how often the guard was asked."""

import asyncio
import copy
import pickle
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from petritype import Clock, ExternalState, KeptAnswerError, ManualTime, petri_net
from petritype.core.filters import Filters, Guards, Parameter
from petritype.core.firings import Launching
from petritype.core.net_components import (
    Arcs,
    EnablingDegrees,
    Firable,
    Key,
    NestedNets,
    Net,
    NetCheck,
    NetOperations,
    NetParams,
    Place,
    SubnetPlace,
    Transition,
    TransitionStatuses,
)
from petritype.core.events import Port
from petritype.core.priorities import Priorities
from petritype.core.serialisation import NetJson, Templates
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import RunContext, Runner

pytestmark = pytest.mark.counts_calls

build = NetOperations.build

# The instant a clock moved by hand starts at.
NINE = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
RECHECK = timedelta(milliseconds=30)


def run(coroutine):
    return asyncio.run(coroutine)


def keep(x: int) -> int:
    return x


def nothing(x: Net) -> None:
    return None


# A guard a pickle can carry, and its askings.
PICKLED: Counter = Counter()


def pickled_guard(x: int) -> bool:
    PICKLED["asked"] += 1
    return False


def counted(asked: Counter, name: str, answer: Callable[[Any], bool] = lambda x: False):
    """A guard on the arc ``x`` that counts its askings under ``name``."""
    def guard(x):
        asked[name] += 1
        return answer(x)
    return Guards.function(guard, name=f"guard_{name}")


def readings(net: Net) -> None:
    """Every public reading of a net once, and a choice: what a program, a run and the
    runner ask of it."""
    TransitionStatuses.of_net(net)
    EnablingDegrees.of_net(net)
    Firable.offer(net)
    NetOperations.waiting(net)
    NestedNets.can_fire(net)
    NestedNets.any_enabled(net)
    maps = NetOperations.maps(net)
    for transition in net.transitions:
        NetCheck.transition_is_enabled(transition, net, maps[1], maps[0], maps[2])
    run(NetOperations.fire(net))


def wide(asked: Counter, width: int = 100) -> Net:
    """``width`` independent transitions, ``T<i>`` on ``P<i>``, each with a token its
    guard refuses: none enabled, every guard asked once a reading is made."""
    nodes: list = []
    for i in range(width):
        nodes.append(Place(f"P{i}", int, [i], port=True))
        nodes.append(Transition(f"T{i}", keep, guard=counted(asked, f"T{i}"), inputs=[Arcs.take("x", f"P{i}")]))
    return build(nodes)


class TestWithinOneNet:

    def test_a_token_arriving_in_one_place_asks_only_the_transitions_on_that_place(self):
        """21a. Before this, each reading asked all 100 guards again."""
        asked: Counter = Counter()
        net = wide(asked)
        readings(net)
        assert len(asked) == 100
        asked.clear()
        NestedNets.put(net, "P7", [70])
        readings(net)
        assert asked == Counter({"T7": 2}), "the transition on P7 alone, its guard asked of each of its two tokens"

    def test_choices_and_readings_repeated_with_no_change_ask_nothing(self):
        """21b."""
        asked: Counter = Counter()
        net = wide(asked, 5)
        readings(net)
        asked.clear()
        for _ in range(3):
            readings(net)
        assert asked == Counter()

    def test_a_parameter_set_asks_only_the_transitions_that_name_it(self):
        """21c. A guard, a priority and a filter that name ``limit``; a guard that does
        not; and a transition function that takes it, which reaches no answer."""
        asked: Counter = Counter()

        def under(x: int, limit: int) -> bool:
            asked["Guarded"] += 1
            return x < limit

        def urgency(x: int, limit: int) -> float:
            asked["Ranked"] += 1
            return float(limit)

        def plain(x: int) -> bool:
            asked["Plain"] += 1
            return False

        def filtered(x: int) -> bool:
            asked["Filtered"] += 1
            return True

        def takes_it(x: int, limit: int) -> int:
            return x

        net = build([
            Place("A", int, [1]), Place("B", int, [1]), Place("C", int, [1]),
            Place("D", int, [1], keys={"value": Key(lambda x: x, int)}), Place("E", int, [1]),
            Transition("Guarded", keep, guard=Guards.function(under), inputs=[Arcs.take("x", "A")]),
            Transition("Ranked", keep, priority=Priorities.function(urgency), inputs=[Arcs.take("x", "B")]),
            Transition("Plain", keep, guard=Guards.function(plain), inputs=[Arcs.take("x", "C")]),
            Transition("Filtered", keep, guard=Guards.function(filtered),
                       inputs=[Arcs.take("x", "D", filter=Filters.at_most("value", Parameter("limit")))]),
            Transition("Function", takes_it, guard=Guards.function(plain), inputs=[Arcs.take("x", "E")]),
        ], params={"limit": 5})
        TransitionStatuses.of_net(net)
        asked.clear()
        NetParams.set(net, "limit", 6)
        TransitionStatuses.of_net(net)
        assert asked == Counter({"Guarded": 1, "Ranked": 1, "Filtered": 1})

    def test_a_switch_asks_only_its_transition(self):
        """21c."""
        asked: Counter = Counter()
        net = wide(asked, 5)
        readings(net)
        asked.clear()
        NetOperations.switch_off(net, "T3")
        readings(net)
        assert asked == Counter(), "switched off, it is not asked: it is not enabled"
        NetOperations.switch_on(net, "T3")
        readings(net)
        assert asked == Counter({"T3": 1})

    def test_a_launch_and_a_landing_ask_only_what_they_reach(self):
        """21c. ``Move`` takes from ``In`` and puts into ``Mid``; ``Next`` takes from
        ``Mid``; ``Other`` is on a place neither touches."""
        asked: Counter = Counter()
        gate = threading.Event()

        def move(x: int) -> int:
            gate.wait(5)
            return x

        net = build([
            Place("In", int, [1, 2]), Place("Mid", int), Place("Elsewhere", int, [9]),
            Transition("Move", move, guard=counted(asked, "Move", lambda x: True), inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("y", "Mid")]),
            Transition("Next", keep, guard=counted(asked, "Next"), inputs=[Arcs.take("x", "Mid")]),
            Transition("Other", keep, guard=counted(asked, "Other"), inputs=[Arcs.take("x", "Elsewhere")]),
        ])
        TransitionStatuses.of_net(net)
        asked.clear()
        firing = run(NetOperations.fire(net, "Move"))
        assert asked == Counter(), "the launch uses the answer kept"
        TransitionStatuses.of_net(net)
        assert asked == Counter(), "Move is full, its one firing in flight: switched on, and not asked"
        gate.set()
        run(NetOperations.wait(net, [firing]))
        TransitionStatuses.of_net(net)
        assert asked == Counter({"Move": 1, "Next": 1}), "Move's own place and room, and Mid, where it landed"

    def test_a_token_read_by_a_firing_asks_the_transitions_on_its_place_at_launch_and_landing_alone(self):
        """21d."""
        asked: Counter = Counter()
        gate = threading.Event()

        def look(x: int) -> int:
            gate.wait(5)
            return x

        net = build([
            Place("Shelf", int, [1]), Place("Seen", int),
            Transition("Look", look, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")]),
            Transition("Take", keep, guard=counted(asked, "Take", lambda x: True), inputs=[Arcs.take("x", "Shelf")]),
        ])
        TransitionStatuses.of_net(net)
        asked.clear()
        firing = run(NetOperations.fire(net, "Look"))
        assert EnablingDegrees.of(net, net.transition_named("Take")).waiting_for_free_token
        assert asked == Counter({"Take": 1}), "asked at the launch, the token now read"
        for _ in range(3):
            TransitionStatuses.of_net(net)
            NetOperations.waiting(net)
        assert asked == Counter({"Take": 1}), "and not between"
        gate.set()
        run(NetOperations.wait(net, [firing]))
        assert EnablingDegrees.of(net, net.transition_named("Take")).enabling_degree == 1
        assert asked == Counter({"Take": 2}), "asked again at the landing, the token free"

    def test_a_guard_that_fails_is_asked_again_and_fails_again(self):
        """21i."""
        asked: Counter = Counter()

        def broken(x: int) -> bool:
            asked["guard"] += 1
            raise RuntimeError("broken")

        def badly(x: int) -> float:
            asked["priority"] += 1
            raise RuntimeError("badly")

        for guard, priority, key in ((Guards.function(broken), 0.0, "guard"), (None, Priorities.function(badly), "priority")):
            asked.clear()
            net = build([Place("In", int, [1]), Transition("T", keep, guard=guard, priority=priority,
                                                         inputs=[Arcs.take("x", "In")])])
            for times in (1, 2, 3):
                with pytest.raises(RuntimeError):
                    Firable.offer(net)
                assert asked[key] == times, key


class TestNetsInside:

    @staticmethod
    def inner(asked: Counter, name: str) -> Net:
        """An exposed net with a guard, refusing, that counts its askings under ``name``."""
        return build([
            Place("Lobby", int, [1], port=True), Place("Arena", int, [1]),
            Transition(f"{name}.Lobby", keep, guard=counted(asked, f"{name}.Lobby"), inputs=[Arcs.take("x", "Lobby")]),
            Transition(f"{name}.Arena", keep, guard=counted(asked, f"{name}.Arena"), inputs=[Arcs.take("x", "Arena")]),
        ], exposed=True)

    def test_a_change_in_the_net_around_asks_nothing_in_an_unchanged_net_inside(self):
        """21e."""
        asked: Counter = Counter()
        net = build([
            Place("Shelf", Net, [self.inner(asked, "carried")], nested=True),
            SubnetPlace("Level", self.inner(asked, "subnet")),
            Place("Door", int, port=True),
            Transition("Enter", keep, guard=counted(asked, "Enter"), inputs=[Arcs.take("x", "Door")]),
        ], exposed=True)
        readings(net)
        asked.clear()
        NestedNets.put(net, "Door", [1])
        readings(net)
        assert asked == Counter({"Enter": 1})

    def test_a_token_through_a_port_asks_only_the_inner_transitions_on_that_port(self):
        """21e."""
        asked: Counter = Counter()
        level = self.inner(asked, "subnet")
        net = build([SubnetPlace("Level", level)], exposed=True)
        readings(net)
        TransitionStatuses.of_net(level)
        asked.clear()
        NestedNets.put(net, Port("Level", "Lobby"), [2])
        readings(net)
        TransitionStatuses.of_net(level)
        assert asked == Counter({"subnet.Lobby": 2})

    def test_a_change_deep_inside_a_carried_net_asks_the_transitions_on_its_tokens_place_in_each_net_around(self):
        """21e. ``top`` carries ``middle`` on its shelf, which carries ``leaf`` in its
        box; a token put into the leaf asks, in each net around, the transition on the
        place of the token that carries it, and nothing else there."""
        asked: Counter = Counter()
        leaf = self.inner(asked, "leaf")
        middle = build([
            Place("Box", Net, [leaf], nested=True), Place("Other", int, [1]),
            Transition("middle.Box", nothing, guard=counted(asked, "middle.Box"), inputs=[Arcs.read("x", "Box")]),
            Transition("middle.Other", keep, guard=counted(asked, "middle.Other"), inputs=[Arcs.take("x", "Other")]),
        ], exposed=True)
        top = build([
            Place("Shelf", Net, [middle], nested=True), Place("Other", int, [1]),
            Transition("top.Shelf", nothing, guard=counted(asked, "top.Shelf"), inputs=[Arcs.read("x", "Shelf")]),
            Transition("top.Other", keep, guard=counted(asked, "top.Other"), inputs=[Arcs.take("x", "Other")]),
        ], exposed=True)
        for net in (top, middle, leaf):
            TransitionStatuses.of_net(net)
        asked.clear()
        NestedNets.put(leaf, "Arena", [5])
        for net in (top, middle, leaf):
            TransitionStatuses.of_net(net)
        # Each worked out once, its guard asked once of each token: on a place of nets the
        # search that counts tokens in use reads what the search for a launch asked.
        assert asked == Counter({"top.Shelf": 1, "middle.Box": 1, "leaf.Arena": 2})

    def test_a_choice_enters_only_the_nets_inside_that_changed(self, monkeypatch):
        """21f. Fifty nets in a place, each with a transition that never fires: after
        the first choice, one changed net is the only one entered, and asked."""
        asked: Counter = Counter()
        nets = [self.inner(asked, f"n{i}") for i in range(50)]
        world = build([Place("Rack", Net, nets, nested=True)], exposed=True)
        entered: list[int] = []
        choice = Launching.choice

        async def counted_choice(net, *args, **kwargs):
            entered.append(net.net_id)
            return await choice(net, *args, **kwargs)

        monkeypatch.setattr(Launching, "choice", staticmethod(counted_choice))
        assert run(NetOperations.fire(world)) is None
        assert len(entered) == 51 and len(asked) == 100, "the first choice enters every net"
        entered.clear()
        asked.clear()
        assert run(NetOperations.fire(world)) is None
        assert entered == [world.net_id] and asked == Counter(), "a choice with nothing changed enters none"
        NestedNets.put(nets[17], "Arena", [3])
        assert run(NetOperations.fire(world)) is None
        assert entered == [world.net_id, world.net_id, nets[17].net_id], "the world, then the one net that changed"
        assert asked == Counter({"n17.Arena": 2})


class TestTheMark:

    def test_a_marked_transition_is_asked_at_every_choice_and_reading(self):
        """21g."""
        asked: Counter = Counter()
        net = build([
            Place("In", int, [1]),
            Transition("Clock", keep, guard=counted(asked, "Clock"), inputs=[Arcs.take("x", "In")],
                       reads_external_state=ExternalState(what="the clock")),
            Transition("Plain", keep, guard=counted(asked, "Plain"), inputs=[Arcs.take("x", "In")]),
        ])
        for times in (1, 2, 3):
            TransitionStatuses.of_net(net)
            assert asked == Counter({"Clock": times, "Plain": 1})
        run(NetOperations.fire(net))
        assert asked == Counter({"Clock": 4, "Plain": 1})

    def test_a_waiting_run_wakes_when_a_recheck_is_due_and_asks_again(self):
        """21g. The guard reads a counter the net does not hold and passes at its third
        asking; the run that never ends has nothing else to wake it, and waits until
        the clock reads the recheck."""
        asked: Counter = Counter()

        def third_time(x: int) -> bool:
            asked["Clock"] += 1
            return asked["Clock"] >= 3

        source = ManualTime(NINE)
        net = build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Clock", keep, guard=Guards.function(third_time), inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("y", "Out")],
                       reads_external_state=ExternalState(what="a counter", recheck_every=RECHECK)),
        ], clock=Clock.real(source))
        assert NetOperations.recheck_in(net) is None, "asked not yet"
        ctx = RunContext(net=net, stop=asyncio.Event())

        async def go():
            task = asyncio.ensure_future(Runner.run_indefinitely(ctx))
            for times in (1, 2):
                while asked["Clock"] < times:
                    await asyncio.sleep(0)
                for _turn in range(20):
                    await asyncio.sleep(0)
                assert asked["Clock"] == times and not net.place_named("Out").tokens, "it waits for the recheck"
                source.move_on(RECHECK)
            while not net.place_named("Out").tokens:
                await asyncio.sleep(0)
            while NetOperations.recheck_in(net) is None:
                await asyncio.sleep(0)  # its next choice, after the landing, asks again
            ctx.stop.set()
            await asyncio.wait_for(task, timeout=5)

        run(asyncio.wait_for(go(), timeout=5))
        assert asked["Clock"] == 3 and net.place_named("Out").tokens == [1]
        assert NetOperations.recheck_in(net) == RECHECK, "asked last at the reading it fired at"

    def test_until_returned_wakes_when_a_recheck_is_due(self):
        """21g. With nothing in flight, ``until_returned`` ends at the recheck, and not
        before it."""
        source = ManualTime(NINE)
        net = build([
            Place("In", int, [1]),
            Transition("Clock", keep, guard=Guards.function(lambda x: False, name="never"),
                       inputs=[Arcs.take("x", "In")],
                       reads_external_state=ExternalState(recheck_every=RECHECK)),
        ], clock=Clock.real(source))
        TransitionStatuses.of_net(net)

        async def go():
            waiting = asyncio.ensure_future(NetOperations.until_returned(net))
            for _turn in range(20):
                await asyncio.sleep(0)
            assert not waiting.done(), "the clock has not moved"
            source.move_on(RECHECK - timedelta(milliseconds=1))
            for _turn in range(20):
                await asyncio.sleep(0)
            assert not waiting.done(), "a millisecond short of the recheck"
            source.move_on(timedelta(milliseconds=1))
            await asyncio.wait_for(waiting, timeout=5)

        run(go())

    @pytest.mark.parametrize("interval", [timedelta(0), timedelta(seconds=-1), 1.5, "1s", True])
    def test_an_interval_that_is_not_a_positive_length_of_time_is_refused_naming_the_transition(self, interval):
        with pytest.raises(ValueError, match="transition 'Clock' reads external state rechecked every"):
            Transition("Clock", keep, reads_external_state=ExternalState(recheck_every=interval))

    def test_the_check_catches_a_guard_that_reads_outside_state_without_the_mark(self):
        """21h, and silent with the mark."""
        outside = {"open": False}

        def door(x: int) -> bool:
            return outside["open"]

        for marked in (False, True):
            outside["open"] = False
            net = build([
                Place("In", int, [1]),
                Transition("Door", keep, guard=Guards.function(door), inputs=[Arcs.take("x", "In")],
                           reads_external_state=ExternalState(what="the door") if marked else None),
            ])
            NetOperations.check_kept_answers(net)
            assert NetOperations.checks_kept_answers(net)
            assert not TransitionStatuses.of_net(net)["Door"].enabling.enabled
            outside["open"] = True
            if marked:
                assert TransitionStatuses.of_net(net)["Door"].enabling.enabled
                continue
            with pytest.raises(KeptAnswerError, match="net '#[0-9]+' kept an answer for transition 'Door'"):
                TransitionStatuses.of_net(net)
            NetOperations.check_kept_answers(net, on=False)
            assert not TransitionStatuses.of_net(net)["Door"].enabling.enabled, "unchecked, the kept answer stands"

    def test_the_check_covers_the_nets_inside_those_that_come_in_later_included(self):
        outside = {"open": False}

        def door(x: int) -> bool:
            return outside["open"]

        def room() -> Net:
            return build([Place("In", int, [1]), Transition("Door", keep, guard=Guards.function(door),
                                                             inputs=[Arcs.take("x", "In")])], exposed=True)

        first = room()
        world = build([Place("Rooms", Net, [first], nested=True)], exposed=True)
        NetOperations.check_kept_answers(world)
        later = room()
        NestedNets.put(world, "Rooms", [later])
        assert NetOperations.checks_kept_answers(first) and NetOperations.checks_kept_answers(later)


class TestWhatStartsWithNothingKept:

    def test_an_abandoned_functions_return_frees_its_tokens_when_the_net_notices_it(self):
        """21j. Its tokens stay in use until a call on the net tells its return; then
        the transitions on their places are asked again. Real time is moved past the
        limit by hand once the transition function has begun: a transition function
        that has not begun never runs."""
        gate, begun = threading.Event(), threading.Event()
        source = ManualTime(NINE)

        def stuck(x: int) -> int:
            begun.set()
            gate.wait(5)
            return x

        net = build([
            Place("Shelf", int, [1]), Place("Out", int),
            Transition("Read", stuck, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=0.03),
            Transition("Take", keep, inputs=[Arcs.take("x", "Shelf")], outputs=[Arcs.output("y", "Out")]),
        ], clock=Clock.real(source))
        take = net.transition_named("Take")

        async def go():
            firing = await NetOperations.fire(net, "Read")
            assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
            source.move_on(timedelta(seconds=1))
            while firing.outcome is None:  # until it is out of time: failed, its function abandoned
                await asyncio.sleep(0.01)
                await NetOperations.catch_up(net)
            assert not firing.outcome.landed
            assert EnablingDegrees.of(net, take).waiting_for_free_token, "the token is still in use"
            gate.set()
            (record,) = net._abandoned
            record.returned.wait(5)
            assert EnablingDegrees.of(net, take).waiting_for_free_token, "returned, and the net has not noticed"
            await asyncio.sleep(0.01)  # the loop runs on, and tells the net nothing
            assert EnablingDegrees.of(net, take).waiting_for_free_token, "no call yet: still in use"
            await NetOperations.catch_up(net)  # the next call on the net tells it
            assert EnablingDegrees.of(net, take).enabling_degree == 1, "noticed: free"

        run(go())

    def test_a_copy_and_a_pickle_start_with_everything_marked(self):
        """21k."""
        asked: Counter = Counter()
        net = wide(asked, 3)
        TransitionStatuses.of_net(net)
        for copied in (copy.deepcopy, copy.copy, lambda net: net.model_copy()):
            asked.clear()
            again = copied(net)
            TransitionStatuses.of_net(again)
            assert asked == Counter({"T0": 1, "T1": 1, "T2": 1})
            asked.clear()
            TransitionStatuses.of_net(net)
            assert asked == Counter(), "the original keeps its own"
        net = build([Place("In", int, [1]), Transition("T", keep, guard=Guards.function(pickled_guard),
                                                        inputs=[Arcs.take("x", "In")])])
        TransitionStatuses.of_net(net)
        PICKLED.clear()
        TransitionStatuses.of_net(pickle.loads(pickle.dumps(net)))
        assert PICKLED == Counter({"asked": 1})

    def test_a_save_loaded_and_a_restore_start_with_everything_marked(self):
        """21k."""
        asked: Counter = Counter()

        def gate(x: int) -> bool:
            asked["Pass"] += 1
            return x > 1

        def factory() -> Net:
            return build([Place("In", int, [1], port=True), Place("Out", int),
                          Transition("Pass", keep, guard=Guards.function(gate), inputs=[Arcs.take("x", "In")],
                                     outputs=[Arcs.output("y", "Out")])], template="Test Kept")

        Templates.register("Test Kept", factory)
        try:
            net = factory()
            assert not TransitionStatuses.of_net(net)["Pass"].enabling.enabled
            saved = NetJson.save(net)
            saved["marking"]["In"] = [2]
            NetJson.load_into(net, saved)
            assert TransitionStatuses.of_net(net)["Pass"].enabling.enabled, "the loaded marking is asked"
            asked.clear()
            restored = NetJson.restore(saved)
            assert TransitionStatuses.of_net(restored)["Pass"].enabling.enabled and asked["Pass"] == 1
        finally:
            Templates.forget("Test Kept")


# --- the runner, the drawing and the topology --------------------------------------------


class TestTheRunnerDrawingAndTopology:

    def test_a_started_net_wakes_when_a_recheck_is_due_and_takes_its_turn(self):
        """Rule 13: the runner hands out a wake with nothing in flight, once for each
        time an answer stops holding, and the net's next turn asks again."""
        asked: Counter = Counter()
        source = ManualTime(NINE)

        def third_asking(x: int) -> bool:
            asked["Clock"] += 1
            return asked["Clock"] >= 3

        @petri_net(name="clocked", mode="24/7", description="A guard that reads a counter, rechecked every 30 ms")
        def clocked() -> Net:
            return build([
                Place("In", int, [1]), Place("Out", int),
                Transition("Clock", keep, guard=Guards.function(third_asking), inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("y", "Out")],
                           reads_external_state=ExternalState(what="a counter", recheck_every=RECHECK)),
            ], clock=Clock.real(source))

        owner = Owner(Registry.from_factories([clocked]))
        moved: list[int] = []  # the askings when the clock was moved

        async def go() -> list[dict]:
            lines = []
            await owner.handle({"id": "1", "method": "load", "params": {"net": "clocked"}})
            out = await owner.handle({"id": "2", "method": "start", "params": {}})
            queue = list(out.launches)
            while queue and not any(line.get("method") == "landed" for line in lines):
                wake = asyncio.ensure_future(queue.pop(0).coroutine)
                # With Clock in flight the wake is at its transition function's return, which
                # comes once the transition function's thread has had a turn, however many
                # turns the event loop has had.
                if not any(line.get("method") == "launched" for line in lines):
                    for _turn in range(20):
                        await asyncio.sleep(0)
                    if not wake.done():
                        moved.append(asked["Clock"])  # the wake waits for the recheck
                        source.move_on(RECHECK)
                out = await owner.completed(await wake)
                lines += out.lines
                queue.extend(out.launches)
            for launch in queue:
                launch.coroutine.close()  # the next wake, which no one waits for
            return lines

        lines = run(asyncio.wait_for(go(), timeout=5))
        landed = [line["params"]["transition"] for line in lines if line.get("method") == "landed"]
        assert asked["Clock"] == 3 and landed == ["Clock"]
        assert moved == [2], "asked at the load and at the start, then woken once, when the clock read the recheck"

    def test_the_mark_is_drawn_after_the_guard_with_its_tooltip_line(self):
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel
        rows = NodeLabel.transition_rows(Transition(
            "Clock", keep, guard=Guards.function(lambda x: True, name="due"),
            reads_external_state=ExternalState(what="the clock", recheck_every=timedelta(seconds=1)),
        ))
        assert [row for row, _what in rows] == ["Clock", "[due]", "reads external state: the clock, rechecked every 1s",
                                                "(keep)"]
        assert rows[2][1] == (
            "its guard, a filter or its priority reads what the net does not hold, so the net asks again rather "
            "than keeping the answer"
        )
        words = [
            ExternalState().words(), ExternalState(what="the clock").words(),
            ExternalState(recheck_every=timedelta(milliseconds=1500)).words(),
            ExternalState(recheck_every=timedelta(minutes=5)).words(),
            ExternalState(recheck_every=timedelta(seconds=90)).words(),
        ]
        assert words == [
            "reads external state", "reads external state: the clock", "reads external state, rechecked every 1500ms",
            "reads external state, rechecked every 5min", "reads external state, rechecked every 90s",
        ]

    def test_the_topology_carries_the_mark_and_leaves_it_out_when_unmarked(self):
        from petritype.runner.translate import Topologies
        net = build([
            Place("In", int),
            Transition("Plain", keep, inputs=[Arcs.take("x", "In")]),
            Transition("Marked", keep, inputs=[Arcs.take("x", "In")], reads_external_state=ExternalState()),
            Transition("Stated", keep, inputs=[Arcs.take("x", "In")], reads_external_state=ExternalState(
                what="the clock", recheck_every=timedelta(milliseconds=1500),
            )),
        ])
        written = {entry["name"]: entry for entry in Topologies.of(net).model_dump(mode="json", exclude_none=True)["transitions"]}
        assert "reads_external_state" not in written["Plain"]
        assert written["Marked"]["reads_external_state"] == {}
        assert written["Stated"]["reads_external_state"] == {"recheck_every": 1.5, "what": "the clock"}
