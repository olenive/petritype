"""Net-declared controls and place styles: ``ControlSpec``'s constructors and the
``Fire`` command in the runtime, the decorator and ``NetEntry`` carrying them, the
wire ``Control`` and ``places[].style`` in the topology (PROTOCOL.md §5.1), and
``press`` in the Owner (§6.6): the value checked by kind, ``unknown_control``, a fire
control answered at launch with its firing or refused with why, ``pressed`` with the
events of what any other control did.

The traffic light's own controls are tested beside its other tests, in
``tests/test_empty_place_arcs.py``.
"""

import asyncio
import logging
import math
import re
import threading

import pytest

from petritype import Filters, NotEnabledError, UnknownTransitionError, petri_net
from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NestedNets,
    NetOperations,
    Transition,
    Place,
)
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import NetEntries, Registry
from petritype.runtime import (
    ControlSpec, Extend, Fire, PlaceStyle, RunContext, Runner, SetTokens, SwitchOff, SwitchOn, TooManyFiringsError,
    apply_control,
)
from firing_helpers import land_in_flight


# --- a small net: numbers go from In to Out through Move, which only an even number may take ---


def move(n: int) -> int:
    return n


def even(n: int) -> bool:
    return n % 2 == 0


def build_numbers(seed=(2,)):
    """``In`` is a port: the program, not only the net's own controls, adds numbers there."""
    return NetOperations.build([
        Place("In", int, list(seed), port=True),
        Place("Out", int),
        Transition("Move", move, inputs=[Arcs.take("n", "In", filter=Filters.function(even))],
                   outputs=[Arcs.output("out", "Out")]),
    ], record_events=True)


def numbered(value, net):
    """``make`` for ``add``: the value given, or, handed ``None`` as a button's press hands
    it, one more than every number in the net."""
    if value is not None:
        return value
    return 1 + sum(len(place.tokens) for place in net.places)


CONTROLS = {
    "add": ControlSpec.inject("In", numbered, "Add"),
    "move": ControlSpec.fire("Move", "Move"),
    "switch": ControlSpec.switch("Move", "Move on"),
    "amount": ControlSpec("In", "slider", "Amount", lambda n: Extend("In", [int(n)]),
                          {"start": 0, "stop": 10, "step": 2, "value": 4}),
    "pick": ControlSpec("Out", "select", "Pick", lambda choice: SetTokens("Out", [len(choice)]),
                        {"options": ["a", "bb"], "value": "a"}),
    "say": ControlSpec("In", "text", "Say", lambda text: Extend("In", [len(text)]) if text else None,
                       {"placeholder": "words", "value": "ignored on the wire"}),
    "idle": ControlSpec("", "button", "Idle", lambda _clicked: None, {"kind": "warn"}),
    "boom": ControlSpec("Move", "button", "Boom", lambda _clicked: 1 / 0),
    "stray": ControlSpec("Move", "button", "Stray", lambda _clicked: Fire("Nowhere")),
}


@petri_net(name="numbers", controls=CONTROLS, place_styles={"Out": PlaceStyle(fill="token")})
def numbers():
    return build_numbers()


@petri_net(name="odd", controls={"move": ControlSpec.fire("Move", "Move")})
def odd():
    return build_numbers(seed=(3,))


@petri_net(name="plain")
def plain():
    return build_numbers()


