"""An observer is called at every change, and a net that nothing observes pays nothing
for observation.

An observer belongs to the net (``NetOperations.observe``): it is called once for each
event of the net, and with ``inside`` of every net inside it, in the order the events
happen, within the call that makes the change and on its thread, with the event, the
way down to the net it happened in and that net, live, as the event left it. A net that
keeps no record, has no observer and is inside no net observed with ``inside`` makes no
event and no text for a token. Where a test needs to see a run's rounds it gives the
run an inbox that marks each round (``RoundMarks``)."""

import asyncio
import logging
import threading

import pytest
from pydantic import BaseModel

from petritype import (
    Added,
    Arcs,
    ControlSpec,
    ExecutionMode,
    Extend,
    Failed,
    FiringCounts,
    Launched,
    Net,
    NetOperations,
    ParamChanged,
    PathStep,
    Place,
    Removed,
    RunContext,
    Runner,
    SetParam,
    SetTokens,
    SubnetPlace,
    SwitchOff,
    SwitchOn,
    Switched,
    Transition,
    TransitionFailedError,
    apply_control,
)
from petritype import runtime
from petritype.core import events, net_components, serialisation
from petritype.core.net_components import NestedNets, NetParams
from firing_helpers import fire_one, run_one
from tests.test_a_run_goes_by_rounds import RoundMarks, turns

MODES = [ExecutionMode.CONCURRENT, ExecutionMode.SEQUENTIAL]
MODE_IDS = ["concurrent", "sequential"]


def keep(x: int) -> int:
    return x


def more(n: int) -> int:
    return n + 1


def kinds(seen: list) -> list:
    return [(type(event).__name__, getattr(event, "transition", None)) for event, *_rest in seen]


def watching(net: Net, *, inside: bool = True) -> list:
    """Attach an observer to ``net`` and return what it is told: each call's event, way
    down, the net it was handed, and the thread it was called on."""
    seen: list = []
    NetOperations.observe(net, lambda event, path, at: seen.append(
        (event, path, at, threading.get_ident())), inside=inside)
    return seen


