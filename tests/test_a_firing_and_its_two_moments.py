"""A firing, its two moments and its id (stage 3, step 2).

The library records both moments of every firing itself: ``Launched`` as the
tokens are taken, then ``Landed`` as the outputs are placed, or ``Failed``. Each
carries the firing's id, a whole number counted per net from 1, never used twice
in one net: the protocol runner, which builds its net afresh at a reset, carries
the count over, and a copied, unpickled or restored net goes on from its landed
and failed firings. The protocol runner tells what the library recorded, in the fields the library uses.
"""

from unittest.mock import ANY
import asyncio
import pickle
from copy import deepcopy

import pytest

from petritype import ExternalState, Guards, Results, petri_net
from petritype.core import events as core_events
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken, Nested, PathStep
from petritype.core.net_components import (
    Arcs, FiringIds, Net, NetOperations, Place, Transition, TransitionFailedError,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


def increment(x: int) -> int:
    return x + 1


def explode(x: int) -> int:
    raise ValueError(f"cannot take {x}")


def chain(tokens=(1, 2, 3), function=increment) -> Net:
    """``In`` -(Inc)-> ``Out``."""
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Transition("Inc", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ], record_events=True)


def fire(net: Net, n=1) -> None:
    asyncio.run(fire_and_land(net, times=n))


class Hesitant:
    """A token whose first copy raises and whose every later copy is made."""

    def __init__(self) -> None:
        self.copies_asked = 0

    def __deepcopy__(self, memo):
        self.copies_asked += 1
        if self.copies_asked == 1:
            raise RuntimeError("this token cannot be copied yet")
        return Hesitant()


def use(token: Hesitant) -> int:
    return 1


def moments(events) -> list[tuple[str, int]]:
    """Each firing event of the net's own as ``(kind, firing id)``, in order."""
    return [
        (type(event).__name__, event.firing) for event in events
        if isinstance(event, (Launched, Landed, Failed))
    ]


class TestTheId:

    def test_each_firing_gets_the_next_whole_number_of_its_net(self):
        net = chain()
        fire(net, n=None)
        assert moments(net.drain_events()) == [
            ("Launched", 1), ("Landed", 1), ("Launched", 2), ("Landed", 2), ("Launched", 3), ("Landed", 3),
        ]

    def test_a_failed_firing_uses_an_id_and_the_next_firing_gets_the_next(self):
        calls: list[int] = []

        def explode_once(x: int) -> int:
            calls.append(x)
            return explode(x) if len(calls) == 1 else increment(x)

        net = chain(tokens=(1,), function=explode_once)
        with pytest.raises(TransitionFailedError):
            fire(net)
        fire(net)
        assert calls == [1, 1], "the second firing takes the token the first put back"
        assert moments(net.drain_events()) == [("Launched", 1), ("Failed", 1), ("Launched", 2), ("Landed", 2)]

    @pytest.mark.parametrize("how", ["execute_net", "sequential", "concurrent"])
    def test_an_error_before_launch_uses_no_id_so_the_next_firing_gets_the_one_it_would_have_had(self, how):
        """A copy that raises fails no firing: ``Hesitant``'s first copy raises."""
        net = NetOperations.build([
            Place("In", Hesitant, [Hesitant()]),
            Transition("Use", use, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("out", "Out")]),
            Place("Out", int),
        ], record_events=True)

        async def once():
            if how == "execute_net":
                await fire_and_land(net, times=1)
            else:
                await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))

        with pytest.raises(RuntimeError, match="this token cannot be copied yet"):
            asyncio.run(once())
        asyncio.run(once())
        assert moments(net.drain_events()) == [("Launched", 1), ("Landed", 1)]
        assert net.place("Out").tokens == [1]

    def test_the_count_goes_on_whether_or_not_events_are_recorded(self):
        net = chain()
        net.record_events = False
        fire(net, n=2)
        net.record_events = True
        fire(net)
        assert moments(net.drain_events()) == [("Launched", 3), ("Landed", 3)]

    def test_a_copied_an_unpickled_and_a_restored_net_count_on(self):
        Templates.register("Firing Id Chain", lambda: chain())
        try:
            net = Templates.build("Firing Id Chain")
            net.record_events = True
            fire(net, n=2)
            net.drain_events()
            for other in (deepcopy(net), pickle.loads(pickle.dumps(net)), NetJson.restore(NetJson.save(net))):
                other.record_events = True
                fire(other)
                assert moments(other.drain_events()) == [("Launched", 3), ("Landed", 3)], type(other)
            fire(net)
            assert moments(net.drain_events()) == [("Launched", 3), ("Landed", 3)], "the original goes on"
        finally:
            Templates.forget("Firing Id Chain")

    def test_a_net_built_in_place_of_another_goes_on_counting_where_it_stopped(self):
        old, new = chain(), chain()
        fire(old, n=2)
        FiringIds.carry_over(old, new)
        new.drain_events()
        fire(new)
        assert moments(new.drain_events()) == [("Launched", 3), ("Landed", 3)]

    def test_each_net_inside_a_net_counts_its_own_firings(self):
        inner = chain(tokens=(1, 2))
        outer = NetOperations.build([
            Place("Nets", Net, [inner], nested=True),
            Place("Ready", int, [10]),
            Transition("Go", increment, inputs=[Arcs.take("x", "Ready")], outputs=[Arcs.output("out", "Gone")]),
            Place("Gone", int),
        ], record_events=True)
        fire(outer, n=None)
        events = outer.drain_events()
        inside = [(type(e.event).__name__, e.event.firing) for e in events if isinstance(e, Nested)
                  and isinstance(e.event, (Launched, Landed))]
        assert inside == [("Launched", 1), ("Landed", 1), ("Launched", 2), ("Landed", 2)]
        assert moments(events) == [("Launched", 1), ("Landed", 1)], "the outer net counts from 1 too"
        assert all(e.path == (PathStep("Nets", 1, ""),) for e in events if isinstance(e, Nested))

    def test_the_concurrent_run_gives_every_firing_its_own_id(self):
        net = chain(tokens=(1, 2, 3, 4))
        asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        events = net.drain_events()
        launched = [event.firing for event in events if isinstance(event, Launched)]
        landed = [event.firing for event in events if isinstance(event, Landed)]
        assert sorted(launched) == [1, 2, 3, 4] and sorted(landed) == [1, 2, 3, 4]
        position = {(type(event), event.firing): index for index, event in enumerate(events)
                    if isinstance(event, (Launched, Landed))}
        assert all(position[(Launched, firing)] < position[(Landed, firing)] for firing in launched)


