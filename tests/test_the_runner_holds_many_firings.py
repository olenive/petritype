"""The protocol runner and its firings in flight: ``fire`` and ``step``
answer at launch, the runner holds any number of firings in flight and handles each
request when it arrives with one wake for every firing in flight, the thread limit
is ``load``'s, a ``reset`` or ``load`` lands what has returned and cancels the
rest, and a started net goes one transition at a time beside whatever else is in
flight (PROTOCOL.md §6.3).

Every transition function that matters to an order waits on a gate the test opens, so
no assertion depends on timing.
"""

import asyncio
import threading

import pytest

from petritype import Arcs, Guards, Net, NetOperations, Place, SubnetPlace, Transition, petri_net
from petritype.runner import protocol as wire
from tests.test_a_run_has_a_thread_limit import MACHINES, a_machine_of
from tests.test_runner_owner import (
    AT_REST, MS, THREADS, WHEN, Harness, assert_lines, back, fired, made, methods, note, result, thread_limit, took, told,
)

pytestmark = pytest.mark.asyncio


class Gate:
    """A transition function that waits on its thread until the test opens the gate:
    ``entered`` once it runs, ``open`` to let it return."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, x: int) -> int:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return x * 10

    async def is_entered(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never started"


def double(x: int) -> int:
    return x * 2


def lane(gate: Gate, *, name: str = "lane", tokens=(1,), others=(), inline_others: bool = False,
         auto_concurrency: int = 1, per_thread: int = 1):
    """``Slow`` takes from ``In`` and waits on ``gate``; ``Quick`` takes from
    ``Other``, inline when asked."""

    @petri_net(name=name)
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, list(tokens), port=True),
            Place("Other", int, list(others), port=True),
            Place("Out", int),
            Transition("Slow", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       auto_concurrency=auto_concurrency, per_thread=per_thread),
            Transition("Quick", double, inline=inline_others, inputs=[Arcs.take("x", "Other")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    return factory


def entries(lines, request_id: str) -> list[dict]:
    [answer] = [line for line in lines if line.get("id") == request_id]
    return answer["result"]["firings"]


# --- the requests ----------------------------------------------------------------------------


async def test_a_fire_is_answered_at_launch_and_its_landing_follows_the_answer():
    """Rules 1 to 3: without ``wait`` a transition function on a thread has no status
    in the answer, and its ``landed`` comes after."""
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane")
    assert_lines([
        note("launched", 1, firing=1, transition="Slow", launched_at=WHEN, tokens=[took("x", "In", "1")]),
        note("enabled", 1, transitions=told(Slow=0), threads=thread_limit((1, 1))),
        {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Slow"}], "marking_stamp": 1,
                               "running": False, "running_stamp": 0}},
    ], await h.send("fire", land=False))
    await gate.is_entered()
    gate.open.set()
    assert_lines([
        note("landed", 2, firing=1, transition="Slow", produced=[made("y", "Out", "2", "10")], duration_ms=MS),
        note("enabled", 2, transitions={}, threads=thread_limit()),
    ], await h.land())


async def test_a_named_fire_launches_that_transition_and_no_other():
    """A ``fire`` naming a transition launches it, chosen by no selector: the first
    declared is ``Slow``, and ``Quick`` launches."""
    gate = Gate()
    h = Harness(lane(gate, others=(5,), inline_others=True))
    await h.loaded("lane")
    lines = await h.send("fire", {"transition": "Quick"})
    assert methods(lines) == ["launched", "landed", "enabled", "result"], "an inline transition function lands within the request"
    assert fired(lines) == {"firing": 1, "transition": "Quick", "status": "landed",
                            "produced": [made("y", "Out", "3", "10")]}
    assert result(await h.send("get_state"))["marking"]["places"]["In"]["count"] == 1, "Slow did not fire"


async def test_a_step_launches_a_maximal_step_and_tells_each_inline_landing_before_its_answer():
    """Rules 1 and 3: every transition firable as the step starts, each as often as its
    auto-concurrency allows; inline transition functions land before the answer, in
    launch order."""

    @petri_net(name="inline-pair")
    def inline_pair() -> Net:
        return NetOperations.build([
            Place("A", int, [1, 2]), Place("B", int, [3]), Place("Out", int),
            Transition("Twice", double, inline=True, auto_concurrency=2, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("Once", double, inline=True, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(inline_pair)
    await h.loaded("inline-pair")
    lines = await h.send("step")
    assert methods(lines) == ["launched"] * 3 + ["landed"] * 3 + ["enabled", "result"]
    assert [line["params"]["transition"] for line in lines[:3]] == ["Twice", "Twice", "Once"]
    assert [(entry["firing"], entry["transition"], entry["status"]) for entry in entries(lines, "2")] == [
        (1, "Twice", "landed"), (2, "Twice", "landed"), (3, "Once", "landed"),
    ]
    assert lines[6]["params"]["transitions"] == told(Twice=0, Once=0) and "threads" not in lines[6]["params"]
    assert result(await h.send("step")) == {"firings": [], "marking_stamp": 6, "running": False, "running_stamp": 0}


async def test_a_step_that_waits_is_answered_once_every_firing_it_launched_has_ended():
    """Rule 4: the inline firing lands within the request, the one on a thread when its
    transition function returns, and only then the answer, each firing with its end."""
    gate = Gate()
    h = Harness(lane(gate, others=(5,), inline_others=True))
    await h.loaded("lane")
    lines = await h.send("step", {"wait": True}, land=False)
    assert methods(lines) == ["launched", "launched", "landed", "enabled"], "no answer while Slow is in flight"
    [line] = await h.send("get_state")  # answered meanwhile
    assert line["id"] == "3"
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    assert methods(lines) == ["landed", "enabled", "result"]
    assert [(entry["transition"], entry["status"]) for entry in entries(lines, "2")] == [
        ("Slow", "landed"), ("Quick", "landed"),
    ]


async def test_an_unnamed_fire_whose_turn_falls_inside_is_answered_after_that_firing_ends():
    """Rule 3: a firing in a net inside ends before the answer, which names its net by
    ``path`` and ``nested_id``; other requests are answered while its transition
    function runs."""
    gate = Gate()

    def hold() -> Net:
        return NetOperations.build([
            Place("Crates", int, [1]), Place("Stacked", int),
            Transition("Stack", gate.function, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Stacked")]),
        ])

    @petri_net(name="ship")
    def ship() -> Net:
        return NetOperations.build([SubnetPlace("Hold", hold())])

    h = Harness(ship)
    await h.loaded("ship")
    hold_id = result(await h.send("get_state"))["marking"]["places"]["Hold"]["subnet"]["nested_id"]
    lines = await h.send("fire", land=False)
    assert [line["method"] for line in lines] == ["nested", "enabled", "nested"], "launched and enabled, no answer"
    assert lines[1]["params"]["threads"] == thread_limit((1, 1)) and lines[1]["params"]["transitions"] == {}
    beat = h.owner.beat
    assert beat is not None and beat.in_flight == 1 and beat.longest is not None
    assert (beat.longest.transition, beat.longest.nested_id) == ("Stack", hold_id)
    assert [step.wire() for step in beat.longest.path or []] == [{"place": "Hold"}]
    assert methods(await h.send("describe")) == ["result"]  # answered while the transition function runs
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    assert methods(lines)[-1] == "result" and lines[-1]["id"] == "3"
    assert fired(lines) == {
        "firing": 1, "transition": "Stack", "path": [{"place": "Hold"}], "nested_id": hold_id,
        "status": "landed", "produced": [made("y", "Stacked", "2", "10")],
    }


@pytest.mark.parametrize("named, code, message", [
    ("Nope", "unknown_transition", "firing 'Nope' by name is refused: the net has no transition 'Nope'"),
    ("Quick", "not_enabled", "firing 'Quick' by name is refused: transition 'Quick' is not enabled: no binding"),
], ids=["unknown", "no binding"])
async def test_a_named_fire_that_cannot_launch_is_refused_with_the_reason_and_nothing_changes(named, code, message):
    """Rule 6: an error with the library's reason; the stamp does not move."""
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane")
    assert await h.send("fire", {"transition": named}) == [{"id": "2", "error": {"code": code, "message": message}}]
    assert result(await h.send("get_state"))["marking_stamp"] == 0


