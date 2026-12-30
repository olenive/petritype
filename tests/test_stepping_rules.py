"""The stepping rule per place (PROTOCOL.md §12.3, ``NestedNets``).

Each place that holds nets has one rule, ``stepping``: inner first (the default),
take turns, outer first, or passive. A deep step tries three bands, the
inner-first nets, then the ring of the net and its take-turns nets, then the
outer-first nets, and a member's turn is a deep step of its own, so every level
follows the rules of its own places. These tests are the bands on one net, two
levels with rules of their own, the ring and its cursor, the default, a net that
never comes to rest, the in-flight rule of outer first, the concurrent runtime,
the fuse and the build error. They follow the Rust core's ``tests/stepping.rs``
case for case, so the two runtimes step alike. ``tests/test_engine_policies.py``
holds the evidence that one level of take turns steps as the interleaved policy it
replaced did, and that outer first steps as the old default did.
"""

import asyncio
import copy
import datetime
import re
import threading
from typing import Optional

import pytest

from petritype import Clock, ClockWaiting, Counts, Filters, FiringCounts, PassOn, Results, RunSummary, Timings
from petritype.core.events import Failed, InnerFiring, Landed, Launched, Nested, PathStep, TryFailed, TryLaunched
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Port,
    SubnetPlace,
    Transition,
    Place,
    NestedNets,
    TransitionFailedError,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runtime import ExecutionMode, RunContext, Runner, TooManyFiringsError
from firing_helpers import fire_one, set_from_a_thread


def run(coroutine):
    return asyncio.run(coroutine)


def pass_on(n: int) -> int:
    return n


def spin(n: int) -> int:
    return n + 1


# --- a few nets ------------------------------------------------------------------------------


def worker(jobs: int, inline: bool = False) -> Net:
    """A bare inner net with ``jobs`` things to do: ``Todo -Work-> Done``. ``Todo``
    is a port, where the program hands it more when every net around it is
    declared exposed. ``Work``'s function is on a thread unless ``inline``."""
    return NetOperations.build([
        Place("Todo", int, list(range(jobs)), port=True),
        Place("Done", int),
        Transition("Work", pass_on, inline=inline, inputs=[Arcs.take("n", "Todo")],
                   outputs=[Arcs.output("done", "Done")]),
    ])


def spinner() -> Net:
    """An inner net that never comes to rest: ``Spin`` puts back what it takes."""
    return NetOperations.build([
        Place("Wheel", int, [0]),
        Transition("Spin", spin, inputs=[Arcs.take("n", "Wheel")], outputs=[Arcs.output("wheel", "Wheel")]),
    ])


def todo(net: Net) -> int:
    return len(net.place_named("Todo").tokens)


def nets_in(net: Net, place: str) -> list[Net]:
    """The nets of the tokens of ``place``, one each, in token order."""
    return list(net.place_named(place).tokens)


async def deep_step(net: Net):
    return await fire_one(net)


def landings(events) -> list[tuple[bool, str]]:
    """Every firing in ``events`` that landed, in the order it landed: whether it
    was inside (an inner net's, lifted as ``Nested``) and its transition. A firing
    is told at both its moments; this checks that each ``Landed`` or ``Failed``
    follows the ``Launched`` of the same firing, told by the same net under the
    same id and transition, and that every launch ended."""
    in_flight: dict[tuple[int | None, int], str] = {}
    out = []
    for event in events:
        net, told = (event.nested_id, event.event) if isinstance(event, Nested) else (None, event)
        if isinstance(told, Launched):
            assert (net, told.firing) not in in_flight, f"firing {told.firing} launched twice"
            in_flight[(net, told.firing)] = told.transition
        elif isinstance(told, (Landed, Failed)):
            assert in_flight.pop((net, told.firing), None) == told.transition, f"{told} was never launched"
            if isinstance(told, Landed):
                out.append((net is not None, told.transition))
    assert not in_flight, f"launched and never ended: {in_flight}"
    return out


def story(net: Net, n: int, names: dict[int, str]) -> list[str]:
    """Where each of ``n`` deep steps fired, named by ``names`` (``net_id`` to name;
    ``"outer"`` for the net stepped, ``"-"`` for a step that fired nothing)."""
    out = []
    for _ in range(n):
        fired = run(deep_step(net))
        if fired is None:
            out.append("-")
        elif isinstance(fired, str):
            out.append("outer")
        else:
            out.append(names[NestedNets.resolve(net, fired.path).net_id])
    return out


