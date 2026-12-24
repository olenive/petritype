"""Encapsulated nets: every net is encapsulated, shut to everyone outside it, unless its
definition declares it exposed.

From outside an encapsulated net, tokens are put, taken and replaced only at its ports:
a transition function of the net around it that took the token carrying it, at the ports
the arc names in its ``reaches`` (``tests/test_ports_and_reach.py``), and at no port of
an encapsulated net inside the net it holds; the program through the library's own
functions and the runtime's commands, and the runner's ``inject``, at the top
level and by path. A write at a port of one of its subnet places is judged by its
own rule first. An encapsulated net shields the nets inside it: the
program and the runner write no place of a subnet of it or of a net one of its
tokens carries, at any depth, at a port either, unless every net around is
declared exposed. A transition function holding a net cannot set its knobs, fire it by
name, step it or load a marking into it, nor into a net inside it; the program, its
drivers and the runner keep all of them. Reading and a net's own controls stay allowed.
A refusal names the net, the place and the act, and says how to put it right; for
a transition function it fails the firing, which puts back what it took, as any failure
does.
"""

import asyncio
import dataclasses
import gc
import pickle
import random
import threading
import copy as copying
from copy import deepcopy
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import PassOn, Results, petri_net
from petritype.core.events import Failed, InnerFiring, Landed, Launched, Port
from petritype.core.net_components import (
    Arcs,
    Containment,
    Counts,
    EncapsulatedNetError,
    EncapsulatedNets,
    FiringCounts,
    Net,
    NetOperations,
    Transition,
    HeldByFiringError,
    Place,
    NestedNets,
    NetParams,
    Questions,
    ReadOnlyError,
    SubnetPlace,
    TransitionFailedError,
    UndeclaredReachError,
    _Refusals,
    default_transition_selector,
)
from petritype.core.filters import Filters
from petritype.core.priorities import Selectors
from petritype.core.keys import Key
from petritype.core.serialisation import NetJson, Templates
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import (
    ControlSpec, ExecutionMode, Extend, Fire, RunContext, Runner, SetParam, SetTokens, SwitchOff, SwitchOn,
    apply_control, by_control,
)
from firing_helpers import fire_and_land, fire_one, land_in_flight

construct = NetOperations.build
REMEDY = "start the net with the token in its definition, mark the place as a port, or declare the net exposed"


def file_it(letter: str) -> str:
    return letter


def post(exposed: bool = False, ports: bool = True, ledger: tuple = (), steps: bool = False,
         inbox: tuple = ()) -> Net:
    """A post: ``Inbox``, a port unless ``ports`` is false, and ``Ledger``, its own
    place, starting with ``inbox`` and ``ledger``; a parameter ``speed``; with
    ``steps``, ``File`` from the inbox to the ledger, which is the post's own move."""
    return construct([
        Place("Inbox", str, list(inbox), port=ports),
        Place("Ledger", str, list(ledger)),
        *([
            Transition(
                "File", file_it,
                inputs=[Arcs.take("letter", "Inbox")],
                outputs=[Arcs.output("ledger", "Ledger")],
            ),
        ] if steps else []),
    ], params={"speed": 1}, template="Test Post", exposed=exposed)


def run(net: Net, firings=1) -> Net:
    asyncio.run(fire_and_land(net, times=firings))
    return net


def tokens(net: Net, place) -> list:
    return list(net.place_named(place).tokens)


# --- the words -------------------------------------------------------------------------------------------


class TestWhichNetsAreEncapsulated:

    def test_a_net_that_marks_a_port_is_encapsulated(self):
        assert post().is_encapsulated and not post().exposed

    def test_a_net_that_marks_no_port_is_encapsulated_too(self):
        net = post(ports=False)
        assert net.is_encapsulated and not net.exposed

    def test_a_net_may_declare_itself_exposed_whether_it_marks_a_port_or_not(self):
        for net in (post(exposed=True), post(ports=False, exposed=True)):
            assert net.exposed and not net.is_encapsulated

    def test_exposed_is_part_of_the_definition_kept_by_a_copy_a_duplicate_and_a_restore(self):
        Templates.register("Exposed Test Post", lambda: construct([
            Place("Inbox", str, port=True), Place("Ledger", str),
        ], exposed=True))
        try:
            net = Templates.build("Exposed Test Post")
            assert deepcopy(net).exposed and NestedNets.duplicate(net).exposed
            saved = NetJson.save(net)
            assert "exposed" not in saved and "exposed" not in str(saved["marking"]), "not in a saved form"
            assert NetJson.restore(saved).exposed
        finally:
            Templates.forget("Exposed Test Post")


# --- the program ---------------------------------------------------------------------------------------------


class TestTheProgram:

    def test_a_put_at_a_port_lands(self):
        net = post()
        assert len(NestedNets.put(net, "Inbox", ["Letter"])) == 1 and tokens(net, "Inbox") == ["Letter"]

    def test_a_put_at_its_own_place_is_refused_and_says_how_to_put_it_right(self):
        net = post()
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(net, "Ledger", ["Forgery"])
        error = refused.value
        assert (error.net, error.place, error.act) == ("Test Post", "Ledger", "a put")
        assert "place 'Ledger'" in str(error) and "'Test Post'" in str(error) and REMEDY in str(error)
        assert isinstance(error, ValueError) and tokens(net, "Ledger") == [], "nothing was put"

    def test_a_net_without_a_template_is_named_by_its_id(self):
        net = construct([Place("Inbox", str, port=True), Place("Ledger", str)])
        with pytest.raises(EncapsulatedNetError, match=f"net '#{net.net_id}'"):
            NestedNets.put(net, "Ledger", ["Forgery"])

    def test_a_take_is_refused_at_its_own_place_and_lands_at_a_port(self):
        net = post(ledger=("Entry",))
        with pytest.raises(EncapsulatedNetError, match="a take"):
            NestedNets.take(net, "Ledger")
        assert tokens(net, "Ledger") == ["Entry"]
        NestedNets.put(net, "Inbox", ["Letter"])
        assert NestedNets.take(net, "Inbox") == ["Letter"]

    def test_an_exposed_net_takes_tokens_anywhere(self):
        for net in (post(exposed=True), post(ports=False, exposed=True)):
            NestedNets.put(net, "Ledger", ["Entry"])
            assert NestedNets.take(net, "Ledger") == ["Entry"]

    def test_a_net_that_marks_no_port_takes_no_token_from_the_program(self):
        """It is encapsulated, and has no port to take one at."""
        net = post(ports=False, ledger=("Entry",))
        for place in ("Inbox", "Ledger"):
            with pytest.raises(EncapsulatedNetError, match=f"a put at place '{place}'"):
                NestedNets.put(net, place, ["Letter"])
            with pytest.raises(EncapsulatedNetError, match=f"a take at place '{place}'"):
                NestedNets.take(net, place)
        assert tokens(net, "Inbox") == [] and tokens(net, "Ledger") == ["Entry"]

    def test_a_port_pair_is_judged_by_the_net_around_the_subnet_first(self):
        """A port of a subnet place is never a port of the net that holds it."""
        def holder(exposed: bool, port: bool = True) -> Net:
            return construct([
                Place("Desk", str, port=port),
                SubnetPlace("Branch", post()),
            ], exposed=exposed)

        for encapsulated in (holder(exposed=False), holder(exposed=False, port=False)):
            with pytest.raises(EncapsulatedNetError, match="port 'Inbox' of subnet place 'Branch'"):
                NestedNets.put(encapsulated, Port("Branch", "Inbox"), ["Letter"])
            assert tokens(encapsulated.subnet("Branch"), "Inbox") == []
        exposed = holder(exposed=True)
        NestedNets.put(exposed, Port("Branch", "Inbox"), ["Letter"])
        assert tokens(exposed.subnet("Branch"), "Inbox") == ["Letter"]

    def test_a_subnet_scope_block_is_outside_the_subnet(self):
        """Through a net declared exposed the block meets the subnet's own rule: the port
        takes the token and its own place refuses it. An encapsulated net shields the subnet:
        the block puts nothing there, at the port either
        (``TestAnEncapsulatedNetShieldsTheNetsInsideIt``), and sets its knobs as before."""
        world = construct([SubnetPlace("Branch", post())], exposed=True)
        with NestedNets.subnet_scope(world, "Branch") as branch:
            NestedNets.put(branch, "Inbox", ["Letter"])
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(branch, "Ledger", ["Forgery"])
            assert refused.value.around is None, "the subnet's own rule"
            NestedNets.set_param(branch, "speed", 3)  # knobs stay with the program
        assert tokens(world.subnet("Branch"), "Inbox") == ["Letter"] and world.subnet("Branch").params["speed"] == 3
        encapsulated = construct([SubnetPlace("Branch", post())])
        with NestedNets.subnet_scope(encapsulated, "Branch") as branch:
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(branch, "Inbox", ["Letter"])
            assert refused.value.around == f"#{encapsulated.net_id}"
            NestedNets.set_param(branch, "speed", 3)
        assert tokens(encapsulated.subnet("Branch"), "Inbox") == [] and encapsulated.subnet("Branch").params["speed"] == 3

    def test_knobs_reading_and_stepping_stay_with_the_program(self):
        net = post(steps=True)
        NetParams.set(net, "speed", 2)
        assert net.place_named("Ledger").tokens == []  # reading
        NestedNets.put(net, "Inbox", ["Letter"])
        run(net)
        assert net.params["speed"] == 2 and tokens(net, "Ledger") == ["Letter"], "its own move"

    def test_the_whole_state_acts_reach_every_place(self):
        Templates.register("Test Post", post)
        try:
            net = post()
            net.import_marking({"Inbox": ["Letter"], "Ledger": ["Entry"]})
            assert tokens(net, "Ledger") == ["Entry"]
            saved = NetJson.save(net)
            assert tokens(NetJson.restore(saved), "Ledger") == ["Entry"]
            assert tokens(NetJson.load_into(post(), saved), "Ledger") == ["Entry"]
            assert tokens(NestedNets.duplicate(net), "Ledger") == ["Entry"]
        finally:
            Templates.forget("Test Post")


def loaded_post(strict: bool) -> RunContext:
    return RunContext(net=post(steps=True), inbox=asyncio.Queue(), strict=strict)


def drained(ctx: RunContext, *commands) -> int:
    for command in commands:
        ctx.inbox.put_nowait(command)
    return Runner.drain_inbox(ctx)