class TestTheTwoMoments:

    def test_launched_is_recorded_as_the_tokens_are_taken_before_the_transition_function_runs(self):
        """Told to an observer as it is recorded: the token taken, nothing landed yet."""
        net = chain(tokens=(5,))
        seen = []
        NetOperations.observe(net, lambda event, _path, at: seen.append(
            (event, list(at.place("In").tokens), list(at.place("Out").tokens)),
        ))
        asyncio.run(NetOperations.fire(net, wait=True))
        launched = Launched(1, "Inc", ANY, (LaunchedToken("x", "In", 1, "take"),))
        assert seen[0] == (launched, [], []), "the token taken and nothing landed yet"
        landed, in_place, out_place = seen[1]
        assert landed.firing == 1 and landed.produced == (ArcToken("out", "Out", 2),) and out_place == [6]
        assert net.drain_events() == [launched, landed]

    def test_launched_lists_every_token_taken_or_read_by_arc_in_declaration_order(self):
        def weigh(rates: int, parcels: list[int], others: list[int]) -> int:
            return rates + sum(parcels) + sum(others)

        net = NetOperations.build([
            Place("Rates", int, [100]),
            Place("Receiving", int, [1, 2, 3]),
            Place("Closed", int),
            Place("Others", int),
            Place("Weighed", int),
            Transition("Weigh", weigh, inputs=[
                Arcs.read("rates", "Rates"),
                Arcs.take("parcels", "Receiving", list_of=2),
                Arcs.inhibit("closed", "Closed"),
                Arcs.take("others", "Others", list_of="all"),
            ], outputs=[Arcs.output("weighed", "Weighed")]),
        ], record_events=True)
        fire(net)
        launched, landed = net.drain_events()
        assert launched == Launched(1, "Weigh", ANY, (
            LaunchedToken("rates", "Rates", 1, "read"),
            LaunchedToken("parcels", "Receiving", 2, "take"),
            LaunchedToken("parcels", "Receiving", 3, "take"),
        )), "the inhibitor arc and the arc given no token list nothing"
        assert landed == Landed(1, "Weigh", (ArcToken("weighed", "Weighed", 5),), landed.duration_ms)

    def test_landed_names_the_output_arc_each_token_went_along(self):
        def split(x: int) -> Results:
            return Results(low=x, high=x * 10)

        net = NetOperations.build([
            Place("In", int, [3]),
            Transition("Split", split, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("high", "High"), Arcs.output("low", "Low")]),
            Place("High", int), Place("Low", int),
        ], record_events=True)
        fire(net)
        _launched, landed = net.drain_events()
        assert landed.produced == (ArcToken("high", "High", 2), ArcToken("low", "Low", 3))


