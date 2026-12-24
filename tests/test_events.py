"""Event records on ``Net`` (DESIGN_RUNNER.md, "Token ids and events").

With ``record_events`` on, the engine and the runtime append passive event
records that ``drain_events()`` returns and clears. A firing is reported at both
its moments: ``Launched`` when it takes its tokens, then ``Landed`` when its
outputs are placed, or ``Failed``, all three carrying the firing's id. Both
execution modes report every firing exactly once at each moment.
"""

from unittest.mock import ANY
import asyncio
import dataclasses

import pytest

from petritype import Counts, FiringCounts, Placement, Placements, Results
from petritype.core.events import (
    Added, ArcToken, Failed, Landed, Launched, LaunchedToken, ParamChanged, Removed, Switched,
)
from petritype.core.net_components import (
    Arcs,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runtime import (
    ExecutionMode, Extend, RunContext, Runner, SetParam, SetTokens, SwitchOff, SwitchOn,
)
from firing_helpers import fire_and_land, refusals_told


def increment(x: int) -> int:
    return x + 1


def scale(x: int, factor: int = 1, offset: int = 0) -> int:
    return x * factor + offset


def _chain(tokens=(1, 2, 3), record_events=True, **net_options):
    """``In`` -(Inc)-> ``Out``, both ports, which the program's commands write."""
    return NetOperations.build([
        Place("In", int, list(tokens), port=True),
        Transition("Inc", increment, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int, port=True),
    ], record_events=record_events, **net_options)


def _fire(net, n=1):
    return asyncio.run(fire_and_land(net, times=n))


def _without_durations(events):
    """``events`` with every ``Landed``'s ``duration_ms``, the one value that is not
    the same from run to run, set to 0, so that a list of them compares whole."""
    return [dataclasses.replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


def _drain_commands(net, *commands):
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    for command in commands:
        ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)
    return ctx


class TestRecording:

    def test_nothing_is_recorded_when_off(self):
        net = _chain(record_events=False, params={"step": 1})
        _fire(net, n=None)
        _drain_commands(net, Extend("In", [4]), SetTokens("Out", []), SwitchOff("Inc"),
                        SetParam("step", 2))
        assert net.params["step"] == 2, "the commands were applied"
        assert net.drain_events() == []
        assert net._events == []

    def test_ids_are_kept_even_when_off(self):
        net = _chain(record_events=False)
        _fire(net, n=None)
        assert net.place_named("Out").token_ids == (4, 5, 6)

    def test_drain_returns_in_order_and_empties(self):
        net = _chain()
        _fire(net, n=None)
        events = net.drain_events()
        assert _without_durations(events) == [
            Launched(1, "Inc", ANY, (LaunchedToken("x", "In", 1, "take"),)),
            Landed(1, "Inc", (ArcToken("out", "Out", 4),), 0.0),
            Launched(2, "Inc", ANY, (LaunchedToken("x", "In", 2, "take"),)),
            Landed(2, "Inc", (ArcToken("out", "Out", 5),), 0.0),
            Launched(3, "Inc", ANY, (LaunchedToken("x", "In", 3, "take"),)),
            Landed(3, "Inc", (ArcToken("out", "Out", 6),), 0.0),
        ]
        assert net.drain_events() == []

    # Dumping a net warns about its callables (transition functions, selectors); not what
    # this checks.
    @pytest.mark.filterwarnings("ignore::UserWarning")
    def test_events_are_not_dumped_with_the_model(self):
        net = _chain()
        _fire(net)
        dumped = net.model_dump()
        assert "_events" not in dumped
        assert dumped["record_events"] is True
        assert dumped["next_token_id"] == 5

    def test_duration_is_a_non_negative_float(self):
        net = _chain()
        _fire(net)
        (launched, landed) = net.drain_events()
        assert isinstance(launched, Launched) and isinstance(landed, Landed)
        assert isinstance(landed.duration_ms, float)
        assert landed.duration_ms >= 0.0


def _exploding_net():
    def explode(x: int) -> int:
        raise ValueError("boom")

    return NetOperations.build([
        Place("In", int, [1, 2]),
        Transition("Explode", explode, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ], record_events=True)


class TestFailed:

    def test_failed_names_what_it_took_and_put_back(self):
        net = _exploding_net()
        with pytest.raises(TransitionFailedError):
            _fire(net)
        assert net.drain_events() == [
            Launched(firing=1, transition="Explode", launched_at=ANY, tokens=(LaunchedToken("x", "In", 1, "take"),)),
            Failed(firing=1, transition="Explode", kind="transition_function", error="ValueError: boom",
                   put_back=(ArcToken("x", "In", 1),)),
        ]
        assert net.place_named("In").token_ids == (1, 2)

    def test_routing_failure_is_a_failed_firing(self):
        def wrong(x: int) -> int:
            return "not an int"  # type: ignore[return-value]

        net = NetOperations.build([
            Place("In", int, [1]),
            Transition(
                "Wrong", wrong,
                placement_function=Placements.function(lambda r: Placement([("out", r)]), name="to_out"),
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Place("Out", int),
        ], record_events=True)
        with pytest.raises(TransitionFailedError):
            _fire(net)
        (launched, failed) = net.drain_events()
        assert launched == Launched(1, "Wrong", ANY, (LaunchedToken("x", "In", 1, "take"),))
        assert isinstance(failed, Failed)
        assert (failed.firing, failed.transition, failed.kind) == (1, "Wrong", "result")
        assert failed.put_back == (ArcToken("x", "In", 1),)

    def test_deposit_failure_reports_failed_and_deposits_nothing(self):
        """Outputs given by arc name are type-checked only as the firing lands, and the
        firing is reported. Landing is all or nothing: the first
        arc's token, which fits, is not placed either, the taken token is back, and the
        failure is a ``TransitionFailedError``, the deposit's error its cause."""
        def pair(x: int) -> Results:
            return Results(first=x, second="not an int")

        net = NetOperations.build([
            Place("In", int, [1]),
            Transition(
                "Pair", pair,
                inputs=[Arcs.take("x", "In")],
                outputs=[
                    Arcs.output("first", "First"),
                    Arcs.output("second", "Second"),
                ],
            ),
            Place("First", int),
            Place("Second", int),
        ], record_events=True)
        with pytest.raises(TransitionFailedError) as raised:
            _fire(net)
        assert isinstance(raised.value.__cause__, TypeError) and raised.value.consumed == {"x": 1}
        (launched, failed) = net.drain_events()
        assert launched == Launched(1, "Pair", ANY, (LaunchedToken("x", "In", 1, "take"),))
        assert isinstance(failed, Failed) and failed.transition == "Pair"
        assert failed.firing == 1 and failed.kind == "result"
        assert failed.error.startswith("TypeError: Expected token to be of type"), "the event names the error met"
        assert failed.put_back == (ArcToken("x", "In", 1),)
        assert net.place_named("First").tokens == [] and net.place_named("Second").tokens == []
        assert net.place_named("In").tokens == [1] and net.place_named("In").token_ids == (1,)


class TestCommandEvents:

    def test_switched_only_on_change(self):
        net = _chain()
        ctx = _drain_commands(net, SwitchOn("Inc"), SwitchOff("Inc"), SwitchOff("Inc"),
                              SwitchOn("Inc"), SwitchOn("Inc"))
        assert net.drain_events() == [Switched("Inc", False), Switched("Inc", True)]
        assert net.switched_off == set() and not hasattr(ctx, "switched_off"), "the net's switches are its one set"

    def test_param_changed_names_the_net_parameter_and_a_constant_stays_as_built(self):
        """A transition's constants are fixed when the net is built: no command sets
        one, and a transition function reads the built value beside a
        net parameter the program set."""
        net = NetOperations.build([
            Place("In", int, [2], port=True),
            Transition("Scale", scale, kwargs={"factor": 3}, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("out", "Out")]),
            Place("Out", int),
        ], params={"offset": 0}, record_events=True)
        _drain_commands(net, SetParam("offset", 10))
        assert net.drain_events() == [ParamChanged("offset")]
        _fire(net)
        assert net.place_named("Out").tokens == [16], "2 times the built constant 3, plus the offset 10"
        assert net.transitions[0].kwargs == {"factor": 3}

    def test_rejected_commands_record_their_refusals_alone(self):
        net = _chain()
        _drain_commands(net, SwitchOff("Nope"), SetParam("Nope", 1), Extend("Nope", [1]))
        assert [str(refusal) for refusal in refusals_told(net)] == [
            "invalid command: unknown transition 'Nope'", "invalid command: the net declares no parameter 'Nope'",
            "invalid command: unknown place 'Nope'",
        ]

    def test_extend_and_set_tokens(self):
        net = _chain(tokens=(1,))
        _drain_commands(net, Extend("Out", [5]), SetTokens("Out", [6]))
        assert net.drain_events() == [Added("Out", 2), Removed("Out", 2), Added("Out", 3)]


def _two_lane_net():
    return NetOperations.build([
        Place("A", int, [1, 2]),
        Transition("Left", increment, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("a_out", "A Out")]),
        Place("A Out", int),
        Place("B", int, [3]),
        Transition("Right", increment, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("b_out", "B Out")]),
        Place("B Out", int),
    ], record_events=True)