def office(
    stepping: Optional[str], inbox: int, jobs: int, inline: bool = False, forward=pass_on, **options,
) -> tuple[Net, Net]:
    """An outer net with ``inbox`` jobs of its own (``Inbox -Forward-> Outbox``) and a
    ``Desk`` under ``stepping`` (the default when ``None``) holding one worker with
    ``jobs``; and the worker. The transition functions are on threads unless
    ``inline``; ``forward`` is Forward's transition function."""
    desk_worker = worker(jobs, inline)
    net = NetOperations.build([
        Place("Desk", Net, [desk_worker], nested=True, stepping=stepping),
        Place("Inbox", int, list(range(inbox))),
        Place("Outbox", int),
        Transition("Forward", forward, inline=inline, inputs=[Arcs.take("n", "Inbox")],
                   outputs=[Arcs.output("outbox", "Outbox")]),
    ], **options)
    return net, desk_worker


# --- the default -----------------------------------------------------------------------------


class TestTheDefault:

    def test_the_default_is_inner_first(self):
        net, desk_worker = office(None, 2, 2)
        assert net.place_named("Desk").stepping == "inner_first"
        assert story(net, 5, {desk_worker.net_id: "worker"}) == ["worker", "worker", "outer", "outer", "-"], (
            "the inner net that can fire goes before the outer transition that can"
        )

    def test_inner_first_fires_one_transition_a_deep_step(self):
        net, desk_worker = office("inner_first", 0, 5)
        fired = run(deep_step(net))
        assert fired == InnerFiring((PathStep("Desk", 1, ""),), "Work")
        assert todo(desk_worker) == 4, "one firing, not a run to rest"
        assert FiringCounts.by_transition(desk_worker) == {"Work": Counts(reserved=1, launched=1, landed=1)}
        assert FiringCounts.of_net(net) == Counts(), "the firing is the worker's"

    def test_an_inner_net_that_never_rests_stops_the_net_around_it_under_inner_first_only(self):
        def build(stepping):
            wheel = spinner()
            net = NetOperations.build([
                Place("Desk", Net, [wheel], nested=True, stepping=stepping),
                Place("Inbox", int, [1]),
                Place("Outbox", int),
                Transition(
                    "Forward", pass_on,
                    inputs=[Arcs.take("n", "Inbox")],
                    outputs=[Arcs.output("outbox", "Outbox")],
                ),
            ])
            return net, {wheel.net_id: "spinner"}

        net, names = build("inner_first")
        assert story(net, 20, names) == ["spinner"] * 20, "the outer net never fires"
        assert FiringCounts.of_transition(net, "Forward") == Counts()
        net, names = build("take_turns")
        assert story(net, 4, names) == ["outer", "spinner", "spinner", "spinner"], (
            "the outer net has its turn, and then nothing left to fire"
        )
        assert FiringCounts.of_transition(net, "Forward") == Counts(reserved=1, launched=1, landed=1)


# --- the bands -------------------------------------------------------------------------------


def bands(exposed: bool = False):
    """One net with a place of each rule, declared in the opposite order to the
    bands': ``Late`` (outer first) holding a worker with one job, ``Ring`` (take
    turns) one with two, ``Early`` (inner first) one with two, and ``Shelf``
    (passive) one with five; and three jobs of its own. ``exposed`` declares it exposed,
    so that the program reaches the workers' ports."""
    late, ring, early, shelf = worker(1), worker(2), worker(2), worker(5)
    net = NetOperations.build([
        Place("Late", Net, [late], nested=True, stepping="outer_first"),
        Place("Ring", Net, [ring], nested=True, stepping="take_turns"),
        Place("Early", Net, [early], nested=True, stepping="inner_first"),
        Place("Shelf", Net, [shelf], nested=True, stepping="passive"),
        Place("Inbox", int, [0, 1, 2]),
        Place("Outbox", int),
        Transition("Forward", pass_on, inputs=[Arcs.take("n", "Inbox")], outputs=[Arcs.output("outbox", "Outbox")]),
    ], exposed=exposed)
    names = {late.net_id: "late", ring.net_id: "ring", early.net_id: "early", shelf.net_id: "shelf"}
    return net, names


class TestTheBands:

    def test_a_deep_step_tries_inner_first_then_the_ring_then_outer_first(self):
        net, names = bands(exposed=True)  # exposed, so that the program hands the workers more below
        assert story(net, 9, names) == [
            # The inner-first net until it is at rest.
            "early", "early",
            # The ring, from the net itself: it and the take-turns net in turn,
            # until both are at rest.
            "outer", "ring", "outer", "ring", "outer",
            # Then the outer-first net, and nothing: the shelf is passive.
            "late", "-",
        ]
        assert not NestedNets.any_enabled(net), "quiescent deep: the passive shelf does not count"
        assert todo(nets_in(net, "Shelf")[0]) == 5

        # Work everywhere again: each band in its order, the ring going on after
        # the net itself, which took its last turn.
        for place in ("Early", "Late"):
            NestedNets.put(nets_in(net, place)[0], "Todo", [9])
        NestedNets.put(net, "Inbox", [9])
        assert story(net, 4, names) == ["early", "outer", "late", "-"]

    def test_the_turns_without_the_net_s_own_take_the_bands_alone(self):
        async def landed(net: Net) -> None:
            """The firing a turn launched has ended: a turn answers at launch."""
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)

        net, names = bands()
        order = []
        while True:
            fired = run(NestedNets.take_turn(net, "ahead")) or run(NestedNets.take_turn(net, "behind"))
            if fired is None:
                break
            order.append(names[NestedNets.resolve(net, fired.path).net_id])
            run(landed(net))
        assert order == ["early", "early", "ring", "ring", "late"]
        assert len(net.place_named("Inbox").tokens) == 3, "Forward never fired"


