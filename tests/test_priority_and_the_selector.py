"""A priority that holds lower transitions back, firable, and the net's one selector:
declared and checked at build, worked out from the oldest binding
(``Firable``), kept in every way of running, a step of the concurrent driver being the
literature's maximal step, refused to a firing by name, told on the wire and drawn;
and a net held still while a firable transition waits for a token whose net has a
firing in flight."""

import asyncio
import logging
import math
import threading

import pytest

from petritype import (
    Arcs,
    Clock,
    ControlSpec,
    ExecutionMode,
    Extend,
    Filters,
    Fire,
    Firable,
    FiringCounts,
    Guards,
    Launched,
    Net,
    NetHeldError,
    NetOperations,
    OutrankedError,
    Place,
    Priorities,
    RunContext,
    Runner,
    Selectors,
    SubnetPlace,
    SwitchOff,
    Transition,
    TransitionStatuses,
    FunctionStillRunningError,
    petri_net,
)
from petritype.core.net_components import NestedNets
from petritype.plotting.rustworkx_to_graphviz import NodeLabel
from firing_helpers import fire_and_land, fire_one, land_in_flight, set_from_a_thread, until
from tests.test_a_net_refuses_to_launch_while_an_abandoned_function_runs import LIMIT, Gate, abandon
from tests.test_runner_owner import Harness, result

construct = NetOperations.build


async def turns_until(done, turns: int = 2000) -> None:
    """Turns of the event loop until ``done()``; a bound against a hang only."""
    for _ in range(turns):
        if done():
            return
        await asyncio.sleep(0)
    raise AssertionError("not within the turns allowed")


def keep(x: int) -> int:
    return x


def lanes(*, high=1, low=0, middle=None, tokens=(1,), **settings) -> Net:
    """``High`` and ``Low``, and ``Middle`` when given a priority, each taking from a
    place of its own (``H``, ``L``, ``M``) into ``Out``."""
    nodes = [Place("H", int, list(tokens)), Place("L", int, list(tokens)), Place("Out", int)]
    nodes.append(Transition("High", keep, priority=high, inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]))
    if middle is not None:
        nodes += [
            Place("M", int, list(tokens)),
            Transition("Middle", keep, priority=middle, inputs=[Arcs.take("x", "M")],
                       outputs=[Arcs.output("y", "Out")]),
        ]
    nodes.append(Transition("Low", keep, priority=low, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]))
    return construct(nodes, exposed=True, **settings)


def firable(net: Net) -> dict[str, bool]:
    return {name: status.firable for name, status in TransitionStatuses.of_net(net).items()}


def launched(net: Net, name: str) -> int:
    return FiringCounts.of_transition(net, name).launched


async def run_out(net: Net, mode=ExecutionMode.SEQUENTIAL) -> list[str]:
    """The transitions that launch as ``net`` runs until nothing can, in order."""
    net.record_events = True
    await Runner.run(RunContext(net=net, mode=mode))
    return [event.transition for event in net.drain_events() if isinstance(event, Launched)]


# --- declared ------------------------------------------------------------------------------------