class TestTheRuntimesCommands:

    @pytest.mark.parametrize("command", [Extend("Ledger", ["Forgery"]), SetTokens("Ledger", ["Forgery"])],
                             ids=["Extend", "SetTokens"])
    @pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
    def test_every_context_raises_the_refusal_strict_or_not(self, command, strict):
        """A place that is not a port is a matter of the net's definition, not of the
        input: a context that drops a command it cannot decode still raises this
        one, so that no program waits for a token that was never let in."""
        async def go():
            ctx = loaded_post(strict=strict)
            with pytest.raises(EncapsulatedNetError, match="a SetTokens|an Extend") as refused:
                drained(ctx, command)
            assert REMEDY in str(refused.value) and tokens(ctx.net, "Ledger") == []
        asyncio.run(go())

    def test_a_run_that_is_not_strict_ends_on_it(self):
        """The refusal leaves through the run that drained the command."""
        async def go():
            ctx = loaded_post(strict=False)
            ctx.inbox.put_nowait(Extend("Ledger", ["Forgery"]))
            with pytest.raises(EncapsulatedNetError):
                await Runner.run(ctx)
            assert tokens(ctx.net, "Ledger") == []
        asyncio.run(go())

    @pytest.mark.parametrize("command", [Extend, SetTokens], ids=["Extend", "SetTokens"])
    def test_a_net_that_marks_a_port_takes_them_there(self, command):
        async def go():
            ctx = loaded_post(strict=True)
            assert drained(ctx, command("Inbox", ["Letter"])) == 1 and tokens(ctx.net, "Inbox") == ["Letter"]
        asyncio.run(go())

    @pytest.mark.parametrize("command", [Extend, SetTokens], ids=["Extend", "SetTokens"])
    def test_a_net_that_marks_no_port_refuses_them_everywhere_and_one_declared_exposed_takes_them(self, command):
        async def go():
            for place in ("Inbox", "Ledger"):
                strict = RunContext(net=post(ports=False), inbox=asyncio.Queue(), strict=True)
                with pytest.raises(EncapsulatedNetError, match=f"place '{place}'"):
                    drained(strict, command(place, ["Letter"]))
                loose = RunContext(net=post(ports=False), inbox=asyncio.Queue(), strict=False)
                with pytest.raises(EncapsulatedNetError, match=f"place '{place}'"):
                    drained(loose, command(place, ["Letter"]))
                exposed = RunContext(net=post(ports=False, exposed=True), inbox=asyncio.Queue(), strict=True)
                assert drained(exposed, command(place, ["Letter"])) == 1
                assert tokens(strict.net, place) == tokens(loose.net, place) == [] and tokens(exposed.net, place) == [
                    "Letter"]
        asyncio.run(go())

    def test_a_port_pair_on_an_encapsulated_net_is_refused(self):
        async def go():
            net = construct([Place("Desk", str, port=True), SubnetPlace("Branch", post())])
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
            with pytest.raises(EncapsulatedNetError):
                drained(ctx, Extend(Port("Branch", "Inbox"), ["Letter"]))
        asyncio.run(go())

    def test_the_knobs_and_firing_by_name_stay_with_the_program(self):
        async def go():
            ctx = loaded_post(strict=True)
            NestedNets.put(ctx.net, "Inbox", ["Letter"])
            assert drained(ctx, SetParam("speed", 4), SwitchOff("File"), SwitchOn("File"), Fire("File")) == 4
            await land_in_flight(ctx.net)
            assert ctx.net.params["speed"] == 4 and tokens(ctx.net, "Ledger") == ["Letter"]
        asyncio.run(go())

    def test_a_control_of_the_net_is_inside_it(self):
        async def go():
            ctx = loaded_post(strict=True)
            spec = ControlSpec.inject("Ledger", lambda _clicked: "Entry", "Add an entry")
            command = apply_control(ctx, spec, None)
            assert command == Extend("Ledger", ["Entry"]), "the same command, marked as a control's"
            assert Runner.drain_inbox(ctx) == 1 and tokens(ctx.net, "Ledger") == ["Entry"]
        asyncio.run(go())

    def test_a_control_sets_no_parameter_of_a_net_a_transition_function_holds_until_the_hold_ends(self):
        """While a transition function holds the net the program's command is refused with
        ``HeldByFiringError`` and the transition function is not failed for it; once the hold
        ends it lands."""
        net = NetOperations.build(
            [Place("In", int, port=True)],
            params={"limit": 10},
        )
        hold = EncapsulatedNets.hold(net)
        try:
            for command in (SetParam("limit", 20), by_control(SetParam("limit", 25))):
                ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
                ctx.inbox.put_nowait(command)
                with pytest.raises(HeldByFiringError) as refused:
                    Runner.drain_inbox(ctx)
                assert refused.value.holder == "other" and net.params["limit"] == 10
            assert hold.refusal is None, "the program's refusal is its alone"
        finally:
            EncapsulatedNets.unhold(hold)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(by_control(SetParam("limit", 25)))
        assert Runner.drain_inbox(ctx) == 1 and net.params["limit"] == 25


# --- a transition function of the net around it --------------------------------------------------------------


KEYS = {"kind": Key(lambda net: "post", kind=str)}
WHERE = Filters.equal("kind", "post")
# Every input arc that hands a transition function the net a token carries: its label, the
# arc (made with the ``reaches`` given, none by default, which only an arc that takes is
# given), and whether the argument is a list and whether the arc consumes. A transition
# function that only reads the token writes nothing in its net, and is refused every write
# with ``HeldByFiringError``.
HANDING_ARCS = (
    ("take", lambda **reach: Arcs.take("unit", "Posts", **reach), False, True),
    ("take all, at least 1", lambda **reach: Arcs.take("units", "Posts", list_of="all", at_least=1, **reach), True, True),
    ("take with a filter", lambda **reach: Arcs.take("unit", "Posts", filter=WHERE, **reach), False, True),
    ("reset", lambda **reach: Arcs.take("units", "Posts", list_of="all", **reach), True, True),
    ("read", lambda: Arcs.read("unit", "Posts"), False, False),
    ("read with a filter", lambda: Arcs.read("unit", "Posts", filter=WHERE), False, False),
    ("survey", lambda: Arcs.read("units", "Posts", list_of="all"), True, False),
)
LABELS = [label for label, *_ in HANDING_ARCS]
READS = {"read", "read with a filter", "survey"}


def reaching(label: str, make, ports: tuple[str, ...]):
    """The arc of ``label`` made with ``ports`` as its reach, or with none for an arc
    that reads, which reaches no port."""
    return make() if label in READS else make(reaches=ports)


def refused_a_write(label: str) -> type:
    """What a transition function handed a post by an arc of ``label`` meets when it
    writes where the post refuses it: a reader is refused every write, before the
    post's rule."""
    return HeldByFiringError if label in READS else EncapsulatedNetError


def function_doing(action, many: bool, asynchronous: bool = False):
    """A transition function that hands ``action`` the post it holds and produces its order."""
    if asynchronous:
        async def use(order: str, unit: Net) -> str:
            await action(unit)
            return order
        return use
    if many:
        def use_many(order: str, units: list[Net]) -> str:
            action(units[0])
            return order
        return use_many

    def use_one(order: str, unit: Net) -> str:
        action(unit)
        return order
    return use_one


def passing_on(action, asynchronous: bool = False):
    """A transition function that hands ``action`` the post it took, produces its
    order and passes the post on back along the output arc ``unit``."""
    if asynchronous:
        async def use_later(order: str, unit: Net) -> Results:
            await action(unit)
            return Results(done=order, unit=PassOn(unit))
        return use_later

    def use(order: str, unit: Net) -> Results:
        action(unit)
        return Results(done=order, unit=PassOn(unit))
    return use


def office(arc, function, unit: Net, record: bool = False, exposed: bool = False, back: bool = False) -> Net:
    """A place of posts, ``Posts``, handed to ``Use`` by ``arc``, which also takes
    an order and produces it into ``Done``; ``exposed`` declares the office exposed.
    With ``back``, ``Use`` has an output arc back to ``Posts`` named as ``arc`` is,
    which passes on what ``arc`` took."""
    return construct([
        Place("Posts", Net, [unit], nested=True, keys=KEYS),
        Place("Orders", str, ["Letter"]),
        Place("Done", str),
        Transition(
            "Use", function, inputs=[Arcs.take("order", "Orders"), arc],
            outputs=[
                Arcs.output("done", "Done"),
                *([Arcs.output(arc.name, "Posts", passes_on=arc.name)] if back else []),
            ],
        ),
    ], record_events=record, exposed=exposed)


def office_passing_on(action, unit: Net, reaches: tuple[str, ...] = (), asynchronous: bool = False,
                      **options) -> Net:
    """``office`` whose ``Use`` takes the post through an arc that reaches ``reaches``,
    hands it to ``action`` and passes it on back into ``Posts``."""
    return office(Arcs.take("unit", "Posts", reaches=reaches), passing_on(action, asynchronous), unit,
                  back=True, **options)


def fails_with(net: Net, kind):
    with pytest.raises(TransitionFailedError) as failed:
        run(net)
    assert isinstance(failed.value.__cause__, kind), failed.value.__cause__
    return failed.value


def the_failure(events) -> Failed:
    """The one firing in ``events``, which failed: told at both its moments,
    ``Launched`` then ``Failed``, under one id. Returns its ``Failed``."""
    launched, failed = [event for event in events if isinstance(event, (Launched, Landed, Failed))]
    assert isinstance(launched, Launched) and isinstance(failed, Failed)
    assert (launched.firing, launched.transition) == (failed.firing, failed.transition)
    return failed


class TestATransitionFunctionByEachInputArc:

    @pytest.mark.parametrize("label, make, many, consumes", HANDING_ARCS, ids=LABELS)
    def test_a_put_at_a_port_lands_when_the_arc_takes_the_post_and_reaches_the_port_and_never_when_it_reads_it(
        self, label, make, many, consumes,
    ):
        unit = post()
        net = office(reaching(label, make, ("Inbox",)),
                     function_doing(lambda net: NestedNets.put(net, "Inbox", ["Letter"]), many), unit)
        if label in READS:
            failure = fails_with(net, HeldByFiringError)
            assert "only reads the net it carries" in str(failure.__cause__)
            assert tokens(unit, "Inbox") == [] and tokens(net, "Done") == []
        else:
            run(net)
            assert tokens(unit, "Inbox") == ["Letter"] and tokens(net, "Done") == ["Letter"]
        assert not unit._held_by_firing, "released when the transition function returned"

    @pytest.mark.parametrize("label, make, many, consumes", HANDING_ARCS, ids=LABELS)
    def test_a_put_at_its_own_place_fails_the_firing_and_what_is_taken_goes_back(self, label, make, many, consumes):
        unit = post()
        net = office(make(), function_doing(lambda net: NestedNets.put(net, "Ledger", ["Forgery"]), many), unit)
        ids = net.place_named("Posts").token_ids
        failure = fails_with(net, refused_a_write(label))
        assert tokens(net, "Orders") == ["Letter"] and tokens(net, "Done") == []
        assert tokens(net, "Posts") == [unit] and net.place_named("Posts").token_ids == ids, "with its id"
        assert tokens(unit, "Ledger") == [] and not unit._held_by_firing
        assert set(failure.consumed) == ({"order", "units" if many else "unit"} if consumes else {"order"})

    @pytest.mark.parametrize("label, make, many, consumes", HANDING_ARCS, ids=LABELS)
    def test_a_refusal_the_transition_function_caught_fails_the_firing_all_the_same(self, label, make, many, consumes):
        def forge(net):
            try:
                NestedNets.put(net, "Ledger", ["Forgery"])
            except (EncapsulatedNetError, HeldByFiringError):
                pass
        fails_with(office(make(), function_doing(forge, many), post()), refused_a_write(label))

    @pytest.mark.parametrize("label, make, many, consumes", HANDING_ARCS, ids=LABELS)
    def test_an_edit_of_its_own_places_list_is_refused_at_once(self, label, make, many, consumes):
        unit = post()
        failure = fails_with(
            office(make(), function_doing(lambda net: net.place_named("Ledger").tokens.append("Forgery"), many), unit),
            TypeError,
        )
        assert "change only through the library" in str(failure.__cause__)
        assert tokens(unit, "Ledger") == [], "nothing was done"

    @pytest.mark.parametrize("label, make, many, consumes", HANDING_ARCS, ids=LABELS)
    def test_its_knobs_and_firing_it_by_name_are_refused(self, label, make, many, consumes):
        def by_name(net):
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(Fire("File"))
            Runner.drain_inbox(ctx)

        for ports in (True, False):  # a net that marks no port keeps them from the transition function too
            for action in (
                lambda net: NestedNets.set_param(net, "speed", 9),
                lambda net: NetOperations.switch_off(net, "File"),
                by_name,
            ):
                unit = post(ports=ports, steps=True)
                failure = fails_with(office(make(), function_doing(action, many), unit), HeldByFiringError)
                assert "stay with the program and the runner" in str(failure.__cause__)
            assert unit.params["speed"] == 1 and unit.switched_off == frozenset()
            # Past the library, an edit is refused at once, as it is to the program.
            for action, kind in (
                (lambda net: net.params.update(speed=9), TypeError),
                (lambda net: net.switched_off.add("File"), AttributeError),
            ):
                unit = post(ports=ports, steps=True)
                fails_with(office(make(), function_doing(action, many), unit), kind)
                assert unit.params["speed"] == 1 and unit.switched_off == frozenset()

    @pytest.mark.parametrize(
        "label, make, many, consumes",
        [arc for arc in HANDING_ARCS if arc[0] in ("take", "take with a filter", "read", "read with a filter")],
        ids=["take", "take with a filter", "read", "read with a filter"],
    )
    def test_a_net_it_took_or_read_it_does_not_step(self, label, make, many, consumes):
        """A carried net fires on its own turn, so a failed firing leaves nothing
        behind in it."""
        async def step(net):
            await fire_and_land(net, times=None)

        unit = post(steps=True)
        failure = fails_with(office(reaching(label, make, ("Inbox",)), function_doing(step, many, asynchronous=True), unit),
                             HeldByFiringError)
        assert "fires on its own turn" in str(failure.__cause__) and failure.__cause__.holder == "caller"
        assert FiringCounts.of_net(unit) == Counts() and not unit._held_by_firing

    @pytest.mark.parametrize("label, make, many, consumes",
                             [arc for arc in HANDING_ARCS if arc[0] in ("read", "survey")], ids=["read", "survey"])
    def test_a_read_and_a_survey_hand_over_the_net_itself_and_hold_it_while_the_transition_function_runs(
        self, label, make, many, consumes,
    ):
        unit, seen = post(), []
        run(office(make(), function_doing(lambda net: seen.append((net, net._held_by_firing)), many), unit))
        [(handed, held)] = seen
        assert handed is unit and held and not unit._held_by_firing


