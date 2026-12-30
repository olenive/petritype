"""Auto-concurrency, enabled, the enabling degree and waiting for a free token:
declared on a transition and drawn, worked out by the library
(``EnablingDegrees``), kept by the concurrent driver and told on the wire; and the
net's one set of switches, which the runtime's commands and the protocol runner
change and a save keeps."""

import asyncio
import dataclasses
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

import pytest

from petritype import (
    Arcs,
    Counts,
    Enabling,
    ExecutionMode,
    Fire,
    FiringCounts,
    FreeTokenWaiting,
    Guards,
    Key,
    Net,
    NetJson,
    NetOperations,
    NotEnabledError,
    PathStep,
    Place,
    RunContext,
    Runner,
    SwitchOff,
    SubnetPlace,
    SwitchOn,
    Transition,
    TransitionStatuses,
    petri_net,
)
from petritype.core.net_components import Bindings, NestedNets
from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization
from tests.protocol_nets.harbour import ship
from tests.test_runner_owner import Harness, methods, result
from firing_helpers import after_its_turn

construct = NetOperations.build
NOT_ENABLED = Enabling()
WAITING = Enabling(enabled=True, waiting_for_free_token=True)


def degree(n: int) -> Enabling:
    return Enabling(enabled=True, enabling_degree=n)


def keep(x: int) -> int:
    return x


def even(x: int) -> bool:
    return x % 2 == 0


def counted(x: list[int]) -> int:
    return len(x)


def same(x: str) -> str:
    return x


def worker(auto_concurrency: int = 1, tokens=(1, 2, 3, 4, 5), function=keep, **arc) -> Net:
    """``Work`` takes from ``In`` (by ``arc``, one token by default) into ``Out``."""
    return construct([
        Place("In", int, list(tokens), port=True),
        Place("Out", int),
        Transition(
            "Work", function, inputs=[Arcs.take("x", "In", **arc)], outputs=[Arcs.output("out", "Out")],
            auto_concurrency=auto_concurrency,
        ),
    ], exposed=True)


def standing(net: Net, name: str = "Work") -> Enabling:
    return TransitionStatuses.of(net, name).enabling


async def until(condition, timeout: float = 5.0) -> None:
    async def poll():
        while not condition():
            await asyncio.sleep(0.001)
    await asyncio.wait_for(poll(), timeout)


# --- declared ------------------------------------------------------------------------------------


class TestDeclared:

    def test_it_is_1_by_default(self):
        assert Transition("Work", keep).auto_concurrency == 1

    @pytest.mark.parametrize("value", [1, 2, 7])
    def test_a_whole_number_of_at_least_1_is_kept(self, value):
        assert Transition("Work", keep, auto_concurrency=value).auto_concurrency == value

    @pytest.mark.parametrize("value", [0, -1, 1.5, 2.0, True, False, None, "2"])
    def test_anything_else_is_refused_at_build(self, value):
        said = (
            rf"the auto_concurrency of transition 'Work' is {re.escape(repr(value))}; it is a whole number, at least 1: "
            r"the most of its firings that may be reserved, in flight or between tries at once"
        )
        with pytest.raises(ValueError, match=said):
            Transition("Work", keep, auto_concurrency=value)


# --- the enabling degree -----------------------------------------------------------------------------