class TestDeclared:

    def test_a_priority_is_a_finite_number_kept_as_a_float_zero_by_default(self):
        assert Transition("T", keep).priority == 0.0 and type(Transition("T", keep).priority) is float
        assert Transition("T", keep, priority=5).priority == 5.0 and type(Transition("T", keep, priority=5).priority) is float
        assert Transition("T", keep, priority=-2.5).priority == -2.5

    @pytest.mark.parametrize("value", [True, False, "1", math.inf, -math.inf, math.nan, None, [1]])
    def test_what_is_no_finite_number_is_refused_at_build(self, value):
        with pytest.raises(ValueError, match="it is a finite number"):
            Transition("T", keep, priority=value)

    def test_a_bare_function_is_refused_saying_what_to_write(self):
        with pytest.raises(TypeError, match=r"not a bare function: Priorities.function\(f\)"):
            Transition("T", keep, priority=lambda net: 1.0)
        with pytest.raises(TypeError, match=r"not a bare function: Selectors.function\(f\)"):
            construct([Place("P", int)], transition_selector=lambda net, enabled: enabled[0])

    def test_a_priority_function_is_named_as_a_guard_is(self):
        def urgency(x: int) -> float:
            return x

        assert Priorities.function(urgency).function == "urgency"
        assert Priorities.function(urgency).asks == ("x",)
        assert Priorities.function(lambda x: x, name="by_size").function == "by_size"
        with pytest.raises(ValueError, match="needs a name"):
            Priorities.function(lambda x: x)
        with pytest.raises(TypeError, match="asks for nothing, so it gives one answer always"):
            Priorities.function(lambda: 1.0, name="fixed")

    def test_a_priority_function_asks_for_input_arcs_that_hand_tokens_and_parameters(self):
        def build(priority) -> Net:
            return construct([
                Place("P", int, [1]), Place("Q", int), Place("Out", int),
                Transition("T", keep, priority=Priorities.function(priority, name="p"),
                           inputs=[Arcs.take("x", "P"), Arcs.inhibit("full", "Q")], outputs=[Arcs.output("y", "Out")]),
            ], params={"limit": 3})

        build(lambda x, limit: x - limit)
        with pytest.raises(ValueError, match="asks for 'size', which is neither an input arc"):
            build(lambda size: size)
        with pytest.raises(ValueError, match="asks for 'full', an inhibitor arc, which hands nothing"):
            build(lambda full: 1.0)

    def test_a_selector_is_handed_the_names_first_then_the_parameters_it_names(self):
        assert Selectors.function(lambda names, budget: names[0], name="first").asks == ("budget",)
        with pytest.raises(TypeError, match="takes, as its first argument, the names"):
            Selectors.function(lambda: "T", name="none")
        with pytest.raises(ValueError, match="asks for 'budget', which is no parameter of the net"):
            construct([Place("P", int)], transition_selector=Selectors.function(lambda names, budget: names[0], name="s"))

    def test_one_name_names_one_function_among_filters_guards_priorities_and_selector(self):
        def build(filter_name: str, priority_name: str, selector_name: str) -> Net:
            return construct([
                Place("P", int, [1]), Place("Out", int),
                Transition("T", keep, priority=Priorities.function(lambda x: 1.0, name=priority_name),
                           inputs=[Arcs.take("x", "P", filter=Filters.function(lambda x: True, name=filter_name))],
                           outputs=[Arcs.output("y", "Out")]),
            ], transition_selector=Selectors.function(lambda names: names[0], name=selector_name))

        build("a", "b", "c")
        for names in (("a", "a", "c"), ("a", "b", "b"), ("a", "b", "a")):
            with pytest.raises(ValueError, match="a name names one function in a net, among its filters, guards"):
                build(*names)

    def test_a_selector_is_given_when_the_net_is_built_and_not_for_one_call(self):
        net = lanes()
        with pytest.raises(TypeError, match="transition_selector"):
            asyncio.run(NetOperations.fire(net, transition_selector=None))  # type: ignore[call-arg]
        with pytest.raises(TypeError, match="transition_selector"):
            asyncio.run(NetOperations.step(net, transition_selector=None))  # type: ignore[call-arg]


# --- firable ------------------------------------------------------------------------------------