class TestATransitionFunctionOnOtherNets:

    def test_an_exposed_net_takes_the_write_and_keeps_its_knobs_from_the_transition_function(self):
        """At any place its arc reaches, a port or not."""
        unit = post(exposed=True)
        run(office_passing_on(lambda net: NestedNets.put(net, "Ledger", ["Entry"]), unit, ("Ledger",)))
        assert tokens(unit, "Ledger") == ["Entry"]
        fails_with(office_passing_on(lambda net: NestedNets.set_param(net, "speed", 9), post(exposed=True)),
                   HeldByFiringError)

    def test_a_net_that_marks_no_port_takes_no_token_from_a_transition_function(self):
        """It has no port for an arc to name, and naming one of its places lets
        nothing in: every write is refused as at any encapsulated net's own place."""
        for action in (
            lambda net: NestedNets.put(net, "Inbox", ["Letter"]),
            lambda net: NestedNets.take(net, "Ledger"),
        ):
            unit = post(ports=False, ledger=("Entry",))
            refusal = fails_with(office_passing_on(action, unit, ("Inbox", "Ledger")), EncapsulatedNetError).__cause__
            assert type(refusal) is EncapsulatedNetError and not refusal.deeper
            assert tokens(unit, "Inbox") == [] and tokens(unit, "Ledger")[0] == "Entry"
        unit = post(ports=False, ledger=("Entry",))

        def append(net):
            net.place_named("Ledger").tokens.append("Forgery")

        fails_with(office_passing_on(append, unit, ("Inbox", "Ledger")), TypeError)
        assert tokens(unit, "Ledger") == ["Entry"]

    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed"])
    def test_an_encapsulated_net_two_levels_down_takes_no_token_from_the_transition_function(self, exposed):
        """The transition function holds the outer post, ``exposed`` or not, and reads
        its way down to a post in the outer post's own place of nets. A transition
        function writes only in the net its own token carries: a write in the post
        below is refused as ``deeper`` whatever the arc names, at its port and at a
        place of its own alike, and the refusal says to go through the net the function
        holds, since marking a port below would let nothing in from the function.
        The program writes the port once every net around the post below is
        declared exposed; until then it is refused too, by the nearest encapsulated net
        around (``around``)."""
        def outer_post(sack: Net, declared_exposed: bool = exposed) -> Net:
            return construct([
                Place("Inbox", str, port=True),
                Place("Sacks", Net, [sack], nested=True, stepping="passive"),
            ], exposed=declared_exposed)

        def into_the_sack(place: str):
            return lambda net: NestedNets.put(tokens(net, "Sacks")[0], place, ["Letter"])

        sack = post()
        unit = outer_post(sack)
        net = office_passing_on(into_the_sack("Inbox"), unit, ("Inbox",))
        refusal = fails_with(net, EncapsulatedNetError).__cause__
        assert refusal.deeper and type(refusal) is EncapsulatedNetError and (refusal.net, refusal.place, refusal.act) == (
            "Test Post", "Inbox", "a put")
        assert "a transition function writes only in the net its own token carries" in str(refusal) and tokens(sack, "Inbox") == []
        refusal = fails_with(office_passing_on(into_the_sack("Ledger"), outer_post(post())),
                             EncapsulatedNetError).__cause__
        assert refusal.deeper and refusal.place == "Ledger" and "mark the place as a port" not in str(refusal)
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(sack, "Inbox", ["From the program"])
        assert refused.value.around == f"#{(net if exposed else unit).net_id}" and tokens(sack, "Inbox") == []
        sack = post()
        net = office_passing_on(into_the_sack("Inbox"), outer_post(sack, declared_exposed=True), ("Inbox",),
                                exposed=True)
        assert fails_with(net, EncapsulatedNetError).__cause__.deeper, "the transition function is refused as before"
        NestedNets.put(sack, "Inbox", ["From the program"])
        assert tokens(sack, "Inbox") == ["From the program"]

    @pytest.mark.parametrize("unit_exposed", [False, True], ids=["encapsulated unit", "exposed unit"])
    def test_a_net_two_levels_down_that_is_declared_exposed_takes_no_token_from_the_transition_function_either(self, unit_exposed):
        """The sack is exposed, so its own rule lets a write land anywhere, and the
        unit the transition function holds around it is encapsulated or declared
        exposed. Either way the sack is a net inside the one the transition
        function's token carries, so its write there is refused as ``deeper``,
        naming the sack's place."""
        sack = post(exposed=True)
        unit = construct(
            [Place("Sacks", Net, [sack], nested=True, stepping="passive")],
            exposed=unit_exposed, template="Test Unit",
        )
        net = office_passing_on(lambda net: NestedNets.put(tokens(net, "Sacks")[0], "Ledger", ["Letter"]), unit)
        refusal = fails_with(net, EncapsulatedNetError).__cause__
        assert refusal.deeper and refusal.around is None and (refusal.net, refusal.place) == ("Test Post", "Ledger")
        assert tokens(sack, "Ledger") == [] and tokens(net, "Posts") == [unit]

    def test_a_subnet_scope_on_a_held_net_holds_the_subnet_for_the_transition_function(self):
        """In the block the transition function reads the subnet; the subnet is a net
        inside the one it holds, so an encapsulated one takes no token from the
        transition function, at its port (``deeper``, whatever the arc names) or
        elsewhere, and keeps its knobs. The program's block puts a token at the port
        when the branch office and the office around it are declared exposed, and
        none otherwise."""
        def branch_office(exposed: bool = False) -> Net:
            return construct([Place("Desk", str, port=True), SubnetPlace("Branch", post())], exposed=exposed)

        def through_scope(action):
            def act(net):
                with NestedNets.subnet_scope(net, "Branch") as branch:
                    assert branch._held_by_firing
                    action(branch)
            return act

        unit, seen = branch_office(), []
        run(office_passing_on(through_scope(lambda b: seen.append(tokens(b, "Inbox"))), unit))
        assert seen == [[]] and not unit.subnet("Branch")._held_by_firing
        unit = branch_office()
        net = office_passing_on(through_scope(lambda b: NestedNets.put(b, "Inbox", ["Letter"])), unit, ("Inbox",))
        refusal = fails_with(net, EncapsulatedNetError).__cause__
        assert refusal.deeper and refusal.place == "Inbox" and tokens(unit.subnet("Branch"), "Inbox") == []
        for action, kind in (
            (lambda b: NestedNets.set_param(b, "speed", 9), HeldByFiringError),
            (lambda b: b.place_named("Ledger").tokens.append("Forgery"), TypeError),
        ):
            fails_with(office_passing_on(through_scope(action), branch_office()), kind)
        with NestedNets.subnet_scope(unit, "Branch") as branch:
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(branch, "Inbox", ["From the program"])
        assert refused.value.around == f"#{unit.net_id}" and tokens(unit.subnet("Branch"), "Inbox") == []
        unit = branch_office(exposed=True)
        net = office_passing_on(lambda net: None, unit, exposed=True)
        with NestedNets.subnet_scope(unit, "Branch") as branch:
            NestedNets.put(branch, "Inbox", ["From the program"])
        assert tokens(unit.subnet("Branch"), "Inbox") == ["From the program"] and tokens(net, "Posts") == [unit]

    def test_a_port_pair_through_a_held_net_reaches_no_subnet(self):
        """The port of a subnet place is a place of the subnet, a net inside the net
        the transition function holds, so the function is refused the pair as
        ``deeper``, naming the subnet and its port, as it is through ``subnet_scope``:
        whether the held net and the subnet are encapsulated or declared exposed. The
        program writes the pair when the office around the exposed net is declared
        exposed too: inside an encapsulated office it is refused (``around``)."""
        def branch_office(exposed: bool, branch: Net) -> Net:
            return construct([Place("Desk", str, port=True), SubnetPlace("Branch", branch)], exposed=exposed)

        def write(net):
            NestedNets.put(net, Port("Branch", "Inbox"), ["Letter"])

        refusal = fails_with(office_passing_on(write, branch_office(False, post())), EncapsulatedNetError).__cause__
        assert refusal.deeper and (refusal.net, refusal.place) == ("Test Post", "Inbox")
        unit = branch_office(True, post())
        net = office_passing_on(write, unit)
        refusal = fails_with(net, EncapsulatedNetError).__cause__
        assert refusal.deeper and (refusal.net, refusal.place) == ("Test Post", "Inbox")
        assert tokens(unit.subnet("Branch"), "Inbox") == []
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(unit, Port("Branch", "Inbox"), ["From the program"])
        assert refused.value.around == f"#{net.net_id}" and tokens(unit.subnet("Branch"), "Inbox") == []
        unit = branch_office(True, post())
        net = office_passing_on(write, unit, exposed=True)
        assert fails_with(net, EncapsulatedNetError).__cause__.deeper, "the transition function is refused as before"
        NestedNets.put(unit, Port("Branch", "Inbox"), ["From the program"])
        assert tokens(unit.subnet("Branch"), "Inbox") == ["From the program"]
        unit = branch_office(True, post(exposed=True))
        refusal = fails_with(office_passing_on(write, unit), EncapsulatedNetError).__cause__
        assert refusal.deeper and (refusal.net, refusal.place) == ("Test Post", "Inbox")
        assert tokens(unit.subnet("Branch"), "Inbox") == []

    def test_a_transition_function_that_builds_a_new_net_has_made_its_own(self):
        """The new net starts with its tokens in its definition; the old one was
        not touched, so nothing is found."""
        def renew(order: str, unit: Net) -> Net:
            return post(ledger=("Fresh",))

        net = construct([
            Place("Posts", Net, [post()], nested=True),
            Place("Orders", str, ["Letter"]),
            Place("Renewed", Net, nested=True),
            Transition(
                "Renew", renew,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Posts")],
                outputs=[Arcs.output("renewed", "Renewed")],
            ),
        ])
        run(net)
        assert tokens(tokens(net, "Renewed")[0], "Ledger") == ["Fresh"]

    def test_nothing_the_transition_function_wrote_before_the_refusal_lands(self):
        """A transition function that took the post writes into it as its firing
        lands, so a refused firing leaves it as it was."""
        def both(net):
            NestedNets.put(net, "Inbox", ["Letter"])
            NestedNets.put(net, "Ledger", ["Forgery"])

        unit = post()
        fails_with(office_passing_on(both, unit, ("Inbox",)), EncapsulatedNetError)
        assert tokens(unit, "Inbox") == [] and tokens(unit, "Ledger") == []

    def test_the_failure_is_told_with_the_named_error(self):
        net = office(Arcs.take("unit", "Posts"),
                       function_doing(lambda net: NestedNets.put(net, "Ledger", ["Forgery"]), False), post(), record=True)
        net.drain_events()
        fails_with(net, EncapsulatedNetError)
        failed = the_failure(net.drain_events())
        assert failed.error.startswith("EncapsulatedNetError: a put at place 'Ledger'")

    def test_the_taken_net_goes_back_itself_as_in_any_failure(self):
        """A token that is a net is handed over as itself, its copy sharing its net
        being the net, and is the token put back."""
        unit = post()
        net = office(Arcs.take("unit", "Posts"),
                       function_doing(lambda net: NestedNets.put(net, "Ledger", ["Forgery"]), False), unit)
        failure = fails_with(net, EncapsulatedNetError)
        assert tokens(net, "Posts") == [unit] and net.place_named("Posts").tokens[0] is unit
        assert failure.consumed["unit"] is unit

    def test_the_concurrent_runner_fails_the_firing_the_same_way_and_lets_go(self):
        unit = post()
        net = office_passing_on(lambda net: NestedNets.put(net, "Ledger", ["Forgery"]), unit)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(Runner.run(ctx))
        assert isinstance(failed.value.__cause__, EncapsulatedNetError) and not unit._held_by_firing
        assert tokens(net, "Orders") == ["Letter"]

    def test_a_step_of_a_net_a_transition_function_holds_chooses_with_the_nets_own_selector(self):
        """Through ``fire_one_transition`` and ``execute_net``, which take no selector of
        the caller's own: stepping a net a transition function holds stays allowed,
        and the net's own selector chooses."""
        def inc(x: int) -> int:
            return x + 1

        offered: list[list[str]] = []

        def first(names):
            offered.append(list(names))
            return names[0]

        net = NetOperations.build(
            [
                Place("A", int, tokens=[1, 2], port=True),
                Place("B", int, port=True),
                Transition("Inc", inc, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("b", "B")]),
            ],
            transition_selector=Selectors.function(first),
        )
        hold = EncapsulatedNets.hold(net)
        try:
            asyncio.run(fire_one(net))
            asyncio.run(fire_and_land(net))
        finally:
            EncapsulatedNets.unhold(hold)
        assert offered == [["Inc"], ["Inc"]]
        assert tokens(net, "A") == [] and tokens(net, "B") == [2, 3], "both steps fired"