class TestTheEnablingDegree:

    @pytest.mark.parametrize("auto_concurrency, tokens, expected", [
        (1, 5, degree(1)), (3, 5, degree(3)), (3, 2, degree(2)), (3, 0, NOT_ENABLED),
    ])
    def test_as_many_firings_as_the_tokens_allow_up_to_auto_concurrency(self, auto_concurrency, tokens, expected):
        net = worker(auto_concurrency, range(tokens))
        assert standing(net) == expected
        assert TransitionStatuses.of(net, "Work").enabling.enabled is expected.enabled

    def test_each_firing_counted_sets_aside_what_it_takes(self):
        assert standing(worker(5, range(5), function=counted, list_of=2)) == degree(2), "two pairs of five"
        assert standing(worker(3, range(4), function=counted, list_of="all", at_least=1)) == degree(1), "the first takes all"
        assert standing(worker(3, range(4), filter=None)) == degree(3)

    def test_a_list_of_one_counts_as_one_token(self):
        """The enabling degree reads the arc weight, 1 for a list of one as for one
        token: only what the transition function is handed differs."""
        assert standing(worker(5, range(5), function=counted, list_of=1)) == degree(5)
        assert standing(worker(3, range(2), function=counted, list_of=1)) == degree(2)
        assert standing(worker(3, range(0), function=counted, list_of=1)) == NOT_ENABLED

    def test_a_guard_is_asked_of_each_firing_counted(self):
        net = construct([
            Place("In", int, [1, 2, 3, 4, 6]),
            Place("Out", int),
            Transition("Work", keep, guard=Guards.function(even), inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("out", "Out")], auto_concurrency=5),
        ])
        assert standing(net) == degree(3)

    def test_two_firings_counted_may_read_one_token(self):
        net = construct([
            Place("Orders", str, ["o1", "o2", "o3"]),
            Place("Squads", str, ["only"]),
            Place("Roll", str),
            Transition("Inspect", lambda order, squad: order, inputs=[
                Arcs.take("order", "Orders"), Arcs.read("squad", "Squads"),
            ], outputs=[Arcs.output("entry", "Roll")], auto_concurrency=3),
        ])
        assert standing(net, "Inspect") == degree(3)

    def test_a_pairing_by_same_key_is_searched_again_oldest_first(self):
        @dataclass(frozen=True)
        class Order:
            courier: str

        @dataclass(frozen=True)
        class Courier:
            name: str

        net = construct([
            Place("Orders", Order, [Order("ada"), Order("bob"), Order("ada")],
                  keys={"courier": Key(lambda order: order.courier, kind=str)}),
            Place("Couriers", Courier, [Courier("ada"), Courier("bob")],
                  keys={"name": Key(lambda courier: courier.name, kind=str)}),
            Place("Done", Order),
            Transition("Deliver", lambda order, courier: order, inputs=[
                Arcs.take("order", "Orders"), Arcs.take("courier", "Couriers"),
            ], guard=Guards.same_key(("order", "courier"), ("courier", "name")),
                outputs=[Arcs.output("done", "Done")], auto_concurrency=3),
        ])
        assert standing(net, "Deliver") == degree(2), "Ada's second order has no courier left"

    def test_a_switched_off_transition_is_not_enabled(self):
        net = worker(3)
        NetOperations.switch_off(net, "Work")
        assert standing(net) == NOT_ENABLED

    def test_of_net_tells_every_transition_in_declaration_order(self):
        net = construct([
            Place("In", int, [1, 2]),
            Place("Out", int),
            Transition("B", keep, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")],
                       auto_concurrency=4),
            Transition("A", keep, inputs=[Arcs.take("x", "Out")], outputs=[Arcs.output("out", "In")]),
        ])
        found = {name: status.enabling for name, status in TransitionStatuses.of_net(net).items()}
        assert list(found) == ["B", "A"] and found == {"B": degree(2), "A": NOT_ENABLED}

    @pytest.mark.parametrize("auto_concurrency, tokens, searches", [
        (1, 5, 1), (1, 0, 1), (3, 5, 3), (3, 2, 3),
    ])
    def test_it_costs_one_search_a_firing_counted_and_one_search_at_1(
        self, auto_concurrency, tokens, searches, monkeypatch,
    ):
        net = worker(auto_concurrency, range(tokens))
        calls = []
        search = Bindings.search
        monkeypatch.setattr(Bindings, "search", staticmethod(lambda *a, **k: calls.append(1) or search(*a, **k)))
        standing(net)
        assert len(calls) == searches


# --- firings in flight ---------------------------------------------------------------------------------