# --- two levels ------------------------------------------------------------------------------


def two_levels(outer: str, middle: str):
    """An outer net that can always fire, with a ``Yard`` under ``outer`` holding a
    middle net, which has two jobs of its own and a ``Held`` place under ``middle``
    holding a worker with two."""
    bottom = worker(2)
    middle_net = NetOperations.build([
        Place("Todo", int, [0, 1]),
        Place("Done", int),
        Place("Held", Net, [bottom], nested=True, stepping=middle),
        Transition("Work", pass_on, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("done", "Done")]),
    ])
    net = NetOperations.build([
        Place("Wheel", int, [0]),
        Place("Yard", Net, [middle_net], nested=True, stepping=outer),
        Transition("Spin", spin, inputs=[Arcs.take("n", "Wheel")], outputs=[Arcs.output("wheel", "Wheel")]),
    ])
    return net, {middle_net.net_id: "middle", bottom.net_id: "bottom"}


class TestTwoLevels:

    def test_each_level_follows_the_rules_of_its_own_places(self):
        # The outer net takes turns with the middle one, whose turn is its own deep
        # step: the bottom net first, inner first, until it rests.
        net, names = two_levels("take_turns", "inner_first")
        assert story(net, 10, names) == [
            "outer", "bottom", "outer", "bottom", "outer", "middle", "outer", "middle", "outer", "outer",
        ]
        # The middle net goes first, inner first, and takes turns with the bottom
        # one; the outer net fires only once both are at rest.
        net, names = two_levels("inner_first", "take_turns")
        assert story(net, 6, names) == ["middle", "bottom", "middle", "bottom", "outer", "outer"]
        # Outer first above and inner first below: the outer net can always fire,
        # so neither inner net ever has a turn.
        net, names = two_levels("outer_first", "inner_first")
        assert story(net, 4, names) == ["outer"] * 4

    def test_a_firing_two_levels_down_is_told_by_its_path_and_counted_by_its_own_net_alone(self):
        net, _names = two_levels("inner_first", "inner_first")
        middle = nets_in(net, "Yard")[0]
        bottom = nets_in(middle, "Held")[0]
        fired = run(deep_step(net))
        assert fired == InnerFiring((PathStep("Yard", 2, ""), PathStep("Held", 3, "")), "Work")
        assert FiringCounts.by_transition(bottom) == {"Work": Counts(reserved=1, launched=1, landed=1)}
        assert FiringCounts.of_net(middle) == Counts(), "no net between counts it"
        assert FiringCounts.of_net(net) == Counts()
        assert (net.last_landed, middle.last_landed, bottom.last_landed) == (None, None, "Work"), (
            "the firing is named by the net it landed in alone"
        )

    def test_a_firing_inside_leaves_the_last_landed_of_the_nets_around_it(self):
        net, _names = two_levels("take_turns", "inner_first")
        middle = nets_in(net, "Yard")[0]
        bottom = nets_in(middle, "Held")[0]
        assert run(deep_step(net)) == "Spin" and net.last_landed == "Spin"
        fired = run(deep_step(net))
        assert isinstance(fired, InnerFiring) and fired.transition == "Work"
        assert (net.last_landed, middle.last_landed, bottom.last_landed) == ("Spin", None, "Work")


# --- the ring --------------------------------------------------------------------------------


def carousel():
    """An outer net that can always fire, a take-turns ``Ring`` of two workers with
    three jobs each, and an inner-first ``Pen`` that ``Shelve`` can move them to
    (switched off: shelving is the test's to do, by name)."""
    a, b = worker(3), worker(3)
    net = NetOperations.build([
        Place("Wheel", int, [0]),
        Place("Ring", Net, [a, b], nested=True, stepping="take_turns"),
        Place("Pen", Net, nested=True),
        Transition("Spin", spin, inputs=[Arcs.take("n", "Wheel")], outputs=[Arcs.output("wheel", "Wheel")]),
        Transition("Shelve", lambda net: net, inputs=[Arcs.take("net", "Ring")], outputs=[Arcs.output("pen", "Pen")]),
    ])
    NetOperations.switch_off(net, "Shelve")
    return net, {a.net_id: "a", b.net_id: "b"}