# --- the whole-state acts --------------------------------------------------------------------------------------


# Each way to load a whole state into a net: by its marking, through the net and
# through ``NetJson``, and by a saved form.
LOADS = {
    "import_marking": lambda net: net.import_marking({"Inbox": ["Letter"], "Ledger": ["Forgery"]}),
    "NetJson.import_marking": lambda net: NetJson.import_marking(net, {"Inbox": ["Letter"], "Ledger": ["Forgery"]}),
    "load_into": lambda net: NetJson.load_into(net, NetJson.save(post(ledger=("Forgery",)))),
}


def holding_nets_inside(exposed: bool = True) -> Net:
    """A net a transition function may hold, with a post carried by a token of its
    own and a post in a subnet place."""
    return construct([
        Place("Sacks", Net, [post()], nested=True, stepping="passive"),
        SubnetPlace("Branch", post()),
    ], exposed=exposed)


class TestTheWholeStateActs:
    """Loading a marking or a saved form replaces the tokens of every place, ports
    an arc does not name among them: the program's alone."""

    @pytest.mark.parametrize("load", LOADS.values(), ids=LOADS)
    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed"])
    def test_a_transition_function_may_not_load_a_net_it_holds(self, load, exposed):
        unit = post(exposed=exposed)
        refusal = fails_with(office_passing_on(load, unit, ("Inbox",)), HeldByFiringError).__cause__
        assert refusal.act.startswith("loading a") and refusal.net == "Test Post"
        assert tokens(unit, "Inbox") == [] and tokens(unit, "Ledger") == [], "nothing was loaded"

    @pytest.mark.parametrize("load", LOADS.values(), ids=LOADS)
    def test_nor_a_net_inside_one(self, load):
        """A post a token of the held net carries, and its subnet, read directly or
        through ``subnet_scope``, the held net declared exposed."""
        def in_scope(net):
            with NestedNets.subnet_scope(net, "Branch") as branch:
                load(branch)

        for reach in (lambda net: load(tokens(net, "Sacks")[0]), lambda net: load(net.subnet("Branch")), in_scope):
            unit = holding_nets_inside()
            fails_with(office_passing_on(reach, unit), HeldByFiringError)
            assert tokens(tokens(unit, "Sacks")[0], "Ledger") == [] and tokens(unit.subnet("Branch"), "Ledger") == []

    @pytest.mark.parametrize("load", LOADS.values(), ids=LOADS)
    def test_the_program_loads_the_nets_the_transition_function_could_not_when_the_net_around_them_is_declared_exposed(self, load):
        """A load writes every place of a net, so an encapsulated net shields the nets
        inside it from one as from a put: the program loads the
        net around as a whole, or the net around is declared exposed."""
        for unit_exposed in (False, True):
            unit = holding_nets_inside(exposed=unit_exposed)
            # Kept, and exposed with the unit: every net around the posts counts.
            around = office_passing_on(lambda net: load(net.subnet("Branch")), unit, exposed=unit_exposed)
            fails_with(around, HeldByFiringError)
            assert tokens(around, "Posts") == [unit], "the failed firing put the unit back"
            sack = tokens(unit, "Sacks")[0]

            def in_scope(unit=unit):
                with NestedNets.subnet_scope(unit, "Branch") as branch:
                    load(branch)

            for reach in (lambda sack=sack: load(sack), in_scope):
                if unit_exposed:
                    reach()
                else:
                    with pytest.raises(EncapsulatedNetError) as refused:
                        reach()
                    assert refused.value.place is None and refused.value.around == f"#{unit.net_id}"
                    assert "Load" in str(refused.value) and "as a whole" in str(refused.value)
            filed = ["Forgery"] if unit_exposed else []
            assert tokens(sack, "Ledger") == tokens(unit.subnet("Branch"), "Ledger") == filed


class TestWhoIsRefusedAndWhoIsFailedForIt:

    def test_a_transition_function_sets_no_knob_of_a_net_inside_the_net_it_holds(self):
        """As it writes no port there: a post a token of the held net carries, and
        the held net's subnet."""
        for reach in (lambda net: tokens(net, "Sacks")[0], lambda net: net.subnet("Branch")):
            unit = holding_nets_inside()
            refusal = fails_with(office_passing_on(
                lambda net, reach=reach: NestedNets.set_param(reach(net), "speed", 9), unit),
                HeldByFiringError).__cause__
            assert refusal.holder == "inside" and "inside a net that the running transition function holds" in str(refusal)
            assert reach(unit).params["speed"] == 1, "nothing was set"

    def test_the_program_is_refused_while_a_transition_function_holds_the_net_and_the_function_is_not_failed_for_it(self):
        """A knob or a load from the program while a transition function holds the
        net would be found as the transition function's own change when it
        returns, so the program is refused, told to wait for the landing, and the
        refusal is the program's alone: the firing lands. Afterwards the program
        has the net again."""
        async def go():
            entered, gate = asyncio.Event(), asyncio.Event()

            async def wait(net):
                entered.set()
                await gate.wait()

            unit = post()
            # Declared exposed, so that once the firing has landed the program loads the
            # post where it rests: an encapsulated office would shield it.
            net = office_passing_on(wait, unit, asynchronous=True, exposed=True)
            firing = asyncio.ensure_future(fire_and_land(net, times=1))
            await asyncio.wait_for(entered.wait(), 5)
            with pytest.raises(HeldByFiringError) as knob:
                NestedNets.set_param(unit, "speed", 9)
            with pytest.raises(HeldByFiringError) as load:
                NetJson.import_marking(unit, {"Ledger": ["Forgery"]})
            assert knob.value.holder == load.value.holder == "other"
            assert load.value.whole_state and not knob.value.whole_state
            assert "a firing holds the net until it lands" in str(knob.value) \
                and "loading replaces the tokens" in str(load.value)
            gate.set()
            await asyncio.wait_for(firing, 5)
            assert tokens(net, "Done") == ["Letter"], "the transition function's firing landed"
            assert unit.params["speed"] == 1 and tokens(unit, "Ledger") == []
            NestedNets.set_param(unit, "speed", 9)
            NetJson.import_marking(unit, {"Ledger": ["Filed"]})
            assert unit.params["speed"] == 9 and tokens(unit, "Ledger") == ["Filed"]
        asyncio.run(go())

    @pytest.mark.parametrize("control", [
        ControlSpec.inject("Inbox", lambda _clicked: "Letter", "Post a letter"),
        ControlSpec.inject("Ledger", lambda _clicked: "Entry", "Add an entry"),
        ControlSpec("speed", "slider", "Speed", lambda value: SetParam("speed", value)),
        ControlSpec.fire("File", "File a letter"),
        ControlSpec.switch("File", "Filing"),
    ], ids=["inject at a port", "inject at its own place", "set a parameter", "fire", "switch"])
    @pytest.mark.parametrize("how", ["apply_control", "by_control"])
    @pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
    def test_the_program_is_refused_a_press_while_a_transition_function_holds_the_net_and_the_function_is_not_failed_for_it(
        self, control, how, strict,
    ):
        """As a knob is: pressed with ``apply_control`` it is
        refused at once; given ``by_control`` and drained, it is refused as a knob's
        command is, raised under ``strict`` and dropped otherwise. Once the firing has
        landed the press lands."""
        async def go():
            entered, gate = asyncio.Event(), asyncio.Event()

            async def wait(net):
                entered.set()
                await gate.wait()

            # A letter waits in the post, which its passive place leaves to the program,
            # so that the press of ``File`` fires once the firing has landed.
            unit = post(steps=True, inbox=("Waiting",))
            net = construct([
                Place("Posts", Net, [unit], nested=True, stepping="passive"),
                Place("Orders", str, ["Letter"]), Place("Done", str),
                Transition(
                    "Use", passing_on(wait, asynchronous=True),
                    inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Posts")],
                    outputs=[Arcs.output("done", "Done"), Arcs.output("unit", "Posts", passes_on="unit")],
                ),
            ])
            firing = asyncio.ensure_future(fire_and_land(net, times=1))
            await asyncio.wait_for(entered.wait(), 5)

            def press() -> int:
                ctx = RunContext(net=unit, inbox=asyncio.Queue(), strict=strict)
                if how == "apply_control":
                    apply_control(ctx, control, 7)
                else:
                    ctx.inbox.put_nowait(by_control(ControlSpec.command(control, 7, ctx.net)))
                return Runner.drain_inbox(ctx)

            before = (tokens(unit, "Inbox"), tokens(unit, "Ledger"), dict(unit.params))
            if how == "apply_control" or strict:
                with pytest.raises(HeldByFiringError) as refused:
                    press()
                assert refused.value.holder == "other" and "Press it again once the firing has landed" in str(
                    refused.value)
            else:
                assert press() == 0, "dropped and logged"
            assert (tokens(unit, "Inbox"), tokens(unit, "Ledger"), dict(unit.params)) == before
            gate.set()
            await asyncio.wait_for(firing, 5)
            assert tokens(net, "Done") == ["Letter"], "the transition function's firing landed"
            assert press() == 1, "the press lands once the firing has"
        asyncio.run(go())


def shred_it(letter: str) -> str:
    return letter


def two_desk_post() -> Net:
    """A post whose letters ``File`` and ``Shred`` take in turn (round robin), each
    into the ledger. It starts with none, so that the office around it, which steps
    its posts first, comes to ``Use``."""
    return construct([
        Place("Inbox", str, port=True),
        Place("Ledger", str),
        Transition("File", file_it, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("ledger", "Ledger")]),
        Transition("Shred", shred_it, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("ledger", "Ledger")]),
    ], params={"speed": 1}, template="Test Post", tie_break="round_robin")


def caught(action):
    """``action``, its refusal caught, as a transition function that tries to carry on would."""
    def attempt(net):
        try:
            action(net)
        except HeldByFiringError:
            pass
    return attempt


def posting_two_then(action):
    """A transition function that posts two letters at the held post's
    ``Inbox``, which its arc reaches, and then awaits ``action`` on the post."""
    async def function(net):
        NestedNets.put(net, "Inbox", ["First", "Second"])
        await action(net)
    return function


def holding_posts_inside() -> Net:
    """``holding_nets_inside`` with posts that have ``File`` of their own."""
    return construct([
        Place("Sacks", Net, [post(steps=True)], nested=True, stepping="passive"),
        SubnetPlace("Branch", post(steps=True)),
    ], exposed=True)


# Each net a transition function reaches through the net it holds: the net itself, a post a
# token of it carries and its subnet.
REACHES = {
    "held": lambda net: net,
    "carried": lambda net: tokens(net, "Sacks")[0],
    "subnet": lambda net: net.subnet("Branch"),
}