class TestFiringsInFlight:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("auto_concurrency", [1, 3])
    async def test_the_concurrent_driver_keeps_up_to_auto_concurrency_in_flight(self, auto_concurrency):
        gate, running, peak = asyncio.Event(), [0], [0]

        async def work(x: int) -> int:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
            await gate.wait()
            running[0] -= 1
            return x

        net = worker(auto_concurrency, function=work)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await until(lambda: running[0] == auto_concurrency)
        await asyncio.sleep(0.01)
        assert FiringCounts.in_flight(net, "Work") == running[0] == auto_concurrency
        assert net.in_flight == {"Work"}, "in flight while any firing of it is"
        assert standing(net) == NOT_ENABLED, "as many in flight as its auto-concurrency allows"
        gate.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.quiesced and peak[0] == auto_concurrency
        assert sorted(net.place_named("Out").tokens) == [1, 2, 3, 4, 5]
        assert FiringCounts.of_transition(net, "Work") == Counts(reserved=5, launched=5, landed=5)

    @pytest.mark.asyncio
    async def test_a_firing_in_flight_uses_up_one_of_auto_concurrency(self):
        gate, started = asyncio.Event(), asyncio.Event()

        async def work(x: int) -> int:
            started.set()
            await gate.wait()
            return x

        net = worker(3, function=work)
        run = asyncio.ensure_future(
            Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=1),
        )
        await asyncio.wait_for(started.wait(), 5)
        assert standing(net) == degree(2), "one of three in flight, four tokens left"
        gate.set()
        await asyncio.wait_for(run, 5)
        assert standing(net) == degree(3)

    @pytest.mark.asyncio
    async def test_two_firings_in_flight_read_one_token(self):
        gate, squads = asyncio.Event(), []

        async def inspect(order: str, squad: str) -> str:
            squads.append(squad)
            await gate.wait()
            return f"{order} {squad}"

        net = construct([
            Place("Orders", str, ["o1", "o2"]),
            Place("Squads", str, ["only"]),
            Place("Roll", str),
            Transition("Inspect", inspect, inputs=[Arcs.take("order", "Orders"), Arcs.read("squad", "Squads")],
                       outputs=[Arcs.output("entry", "Roll")], auto_concurrency=2),
        ])
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await until(lambda: len(squads) == 2)
        assert squads == ["only", "only"] and len(net._reading) == 2
        gate.set()
        await asyncio.wait_for(run, 5)
        assert sorted(net.place_named("Roll").tokens) == ["o1 only", "o2 only"]
        assert net.place_named("Squads").tokens == ["only"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("auto_concurrency", [1, 2])
    async def test_a_fire_beside_a_firing_in_flight_launches_while_auto_concurrency_allows(self, auto_concurrency):
        """A ``Fire`` is launched beside the run's firing while auto-concurrency
        allows, and the run lands it with its own, in launch order; with as many in
        flight as it allows it is refused, ``NotEnabledError`` saying why."""
        hold, started = threading.Event(), threading.Event()

        def work(x: int) -> int:
            if x == 1:
                started.set()
                hold.wait(5)
            return x

        net = worker(auto_concurrency, function=work)
        run = asyncio.ensure_future(
            Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=1),
        )
        await until(started.is_set)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Fire("Work"))
        if auto_concurrency == 1:
            with pytest.raises(NotEnabledError, match="its auto-concurrency, 1, is reached"):
                Runner.drain_inbox(ctx)
        else:
            assert Runner.drain_inbox(ctx) == 1
        assert FiringCounts.in_flight(net, "Work") == auto_concurrency
        assert net.place_named("Out").tokens == [], "nothing lands within the input step"
        hold.set()
        # The loop is held until every call has returned, so the run's next round lands them
        # all, in launch order. Let go at once, the run could land the second call, which
        # returns first, before the system has given the first call's thread its turn.
        deadline = time.monotonic() + 5.0
        while any(flight.done is None for flight in net._live.values()):
            assert time.monotonic() < deadline, "a transition function never returned"
            time.sleep(0.001)
        await asyncio.wait_for(run, 5)
        assert net.place_named("Out").tokens == [1, 2][:auto_concurrency]