def shelve(net: Net) -> None:
    """Fire ``Shelve`` by name, which is no turn: the front of the ring to the pen."""
    NetOperations.switch_off(net, "Spin")
    NetOperations.switch_on(net, "Shelve")
    try:
        firing = run(NetOperations.fire(net, "Shelve", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
    finally:
        NetOperations.switch_off(net, "Shelve")
        NetOperations.switch_on(net, "Spin")


class TestTheRing:

    def test_the_ring_starts_at_the_net_and_goes_on_after_whoever_fired(self):
        net, names = carousel()
        assert story(net, 6, names) == ["outer", "a", "b", "outer", "a", "b"], (
            "the net itself first, then each member after the last to fire"
        )

    def test_a_member_that_moved_to_a_place_with_another_rule_has_left_the_ring(self):
        net, names = carousel()
        assert story(net, 2, names) == ["outer", "a"]
        # ``a`` fired last. Move it to the inner-first pen: the ring has nowhere to
        # go on from but the start, and ``a`` now goes before everyone.
        shelve(net)
        assert story(net, 5, names) == ["a", "a", "outer", "b", "outer"]
        assert len(nets_in(net, "Ring")) == 1

    def test_a_firing_by_name_leaves_the_cursor_where_it_is(self):
        net, names = carousel()
        assert story(net, 2, names) == ["outer", "a"]
        run(NetOperations.fire(net, "Spin", wait=True))
        assert story(net, 1, names) == ["b"], "the round goes on after a, Spin by name not being a turn"

    @pytest.mark.parametrize("before, after", [
        ([], ["outer", "a", "b"]),
        (["outer"], ["a", "b", "outer"]),
        (["outer", "a"], ["b", "outer", "a"]),
        (["outer", "a", "b"], ["outer", "a", "b"]),
    ], ids=["no turn yet", "after the net", "after the first member", "after the last member"])
    def test_a_step_leaves_the_turns_where_they_are(self, before, after):
        """Only a fire that names no transition takes a turn: a step the program asks for
        launches ``Spin``, and the next such fire is whose it would have been."""
        net, names = carousel()
        assert story(net, len(before), names) == before
        for _ in range(2):
            [spun] = run(NetOperations.step(net, wait=True))
            assert spun.transition == "Spin" and spun.outcome is not None and spun.outcome.landed
        assert story(net, 3, names) == after

    def test_a_failed_turn_moves_the_cursor_and_a_set_rule_keeps_it(self):
        def fail(n: int) -> int:
            raise RuntimeError("boom")
        failing = NetOperations.build([
            Place("Todo", int, [1]),
            Place("Done", int),
            Transition("Fail", fail, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("done", "Done")]),
        ])
        # The worker's one transition fails and puts its token back, and could fail
        # for ever, beside an outer net with work.
        net, _ = office("take_turns", 3, 0, exposed=True)
        NestedNets.take(net, "Desk", 1)
        NestedNets.put(net, "Desk", [failing])
        assert run(deep_step(net)) == "Forward"
        with pytest.raises(TransitionFailedError):
            run(deep_step(net))
        assert net._ring_cursor == failing.net_id
        # The failure was the worker's turn, so the next is the net's. A rule set
        # meanwhile, and set back, leaves the cursor where it was.
        for stepping in ("outer_first", "take_turns"):
            net.place_named("Desk").stepping = stepping
        assert run(deep_step(net)) == "Forward"
        with pytest.raises(TransitionFailedError):
            run(deep_step(net))


def jobs_of(name: str, told: list[str]) -> list:
    """Two jobs that are done at once, each telling ``name``."""
    return [Place("Jobs", int, [1, 2]), Transition("Work", lambda job: told.append(name), inline=True,
                                                   inputs=[Arcs.take("job", "Jobs")])]


class TestANetThatIsHeld:
    """The first fire fires in the net itself and the second in the first net inside,
    which a transition whose function waits at a gate then holds: the third fire goes on
    after the held net (``rules/nets-inside-nets.md`` 23)."""

    @pytest.mark.parametrize("held", ["a carried net that is being read", "a subnet that is held at its port"])
    def test_a_net_that_is_held_keeps_its_place_in_the_turns(self, held: str):
        async def main() -> None:
            told: list[str] = []
            gate = asyncio.Event()

            async def waits(thing):
                await asyncio.wait_for(gate.wait(), 5)

            async def delivers(parcel: str) -> str:
                await asyncio.wait_for(gate.wait(), 5)
                return parcel

            weigh = [Place("Loads", int, list(range(5))), Transition(
                "Weigh", lambda load: told.append("Weigh"), inline=True, inputs=[Arcs.take("load", "Loads")],
            )]
            if held == "a carried net that is being read":
                holds, first, second = "Inspect", "car 1", "car 2"
                net = NetOperations.build([
                    Place("Cars", Net, [NetOperations.build(jobs_of(name, told)) for name in (first, second)],
                          nested=True, stepping="take_turns"),
                    *weigh, Transition("Inspect", waits, inputs=[Arcs.read("thing", "Cars")]),
                ])
            else:
                holds, first, second = "Deliver", "A", "B"
                net = NetOperations.build([
                    *[SubnetPlace(name, NetOperations.build([Place("Door", str, port=True), *jobs_of(name, told)]),
                                  stepping="take_turns") for name in (first, second)],
                    Place("Parcels", str, ["parcel"]), *weigh,
                    Transition("Deliver", delivers, inputs=[Arcs.take("parcel", "Parcels")],
                               outputs=[Arcs.output("parcel", Port("A", "Door"))]),
                ])
            await NetOperations.fire(net, wait=True)
            await NetOperations.fire(net, wait=True)
            assert told == ["Weigh", first]
            holding = await NetOperations.fire(net, holds)
            assert holding is not None and holding.outcome is None
            await NetOperations.fire(net, wait=True)
            assert told == ["Weigh", first, second]
            gate.set()
            await NetOperations.wait(net, [holding])
            assert holding.outcome is not None and holding.outcome.landed

        run(main())

    def test_after_a_held_net_the_turns_go_on_with_the_net_after_it(self):
        async def main() -> None:
            told: list[str] = []
            gate = asyncio.Event()

            async def waits(car: Net) -> None:
                await asyncio.wait_for(gate.wait(), 5)

            cars = [NetOperations.build(jobs_of(name, told)) for name in ("car 1", "car 2", "car 3")]
            net = NetOperations.build([
                Place("Cars", Net, cars, nested=True, stepping="take_turns"),
                Place("Loads", int, list(range(5))),
                Transition("Weigh", lambda load: told.append("Weigh"), inline=True, inputs=[Arcs.take("load", "Loads")]),
                Transition("Inspect", waits, inputs=[
                    Arcs.read("car", "Cars", filter=Filters.function(lambda car: car is cars[1], name="is car 2")),
                ]),
            ])
            for _ in range(3):
                await NetOperations.fire(net)
            assert told == ["Weigh", "car 1", "car 2"]
            holding = await NetOperations.fire(net, "Inspect")
            assert holding is not None and holding.outcome is None
            await NetOperations.fire(net)
            assert told == ["Weigh", "car 1", "car 2", "car 3"]
            gate.set()
            await NetOperations.wait(net, [holding])

        run(main())


@Templates.template("Stepping Rules Worker")
def stamped_worker() -> Net:
    return worker(3)


@Templates.template("Stepping Rules Carousel")
def stamped_carousel() -> Net:
    """``Spin`` can always fire, beside a take-turns ``Desk`` holding a worker."""
    return NetOperations.build([
        Place("Wheel", int, [0]),
        Place("Desk", Net, [stamped_worker()], nested=True, stepping="take_turns"),
        Transition("Spin", spin, inputs=[Arcs.take("n", "Wheel")], outputs=[Arcs.output("wheel", "Wheel")]),
    ])


class TestTheCursorIsNeitherSavedNorCopied:

    def test_a_duplicate_and_a_restored_net_start_their_rounds_afresh(self):
        net = stamped_carousel()
        assert run(deep_step(net)) == "Spin", "the net itself first"
        duplicate = copy.deepcopy(net)
        restored = NetJson.restore(NetJson.save(net))
        for other, what in ((duplicate, "duplicated"), (restored, "restored")):
            assert other._ring_cursor is None, what
            assert run(deep_step(other)) == "Spin", f"{what}: the round starts afresh"
        # The original keeps its cursor in memory: the worker's turn.
        fired = run(deep_step(net))
        assert isinstance(fired, InnerFiring) and fired.transition == "Work"
        assert todo(nets_in(net, "Desk")[0]) == 2

    def test_a_rule_changed_since_the_build_is_saved(self):
        net = stamped_carousel()
        net.place_named("Desk").stepping = "passive"
        saved = NetJson.save(net)
        assert saved["stepping"] == {"Desk": "passive"}
        assert NetJson.restore(saved).place_named("Desk").stepping == "passive", "not the template's"


# --- outer first and a transition function in flight -----------------------------------------


class TestATransitionFunctionInFlight:

    @pytest.mark.parametrize("stepping, goes", [
        ("inner_first", True), ("take_turns", True), ("outer_first", True), ("passive", False),
    ])
    def test_no_rule_holds_a_net_back_for_a_transition_function_in_flight_around_it(self, stepping, goes):
        gate = threading.Event()

        def held(n: int) -> int:
            gate.wait(5)
            return n

        net, _ = office(stepping, 1, 1, forward=held)
        forward = run(NetOperations.fire(net, "Forward"))  # in flight while its transition function runs
        fired = run(NestedNets.take_turn(net, "ahead")) or run(NestedNets.take_turn(net, "behind"))
        assert (fired is not None) == goes, stepping
        assert forward.outcome is None, "in flight all the while"
        gate.set()
        run(NetOperations.wait(net, [forward]))

    def test_a_fire_naming_none_fires_an_outer_first_net_beside_a_firing_in_flight_once_the_net_has_nothing(self):
        """The net's own firing in flight holds nothing back (``rules/nets-inside-nets.md``
        23): what holds an outer-first net back is work of the net around it that can
        launch now, here ``Also``'s."""
        gate = threading.Event()

        def held(n: int) -> int:
            gate.wait(5)
            return n

        inner = worker(2)
        net = NetOperations.build([
            Place("Desk", Net, [inner], nested=True, stepping="outer_first"),
            Place("Inbox", int, [0]), Place("Tray", int, [0]), Place("Outbox", int),
            Transition("Forward", held, inputs=[Arcs.take("n", "Inbox")], outputs=[Arcs.output("out", "Outbox")]),
            Transition("Also", pass_on, inline=True, inputs=[Arcs.take("n", "Tray")],
                       outputs=[Arcs.output("out", "Outbox")]),
        ])
        forward = run(NetOperations.fire(net, "Forward"))
        fired = [run(NetOperations.fire(net, wait=True)) for _ in range(4)]
        assert [None if each is None else each.transition for each in fired] == ["Also", "Work", "Work", None]
        assert forward.outcome is None and todo(inner) == 0
        gate.set()
        run(NetOperations.wait(net, [forward]))

    def test_the_concurrent_runtime_fires_a_take_turns_and_an_outer_first_net_beside_a_transition_function(self):
        """``Slow``'s function waits for a gate that only the ring's worker opens, so
        the run ends only if that worker fires while ``Slow`` is in flight; it then
        stays in flight until ``Fast``, that worker's firing and the late worker's, which
        is outer first, have landed."""
        gate = {}

        async def slow(n: int) -> int:
            await gate["open"].wait()
            await asyncio.wait_for(gate["all landed"].wait(), 5)
            return n

        def opening(n: int) -> int:
            gate["opens"]()
            return n

        opener = NetOperations.build([
            Place("Todo", int, [0]),
            Place("Done", int),
            Transition("Open", opening, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("done", "Done")]),
        ])
        net = NetOperations.build([
            Place("Late", Net, [worker(1)], nested=True, stepping="outer_first"),
            Place("Ring", Net, [opener], nested=True, stepping="take_turns"),
            Place("Fast In", int, [0]),
            Place("Slow In", int, [0]),
            Place("Out", int),
            Transition("Fast", pass_on, inputs=[Arcs.take("n", "Fast In")], outputs=[Arcs.output("out", "Out")]),
            Transition("Slow", slow, inputs=[Arcs.take("n", "Slow In")], outputs=[Arcs.output("out", "Out")]),
        ], record_events=True)

        async def go():
            gate["open"], landed = asyncio.Event(), []
            gate["opens"], gate["all landed"] = set_from_a_thread(gate["open"]), asyncio.Event()

            def observer(event, _path, _net) -> None:
                if isinstance(event, Landed) and event.transition in {"Fast", "Open", "Work"}:
                    landed.append(event.transition)
                    if len(landed) == 3:
                        gate["all landed"].set()

            NetOperations.observe(net, observer)
            return await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), 5)

        summary = run(go())
        assert summary.quiesced and summary.transition_counts == {
            "Fast": Counts(reserved=1, launched=1, landed=1), "Slow": Counts(reserved=1, launched=1, landed=1),
        }, "Open and Work are the inner nets'"
        assert FiringCounts.by_transition(opener) == {"Open": Counts(reserved=1, launched=1, landed=1)}
        assert FiringCounts.by_transition(nets_in(net, "Late")[0]) == {"Work": Counts(reserved=1, launched=1, landed=1)}
        log = [transition for _inside, transition in landings(net.drain_events())]
        # Fast's transition function and Open's are on threads, and a round does not wait
        # for Fast's.
        assert sorted(log[:3]) == ["Fast", "Open", "Work"] and log[3:] == ["Slow"]

    def test_a_token_an_outer_transition_function_holds_is_not_stepped_while_the_function_runs(self):
        """``Inspect`` takes the box and waits for a gate the opener opens; the box's
        counter, in the ring before the opener, does not fire until ``Inspect`` has
        landed and passed the box on back to the shelf."""
        gate = {}

        async def inspect(ticket: int, box: Net) -> Results:
            await gate["open"].wait()
            return Results(out=ticket, box=PassOn(box))

        def opening(n: int) -> int:
            gate["opens"]()
            return n

        opener = NetOperations.build([
            Place("Todo", int, [0]),
            Place("Done", int),
            Transition("Open", opening, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("done", "Done")]),
        ])
        box = worker(2)
        net = NetOperations.build([
            Place("Shelf", Net, [box], nested=True, stepping="take_turns"),
            Place("Ring", Net, [opener], nested=True, stepping="take_turns"),
            Place("Ticket", int, [0]),
            Place("Clock", int, [0]),
            Place("Out", int),
            Transition(
                "Inspect", inspect,
                inputs=[Arcs.take("ticket", "Ticket"), Arcs.take("box", "Shelf")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("box", "Shelf", passes_on="box")],
            ),
            Transition("Tick", pass_on, inputs=[Arcs.take("n", "Clock")], outputs=[Arcs.output("out", "Out")]),
        ], record_events=True)

        async def go():
            gate["open"] = asyncio.Event()
            gate["opens"] = set_from_a_thread(gate["open"])
            return await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), 5)

        summary = run(go())
        assert summary.quiesced
        log = [transition for _inside, transition in landings(net.drain_events())]
        # Tick's transition function and Open's are on threads, so they land in an order their
        # timing gives, Tick's at any point; the counter fires only once Inspect has landed.
        assert sorted(log) == ["Inspect", "Open", "Tick", "Work", "Work"]
        assert log.index("Inspect") < log.index("Work"), log
        [shelved] = net.place_named("Shelf").tokens
        assert shelved is box and todo(box) == 0, "passed on back to the shelf, and worked there"