async def send_all(owner, requests):
    """Each request in turn, every launch it hands out followed in the order handed
    out, each awaited and landed; the lines each caused."""
    out_lines = []
    for n, (method, params) in enumerate(requests, 1):
        out = await owner.handle({"id": str(n), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        out_lines.append(lines)
    return out_lines


# The thread limit every net here is loaded with.
THREADS = 4


async def loaded(*factories, net="numbers"):
    owner = Owner(Registry.from_factories(factories or [numbers]))
    await send_all(owner, [("load", {"net": net, "threads": THREADS})])
    return owner


async def press(owner, **params):
    (lines,) = await send_all(owner, [("press", params)])
    return lines


def methods(lines):
    return [line.get("method") or ("error" if "error" in line else "result") for line in lines]


def answer(lines):
    """The one line that answers the request, wherever it comes among the lines."""
    [line] = [line for line in lines if "id" in line]
    return line


def marking(owner):
    return {place.name: list(place.tokens) for place in owner._loaded.outer.net.places}


def changed(spec: ControlSpec, **fields) -> ControlSpec:
    """``spec`` with ``fields`` set after it was made, which its own check does not see."""
    for name, value in fields.items():
        setattr(spec, name, value)
    return spec


# --- the runtime ---------------------------------------------------------------------------------


def nothing(_value):
    return None


class TestTheDeclarationIsChecked:
    """A ``ControlSpec`` is checked as it is made, with ``ValueError``."""

    @pytest.mark.parametrize("kind, config, action, problem", [
        ("knob", {}, None, "kind is one of button, toggle, slider, select, text, not 'knob'"),
        ("button", {}, "explode", "action is one of inject, fire, switch, launch, cancel or None, not 'explode'"),
        ("button", [1], None, "config is a dict"),
        ("toggle", {"value": 1}, None, "a toggle's value is True or False, not 1"),
        ("slider", {"start": 5, "stop": 1}, None, "start 5 is above its stop 1"),
        ("slider", {"step": 0}, None, "step is above zero, not 0"),
        ("slider", {"step": -0.5}, None, "step is above zero, not -0.5"),
        ("slider", {"start": math.nan}, None, "start is a finite number, not nan"),
        ("slider", {"stop": math.inf}, None, "stop is a finite number, not inf"),
        ("slider", {"value": -math.inf}, None, "value is a finite number, not -inf"),
        ("slider", {"start": True}, None, "start is a finite number, not True"),
        ("slider", {"step": "1"}, None, "step is a finite number, not '1'"),
        ("slider", {"value": None}, None, "value is a finite number, not None"),
        ("slider", {"start": 0, "stop": 10, "value": 11}, None, "value 11 is outside its range 0..10"),
        ("slider", {"start": 3, "value": 2}, None, "value 2 is outside its range 3..None"),
        ("select", {}, None, "at least one option"),
        ("select", {"options": []}, None, "at least one option"),
        ("select", {"options": "ab"}, None, "at least one option"),
        ("select", {"options": ["a", 1]}, None, "options are strings"),
        ("select", {"options": ["a"], "value": "b"}, None, "value 'b' is not one of its options ['a']"),
        ("text", {"placeholder": 3}, None, "a text's placeholder is a string, not 3"),
        ("text", {"value": ["typed"]}, None, "a text's value is a string"),
    ])
    def test_a_declaration_no_widget_can_show_is_refused(self, kind, config, action, problem):
        with pytest.raises(ValueError, match=re.escape(problem)):
            ControlSpec("In", kind, "Bad", nothing, config, action=action)

    @pytest.mark.parametrize("fields, problem", [
        ({"node": None}, "node is the name of a place or a transition"),
        ({"label": 3}, "a control's label is a string, not 3"),
        ({"to_command": "Extend"}, "to_command is a function"),
    ])
    def test_the_fields_are_of_their_types(self, fields, problem):
        given = {"node": "In", "kind": "button", "label": "Bad", "to_command": nothing, **fields}
        with pytest.raises(ValueError, match=re.escape(problem)):
            ControlSpec(**given)

    def test_what_the_notebooks_examples_and_runner_declare_is_accepted(self):
        """A config's other keys are the runtime's own, and what it leaves out takes
        the widget's default: a slider with no range, a select with no initial value.
        A node of ``""`` targets none."""
        assert len(CONTROLS) == 9
        for spec in (
            ControlSpec("", "slider", "Free", nothing),
            ControlSpec("", "slider", "Point", nothing, {"start": 2, "stop": 2, "value": 2}),
            ControlSpec("", "slider", "Down", nothing, {"start": -1.5, "stop": 0.5, "step": 0.25, "value": -1}),
            ControlSpec("", "select", "Pick", nothing, {"options": ("a",)}),
            ControlSpec("", "toggle", "On", nothing),
            ControlSpec("", "text", "Say", nothing, {"kind": "warn"}),
            ControlSpec.inject("Waiting", str, "+ Car", kind="text", config={"placeholder": "name"}),
            ControlSpec.switch("Sort", "Sorter on", value=False),
            ControlSpec("Sorted", "button", "Clear", nothing, {"kind": "warn"}),
        ):
            ControlSpec.validate(spec)


class TestTheConstructors:

    def test_inject_adds_what_make_makes(self):
        spec = ControlSpec.inject("Waiting", lambda value: f"Car {value}", "+ Car", kind="text",
                                  config={"placeholder": "name"})
        assert (spec.node, spec.kind, spec.label, spec.action) == ("Waiting", "text", "+ Car", "inject")
        assert spec.config == {"placeholder": "name"}
        assert ControlSpec.command(spec, "7") == Extend("Waiting", ["Car 7"])

    def test_inject_hands_make_the_net_when_it_takes_it(self):
        spec = ControlSpec.inject("In", numbered, "Add")
        assert spec.kind == "button" and spec.config == {}
        net = build_numbers(seed=(2, 4))
        assert ControlSpec.command(spec, None, net) == Extend("In", [3])
        assert ControlSpec.command(spec, 9, net) == Extend("In", [9])

    def test_fire_is_a_button_giving_fire(self):
        spec = ControlSpec.fire("Change", "Change")
        assert (spec.node, spec.kind, spec.label, spec.action, spec.config) == ("Change", "button", "Change", "fire", {})
        assert ControlSpec.command(spec, None) == Fire("Change")

    def test_switch_is_a_toggle_giving_switch_on_or_switch_off(self):
        spec = ControlSpec.switch("Sort", "Sorter on", value=False)
        assert (spec.node, spec.kind, spec.action, spec.config) == ("Sort", "toggle", "switch", {"value": False})
        assert ControlSpec.command(spec, True) == SwitchOn("Sort")
        assert ControlSpec.command(spec, False) == SwitchOff("Sort")
        assert ControlSpec.switch("Sort", "Sorter on").config == {"value": True}

    def test_a_hand_written_spec_keeps_working_and_has_no_action(self):
        spec = ControlSpec("Inbox", "toggle", "New", lambda on: Extend("Inbox", [1]) if on else None)
        assert spec.action is None
        assert ControlSpec.command(spec, True, build_numbers()) == Extend("Inbox", [1])
        assert ControlSpec.command(spec, False) is None

    def test_apply_control_hands_the_net_and_enqueues(self):
        async def run():
            ctx = RunContext(net=build_numbers(seed=(2, 4, 6)), inbox=asyncio.Queue())
            command = apply_control(ctx, CONTROLS["add"], None)
            assert command == Extend("In", [4]) and ctx.inbox.get_nowait() == command
            assert apply_control(ctx, CONTROLS["idle"], None) is None and ctx.inbox.empty()

        asyncio.run(run())


class TestTheFireCommand:

    @staticmethod
    def drained(ctx, *commands):
        for command in commands:
            ctx.inbox.put_nowait(command)
        return Runner.drain_inbox(ctx)

    def test_drain_launches_an_enabled_transition_and_the_next_call_lands_it(self):
        """A ``Fire`` launches in the input step and returns at launch; its firing
        lands at the next call that lands."""
        async def run():
            net = build_numbers(seed=(2, 4))
            ctx = RunContext(net=net, inbox=asyncio.Queue())
            assert self.drained(ctx, Fire("Move")) == 1
            assert net.place("In").tokens == [4], "one firing launched, not a run"
            assert FiringCounts.by_transition(net) == {"Move": Counts(reserved=1, launched=1)} and ctx.n_launched == 1
            [firing] = await land_in_flight(net)
            assert firing.transition == "Move" and firing.outcome is not None and firing.outcome.landed
            assert [p.tokens for p in net.places] == [[4], [2]]
            assert FiringCounts.by_transition(net) == {"Move": Counts(reserved=1, launched=1, landed=1)}
            assert net.last_landed == "Move"

        asyncio.run(run())

    def test_drain_launches_outside_an_event_loop_too_and_another_loop_lands_it(self):
        """A transition function on a thread hands its result to the net, not to an event
        loop: launched with no loop running, it lands under a loop of its own."""
        net = build_numbers()
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        assert self.drained(ctx, Fire("Move")) == 1
        asyncio.run(land_in_flight(net))
        assert [p.tokens for p in net.places] == [[], [2]]

    def test_a_transition_that_is_not_enabled_is_refused_with_why(self, caplog):
        """Refused with ``NotEnabledError`` saying why, raised under ``strict`` and
        logged otherwise."""
        async def run():
            net = build_numbers(seed=(3,))
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
            with pytest.raises(NotEnabledError, match="is not enabled: no binding"):
                self.drained(ctx, Fire("Move"))
            NestedNets.put(net, "In", [2])
            with pytest.raises(NotEnabledError, match="is not enabled: switched off"):
                self.drained(ctx, SwitchOff("Move"), Fire("Move"))
            assert "Move" in net.switched_off, "the SwitchOff applied, the Fire not"
            assert [p.tokens for p in net.places] == [[3, 2], []] and FiringCounts.of_net(net) == Counts()
            ctx.strict = False
            with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
                assert self.drained(ctx, Fire("Move")) == 0
            assert "is not enabled: switched off" in caplog.records[-1].getMessage()
            assert self.drained(ctx, SwitchOn("Move"), Fire("Move")) == 2, "an even number behind an odd one serves"
            await land_in_flight(net)
            assert [p.tokens for p in net.places] == [[3], [2]]
            assert FiringCounts.by_transition(net) == {"Move": Counts(reserved=1, launched=1, landed=1)}

        asyncio.run(run())

    def test_commands_apply_in_order_around_a_fire(self):
        async def run():
            net = build_numbers(seed=())
            ctx = RunContext(net=net, inbox=asyncio.Queue())
            assert self.drained(ctx, Extend("In", [8]), Fire("Move"), Extend("In", [6])) == 3
            await land_in_flight(net)
            assert [p.tokens for p in net.places] == [[6], [8]]

        asyncio.run(run())

    def test_an_unknown_transition_is_refused(self):
        """``UnknownTransitionError``, raised under ``strict`` and logged otherwise."""
        ctx = RunContext(net=build_numbers(), inbox=asyncio.Queue())
        assert self.drained(ctx, Fire("Nowhere")) == 0
        ctx.strict = True
        with pytest.raises(UnknownTransitionError, match="the net has no transition 'Nowhere'"):
            self.drained(ctx, Fire("Nowhere"))

    def test_a_fire_counts_against_the_fuse(self):
        """A run's: a ``Fire`` given to it as input launches the one it allows, and
        another is refused as the run ends."""
        async def run():
            ctx = RunContext(net=build_numbers(seed=(2, 4)), inbox=asyncio.Queue(), error_after_n_firings=1)
            for _ in range(2):
                ctx.inbox.put_nowait(Fire("Move"))
            with pytest.raises(TooManyFiringsError):
                await Runner.run(ctx)
            assert ctx.net.place_named("In").tokens == [4], "refused before taking anything"

        asyncio.run(run())

    def test_a_run_launches_a_fire_in_its_input_step_and_lands_it_before_its_own(self):
        """A sequential run takes a ``Fire`` in its input step, launches it, and lands it
        before it fires one of its own, one at a time; both count as the run's
        launches, against its limit as well."""
        async def run():
            net = build_numbers(seed=(2, 4))
            ctx = RunContext(net=net, inbox=asyncio.Queue())
            landed: list = []
            NetOperations.observe(net, lambda event, _path, _net: landed.append(type(event).__name__))
            ctx.inbox.put_nowait(Fire("Move"))
            summary = await Runner.run(ctx, stop_after_n_firings=2)
            assert summary.counts.launched == 2, "the pressed firing, then the run's own"
            assert landed == ["Launched", "Landed", "Launched", "Landed"], "one at a time"
            assert FiringCounts.by_transition(net) == {"Move": Counts(reserved=2, launched=2, landed=2)}

        asyncio.run(run())


def test_the_decorator_and_the_entry_carry_the_declarations():
    config = numbers._petri_net_config
    assert config["controls"] is CONTROLS and config["place_styles"] == {"Out": PlaceStyle(fill="token")}
    entry = NetEntries.from_factory(numbers)
    assert entry.controls is CONTROLS and entry.place_styles == {"Out": PlaceStyle("token")}
    assert NetEntries.controls(entry) == CONTROLS and NetEntries.controls(entry) is not CONTROLS
    bare = NetEntries.from_factory(plain)
    assert bare.controls is None and bare.place_styles is None and NetEntries.controls(bare) == {}


# --- the wire --------------------------------------------------------------------------------------


class TestTheTopology:

    @pytest.mark.asyncio
    async def test_controls_and_styles_are_in_the_topology(self):
        owner = await loaded()
        (lines,) = await send_all(owner, [("get_state", None)])
        topology = lines[-1]["result"]["topology"]
        assert topology["controls"] == [
            {"name": "add", "label": "Add", "kind": "button", "node": "In", "action": "inject"},
            {"name": "move", "label": "Move", "kind": "button", "node": "Move", "action": "fire"},
            {"name": "switch", "label": "Move on", "kind": "toggle", "node": "Move", "action": "switch",
             "config": {"value": True}},
            {"name": "amount", "label": "Amount", "kind": "slider", "node": "In",
             "config": {"start": 0, "stop": 10, "step": 2, "value": 4}},
            {"name": "pick", "label": "Pick", "kind": "select", "node": "Out",
             "config": {"options": ["a", "bb"], "value": "a"}},
            {"name": "say", "label": "Say", "kind": "text", "node": "In", "config": {"placeholder": "words"}},
            {"name": "idle", "label": "Idle", "kind": "button", "config": {"kind": "warn"}},
            {"name": "boom", "label": "Boom", "kind": "button", "node": "Move"},
            {"name": "stray", "label": "Stray", "kind": "button", "node": "Move"},
        ], "in declaration order; node, action and config only when there; no initial value for a button or a text"
        assert [place.get("style") for place in topology["places"]] == [None, {"fill": "token"}]

    @pytest.mark.asyncio
    async def test_a_net_that_declares_nothing_has_neither(self):
        owner = await loaded(plain, net="plain")
        (lines,) = await send_all(owner, [("get_state", None)])
        topology = lines[-1]["result"]["topology"]
        assert "controls" not in topology and all("style" not in place for place in topology["places"])

    def test_the_wire_models(self):
        control = wire.Control(name="go", label="Go", kind="button")
        assert control.wire() == {"name": "go", "label": "Go", "kind": "button"}
        with pytest.raises(ValueError):
            wire.Control(name="go", label="Go", kind="knob")
        with pytest.raises(ValueError):
            wire.Control(name="go", label="Go", kind="button", action="explode")
        assert wire.PlaceStyle(fill="token").wire() == {"fill": "token"}
        with pytest.raises(ValueError):
            wire.PlaceStyle(fill="stripes")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("controls, place_styles", [
        ({"bad": changed(ControlSpec("In", "button", "Bad", lambda v: None), kind="knob")}, None),
        ({"bad": changed(ControlSpec("In", "button", "Bad", lambda v: None), action="explode")}, None),
        ({"bad": ControlSpec("Nowhere", "button", "Bad", lambda v: None)}, None),
        ({"bad": ControlSpec("In", "button", "Bad", lambda v: None, {"kind": object()})}, None),
        ({}, {"Nowhere": PlaceStyle(fill="token")}),
        ({}, {"In": PlaceStyle(fill="stripes")}),
        (lambda: ["not", "a", "map"], None),
    ], ids=["kind", "action", "node", "config", "style place", "fill", "not a map"])
    async def test_a_bad_declaration_fails_the_load(self, controls, place_styles):
        """A kind or an action outside the vocabulary is refused as the spec is made
        (``TestTheDeclarationIsChecked``); one set on it afterwards fails the load."""
        @petri_net(name="bad", controls=controls, place_styles=place_styles)
        def bad():
            return build_numbers()

        owner = Owner(Registry.from_factories([bad]))
        (lines,) = await send_all(owner, [("load", {"net": "bad"})])
        assert lines[-1]["error"]["code"] == "load_failed"

    @pytest.mark.asyncio
    async def test_a_callable_gives_each_generation_its_own_controls(self):
        made = []

        def controls():
            made.append({"add": ControlSpec.inject("In", lambda value: len(made), "Add")})
            return made[-1]

        @petri_net(name="fresh", controls=controls)
        def fresh():
            return build_numbers(seed=())

        owner = Owner(Registry.from_factories([fresh]))
        await send_all(owner, [("load", {"net": "fresh"}), ("press", {"control": "add"}),
                               ("reset", None), ("press", {"control": "add"})])
        assert len(made) == 2 and marking(owner)["In"] == [2]


# --- press ------------------------------------------------------------------------------------


class TestPress:

    @pytest.mark.asyncio
    async def test_an_inject_adds_its_token(self):
        owner = await loaded()
        lines = await press(owner, control="add")
        assert methods(lines) == ["added", "result"]
        assert lines[0]["params"]["place"] == "In" and lines[0]["params"]["label"] == "2"
        assert lines[-1]["result"] == {
            "status": "pressed", "marking_stamp": lines[0]["params"]["marking_stamp"], "running": False, "running_stamp": 0,
        }
        assert marking(owner)["In"] == [2, 2]

    @pytest.mark.asyncio
    async def test_a_fire_is_answered_at_launch_with_its_firing(self):
        """A fire control is a ``fire`` of the transition it names (§6.6), and its
        transition function on a thread lands after the answer."""
        owner = await loaded()
        lines = await press(owner, control="move")
        assert methods(lines) == ["launched", "enabled", "result", "landed", "enabled"]
        assert lines[0]["params"]["transition"] == "Move"
        assert lines[1]["params"] == {
            "transitions": {"Move": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                                     "waiting_for_thread": False}},
            "threads": {"limit": THREADS, "in_use": [[1, 1]]}, "marking_stamp": 1, "running": False, "running_stamp": 0,
        }
        assert lines[0]["params"]["firing"] == lines[3]["params"]["firing"] == 1
        assert lines[2] == {"id": "1", "result": {
            "status": "pressed", "firings": [{"firing": 1, "transition": "Move"}],
            "marking_stamp": lines[0]["params"]["marking_stamp"], "running": False, "running_stamp": 0,
        }}, "no status: a transition function on a thread lands after the answer"
        assert lines[3]["params"]["produced"] == [{"arc": "out", "place": "Out", "id": "2", "label": "2"}]
        assert lines[4]["params"] == {
            "transitions": {}, "threads": {"limit": THREADS, "in_use": []}, "marking_stamp": 2, "running": False, "running_stamp": 0,
        }
        (state,) = await send_all(owner, [("get_state", None)])
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        assert state[-1]["result"]["progress"]["counts"] == once
        assert state[-1]["result"]["transitions"]["Move"]["counts"] == once
        assert marking(owner) == {"In": [], "Out": [2]}

    @pytest.mark.asyncio
    async def test_a_fire_that_cannot_launch_is_refused_with_why(self):
        """Refused as a ``fire`` naming the transition is, in the library's words, the
        press named as what was refused, and nothing changes."""
        owner = await loaded(odd, net="odd")
        lines = await press(owner, control="move")
        assert lines == [{"id": "1", "error": {"code": "not_enabled", "message": (
            "a press of 'move' is refused: transition 'Move' is not enabled: no binding"
        )}}]
        assert marking(owner) == {"In": [3], "Out": []}

    @pytest.mark.asyncio
    async def test_a_switched_off_transition_is_not_enabled_either(self):
        """A fire control whose transition is switched off is refused, saying so."""
        owner = await loaded()
        lines = await press(owner, control="switch", value=False)
        assert methods(lines) == ["switched", "enabled", "result"] and lines[0]["params"]["switched_on"] is False
        lines = await press(owner, control="move")
        assert lines == [{"id": "1", "error": {"code": "not_enabled", "message": (
            "a press of 'move' is refused: transition 'Move' is not enabled: switched off"
        )}}]
        assert marking(owner) == {"In": [2], "Out": []}
        lines = await press(owner, control="switch", value=True)
        assert methods(lines) == ["switched", "enabled", "result"] and lines[0]["params"]["switched_on"] is True

    @pytest.mark.asyncio
    async def test_a_control_that_gives_nothing_answers_nothing(self):
        owner = await loaded()
        lines = await press(owner, control="idle")
        assert lines == [{"id": "1", "result": {
            "status": "nothing", "reason": "idle has nothing to do", "marking_stamp": 0, "running": False, "running_stamp": 0,
        }}]
        assert (await press(owner, control="say", value=""))[-1]["result"]["status"] == "nothing"

    @pytest.mark.asyncio
    async def test_each_kind_passes_its_value(self):
        owner = await loaded()
        assert methods(await press(owner, control="amount", value=10)) == ["added", "result"]
        assert methods(await press(owner, control="amount", value=0.5)) == ["added", "result"]
        assert methods(await press(owner, control="pick", value="bb")) == ["added", "result"]
        assert methods(await press(owner, control="say", value="hello")) == ["added", "result"]
        assert marking(owner) == {"In": [2, 10, 0, 5], "Out": [2]}

    @pytest.mark.asyncio
    async def test_a_buttons_function_is_handed_none_as_its_press_carries_no_value(self):
        handed: list = []

        def make(value):
            handed.append(("inject", value))
            return 8

        @petri_net(name="buttons", controls={
            "plain": ControlSpec("", "button", "Plain", lambda value: handed.append(("plain", value))),
            "reads": ControlSpec("", "button", "Reads", lambda value, net: handed.append(("reads", value))),
            "inject": ControlSpec.inject("In", make, "Inject"),
        })
        def buttons():
            return build_numbers()

        owner = await loaded(buttons, net="buttons")
        for params in ({"control": "plain"}, {"control": "plain", "value": None}, {"control": "reads"},
                       {"control": "inject"}):
            assert methods(await press(owner, **params))[-1] == "result"
        assert handed == [("plain", None), ("plain", None), ("reads", None), ("inject", None)]
        assert marking(owner)["In"] == [2, 8]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("control, params", [
        ("add", {"value": 1}),
        ("move", {"value": True}),
        ("switch", {}),
        ("switch", {"value": 1}),
        ("switch", {"value": "true"}),
        ("amount", {"value": 11}),
        ("amount", {"value": -1}),
        ("amount", {"value": True}),
        ("amount", {"value": "4"}),
        ("pick", {"value": "c"}),
        ("pick", {"value": 1}),
        ("say", {}),
        ("say", {"value": 7}),
        ("say", {"value": ["hi"]}),
    ], ids=[
        "button given a value", "fire button given a value", "toggle without", "toggle given 1",
        "toggle given a string", "slider above", "slider below", "slider given true", "slider given a string",
        "select off the list", "select given a number", "text without", "text given a number",
        "text given a list",
    ])
    async def test_a_value_of_the_wrong_kind_is_invalid_params(self, control, params):
        owner = await loaded()
        lines = await press(owner, control=control, **params)
        assert methods(lines) == ["error"] and lines[0]["error"]["code"] == "invalid_params"
        assert marking(owner) == {"In": [2], "Out": []}

    @pytest.mark.asyncio
    async def test_a_null_value_is_no_value(self):
        owner = await loaded()
        assert answer(await press(owner, control="move", value=None))["result"]["status"] == "pressed"

    @pytest.mark.asyncio
    async def test_an_unknown_control(self):
        owner = await loaded()
        lines = await press(owner, control="nope")
        assert lines[0]["error"]["code"] == "unknown_control"
        lines = await press(owner)
        assert lines[0]["error"]["code"] == "invalid_params", "no control named"
        owner = await loaded(plain, net="plain")
        assert (await press(owner, control="move"))[0]["error"]["code"] == "unknown_control"

    @pytest.mark.asyncio
    async def test_press_acts_on_the_outer_net_only(self):
        owner = await loaded()
        lines = await press(owner, control="move", path=[])
        assert lines[0]["error"]["code"] == "invalid_params", "even the loaded net's own path"

    @pytest.mark.asyncio
    async def test_a_control_that_raises_is_internal_and_a_fire_of_no_transition_is_refused(self):
        """A ``Fire`` that names no transition of the net is refused as a ``fire``
        naming it is."""
        owner = await loaded()
        assert (await press(owner, control="boom"))[0]["error"]["code"] == "internal"
        assert await press(owner, control="stray") == [{"id": "1", "error": {
            "code": "unknown_transition", "message": "a press of 'stray' is refused: the net has no transition 'Nowhere'",
        }}]
        assert marking(owner) == {"In": [2], "Out": []}

    @pytest.mark.asyncio
    async def test_press_needs_a_loaded_net(self):
        owner = Owner(Registry.from_factories([numbers]))
        (lines,) = await send_all(owner, [("press", {"control": "move"})])
        assert lines[0]["error"]["code"] == "not_loaded"

    @pytest.mark.asyncio
    async def test_a_press_is_handled_at_once_while_a_firing_is_in_flight(self):
        """No request waits for a landing (§6.3): a press that adds a token is answered
        at once, and a fire control's press is judged at once, refused while its
        transition is in flight at its auto-concurrency, 1."""
        entered, release = threading.Event(), threading.Event()

        def held_move(n: int) -> int:
            entered.set()
            assert release.wait(5), "the test never released the transition function"
            return n

        @petri_net(name="held", controls={"add": CONTROLS["add"], "move": CONTROLS["move"]})
        def held():
            return NetOperations.build([
                Place("In", int, [2, 4], port=True),
                Place("Out", int),
                Transition("Move", held_move, inputs=[Arcs.take("n", "In", filter=Filters.function(even))],
                           outputs=[Arcs.output("out", "Out")]),
            ])

        owner = await loaded(held, net="held")
        out = await owner.handle({"id": "f", "method": "fire", "params": {}})
        assert methods(out.lines) == ["launched", "enabled", "result"], "the fire is answered at launch"
        [launch] = out.launches
        assert await asyncio.to_thread(entered.wait, 5), "the transition function never started"
        pressed = await owner.handle({"id": "p", "method": "press", "params": {"control": "add"}})
        assert methods(pressed.lines) == ["added", "result"] and pressed.launches == []
        assert pressed.lines[0]["params"]["label"] == "2"
        assert pressed.lines[-1] == {"id": "p", "result": {
            "status": "pressed", "marking_stamp": 2, "running": False, "running_stamp": 0,
        }}
        refused = await owner.handle({"id": "m", "method": "press", "params": {"control": "move"}})
        assert refused.lines == [{"id": "m", "error": {"code": "not_enabled", "message": (
            "a press of 'move' is refused: transition 'Move' is not enabled: its auto-concurrency, 1, is reached"
        )}}] and refused.launches == []
        release.set()
        landed = await owner.completed(await launch.coroutine)
        assert methods(landed.lines) == ["landed", "enabled"] and landed.launches == []
        assert marking(owner) == {"In": [4, 2], "Out": [2]}


# --- the notebook renderer ------------------------------------------------------------------------


def test_a_text_control_sends_what_is_typed_when_its_button_is_clicked():
    pytest.importorskip("marimo")
    from petritype.marimo_controls import build_controls, drain_controls

    class Widget:
        def __init__(self, value):
            self.value = value

    controls_map = {"say": CONTROLS["say"]}
    assert set(build_controls(controls_map)["say"].value) == {"text", "send"}

    async def run():
        ctx = RunContext(net=build_numbers(), inbox=asyncio.Queue())
        drain_controls(controls_map, {"say": Widget({"text": "hello", "send": False})}, ctx, {})
        assert ctx.inbox.empty(), "typing alone sends nothing"
        drain_controls(controls_map, {"say": Widget({"text": "hello", "send": True})}, ctx, {})
        assert ctx.inbox.get_nowait() == Extend("In", [5])

    asyncio.run(run())


def test_a_select_that_shows_nothing_chosen_sends_nothing():
    pytest.importorskip("marimo")
    from petritype.marimo_controls import build_controls, drain_controls

    pick = ControlSpec("In", "select", "Pick", lambda name: Extend("In", [len(name)]), {"options": ["one", "three"]})
    controls_map = {"pick": pick}
    assert build_controls(controls_map)["pick"].value is None

    class Widget:
        def __init__(self, value):
            self.value = value

    async def run():
        ctx, last = RunContext(net=build_numbers(), inbox=asyncio.Queue()), {}
        for shown, sent in ((None, None), ("three", Extend("In", [5])), (None, None), ("three", Extend("In", [5]))):
            drain_controls(controls_map, {"pick": Widget(shown)}, ctx, last)
            assert (None if ctx.inbox.empty() else ctx.inbox.get_nowait()) == sent

    asyncio.run(run())