class TestWhatElseATransitionFunctionLeavesToTheProgram:
    """A transition function leaves three more things of a net it holds, or of a
    net inside one, to the program and the runner: its events, its tie-break cursor
    and its controls. Each refusal is a ``HeldByFiringError`` that fails the firing
    when the transition function returns, also when the function caught it, as a
    knob's does. A transition function runs no net it took in either driver,
    whatever its ``RunContext`` switches off, and the program's run with switches
    waits for the transition function's firing to land."""

    @pytest.mark.parametrize("reach", REACHES.values(), ids=REACHES)
    def test_a_transition_function_drains_no_events_of_a_net_it_holds_nor_of_one_inside_it(self, reach):
        unit = holding_nets_inside() if reach is not REACHES["held"] else post()
        net = office_passing_on(caught(lambda net: reach(net).drain_events()), unit, record=True)
        refusal = fails_with(net, HeldByFiringError).__cause__
        assert refusal.act == "draining its events" and "the log of the net around it" in str(refusal)

    @pytest.mark.parametrize("reach", REACHES.values(), ids=REACHES)
    @pytest.mark.parametrize("act", ["select", "forget"])
    def test_a_transition_function_moves_no_tie_break_cursor_of_a_net_it_holds_without_firing_it(self, reach, act):
        def move(net):
            net = reach(net)
            if act == "select":
                default_transition_selector(net, list(net.transitions))
            else:
                net.forget_cursors()

        unit = holding_nets_inside() if reach is not REACHES["held"] else two_desk_post()
        reach(unit)._last_pick = 0
        refusal = fails_with(office_passing_on(caught(move), unit), HeldByFiringError).__cause__
        assert "tie-break cursor" in str(refusal) and reach(unit)._last_pick == 0, "the cursor did not move"

    @pytest.mark.parametrize("reach", REACHES.values(), ids=REACHES)
    @pytest.mark.parametrize("control", [
        ControlSpec.inject("Inbox", lambda _clicked: "Letter", "Post a letter"),
        ControlSpec.inject("Ledger", lambda _clicked: "Forgery", "Forge an entry"),
        ControlSpec("speed", "slider", "Speed", lambda value: SetParam("speed", value)),
        ControlSpec.fire("File", "File a letter"),
        ControlSpec.switch("File", "Filing"),
    ], ids=["inject at a port", "inject at its own place", "set a parameter", "fire", "switch"])
    @pytest.mark.parametrize("how", ["apply_control", "by_control"])
    @pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
    def test_a_transition_function_presses_no_control_of_a_net_it_holds_nor_of_one_inside_it(self, reach, control, how, strict):
        """Pressed with ``apply_control``, or given ``by_control`` and drained; at a
        port the arc names too. The program and the viewer keep their presses
        (``TestTheRuntimesCommands``)."""
        def press(net):
            ctx = RunContext(net=reach(net), inbox=asyncio.Queue(), strict=strict)
            if how == "apply_control":
                apply_control(ctx, control, 7)
            else:
                ctx.inbox.put_nowait(by_control(ControlSpec.command(control, 7, ctx.net)))
            Runner.drain_inbox(ctx)

        unit = holding_posts_inside() if reach is not REACHES["held"] else post(steps=True)
        reached = reach(unit)
        net = office_passing_on(caught(press), unit, ("Inbox",))
        refusal = fails_with(net, HeldByFiringError).__cause__
        assert "its controls are pressed by the program and the viewer" in str(refusal)
        assert tokens(reached, "Inbox") == tokens(reached, "Ledger") == [] and reached.params["speed"] == 1

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"])
    def test_both_drivers_refuse_a_transition_function_a_run_of_a_net_it_took(self, mode):
        """A carried net fires on its own turn, so the run is refused, and what the
        transition function posted first does not land."""
        async def drive(net):
            await Runner.run(RunContext(net=net, mode=mode))

        unit = two_desk_post()
        net = office_passing_on(posting_two_then(drive), unit, ("Inbox",), asynchronous=True)
        refusal = fails_with(net, HeldByFiringError).__cause__
        assert refusal.act == "a run" and refusal.holder == "caller" and "fires on its own turn" in str(refusal)
        assert FiringCounts.of_net(unit) == Counts() and tokens(unit, "Inbox") == tokens(unit, "Ledger") == []
        assert tokens(net, "Posts")[0] is unit

    @pytest.mark.parametrize("command", [SwitchOff, SwitchOn], ids=["off", "on"])
    def test_the_program_is_refused_a_switch_of_a_net_a_transition_function_holds(self, command):
        """The net's switches are its one set, a knob: while a transition function
        holds the net the program's switch is refused and the set stays as it was."""
        async def go():
            entered, gate = asyncio.Event(), asyncio.Event()

            async def wait(net):
                entered.set()
                await gate.wait()

            unit = two_desk_post()
            if command is SwitchOn:
                NetOperations.switch_off(unit, "File")
            before = unit.switched_off
            net = office_passing_on(wait, unit, asynchronous=True)
            firing = asyncio.ensure_future(fire_and_land(net))
            await asyncio.wait_for(entered.wait(), 5)
            ctx = RunContext(net=unit, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(command("File"))
            with pytest.raises(HeldByFiringError) as refused:
                Runner.drain_inbox(ctx)
            assert refused.value.holder == "other" and unit.switched_off == before
            gate.set()
            await asyncio.wait_for(firing, 5)
            assert tokens(net, "Done") == ["Letter"], "the transition function is not failed for the program's refusal"
        asyncio.run(go())


# --- the nets inside an encapsulated net -----------------------------------------------------------------


def sorting_office(sacks: Optional[list] = None, branch: Optional[Net] = None, exposed: bool = False,
                   template: Optional[str] = "Test Office") -> Net:
    """A sorting office: ``Desk``, a port; ``Sacks``, a port of nets at rest
    (passive) holding ``sacks``; and ``Branch``, a subnet place holding ``branch``;
    a new post each by default. ``exposed`` declares the office exposed."""
    return construct([
        Place("Desk", str, port=True),
        Place("Sacks", Net, [post()] if sacks is None else sacks, nested=True, stepping="passive",
                      port=True),
        SubnetPlace("Branch", post() if branch is None else branch),
    ], exposed=exposed, template=template)


def inside(net: Net) -> dict:
    """The nets inside a sorting office, by how the program reaches them: the post
    in its first sack and the post of its subnet place."""
    return {"sack": tokens(net, "Sacks")[0], "branch": net.subnet("Branch")}


# How the program writes a port of a net, put or take.
ACTS = {
    "put": lambda net: NestedNets.put(net, "Inbox", ["Letter"]),
    "take": lambda net: NestedNets.take(net, "Inbox"),
}


def carry(sack: Net) -> Net:
    return sack


@petri_net(name="sorting-office", description="An encapsulated office with a post in a sack and one in a subnet place")
def encapsulated_sorting_office() -> Net:
    return sorting_office()


@petri_net(name="exposed-sorting-office", description="The office declared exposed")
def exposed_sorting_office() -> Net:
    return sorting_office(exposed=True)


class Connection:
    """The protocol runner's owner, with ``factory``'s net to load."""

    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.next_id = 0

    async def send(self, method: str, params: Optional[dict] = None) -> dict:
        """The answer to one request, once every launch it made has landed."""
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        [answer] = [line for line in lines if line.get("id") == str(self.next_id)]
        return answer


class TestAnEncapsulatedNetShieldsTheNetsInsideIt:
    """An encapsulated net shields the nets inside it, a subnet or a net a
    token carries, at any depth, from the program and the runner, so that its
    drawing shows every way a token comes in: a write there is refused at a port
    too, its ``around`` the nearest encapsulated net around, unless every net around is
    declared exposed; the inner net's own rule applies on top. A net is inside the
    net whose place the engine last saw it come to rest in, while that place
    still holds it. Transition functions and the engine's own moves are not
    affected."""

    @pytest.mark.parametrize("act", ACTS)
    def test_a_port_of_a_subnet_takes_nothing_through_subnet_scope_or_through_the_subnet(self, act):
        world = sorting_office(branch=post(inbox=("Waiting",)))
        with NestedNets.subnet_scope(world, "Branch") as branch:
            with pytest.raises(EncapsulatedNetError) as scoped:
                ACTS[act](branch)
        with pytest.raises(EncapsulatedNetError) as direct:
            ACTS[act](world.subnet("Branch"))
        for refused in (scoped, direct):
            assert (refused.value.net, refused.value.place, refused.value.act, refused.value.around) == (
                "Test Post", "Inbox", f"a {act}", "Test Office")
        assert tokens(world.subnet("Branch"), "Inbox") == ["Waiting"], "nothing was put or taken"

    @pytest.mark.parametrize("act", ACTS)
    def test_nor_does_a_port_of_a_net_a_token_carries_resting_in_a_port_of_the_encapsulated_net(self, act):
        """``Sacks`` is a port of the office: a token may come to rest there from
        outside, and the net it carries is inside the office all the same."""
        sack = post(inbox=("Waiting",))
        world = sorting_office(sacks=[sack])
        with pytest.raises(EncapsulatedNetError) as refused:
            ACTS[act](sack)
        assert refused.value.around == "Test Office" and tokens(sack, "Inbox") == ["Waiting"]
        assert tokens(world, "Sacks") == [sack]

    @pytest.mark.parametrize("command", [Extend, SetTokens], ids=["Extend", "SetTokens"])
    @pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
    def test_extend_and_set_tokens_on_a_context_of_the_net_inside_are_refused_strict_or_not(self, command, strict):
        world = sorting_office(sacks=[post(inbox=("Waiting",))], branch=post(inbox=("Waiting",)))
        for name, net in inside(world).items():
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
            with pytest.raises(EncapsulatedNetError, match="an Extend|a SetTokens") as refused:
                drained(ctx, command("Inbox", ["Letter"]))
            assert refused.value.around == "Test Office" and tokens(net, "Inbox") == ["Waiting"], name

    @pytest.mark.parametrize("top_exposed, middle_exposed, around", [
        (False, True, "Test Top"), (True, False, "Test Middle"), (False, False, "Test Middle"), (True, True, None),
    ], ids=["encapsulated top, exposed middle", "exposed top, encapsulated middle", "both encapsulated", "both exposed"])
    def test_two_levels_down_every_net_around_must_be_declared_exposed(self, top_exposed, middle_exposed, around):
        """The top carries the middle net in a token, and the middle holds the post
        in a subnet place. A refusal names the nearest encapsulated net around. A port
        pair on the middle is a write at the middle: an encapsulated middle refuses it by
        its own rule, and an exposed one as the nets around it say."""
        bottom = post()
        middle = construct([Place("Hall", str, port=True), SubnetPlace("Branch", bottom)],
                           exposed=middle_exposed, template="Test Middle")
        top = construct([Place("Floors", Net, [middle], nested=True, stepping="passive")],
                        exposed=top_exposed, template="Test Top")
        if around is None:
            NestedNets.put(bottom, "Inbox", ["Letter"])
            NestedNets.put(middle, Port("Branch", "Inbox"), ["By the pair"])
            assert tokens(bottom, "Inbox") == ["Letter", "By the pair"]
        else:
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(bottom, "Inbox", ["Letter"])
            assert refused.value.around == around
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(middle, Port("Branch", "Inbox"), ["By the pair"])
            assert refused.value.around == ("Test Top" if middle_exposed else None)
            assert tokens(bottom, "Inbox") == []
        assert tokens(top, "Floors") == [middle]

    def test_an_exposed_net_around_lets_the_write_land_at_the_port_and_the_inner_nets_own_rule_still_refuses_its_own_place(
            self):
        world = sorting_office(exposed=True)
        for name, net in inside(world).items():
            NestedNets.put(net, "Inbox", ["Letter"])
            assert NestedNets.take(net, "Inbox") == ["Letter"], name
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(net, "Ledger", ["Forgery"])
            error = refused.value
            assert error.around is None and not error.deeper and type(error) is EncapsulatedNetError, name
            assert REMEDY in str(error) and tokens(net, "Ledger") == []

    def test_inside_an_encapsulated_net_the_inner_nets_own_rule_is_judged_first(self):
        """At a place the inner net would refuse anyway, the refusal is its own, and
        says to mark the place as a port or to declare that net exposed."""
        world = sorting_office()
        for name, net in inside(world).items():
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(net, "Ledger", ["Forgery"])
            assert refused.value.around is None and REMEDY in str(refused.value), name

    def test_the_refusal_names_both_nets_and_says_how_to_put_it_right(self):
        world = sorting_office()
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(inside(world)["sack"], "Inbox", ["Letter"])
        error = refused.value
        assert (error.net, error.place, error.act, error.around) == ("Test Post", "Inbox", "a put", "Test Office")
        assert type(error) is EncapsulatedNetError and not error.deeper and isinstance(error, ValueError)
        assert str(error) == (
            "a put at place 'Inbox' of net 'Test Post' is refused: the net is inside net 'Test Office', which is "
            "encapsulated, so from outside 'Test Office' nothing inside it is written. Put the token at a port of "
            "'Test Office' and let one of its transitions carry it in, or declare 'Test Office' exposed."
        )
        unnamed = sorting_office(template=None)
        with pytest.raises(EncapsulatedNetError, match=f"inside net '#{unnamed.net_id}'"):
            NestedNets.put(inside(unnamed)["branch"], "Inbox", ["Letter"])

    def test_a_net_the_program_took_out_of_its_place_is_written_again_and_shielded_once_put_back(self):
        sack = post()
        world = sorting_office(sacks=[sack])
        assert NestedNets.take(world, "Sacks") == [sack], "a port of the office"
        NestedNets.put(sack, "Inbox", ["Letter"])
        NestedNets.put(world, "Sacks", [sack])
        with pytest.raises(EncapsulatedNetError):
            NestedNets.put(sack, "Inbox", ["Another"])
        assert tokens(sack, "Inbox") == ["Letter"]

    def test_a_net_a_firing_moves_to_another_place_of_the_encapsulated_net_is_still_inside_it(self):
        sack = post()
        world = construct([
            Place("Sacks", Net, [sack], nested=True, stepping="passive"),
            Place("Sent", Net, nested=True, stepping="passive"),
            Transition("Send", carry, inputs=[Arcs.take("sack", "Sacks")], outputs=[Arcs.output("sent", "Sent")]),
        ], template="Test Office")
        run(world)
        assert tokens(world, "Sent") == [sack]
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(sack, "Inbox", ["Letter"])
        assert refused.value.around == "Test Office"

    def test_a_net_a_firing_moves_into_another_net_is_judged_by_that_net(self):
        """An exposed depot locks the sack into its encapsulated vault's bay, by the pair, and
        takes it out again: the program writes the sack before and after, and not
        while it rests in the vault."""
        sack = post()
        vault = construct([Place("Bay", Net, nested=True, stepping="passive", port=True)],
                          template="Test Vault")
        depot = construct([
            Place("Sacks", Net, [sack], nested=True, stepping="passive"),
            SubnetPlace("Vault", vault),
            Place("Out", Net, nested=True, stepping="passive"),
            Transition(
                "Lock", carry,
                inputs=[Arcs.take("sack", "Sacks")],
                outputs=[Arcs.output("bay", Port("Vault", "Bay"))],
            ),
            Transition(
                "Unlock", carry,
                inputs=[Arcs.take("sack", Port("Vault", "Bay"))],
                outputs=[Arcs.output("out", "Out")],
            ),
        ], exposed=True)
        NestedNets.put(sack, "Inbox", ["Before"])
        assert run(depot).last_landed == "Lock" and tokens(vault, "Bay") == [sack]
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(sack, "Inbox", ["In the vault"])
        assert refused.value.around == "Test Vault"
        assert run(depot).last_landed == "Unlock" and tokens(depot, "Out") == [sack]
        NestedNets.put(sack, "Inbox", ["After"])
        assert tokens(sack, "Inbox") == ["Before", "After"]

    def test_a_net_in_flight_held_by_a_transition_function_is_shielded_until_the_firing_lands(self):
        """The transition function took the post from the office, so it rests in
        no place; it is inside the office until the firing lands, and inside
        nothing afterwards, the firing having put it nowhere."""
        async def go():
            entered, gate = asyncio.Event(), asyncio.Event()

            async def wait(net):
                entered.set()
                await gate.wait()

            unit = post()
            net = office(Arcs.take("unit", "Posts"), function_doing(wait, False, asynchronous=True),
                           unit)
            firing = asyncio.ensure_future(fire_and_land(net, times=1))
            await asyncio.wait_for(entered.wait(), 5)
            assert tokens(net, "Posts") == [] and unit._held_by_firing
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(unit, "Inbox", ["Letter"])
            assert refused.value.around == f"#{net.net_id}"
            gate.set()
            await asyncio.wait_for(firing, 5)
            assert tokens(net, "Done") == ["Letter"], "the transition function's firing landed"
            NestedNets.put(unit, "Inbox", ["Letter"])
            assert tokens(unit, "Inbox") == ["Letter"]
        asyncio.run(go())

    def test_the_nets_inside_a_deep_copy_and_a_duplicate_are_inside_the_copy(self):
        """And a copy of the inner net alone rests in no place."""
        world = sorting_office(template=None)
        for copy in (deepcopy(world), NestedNets.duplicate(world)):
            for name, net in inside(copy).items():
                assert net is not inside(world)[name]
                with pytest.raises(EncapsulatedNetError) as refused:
                    NestedNets.put(net, "Inbox", ["Letter"])
                assert refused.value.around == f"#{copy.net_id}", name
        loose = deepcopy(inside(world)["sack"])
        NestedNets.put(loose, "Inbox", ["Letter"])
        assert tokens(loose, "Inbox") == ["Letter"] and tokens(inside(world)["sack"], "Inbox") == []

    def test_the_nets_inside_a_net_restored_or_loaded_with_net_json_are_inside_it(self):
        Templates.register("Test Post", post)
        Templates.register("Test Office", sorting_office)
        try:
            saved = NetJson.save(sorting_office(sacks=[post(inbox=("Waiting",))]))
            restored = NetJson.restore(saved)
            loaded = NetJson.load_into(sorting_office(sacks=[], template=None), saved)
            for net, around in ((restored, "Test Office"), (loaded, f"#{loaded.net_id}")):
                sack = inside(net)["sack"]
                assert tokens(sack, "Inbox") == ["Waiting"] and Containment.around(sack) is net
                with pytest.raises(EncapsulatedNetError) as refused:
                    NestedNets.take(sack, "Inbox")
                assert refused.value.around == around
        finally:
            Templates.forget("Test Post")
            Templates.forget("Test Office")

    def test_a_net_cannot_be_put_into_a_places_list_directly(self):
        """Which net a net is inside is noted where tokens get their ids, and a
        place's list is read-only, so there is no gap between the two."""
        sack = post()
        world = sorting_office(sacks=[])
        with pytest.raises(TypeError):
            world.place("Sacks").tokens.append(sack)
        assert tokens(world, "Sacks") == []
        NestedNets.put(sack, "Inbox", ["Letter"])
        assert tokens(sack, "Inbox") == ["Letter"], "inside nothing, the post takes the program's letter"

    def test_a_net_whose_outer_net_is_gone_is_inside_nothing(self):
        """The note on a net names the net around it by its id, and does not keep
        that net alive: once nothing else refers to it, no one can write it, and
        the net that was inside it is inside nothing."""
        sack = post()
        world = sorting_office(sacks=[sack])
        with pytest.raises(EncapsulatedNetError):
            NestedNets.put(sack, "Inbox", ["Letter"])
        del world
        gc.collect()
        NestedNets.put(sack, "Inbox", ["Letter"])
        assert tokens(sack, "Inbox") == ["Letter"]

    def test_the_knobs_of_a_net_inside_stay_with_the_program_and_a_load_into_it_does_not(self):
        """The shield is on tokens. Setting a parameter puts no token anywhere, and
        is the program's on a net inside an encapsulated net as on any net no transition
        function holds. Loading a marking or a saved form writes every place of the net,
        so it is refused as a put is, and lands when the net around is
        declared exposed."""
        loads = {
            "import_marking": lambda net: NetJson.import_marking(net, {"Inbox": ["Loaded"], "Ledger": ["Loaded"]}),
            "the net's own import_marking": lambda net: net.import_marking({"Inbox": ["Loaded"], "Ledger": ["Loaded"]}),
            "load_into": lambda net: NetJson.load_into(net, NetJson.save(post(ledger=("Loaded",)))),
        }
        for how, load in loads.items():
            world = sorting_office()
            for name, net in inside(world).items():
                NestedNets.set_param(net, "speed", 3)
                with pytest.raises(EncapsulatedNetError) as refused:
                    load(net)
                assert refused.value.around == "Test Office" and refused.value.place is None, (how, name)
                assert "loading" in refused.value.act and "'Test Office' as a whole" in str(refused.value)
                assert net.params["speed"] == 3 and tokens(net, "Ledger") == [], (how, name)
            world = sorting_office(exposed=True)
            for name, net in inside(world).items():
                load(net)
                assert tokens(net, "Ledger") == ["Loaded"], (how, name)

    def test_a_transition_function_that_does_not_hold_the_net_is_refused_the_load_as_the_program_is(self):
        sack = post()
        office = sorting_office([sack])

        def meddle(order: str) -> str:
            NetJson.import_marking(sack, {"Ledger": [order]})
            return order

        other = construct([
            Place("Orders", str, ["Letter"]),
            Place("Done", str),
            Transition("Meddle", meddle, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("done", "Done")]),
        ])
        refusal = fails_with(other, EncapsulatedNetError).__cause__
        assert refusal.around == "Test Office" and refusal.place is None
        assert tokens(sack, "Ledger") == [] and tokens(office, "Sacks") == [sack]

    def test_a_transition_function_whose_arc_names_the_port_writes_the_net_it_holds_inside_an_encapsulated_net(self):
        """The office is carried by a token of an encapsulated top, and its ``Use`` fires
        as a deep step of the top: the transition function is governed by its arc's
        reach, not by the nets around, while the program is refused at the same port."""
        unit = post()
        net = office_passing_on(lambda net: NestedNets.put(net, "Inbox", ["From the transition function"]), unit, ("Inbox",))
        top = construct([Place("Offices", Net, [net], nested=True)], template="Test Top")
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(unit, "Inbox", ["From the program"])
        assert refused.value.around == f"#{net.net_id}"
        fired = asyncio.run(fire_one(top))
        assert isinstance(fired, InnerFiring) and fired.transition == "Use"
        assert tokens(unit, "Inbox") == ["From the transition function"] and tokens(net, "Done") == ["Letter"]
        assert tokens(net, "Posts")[0] is unit

    @staticmethod
    def builder(build) -> Net:
        return construct([
            Place("Orders", str, ["Letter"]),
            Place("Built", Net, nested=True, stepping="passive"),
            Transition("Build", build, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("built", "Built")]),
        ])

    def test_a_transition_function_writes_the_ports_of_a_net_it_built_and_inside_it_only_if_it_built_it_exposed(self):
        """A net a transition function builds is inside nothing, so its ports take the
        function's tokens. The nets inside it are inside an encapsulated net unless the
        function built it exposed, and the function is outside that net as the program is.
        Once the firing has put the office into a place, the program is refused there
        too."""
        def build(order: str) -> Net:
            built = sorting_office(exposed=True, template="Exposed Office")
            NestedNets.put(built, "Desk", [order])
            NestedNets.put(inside(built)["sack"], "Inbox", [order])
            with NestedNets.subnet_scope(built, "Branch") as branch:
                NestedNets.put(branch, "Inbox", [order])
            return built

        net = run(self.builder(build))  # kept: a net whose outer net is gone is inside nothing
        [built] = tokens(net, "Built")
        assert tokens(built, "Desk") == ["Letter"]
        for name, inner in inside(built).items():
            assert tokens(inner, "Inbox") == ["Letter"], name
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(inner, "Inbox", ["From the program"])
            assert refused.value.around == f"#{net.net_id}", "the net around the exposed office, which has no template"

        for reach in ("sack", "branch"):
            def build_encapsulated(order: str, reach=reach) -> Net:
                built = sorting_office()
                NestedNets.put(built, "Desk", [order])
                NestedNets.put(inside(built)[reach], "Inbox", [order])
                return built

            refusal = fails_with(self.builder(build_encapsulated), EncapsulatedNetError).__cause__
            assert refusal.around == "Test Office" and refusal.place == "Inbox", reach

    @pytest.mark.parametrize("office_exposed", [False, True], ids=["encapsulated office", "exposed office"])
    def test_a_transition_function_that_reaches_a_net_by_a_closure_is_outside_the_nets_around_it_as_the_program_is(self, office_exposed):
        """No arc handed the transition function the sack, so it holds nothing:
        the office around the sack shields it from the transition function exactly
        as from the program."""
        sack = post()
        office = sorting_office([sack], exposed=office_exposed)  # kept: a net whose outer net is gone is inside nothing

        def meddle(order: str) -> str:
            NestedNets.put(sack, "Inbox", ["From a transition function"])
            return order

        other = construct([
            Place("Orders", str, ["Letter"]),
            Place("Done", str),
            Transition("Meddle", meddle, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("done", "Done")]),
        ])
        if office_exposed:
            run(other)
            assert tokens(sack, "Inbox") == ["From a transition function"]
        else:
            refusal = fails_with(other, EncapsulatedNetError).__cause__
            assert refusal.around == "Test Office" and tokens(sack, "Inbox") == []
        assert tokens(office, "Sacks") == [sack]

    def test_a_net_loaded_by_pickle_is_a_new_net_and_the_nets_inside_it_are_inside_it(self):
        office = sorting_office()
        loaded = pickle.loads(pickle.dumps(office))
        assert loaded.net_id != office.net_id and not loaded._held_by_firing
        for name, net in inside(loaded).items():
            with pytest.raises(EncapsulatedNetError) as refused:
                NestedNets.put(net, "Inbox", ["Letter"])
            assert refused.value.around == "Test Office", name
        del office
        with pytest.raises(EncapsulatedNetError):
            NestedNets.put(inside(loaded)["sack"], "Inbox", ["Letter"])
        NestedNets.put(loaded, "Desk", ["Letter"])
        assert tokens(loaded, "Desk") == ["Letter"]

    def test_a_subnet_place_keeps_its_subnet_for_the_nets_whole_life(self):
        """A subnet cannot be swapped behind the library's back: the subnet place
        refuses it, and the subnet it holds stays shielded."""
        office = sorting_office()
        branch = office.subnet("Branch")
        with pytest.raises(AttributeError, match="'subnet' cannot be set on it"):
            office.place_named("Branch").subnet = post()
        assert office.subnet("Branch") is branch
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(branch, "Inbox", ["Letter"])
        assert refused.value.around == "Test Office"

    def test_the_engines_own_deposit_into_a_subnets_port_lands_in_a_deep_step_too(self):
        """The world, encapsulated, is carried by a token of an encapsulated top; its ``Enter``
        puts the letter into its branch's port by the pair, as a deep step of the
        top."""
        branch = post()
        world = construct([
            Place("Door", str, ["Letter"]),
            SubnetPlace("Branch", branch),
            Transition(
                "Enter", file_it,
                inputs=[Arcs.take("letter", "Door")],
                outputs=[Arcs.output("inbox", Port("Branch", "Inbox"))],
            ),
        ], template="Test World")
        top = construct([Place("Worlds", Net, [world], nested=True)], template="Test Top")
        fired = asyncio.run(fire_one(top))
        assert isinstance(fired, InnerFiring) and fired.transition == "Enter"
        assert tokens(branch, "Inbox") == ["Letter"] and tokens(world, "Door") == []

    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed"])
    def test_the_runners_inject_by_path_and_by_nested_id_lands_only_inside_an_exposed_net(self, exposed):
        """Into the post in a sack and the post in the subnet place, each addressed
        both ways: inside the encapsulated office each answers ``encapsulated_net``, naming the
        office, and nothing is added; inside the exposed one each lands."""
        async def go():
            connection = Connection(exposed_sorting_office if exposed else encapsulated_sorting_office)
            name = "exposed-sorting-office" if exposed else "sorting-office"
            assert "result" in await connection.send("load", {"net": name})
            places = (await connection.send("get_state"))["result"]["marking"]["places"]
            [carried] = places["Sacks"]["tokens"][0]["nets"]
            subnet = places["Branch"]["subnet"]
            for net in (carried, subnet):
                for address in ({"path": net["path"]}, {"nested_id": net["nested_id"]}):
                    answer = await connection.send("inject", {"place": "Inbox", "token": "Letter", **address})
                    if exposed:
                        assert answer["result"]["status"] == "injected", address
                    else:
                        assert answer["error"]["code"] == "encapsulated_net", address
                        assert answer["error"]["message"].startswith(
                            f"an inject at place 'Inbox' of net 'Test Post' (nested_id {net['nested_id']}) is "
                            "refused: the net is inside net 'sorting-office', which is encapsulated")
                state = (await connection.send("get_state", {"nested_id": net["nested_id"]}))["result"]
                assert state["marking"]["places"]["Inbox"]["count"] == (2 if exposed else 0)
        asyncio.run(go())