class TestAFailure:

    def test_a_transition_function_that_raises_fails_of_kind_transition_function_and_puts_back_what_it_took_not_what_it_read(self):
        def charge(order: int, rate: int) -> int:
            raise ValueError("no rate for that")

        net = NetOperations.build([
            Place("Orders", int, [7]),
            Place("Rates", int, [2]),
            Place("Charged", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders"), Arcs.read("rate", "Rates")],
                       outputs=[Arcs.output("charged", "Charged")]),
        ], record_events=True)
        with pytest.raises(TransitionFailedError):
            fire(net)
        launched, failed = net.drain_events()
        assert launched.tokens == (
            LaunchedToken("order", "Orders", 1, "take"), LaunchedToken("rate", "Rates", 2, "read"),
        )
        assert failed == Failed(1, "Charge", "transition_function", "ValueError: no rate for that", (ArcToken("order", "Orders", 1),))

    def test_a_result_that_cannot_be_placed_fails_of_kind_result(self):
        def wrong(x: int) -> Results:
            return Results(nowhere=x)

        net = chain(tokens=(4,), function=wrong)
        with pytest.raises(TransitionFailedError):
            fire(net)
        launched, failed = net.drain_events()
        assert isinstance(launched, Launched) and failed.kind == "result"
        assert failed.put_back == (ArcToken("x", "In", 1),) and net.place("In").token_ids == (1,)

    def test_a_copy_that_raises_as_the_tokens_are_taken_is_an_error_before_launch_and_nothing_is_recorded(self):
        """It fails no firing, as a guard that raises fails none: the caller meets the
        copy's own error, and no ``Launched`` or ``Failed`` is recorded."""
        class Fragile:
            def __deepcopy__(self, memo):
                raise RuntimeError("this token cannot be copied")

        def look(order: str, view: Fragile) -> str:
            return order

        net = NetOperations.build([
            Place("Orders", str, ["Order"]),
            Place("Views", Fragile, [Fragile()]),
            Place("Done", str),
            Transition("Look", look, inputs=[Arcs.take("order", "Orders"), Arcs.read("view", "Views")],
                       outputs=[Arcs.output("done", "Done")]),
        ], record_events=True)
        with pytest.raises(RuntimeError, match="this token cannot be copied") as raised:
            fire(net)
        assert not isinstance(raised.value, TransitionFailedError), "no firing failed"
        assert net.drain_events() == []
        assert net.place("Orders").token_ids == (1,) and net.place("Views").token_ids == (2,)


class TestNoOnePieceFiring:

    def test_neither_the_library_nor_the_wire_has_a_firing_told_in_one_piece(self):
        assert not hasattr(core_events, "Fired")
        assert not hasattr(wire, "Fired")
        assert "fired" not in {model.method for model in vars(wire).values()
                               if isinstance(model, type) and issubclass(model, wire.Notification)
                               and model is not wire.Notification and hasattr(model, "method")}


# --- the protocol runner -------------------------------------------------------------------


@petri_net(name="counter")
def counter():
    return chain(tokens=(1, 2))


ASKED: list[int] = []


def changeable(x: int) -> bool:
    """Passes the first time it is asked, raises the second."""
    ASKED.append(x)
    if len(ASKED) % 2 == 0:
        raise RuntimeError("the guard changed its mind")
    return True


@petri_net(name="fickle")
def fickle():
    return NetOperations.build([
        Place("In", int, [1]),
        Transition("Inc", increment, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")],
                   guard=Guards.function(changeable),
                   # The guard reads how often it was asked, which the net does not hold.
                   reads_external_state=ExternalState(what="how often it was asked")),
        Place("Out", int),
    ])