# --- the runtime -----------------------------------------------------------------------------


def concurrent_story(net: Net):
    """What a concurrent run did, in log order, the launches and the landings: ``F``
    for an outer firing, ``W`` for a firing inside."""
    net.record_events = True
    net.drain_events()
    summary = run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
    events = net.drain_events()
    launched = "".join(
        "W" if isinstance(event, Nested) else "F"
        for event in events
        if isinstance(event.event if isinstance(event, Nested) else event, Launched)
    )
    landed = "".join("W" if inside else "F" for inside, _transition in landings(events))
    return launched, landed, summary


class TestTheRuntime:

    @pytest.mark.parametrize("stepping, expected, left", [
        ("inner_first", "WWFFF", 0),
        ("take_turns", "FWFWF", 0),
        ("outer_first", "FFFWW", 0),
        ("passive", "FFF", 2),
    ])
    @pytest.mark.parametrize("inline", [True, False], ids=["inline", "on threads"])
    def test_the_concurrent_runtime_follows_each_rule(self, stepping, expected, left, inline):
        """Inline, each round lands what it launched, so the story is fixed. On
        threads no net waits for a transition function that runs, so the rule fixes who
        launches first, and the next launches depend on whose function has returned."""
        net, desk_worker = office(stepping, 3, 2, inline=inline)
        launched, landed, summary = concurrent_story(net)
        if inline or stepping == "passive":
            assert launched == expected and landed == expected
        else:
            assert launched[0] == expected[0], "the group the rule puts first"
            if stepping == "take_turns":
                assert launched[:2] == "FW", "the outer net's turn, then the ring's, in one round"
            assert sorted(launched) == sorted(landed) == sorted(expected)
        assert summary.quiesced
        assert todo(desk_worker) == left
        assert len(net.place_named("Inbox").tokens) == 0

    @pytest.mark.parametrize("stepping, expected", [
        ("inner_first", "WWFFF"), ("take_turns", "FWFWF"), ("outer_first", "FFFWW"), ("passive", "FFF"),
    ])
    def test_the_sequential_runtime_follows_each_rule(self, stepping, expected):
        net, desk_worker = office(stepping, 3, 2, record_events=True)
        summary = run(Runner.run(RunContext(net=net)))
        letters = "".join("W" if inside else "F" for inside, _transition in landings(net.drain_events()))
        assert letters == expected and summary.quiesced
        outer, inner = expected.count("F"), expected.count("W")
        assert summary.transition_counts == {"Forward": Counts(reserved=outer, launched=outer, landed=outer)}
        assert FiringCounts.of_net(desk_worker) == Counts(reserved=inner, launched=inner, landed=inner)

    @pytest.mark.parametrize("stepping, blamed", [
        ("inner_first", "'Work' (in the net of token 1 of place 'Desk')"),
        ("take_turns", "'Work' (in the net of token 1 of place 'Desk')"),
        ("outer_first", "'Forward'"), ("passive", "'Forward'"),
    ])
    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_the_fuse_blames_what_the_rule_would_try_next(self, stepping, blamed, mode):
        """Inline in a concurrent run, which waits for no function on a thread."""
        net, _ = office(stepping, 3, 3, inline=mode is ExecutionMode.CONCURRENT)
        ctx = RunContext(net=net, mode=mode, error_after_n_firings=1)
        with pytest.raises(TooManyFiringsError, match=re.escape(f"transition {blamed} was about to launch")):
            run(Runner.run(ctx))