class Courier(BaseModel):
    """A token that carries a net, its round."""

    name: str
    round: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"round": self.round}


def new_round(courier: Courier, order: str) -> Results:
    """A courier starts a new round: the transition function puts back a new courier,
    carrying a new net, in place of the one it took."""
    return Results(done=order, courier=courier.model_copy(update={"round": post(steps=True, inbox=("Parcel",))}))


def depot() -> Net:
    """An encapsulated depot whose ``Restart`` gives the courier it takes a new round."""
    return construct([
        Place("Couriers", Courier, [Courier(name="Ada", round=post(steps=True))], nested=True),
        Place("Orders", str, ["Restart"], port=True),
        Place("Done", str),
        Transition(
            "Restart", new_round,
            inputs=[Arcs.take("courier", "Couriers"), Arcs.take("order", "Orders")],
            outputs=[Arcs.output("done", "Done"), Arcs.output("courier", "Couriers")],
        ),
    ], record_events=True, template="Test Depot")


@petri_net(name="test-depot", description="A courier whose round a transition function replaces")
def depot_entry() -> Net:
    return depot()


class TestATransitionFunctionReplacesTheNetOfATokenItTook:
    """A transition function that takes a token may put back a new one that carries a
    new net: the net is part of the token, as when a game respawns a character.
    The new token has a new id, and its net is told as a new net, with its own
    ``net_id``, the old id gone from the state, the log and the wire; it is inside the
    place as the old one was, shielded by the encapsulated net around."""

    def test_in_the_engine_the_new_net_has_its_own_id_and_the_old_one_is_gone(self):
        net = depot()
        [before] = net.place_named("Couriers").token_ids
        old = tokens(net, "Couriers")[0].round
        run(net, firings=2)  # Restart, then the new round's File, the round stepped inner first
        [courier] = tokens(net, "Couriers")
        assert courier.name == "Ada" and net.place_named("Couriers").token_ids != [before], "a new token"
        new = courier.round
        assert new is not old and new.net_id != old.net_id
        assert NestedNets.find(net, old.net_id) is None and NestedNets.find(net, new.net_id)[1] is new
        nested = [event for event in net.drain_events() if type(event).__name__ == "Nested"]
        assert [(event.nested_id, type(event.event), event.event.firing, event.event.transition) for event in nested] == [
            (new.net_id, Launched, 1, "File"), (new.net_id, Landed, 1, "File"),
        ], "the new net's one firing, at both its moments"
        assert tokens(new, "Ledger") == ["Parcel"]

    def test_the_new_net_is_shielded_by_the_encapsulated_net_around_it(self):
        net = depot()
        run(net)
        courier = tokens(net, "Couriers")[0]
        assert Containment.around(courier.round) is net
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(courier.round, "Inbox", ["Letter"])
        assert refused.value.around == "Test Depot"

    def test_on_the_wire_the_new_net_has_its_own_nested_id_and_the_old_one_answers_unknown_net(self):
        async def go():
            connection = Connection(depot_entry)
            assert "result" in await connection.send("load", {"net": "test-depot"})

            async def round_of_ada() -> tuple[str, dict]:
                state = (await connection.send("get_state"))["result"]
                [courier] = state["marking"]["places"]["Couriers"]["tokens"]
                [carried] = courier["nets"]
                return courier["id"], carried

            courier, before = await round_of_ada()
            [restarted] = (await connection.send("fire", {"wait": True}))["result"]["firings"]
            assert restarted["transition"] == "Restart" and restarted["status"] == "landed"
            new_courier, after = await round_of_ada()
            assert new_courier != courier and after["nested_id"] != before["nested_id"]
            assert after["path"] == [{"place": "Couriers", "token": new_courier, "net": "round"}]
            assert before["path"] == [{"place": "Couriers", "token": courier, "net": "round"}]
            old = await connection.send("get_state", {"nested_id": before["nested_id"]})
            assert old["error"]["code"] == "unknown_net"
            new = (await connection.send("get_state", {"nested_id": after["nested_id"]}))["result"]
            assert new["marking"]["places"]["Inbox"]["count"] == 1
            [filed] = (await connection.send("fire"))["result"]["firings"]  # inside: answered at its landing
            assert filed["nested_id"] == after["nested_id"] and filed["transition"] == "File"
            assert filed["path"] == after["path"] and filed["status"] == "landed"
        asyncio.run(go())