async def test_not_enabled_says_switched_off_and_auto_concurrency_reached():
    gate = Gate()
    h = Harness(lane(gate, tokens=(1, 2)))
    await h.loaded("lane")
    await h.send("switch_off", {"transition": "Slow"})
    [line] = await h.send("fire", {"transition": "Slow"})
    assert line["error"]["code"] == "not_enabled" and line["error"]["message"].endswith("is not enabled: switched off")
    await h.send("switch_on", {"transition": "Slow"})
    await h.send("fire", land=False)
    [line] = await h.send("fire", {"transition": "Slow"})
    assert line["error"]["message"].endswith("its auto-concurrency, 1, is reached")
    await gate.is_entered()
    gate.open.set()
    await h.land()


async def test_a_named_fire_outranked_is_refused():
    @petri_net(name="ranked")
    def ranked() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Low", double, inline=True, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("High", double, inline=True, priority=1, inputs=[Arcs.take("x", "B")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(ranked)
    await h.loaded("ranked")
    [line] = await h.send("fire", {"transition": "Low"})
    assert line["error"]["code"] == "outranked"
    assert line["error"]["message"].startswith("firing 'Low' by name is refused: transition 'Low' is outranked")


async def test_a_guard_that_raises_before_launch_is_net_function_failed():
    """Rule 6: never ``internal``; nothing launches."""
    def broken(x: int) -> bool:
        raise RuntimeError("no guard today")

    @petri_net(name="guarded")
    def guarded() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("Out", int),
            Transition("Move", double, guard=Guards.function(broken), inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(guarded)
    await h.loaded("guarded")
    for method, params in (("fire", None), ("fire", {"transition": "Move"}), ("step", None)):
        [line] = await h.send(method, params)
        assert line["error"]["code"] == "net_function_failed", (method, params)
        assert "RuntimeError: no guard today" in line["error"]["message"]


@pytest.mark.parametrize("params, said", [
    ({"wait": 1}, "'wait' must be true or false"),
    ({"transition": 3}, "needs a string 'transition'"),
    ({"path": []}, "fire acts on the outer net: no path or nested_id"),
])
async def test_fire_takes_a_transition_and_wait_and_nothing_else_of_another_kind(params, said):
    h = Harness(lane(Gate()))
    await h.loaded("lane")
    [line] = await h.send("fire", params)
    assert line["error"] == {"code": "invalid_params", "message": said}


# --- the thread limit ----------------------------------------------------------------------


@pytest.mark.parametrize("threads", [0, -1, 1.5, True, "4", [4]])
async def test_load_takes_a_whole_number_of_threads_and_refuses_anything_else(threads):
    """Rule 7."""
    h = Harness(lane(Gate()))
    [line] = await h.send("load", {"net": "lane", "threads": threads})
    assert line["error"]["code"] == "invalid_params" and '"threads"' in line["error"]["message"]


@MACHINES
async def test_load_sets_the_thread_limit_reset_keeps_it_and_the_state_shows_it(monkeypatch, processors):
    a_machine_of(monkeypatch, processors)
    h = Harness(lane(Gate()))
    await h.loaded("lane", threads=3)
    assert result(await h.send("get_state"))["threads"] == {"limit": 3, "in_use": []}
    await h.send("reset")
    assert result(await h.send("get_state"))["threads"] == {"limit": 3, "in_use": []}
    await h.send("load", {"net": "lane"})
    assert result(await h.send("get_state"))["threads"] == {"limit": 16, "in_use": []}, "left out, 16"


async def test_a_state_and_an_enabled_carry_threads_with_its_limit_and_no_capacity():
    """The loaded net's thread limit and threads in use travel as ``threads``,
    ``{"limit": n, "in_use": [...]}``, in a state and in an ``enabled`` where what is
    in use moved, and the reader reads them so; no message carries ``capacity`` for
    them (§5, §7.2)."""
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane", threads=2)
    state = result(await h.send("get_state"))
    assert state["threads"] == {"limit": 2, "in_use": []} and "capacity" not in state
    assert wire.State.model_validate(state).threads == wire.ThreadLimit(limit=2, in_use=[])
    lines = await h.send("fire", {"transition": "Slow"}, land=False)
    [enabled] = [line["params"] for line in lines if line.get("method") == "enabled"]
    assert enabled["threads"] == {"limit": 2, "in_use": [[1, 1]]} and "capacity" not in enabled
    assert wire.Enabled.model_validate(enabled).threads == wire.ThreadLimit(limit=2, in_use=[(1, 1)])
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    [enabled] = [line["params"] for line in lines if line.get("method") == "enabled"]
    assert enabled["threads"] == {"limit": 2, "in_use": []}


async def test_a_transition_whose_transition_function_does_not_fit_waits_for_a_thread_and_is_told_so():
    """Rules 14 to 16: what is in use counts every transition function on a thread,
    whoever launched it; a firable transition with free tokens that does not fit waits
    for a thread, in the state and in ``enabled``; the net's choice passes over it, a
    named fire is refused."""
    gate = Gate()
    h = Harness(lane(gate, others=(5,)))
    await h.loaded("lane", threads=1)
    lines = await h.send("fire", {"transition": "Slow"}, land=False)
    assert lines[1] == note("enabled", 1, transitions={
        "Slow": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False},
        "Quick": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": True},
    }, threads=thread_limit((1, 1), limit=1))
    state = result(await h.send("get_state"))
    assert state["transitions"]["Quick"]["waiting_for_thread"] is True
    assert state["threads"] == {"limit": 1, "in_use": [[1, 1]]}
    assert result(await h.send("fire"))["firings"] == [], "the choice passes over Quick"
    assert result(await h.send("step"))["firings"] == []
    [line] = await h.send("fire", {"transition": "Quick"})
    assert line["error"]["code"] == "waiting_for_thread"
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    assert lines[1]["params"]["transitions"]["Quick"]["waiting_for_thread"] is False