class Wire:
    """An owner driven inline: ids "1", "2", ..., every launch it hands out followed in
    the order handed out, each landed as its wait ends."""

    def __init__(self, *factories):
        self.owner = Owner(Registry.from_factories(factories))
        self.sent = 0

    def send(self, method: str, params: dict | None = None) -> list[dict]:
        self.sent += 1
        request = {"id": str(self.sent), "method": method, **({"params": params} if params else {})}

        async def go():
            out = await self.owner.handle(request)
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await self.owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        return asyncio.run(go())


def told(lines: list[dict], method: str) -> list[dict]:
    return [line["params"] for line in lines if line.get("method") == method]


class TestTheRunnerTellsWhatTheLibraryRecorded:
    """Each ``fire`` waits (``"wait": true``), so its answer follows its lines."""

    def test_a_fire_tells_launched_then_enabled_then_landed_and_answers_with_the_firing(self):
        runner = Wire(counter)
        runner.send("load", {"net": "counter"})
        lines = runner.send("fire", {"wait": True})
        assert [line.get("method", "result") for line in lines] == ["launched", "enabled", "landed", "enabled", "result"]
        launched, landed = told(lines, "launched")[0], told(lines, "landed")[0]
        assert launched["firing"] == landed["firing"] == 1
        assert launched["tokens"] == [{"arc": "x", "place": "In", "id": "1", "does": "take"}]
        assert landed["produced"] == [{"arc": "out", "place": "Out", "id": "3", "label": "2"}]
        assert told(lines, "enabled")[0]["transitions"] == {
            "Inc": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False},
        }, "the transition in flight is not enabled"
        assert lines[-1]["result"]["firings"] == [
            {"firing": 1, "transition": "Inc", "status": "landed", "produced": landed["produced"]},
        ]

    def test_the_log_carries_each_firings_id(self):
        runner = Wire(counter)
        runner.send("load", {"net": "counter"})
        runner.send("fire", {"wait": True})
        runner.send("fire", {"wait": True})
        entries = runner.send("get_log")[-1]["result"]["entries"]
        assert [(entry["seq"], entry["firing"]) for entry in entries] == [(1, 1), (2, 2)]

    def test_a_reset_carries_the_count_over_so_no_id_is_used_twice(self):
        runner = Wire(counter)
        runner.send("load", {"net": "counter"})
        runner.send("fire", {"wait": True})
        runner.send("fire", {"wait": True})
        runner.send("reset")
        lines = runner.send("fire", {"wait": True})
        [answered] = lines[-1]["result"]["firings"]
        assert told(lines, "launched")[0]["firing"] == 3 and answered["firing"] == 3

    def test_a_failed_firing_is_told_with_its_kind_and_the_tokens_put_back(self):
        @petri_net(name="breaks")
        def breaks():
            return chain(tokens=(1,), function=explode)

        runner = Wire(breaks)
        runner.send("load", {"net": "breaks"})
        lines = runner.send("fire", {"wait": True})
        [failed] = told(lines, "failed")
        assert failed["firing"] == 1 and failed["kind"] == "transition_function"
        assert failed["put_back"] == [{"arc": "x", "place": "In", "id": "1"}]
        assert lines[-1]["result"] == {
            "firings": [{"firing": 1, "transition": "Inc", "status": "failed", "kind": "transition_function",
                         "error": "ValueError: cannot take 1"}],
            "marking_stamp": failed["marking_stamp"], "running": False, "running_stamp": 0,
        }

    def test_a_launch_that_raises_before_taking_anything_is_told_nothing(self):
        """The guard's error is the request's, ``net_function_failed``: no firing
        launched, so none failed."""
        ASKED.clear()
        runner = Wire(fickle)
        runner.send("load", {"net": "fickle"})
        lines = runner.send("fire", {"wait": True})
        assert [line.get("method", "error") for line in lines] == ["error"], "no launched and no failed made up"
        assert lines[-1]["error"] == {"code": "net_function_failed", "message": (
            "a firing met an error before any launch: RuntimeError: the guard changed its mind"
        )}
        state = runner.send("get_state")[-1]["result"]
        assert state["marking"]["places"]["In"]["count"] == 1, "nothing was taken"