# --- waiting for a free token ------------------------------------------------------------------------


def reader_and_taker(look) -> Net:
    """``Look`` (first declared) reads the front token of ``P``; ``Take``, with an
    auto-concurrency of 2, takes one."""
    return construct([
        Place("P", str, ["a"]),
        Place("G", int, [1]),
        Place("Log", str),
        Place("Gone", str),
        Transition("Look", look,
                   inputs=[Arcs.read("box", "P"), Arcs.take("_g", "G")], outputs=[Arcs.output("log", "Log")]),
        Transition("Take", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("out", "Gone")],
                   auto_concurrency=2),
    ], exposed=True)


class TestWaitingForAFreeToken:

    @pytest.mark.asyncio
    async def test_a_taker_that_fits_only_tokens_being_read_is_enabled_with_degree_0(self):
        gate, started = asyncio.Event(), asyncio.Event()

        async def look(box: str, _g: int) -> str:
            started.set()
            await gate.wait()
            return box

        net = reader_and_taker(look)
        assert standing(net, "Take") == degree(1)
        run = asyncio.ensure_future(
            Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=1),
        )
        await asyncio.wait_for(started.wait(), 5)
        assert standing(net, "Take") == WAITING
        place_nodes, incoming, read = NetOperations.maps(net)
        take = net.transitions[1]
        assert TransitionStatuses.of(net, take.name).enabling.enabled, "a token being read is in its place"
        NestedNets.put(net, "P", ["b"])
        assert standing(net, "Take") == degree(1), "a free token counts, the one being read does not"
        gate.set()
        await asyncio.wait_for(run, 5)
        assert standing(net, "Take") == degree(2)

    @pytest.mark.asyncio
    async def test_nothing_launches_a_transition_waiting_for_free_token(self):
        gate, started = asyncio.Event(), asyncio.Event()

        async def look(box: str, _g: int) -> str:
            started.set()
            await gate.wait()
            return box

        net = reader_and_taker(look)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.sleep(0.01)
        assert FiringCounts.of_transition(net, "Take") == Counts() and standing(net, "Take") == WAITING
        gate.set()
        await asyncio.wait_for(run, 5)
        assert net.place_named("Gone").tokens == ["a"], "once the reader landed"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inside", ["subnet place", "token"])
    async def test_a_token_is_in_use_while_a_net_inside_its_net_has_a_firing_in_flight(self, inside):
        """The post a token carries holds the clerk two levels down, as the subnet of
        its subnet place ``Desk`` or in a token of its place ``Clerks``. While the
        program's firing of the clerk's ``File`` is in flight, ``Grab``, which takes the
        post, waits for a free token: nothing launches it, and the words say why. A run
        waits for ``File``, lands it, and then ``Grab`` takes the post (since
        2026-12-14; the run ended there, saying why)."""
        filing, release = asyncio.Event(), asyncio.Event()

        async def file(letter: str) -> str:
            filing.set()
            await release.wait()
            return letter

        clerk = construct([
            Place("Inbox", str, ["x"], port=True), Place("Ledger", str),
            Transition("File", file, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("ledger", "Ledger")]),
        ], exposed=True)
        holding = SubnetPlace("Desk", clerk) if inside == "subnet place" else Place(
            "Clerks", Net, [clerk], nested=True, autonomous=False,
        )
        post = construct([holding], exposed=True)
        outer = construct([
            Place("Posts", Net, [post], nested=True, autonomous=False),
            Place("Grabbed", Net, nested=True, autonomous=False),
            Transition("Grab", lambda post: post, inputs=[Arcs.take("post", "Posts")],
                       outputs=[Arcs.output("grabbed", "Grabbed")]),
        ], exposed=True)
        assert standing(outer, "Grab") == degree(1)
        filed = await NetOperations.fire(clerk, "File")
        await asyncio.wait_for(filing.wait(), 5)
        assert standing(outer, "Grab") == WAITING
        assert await NetOperations.fire(outer) is None, "nothing launches it"
        found = NetOperations.waiting(outer)
        assert isinstance(found, FreeTokenWaiting) and found.words == (
            f"transition 'Grab' waits for a free token: a firing of transition 'File' is in flight in net "
            f"'#{clerk.net_id}', a net inside net '#{post.net_id}', which a token it would take at place 'Posts' "
            f"carries, until it lands, and a token whose net, at any depth, has a firing in flight is taken only by "
            f"an arc that only passes its tokens on, of a transition that has one try and does not wait for its "
            f"launch. Fire it again once that firing has landed"
        )
        down = PathStep("Desk") if inside == "subnet place" else PathStep(
            "Clerks", post.place_named("Clerks").token_ids[0], "",
        )
        assert found.holder.path == (PathStep("Posts", outer.place_named("Posts").token_ids[0], ""), down)
        assert (found.holder.firing, found.holder.state) == (filed.id, "in_flight")
        run = asyncio.ensure_future(Runner.run(RunContext(net=outer)))
        for _ in range(20):
            await asyncio.sleep(0)
        assert not run.done() and outer.place_named("Posts").tokens == [post], "the run waits for File"
        release.set()
        summary = await asyncio.wait_for(run, 5)
        assert filed is not None and filed.outcome is not None and filed.outcome.landed
        assert summary.quiesced is True and summary.counts == Counts(reserved=1, launched=1, landed=2)
        assert outer.place_named("Grabbed").tokens == [post]