async def test_what_is_in_use_is_told_by_per_thread_in_ascending_order():
    gate, other = Gate(), Gate()

    @petri_net(name="shares")
    def shares() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Tenth", gate.function, per_thread=10, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("Whole", other.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(shares)
    await h.loaded("shares")
    lines = await h.send("step", land=False)
    assert lines[2]["params"]["threads"] == thread_limit((1, 1), (10, 1))
    await gate.is_entered()
    await other.is_entered()
    gate.open.set()
    other.open.set()
    await h.land()


# --- the runner -----------------------------------------------------------------------------


async def test_a_fire_beside_a_running_nets_firing_launches_at_once_and_a_refusal_does_not_stop_the_run():
    """Rule 11."""
    gate = Gate()
    h = Harness(lane(gate, others=(5,), inline_others=True))
    await h.loaded("lane")
    lines = await h.send("start", land=False)
    assert methods(lines) == ["result", "launched", "enabled"], "the run's firing, Slow, in flight"
    lines = await h.send("fire", {"transition": "Quick"}, land=False)
    assert methods(lines) == ["launched", "landed", "enabled", "result"]
    [line] = await h.send("fire", {"transition": "Nope"}, land=False)
    assert line["error"]["code"] == "unknown_transition" and h.owner.running
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    assert methods(lines) == ["landed", "enabled", "execution_stopped"]