def _check_firing_events_match_the_marking(net, events):
    """One ``Launched`` and, after it, one ``Landed`` per firing, paired by the
    firing's id, numbered from 1; what they took and placed is the marking's."""
    launched = [event for event in events if isinstance(event, Launched)]
    landed = [event for event in events if isinstance(event, Landed)]
    assert len(launched) == len(landed)
    assert FiringCounts.of_net(net) == Counts(reserved=len(launched), launched=len(launched), landed=len(landed))
    assert not any(isinstance(event, Failed) for event in events)
    assert [event.firing for event in launched] == list(range(1, len(launched) + 1)), "ids in the order launched"
    assert sorted(event.firing for event in landed) == [event.firing for event in launched]
    launched_at = {event.firing: index for index, event in enumerate(events) if isinstance(event, Launched)}
    landed_at = {event.firing: index for index, event in enumerate(events) if isinstance(event, Landed)}
    by_firing = {event.firing: event for event in launched}
    for event in landed:
        assert by_firing[event.firing].transition == event.transition
        assert launched_at[event.firing] < landed_at[event.firing], "a firing lands after it launched"
    assert all(token.does == "take" and token.arc == "x" for event in launched for token in event.tokens)
    consumed = [(token.place, token.id) for event in launched for token in event.tokens]
    produced = [(token.place, token.id) for event in landed for token in event.produced]
    assert sorted(consumed) == [("A", 1), ("A", 2), ("B", 3)]
    assert sorted(produced) == sorted(
        (place.name, token_id) for place in net.places for token_id in place.token_ids
    )
    for event in landed:
        assert isinstance(event.duration_ms, float) and event.duration_ms >= 0.0
    return landed