# --- the net's one set of switches -------------------------------------------------------------------


class TestOneSetOfSwitches:

    def test_a_run_context_keeps_no_switches(self):
        assert "switched_off" not in {field.name for field in dataclasses.fields(RunContext)}

    def test_the_runtimes_commands_switch_the_net_and_a_save_keeps_it(self):
        net = worker()
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(SwitchOff("Work"))
        Runner.drain_inbox(ctx)
        assert net.switched_off == {"Work"} and standing(net) == NOT_ENABLED
        assert NetJson.save(net)["switched_on"] == {"Work": False}
        summary = asyncio.run(Runner.run(RunContext(net=net)))
        assert summary.counts == Counts(), "another context runs the net with its switches"
        ctx.inbox.put_nowait(SwitchOn("Work"))
        Runner.drain_inbox(ctx)
        assert net.switched_off == set() and NetJson.save(net)["switched_on"] == {"Work": True}

    @pytest.mark.asyncio
    async def test_the_protocol_runners_switch_is_the_nets(self):
        harness = Harness(served)
        await harness.loaded("roll")
        await harness.send("switch_off", {"transition": "Check"})
        net = harness.owner._loaded.outer.net
        assert net.switched_off == {"Check"}
        state = result(await harness.send("get_state"))["transitions"]["Check"]
        assert (state["switched_on"], state["enabled"], state["enabling_degree"]) == (False, False, 0)
        await harness.send("switch_on", {"transition": "Check"})
        assert net.switched_off == set()


# --- on the wire -------------------------------------------------------------------------------------


@petri_net(name="dry dock")
def dry_dock() -> Net:
    """``harbour``'s ship, which ``Sell`` takes and passes on nowhere."""
    return NetOperations.build([
        Place("Quay", Net, [ship()], nested=True), Place("Sold", int),
        Transition("Sell", lambda ship: 1, inputs=[Arcs.take("ship", "Quay", cancels_reserved=True)],
                   outputs=[Arcs.output("price", "Sold")]),
    ])


def told(degree: int, waiting: bool = False, *, firable: bool, outranked_by: Optional[dict] = None) -> dict:
    entry = {"enabling_degree": degree, "waiting_for_free_token": waiting, "firable": firable,
             "waiting_for_thread": False}
    return entry if outranked_by is None else {**entry, "outranked_by": outranked_by}


CHECK = {"transition": "Check", "priority": 1.0}