def lane(function=keep, *, inline: bool = False, tokens=(1,)) -> Net:
    """``In -(Work)-> Out``, exposed."""
    return NetOperations.build([
        Place("In", int, list(tokens)), Place("Out", int),
        Transition("Work", function, inline=inline, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True, params={"speed": 1})


# --- A. attached and detached at any time ---------------------------------------------------------


class TestAttachingAndDetaching:

    @pytest.mark.asyncio
    async def test_an_observer_detached_is_called_no_more_and_one_attached_mid_run_from_then_on(self):
        net = NetOperations.build([
            Place("Count", int, [0]),
            Transition("Tick", more, inline=True, inputs=[Arcs.take("n", "Count")], outputs=[Arcs.output("m", "Count")]),
        ])
        early, late = [], []
        rounds = 0
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
        first = NetOperations.observe(net, lambda event, _path, _net: early.append(event.firing))

        def each_round() -> None:
            nonlocal rounds
            rounds += 1
            if rounds == 3:
                NetOperations.unobserve(net, first)
                NetOperations.observe(net, lambda event, _path, _net: late.append(event.firing))
            if rounds == 5:
                assert ctx.stop is not None
                ctx.stop.set()

        ctx.inbox = RoundMarks(each_round)
        await asyncio.wait_for(Runner.run_indefinitely(ctx), 5)
        assert early == [1, 1, 2, 2], "the first two rounds' launches and landings"
        assert late == [3, 3, 4, 4, 5, 5], "from the third round on, none from before"

    def test_an_observer_attached_during_a_call_is_called_from_the_next_event_on(self):
        net = lane(tokens=())
        later: list = []

        def attach_once(event, _path, at) -> None:
            if not later:
                later.append("attached")
                NetOperations.observe(at, lambda event, _path, _net: later.append(event))

        NetOperations.observe(net, attach_once)
        NestedNets.put(net, "In", [1, 2])
        assert later == ["attached", Added("In", 2)]

    def test_an_observer_detached_during_a_call_is_not_called_again_even_for_that_event(self):
        net = lane(tokens=())
        calls: list = []
        holder: dict = {}

        def detach_the_other(event, _path, at) -> None:
            calls.append(("first", event))
            if "second" in holder:
                NetOperations.unobserve(at, holder.pop("second"))

        NetOperations.observe(net, detach_the_other)
        holder["second"] = NetOperations.observe(net, lambda event, _path, _net: calls.append(("second", event)))
        NestedNets.put(net, "In", [1])
        assert calls == [("first", Added("In", 1))]

    def test_unobserve_refuses_an_observation_not_attached_to_the_net(self):
        net, other = lane(), lane()
        observation = NetOperations.observe(net, lambda *_: None)
        with pytest.raises(ValueError, match="not attached to the net"):
            NetOperations.unobserve(other, observation)
        NetOperations.unobserve(net, observation)
        with pytest.raises(ValueError, match="not attached to the net"):
            NetOperations.unobserve(net, observation)

    def test_an_observer_is_a_plain_function(self):
        async def awaited(event, path, net) -> None:
            return None

        with pytest.raises(TypeError, match="plain function"):
            NetOperations.observe(lane(), awaited)
        with pytest.raises(TypeError, match="an observer is a function"):
            NetOperations.observe(lane(), "not a function")  # type: ignore[arg-type]

    def test_a_copy_and_a_pickle_of_a_net_are_observed_by_nobody(self):
        import copy
        import pickle

        net = lane()
        seen = watching(net)
        for duplicate in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
            NestedNets.put(duplicate, "In", [5])
        assert seen == []


# --- A. every way a net changes, in order, on the thread that changes it --------------------------


class TestEveryChange:

    def test_input_commands_and_a_press_are_told_one_event_at_a_time_as_each_left_the_net(self):
        """``SetTokens`` removes the oldest first and adds one token at a time, so each
        call sees the net as that one event left it."""
        net = lane(tokens=(1, 2))
        NetOperations.observe(net, lambda event, _path, at: seen.append(
            (event, list(at.place("In").tokens), sorted(at.switched_off), at.params["speed"])))
        seen: list = []
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        for command in (SwitchOff("Work"), SetTokens("In", [7, 8]), SetParam("speed", 2), SwitchOn("Work")):
            ctx.inbox.put_nowait(command)
        apply_control(ctx, ControlSpec.inject("In", lambda _value: 9, "add"), None)
        Runner.drain_inbox(ctx)
        assert seen == [
            (Switched("Work", False), [1, 2], ["Work"], 1),
            (Removed("In", 1), [2], ["Work"], 1),
            (Removed("In", 2), [], ["Work"], 1),
            (Added("In", 3), [7], ["Work"], 1),
            (Added("In", 4), [7, 8], ["Work"], 1),
            (ParamChanged("speed"), [7, 8], ["Work"], 2),
            (Switched("Work", True), [7, 8], [], 2),
            (Added("In", 5), [7, 8, 9], [], 2),
        ]

    def test_a_put_a_take_and_a_parameter_set_from_outside_are_told(self):
        net = lane(tokens=())
        seen = watching(net)
        NestedNets.put(net, "In", [4, 5])
        NestedNets.take(net, "In", 2)
        NetParams.set(net, "speed", 3)
        assert [event for event, *_rest in seen] == [
            Added("In", 1), Added("In", 2), Removed("In", 1), Removed("In", 2), ParamChanged("speed"),
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
    async def test_a_run_tells_every_change_on_its_own_thread_never_on_a_transition_function_s(self, mode):
        called_on: list = []

        def work(x: int) -> int:
            called_on.append(threading.get_ident())
            return x

        net = lane(work, tokens=(1, 2))
        seen = watching(net)
        await Runner.run(RunContext(net=net, mode=mode))
        assert len(called_on) == 2 and len(seen) == 4
        assert {thread for *_rest, thread in seen} == {threading.get_ident()}
        assert not set(called_on) & {thread for *_rest, thread in seen}

    def test_a_firing_asked_from_outside_is_told_at_both_moments(self):
        net = lane()
        seen = watching(net)
        asyncio.run(fire_one(net))
        assert kinds(seen) == [("Launched", "Work"), ("Landed", "Work")]
        assert all(path == () and at is net for _event, path, at, _thread in seen)

    def test_a_failing_observer_never_disturbs_the_change_and_the_net_carries_on(self, caplog):
        """Rules 28 and 29: a command of three tokens is
        applied whole though an observer raises on the second; the record holds every
        event and every other observer is told of each. By default the net carries on:
        nothing is raised, the failure is logged at error level each time it happens,
        naming the net, the event and the error, and counted on the net. The failing
        observer stays attached and is told of the next change."""
        net = lane(tokens=())
        net.record_events = True
        seen: list = []
        told: list = []

        def refuse_even(event, _path, _net) -> None:
            told.append(event)
            if isinstance(event, Added) and event.token_id % 2 == 0:
                raise LookupError("no")

        NetOperations.observe(net, refuse_even)
        NetOperations.observe(net, lambda event, _path, _net: seen.append(event))
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("In", [1, 2, 3]))
        with caplog.at_level(logging.ERROR, logger="petritype.core.net_components"):
            assert Runner.drain_inbox(ctx) == 1, "applied, nothing raised"
            assert net.place("In").tokens == [1, 2, 3], "the command applied whole"
            assert seen == [Added("In", 1), Added("In", 2), Added("In", 3)], "the other observer told of each"
            assert net.drain_events() == seen, "the record as the net is"
            assert net.observer_failures == 1
            ctx.inbox.put_nowait(Extend("In", [4]))
            Runner.drain_inbox(ctx)
        assert told[-1] == Added("In", 4), "still attached, told of the next change"
        assert net.observer_failures == 2
        logged = [record for record in caplog.records if record.name == "petritype.core.net_components"]
        assert [record.levelno for record in logged] == [logging.ERROR, logging.ERROR], "logged each time"
        message = logged[0].getMessage()
        assert f"an observer of net '#{net.net_id}' failed" in message
        assert "Added(place='In', token_id=2, firing=None)" in message and "LookupError: no" in message
        assert "what the observer shows of it may be wrong" in message

    @pytest.mark.asyncio
    async def test_an_observer_that_stops_on_failure_hands_its_error_on_once_the_change_is_whole(self):
        """Rule 29: attached with ``stop_on_failure``, its failure goes on out of the
        call once the change is whole, the command applied whole and every other
        observer told; a run ends with it, having landed what was in flight. It stays
        attached."""
        net = lane(tokens=())
        net.record_events = True
        seen: list = []
        told: list = []

        def refuse_the_second(event, _path, _net) -> None:
            told.append(event)
            if isinstance(event, Added) and event.token_id == 2:
                raise LookupError("no")

        NetOperations.observe(net, refuse_the_second, stop_on_failure=True)
        NetOperations.observe(net, lambda event, _path, _net: seen.append(event))
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("In", [1, 2, 3]))
        with pytest.raises(LookupError, match="no"):
            await Runner.run(ctx)
        assert net.place("In").tokens == [1, 2, 3], "the command applied whole"
        assert seen == [Added("In", 1), Added("In", 2), Added("In", 3)], "the other observer told of each"
        assert net.drain_events() == seen, "the record as the net is"
        assert FiringCounts.of_net(net).launched == 0, "the run went no further"
        assert net.observer_failures == 1
        summary = await Runner.run(RunContext(net=net))
        assert summary.counts.landed == 3 and told[-1].__class__.__name__ == "Landed", "still attached"


# --- B. a net that nothing observes pays nothing ---------------------------------------------------


EVENT_CLASSES = ("Launched", "Landed", "Failed", "FunctionReturned", "Added", "Removed", "Switched", "ParamChanged",
                 "Resynced", "Nested")


def counting_events(monkeypatch, built: list) -> None:
    """Every event the library makes, counted in ``built`` by its kind."""
    for module in (net_components, runtime, serialisation):
        for name in EVENT_CLASSES:
            if not hasattr(module, name):
                continue
            original = getattr(events, name)

            def __init__(self, *args, _original=original, **kwargs):
                built.append(_original.__name__)
                _original.__init__(self, *args, **kwargs)

            monkeypatch.setattr(module, name, type(name, (original,), {"__init__": __init__}))


def loud_tokens(said: list):
    """A token class whose every rendering, its ``repr``, ``str``, ``format`` and
    label, is counted in ``said``."""

    class Loud(BaseModel):
        n: int

        def __repr__(self) -> str:
            said.append("repr")
            return f"Loud({self.n})"

        def __str__(self) -> str:
            said.append("str")
            return f"Loud({self.n})"

        def __format__(self, spec: str) -> str:
            said.append("format")
            return f"Loud({self.n})"

        def model_dump_json(self, *args, **kwargs) -> str:
            said.append("label")
            return super().model_dump_json(*args, **kwargs)

    return Loud


def bump(token):
    return type(token)(n=token.n + 1)


class _Box(BaseModel):
    inner: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"counter": self.inner}