class TestFirable:

    def test_a_higher_priority_holds_lower_ones_back_one_firing_at_a_time(self):
        net = lanes(high=1, middle=0.5, low=0, tokens=(1, 2))
        assert firable(net) == {"High": True, "Middle": False, "Low": False}
        assert [status.priority for status in TransitionStatuses.of_net(net).values()] == [1.0, 0.5, 0.0]
        order = asyncio.run(run_out(net))
        assert order == ["High", "High", "Middle", "Middle", "Low", "Low"]

    def test_a_transition_with_no_binding_has_no_priority_and_holds_nothing_back(self):
        net = lanes(high=1, tokens=())
        NestedNets.put(net, "L", [1])
        statuses = TransitionStatuses.of_net(net)
        assert statuses["High"].priority is None and not statuses["High"].firable
        assert statuses["Low"].firable
        net = lanes(high=1)
        NetOperations.switch_off(net, "High")
        assert firable(net) == {"High": False, "Low": True}, "switched off, it has no binding"

    def test_a_priority_function_is_asked_of_the_oldest_binding_and_handed_its_tokens_and_parameters(self):
        handed = []

        def urgency(x: int, bonus: int) -> float:
            handed.append((x, bonus))
            return x + bonus

        net = construct([
            Place("H", int, [3, 9]), Place("L", int, [1]), Place("Out", int),
            Transition("Scored", keep, priority=Priorities.function(urgency),
                       inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, priority=4, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
        ], params={"bonus": 2})
        assert TransitionStatuses.of_net(net)["Scored"].priority == 5.0 and handed == [(3, 2)], "the oldest token, not the 9"
        assert asyncio.run(run_out(net)) == ["Scored", "Scored", "Low"]

    @pytest.mark.parametrize("answer", [True, "high", math.inf, math.nan, None])
    def test_a_priority_function_that_answers_no_finite_number_is_an_error_before_launch(self, answer):
        net = lanes(high=Priorities.function(lambda x: answer, name="odd"))
        with pytest.raises(ValueError, match="'odd', answered .*; a priority is a finite number"):
            asyncio.run(fire_and_land(net))
        assert net.place("H").tokens == [1] and launched(net, "High") == launched(net, "Low") == 0

    def test_a_priority_function_that_raises_is_an_error_before_launch_and_left_out_of_a_reading(self):
        def broken(x: int) -> float:
            raise KeyError("no score")

        net = lanes(high=Priorities.function(broken), low=-1)
        with pytest.raises(KeyError, match="no score"):
            asyncio.run(fire_and_land(net))
        assert launched(net, "Low") == 0
        statuses = TransitionStatuses.of_net(net)
        assert statuses["High"].enabling.enabled and statuses["High"].priority is None
        assert not statuses["High"].firable and statuses["Low"].firable, "it holds nothing back in that reading"

    def test_firable_is_worked_out_as_usual_while_the_net_refuses_every_launch(self):
        gate = Gate()
        net = construct([
            Place("In", int, [1]), Place("Spare", int), Place("Other", int), Place("Out", int),
            Transition("Work", gate.function, real_time_limit=LIMIT, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("High", keep, priority=1, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, inputs=[Arcs.take("x", "Other")], outputs=[Arcs.output("y", "Out")]),
        ], exposed=True, clock=Clock.real(gate.source))
        try:
            asyncio.run(abandon(net, gate))
            NestedNets.put(net, "Spare", [2])
            NestedNets.put(net, "Other", [3])
            assert firable(net) == {"Work": False, "High": True, "Low": False}
            with pytest.raises(FunctionStillRunningError):
                asyncio.run(fire_and_land(net))
        finally:
            gate.open.set()
            gate.returned.wait(5)


class TestHeldBackWhileInFlight:

    @pytest.mark.asyncio
    async def test_a_firing_keeps_its_launch_priority_and_holds_lower_ones_back_until_it_lands(self):
        """``High``'s priority is its token; its one firing in flight, launched at 5,
        fills its auto-concurrency, so it has no binding, and still holds ``Low``, of
        priority 1, back until it lands."""
        gate, started = asyncio.Event(), asyncio.Event()

        async def slow(x: int) -> int:
            started.set()
            await gate.wait()
            return x

        net = construct([
            Place("H", int, [5, 0]), Place("L", int, [1]), Place("Out", int),
            Transition("High", slow, priority=Priorities.function(lambda x: x, name="size"),
                       inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, priority=1, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
        ])
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.sleep(0.02)
        statuses = TransitionStatuses.of_net(net)
        assert statuses["High"].priority is None and Firable.in_flight(net) == [("High", 5.0)]
        assert statuses["Low"].enabling.enabled and not statuses["Low"].firable
        assert launched(net, "Low") == 0
        gate.set()
        await asyncio.wait_for(run, 5)
        assert net.place("Out").tokens == [5, 1, 0], "then Low, of 1, before High's 0"

    @pytest.mark.asyncio
    async def test_a_waiting_transition_is_firable_holds_lower_ones_back_and_nothing_launches(self):
        """``Look`` reads the box and ``Quick`` runs beside it. Then an order arrives for
        ``Take``, of priority 1, whose box is being read, and a token for ``Other``:
        ``Take`` waits for a free token, firable, its priority asked of the box in use,
        and ``Quick``'s landing launches nothing. Once ``Look`` lands, ``Take``
        launches, and ``Other`` only after it."""
        look_gate, quick_gate, take_gate = asyncio.Event(), asyncio.Event(), asyncio.Event()
        looking = asyncio.Event()
        handed = []

        async def look(box: str) -> str:
            looking.set()
            await look_gate.wait()
            return box

        async def quick(q: int) -> int:
            await quick_gate.wait()
            return q

        async def take(order: str, box: str) -> str:
            await take_gate.wait()
            return box

        def urgent(box: str) -> float:
            handed.append(box)
            return 1.0

        net = construct([
            Place("Box", str, ["box"]), Place("Q", int, [1]), Place("Orders", str), Place("Spare", int),
            Place("Seen", str), Place("Done", int), Place("Taken", str),
            Transition("Look", look, inputs=[Arcs.read("box", "Box")], outputs=[Arcs.output("seen", "Seen")]),
            Transition("Quick", quick, inputs=[Arcs.take("q", "Q")], outputs=[Arcs.output("done", "Done")]),
            Transition("Take", take, priority=Priorities.function(urgent),
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("box", "Box")],
                       outputs=[Arcs.output("taken", "Taken")]),
            Transition("Other", keep, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Done")]),
        ], exposed=True)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.wait_for(looking.wait(), 5)
        NestedNets.put(net, "Orders", ["now"])
        NestedNets.put(net, "Spare", [7])
        statuses = TransitionStatuses.of_net(net)
        assert statuses["Take"].enabling.waiting_for_free_token and statuses["Take"].firable
        assert handed[-1] == "box", "asked of the box in use"
        assert statuses["Other"].enabling.enabled and not statuses["Other"].firable
        quick_gate.set()
        await until(lambda: FiringCounts.of_transition(net, "Quick").landed == 1)
        await asyncio.sleep(0.05)
        assert launched(net, "Take") == launched(net, "Other") == 0, "the top level only waits: nothing launches"
        look_gate.set()
        await until(lambda: launched(net, "Take") == 1)
        await asyncio.sleep(0.05)
        assert launched(net, "Take") == 1 and launched(net, "Other") == 0, "held back while Take is in flight"
        take_gate.set()
        await asyncio.wait_for(run, 5)
        assert launched(net, "Other") == 1


# --- the selector -------------------------------------------------------------------------------


class TestTheSelector:

    def test_it_is_handed_the_names_of_the_firable_that_can_launch_and_the_parameters_it_asks_for(self):
        offered = []

        def last(names: list[str], pick_last: bool) -> str:
            offered.append(list(names))
            return names[-1] if pick_last else names[0]

        net = lanes(high=1, middle=1, low=0, tokens=(1,), transition_selector=Selectors.function(last),
                    params={"pick_last": True})
        order = asyncio.run(run_out(net))
        assert offered[0] == ["High", "Middle"], "Low is not firable, and no net, priority or token is handed"
        assert order == ["Middle", "High", "Low"]

    @pytest.mark.parametrize("answer", [None, "Low", "Nobody", 0])
    def test_declining_or_answering_what_was_not_offered_is_an_error_before_launch(self, answer):
        net = lanes(transition_selector=Selectors.function(lambda names: answer, name="odd"))
        with pytest.raises(ValueError, match="the selector 'odd' (declined|answered)"):
            asyncio.run(fire_and_land(net))
        assert launched(net, "High") == launched(net, "Low") == 0 and net.place("H").tokens == [1]

    def test_a_selector_that_raises_is_an_error_before_launch_in_the_concurrent_driver_too(self):
        def broken(names: list[str]) -> str:
            raise LookupError("no choice")

        net = lanes(transition_selector=Selectors.function(broken))
        with pytest.raises(LookupError, match="no choice"):
            asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert launched(net, "High") == 0

    @pytest.mark.parametrize("tie_break, first", [("first_declared", "A"), ("last_declared", "B")])
    def test_the_tie_break_chooses_among_the_same_transitions(self, tie_break, first):
        net = construct([
            Place("P", int, [1, 2]), Place("Out", int),
            Transition("A", keep, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")]),
            Transition("B", keep, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")]),
            Transition("Top", keep, priority=1, inputs=[Arcs.take("x", "P", filter=Filters.function(
                lambda x: x > 5, name="big"))], outputs=[Arcs.output("y", "Out")]),
            Transition("Under", keep, priority=-1, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")]),
        ], tie_break=tie_break)
        assert asyncio.run(fire_one(net)) == first


# --- a step -----------------------------------------------------------------------------------


class TestAStep:
    """The concurrent driver's sweep is the literature's maximal step."""

    def test_a_launch_never_lets_another_transition_into_the_same_step(self):
        """``First`` takes the one token of ``P``, and ``After`` waits while ``P`` holds
        one: ``First``'s launch enables it, but the step goes on with ``Second`` alone,
        and ``After`` launches in the next step, at once, before anything lands."""
        handed: list[list[str]] = []

        def first(names: list[str]) -> str:
            handed.append(list(names))
            return names[0]

        net = construct([
            Place("P", int, [1]), Place("Q", int, [2]), Place("R", int, [3]), Place("Out", int),
            Transition("First", keep, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")]),
            Transition("Second", keep, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "Out")]),
            Transition("After", keep, inputs=[Arcs.take("x", "R"), Arcs.inhibit("busy", "P")],
                       outputs=[Arcs.output("y", "Out")]),
        ], transition_selector=Selectors.function(first))
        asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=3)))
        assert handed == [["First", "Second"], ["Second"], ["After"]]
        assert sorted(net.place("Out").tokens) == [1, 2, 3]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [Runner.run, Runner.run_indefinitely], ids=["run", "run_indefinitely"])
    async def test_the_next_step_starts_at_once_not_after_a_landing(self, run):
        """``Take``'s function waits for ``Watch``'s, which its own launch enables: in
        one run and in a run that never stops alike."""
        release = asyncio.Event()
        let_go = set_from_a_thread(release)

        async def take(call: str, unit: str) -> str:
            await asyncio.wait_for(release.wait(), 5)
            return unit

        def watch(watcher: str) -> str:
            let_go()
            return watcher

        net = construct([
            Place("Calls", str, ["call"]), Place("Units", str, ["unit"]), Place("Watchers", str, ["watcher"]),
            Place("Out", str),
            Transition("Take", take, inputs=[Arcs.take("call", "Calls"), Arcs.take("unit", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Watch", watch, inputs=[Arcs.take("watcher", "Watchers"), Arcs.inhibit("units", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
        running = asyncio.ensure_future(run(ctx))
        await asyncio.wait_for(release.wait(), 5)
        await until(lambda: len(net.place("Out").tokens) == 2)
        ctx.stop.set()
        await asyncio.wait_for(running, 5)
        assert sorted(net.place("Out").tokens) == ["unit", "watcher"]

    @pytest.mark.asyncio
    async def test_a_priority_function_is_asked_again_and_launches_only_at_the_steps_level(self):
        """``Sized`` may have two firings in flight, its priority its token: the step
        launches it at 5, and its next binding, of 0, waits; then ``Low``, of 1,
        before it."""
        gate, started = asyncio.Event(), asyncio.Event()

        async def sized(x: int) -> int:
            started.set()
            await gate.wait()
            return x

        net = construct([
            Place("H", int, [5, 0]), Place("L", int, [1]), Place("Out", int),
            Transition("Sized", sized, priority=Priorities.function(lambda x: x, name="size"), auto_concurrency=2,
                       inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, priority=1, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
        ])
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.sleep(0.02)
        assert launched(net, "Sized") == 1 and launched(net, "Low") == 0
        gate.set()
        await asyncio.wait_for(run, 5)
        assert net.place("Out").tokens == [5, 1, 0]


# --- firing by name -----------------------------------------------------------------------------


class TestFiringByName:

    def test_a_fire_launches_the_named_transition_and_asks_no_selector(self):
        def never(names: list[str]) -> str:
            raise AssertionError("a Fire asks no selector")

        net = lanes(high=0, transition_selector=Selectors.function(never))
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Fire("Low"))
        Runner.drain_inbox(ctx)
        asyncio.run(land_in_flight(net))
        assert net.place("Out").tokens == [1] and launched(net, "Low") == 1 and launched(net, "High") == 0

    def test_a_fire_of_an_outranked_transition_is_refused(self, caplog):
        net = lanes(high=1)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Fire("Low"))
        with pytest.raises(OutrankedError) as refused:
            Runner.drain_inbox(ctx)
        assert str(refused.value) == (
            "firing 'Low' by name is refused: transition 'Low' is outranked, since transition 'High', of priority 1, "
            "is firable; a priority holds the transitions of lower priority in its net back"
        )
        assert (refused.value.transition, refused.value.act) == ("Low", "firing 'Low' by name")
        loose = RunContext(net=net, inbox=asyncio.Queue())
        loose.inbox.put_nowait(Fire("Low"))
        with caplog.at_level(logging.WARNING):
            Runner.drain_inbox(loose)
        assert "is outranked" in caplog.text and launched(net, "Low") == 0

    @pytest.mark.asyncio
    async def test_a_fire_beside_a_higher_firing_in_flight_is_refused(self):
        gate, started = asyncio.Event(), asyncio.Event()

        async def slow(x: int) -> int:
            started.set()
            await gate.wait()
            return x

        net = construct([
            Place("H", int, [1]), Place("L", int, [2]), Place("Out", int),
            Transition("High", slow, priority=3, inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
        ])
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue(), strict=True)
        run = asyncio.ensure_future(Runner.run(ctx))
        await asyncio.wait_for(started.wait(), 5)
        ctx.inbox.put_nowait(Fire("Low"))
        with pytest.raises(OutrankedError, match="since a firing of transition 'High', of priority 3, is in flight"):
            Runner.drain_inbox(ctx)
        gate.set()
        await asyncio.wait_for(run, 5)
        assert net.place("Out").tokens == [1, 2]


# --- the protocol runner ------------------------------------------------------------------------


def size(x: int) -> float:
    return float(x)


@petri_net(name="ranks", description="Three transitions of three priorities",
           controls={"low": ControlSpec.fire("Low", "Low")})
def ranks() -> Net:
    """``High`` (priority 2) takes from ``H``, a port, empty at first; ``Sized``, its
    priority its token's size, from ``S``; ``Low`` (priority 0) from ``L``."""
    return construct([
        Place("H", int, port=True), Place("S", int, [1]), Place("L", int, [1]), Place("Out", int),
        Transition("High", keep, priority=2, inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
        Transition("Sized", keep, priority=Priorities.function(size),
                   inputs=[Arcs.take("x", "S")], outputs=[Arcs.output("y", "Out")]),
        Transition("Low", keep, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
    ])


def told(lines) -> list[dict]:
    return [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"]


class TestTheRunner:

    @pytest.mark.asyncio
    async def test_the_topology_carries_each_priority_and_the_state_firable(self):
        harness = Harness(ranks)
        await harness.loaded("ranks")
        state = result(await harness.send("get_state"))
        assert [(t["name"], t["priority"]) for t in state["topology"]["transitions"]] == [
            ("High", 2.0), ("Sized", "size"), ("Low", 0.0),
        ]
        transitions = state["transitions"]
        assert "priority" not in transitions["High"] and transitions["High"]["firable"] is False, "no binding"
        assert (transitions["Sized"]["priority"], transitions["Sized"]["firable"]) == (1.0, True)
        assert (transitions["Low"]["priority"], transitions["Low"]["firable"]) == (0.0, False)

    @pytest.mark.asyncio
    async def test_enabled_is_sent_when_firable_alone_changes_and_a_step_takes_the_top(self):
        harness = Harness(ranks)
        await harness.loaded("ranks")
        lines = await harness.send("inject", {"place": "H", "token": 4})
        high = {"transition": "High", "priority": 2.0}
        assert told(lines) == [{
            "High": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                     "waiting_for_thread": False},
            "Sized": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": False,
                      "waiting_for_thread": False, "outranked_by": high},
            "Low": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": False,
                    "waiting_for_thread": False, "outranked_by": high},
        }], "Low is told too: what outranks it is High now, no longer Sized"
        fired = [
            result(await harness.send("fire", {"wait": True}))["firings"][0]["transition"] for _ in range(3)
        ]
        assert fired == ["High", "Sized", "Low"]

    @pytest.mark.asyncio
    async def test_a_press_of_an_outranked_transition_is_refused_outranked(self):
        """A press is a ``fire`` of its transition, refused in the library's words for
        one, the press named as what was refused."""
        harness = Harness(ranks)
        await harness.loaded("ranks")
        lines = await harness.send("press", {"control": "low"})
        assert lines[-1]["error"]["code"] == "outranked"
        assert lines[-1]["error"]["message"] == (
            "a press of 'low' is refused: transition 'Low' is outranked, since transition 'Sized', of priority 1, is "
            "firable; a priority holds the transitions of lower priority in its net back"
        )
        await harness.send("fire", {"wait": True})
        lines = await harness.send("press", {"control": "low"})
        [answer] = [line for line in lines if "id" in line]  # at launch, before the landing
        assert answer["result"]["status"] == "pressed" and answer["result"]["firings"][0]["transition"] == "Low"


# --- drawn --------------------------------------------------------------------------------------


class TestDrawn:

    def test_a_priority_row_stands_after_the_auto_concurrency_and_before_the_guard(self):
        transition = Transition("Load", keep, priority=5, auto_concurrency=2, guard=Guards.function(
            lambda x: True, name="fits"), inputs=[Arcs.take("x", "P")])
        assert [row for row, _what in NodeLabel.transition_rows(transition)] == [
            "Load", "×2", "priority 5", "[fits]", "(keep)",
        ]
        assert "priority 5: holds back transitions of lower priority in this net" in (
            NodeLabel.transition_tooltip(transition).split("\\n")
        )

    @pytest.mark.parametrize("priority, row", [
        (0, None), (-1, "priority -1"), (2.5, "priority 2.5"),
        (Priorities.function(size), "priority size"), (Priorities.function(lambda x: 0.0, name="zero"), "priority zero"),
    ])
    def test_zero_draws_nothing_and_a_function_draws_its_name(self, priority, row):
        rows = [row for row, _what in NodeLabel.transition_rows(Transition("T", keep, priority=priority))]
        assert rows == ["T", "(keep)"] if row is None else rows == ["T", row, "(keep)"]


# --- holding a net still ------------------------------------------------------------------------


def one_post(call: int, post: Net) -> int:
    return call


def every_post(call: int, post: list[Net]) -> int:
    return call


async def assert_held(net: Net, outer: Net) -> None:
    """``net`` is held still by ``Grab`` of ``outer``: a ``fire`` of it, named or not,
    a ``step`` and a run are refused, ``NetHeldError`` naming the transition and the net.
    Nothing changes."""
    marking = {place.name: list(place.tokens) for place in net.places if isinstance(place, Place)}
    for launch in (
        NetOperations.fire(net), NetOperations.fire(net, "File"), NetOperations.step(net),
        Runner.run(RunContext(net=net)),
    ):
        with pytest.raises(NetHeldError) as held:
            await launch
        assert held.value.transition == "Grab" and held.value.around == f"#{outer.net_id}"
    assert {place.name: list(place.tokens) for place in net.places if isinstance(place, Place)} == marking


class TestHoldingANetStill:
    """While ``Grab``, firable, waits for the post whose clerk the program steps, the
    nets the post carries launch nothing new until ``Grab`` has been offered to the
    selector or stops being firable: so a net that never rests cannot keep its token
    for good."""

    @staticmethod
    def nets(inside: str, gate: asyncio.Event, filing: asyncio.Event) -> tuple[Net, Net, Net]:
        async def file(letter: str) -> str:
            filing.set()
            await gate.wait()
            return letter

        clerk = construct([
            Place("Inbox", str, ["x", "y"], port=True), Place("Ledger", str),
            Transition("File", file, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("ledger", "Ledger")]),
        ], exposed=True)
        holding = SubnetPlace("Desk", clerk) if inside == "subnet place" else Place(
            "Clerks", Net, [clerk], nested=True, stepping="passive",
        )
        post = construct([holding], exposed=True)
        outer = construct([
            Place("Posts", Net, [post], nested=True, stepping="passive"),
            Place("Grabbed", Net, nested=True, stepping="passive"),
            Transition("Grab", lambda post: post, inputs=[Arcs.take("post", "Posts")],
                       outputs=[Arcs.output("grabbed", "Grabbed")]),
        ], exposed=True)
        return outer, post, clerk

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inside", ["subnet place", "token"])
    async def test_the_nets_launch_nothing_new_until_the_transition_is_offered(self, inside):
        gate, filing = asyncio.Event(), asyncio.Event()
        outer, post, clerk = self.nets(inside, gate, filing)
        stepping = asyncio.ensure_future(fire_and_land(clerk, times=1))
        await asyncio.wait_for(filing.wait(), 5)
        # A choice of the net around, an unnamed fire: a run would wait for the clerk's firing.
        assert await NetOperations.fire(outer) is None and TransitionStatuses.of_net(outer)["Grab"].firable
        assert Firable.holder(clerk) == (
            f"transition 'Grab' of net '#{outer.net_id}' is firable and waits"
        )
        gate.set()
        assert await asyncio.wait_for(stepping, 5) == 1
        await assert_held(clerk, outer)
        assert clerk.place("Inbox").tokens == ["y"], "the clerk launched nothing new"
        await asyncio.wait_for(Runner.run(RunContext(net=outer)), 5)
        assert outer.place("Grabbed").tokens == [post] and Firable.holder(clerk) is None
        fired = await asyncio.wait_for(fire_and_land(clerk, times=None), 5)
        assert fired == 1 and clerk.place("Ledger").tokens == ["x", "y"]

    @staticmethod
    def reader(kind: str, gate: asyncio.Event, filing: asyncio.Event, posts: int = 1) -> tuple[Net, list[Net]]:
        """``Grab``, once, with one arc of ``kind`` on ``Posts``, which holds ``posts``
        posts, each carrying a clerk as ``nets`` builds one; the clerks, in order."""
        clerks = [TestHoldingANetStill.nets("token", gate, filing)[2] for _ in range(posts)]
        carried = [construct([Place("Clerks", Net, [clerk], nested=True, stepping="passive")], exposed=True)
                   for clerk in clerks]
        arc, function = {
            "take": (Arcs.take("post", "Posts"), one_post),
            "reset": (Arcs.take("post", "Posts", list_of="all"), every_post),
            "read": (Arcs.read("post", "Posts"), one_post),
            "survey": (Arcs.read("post", "Posts", list_of="all", at_least=posts), every_post),
        }[kind]
        outer = construct([
            Place("Posts", Net, carried, nested=True, stepping="passive"), Place("Calls", int, [1]),
            Place("Seen", int),
            Transition("Grab", function, inputs=[Arcs.take("call", "Calls"), arc], outputs=[Arcs.output("seen", "Seen")]),
        ], exposed=True)
        return outer, clerks

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind", ["take", "reset", "read", "survey"])
    async def test_every_arc_that_needs_its_token_free_holds_the_net_still(self, kind):
        """A take, a reset, a read and a survey alike: a net does not run while a reader
        holds its token."""
        gate, filing = asyncio.Event(), asyncio.Event()
        outer, [clerk] = self.reader(kind, gate, filing)
        stepping = asyncio.ensure_future(fire_and_land(clerk, times=1))
        await asyncio.wait_for(filing.wait(), 5)
        # A choice of the net around, an unnamed fire: a run would wait for the clerk's firing.
        assert await NetOperations.fire(outer) is None and TransitionStatuses.of_net(outer)["Grab"].firable
        assert Firable.holder(clerk) == (
            f"transition 'Grab' of net '#{outer.net_id}' is firable and waits"
        )
        gate.set()
        assert await asyncio.wait_for(stepping, 5) == 1
        await assert_held(clerk, outer)
        assert clerk.place("Inbox").tokens == ["y"], "the clerk launched nothing new"
        await asyncio.wait_for(Runner.run(RunContext(net=outer)), 5)
        assert outer.place("Seen").tokens == [1] and Firable.holder(clerk) is None

    @pytest.mark.asyncio
    async def test_a_survey_holds_the_nets_of_every_token_it_would_read(self):
        """``Grab`` surveys two posts, at least two: the first's clerk is filing, so it
        waits, and both clerks are held still, the idle one's too."""
        gate, filing = asyncio.Event(), asyncio.Event()
        outer, [busy, idle] = self.reader("survey", gate, filing, posts=2)
        stepping = asyncio.ensure_future(fire_and_land(busy, times=1))
        await asyncio.wait_for(filing.wait(), 5)
        assert await NetOperations.fire(outer) is None
        assert Firable.holder(busy) is not None and Firable.holder(idle) is not None
        await assert_held(idle, outer)
        assert idle.place("Inbox").tokens == ["x", "y"], "the idle clerk is held still"
        gate.set()
        await asyncio.wait_for(stepping, 5)
        await asyncio.wait_for(Runner.run(RunContext(net=outer)), 5)
        assert outer.place("Seen").tokens == [1] and Firable.holder(idle) is None

    @pytest.mark.asyncio
    async def test_a_hold_lasts_while_its_transition_waits_for_a_thread(self):
        """One thread, which ``Busy``'s function keeps: ``Grab`` waits for the post whose clerk
        the program steps, and once the clerk's firing lands it waits for a thread, its
        token free. The clerk stays held still until ``Grab`` has been offered, so it
        cannot take its token back first. ``Note``, inline, launches in the sweep that
        finds ``Grab`` waiting for a thread, and is where an observer looks."""
        gate, filing = asyncio.Event(), asyncio.Event()
        outer, post, clerk = self.nets("token", gate, filing)
        release = threading.Event()

        def busy(chore: int) -> int:
            release.wait(5)
            return chore

        outer = construct([
            Place("Posts", Net, NestedNets.take(outer, "Posts"), nested=True, stepping="passive"),
            Place("Grabbed", Net, nested=True, stepping="passive"),
            Place("Chores", int, [1]), Place("Pokes", int), Place("Done", int),
            Transition("Grab", lambda post: post, inputs=[Arcs.take("post", "Posts")],
                       outputs=[Arcs.output("grabbed", "Grabbed")]),
            Transition("Busy", busy, inputs=[Arcs.take("chore", "Chores")], outputs=[Arcs.output("done", "Done")]),
            Transition("Note", lambda poke: poke, inline=True, inputs=[Arcs.take("poke", "Pokes")],
                       outputs=[Arcs.output("done", "Done")]),
        ], exposed=True)
        seen: list = []

        def at_note(event, _path, net: Net) -> None:
            if isinstance(event, Launched) and event.transition == "Note":
                seen.append((Firable.holder(clerk), [t.name for t in Firable.offer(clerk).offered]))

        NetOperations.observe(outer, at_note, inside=False)
        stepping = asyncio.ensure_future(fire_and_land(clerk, times=1))
        await asyncio.wait_for(filing.wait(), 5)
        ctx = RunContext(net=outer, mode=ExecutionMode.CONCURRENT, threads=1, inbox=asyncio.Queue())
        run = asyncio.ensure_future(Runner.run(ctx))
        try:
            await turns_until(lambda: "Busy" in outer.in_flight)
            assert Firable.holder(clerk) is not None, "Grab waits for the busy clerk's token"
            gate.set()
            await asyncio.wait_for(stepping, 5)
            assert not clerk.in_flight and clerk.place("Inbox").tokens == ["y"]
            assert ctx.inbox is not None
            ctx.inbox.put_nowait(Extend("Pokes", [1]))
            await turns_until(lambda: bool(seen))
            holder, offered = seen[0]
            assert holder == f"transition 'Grab' of net '#{outer.net_id}' is firable and waits"
            assert offered == [], "the clerk is held still while Grab waits for a thread"
        finally:
            release.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.quiesced and outer.place("Grabbed").tokens == [post]
        assert Firable.holder(clerk) is None, "offered, Grab holds nothing any more"


    @pytest.mark.asyncio
    async def test_a_transition_no_longer_firable_holds_nothing(self):
        gate, filing = asyncio.Event(), asyncio.Event()
        outer, _post, clerk = self.nets("token", gate, filing)
        stepping = asyncio.ensure_future(fire_and_land(clerk, times=1))
        await asyncio.wait_for(filing.wait(), 5)
        assert await NetOperations.fire(outer) is None
        assert Firable.holder(clerk) is not None
        gate.set()
        await asyncio.wait_for(stepping, 5)
        ctx = RunContext(net=outer, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(SwitchOff("Grab"))
        await asyncio.wait_for(Runner.run(ctx), 5)
        assert Firable.holder(clerk) is None
        fired = await asyncio.wait_for(fire_and_land(clerk, times=None), 5)
        assert fired == 1 and clerk.place("Ledger").tokens == ["x", "y"]