@petri_net(name="roll", description="Checks read the squad that a dismissal takes")
def served() -> Net:
    """``Dismiss``, declared first, takes the squad that ``Check`` (auto-concurrency
    2) reads. ``Check``'s priority, 1, holds ``Dismiss`` back while ``Check`` is firable
    or in flight."""
    return construct([
        Place("Squads", str, ["only"]),
        Place("Checks", str, port=True),
        Place("Dismissals", str, port=True),
        Place("Roll", str),
        Transition("Dismiss", lambda order, squad: f"{order} {squad}",
                   inputs=[Arcs.take("order", "Dismissals"), Arcs.take("squad", "Squads")],
                   outputs=[Arcs.output("entry", "Roll")]),
        Transition("Check", lambda checker, squad: f"{checker} {squad}", priority=1,
                   inputs=[Arcs.take("checker", "Checks"), Arcs.read("squad", "Squads")],
                   outputs=[Arcs.output("entry", "Roll")], auto_concurrency=2),
    ])


class TestOnTheWire:

    @pytest.mark.asyncio
    async def test_the_topology_and_the_state_carry_it(self):
        harness = Harness(served)
        await harness.loaded("roll")
        state = result(await harness.send("get_state"))
        assert [(t["name"], t["auto_concurrency"]) for t in state["topology"]["transitions"]] == [
            ("Dismiss", 1), ("Check", 2),
        ]
        for name in ("Dismiss", "Check"):
            transition = state["transitions"][name]
            assert (
                transition["enabled"], transition["enabling_degree"], transition["waiting_for_free_token"],
                transition["firable"],
            ) == (False, 0, False, False)

    @pytest.mark.asyncio
    async def test_enabled_tells_only_what_changed_in_declaration_order(self):
        harness = Harness(served)
        await harness.loaded("roll")
        lines = await harness.send("inject", {"place": "Checks", "token": "Cy"})
        assert [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"] == [
            {"Check": told(1, firable=True)},
        ]
        lines = await harness.send("inject", {"place": "Checks", "token": "Di"})
        assert [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"] == [
            {"Check": told(2, firable=True)},
        ]
        lines = await harness.send("inject", {"place": "Dismissals", "token": "Go"})
        assert [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"] == [
            {"Dismiss": told(1, firable=False, outranked_by=CHECK)},
        ], "enabled, and held back by Check"
        state = result(await harness.send("get_state"))["transitions"]
        assert (state["Check"]["enabling_degree"], state["Dismiss"]["enabling_degree"]) == (2, 1)
        assert (state["Check"]["firable"], state["Dismiss"]["firable"]) == (True, False)

        # Check, launched, reads the squad Dismiss would take: Dismiss waits for it.
        lines = await harness.send("fire", land=False)
        assert methods(lines) == ["launched", "enabled", "result"]
        enabled = lines[1]["params"]["transitions"]
        assert enabled == {"Dismiss": told(0, True, firable=False, outranked_by=CHECK), "Check": told(1, firable=True)}
        assert list(enabled) == ["Dismiss", "Check"], "in the order the net declares them"

        # Landed: Dismiss is free again, still held back; Check is as it was, so not told.
        lines = await harness.land(again=False)
        assert methods(lines) == ["landed", "enabled"]
        assert lines[1]["params"]["transitions"] == {"Dismiss": told(1, firable=False, outranked_by=CHECK)}

        # The last check: Check stops being enabled, told with degree 0, not waiting, not
        # firable; its firing in flight holds Dismiss back until it lands.
        lines = await harness.send("fire", {"wait": True})
        assert [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"] == [
            {"Dismiss": told(0, True, firable=False, outranked_by={**CHECK, "firing": 2}),
             "Check": told(0, firable=False)},
            {"Dismiss": told(1, firable=True)},
        ]
        lines = await harness.send("inject", {"place": "Roll", "token": "nothing changes"})
        assert "enabled" not in methods(lines), "no transition's degree moved"

    @pytest.mark.asyncio
    async def test_the_outer_net_is_told_while_a_net_inside_a_carried_net_fires(self):
        """In ``dry_dock``, ``Settle`` fires in the subnet place ``Hold`` of the ship that
        ``Sell``, which puts it back in no place, would take: the dock's ``enabled`` tells ``Sell`` waiting for a free
        token at the launch and free again at the landing, as at ``Stow``, one level up.
        ``Settle`` waits for its launch: the deep step reserves it, which leaves the ship at
        rest and the dock's ``enabled`` as it was, and a ``launch`` by nested id launches it."""
        harness = Harness(dry_dock)
        await harness.loaded("dry dock")
        dock = harness.owner._loaded.outer.net

        def told_outside(lines) -> list[dict]:
            return [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"]

        def inside(lines, method) -> list[dict]:
            return [line["params"] for line in lines
                    if line.get("method") == "nested" and line["params"]["event"]["method"] == method]

        after_its_turn(dock)  # so that the ship has this turn, and the next
        assert told_outside(await harness.send("fire", {"wait": True})) == [
            {"Sell": told(0, True, firable=True)}, {"Sell": told(1, firable=True)},
        ], "Stow"
        after_its_turn(dock)
        lines = await harness.send("fire")
        [reserved] = inside(lines, "reserved")
        assert reserved["event"]["params"]["transition"] == "Settle"
        assert told_outside(lines) == [], "a reservation leaves the ship at rest"
        lines = await harness.send("launch", {"transition": "Settle", "nested_id": reserved["nested_id"]}, land=False)
        assert [line["event"]["params"]["transition"] for line in inside(lines, "launched")] == ["Settle"]
        assert told_outside(lines) == [{"Sell": told(0, True, firable=True)}]
        assert told_outside(await harness.land()) == [{"Sell": told(1, firable=True)}]


# --- drawn ---------------------------------------------------------------------------------------------


def drawn(auto_concurrency: int, guarded: bool = True) -> Transition:
    return Transition("Load", keep, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")],
                      guard=Guards.function(even) if guarded else None, auto_concurrency=auto_concurrency)


class TestDrawn:

    def test_above_1_it_is_a_row_straight_after_the_name(self):
        assert NodeLabel.default_transition(drawn(3)) == "Load\n×3\n[even]\n(keep)"
        assert NodeLabel.default_transition(drawn(3, guarded=False)) == "Load\n×3\n(keep)"

    def test_at_1_nothing_is_drawn(self):
        assert NodeLabel.default_transition(drawn(1)) == "Load\n[even]\n(keep)"

    def test_the_tooltip_says_what_each_row_is(self):
        assert NodeLabel.transition_tooltip(drawn(3)) == (
            "Load: the transition's name\\n"
            "×3: auto-concurrency, up to 3 firings reserved, in flight or between tries at once\\n"
            "[even]: guard, which must pass for the transition to be enabled\\n"
            "(keep): the function the transition runs"
        )
        assert NodeLabel.transition_tooltip(drawn(1, guarded=False)) == (
            "Load: the transition's name\\n(keep): the function the transition runs"
        )

    @pytest.mark.parametrize("auto_concurrency", [1, 3])
    @pytest.mark.parametrize("guarded", [True, False])
    def test_every_row_of_the_box_has_a_line_in_the_boxs_order(self, auto_concurrency, guarded):
        transition = drawn(auto_concurrency, guarded)
        rows = NodeLabel.default_transition(transition).split("\n")
        lines = NodeLabel.transition_tooltip(transition).split("\\n")
        assert len(lines) == len(rows)
        assert all(line.startswith(f"{row}: ") for row, line in zip(rows, lines)), (rows, lines)

    def test_both_drawings_carry_the_tooltip(self):
        transition = drawn(2)
        net = construct([Place("In", int), Place("Out", int), transition])
        node_attrs, _edge_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        expected = NodeLabel.transition_tooltip(transition)
        assert node_attrs(transition)["tooltip"] == expected
        assert SimpleGraphvizVisualization.flow_node_attr_fn(transition)["tooltip"] == expected