class TestANetNobodyObservesPaysNothing:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
    async def test_it_makes_no_event_no_text_for_a_token_and_keeps_nothing(self, mode, monkeypatch):
        said: list = []
        built: list = []
        Loud = loud_tokens(said)
        inner = NetOperations.build([
            Place("A", Loud, [Loud(n=1)]), Place("B", Loud),
            Transition("Move", bump, inputs=[Arcs.take("token", "A")], outputs=[Arcs.output("moved", "B")]),
        ], exposed=True)
        net = NetOperations.build([
            Place("In", Loud, [Loud(n=0), Loud(n=10)]), Place("Out", Loud),
            Place("Shelf", _Box, [_Box(inner=inner)], nested=True),
            Transition("Work", bump, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("worked", "Out")]),
        ], exposed=True, params={"speed": 1})
        counting_events(monkeypatch, built)
        ctx = RunContext(net=net, mode=mode, inbox=asyncio.Queue())
        for command in (Extend("In", [Loud(n=20)]), SwitchOff("Work"), SwitchOn("Work"), SetParam("speed", 2),
                        SetTokens("Out", [Loud(n=30)])):
            ctx.inbox.put_nowait(command)
        await Runner.run(ctx)
        await run_one(ctx)
        NestedNets.put(inner, "A", [Loud(n=5)])
        NestedNets.take(inner, "A", 1)
        assert await run_one(ctx) == 0
        assert FiringCounts.of_net(net).landed == 3 and FiringCounts.of_net(inner).landed == 1
        assert built == [], "no event was made"
        assert said == [], "no text was made for a token"
        assert net.drain_events() == [] and inner.drain_events() == []

    @pytest.mark.asyncio
    async def test_a_failure_of_a_net_nobody_observes_makes_no_event(self, monkeypatch):
        built: list = []

        def fail(x: int) -> int:
            raise ValueError("no")

        net = lane(fail)
        counting_events(monkeypatch, built)
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(net=net))
        assert built == [] and net.place("In").tokens == [1]

    @pytest.mark.asyncio
    async def test_an_observer_attached_mid_run_sees_every_later_change_in_order_and_none_before(self):
        said: list = []
        Loud = loud_tokens(said)
        net = NetOperations.build([
            Place("Count", Loud, [Loud(n=0)]),
            Transition("Tick", bump, inline=True, inputs=[Arcs.take("token", "Count")],
                       outputs=[Arcs.output("next", "Count")]),
        ])
        seen: list = []
        rounds = 0
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

        def each_round() -> None:
            nonlocal rounds
            rounds += 1
            if rounds == 4:
                NetOperations.observe(net, lambda event, _path, at: seen.append(
                    (type(event).__name__, event.firing, [token.n for token in at.place("Count").tokens])))
            if rounds == 6:
                assert ctx.stop is not None
                ctx.stop.set()

        ctx.inbox = RoundMarks(each_round)
        await asyncio.wait_for(Runner.run_indefinitely(ctx), 5)
        assert seen == [
            ("Launched", 4, []), ("Landed", 4, [4]),
            ("Launched", 5, []), ("Landed", 5, [5]),
            ("Launched", 6, []), ("Landed", 6, [6]),
        ]
        assert said == [] and net.drain_events() == [], "observed, the net still makes no text and keeps no record"

    def test_observing_one_net_does_not_observe_another(self, monkeypatch):
        built: list = []
        observed, other = lane(tokens=()), lane(tokens=())
        NetOperations.observe(observed, lambda *_: None)
        counting_events(monkeypatch, built)
        NestedNets.put(other, "In", [1])
        assert built == []
        NestedNets.put(observed, "In", [1])
        assert built == ["Added"]

    def test_the_record_is_kept_while_asked_and_switched_on_and_off_as_the_net_lives(self):
        net = lane(tokens=())
        NestedNets.put(net, "In", [1])
        net.record_events = True
        NestedNets.put(net, "In", [2])
        net.record_events = False
        NestedNets.put(net, "In", [3])
        assert net.drain_events() == [Added("In", 2)]