# --- what the record of the knobs keeps --------------------------------------------------------------------


def file_keeping(letter: str, **knobs) -> str:
    return letter


def post_keeping(params: dict | None = None, kwargs: dict | None = None) -> Net:
    """A post with a ``File`` of its own, with ``params`` among its parameters and
    ``kwargs`` as the constants of ``File``, plain data JSON can hold (``Constants``)."""
    return construct([
        Place("Inbox", str, port=True),
        Place("Ledger", str),
        Transition(
            "File", file_keeping, kwargs=kwargs,
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("ledger", "Ledger")],
        ),
    ], params={"speed": 1, **(params or {})}, template="Test Post")


def post_holding(value: Any) -> Net:
    """A post whose parameter ``knob`` holds ``value``, whatever it is. A parameter is
    declared and set as data that can be saved, but a program can still change a list or a
    dict of one in place, unseen, so the record of the knobs judges any value."""
    unit = post_keeping(params={"knob": None})
    unit.params._values["knob"] = value
    return unit


# Where a knob's value is kept that a transition function holding the post can change: how
# to make a post with it there, and how the transition function reaches it. A transition's
# constants are no such place, being read-only (``TestTheConstantsOfANetItHolds``).
KNOBS = {
    "params": (post_holding, lambda net: net.params["knob"]),
}


def constant_of(net: Net) -> Any:
    """The constant ``knob`` of the post's ``File``, as a transition function holding the post reads it."""
    constants = net.transition_named("File").kwargs
    assert constants is not None
    return constants["knob"]


def held(unit: Net, action) -> Net:
    """The office with ``unit``, whose transition function does ``action`` to the
    post it holds and passes it on."""
    return office_passing_on(action, unit)


class Opaque:
    """No ``==`` of its own: equal to itself alone."""

    def __init__(self):
        self.rate = 3


class EqualityRaises:
    def __eq__(self, other):
        raise RuntimeError("cannot compare")

    __hash__ = object.__hash__


class EqualityVague:
    """An ``==`` whose answer has no truth value, as a numpy array's has not."""

    def __eq__(self, other):
        return self

    def __bool__(self):
        raise ValueError("the truth value is ambiguous")

    __hash__ = object.__hash__


class Tally(list):
    """A subclass of a plain container, which the record keeps as a leaf."""


UNCHANGING = {
    "an object without equality": Opaque,
    "a random.Random": lambda: random.Random(1),
    "NaN": lambda: float("nan"),
    "an object whose equality raises": EqualityRaises,
    "an object whose equality is no bool": EqualityVague,
    "a lock, which cannot be deep-copied": threading.Lock,
    "all of them in plain containers": lambda: {
        "list": [Opaque(), float("nan"), random.Random(1)],
        "set": {EqualityRaises(), EqualityVague(), float("nan")},
        "tuple": (Opaque(), [EqualityVague()], frozenset({EqualityRaises()})),
        EqualityRaises(): {EqualityVague(): [float("nan")]},
    },
}


def ended(action, seconds: float = 30):
    """``action()`` run where a check that never ends cannot hang the suite: what
    it returns, or what it raises raised here."""
    outcome = []

    def attempt():
        try:
            outcome.append((True, action()))
        except BaseException as error:
            outcome.append((False, error))

    worker = threading.Thread(target=attempt, daemon=True)
    worker.start()
    worker.join(seconds)
    assert outcome, f"still running after {seconds} seconds"
    [(returned, value)] = outcome
    if not returned:
        raise value
    return value


class TestTheRecordOfItsKnobs:

    @pytest.mark.parametrize("where", KNOBS)
    @pytest.mark.parametrize("make", UNCHANGING.values(), ids=UNCHANGING)
    def test_a_transition_function_that_changes_nothing_never_fails_whatever_the_values_are(self, where, make):
        keep, _reach = KNOBS[where]
        unit = keep(make())
        net = run(held(unit, lambda net: None))
        assert tokens(net, "Done") == ["Letter"] and not unit._held_by_firing

    @pytest.mark.parametrize("where", KNOBS)
    def test_a_numpy_array_is_no_change_while_it_is_the_same_array(self, where):
        numpy = pytest.importorskip("numpy")
        keep, _reach = KNOBS[where]
        net = run(held(keep({"weights": numpy.zeros(3), "rows": [numpy.ones(2)]}), lambda net: None))
        assert tokens(net, "Done") == ["Letter"]

    def test_an_append_to_a_list_in_its_parameters_is_found(self):
        unit = post_keeping(params={"tags": ["a"]})
        net = office(Arcs.take("unit", "Posts"),
                       function_doing(lambda net: net.params["tags"].append("sneaky"), False), unit)
        failure = fails_with(net, HeldByFiringError)
        assert "a change by a transition function to its parameters" in str(failure.__cause__)
        assert unit.params["tags"] == ["a", "sneaky"], "what the transition function did stays done"

    @pytest.mark.parametrize("where", KNOBS)
    @pytest.mark.parametrize("make, edit", [
        (lambda: [{"limits": [1, 2]}], lambda knob: knob[0]["limits"].append(3)),
        (lambda: {"inner": {"a": 1}}, lambda knob: knob["inner"].update(b=2)),
        (lambda: {"inner": {"a": 1}}, lambda knob: knob["inner"].update(a=2)),
        (lambda: [(1, [2])], lambda knob: knob[0][1].pop()),
        (lambda: ({"a"},), lambda knob: knob[0].add("b")),
        (lambda: [frozenset({1}), [Opaque()]], lambda knob: knob[1].__setitem__(0, Opaque())),
    ], ids=[
        "a list in a dict in a list", "a key put in a dict in a dict", "a value set in a dict in a dict",
        "a list in a tuple in a list", "a set in a tuple", "an item replaced in a list in a list",
    ])
    def test_an_edit_in_place_of_a_plain_container_is_found_at_any_depth(self, where, make, edit):
        keep, reach = KNOBS[where]
        fails_with(held(keep(make()), lambda net: edit(reach(net))), HeldByFiringError)

    def test_a_container_nested_deeper_than_python_recurses_is_kept_whole(self):
        def nest(depth: int) -> tuple[list, list]:
            top = bottom = []
            for _ in range(depth):
                bottom.append([])
                bottom = bottom[0]
            return top, bottom

        top, _bottom = nest(5000)
        run(held(post_holding(top), lambda net: None))
        top, bottom = nest(5000)
        fails_with(held(post_holding(top), lambda net: bottom.append("deep")), HeldByFiringError)

    @pytest.mark.parametrize("where", KNOBS)
    def test_a_value_put_in_place_of_another_is_found_and_an_equal_one_is_not(self, where):
        """Inside a plain container, which a transition function can still change in
        place: the knob itself is set only through the library, so setting it is refused
        at once."""
        keep, reach = KNOBS[where]

        def put(value):
            def act(net):
                reach(net)[0] = value
            return act

        for value in (2, "two", [1, 2, 3], (1, 2), Opaque()):
            fails_with(held(keep([[1, 2]]), put(value)), HeldByFiringError)
        for value in ([1, 2], [1.0, 2]):
            unit = keep([[1, 2]])
            run(held(unit, put(value)))
            assert reach(unit)[0] is value, "an equal value is no change"
        unit = keep([1, 2])
        fails_with(held(unit, lambda net: net.params.__setitem__("knob", 2)), TypeError)
        assert reach(unit) == [1, 2]

    @pytest.mark.parametrize("where", KNOBS)
    def test_a_change_inside_another_object_where_it_lies_goes_unseen_as_inside_a_token(self, where):
        keep, reach = KNOBS[where]

        def edit(knob):
            knob["opaque"].rate = 4
            knob["tally"].append(1)

        unit = keep({"opaque": Opaque(), "tally": Tally()})
        net = run(held(unit, lambda net: edit(reach(net))))
        assert tokens(net, "Done") == ["Letter"] and reach(unit)["opaque"].rate == 4 and reach(unit)["tally"] == [1]

    @pytest.mark.parametrize("where", KNOBS)
    def test_a_container_that_holds_itself_is_kept_round_the_cycle_and_the_check_ends(self, where):
        keep, reach = KNOBS[where]

        def cycle():
            loop, table = [], {}
            loop.append(loop)
            table["self"] = table
            table["loop"] = (loop,)
            return {"table": table, "loop": loop}

        net = ended(lambda: run(held(keep(cycle()), lambda net: None)))
        assert tokens(net, "Done") == ["Letter"]
        ended(lambda: fails_with(held(keep(cycle()), lambda net: reach(net)["loop"].append(1)), HeldByFiringError))