class TestConcurrent:

    def test_one_launched_and_one_landed_per_firing(self):
        net = _two_lane_net()
        asyncio.run(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        landed = _check_firing_events_match_the_marking(net, net.drain_events())
        assert sorted(event.transition for event in landed) == ["Left", "Left", "Right"]

    @pytest.mark.parametrize("pace", [None, 0.001], ids=["flat out", "paced"])
    def test_a_run_that_never_ends_reports_every_firing(self, pace):
        net = _two_lane_net()

        async def drive():
            ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
            task = asyncio.create_task(Runner.run_indefinitely(ctx, pace=pace))
            while FiringCounts.of_net(net).landed < 3:
                await asyncio.sleep(0.001)
            ctx.stop.set()
            await task

        asyncio.run(drive())
        _check_firing_events_match_the_marking(net, net.drain_events())

    def test_duration_measures_the_transition_function(self):
        async def slow(x: int) -> int:
            await asyncio.sleep(0.02)
            return x

        net = NetOperations.build([
            Place("In", int, [1]),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
            Place("Out", int),
        ], record_events=True)
        asyncio.run(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        (launched, landed) = net.drain_events()
        assert isinstance(launched, Launched) and isinstance(landed, Landed) and landed.firing == launched.firing
        assert landed.duration_ms >= 15.0

    def test_failed_in_concurrent_mode(self):
        net = _exploding_net()
        with pytest.raises(TransitionFailedError):
            asyncio.run(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert net.drain_events() == [
            Launched(1, "Explode", ANY, (LaunchedToken("x", "In", 1, "take"),)),
            Failed(1, "Explode", "transition_function", "ValueError: boom", (ArcToken("x", "In", 1),)),
        ]
        assert net.place_named("In").token_ids == (1, 2)

    def test_sequential_runner_matches(self):
        net = _two_lane_net()
        asyncio.run(Runner.run_to_completion(RunContext(net=net)))
        _check_firing_events_match_the_marking(net, net.drain_events())