# --- how long a firing a run launched inside holds the net around back ------------------------


@pytest.mark.parametrize("mode", list(ExecutionMode))
class TestAFiringTheRunLaunchedInside:
    """A sequential run waits for every try of a firing it launched in an inner-first
    place, so the net around fires once the firing has ended, or while it is between tries
    and none is due. A concurrent run waits for no function that runs
    (rules/nets-inside-nets.md 23): the net around fires in its next round."""

    @staticmethod
    def office(declines: int, wait: int = 0, *, held: bool = True) -> tuple[Net, list[tuple[str, str]]]:
        """``Work``, in the box, ends a try only some turns after its launch, the first
        ``declines`` of its tries failing, the next ``wait`` seconds after; a later one ends,
        where ``held``, once ``Release``, in the net around, has fired. And what the net
        tells, in order."""
        tried, released, told = [], asyncio.Event(), []

        async def work(job: int) -> None:
            tried.append(job)
            for _turn in range(5):
                await asyncio.sleep(0)
            if len(tried) <= declines:
                raise ValueError("declined")
            if held and len(tried) > 1:
                await released.wait()

        box = NetOperations.build([
            Place("Jobs", int, [1]),
            Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], tries=declines + 1,
                       **({"wait_between_tries": Timings.after(datetime.timedelta(seconds=wait))} if declines else {})),
        ], exposed=True)
        net = NetOperations.build([
            Place("Boxes", Net, [box], nested=True, stepping="inner_first"), Place("Asks", int, [1]),
            Transition("Release", lambda x: released.set(), inputs=[Arcs.take("x", "Asks")], inline=True),
        ], exposed=True, clock=Clock.simulated(datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)))

        def hears(event, _path, _net) -> None:
            inner = event.event if isinstance(event, Nested) else event
            if isinstance(inner, (Launched, TryFailed, TryLaunched, Landed)):
                told.append((type(inner).__name__, inner.transition))

        NetOperations.observe(net, hears)
        return net, told

    @staticmethod
    def ran(net: Net, mode: ExecutionMode) -> RunSummary:
        """Where the later try is held, a run that held ``Release`` back until it landed would
        never end."""
        return run(asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5))

    def test_one_with_no_other_try(self, mode):
        net, told = self.office(declines=0)
        assert self.ran(net, mode).quiesced
        work, release = [("Landed", "Work")], [("Launched", "Release"), ("Landed", "Release")]
        assert told == [("Launched", "Work"), *(release + work if mode is ExecutionMode.CONCURRENT else work + release)]

    def test_one_whose_next_try_is_due_at_once(self, mode):
        concurrent = mode is ExecutionMode.CONCURRENT
        net, told = self.office(declines=1, held=concurrent)
        assert self.ran(net, mode).quiesced
        tries = [("TryFailed", "Work"), ("TryLaunched", "Work"), ("Landed", "Work")]
        release = [("Launched", "Release"), ("Landed", "Release")]
        assert told == [("Launched", "Work"), *(release + tries if concurrent else tries + release)]

    def test_one_that_waits_for_its_next_try(self, mode):
        net, told = self.office(declines=1, wait=5)
        summary = self.ran(net, mode)
        assert not summary.quiesced and isinstance(summary.waiting, ClockWaiting) and summary.waiting.what == "try"
        failed, release = [("TryFailed", "Work")], [("Launched", "Release"), ("Landed", "Release")]
        assert told == [("Launched", "Work"), *(release + failed if mode is ExecutionMode.CONCURRENT else failed + release)]