class TestTheConstantsOfANetItHolds:
    """A transition function holding a net reads the constants of its transitions
    read-only, as the program does: an assignment is refused,
    and a list or a dict it reads is a copy of its own."""

    KNOB = {"limits": [{"low": [1, 2]}], "inner": {"a": 1}, "rate": 2}

    def test_a_transition_function_that_reads_them_and_changes_nothing_never_fails(self):
        unit = post_keeping(kwargs={"knob": self.KNOB})
        net = run(held(unit, lambda net: constant_of(net)))
        assert tokens(net, "Done") == ["Letter"] and not unit._held_by_firing
        assert constant_of(unit) == self.KNOB

    @pytest.mark.parametrize("edit", [
        lambda knob: knob["limits"][0]["low"].append(3),
        lambda knob: knob["inner"].update(b=2),
        lambda knob: knob["inner"].update(a=2),
        lambda knob: knob["limits"].__setitem__(0, {}),
        lambda knob: knob.clear(),
    ], ids=[
        "a list in a dict in a list", "a key put in a dict in a dict", "a value set in a dict in a dict",
        "an item replaced in a list", "the dict cleared",
    ])
    def test_an_edit_in_place_at_any_depth_changes_only_the_copy_it_read(self, edit):
        unit = post_keeping(kwargs={"knob": self.KNOB})
        edited: list = []

        def act(net):
            knob = constant_of(net)
            edit(knob)
            edited.append(knob)

        net = run(held(unit, act))
        assert tokens(net, "Done") == ["Letter"], "the firing lands: nothing of the post changed"
        assert edited[0] != self.KNOB, "the transition function's copy took the edit"
        assert constant_of(unit) == self.KNOB

    @pytest.mark.parametrize("value", [2, "two", [1, 2, 3], [1, 2]], ids=["a number", "a string", "a list", "an equal list"])
    def test_a_value_put_in_place_of_another_is_refused_whatever_it_is(self, value):
        unit = post_keeping(kwargs={"knob": [1, 2]})

        def put(net):
            constants = net.transition_named("File").kwargs
            assert constants is not None
            constants["knob"] = value

        failure = fails_with(held(unit, put), TypeError)
        assert "the constants of transition 'File' are read-only once it is built, so 'knob' cannot be set" in str(
            failure.__cause__,
        )
        assert constant_of(unit) == [1, 2] and not unit._held_by_firing


# --- the nets a refusal names ------------------------------------------------------------------------------


# Every form of the refusals that name a net, made as the rule makes them, of the
# post ``net`` and the office ``around`` it.
def forge_the_ledger(net: Net) -> None:
    """Write the private ledger of the post a transition function holds."""
    NestedNets.put(net, "Ledger", ["Forgery"])


def fail_plainly(net: Net) -> None:
    raise ValueError("no refusal")


FORMS = {
    "own place": lambda net, around: _Refusals.encapsulated_net(net, "Ledger", "a put"),
    "port pair": lambda net, around: _Refusals.encapsulated_net(net, Port("Branch", "Inbox"), "a put"),
    "undeclared reach": lambda net, around: _Refusals.undeclared_reach(net, "Inbox", "a put", "Deliver", "post"),
    "deeper": lambda net, around: _Refusals.encapsulated_net(net, "Inbox", "a put", deeper=True),
    "around": lambda net, around: _Refusals.encapsulated_net(net, "Inbox", "a put", around=around),
    "around, a load": lambda net, around: _Refusals.encapsulated_net(net, None, "loading a marking", around=around),
    "held": lambda net, around: _Refusals.held_by_firing(net, "setting parameter 'speed'"),
    "held, a load in flight": lambda net, around: _Refusals.held_by_firing(
        net, "loading a marking", "in_flight", whole_state=True, who="a firing of its transition 'File' is in flight"),
    "held, why": lambda net, around: _Refusals.held_by_firing(net, "pressing control 'x'", "inside", why="it is not."),
    "read only": lambda net, around: _Refusals.read_only("the guard of transition 'File'", net, "a put at place 'Inbox'"),
}


class TestTheNetsARefusalNames:
    """A refusal the library raises keeps the nets its message names, so that the
    protocol runner names them as its requests address them, in the same sentence
    (``_Refusals.words``); so does the ``Failed`` of a firing it
    failed. The library's own message is unchanged: a net by its template, or ``#``
    and its net id."""

    @pytest.mark.parametrize("form", FORMS)
    def test_every_form_says_the_same_with_each_net_named_another_way(self, form):
        world = sorting_office(template=None)
        sack = inside(world)["sack"]
        refusal = FORMS[form](sack, world)
        names = {sack.net_id: "the post", world.net_id: "net 'the office' (nested_id 7)"}
        expected = str(refusal)
        for net in (sack, world):
            label = EncapsulatedNets.label(net)
            expected = expected.replace(f"net {label!r}", names[net.net_id]).replace(repr(label), names[net.net_id])
        assert _Refusals.words(refusal, lambda net, around: (names[net.net_id],) * 2) == expected != str(refusal)
        library = _Refusals.words(refusal, lambda net, around: _Refusals.library_words(EncapsulatedNets.label(net)))
        assert library == str(refusal), "the library's own naming gives its own message"
        named = _Refusals.words(refusal, lambda net, around: (names[net.net_id],) * 2, "an inject")
        assert named.startswith("an inject ")

    def test_a_net_named_again_and_the_net_around_are_told_apart(self):
        """``name`` gives a net as first named and as named again, knowing whether
        it names the net around."""
        world = sorting_office(template=None)
        sack = inside(world)["sack"]
        refusal = FORMS["around, a load"](sack, world)
        assert _Refusals.words(refusal, lambda net, around: (
            "a net that is not loaded", "that net" if around else "the net")) == (
            "loading a marking into a net that is not loaded is refused: the net is inside a net that is not "
            "loaded, which is encapsulated, and loading replaces the tokens of every place of the net, so from outside "
            "that net it is not done. Load that net as a whole, which loads the nets inside it, or declare that "
            "net exposed."
        )

    def test_the_rule_and_a_question_raise_them_keeping_their_nets(self):
        world = sorting_office(template=None)
        sack = inside(world)["sack"]
        by_id = {sack.net_id: "the post", world.net_id: "the office"}

        def names(net: Net, around: bool) -> tuple[str, str]:
            return by_id[net.net_id], by_id[net.net_id]
        with pytest.raises(EncapsulatedNetError) as put:
            NestedNets.put(sack, "Inbox", ["Letter"])
        with pytest.raises(EncapsulatedNetError) as load:
            NetJson.import_marking(sack, {"Inbox": []})
        with pytest.raises(ReadOnlyError) as asked:
            Questions.ask("guard", "File", lambda: NestedNets.put(world, "Desk", ["Letter"]))
        hold = EncapsulatedNets.hold(sack)
        try:
            with pytest.raises(HeldByFiringError) as held:
                NestedNets.set_param(sack, "speed", 2)
        finally:
            EncapsulatedNets.unhold(hold)
        assert f"inside net '#{world.net_id}'" in str(put.value), "the library's own words"
        assert "inside the office, which is encapsulated, so from outside the office" in _Refusals.words(put.value, names)
        assert "into the post is refused: the net is inside the office" in _Refusals.words(load.value, names)
        assert _Refusals.words(asked.value, names).startswith("a put at place 'Desk' on the office is refused")
        assert _Refusals.words(held.value, names).startswith("setting parameter 'speed' on the post is refused")

    def test_a_refusal_the_library_did_not_raise_and_any_other_error_have_no_nets_to_name(self):
        for error in (EncapsulatedNetError("#1", "Ledger", "a put"), ReadOnlyError("a guard", "#1", "a put"),
                      HeldByFiringError("#1", "a load"),
                      UndeclaredReachError("#1", "Inbox", "a put", "Deliver", "post"), ValueError("no net")):
            assert _Refusals.words(error, lambda net, around: ("a net", "it")) is None, error

    def test_the_failed_of_a_firing_a_refusal_failed_keeps_a_twin_of_it(self):
        """A twin made anew, so the event keeps no traceback of the transition
        function; a failure that is no such refusal keeps nothing."""
        unit = post()
        net = office_passing_on(forge_the_ledger, unit, record=True)
        fails_with(net, EncapsulatedNetError)
        failed = the_failure(net.drain_events())
        kept = _Refusals.kept_on(failed)
        assert isinstance(kept, EncapsulatedNetError) and kept.__traceback__ is None
        assert failed.error == f"EncapsulatedNetError: {kept}" and kept.net == "Test Post"
        assert _Refusals.words(kept, lambda net, around: (f"post {net is unit}",) * 2).startswith(
            "a put at place 'Ledger' of post True is refused")
        plain = office_passing_on(fail_plainly, post(), record=True)
        fails_with(plain, ValueError)
        failed = the_failure(plain.drain_events())
        assert _Refusals.kept_on(failed) is None

    def test_the_failed_compares_shows_copies_and_saves_as_before(self):
        """The refusal it keeps is no field: equality, the repr, ``fields``,
        ``asdict``, a copy and a pickle are as for a ``Failed`` built by hand, and a
        net that holds such an event in its log is copied and duplicated, the copy
        holding what a restore tells and not the original's log."""
        unit = post()
        net = office_passing_on(forge_the_ledger, unit, record=True)
        fails_with(net, EncapsulatedNetError)
        copied = deepcopy(net)
        duplicated = NestedNets.duplicate(net)
        failed = the_failure(net.drain_events())
        by_hand = Failed(failed.firing, failed.transition, failed.kind, failed.error, failed.put_back)
        assert failed == by_hand and repr(failed) == repr(by_hand) and hash(failed) == hash(by_hand)
        assert [field.name for field in dataclasses.fields(failed)] == [
            "firing", "transition", "kind", "error", "put_back", "abandoned",
        ]
        assert dataclasses.asdict(failed) == dataclasses.asdict(by_hand)
        for again in (copying.copy(failed), deepcopy(failed), pickle.loads(pickle.dumps(failed))):
            assert again == failed and _Refusals.kept_on(again) is None
        assert dataclasses.replace(failed, error="x").error == "x" and _Refusals.kept_on(failed) is not None
        for other in (copied, duplicated):
            assert not [event for event in other.drain_events() if isinstance(event, (Launched, Failed))]