async def test_a_run_with_nothing_to_fire_waits_for_a_landing_while_something_is_in_flight():
    """Rule 10: a firing that a ``fire`` launched is in flight, and the run waits for it
    rather than stop; its landing enables the next."""

    @petri_net(name="relay")
    def relay() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Mid", int), Place("Out", int),
            Transition("First", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Mid")]),
            Transition("Second", double, inline=True, inputs=[Arcs.take("x", "Mid")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    gate = Gate()
    h = Harness(relay)
    await h.loaded("relay")
    await h.send("fire", land=False)
    assert await h.send("start", land=False) == [
        {"id": "3", "result": {"status": "started", "marking_stamp": 1, "running": True, "running_stamp": 1}},
    ]
    assert h.owner.running
    await gate.is_entered()
    gate.open.set()
    lines = await h.land()
    assert methods(lines) == ["landed", "enabled", "launched", "landed", "enabled", "execution_stopped"]
    assert lines[3]["params"]["transition"] == "Second"


async def test_reset_cancels_each_firing_in_flight_and_the_new_net_waits_for_its_function():
    """Rule 12: ``failed``, kind ``cancelled``, with ``put_back``, before ``reloaded``; the
    transition function still runs, an abandoned function of the net built next, which
    launches nothing until it returns, its ``abandoned`` entry and its
    ``function_returned`` carrying the generation it was of. It holds its thread until
    its return is told: the threads in use stay across the reset, in the new net's
    state, and is told given back after its ``function_returned``."""
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane")
    await h.send("fire", land=False)
    await gate.is_entered()
    lines = await h.send("reset", land=False)
    assert methods(lines) == ["failed", "enabled", "reloaded", "result"]
    assert lines[0] == note("failed", 2, firing=1, transition="Slow", kind="cancelled",
                            error=lines[0]["params"]["error"], put_back=[back("x", "In", "1")], abandoned=True)
    assert "threads" not in lines[1]["params"], "the abandoned function holds its thread"
    assert lines[2:] == [
        note("reloaded", 2, generation=2, reason="reset"),
        {"id": "3", "result": {"status": "reset", "generation": 2, "marking_stamp": 2, **AT_REST}},
    ]
    assert await h.land() == [], "the cancelled firing's wait ends, of an earlier generation, telling nothing"
    state = result(await h.send("get_state"))
    assert state["threads"] == thread_limit((1, 1))
    [entry] = state["abandoned"]
    assert entry == {"firing": 1, "transition": "Slow", "kind": "cancelled", "launched_at": entry["launched_at"],
                     "generation": 1}
    [line] = await h.send("fire")
    assert line["error"]["code"] == "function_still_running"
    gate.open.set()
    lines = await h.returned()
    assert lines == [
        note("function_returned", 3, firing=1, transition="Slow", generation=1),
        note("enabled", 3, transitions={}, threads=thread_limit()),
    ]
    assert result(await h.send("get_state"))["abandoned"] == []
    assert fired(await h.send("fire", {"wait": True}))["status"] == "landed", "the new net launches again"


def refuse(x: int) -> int:
    raise ValueError("no")


@pytest.mark.parametrize("returns, told", [
    ("well", {"method": "landed"}),
    ("failing", {"method": "failed", "kind": "transition_function"}),
], ids=["well", "failing"])
async def test_reset_lands_what_has_returned_and_cancels_the_rest(returns, told):
    """As every call does, a ``reset`` first lands what has returned, a transition
    function that returned well or one that raised; only the firing still running is
    cancelled."""
    running = Gate()

    @petri_net(name="pair")
    def pair() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Quick", double if returns == "well" else refuse, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("Slow", running.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(pair)
    await h.loaded("pair")
    await h.send("fire", {"transition": "Slow"}, land=False)
    await running.is_entered()
    await h.send("fire", {"transition": "Quick"}, land=False)
    [wake] = h.pending
    landing = await asyncio.wait_for(wake.coroutine, 5)  # Quick returned; nothing landed
    lines = await h.send("reset", land=False)
    assert methods(lines) == [told["method"], "failed", "enabled", "reloaded", "result"]
    quick, slow = lines[0]["params"], lines[1]["params"]
    assert (quick["transition"], quick.get("kind")) == ("Quick", told.get("kind"))
    assert (slow["transition"], slow["kind"]) == ("Slow", "cancelled")
    assert (await h.owner.completed(landing)).lines == [], "a wake of the generation replaced"
    running.open.set()
    assert methods(await h.returned())[0] == "function_returned"


async def test_one_wake_does_for_every_firing_in_flight_and_a_transition_function_started_later_ends_it():
    first, second = Gate(), Gate()

    @petri_net(name="two-lanes")
    def two_lanes() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Early", first.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Late", second.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(two_lanes)
    await h.loaded("two-lanes")
    await h.send("fire", {"transition": "Early"}, land=False)
    [wake] = h.pending
    waiting = asyncio.ensure_future(wake.coroutine)  # as the process runs it: at once
    for _ in range(5):
        await asyncio.sleep(0)
    assert not waiting.done(), "the wake waits, Early's transition function running"
    await h.send("fire", {"transition": "Late"}, land=False)
    assert h.pending == [wake], "one wake for both firings"
    await second.is_entered()
    second.open.set()
    landing = await asyncio.wait_for(waiting, 5)
    h.pending.clear()
    lines = await h._follow(await h.owner.completed(landing), False)
    assert [(line["method"], line["params"].get("transition")) for line in lines] == [
        ("landed", "Late"), ("enabled", None),
    ]
    assert len(h.pending) == 1, "a wake again, Early being in flight"
    await first.is_entered()
    first.open.set()
    assert methods(await h.land()) == ["landed", "enabled"]
    assert h.pending == []


async def test_load_cancels_what_is_in_flight_too():
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane")
    await h.send("fire", land=False)
    await gate.is_entered()
    lines = await h.send("load", {"net": "lane", "threads": THREADS}, land=False)
    assert methods(lines) == ["load_progress", "failed", "enabled", "reloaded", "result"]
    assert lines[1]["params"]["kind"] == "cancelled"
    assert await h.land() == []
    gate.open.set()
    assert methods(await h.returned())[0] == "function_returned"


async def test_the_heartbeat_counts_the_firings_in_flight_and_names_the_one_launched_earliest():
    """The library's reading of the tree, the one a state reads, so the two agree."""
    first, second = Gate(), Gate()

    @petri_net(name="two-lanes")
    def two_lanes() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Early", first.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Late", second.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = Harness(two_lanes)
    await h.loaded("two-lanes")
    await h.send("fire", {"transition": "Early"}, land=False)
    await h.send("fire", {"transition": "Late"}, land=False)
    flying = result(await h.send("get_state"))["transitions"]
    beat = h.owner.beat
    assert beat is not None and (beat.in_flight, beat.abandoned) == (2, 0)
    assert beat.longest is not None and beat.longest.wire() == {
        "firing": 1, "transition": "Early", "launched_at": flying["Early"]["in_flight"][0]["launched_at"],
    }, "as the state tells its launch, with no path or nested id for a firing of the loaded net"
    await first.is_entered()
    first.open.set()
    await h.land(again=False)
    beat = h.owner.beat
    assert beat is not None and beat.in_flight == 1 and beat.longest is not None
    assert (beat.longest.firing, beat.longest.transition) == (2, "Late")
    await second.is_entered()
    second.open.set()
    await h.land()
    beat = h.owner.beat
    assert beat is not None and (beat.in_flight, beat.abandoned, beat.longest) == (0, 0, None)


async def test_the_wait_handed_out_ends_when_the_transition_function_returns_and_lands_nothing_itself():
    """Rule 9: woken by the return itself; the landing is the owner's."""
    gate = Gate()
    h = Harness(lane(gate))
    await h.loaded("lane")
    await h.send("fire", land=False)
    [launch] = h.pending
    task = asyncio.ensure_future(launch.coroutine)
    await gate.is_entered()
    await asyncio.sleep(0)
    assert not task.done(), "the transition function has not returned"
    gate.open.set()
    landing = await asyncio.wait_for(task, 5)
    assert result(await h.send("get_state"))["marking"]["places"]["Out"]["count"] == 0, "nothing landed yet"
    h.pending.clear()
    assert methods((await h.owner.completed(landing)).lines) == ["landed", "enabled"]