# --- the build error -------------------------------------------------------------------------


class TestTheSetting:

    def test_a_place_that_holds_no_nets_has_no_rule(self):
        with pytest.raises(ValueError, match="'Inbox' holds no nets, so it has no stepping rule"):
            Place("Inbox", int, stepping="inner_first")

    def test_the_four_names_and_no_other(self):
        for name in ("inner_first", "take_turns", "outer_first", "passive"):
            assert Place("Desk", Net, nested=True, stepping=name).stepping == name
        with pytest.raises(ValueError):
            Place("Desk", Net, nested=True, stepping="interleaved")

    def test_changing_stepping_from_passive_invalidates_cached_quietness(self):
        from petritype import SubnetPlace

        inner = NetOperations.build(
            [
                Place("In", int, [1]),
                Place("Out", int),
                Transition("Work", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True),
            ],
            exposed=True,
        )
        outer = NetOperations.build([SubnetPlace("Sub", inner, stepping="passive")], exposed=True)
        # First fire settles outer._quiet = True while Sub is passive.
        assert run(NetOperations.fire(outer)) is None
        outer.place_named("Sub").stepping = "inner_first"
        fired = run(NetOperations.fire(outer))
        assert fired is not None and fired.outcome is not None and fired.outcome.landed
        assert inner.place("Out").tokens == [1]