# --- C. the purpose: every step a net takes ----------------------------------------------------------


class TestEveryStepIsSeen:

    @pytest.mark.asyncio
    async def test_a_round_that_launches_in_several_steps_and_lands_several_tells_each_in_order(self):
        """``Take`` and ``Copy`` launch in the first step; ``Take`` empties ``P``, so
        ``Sweep``, held back by its inhibitor arc on ``P``, launches in the second step
        of the same round; the land phase lands the three in the order launched. At
        each launch the live net shows that firing in flight and its tokens taken."""
        net = NetOperations.build([
            Place("P", int, [1]), Place("Q", int, [2]), Place("R", int, [3]), Place("Out", int),
            Transition("Take", keep, inline=True, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")]),
            Transition("Copy", keep, inline=True, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "Out")]),
            Transition("Sweep", keep, inline=True, inputs=[Arcs.inhibit("empty", "P"), Arcs.take("x", "R")],
                       outputs=[Arcs.output("y", "Out")]),
        ])
        seen: list = []
        NetOperations.observe(net, lambda event, _path, at: seen.append((
            type(event).__name__, event.transition, set(at.in_flight),
            [list(at.place(name).tokens) for name in ("P", "Q", "R", "Out")],
        )))
        await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=RoundMarks(
            lambda: seen.append("round"))))
        assert seen == [
            "round",
            ("Launched", "Take", {"Take"}, [[], [2], [3], []]),
            ("Launched", "Copy", {"Take", "Copy"}, [[], [], [3], []]),
            ("Launched", "Sweep", {"Take", "Copy", "Sweep"}, [[], [], [], []]),
            ("Landed", "Take", {"Copy", "Sweep"}, [[], [], [], [1]]),
            ("Landed", "Copy", {"Sweep"}, [[], [], [], [1, 2]]),
            ("Landed", "Sweep", set(), [[], [], [], [1, 2, 3]]),
            "round",
        ]

    @pytest.mark.asyncio
    async def test_a_run_of_one_firing_at_a_time_tells_each_in_flight_and_landed(self):
        ran: list = []

        def work(x: int) -> int:
            ran.append(x)
            return x

        net = lane(work, tokens=(1, 2))
        seen: list = []
        NetOperations.observe(net, lambda event, _path, at: seen.append(
            (type(event).__name__, event.firing, set(at.in_flight), list(ran), list(at.place("Out").tokens))))
        await Runner.run(RunContext(net=net))
        assert seen == [
            ("Launched", 1, {"Work"}, [], []), ("Landed", 1, set(), [1], [1]),
            ("Launched", 2, {"Work"}, [1], [1]), ("Landed", 2, set(), [1, 2], [1, 2]),
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("where", ["token", "subnet place"])
    async def test_an_inner_firing_is_told_inside_with_the_way_down_and_not_without(self, where):
        inner = lane()
        holding = SubnetPlace("Level", inner) if where == "subnet place" else Place(
            "Shelf", _Box, [_Box(inner=inner)], nested=True)
        outer = NetOperations.build([holding])
        way = (PathStep("Level"),) if where == "subnet place" else (PathStep("Shelf", 1, "counter"),)
        inside, own, alone = watching(outer), watching(outer, inside=False), watching(inner)
        await Runner.run(RunContext(net=outer, mode=ExecutionMode.CONCURRENT))
        assert [(type(event).__name__, path, at is inner) for event, path, at, _thread in inside] == [
            ("Launched", way, True), ("Landed", way, True),
        ]
        assert own == []
        assert [(type(event).__name__, path, at is inner) for event, path, at, _thread in alone] == [
            ("Launched", (), True), ("Landed", (), True),
        ]
        assert [event for event, *_rest in inside] == [event for event, *_rest in alone]

    @pytest.mark.asyncio
    async def test_a_net_that_arrives_after_the_observer_is_attached_is_observed_inside(self):
        outer = NetOperations.build([Place("Shelf", _Box, nested=True)], exposed=True)
        seen = watching(outer)
        ctx = RunContext(net=outer, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("Shelf", [_Box(inner=lane())]))
        await Runner.run(ctx)
        way = (PathStep("Shelf", 1, "counter"),)
        assert [(type(event).__name__, path) for event, path, *_rest in seen] == [
            ("Added", ()), ("Launched", way), ("Landed", way),
        ]

    @pytest.mark.asyncio
    async def test_a_failure_is_told_with_its_tokens_back(self):
        def fail(x: int) -> int:
            raise ValueError("no")

        net = lane(fail)
        seen: list = []
        NetOperations.observe(net, lambda event, _path, at: seen.append((type(event), list(at.place("In").tokens))))
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        await turns()
        assert seen == [(Launched, []), (Failed, [1])]
