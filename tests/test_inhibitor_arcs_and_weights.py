"""Inhibitor arcs, arc weights and leasts.

An inhibitor arc enables its transition only while fewer than its ``count``
tokens that its filter accepts are in its place; it hands the transition
function nothing, holds nothing and takes nothing. A weight, ``list_of=n``,
hands the transition function that many tokens, the oldest its filter
accepts, as a list. A reset or survey arc takes or reads every token its
filter accepts, and its least counts those. Each holds in every execution
mode, and the runner's ``enabled`` agrees."""

from unittest.mock import ANY
import asyncio
import dataclasses
import re

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Counts, FiringCounts, Guards, InputArc, Net, NetCheck, NetOperations, Place, Transition, petri_net,
)
from petritype.core.events import Added, ArcToken, Failed, Landed, Launched, LaunchedToken, Port
from petritype.core.filters import Filter, Filters
from petritype.core.net_components import (
    FiringTokenIds,
    HeldTokens,
    NestedNets,
    SubnetPlace,
    TokenIds,
    TransitionFailedError,
    _KeptKeys,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runner.translate import Topologies
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner
from firing_helpers import fire_and_land, land_in_flight


class Order(BaseModel):
    dish: str
    priority: str


URGENT = Filters.equal("priority", "urgent")
ROUTINE = Filters.equal("priority", "routine")


def order(dish: str, priority: str = "routine") -> Order:
    return Order(dish=dish, priority=priority)


def run(coroutine):
    return asyncio.run(coroutine)


def fire_all(net: Net, limit: int | None = None) -> int:
    """How many firings until the net quiesces, or ``limit``."""
    fired = run(fire_and_land(net, times=limit))
    return fired


def enabled(net: Net, name: str) -> bool:
    places, incoming, read = NetOperations.maps(net)
    return NetCheck.transition_is_enabled(net.transition_named(name), net, incoming, places, read)


def tokens(net: Net, place) -> list:
    return list(net.place_named(place).tokens)


def timeless(events: list) -> list:
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [dataclasses.replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


def serve(order: Order) -> str:
    return order.dish


def kitchen(*orders: Order, count: int = 2, inhibitor_filter: Filter | None = URGENT, **settings) -> Net:
    """``Serve`` takes a routine order while fewer than ``count`` urgent orders wait."""
    return NetOperations.build([
        Place("Orders", Order, list(orders), keys=("priority",)),
        Place("Served", str),
        Transition(
            "Serve", serve,
            inputs=[
                Arcs.take("order", "Orders", filter=ROUTINE),
                Arcs.inhibit("urgent", "Orders", count=count, filter=inhibitor_filter),
            ],
            outputs=[Arcs.output("served", "Served")],
        ),
    ], **settings)


def gate(*nodes, signs=(), jobs=("job",), exposed=False) -> Net:
    """``Work`` takes a job while no sign is in ``Signs``."""
    return NetOperations.build([
        Place("Jobs", str, list(jobs)),
        Place("Signs", str, list(signs)),
        Place("Done", str),
        Transition(
            "Work", lambda job: job,
            inputs=[Arcs.take("job", "Jobs"), Arcs.inhibit("sign", "Signs")],
            outputs=[Arcs.output("done", "Done")],
        ),
        *nodes,
    ], exposed=exposed)


# --- what an inhibitor arc declares ------------------------------------------------------------------


class TestDeclaringAnInhibitorArc:

    def test_it_declares_a_name_a_place_a_count_and_a_filter(self):
        arc = Arcs.inhibit("urgent", "Orders", count=2, filter=URGENT)
        assert (arc.name, arc.place, arc.does, arc.count, arc.at_least, arc.reaches) == (
            "urgent", "Orders", "inhibit", 2, 0, (),
        )
        assert arc.filter == URGENT
        assert Arcs.inhibit("sign", "Signs").count == 1, "by default while there is none"
        assert Arcs.inhibit("lobby", Port("Level", "Lobby")).place == Port("Level", "Lobby")

    @pytest.mark.parametrize("make, match", [
        (lambda: Arcs.inhibit("x", "In", count="all"),  # type: ignore[arg-type]
         'count="all"; an inhibitor arc holds its transition back once count tokens are in its place: declare a '
         'number, count=1 for while there is none'),
        (lambda: Arcs.inhibit("x", "In", count=0), "count 0; .* its count is 1 or more: declare count=1"),
        (lambda: Arcs.inhibit("x", "In", count=-2), "count -2; .* declare count=1"),
        (lambda: InputArc(name="x", place="In", does="inhibit", at_least=2),
         "at_least=2; an inhibitor arc has no least. Its count says how many tokens hold its transition back: "
         "declare count=2"),
        (lambda: InputArc(name="x", place="In", does="inhibit", reaches=("Door",)),
         r"reaches \['Door'\]; an inhibitor arc hands the transition function nothing, so it reaches no port. Leave reaches out"),
        (lambda: InputArc(name="x", place="In", does="inhibit", list_of=2),
         "list_of=2; an inhibitor arc hands the transition function nothing. Its count says how many tokens hold its "
         "transition back: declare count=n"),
    ], ids=["count all", "count 0", "count below 0", "a least", "a reach", "a list"])
    def test_what_it_refuses_says_what_to_write_instead(self, make, match):
        with pytest.raises(ValueError) as refused:
            make()
        assert "inhibitor input arc 'x' on 'In'" in str(refused.value)
        assert re.search(match, str(refused.value)), str(refused.value)

    def test_a_transition_function_with_an_argument_by_its_name_is_refused(self):
        def function(order: Order, urgent: Order) -> str:
            return order.dish

        with pytest.raises(TypeError, match=(
            "inhibitor arc 'urgent' from place 'Orders' to transition 'Serve': the transition function has an argument "
            "'urgent', but an inhibitor arc hands it nothing and its name is no argument. Name the arc otherwise, or "
            "take or read the place for a token"
        )):
            NetOperations.build([
                Place("Orders", Order, keys=("priority",)),
                Transition("Serve", function, inputs=[
                    Arcs.take("order", "Orders", filter=ROUTINE), Arcs.inhibit("urgent", "Orders", filter=URGENT),
                ]),
            ])

    def test_a_transition_function_that_takes_any_keyword_is_handed_nothing_by_it(self):
        seen = []

        def function(order: Order, **rest) -> str:
            seen.append(rest)
            return order.dish

        net = NetOperations.build([
            Place("Orders", Order, [order("toast")], keys=("priority",)),
            Place("Served", str),
            Transition("Serve", function, inputs=[Arcs.take("order", "Orders"), Arcs.inhibit("urgent", "Orders", count=2)],
                       outputs=[Arcs.output("served", "Served")]),
        ])
        assert fire_all(net) == 1 and seen == [{}]

    def test_it_is_named_like_any_input(self):
        with pytest.raises(ValueError, match="input arc 'urgent' of transition 'Serve' is named as the net parameter"):
            kitchen(params={"urgent": 1})
        with pytest.raises(ValueError, match="transition 'T' has two input arcs named 'x'"):
            Transition("T", lambda x: x, inputs=[Arcs.take("x", "In"), Arcs.inhibit("x", "In")])


class TestSharingAPlace:

    def test_it_shares_a_place_with_any_arc_of_its_transition(self):
        def look(call: str, unit: str) -> str:
            return unit

        def every(call: str, units: list[str]) -> str:
            return call

        for second, function in (
            (Arcs.read("unit", "Units"), look),
            (Arcs.read("unit", "Units", filter=Filters.function(lambda unit: True, name="every")), look),
            (Arcs.read("units", "Units", list_of="all"), every),
            (Arcs.take("units", "Units", list_of="all"), every),
            (Arcs.take("unit", "Units"), look),
        ):
            net = NetOperations.build([
                Place("Calls", str, ["c"]), Place("Units", str, ["u"]), Place("Out", str),
                Transition("T", function, inputs=[Arcs.take("call", "Calls"), second, Arcs.inhibit("crowd", "Units", count=2)],
                           outputs=[Arcs.output("out", "Out")]),
            ])
            assert enabled(net, "T"), second

    @pytest.mark.parametrize("count, fires", [(2, False), (3, True)])
    def test_it_counts_the_tokens_a_read_and_a_take_on_its_place_would_have(self, count, fires):
        """A read arc and an arc that take share its place, each with a token of
        its own, and it counts both before the firing."""
        def function(call: str, unit: str, again: str) -> str:
            return f"{unit} {again}"

        net = NetOperations.build([
            Place("Calls", str, ["c"]), Place("Units", str, ["u1", "u2"]), Place("Out", str),
            Transition("T", function, inputs=[
                Arcs.take("call", "Calls"), Arcs.read("unit", "Units"), Arcs.take("again", "Units"),
                Arcs.inhibit("crowd", "Units", count=count),
            ], outputs=[Arcs.output("out", "Out")]),
        ])
        assert enabled(net, "T") is fires
        if fires:
            assert fire_all(net) == 1
            assert net.place_named("Out").tokens == ["u1 u2"] and net.place_named("Units").tokens == ["u1"]

    def test_it_shares_a_place_with_either_arc_same_key_pairs(self):
        def pair(order: Order, plate: Order) -> str:
            return plate.dish

        net = NetOperations.build([
            Place("Orders", Order, [order("toast")], keys=("dish", "priority")),
            Place("Plates", Order, [order("toast")], keys=("dish",)),
            Place("Out", str),
            Transition("Pair", pair, guard=Guards.same_key(("order", "dish"), ("plate", "dish")), inputs=[
                Arcs.take("order", "Orders"), Arcs.take("plate", "Plates"),
                Arcs.inhibit("queue", "Orders", count=2), Arcs.inhibit("stack", "Plates", count=2),
            ], outputs=[Arcs.output("out", "Out")]),
        ])
        assert fire_all(net) == 1 and tokens(net, "Out") == ["toast"]

    @pytest.mark.parametrize("pairing", [
        (("queue", "dish"), ("plate", "dish")), (("plate", "dish"), ("queue", "dish")),
    ], ids=["named first", "named second"])
    def test_same_key_refuses_it_since_it_hands_no_token_to_compare(self, pairing):
        with pytest.raises(ValueError, match=re.escape(
            "the guard of transition 'Pair' pairs arc 'queue' by key 'dish', but it is inhibitor arc 'queue'; same_key "
            "pairs arcs that take or read one token, and an inhibitor arc hands none"
        )):
            NetOperations.build([
                Place("Orders", Order, keys=("dish",)), Place("Plates", Order, keys=("dish",)),
                Transition("Pair", lambda plate: plate.dish, guard=Guards.same_key(*pairing), inputs=[
                    Arcs.take("plate", "Plates"), Arcs.inhibit("queue", "Orders"),
                ]),
            ])


# --- when an inhibitor arc enables its transition --------------------------------------------------------


class TestWhatHoldsItBack:

    @pytest.mark.parametrize("signs, expected", [(0, True), (1, False), (2, False)])
    def test_a_count_of_one_holds_it_back_while_any_token_is_there(self, signs, expected):
        net = gate(signs=["closed"] * signs)
        assert enabled(net, "Work") is expected
        assert fire_all(net) == int(expected)

    @pytest.mark.parametrize("urgent, expected", [(0, True), (1, True), (2, False), (3, False)])
    def test_fewer_than_its_count_enable_it(self, urgent, expected):
        net = kitchen(order("toast"), *[order(f"soup {n}", "urgent") for n in range(urgent)])
        assert enabled(net, "Serve") is expected

    def test_its_filter_says_what_is_counted(self):
        net = kitchen(order("toast"), order("eggs"), order("tea"), order("soup", "urgent"))
        assert enabled(net, "Serve"), "three routine orders and one urgent: one is fewer than two"
        unfiltered = kitchen(order("toast"), order("eggs"), inhibitor_filter=None)
        assert not enabled(unfiltered, "Serve"), "with no filter every token counts"

    def test_the_tokens_its_own_firing_would_take_are_counted(self):
        """It is asked of the marking before the firing, as the literature has it."""
        net = kitchen(order("toast"), order("eggs"), inhibitor_filter=None, exposed=True)
        assert not enabled(net, "Serve"), "two orders, though the firing would leave one"
        NestedNets.take(net, "Orders", 1)
        assert enabled(net, "Serve")

    def test_a_routine_order_is_taken_while_fewer_than_two_urgent_wait(self):
        net = kitchen(order("toast"), order("soup", "urgent"), order("eggs"), record_events=True, exposed=True)
        assert fire_all(net) == 2 and tokens(net, "Served") == ["toast", "eggs"]
        NestedNets.put(net, "Orders", [order("stew", "urgent"), order("tea")])
        assert fire_all(net) == 0 and tokens(net, "Served") == ["toast", "eggs"], "two urgent orders wait"
        assert timeless(net.drain_events()) == [
            Launched(1, "Serve", ANY, (LaunchedToken("order", "Orders", 1, "take"),)),
            Landed(1, "Serve", (ArcToken("served", "Served", 4),), 0.0),
            Launched(2, "Serve", ANY, (LaunchedToken("order", "Orders", 3, "take"),)),
            Landed(2, "Serve", (ArcToken("served", "Served", 5),), 0.0),
            Added("Orders", 6),
            Added("Orders", 7),
        ], "only the takes: the inhibitor arc lists nothing"

    def test_its_place_may_be_a_port_of_a_subnet_place(self):
        def level(*guests: str) -> Net:
            return NetOperations.build([Place("Lobby", str, list(guests), port=True)])

        def world(*guests: str) -> Net:
            return NetOperations.build([
                Place("Door", str, ["Ada"]), Place("Hall", str), SubnetPlace("Level", level(*guests)),
                Transition("Enter", lambda guest: guest,
                           inputs=[Arcs.take("guest", "Door"), Arcs.inhibit("full", Port("Level", "Lobby"), count=2)],
                           outputs=[Arcs.output("hall", "Hall")]),
            ])

        assert enabled(world("Ben"), "Enter") and not enabled(world("Ben", "Cy"), "Enter")
        held = world()
        enter = run(NetOperations.fire(held, "Enter"))  # in flight until it is landed
        assert held.in_flight == {"Enter"}
        assert NestedNets.held_subnets(held) == {}, "an inhibitor arc holds nothing, its subnet included"
        run(NetOperations.wait(held, [enter]))


# --- every execution mode -----------------------------------------------------------------------------


class TestEveryMode:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_the_runner_holds_it_back(self, mode):
        net = kitchen(order("toast"), order("soup", "urgent"), order("stew", "urgent"), order("eggs"), exposed=True)
        summary = run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.quiesced and summary.transition_counts == {} and tokens(net, "Served") == []
        toast, _soup, stew, eggs = NestedNets.take(net, "Orders", 4)
        NestedNets.put(net, "Orders", [toast, stew, eggs])
        summary = run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.transition_counts == {"Serve": Counts(reserved=2, launched=2, landed=2)}
        assert tokens(net, "Served") == ["toast", "eggs"]

    def test_a_fire_command_is_held_back(self):
        net = gate(signs=["closed"], exposed=True)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Work"))
        assert Runner.drain_inbox(ctx) == 0 and tokens(net, "Done") == []
        NestedNets.take(net, "Signs", 1)
        ctx.inbox.put_nowait(Fire("Work"))
        assert Runner.drain_inbox(ctx) == 1
        asyncio.run(land_in_flight(net))
        assert tokens(net, "Done") == ["job"]

    @pytest.mark.asyncio
    async def test_a_token_out_with_a_firing_is_not_counted(self):
        """``Watch`` can launch only while ``Take`` is in flight, which waits for it:
        the step that launches ``Take`` enables ``Watch``, its sign gone, and the next
        step, at once, launches it."""
        release = asyncio.Event()

        async def take_unit(call: str, unit: str) -> str:
            await asyncio.wait_for(release.wait(), timeout=2.0)
            return unit

        def watch(watcher: str) -> str:
            release.set()
            return watcher

        net = NetOperations.build([
            Place("Calls", str, ["call"]), Place("Units", str, ["unit"]), Place("Watchers", str, ["watcher"]),
            Place("Out", str),
            Transition("Take", take_unit, inputs=[Arcs.take("call", "Calls"), Arcs.take("unit", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Watch", watch, inputs=[Arcs.take("watcher", "Watchers"), Arcs.inhibit("units", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        once = Counts(reserved=1, launched=1, landed=1)
        assert summary.transition_counts == {"Take": once, "Watch": once}
        assert sorted(tokens(net, "Out")) == ["unit", "watcher"]

    @pytest.mark.asyncio
    async def test_a_token_being_read_is_counted(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def read_unit(call: str, unit: str) -> str:
            started.set()
            await release.wait()
            return unit

        net = NetOperations.build([
            Place("Calls", str, ["call"]), Place("Units", str, ["unit"]), Place("Watchers", str, ["watcher"]),
            Place("Out", str),
            Transition("Read", read_unit, inputs=[Arcs.take("call", "Calls"), Arcs.read("unit", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Watch", lambda watcher: watcher,
                       inputs=[Arcs.take("watcher", "Watchers"), Arcs.inhibit("units", "Units")],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
        running = asyncio.ensure_future(Runner.run(ctx))
        await asyncio.wait_for(started.wait(), timeout=1.0)
        assert net.in_flight == {"Read"} and FiringCounts.of_transition(net, "Watch") == Counts()
        ctx.inbox.put_nowait(Fire("Watch"))
        assert Runner.drain_inbox(ctx) == 0, "the unit being read is in its place"
        release.set()
        summary = await asyncio.wait_for(running, timeout=1.0)
        assert summary.transition_counts == {"Read": Counts(reserved=1, launched=1, landed=1)} and tokens(net, "Units") == ["unit"]
    def test_an_inner_net_is_held_back_in_a_deep_step(self):
        def outer(*signs: str) -> Net:
            return NetOperations.build([Place("Pods", Net, [gate(signs=signs)], nested=True)])

        stopped = outer("closed")
        assert fire_all(stopped) == 0
        assert tokens(stopped.place_named("Pods").tokens[0], "Done") == []
        going = outer()
        assert fire_all(going) == 1
        assert tokens(going.place_named("Pods").tokens[0], "Done") == ["job"]


@petri_net(name="kitchen-gate", description="Routine orders are served while fewer than two urgent ones wait")
def kitchen_gate() -> Net:
    return NetOperations.build([
        Place("Orders", Order, [order("toast"), order("soup", "urgent")], keys=("priority",), port=True),
        Place("Served", str),
        Transition(
            "Serve", serve,
            inputs=[Arcs.take("order", "Orders", filter=ROUTINE), Arcs.inhibit("urgent", "Orders", count=2, filter=URGENT)],
            outputs=[Arcs.output("served", "Served")],
        ),
    ])


class TestTheRunnersEnabled:

    @pytest.mark.asyncio
    async def test_it_agrees_with_the_inhibitor_arc(self):
        owner = Owner(Registry.from_factories([kitchen_gate]))
        sent = []

        async def send(method: str, params=None) -> list[dict]:
            sent.append(method)
            out = await owner.handle({"id": str(len(sent)), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        await send("load", {"net": "kitchen-gate"})
        state = (await send("get_state"))[-1]["result"]
        assert state["transitions"]["Serve"]["enabled"] is True
        lines = await send("inject", {"place": "Orders", "token": {"dish": "stew", "priority": "urgent"}})
        assert [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"] == [
            {"Serve": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                       "waiting_for_thread": False}},
        ]
        state = (await send("get_state"))[-1]["result"]
        assert state["transitions"]["Serve"]["enabled"] is False
        assert (await send("fire"))[-1]["result"]["firings"] == []


# --- weights ---------------------------------------------------------------------------------------------


def cook(eggs: list[str]) -> str:
    return " ".join(eggs)


def kitchen_of(*arcs: InputArc, function=cook, eggs=(), recipes=(), exposed=False) -> Net:
    return NetOperations.build([
        Place("Eggs", str, list(eggs), keys={"size": size}),
        Place("Recipes", str, list(recipes)),
        Place("Log", str),
        Transition("Cook", function, inputs=arcs, outputs=[Arcs.output("dish", "Log")]),
    ], record_events=True, exposed=exposed)


def size(egg: str) -> str:
    return egg.split()[0]


class TestWeights:

    @pytest.mark.parametrize("eggs, expected", [(2, False), (3, True), (4, True)])
    def test_its_transition_waits_for_that_many(self, eggs, expected):
        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=3), eggs=[f"large {n}" for n in range(eggs)])
        assert enabled(net, "Cook") is expected

    def test_the_oldest_are_handed_over_as_a_list_oldest_first(self):
        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=3), eggs=["large 1", "large 2", "large 3", "large 4"])
        assert fire_all(net) == 1
        assert tokens(net, "Log") == ["large 1 large 2 large 3"] and tokens(net, "Eggs") == ["large 4"]
        assert timeless(net.drain_events()) == [
            Launched(1, "Cook", ANY, tuple(LaunchedToken("eggs", "Eggs", egg, "take") for egg in (1, 2, 3))),
            Landed(1, "Cook", (ArcToken("dish", "Log", 5),), 0.0),
        ]

    def test_the_oldest_its_filter_accepts(self):
        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=2, filter=Filters.equal("size", "small")),
                         eggs=["large 1", "small 2", "large 3", "small 4", "small 5"])
        assert fire_all(net) == 1, "one pair of small eggs, then one small egg is too few"
        assert tokens(net, "Log") == ["small 2 small 4"] and tokens(net, "Eggs") == ["large 1", "large 3", "small 5"]

    def test_arcs_that_take_a_number_share_a_place_in_declaration_order(self):
        def two_then_one(pair: list[str], one: str) -> str:
            return f"{pair} {one}"

        net = kitchen_of(Arcs.take("pair", "Eggs", list_of=2), Arcs.take("one", "Eggs"), function=two_then_one,
                         eggs=["large 1", "large 2", "large 3", "large 4"])
        assert enabled(net, "Cook")
        assert fire_all(net) == 1 and tokens(net, "Log") == ["['large 1', 'large 2'] large 3"]
        assert not enabled(net, "Cook"), "one egg left, three needed"

    def test_a_read_of_two_hands_over_two_and_leaves_them(self):
        def function(egg: str, recipes: list[str]) -> str:
            return f"{egg} by {' and '.join(recipes)}"

        net = kitchen_of(Arcs.take("egg", "Eggs"), Arcs.read("recipes", "Recipes", list_of=2), function=function,
                         eggs=["large 1", "large 2"], recipes=["Basque"], exposed=True)
        assert not enabled(net, "Cook")
        NestedNets.put(net, "Recipes", ["French", "Spanish"])
        eggs = net.place_named("Eggs").token_ids
        assert fire_all(net) == 2
        assert tokens(net, "Log") == ["large 1 by Basque and French", "large 2 by Basque and French"]
        assert tokens(net, "Recipes") == ["Basque", "French", "Spanish"]
        recipes, logged = net.place_named("Recipes").token_ids, net.place_named("Log").token_ids
        assert timeless(net.drain_events()) == [
            Added("Recipes", recipes[1]),
            Added("Recipes", recipes[2]),
            *(event for firing, egg, dish in zip((1, 2), eggs, logged) for event in (
                Launched(firing, "Cook", ANY, (
                    LaunchedToken("egg", "Eggs", egg, "take"),
                    LaunchedToken("recipes", "Recipes", recipes[0], "read"),
                    LaunchedToken("recipes", "Recipes", recipes[1], "read"),
                )),
                Landed(firing, "Cook", (ArcToken("dish", "Log", dish),), 0.0),
            )),
        ], "each firing lists the two oldest recipes as read, and they keep their ids"

    def test_a_read_of_two_holds_its_two_tokens_shared(self):
        def function(egg: str, recipes: list[str]) -> str:
            return egg

        net = kitchen_of(Arcs.take("egg", "Eggs"), Arcs.read("recipes", "Recipes", list_of=2), function=function,
                         eggs=["large 1"], recipes=["Basque", "French", "Spanish"])
        places, incoming, read = NetOperations.maps(net)
        recipes = places["Recipes"].token_ids
        firing_ids = FiringTokenIds()
        args = NetOperations._stage_1_extract_argument_tokens_from_places(
            net.transitions[0], incoming, places, transition_names_to_read_arcs=read, firing_ids=firing_ids,
        )
        assert args == {"egg": "large 1", "recipes": ["Basque", "French"]}
        assert firing_ids.read == [("Recipes", recipes[0]), ("Recipes", recipes[1])]
        # Held until the firing lands: the two read, not the egg taken, nor the third recipe.
        HeldTokens._hold(net, "Cook", firing_ids)
        assert HeldTokens.by_place(net, places) == {id(places["Recipes"]): {recipes[0], recipes[1]}}
        HeldTokens._let_go(net, firing_ids)
        assert HeldTokens.by_place(net, places) == {}

    def test_a_weight_takes_the_oldest_tokens_no_firing_in_flight_reads(self):
        """Readers share, takers are alone: with the front egg being
        read, a take of two takes the second and the third."""
        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=2), eggs=["large 1", "large 2", "large 3"])
        places, incoming, read = NetOperations.maps(net)
        ids = places["Eggs"].token_ids
        free = NetOperations.bind_stage_1(net.transitions[0], incoming, places, read, net.params)
        held = NetOperations.bind_stage_1(
            net.transitions[0], incoming, places, read, net.params, held={id(places["Eggs"]): {ids[0]}},
        )
        assert free is not None and tuple(free.incoming[0].indices) == (0, 1)
        assert held is not None and tuple(held.incoming[0].indices) == (1, 2)
        assert NetOperations.bind_stage_1(
            net.transitions[0], incoming, places, read, net.params, held={id(places["Eggs"]): {ids[0], ids[2]}},
        ) is None, "two eggs of three being read leave one"

    def test_the_concurrent_runner_takes_them(self):
        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=2), eggs=["large 1", "large 2", "large 3", "large 4"])
        summary = run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert summary.transition_counts == {"Cook": Counts(reserved=2, launched=2, landed=2)}
        assert sorted(tokens(net, "Log")) == ["large 1 large 2", "large 3 large 4"]

    def test_a_failed_firing_puts_them_back_in_order(self):
        def fail(eggs: list[str]) -> str:
            raise RuntimeError("dropped")

        net = kitchen_of(Arcs.take("eggs", "Eggs", list_of=2), function=fail, eggs=["large 1", "large 2", "large 3"])
        ids = list(net.place_named("Eggs").token_ids)
        with pytest.raises(TransitionFailedError) as failed:
            fire_all(net)
        assert failed.value.consumed == {"eggs": ["large 1", "large 2"]}
        assert tokens(net, "Eggs") == ["large 1", "large 2", "large 3"]
        assert list(net.place_named("Eggs").token_ids) == ids
        assert net.drain_events() == [
            Launched(1, "Cook", ANY, tuple(LaunchedToken("eggs", "Eggs", egg, "take") for egg in ids[:2])),
            Failed(1, "Cook", "transition_function", "RuntimeError: dropped", tuple(ArcToken("eggs", "Eggs", egg) for egg in ids[:2])),
        ], "the failure names the two it put back, in order"

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_the_annotation_is_a_list(self, does):
        def function(eggs: str) -> str:
            return eggs

        arc = Arcs.take("eggs", "Eggs", list_of=3) if does == "take" else Arcs.read("eggs", "Eggs", list_of=3)
        with pytest.raises(TypeError, match=r"argument 'eggs' must be annotated list\[str\], since the arc is declared "
                                            r"to hand the transition function a list of 3 tokens of the place; it has "
                                            r"str"):
            kitchen_of(arc, function=function)

    @pytest.mark.parametrize("list_of", [1, 2, "all"])
    @pytest.mark.parametrize("weighted", ["eggs", "recipe"], ids=["the earlier arc", "the later arc"])
    def test_same_key_needs_both_arcs_to_declare_no_list_of(self, list_of, weighted):
        def many_eggs(eggs: list[str], recipe: str) -> str:
            return recipe

        def many_recipes(eggs: str, recipe: list[str]) -> str:
            return eggs

        pair = many_eggs if weighted == "eggs" else many_recipes

        def arc(make, name, place):
            return make(name, place, list_of=list_of) if name == weighted else make(name, place)

        with pytest.raises(ValueError, match=re.escape(
            f"the guard of transition 'Cook' pairs arc {weighted!r} by key 'size', which declares "
            f"list_of={list_of!r}; same_key pairs one token with one token, each handed as itself, so neither arc "
            f"declares list_of. Leave list_of out"
        )):
            NetOperations.build([
                Place("Eggs", str, keys={"size": size}), Place("Recipes", str, keys={"size": size}),
                Transition("Cook", pair, guard=Guards.same_key(("eggs", "size"), ("recipe", "size")), inputs=[
                    arc(Arcs.take, "eggs", "Eggs"), arc(Arcs.read, "recipe", "Recipes"),
                ]),
            ])


# --- leasts and filters on all ----------------------------------------------------------------------------


def stack(crates: list[str]) -> str:
    return " ".join(crates) or "none"


def yard(*arcs: InputArc, crates=(), function=stack, exposed=False) -> Net:
    return NetOperations.build([
        Place("Crates", str, list(crates), keys={"size": size}),
        Place("Calls", str, ["call"]),
        Place("Log", str),
        Transition("Clear", function, inputs=arcs, outputs=[Arcs.output("stack", "Log")]),
    ], exposed=exposed)


class TestLeasts:

    @pytest.mark.parametrize("crates, expected", [(0, False), (1, False), (2, True), (3, True)])
    def test_a_reset_arc_waits_for_its_least_and_takes_every_token(self, crates, expected):
        net = yard(Arcs.take("crates", "Crates", list_of="all", at_least=2), crates=[f"large {n}" for n in range(crates)])
        assert enabled(net, "Clear") is expected
        assert fire_all(net) == int(expected)
        assert tokens(net, "Crates") == ([] if expected else [f"large {n}" for n in range(crates)])

    @pytest.mark.parametrize("least, crates, expected", [(1, 0, False), (1, 1, True), (2, 1, False), (2, 2, True)])
    def test_a_survey_arc_waits_for_its_least(self, least, crates, expected):
        def function(call: str, crates: list[str]) -> str:
            return f"{call}: {len(crates)}"

        net = yard(Arcs.take("call", "Calls"), Arcs.read("crates", "Crates", list_of="all", at_least=least),
                   crates=[f"large {n}" for n in range(crates)], function=function)
        assert enabled(net, "Clear") is expected
        assert fire_all(net) == int(expected) and len(tokens(net, "Crates")) == crates

    def test_a_filter_on_a_reset_arc_takes_what_it_accepts_and_its_least_counts_those(self):
        net = yard(Arcs.take("crates", "Crates", list_of="all", at_least=2, filter=Filters.equal("size", "small")),
                   crates=["small 1", "large 2", "large 3"], exposed=True)
        assert not enabled(net, "Clear"), "three crates, one of them small"
        NestedNets.put(net, "Crates", ["small 4"])
        assert fire_all(net) == 1
        assert tokens(net, "Log") == ["small 1 small 4"] and tokens(net, "Crates") == ["large 2", "large 3"]

    def test_a_filter_on_a_reset_arc_with_no_least_may_take_nothing(self):
        def function(call: str, crates: list[str]) -> str:
            return f"{call}: {stack(crates)}"

        net = yard(Arcs.take("call", "Calls"), Arcs.take("crates", "Crates", list_of="all",
                                                         filter=Filters.equal("size", "small")),
                   crates=["large 1"], function=function)
        net.record_events = True
        assert fire_all(net) == 1 and tokens(net, "Log") == ["call: none"] and tokens(net, "Crates") == ["large 1"]
        assert timeless(net.drain_events()) == [
            Launched(1, "Clear", ANY, (LaunchedToken("call", "Calls", 2, "take"),)),
            Landed(1, "Clear", (ArcToken("stack", "Log", 3),), 0.0),
        ], "the reset arc, given no token, lists nothing"

    def test_a_filter_on_a_survey_arc_reads_what_it_accepts_and_holds_only_those(self):
        def function(call: str, crates: list[str]) -> str:
            return f"{call}: {stack(crates)}"

        net = yard(Arcs.take("call", "Calls"), Arcs.read("crates", "Crates", list_of="all", at_least=1,
                                                         filter=Filters.equal("size", "small")),
                   crates=["large 1", "small 2", "small 3"], function=function)
        places, incoming, read = NetOperations.maps(net)
        binding = NetOperations.bind_stage_1(net.transitions[0], incoming, places, read, net.params)
        assert binding is not None and tuple(binding.reads[0].indices) == (1, 2), "the two small crates, held"
        net.record_events = True
        assert fire_all(net) == 1 and tokens(net, "Log") == ["call: small 2 small 3"]
        assert tokens(net, "Crates") == ["large 1", "small 2", "small 3"]
        assert timeless(net.drain_events()) == [
            Launched(1, "Clear", ANY, (
                LaunchedToken("call", "Calls", 4, "take"),
                LaunchedToken("crates", "Crates", 2, "read"),
                LaunchedToken("crates", "Crates", 3, "read"),
            )),
            Landed(1, "Clear", (ArcToken("stack", "Log", 5),), 0.0),
        ], "the survey lists the two small crates it read, and not the large one"

    def test_a_survey_arc_with_no_filter_holds_the_tokens_it_was_handed_not_its_place(self):
        """A crate that arrives while the survey is in flight is free."""
        def function(call: str, crates: list[str]) -> str:
            return call

        net = yard(Arcs.take("call", "Calls"), Arcs.read("crates", "Crates", list_of="all"), crates=["large 1"],
                   function=function)
        places, incoming, read = NetOperations.maps(net)
        firing_ids = FiringTokenIds()
        NetOperations._stage_1_extract_argument_tokens_from_places(
            net.transitions[0], incoming, places, transition_names_to_read_arcs=read, firing_ids=firing_ids,
        )
        HeldTokens._hold(net, "Clear", firing_ids)
        crates = places["Crates"]
        TokenIds._append(net, crates, ["large 2"], keys=_KeptKeys.landed(crates, ["large 2"]))
        first, later = places["Crates"].token_ids
        assert HeldTokens.by_place(net, places) == {id(places["Crates"]): {first}}
        assert later not in HeldTokens.by_place(net, places)[id(places["Crates"])]

    @pytest.mark.parametrize("reset_first", [False, True])
    def test_a_filtered_reset_arc_beside_a_take_on_one_place_takes_what_the_take_left(self, reset_first):
        """Whatever the order declared, the take chooses first."""
        def function(first: str, small: list[str]) -> str:
            return f"{first} then {stack(small)}"

        first = Arcs.take("first", "Crates")
        small = Arcs.take("small", "Crates", list_of="all", filter=Filters.equal("size", "small"))
        net = yard(*((small, first) if reset_first else (first, small)), function=function,
                   crates=["small 1", "large 2", "small 3"])
        assert fire_all(net, 1) == 1
        assert net.place_named("Log").tokens == ["small 1 then small 3"]
        assert net.place_named("Crates").tokens == ["large 2"]

    def test_a_reset_arc_with_a_least_moves_tokens_for_sure(self):
        built = yard(Arcs.take("crates", "Crates", list_of="all", at_least=2))
        NetCheck.assert_no_source_transitions(built)


# --- the wire ------------------------------------------------------------------------------------------


def listed(transition: Transition, *places: Place) -> list[dict]:
    built = NetOperations.build([*places, transition])
    return [entry for entry in Topologies.of(built).wire()["arcs"] if entry["direction"] == "in"]


class TestTheWire:

    def test_an_inhibitor_arc_says_what_it_declares_after_the_other_inputs(self):
        """The other inputs as declared, the read before the take, then the
        inhibitor arcs as declared, wherever they are written."""
        def function(call: str, units: list[str]) -> None:
            return None

        entries = listed(
            Transition("T", function, inputs=[
                Arcs.inhibit("busy", "Units", count=2, filter=Filters.equal("size", "small")),
                Arcs.read("units", "Units", list_of="all", at_least=2, filter=Filters.equal("size", "small")),
                Arcs.take("call", "Calls"),
                Arcs.inhibit("closed", Port("Level", "Lobby")),
            ]),
            Place("Calls", str), Place("Units", str, keys={"size": size}),
            SubnetPlace("Level", NetOperations.build([Place("Lobby", str, port=True)])),
        )
        small = {"function": "equal", "key": "size", "value": "small"}
        assert entries == [
            {"name": "units", "place": "Units", "transition": "T", "direction": "in", "does": "read",
             "list_of": "all", "at_least": 2, "filter": small},
            {"name": "call", "place": "Calls", "transition": "T", "direction": "in", "does": "take"},
            {"name": "busy", "place": "Units", "transition": "T", "direction": "in", "does": "inhibit", "count": 2,
             "filter": small},
            {"name": "closed", "place": "Level", "port": "Lobby", "transition": "T", "direction": "in",
             "does": "inhibit", "count": 1},
        ]

    def test_a_weight_is_its_list_of(self):
        def function(eggs: list[str], recipes: list[str]) -> None:
            return None

        entries = listed(
            Transition("T", function,
                       inputs=[Arcs.take("eggs", "Eggs", list_of=3), Arcs.read("recipes", "Recipes", list_of=2)]),
            Place("Eggs", str), Place("Recipes", str),
        )
        assert [(entry["does"], entry["list_of"], "count" in entry, "at_least" in entry) for entry in entries] == [
            ("take", 3, False, False), ("read", 2, False, False),
        ]


# --- the drawing ------------------------------------------------------------------------------------------


def every_form() -> Net:
    """One transition with an arc of every form that takes, one with every form that
    reads, and one with the inhibitor arcs: the first fires."""
    def takes(one: str, three: list[str], every: list[str], waits: list[str], two: list[str], kept: str) -> str:
        return one

    def reads(one: str, two: list[str], every: list[str], waits: list[str], kept: str, call: str) -> str:
        return call

    small = Filters.equal("size", "small")
    return NetOperations.build([
        *[Place(name, str, [f"small {name}"] * 3, keys={"size": size}) for name in ("A", "B", "C", "D", "E", "F")],
        Place("Calls", str), Place("Signs", str), Place("Out", str),
        Transition("Takes", takes, inputs=[
            Arcs.take("one", "A"), Arcs.take("three", "B", list_of=3), Arcs.take("every", "C", list_of="all"),
            Arcs.take("waits", "D", list_of="all", at_least=1), Arcs.take("two", "E", list_of="all", at_least=2),
            Arcs.take("kept", "F", filter=small),
        ], outputs=[Arcs.output("out", "Out")]),
        Transition("Reads", reads, inputs=[
            Arcs.read("one", "A"), Arcs.read("two", "B", list_of=2), Arcs.read("every", "C", list_of="all"),
            Arcs.read("waits", "D", list_of="all", at_least=3, filter=small), Arcs.read("kept", "F", filter=small),
            Arcs.take("call", "Calls"),
        ], outputs=[Arcs.output("out", "Out")]),
        Transition("Inhibited", lambda call: call, inputs=[
            Arcs.take("call", "Calls"), Arcs.inhibit("sign", "Signs"), Arcs.inhibit("crowd", "A", count=4, filter=small),
        ], outputs=[Arcs.output("out", "Out")]),
    ], record_events=True)


def drawn(net: Net) -> dict:
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    pydigraph = RustworkxGraph.from_net(net)
    _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    return {
        (data.transition, data.arc.name): arc_attrs(data)
        for _source, _target, data in pydigraph.weighted_edge_list() if isinstance(data.arc, InputArc)
    }


class TestTheDrawing:

    @pytest.fixture(autouse=True)
    def _needs_rustworkx(self):
        pytest.importorskip("rustworkx")

    def test_each_form_that_takes(self):
        arcs = drawn(every_form())
        solid = {"color": "black", "penwidth": "1"}
        assert arcs[("Takes", "one")] == solid, "nothing at the tail for one token"
        assert arcs[("Takes", "three")] == {**solid, "taillabel": "3"}, "a bare number for a weight"
        assert arcs[("Takes", "every")] == {**solid, "dir": "both", "arrowtail": "obox"}, "a hollow square: least 0"
        assert arcs[("Takes", "waits")] == {**solid, "dir": "both", "arrowtail": "box"}, "a filled square: least 1"
        assert arcs[("Takes", "two")] == {**solid, "dir": "both", "arrowtail": "box", "taillabel": "2"}, (
            "a higher least beside the filled square"
        )
        assert arcs[("Takes", "kept")] == {**solid, "style": "dashed", "tooltip": 'size = \\"small\\"'}

    def test_each_form_that_reads(self):
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        arcs = drawn(every_form())
        dotted = {"style": "dotted", "color": "dimgray", "penwidth": "1", "arrowhead": "normal"}
        dash_dot = {"color": ArcMarks.dash_dot("dimgray"), "penwidth": "1", "arrowhead": "normal",
                    "tooltip": 'size = \\"small\\"'}
        assert arcs[("Reads", "one")] == dotted
        assert arcs[("Reads", "two")] == {**dotted, "taillabel": "2"}
        assert arcs[("Reads", "every")] == {**dotted, "dir": "both", "arrowtail": "obox"}
        assert arcs[("Reads", "waits")] == {**dash_dot, "dir": "both", "arrowtail": "box", "taillabel": "3"}
        assert arcs[("Reads", "kept")] == dash_dot

    @pytest.mark.parametrize("make, line", [
        (Arcs.take, {"color": "black", "penwidth": "1"}),
        (Arcs.read, {"style": "dotted", "color": "dimgray", "penwidth": "1", "arrowhead": "normal"}),
    ], ids=["take", "read"])
    def test_a_list_of_one_writes_its_1_and_one_token_nothing(self, make, line):
        """A number at the tail says the transition function is handed a list, so
        ``list_of=1`` is written, and the arc that declares none is not."""
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        assert ArcMarks.of(make("one", "A", list_of=1)) == {**line, "taillabel": "1"}
        assert ArcMarks.of(make("one", "A")) == line

    def test_each_inhibitor_arc(self):
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        arcs = drawn(every_form())
        assert arcs[("Inhibited", "sign")] == {
            "style": "dotted", "color": "dimgray", "penwidth": "1", "arrowhead": "odot",
        }, "a small circle at the transition, the line of an arc whose tokens stay, no number for 1"
        assert arcs[("Inhibited", "crowd")] == {
            "color": ArcMarks.dash_dot("dimgray"), "penwidth": "1", "arrowhead": "odot", "taillabel": "4",
            "tooltip": 'size = \\"small\\"',
        }

    def test_a_firing_recolours_its_arcs_but_an_inhibitor_arc(self):
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        net = every_form()
        assert fire_all(net, limit=1) == 1 and net.last_landed == "Takes"
        arcs = drawn(net)
        assert (arcs[("Takes", "three")]["color"], arcs[("Takes", "three")]["penwidth"]) == ("magenta", "2")
        assert arcs[("Reads", "one")]["color"] == "dimgray"
        fired = NetOperations.build([
            Place("Calls", str, ["call"]), Place("Signs", str), Place("Out", str),
            Transition("Go", lambda call: call, inputs=[Arcs.take("call", "Calls"), Arcs.inhibit("sign", "Signs")],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        assert fire_all(fired) == 1
        assert drawn(fired)[("Go", "sign")]["color"] == "dimgray"
        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(fired)
        assert node_attrs(fired.place_named("Calls"))["color"] == "magenta"
        assert node_attrs(fired.place_named("Signs"))["color"] == "black", "an inhibitor arc touches nothing"

    def test_a_dash_and_a_dot_cover_the_arc(self):
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        spec = ArcMarks.dash_dot("dimgray")
        assert spec.startswith('"') and spec.endswith('"')
        parts = [part.split(";") for part in spec.strip('"').split(":")]
        assert {colour for colour, _ in parts} == {"dimgray", "transparent"}
        assert sum(float(fraction) for _, fraction in parts) == pytest.approx(1.0)
        with pytest.raises(ValueError, match="do not fit on one arc"):
            ArcMarks.dash_dot("dimgray", repeats=8)

    def test_graphviz_draws_every_form(self):
        import json
        import shutil
        import subprocess

        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        if shutil.which("dot") is None:
            pytest.skip("Graphviz is not installed")
        net = every_form()
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), None, arc_attrs)
        result = subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True)
        assert b"Warning" not in result.stderr, result.stderr
        edges = json.loads(result.stdout)["edges"]
        assert sorted(edge.get("arrowhead", "normal") for edge in edges).count("odot") == 2
        assert sorted(edge["arrowtail"] for edge in edges if "arrowtail" in edge) == [
            "box", "box", "box", "obox", "obox",
        ]
        assert sorted(edge["taillabel"] for edge in edges if "taillabel" in edge) == ["2", "2", "3", "3", "4"]
        assert sum(edge.get("tooltip") == 'size = "small"' for edge in edges) == 4

    def test_the_simple_drawing_draws_the_marks_too(self, monkeypatch):
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        captured = {}
        monkeypatch.setattr(RustworkxToGraphviz, "draw", lambda pydigraph, **attrs: captured.update(attrs))
        pydigraph = RustworkxGraph.from_net(every_form())
        SimpleGraphvizVisualization.graph(pydigraph)
        for _source, _target, data in pydigraph.weighted_edge_list():
            expected = ArcMarks.of(data.arc) if isinstance(data.arc, InputArc) else {}
            assert captured["edge_attr_fn"](data) == expected
