"""Tests for readers and takers, selector ordering, ContextVar-scoped EncapsulatedNets,
and cancellation cleanup in ExecutionMode.CONCURRENT, and for ``Fire`` commands held
to the same rule. Readers share, takers are alone (``HeldTokens``): an arc that takes
needs its token alone, and the token leaves its place at launch; a read arc holds its
token, shared, until its firing lands, and a taker passes over it for the oldest free
token."""

import asyncio
import datetime
from dataclasses import dataclass
from typing import Awaitable, Callable, Union

import pytest

from petritype import (
    CarrierBusyError, Clock, ExternalState, Firing, FreeTokenWaiting, ManualTime, Results, TokensBeingReadError,
    TransitionStatuses,
)
from petritype.core.net_components import (
    Key,
    Arcs,
    Counts,
    FiringCounts,
    HeldByFiringError,
    Net,
    NetOperations,
    NetParams,
    Transition,
    Place,
    NestedNets,
    NotEnabledError,
    TransitionFailedError,
)
from petritype.core.filters import Filters, Guards
from petritype.core.priorities import Selectors
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner, TooManyFiringsError
from firing_helpers import fire_and_land, land_in_flight, run_one, set_from_a_thread, until


@dataclass
class Box:
    kind: str
    value: int


@pytest.mark.asyncio
async def test_two_takes_of_the_same_token_are_serialized():
    """Each takes the one box and puts a new one back: the second waits for the first's."""
    active = 0
    max_active = 0
    order: list[str] = []

    async def m1(box: Box, _g: int) -> Results:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        order.append("m1_start")
        await asyncio.sleep(0.02)
        order.append("m1_end")
        active -= 1
        return Results(out=box.value + 10, box=Box(box.kind, box.value + 10))

    async def m2(box: Box, _g: int) -> Results:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        order.append("m2_start")
        await asyncio.sleep(0.02)
        order.append("m2_end")
        active -= 1
        return Results(out=box.value + 100, box=Box(box.kind, box.value + 100))

    net = NetOperations.build(
        [
            Place("Shared", Box, tokens=[Box("x", 1)]),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "M1", m1,
                inputs=[Arcs.take("box", "Shared"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("box", "Shared")],
            ),
            Transition(
                "M2", m2,
                inputs=[Arcs.take("box", "Shared"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("box", "Shared")],
            ),
        ]
    )
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert max_active == 1
    assert order == ["m1_start", "m1_end", "m2_start", "m2_end"]
    assert net.place_named("Shared").tokens == [Box("x", 111)]
    assert net.place_named("Out").tokens == [11, 111]


@pytest.mark.asyncio
async def test_a_take_and_a_read_of_the_same_token_are_serialized():
    """The writer takes the box and puts a new one back; the reader reads the new one."""
    active = 0
    max_active = 0
    seen_by_reader: list[int] = []

    async def writer(box: Box, _g: int) -> Results:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return Results(out=1, box=Box(box.kind, 42))

    async def reader(box: Box, _g: int) -> int:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        seen_by_reader.append(box.value)
        active -= 1
        return 2

    net = NetOperations.build(
        [
            Place("Shared", Box, tokens=[Box("x", 0)]),
            Place("GW", int, tokens=[1]),
            Place("GR", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "Writer", writer,
                inputs=[Arcs.take("box", "Shared"), Arcs.take("_g", "GW")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("box", "Shared")],
            ),
            Transition(
                "Reader", reader,
                inputs=[Arcs.read("box", "Shared"), Arcs.take("_g", "GR")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert max_active == 1
    assert seen_by_reader == [42]


@pytest.mark.asyncio
async def test_read_and_read_on_same_token_run_in_parallel():
    r1_entered = asyncio.Event()
    r2_entered = asyncio.Event()

    async def r1(box: Box, _g: int) -> int:
        r1_entered.set()
        await asyncio.wait_for(r2_entered.wait(), timeout=5.0)
        return box.value

    async def r2(box: Box, _g: int) -> int:
        r2_entered.set()
        await asyncio.wait_for(r1_entered.wait(), timeout=5.0)
        return box.value

    net = NetOperations.build(
        [
            Place("Shared", Box, tokens=[Box("x", 7)]),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "R1", r1,
                inputs=[Arcs.read("box", "Shared"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Transition(
                "R2", r2,
                inputs=[Arcs.read("box", "Shared"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert net.place_named("Out").tokens == [7, 7]


@pytest.mark.asyncio
async def test_takes_of_different_tokens_of_one_place_run_in_parallel():
    """Mirrors wildlife.py: a keyed take of the deer that puts a new one back and a
    keyed take of the bird in the same place take distinct tokens and run concurrently."""
    deer_entered = asyncio.Event()
    bird_entered = asyncio.Event()

    async def decline_deer(deer: Box, _g: int) -> Results:
        deer_entered.set()
        await asyncio.wait_for(bird_entered.wait(), timeout=5.0)
        return Results(log=deer.value - 1, deer=Box(deer.kind, deer.value - 1))

    async def migrate_bird(bird: Box) -> Box:
        bird_entered.set()
        await asyncio.wait_for(deer_entered.wait(), timeout=5.0)
        return bird

    net = NetOperations.build(
        [
            Place(
                "Forest",
                Box,
                tokens=[Box("Deer", 10), Box("Bird", 5)],
                keys={"kind": Key(lambda b: b.kind, kind=str)},
            ),
            Place("Tick", int, tokens=[1]),
            Place("Wetland", Box),
            Place("Log", int),
            Transition(
                "Decline", decline_deer,
                inputs=[Arcs.take("deer", "Forest", filter=Filters.equal("kind", "Deer")), Arcs.take("_g", "Tick")],
                outputs=[Arcs.output("log", "Log"), Arcs.output("deer", "Forest")],
            ),
            Transition(
                "Migrate", migrate_bird,
                inputs=[Arcs.take("bird", "Forest", filter=Filters.equal("kind", "Bird"))],
                outputs=[Arcs.output("wetland", "Wetland")],
            ),
        ]
    )
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert net.place_named("Forest").tokens == [Box("Deer", 9)]
    assert net.place_named("Wetland").tokens == [Box("Bird", 5)]


@pytest.mark.asyncio
async def test_a_taker_passes_over_a_read_token_for_the_oldest_free_one():
    """Place P has [tok1, tok2]. A read arc holds tok1; Consume, which takes, passes over
    it and takes tok2 while the read is in flight, rather than waiting for the front
    token, then tok1 once the read has landed. The read lands only once
    tok2 is taken, so waiting for the front token would never end."""
    took_the_free_one = asyncio.Event()
    reader_done = False
    consumed: list[tuple[int, bool]] = []

    async def read_front(box: Box, _g: int) -> int:
        nonlocal reader_done
        await took_the_free_one.wait()
        reader_done = True
        return box.value

    def consume(box: Box) -> int:
        consumed.append((box.value, reader_done))
        took_the_free_one.set()
        return box.value

    net = NetOperations.build(
        [
            Place("P", Box, tokens=[Box("a", 1), Box("b", 2)]),
            Place("Gate", int, tokens=[1]),
            Place("Log", int),
            Place("Out", int),
            Transition(
                "Read", read_front,
                inputs=[Arcs.read("box", "P"), Arcs.take("_g", "Gate")],
                outputs=[Arcs.output("log", "Log")],
            ),
            Transition(
                "Consume", consume,
                inputs=[Arcs.take("box", "P")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), timeout=5.0)
    assert summary.quiesced is True
    assert consumed == [(2, False), (1, True)], "tok2 while tok1 was read, then tok1"
    assert net.place_named("Log").tokens == [1]


@pytest.mark.asyncio
async def test_a_reset_arc_waits_for_a_read_of_one_of_its_tokens():
    reader_done = False
    taken_values: list[int] = []

    async def read_one(box: Box, _g: int) -> int:
        nonlocal reader_done
        await asyncio.sleep(0.02)
        reader_done = True
        return 1

    async def take_all(boxes: list[Box], _g: int) -> int:
        assert reader_done is True, "Clear ran while a token in the place was read!"
        taken_values.extend(b.value for b in boxes)
        return len(boxes)

    net = NetOperations.build(
        [
            Place("P", Box, tokens=[Box("a", 1), Box("b", 2)], keys={"kind": Key(lambda b: b.kind, kind=str)}),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "Read", read_one,
                inputs=[Arcs.read("box", "P", filter=Filters.equal("kind", "b")), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Transition(
                "Clear", take_all,
                inputs=[Arcs.take("boxes", "P", list_of="all"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert taken_values == [1, 2]

    # Two survey arcs of one place hold its tokens, shared, and run in parallel.
    first_entered = asyncio.Event()
    second_entered = asyncio.Event()

    async def first_survey(boxes: list[Box], _g: int) -> int:
        first_entered.set()
        await asyncio.wait_for(second_entered.wait(), timeout=5.0)
        return len(boxes)

    async def second_survey(boxes: list[Box], _g: int) -> int:
        second_entered.set()
        await asyncio.wait_for(first_entered.wait(), timeout=5.0)
        return len(boxes)

    net2 = NetOperations.build(
        [
            Place("P", Box, tokens=[Box("a", 1)]),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "S1", first_survey,
                inputs=[Arcs.read("boxes", "P", list_of="all"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Transition(
                "S2", second_survey,
                inputs=[Arcs.read("boxes", "P", list_of="all"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    summary2 = await Runner.run(RunContext(net=net2, mode=ExecutionMode.CONCURRENT))
    assert summary2.quiesced is True
    assert net2.place_named("Out").tokens == [1, 1]


@pytest.mark.asyncio
async def test_atomic_multi_token_acquisition_avoids_deadlock():
    """T1 needs (P1, P2) and T2 needs (P2, P1) exclusively; atomic pre-launch
    acquisition guarantees no deadlock and no concurrent overlap."""
    active = 0
    max_active = 0

    async def work_ab(a: Box, b: Box, _g: int) -> Results:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return Results(out=a.value + b.value + 2, a=Box(a.kind, a.value + 1), b=Box(b.kind, b.value + 1))

    async def work_ba(b: Box, a: Box, _g: int) -> Results:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return Results(out=a.value + b.value + 20, b=Box(b.kind, b.value + 10), a=Box(a.kind, a.value + 10))

    net = NetOperations.build(
        [
            Place("P1", Box, tokens=[Box("p1", 0)]),
            Place("P2", Box, tokens=[Box("p2", 0)]),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "AB", work_ab,
                inputs=[Arcs.take("a", "P1"), Arcs.take("b", "P2"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("a", "P1"), Arcs.output("b", "P2")],
            ),
            Transition(
                "BA", work_ba,
                inputs=[Arcs.take("b", "P2"), Arcs.take("a", "P1"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out"), Arcs.output("b", "P2"), Arcs.output("a", "P1")],
            ),
        ]
    )
    summary = await asyncio.wait_for(
        Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), timeout=5.0
    )
    assert summary.quiesced is True
    assert summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert max_active == 1
    assert net.place_named("P1").tokens == [Box("p1", 11)]
    assert net.place_named("P2").tokens == [Box("p2", 11)]


@pytest.mark.asyncio
async def test_concurrent_mode_honours_priority_tie_break_and_custom_selector():
    # 1. Priority: High declared AFTER Low must win the single token.
    net_prio = NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("LowOut", int),
            Place("HighOut", int),
            Transition(
                "Low", lambda x: x, priority=1,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("lowout", "LowOut")],
            ),
            Transition(
                "High", lambda x: x, priority=10,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("highout", "HighOut")],
            ),
        ]
    )
    await Runner.run(RunContext(net=net_prio, mode=ExecutionMode.CONCURRENT))
    assert net_prio.place_named("HighOut").tokens == [1]
    assert net_prio.place_named("LowOut").tokens == []

    # 2. tie_break="last_declared": Second wins over First on equal priority.
    net_last = NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("Out1", int),
            Place("Out2", int),
            Transition("First", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out1", "Out1")]),
            Transition("Second", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out2", "Out2")]),
        ],
        tie_break="last_declared",
    )
    await Runner.run(RunContext(net=net_last, mode=ExecutionMode.CONCURRENT))
    assert net_last.place_named("Out2").tokens == [1]
    assert net_last.place_named("Out1").tokens == []

    # 3. The net's own selector: always pick "Picked".
    net_sel = NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("AOut", int),
            Place("PickedOut", int),
            Transition("A", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("aout", "AOut")]),
            Transition(
                "Picked", lambda x: x,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("pickedout", "PickedOut")],
            ),
        ],
        transition_selector=Selectors.function(lambda names: "Picked", name="picked"),
    )
    await Runner.run(RunContext(net=net_sel, mode=ExecutionMode.CONCURRENT))
    assert net_sel.place_named("PickedOut").tokens == [1]
    assert net_sel.place_named("AOut").tokens == []

    # 4. Priority also honoured in run_indefinitely, paced.
    net_paced = NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("LowOut", int),
            Place("HighOut", int),
            Transition(
                "Low", lambda x: x, priority=1,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("lowout", "LowOut")],
            ),
            Transition(
                "High", lambda x: x, priority=10,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("highout", "HighOut")],
            ),
        ]
    )
    stop = asyncio.Event()

    def stopper(_event, _path, g: Net):
        if g.place_named("HighOut").tokens or g.place_named("LowOut").tokens:
            stop.set()

    NetOperations.observe(net_paced, stopper)
    await Runner.run_indefinitely(
        RunContext(net=net_paced, mode=ExecutionMode.CONCURRENT, stop=stop),
        pace=0.01,
    )
    assert net_paced.place_named("HighOut").tokens == [1]
    assert net_paced.place_named("LowOut").tokens == []


@pytest.mark.asyncio
async def test_encapsulated_nets_note_is_scoped_to_offending_concurrent_transition_function():
    """Two concurrent transition functions of read arcs hold the same encapsulated
    inner net. Bad tries NestedNets.put on a private place, which a transition
    function that only read the token carrying the net may not write, and catches the
    HeldByFiringError; Good does nothing illegal. Bad's firing must fail with
    HeldByFiringError, while Good's firing completes cleanly without being tainted."""
    both_started = asyncio.Event()
    good_done = asyncio.Event()
    started = 0

    inner = NetOperations.build(
        [
            Place("Port", int, port=True),
            Place("Private", int),
        ]
    )

    async def good_function(net: Net, _g: int) -> str:
        nonlocal started
        started += 1
        if started == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=5.0)
        # Wait slightly so Bad's violation happens while Good is still holding `net`.
        await asyncio.sleep(0.02)
        good_done.set()
        return "good_ok"

    async def bad_function(net: Net, _g: int) -> str:
        nonlocal started
        started += 1
        if started == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=5.0)
        try:
            NestedNets.put(net, "Private", [999])
        except HeldByFiringError:
            pass
        # Wait until Good has finished and settled before Bad settles, so Good runs
        # its settle() AFTER Bad triggered EncapsulatedNets.note!
        await asyncio.wait_for(good_done.wait(), timeout=5.0)
        await asyncio.sleep(0.02)
        return "bad_returned"

    outer = NetOperations.build(
        [
            Place("Nets", Net, tokens=[inner], nested=True, stepping="passive"),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("GoodOut", str),
            Place("BadOut", str),
            Transition(
                "Good", good_function,
                inputs=[Arcs.read("net", "Nets"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("goodout", "GoodOut")],
            ),
            Transition(
                "Bad", bad_function,
                inputs=[Arcs.read("net", "Nets"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("badout", "BadOut")],
            ),
        ]
    )

    with pytest.raises(TransitionFailedError) as exc_info:
        await Runner.run(RunContext(net=outer, mode=ExecutionMode.CONCURRENT))
    # Good must have succeeded and deposited its output; only Bad failed!
    assert outer.place_named("GoodOut").tokens == ["good_ok"]
    assert outer.place_named("BadOut").tokens == []
    assert exc_info.value.transition_name == "Bad"
    assert isinstance(exc_info.value.__cause__, HeldByFiringError)
    assert not inner._held_by_firing


@pytest.mark.asyncio
async def test_cancellation_awaits_async_transition_function_cleanup_before_returning():
    started = asyncio.Event()
    cleaned_up = False

    async def slow(x: int) -> int:
        nonlocal cleaned_up
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            cleaned_up = True
        return x

    net = NetOperations.build(
        [
            Place("In", int, tokens=[1]),
            Place("Out", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        ]
    )
    task = asyncio.ensure_future(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # Cleanup ran BEFORE run_to_completion exited (no extra sleep(0) needed).
    assert cleaned_up is True
    assert net.in_flight == set()


# --- a Fire command is held to the tokens the firings in flight hold --------------------------


class WatchedInbox(asyncio.Queue):
    """An inbox that tells when a drain has emptied it: ``drained`` is set each time
    ``get_nowait`` finds it empty, which ``Runner.drain_inbox`` does as it finishes."""

    def __init__(self):
        super().__init__()
        self.drained = asyncio.Event()

    def get_nowait(self):
        try:
            return super().get_nowait()
        except asyncio.QueueEmpty:
            self.drained.set()
            raise


async def through_the_loops_drain(inbox: WatchedInbox, command) -> None:
    """Put ``command`` on the inbox and wait until the running loop's own drain has
    applied it."""
    inbox.drained.clear()
    inbox.put_nowait(command)
    await asyncio.wait_for(inbox.drained.wait(), timeout=5.0)


def reader_and_taker(
    look, *more, take_guard=None, params=None, boxes=None, gates=1, take=lambda box: box, exposed=False,
    look_limit=None, clock=None,
) -> Net:
    """``Look`` (``look``, first declared, with the real-time limit ``look_limit`` if
    one is given) reads the front token of ``P``, ``boxes`` or one box, once for each
    of its ``gates``; ``Take`` (``take``, guarded by ``take_guard``) consumes a token
    into ``Gone``. ``more`` are further nodes and arcs, ``params`` the net's
    parameters and ``clock`` its clock."""
    return NetOperations.build(
        [
            Place("P", Box, tokens=list(boxes) if boxes is not None else [Box("a", 1)]),
            Place("G", int, tokens=[1] * gates),
            Place("Log", int),
            Place("Gone", Box),
            Transition(
                "Look", look,
                inputs=[Arcs.read("box", "P"), Arcs.take("_g", "G")],
                outputs=[Arcs.output("log", "Log")],
                **({} if look_limit is None else {"real_time_limit": look_limit}),
            ),
            Transition(
                "Take", take, guard=take_guard,
                inputs=[Arcs.take("box", "P")],
                outputs=[Arcs.output("gone", "Gone")],
            ),
            *more,
        ],
        params=params,
        exposed=exposed,
        clock=clock,
    )


def allowed(take: bool) -> bool:
    return take


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
async def test_fire_of_a_taker_is_refused_naming_the_reader_while_its_token_is_read(strict, caplog):
    """The Fire is refused with a reason, never silently skipped:
    raised under ``strict``, else dropped and logged, as a command the net cannot take
    at that moment is. The refusal is ``TokensBeingReadError``, naming the firing that
    reads the token."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return box.value

    net = reader_and_taker(look)
    ctx = RunContext(
        net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue(), strict=strict,
        error_after_n_firings=1,
    )
    # The cap stops the sweep after Look, so only the Fire could take the token.
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    ctx.inbox.put_nowait(Fire("Take"))
    if strict:
        with pytest.raises(TokensBeingReadError) as refused:
            Runner.drain_inbox(ctx)
        message = str(refused.value)
        assert (refused.value.transition, refused.value.holder, refused.value.firing) == ("Take", "Look", 1)
    else:
        with caplog.at_level("WARNING", logger="petritype.runtime"):
            assert Runner.drain_inbox(ctx) == 0
        message = caplog.text
    assert "firing 'Take' by name" in message and "transition 'Look' reads a token it would take" in message
    # The fuse, spent by Look, is not touched.
    assert net.place_named("P").tokens == [Box("a", 1)]
    assert net.place_named("Gone").tokens == []
    assert ctx.n_launched == 1
    assert net.in_flight == {"Look"}

    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    assert summary.transition_counts == {"Look": Counts(reserved=1, launched=1, landed=1)}
    assert net.place_named("P").tokens == [Box("a", 1)]


@pytest.mark.asyncio
async def test_fire_from_the_loops_inbox_waits_for_the_reader_to_land_then_fires():
    """A Fire that ``run_indefinitely`` itself drains from the inbox."""
    started = asyncio.Event()
    release = asyncio.Event()
    landed = asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return box.value

    # Take's guard passes only while the parameter ``take`` is set, which it is only while a
    # Fire of Take is being applied, so the sweep never takes.
    net = reader_and_taker(look, take_guard=Guards.function(allowed), params={"take": False})

    gone = asyncio.Event()

    def watch(_event, _path, g: Net):
        if FiringCounts.of_transition(g, "Look").landed:
            landed.set()
        if FiringCounts.of_transition(g, "Take").landed:
            gone.set()

    NetOperations.observe(net, watch)
    inbox = WatchedInbox()
    stop = asyncio.Event()
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=inbox, stop=stop)
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    NetParams.set(net, "take", True)
    await through_the_loops_drain(inbox, Fire("Take"))
    NetParams.set(net, "take", False)
    assert net.place_named("P").tokens == [Box("a", 1)], "taken while Look was reading it"
    assert net.place_named("Gone").tokens == []
    assert FiringCounts.of_transition(net, "Take") == Counts(), "the Fire launched nothing"

    release.set()
    await asyncio.wait_for(landed.wait(), timeout=5.0)
    NetParams.set(net, "take", True)
    await through_the_loops_drain(inbox, Fire("Take"))
    NetParams.set(net, "take", False)
    # Launched by the Fire, in the input step, while its guard passes: the sweep never takes.
    assert FiringCounts.of_transition(net, "Take").launched == 1
    assert net.place_named("P").tokens == []
    await asyncio.wait_for(gone.wait(), timeout=5.0)  # it lands with the round's firings
    assert net.place_named("Gone").tokens == [Box("a", 1)]

    stop.set()
    await asyncio.wait_for(run, timeout=5.0)


@pytest.mark.asyncio
async def test_fire_of_a_reader_runs_beside_a_reader_of_the_same_token_in_flight():
    started = asyncio.Event()
    release = asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return box.value

    def glance(box: Box, _g: int) -> int:
        return box.value * 10

    net = NetOperations.build(
        [
            Place("Shared", Box, tokens=[Box("x", 7)]),
            Place("G1", int, tokens=[1]),
            Place("G2", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "Look", look,
                inputs=[Arcs.read("box", "Shared"), Arcs.take("_g", "G1")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Transition(
                "Glance", glance,
                inputs=[Arcs.read("box", "Shared"), Arcs.take("_g", "G2")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    )
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    ctx.inbox.put_nowait(Fire("Glance"))
    assert Runner.drain_inbox(ctx) == 1
    assert net.in_flight == {"Look", "Glance"}, "launched beside Look, reading the same token"
    assert net.place_named("Out").tokens == [], "nothing lands in the input step"

    release.set()
    await asyncio.wait_for(run, timeout=5.0)
    assert net.place_named("Out").tokens == [7, 70], "the run lands both, in the order launched"


@pytest.mark.asyncio
async def test_fire_takes_another_token_of_a_place_while_one_of_its_tokens_is_read():
    started = asyncio.Event()
    release = asyncio.Event()

    async def count_deer(deer: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return deer.value

    def clear_all(boxes: list[Box]) -> int:
        return len(boxes)

    net = NetOperations.build(
        [
            Place(
                "Forest", Box, tokens=[Box("Deer", 10), Box("Bird", 5)], keys={"kind": Key(lambda b: b.kind, kind=str)},
            ),
            Place("Tick", int, tokens=[1]),
            Place("Log", int),
            Place("Wetland", Box),
            Transition(
                "Count", count_deer,
                inputs=[Arcs.read("deer", "Forest", filter=Filters.equal("kind", "Deer")), Arcs.take("_g", "Tick")],
                outputs=[Arcs.output("log", "Log")],
            ),
            Transition(
                "Migrate", lambda bird: bird,
                inputs=[Arcs.take("bird", "Forest", filter=Filters.equal("kind", "Bird"))],
                outputs=[Arcs.output("wetland", "Wetland")],
            ),
            Transition(
                "Clear", clear_all,
                inputs=[Arcs.take("boxes", "Forest", list_of="all")],
                outputs=[Arcs.output("log", "Log")],
            ),
        ]
    )
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    ctx.inbox.put_nowait(Fire("Clear"))
    ctx.inbox.put_nowait(Fire("Migrate"))
    assert Runner.drain_inbox(ctx) == 1, "Clear needs the whole place, one of whose tokens Count holds"
    assert FiringCounts.by_transition(net) == {
        "Count": Counts(reserved=1, launched=1), "Migrate": Counts(reserved=1, launched=1), "Clear": Counts(),
    }
    assert net.place_named("Forest").tokens == [Box("Deer", 10)], "the bird taken"

    release.set()
    await asyncio.wait_for(run, timeout=5.0)
    assert FiringCounts.by_transition(net) == {
        "Count": Counts(reserved=1, launched=1, landed=1), "Migrate": Counts(reserved=1, launched=1, landed=1), "Clear": Counts(),
    }
    assert net.place_named("Wetland").tokens == [Box("Bird", 5)]
    assert net.place_named("Forest").tokens == [Box("Deer", 10)]


@pytest.mark.asyncio
async def test_fire_takes_the_token_it_was_checked_by():
    """Once the Fire's check has chosen its token, the key of another token in the place
    changes, so that binding again would choose that token: the Fire takes the one it
    checked. Take's guard makes the window: handed the token the check chose, the first
    time it is asked it turns the bird in front, in the place, into a deer."""
    def take_guard(deer: Box) -> bool:
        front = net.place_named("Forest").tokens[0]
        if front.kind == "Bird":
            front.kind = "Deer"
        return True

    net = NetOperations.build(
        [
            Place(
                "Forest", Box, tokens=[Box("Bird", 1), Box("Deer", 2)], keys={"kind": Key(lambda b: b.kind, kind=str)},
            ),
            Place("Gone", Box),
            Transition(
                "Take", lambda deer: deer, guard=Guards.function(take_guard),
                inputs=[Arcs.take("deer", "Forest", filter=Filters.equal("kind", "Deer"))],
                outputs=[Arcs.output("gone", "Gone")],
                # The guard changes a token behind the net's back, which the net cannot follow.
                reads_external_state=ExternalState(what="a token it changes in place"),
            ),
        ],
    )
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(Fire("Take"))
    assert Runner.drain_inbox(ctx) == 1
    await land_in_flight(net)
    assert net.place_named("Gone").tokens == [Box("Deer", 2)]
    assert net.place_named("Forest").tokens == [Box("Deer", 1)], "the token changed after the check stays"


@pytest.mark.asyncio
async def test_fire_leaves_the_loops_firings_in_flight():
    """A Fire's firing is in flight beside the loop's, and a second Fire of one of
    those, in the same drain, is refused, its auto-concurrency reached."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(x: int) -> int:
        started.set()
        await release.wait()
        return x

    net = NetOperations.build(
        [
            Place("In", int, tokens=[1, 2]),
            Place("Q", int, tokens=[7]),
            Place("Out", int),
            Transition(
                "Slow", slow,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
            ),
            Transition("Quick", lambda x: x, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("out", "Out")]),
        ]
    )
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    ctx.inbox.put_nowait(Fire("Quick"))
    ctx.inbox.put_nowait(Fire("Slow"))
    assert Runner.drain_inbox(ctx) == 1
    assert net.in_flight == {"Slow", "Quick"}
    assert net.place_named("In").tokens == [2], "Slow, in flight, not fired again"

    release.set()
    await asyncio.wait_for(run, timeout=5.0)
    assert net.place_named("Out").tokens == [1, 7], "the run lands both, in the order launched"


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cancelled", "failed"])
async def test_what_the_loops_firings_hold_goes_with_the_loop_however_it_ends(ending):
    started = asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await asyncio.Event().wait()  # never lands
        return 1

    async def boom(_n: int) -> int:
        await started.wait()
        raise RuntimeError("boom")

    boom_nodes = (
        Place("B", int, tokens=[1]),
        Transition(
            "Boom", boom,
            inputs=[Arcs.take("_n", "B")],
            outputs=[Arcs.output("log", "Log")],
        ),
    )
    # Boom's failure lets Look land until its own real-time limit,
    # and Look never lands, so it is cancelled then, timed out, as a cancelled run
    # cancels it at once. Real time is moved by hand, once Boom has failed.
    source = ManualTime(datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc))
    net = reader_and_taker(
        look, *(boom_nodes if ending == "failed" else ()), look_limit=5.0, clock=Clock.real(source),
    )
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=2 if ending == "failed" else 1))
    await asyncio.wait_for(started.wait(), timeout=5.0)

    if ending == "cancelled":
        ctx.inbox.put_nowait(Fire("Take"))
        assert Runner.drain_inbox(ctx) == 0
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
    else:
        await until(lambda: FiringCounts.of_transition(net, "Boom").failed == 1)
        source.move_on(datetime.timedelta(seconds=5))
        with pytest.raises(TransitionFailedError):
            await asyncio.wait_for(run, timeout=5.0)

    ctx.inbox.put_nowait(Fire("Take"))
    assert Runner.drain_inbox(ctx) == 1, "a hold of a firing the loop abandoned outlived the loop"
    await land_in_flight(net)
    assert net.place_named("Gone").tokens == [Box("a", 1)]


def test_fire_with_no_loop_running_launches_and_a_later_call_lands_it():
    """A sequential run launches a Fire in its input step and lands it before it fires
    one of its own; a caller's own drain with no run going meets no held tokens: a Fire
    there launches, and a later call lands it."""
    def look(box: Box, _g: int) -> int:
        return box.value

    sequential = reader_and_taker(look)
    ctx = RunContext(net=sequential, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(Fire("Take"))
    assert asyncio.run(run_one(ctx)) == 1, "the Fire, which took the token Look needed"
    assert sequential.place_named("Gone").tokens == [Box("a", 1)]
    assert FiringCounts.by_transition(sequential) == {"Look": Counts(), "Take": Counts(reserved=1, launched=1, landed=1)}
    assert ctx.n_launched == 1
    assert sequential.in_flight == set()

    alone = reader_and_taker(look)
    ctx = RunContext(net=alone, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(Fire("Take"))
    assert Runner.drain_inbox(ctx) == 1
    assert alone.in_flight == {"Take"}
    asyncio.run(land_in_flight(alone))
    assert alone.place_named("Gone").tokens == [Box("a", 1)]
    assert alone.in_flight == set()


# --- readers share, takers are alone -----------------------------------------------------------


def watch_sweeps(monkeypatch) -> list[list[str]]:
    """What is in flight after each step, by transition name."""
    from petritype.core.firings import Launching

    seen: list[list[str]] = []
    sweep = Launching.maximal_step

    def watched(net, *args, **kwargs):
        flights = sweep(net, *args, **kwargs)
        seen.append(sorted({flight.transition.name for flight in net._live.values()}))  # in flight after the step
        return flights

    monkeypatch.setattr(Launching, "maximal_step", staticmethod(watched))
    return seen


def is_enabled(net: Net, name: str) -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


@pytest.mark.asyncio
async def test_a_taker_bound_before_a_read_launches_takes_the_next_free_token_in_the_same_sweep(monkeypatch):
    """Both are bound on the first marking, ``Take`` to the front token. ``Look``
    launches first and reads that token, so the sweep binds ``Take`` again, passing over
    it: ``Take`` launches in the same sweep with the token behind."""
    release, took = asyncio.Event(), asyncio.Event()
    has_taken = set_from_a_thread(took)
    taken: list[int] = []

    async def look(box: Box, _g: int) -> int:
        await release.wait()
        return box.value

    def take(box: Box) -> Box:
        taken.append(box.value)
        has_taken()
        return box

    net = reader_and_taker(look, boxes=(Box("a", 1), Box("b", 2)), take=take)
    sweeps = watch_sweeps(monkeypatch)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
    await asyncio.wait_for(took.wait(), timeout=5.0)
    assert sweeps[0] == ["Look", "Take"] and taken == [2]
    assert net.place_named("P").tokens == [Box("a", 1)], "the token being read stays in its place"
    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    assert summary.transition_counts == {"Look": Counts(reserved=1, launched=1, landed=1), "Take": Counts(reserved=2, launched=2, landed=2)}
    assert taken == [2, 1]


@pytest.mark.asyncio
async def test_a_taker_that_fits_only_read_tokens_is_enabled_holds_nothing_and_launches_once_they_are_free():
    """``Take`` fits only the token ``Look`` reads: it is enabled, does not launch, and
    holds nothing, so ``Both``, declared before ``Other`` and also needing that token,
    claims nothing while it waits, and ``Other`` takes the token ``Both`` would take. A second firing of
    ``Look``, which has a second gate, does not overlap the first (auto-concurrency 1).
    Once the read lands ``Take`` launches."""
    started, release = asyncio.Event(), asyncio.Event()
    entered = 0

    async def look(box: Box, _g: int) -> int:
        nonlocal entered
        entered += 1
        started.set()
        await release.wait()
        return box.value

    net = reader_and_taker(
        look,
        Place("Q", int, tokens=[7]),
        Place("Done", int),
        Transition(
            "Both", lambda box, q: q,
            inputs=[Arcs.take("box", "P"), Arcs.take("q", "Q")], outputs=[Arcs.output("done", "Done")],
        ),
        Transition("Other", lambda q: q, inputs=[Arcs.take("q", "Q")], outputs=[Arcs.output("done", "Done")]),
        gates=2,
    )
    other_landed = asyncio.Event()

    def watch(_event, _path, watched: Net) -> None:
        if watched.place_named("Done").tokens:
            other_landed.set()

    NetOperations.observe(net, watch)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
    run = asyncio.ensure_future(Runner.run(ctx))
    await asyncio.wait_for(started.wait(), timeout=5.0)
    await asyncio.wait_for(other_landed.wait(), timeout=5.0)
    assert is_enabled(net, "Take") and net.place_named("Gone").tokens == []
    assert net.place_named("Done").tokens == [7], "Other took the token Both could not launch with"
    assert entered == 1 and net.in_flight == {"Look"}
    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    once = Counts(reserved=1, launched=1, landed=1)
    assert summary.quiesced is True
    assert summary.transition_counts == {"Look": Counts(reserved=2, launched=2, landed=2), "Other": once, "Take": once}
    assert net.place_named("Gone").tokens == [Box("a", 1)] and net.place_named("Log").tokens == [1, 1]


def green_and_waiting(light: str, cars: list[str]) -> bool:
    return light == "green" and bool(cars)


def traffic_light(go_function) -> Net:
    """``Go`` reads the light and takes every car waiting while it is green; ``Change``
    takes the light and puts the next colour."""
    colours = ["red", "green", "amber"]
    return NetOperations.build([
        Place("Light", str, ["green"]),
        Place("Waiting", str, ["Car 1", "Car 2"]),
        Place("Passed", str),
        Transition(
            "Go", go_function, guard=Guards.function(green_and_waiting),
            inputs=[Arcs.take("cars", "Waiting", list_of="all"), Arcs.read("light", "Light")],
            outputs=[Arcs.output("passed", "Passed", count=Arcs.as_many_as("cars"))],
        ),
        Transition(
            "Change", lambda light: colours[(colours.index(light) + 1) % 3],
            inputs=[Arcs.take("light", "Light")], outputs=[Arcs.output("light", "Light")],
        ),
    ], record_events=True)


def firing_moments(net: Net) -> list[tuple[str, int, str]]:
    """Each launch and each landing the net recorded, in order: the event's kind, the
    firing's id and its transition."""
    from petritype.core.events import Failed, Landed, Launched

    return [
        (type(event).__name__, event.firing, event.transition)
        for event in net._events if isinstance(event, (Launched, Landed, Failed))
    ]


@pytest.mark.asyncio
async def test_the_light_does_not_change_while_cars_go_and_both_drivers_fire_in_one_order():
    """``Change`` is enabled while ``Go`` reads the light, and cannot launch until ``Go``
    lands: the order is the one a run of one firing at a time gives."""
    started, release = asyncio.Event(), asyncio.Event()

    async def go(cars: list[str], light: str) -> list[str]:
        started.set()
        await release.wait()
        return cars

    concurrent = traffic_light(go)
    run = asyncio.ensure_future(
        Runner.run(RunContext(net=concurrent, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=2),
    )
    await asyncio.wait_for(started.wait(), timeout=5.0)
    assert is_enabled(concurrent, "Change") and concurrent.place_named("Light").tokens == ["green"]
    assert concurrent.in_flight == {"Go"}
    release.set()
    await asyncio.wait_for(run, timeout=5.0)

    one_at_a_time = traffic_light(go)
    await fire_and_land(one_at_a_time, times=2)
    assert firing_moments(concurrent) == firing_moments(one_at_a_time) == [
        ("Launched", 1, "Go"), ("Landed", 1, "Go"), ("Launched", 2, "Change"), ("Landed", 2, "Change"),
    ], "Change launches only once Go has landed"
    assert concurrent.place_named("Light").tokens == one_at_a_time.place_named("Light").tokens == ["amber"]


@pytest.mark.asyncio
async def test_a_take_with_a_count_takes_the_oldest_free_tokens_and_a_reset_arc_waits_for_what_it_accepts():
    """With ``a1`` being read, ``Pair`` takes ``b2`` and ``a3``; ``ClearA``, a reset arc
    of the ``a`` tokens, waits until the read lands, so that it leaves none behind, while
    ``ClearB``, whose tokens are free, does not wait."""
    paired, release = asyncio.Event(), asyncio.Event()
    handed: dict[str, list] = {}

    async def look(box: Box, _g: int) -> int:
        await paired.wait()
        await release.wait()
        return box.value

    def keeper(name: str, then=None):
        def function(boxes: list[Box]) -> int:
            handed[name] = [box.value for box in boxes]
            if then is not None:
                then()
            return len(boxes)
        return function

    keys = {"kind": Key(lambda b: b.kind, kind=str)}
    pair_net = NetOperations.build([
        Place("P", Box, tokens=[Box("a", 1), Box("b", 2), Box("a", 3)]), Place("G", int, tokens=[1]),
        Place("Log", int),
        Transition("Look", look, inputs=[Arcs.read("box", "P"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("log", "Log")]),
        Transition("Pair", keeper("Pair", set_from_a_thread(paired)), inputs=[Arcs.take("boxes", "P", list_of=2)],
                   outputs=[Arcs.output("log", "Log")]),
    ])
    run = asyncio.ensure_future(Runner.run(RunContext(net=pair_net, mode=ExecutionMode.CONCURRENT)))
    await asyncio.wait_for(paired.wait(), timeout=5.0)
    assert handed["Pair"] == [2, 3]
    release.set()
    await asyncio.wait_for(run, timeout=5.0)

    paired.clear(), release.clear()
    cleared = asyncio.Event()
    reset_net = NetOperations.build([
        Place("P", Box, tokens=[Box("a", 1), Box("b", 2), Box("a", 3)], keys=keys),
        Place("G", int, tokens=[1]), Place("Log", int),
        Transition(
            "Look", look,
            inputs=[Arcs.read("box", "P", filter=Filters.equal("kind", "a")), Arcs.take("_g", "G")],
            outputs=[Arcs.output("log", "Log")],
        ),
        Transition("ClearA", keeper("ClearA"), outputs=[Arcs.output("log", "Log")],
                   inputs=[Arcs.take("boxes", "P", list_of="all", at_least=1, filter=Filters.equal("kind", "a"))]),
        Transition("ClearB", keeper("ClearB", set_from_a_thread(cleared)), outputs=[Arcs.output("log", "Log")],
                   inputs=[Arcs.take("boxes", "P", list_of="all", at_least=1, filter=Filters.equal("kind", "b"))]),
    ])
    run = asyncio.ensure_future(Runner.run(RunContext(net=reset_net, mode=ExecutionMode.CONCURRENT)))
    await asyncio.wait_for(cleared.wait(), timeout=5.0)
    assert handed["ClearB"] == [2] and "ClearA" not in handed
    paired.set(), release.set()
    await asyncio.wait_for(run, timeout=5.0)
    assert handed["ClearA"] == [1, 3] and reset_net.place_named("P").tokens == []


@pytest.mark.asyncio
async def test_a_survey_holds_the_tokens_it_was_handed_not_its_place():
    """A survey with no filter holds the tokens it was handed: a token that arrives while
    it is in flight is free, and ``Take`` takes it then."""
    took = asyncio.Event()
    has_taken = set_from_a_thread(took)
    surveyed: list[list[int]] = []

    async def survey(boxes: list[Box], _g: int) -> int:
        surveyed.append([box.value for box in boxes])
        await took.wait()
        return len(boxes)

    def take(box: Box) -> Box:
        has_taken()
        return box

    keys = {"kind": Key(lambda b: b.kind, kind=str)}
    net = NetOperations.build([
        Place("P", Box, tokens=[Box("a", 1)], keys=keys), Place("Q", Box, tokens=[Box("b", 2)]),
        Place("G", int, tokens=[1]), Place("Log", int), Place("Gone", Box),
        Transition("Survey", survey,
                   inputs=[Arcs.read("boxes", "P", list_of="all"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("log", "Log")]),
        Transition("Feed", lambda box: box, inputs=[Arcs.take("box", "Q")], outputs=[Arcs.output("p", "P")]),
        Transition("Take", take, inputs=[Arcs.take("box", "P", filter=Filters.equal("kind", "b"))],
                   outputs=[Arcs.output("gone", "Gone")]),
    ])
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), timeout=5.0)
    once = Counts(reserved=1, launched=1, landed=1)
    assert summary.transition_counts == {"Survey": once, "Feed": once, "Take": once}
    assert surveyed == [[1]] and net.place_named("Gone").tokens == [Box("b", 2)]


@pytest.mark.asyncio
async def test_a_survey_is_not_handed_a_token_out_with_a_taker_and_its_list_stands_if_that_firing_fails():
    taken, failing = asyncio.Event(), asyncio.Event()
    surveyed: list[list[int]] = []

    async def grab(box: Box) -> Box:
        taken.set()
        await asyncio.wait_for(failing.wait(), timeout=5.0)
        raise RuntimeError("dropped it")

    async def survey(boxes: list[Box], _g: int) -> int:
        surveyed.append([box.value for box in boxes])
        failing.set()
        return len(boxes)

    net = NetOperations.build([
        Place("P", Box, tokens=[Box("a", 1), Box("b", 2)]), Place("G", int, tokens=[1]),
        Place("Log", int), Place("Gone", Box),
        Transition("Grab", grab, inputs=[Arcs.take("box", "P")],
                   outputs=[Arcs.output("gone", "Gone")]),
        Transition("Survey", survey, inputs=[Arcs.read("boxes", "P", list_of="all"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("log", "Log")]),
    ])
    with pytest.raises(TransitionFailedError):
        await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), timeout=5.0)
    assert surveyed == [[2]] and net.place_named("Log").tokens == [1]
    assert net.place_named("P").tokens == [Box("a", 1), Box("b", 2)], "the taken token is back where it was"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.CONCURRENT, ExecutionMode.SEQUENTIAL])
async def test_the_program_may_not_remove_or_replace_a_token_a_firing_reads(mode):
    """Refused with the error a net a transition function holds is refused with, naming
    the firing, until it lands; a token added beside it is no removal."""
    from petritype.runtime import Extend, SetTokens

    started, release = asyncio.Event(), asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return box.value

    net = reader_and_taker(look, exposed=True)  # so that the program may write any place
    NetOperations.switch_off(net, "Take")
    ctx = RunContext(net=net, mode=mode, inbox=asyncio.Queue(), strict=True)
    run = asyncio.ensure_future(Runner.run(ctx, stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)
    with pytest.raises(HeldByFiringError) as take:
        NestedNets.take(net, "P")
    ctx.inbox.put_nowait(SetTokens("P", []))
    with pytest.raises(HeldByFiringError) as replace:
        Runner.drain_inbox(ctx)
    for refusal in (take.value, replace.value):
        assert refusal.holder == "other" and "transition 'Look' reads a token there, until it lands" in str(refusal)
    ctx.inbox.put_nowait(Extend("P", [Box("b", 2)]))
    assert Runner.drain_inbox(ctx) == 1
    assert net.place_named("P").tokens == [Box("a", 1), Box("b", 2)]
    release.set()
    await asyncio.wait_for(run, timeout=5.0)
    assert NestedNets.take(net, "P") == [Box("a", 1)], "once the firing has landed"


def letter_post(file=lambda letter: letter) -> Net:
    """A post whose ``File``, with the function ``file``, takes a letter from its
    port ``Inbox``, which holds one, into ``Ledger``."""
    return NetOperations.build([
        Place("Inbox", str, tokens=["x"], port=True), Place("Ledger", str),
        Transition("File", file, inputs=[Arcs.take("letter", "Inbox")],
                   outputs=[Arcs.output("ledger", "Ledger")]),
    ], exposed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["read", "take"])
@pytest.mark.parametrize("mode", [ExecutionMode.CONCURRENT, ExecutionMode.SEQUENTIAL])
async def test_the_program_may_not_reach_into_or_run_a_net_whose_token_a_firing_reads_or_has(mode, does):
    """The program puts at a port of a carried net, and runs it, while a reader holds
    it: both are refused, naming the firing, as is a run with a context; once the
    firing lands, they land."""
    started, release = asyncio.Event(), asyncio.Event()

    async def look(post: Net, _g: int) -> int:
        started.set()
        await release.wait()
        return 1

    inner = letter_post()
    arc = Arcs.read("post", "Posts") if does == "read" else Arcs.take("post", "Posts")
    outer = NetOperations.build([
        Place("Posts", Net, [inner], nested=True, stepping="passive"), Place("G", int, tokens=[1]),
        Place("Out", int),
        Transition("Look", look, inputs=[arc, Arcs.take("_g", "G")], outputs=[Arcs.output("out", "Out")]),
    ], exposed=True)
    run = asyncio.ensure_future(Runner.run(RunContext(net=outer, mode=mode), stop_after_n_firings=1))
    await asyncio.wait_for(started.wait(), timeout=5.0)
    verb = "reads" if does == "read" else "has"

    async def put():
        NestedNets.put(inner, "Inbox", ["y"])

    async def take():
        NestedNets.take(inner, "Inbox")

    for act in (
        put, take, lambda: fire_and_land(inner, times=1),
        lambda: Runner.run(RunContext(net=inner), stop_after_n_firings=1),
    ):
        with pytest.raises(HeldByFiringError) as refused:
            await act()
        assert f"transition 'Look' of net '#{outer.net_id}' {verb} the token that carries the net" in str(
            refused.value)
    assert inner.place_named("Inbox").tokens == ["x"] and inner.place_named("Ledger").tokens == []
    release.set()
    await asyncio.wait_for(run, timeout=5.0)
    if does == "read":
        NestedNets.put(inner, "Inbox", ["y"])
        await fire_and_land(inner, times=1)
        assert inner.place_named("Inbox").tokens == ["y"] and inner.place_named("Ledger").tokens == ["x"]


def posts_and_a_busy_one(post_count: int = 2) -> tuple[Net, Net, list[Net], asyncio.Event, asyncio.Event]:
    """The net around ``post_count`` posts in a passive place, the first of which the
    program will step, its transition function waiting for ``release`` once ``filing``
    is set. ``Look`` reads a post once, before anything else; ``Grab`` takes one;
    ``seen`` is what ``Look`` was handed."""
    filing, release = asyncio.Event(), asyncio.Event()

    async def file(letter: str) -> str:
        filing.set()
        await release.wait()
        return letter

    posts = [letter_post(file), *(letter_post() for _ in range(post_count - 1))]
    busy = posts[0]
    seen: list[Net] = []

    def look(post: Net, _g: int) -> int:
        seen.append(post)
        return 1

    outer = NetOperations.build([
        Place("Posts", Net, posts, nested=True, stepping="passive"), Place("G", int, tokens=[1]),
        Place("Out", int), Place("Grabbed", Net, nested=True, stepping="passive"),
        Transition("Look", look, inputs=[Arcs.read("post", "Posts"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("out", "Out")]),
        Transition("Grab", lambda post: post, inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("grabbed", "Grabbed")]),
    ], exposed=True)
    return outer, busy, seen, filing, release


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.CONCURRENT, ExecutionMode.SEQUENTIAL])
async def test_every_arc_passes_over_a_carrier_whose_net_has_a_firing_in_flight_and_the_run_waits_for_it(mode):
    """The program fires the first post's ``File``, and its transition function waits;
    meanwhile ``Look`` reads a post and ``Grab`` takes one, and both pass over the busy
    post, in either driver. ``Grab`` is then enabled on the busy post alone, still in its
    place, every token it fits in use. The run does not end there: it waits for ``File``,
    which it lands, and then ``Grab`` takes the post and the run quiesces (since
    2026-12-14; it ended without having quiesced, saying why)."""
    outer, busy, seen, filing, release = posts_and_a_busy_one()
    free = outer.place_named("Posts").tokens[1]
    filed = await NetOperations.fire(busy, "File")
    assert filed is not None
    await asyncio.wait_for(filing.wait(), timeout=5.0)
    run = asyncio.ensure_future(Runner.run(RunContext(net=outer, mode=mode)))
    await until(lambda: bool(outer.place_named("Out").tokens and outer.place_named("Grabbed").tokens))
    for _ in range(20):
        await asyncio.sleep(0)
    assert not run.done(), "the run waits for File"
    assert seen == [free] and outer.place_named("Grabbed").tokens == [free]
    assert outer.place_named("Posts").tokens == [busy] and is_enabled(outer, "Grab")
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting) and found.words == (
        f"transition 'Grab' waits for a free token: a firing of transition 'File' is in flight in net "
        f"'#{busy.net_id}', which a token it would take at place 'Posts' carries, until it lands, and a token "
        f"whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens on, of a "
        f"transition that has one try and does not wait for its launch. Fire it again once that firing has landed"
    )
    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    assert filed.outcome is not None and filed.outcome.landed and busy.place_named("Ledger").tokens == ["x"]
    assert summary.quiesced is True and summary.waiting is None
    assert summary.transition_counts == {
        "Look": Counts(reserved=1, launched=1, landed=1), "Grab": Counts(reserved=2, launched=2, landed=2),
    }
    assert summary.counts == Counts(reserved=3, launched=3, landed=4), "File landed in the run, not launched by it"
    assert outer.place_named("Grabbed").tokens == [free, busy]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
async def test_a_run_takes_over_a_firing_that_reads_and_lands_it_before_the_taker_takes(mode):
    """A run takes over whatever is in flight on its net as it starts and lands it in
    its rounds: ``Look``, launched by a ``fire``, reads the token
    ``Take`` fits; the run waits for it, lands it, and then ``Take`` takes the token."""
    started, release = asyncio.Event(), asyncio.Event()

    async def look(box: Box, _g: int) -> int:
        started.set()
        await release.wait()
        return box.value

    net = reader_and_taker(look)
    NetOperations.switch_off(net, "Take")
    looking = await NetOperations.fire(net, "Look")
    assert looking is not None
    await asyncio.wait_for(started.wait(), timeout=5.0)
    NetOperations.switch_on(net, "Take")
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    for _ in range(5):
        await asyncio.sleep(0)
    assert not run.done() and net.place_named("P").tokens == [Box("a", 1)], "the run waits for Look to land"
    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    assert looking.outcome is not None and looking.outcome.landed, "the run landed the firing it took over"
    assert summary.quiesced is True and summary.counts == Counts(reserved=1, launched=1, landed=2), (
        "Take, the run's own launch, and the landings of Take and of Look, which it took over (since 2026-12-07)"
    )
    assert net.place_named("Gone").tokens == [Box("a", 1)] and net.place_named("Log").tokens == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
async def test_fire_of_a_transition_that_fits_only_a_busy_carrier_is_refused_naming_the_firing(strict, caplog):
    outer, busy, _seen, filing, release = posts_and_a_busy_one(post_count=1)
    stepping = asyncio.ensure_future(fire_and_land(busy, times=1))
    await asyncio.wait_for(filing.wait(), timeout=5.0)
    ctx = RunContext(net=outer, inbox=asyncio.Queue(), strict=strict)
    ctx.inbox.put_nowait(Fire("Grab"))
    if strict:
        with pytest.raises(CarrierBusyError) as refused:
            Runner.drain_inbox(ctx)
        message = str(refused.value)
        assert (refused.value.transition, refused.value.holder) == ("Grab", "File")
    else:
        with caplog.at_level("WARNING", logger="petritype.runtime"):
            assert Runner.drain_inbox(ctx) == 0
        message = caplog.text
    assert "firing 'Grab' by name" in message
    assert f"a firing of transition 'File' is in flight in net '#{busy.net_id}'" in message
    assert outer.place_named("Posts").tokens == [busy] and FiringCounts.of_net(outer) == Counts()
    release.set()
    await asyncio.wait_for(stepping, timeout=5.0)
    ctx.inbox.put_nowait(Fire("Grab"))
    assert Runner.drain_inbox(ctx) == 1
    await land_in_flight(outer)
    assert outer.place_named("Grabbed").tokens == [busy]


def two_to_do(workers: list[Net]) -> list[Net]:
    return [worker for worker in workers if len(worker.place_named("Todo").tokens) == 2]


def sweep(yard: list[Net]) -> int:
    return len(yard)


@pytest.mark.parametrize("busy", [[0], [0, 1]], ids=["one it would not take", "and one it would take"])
def test_a_reset_arc_whose_filter_is_over_all_waits_for_a_carrier_it_would_not_take(busy):
    """Workers with 1, 3 and 2 jobs in a passive yard, a firing of ``Work`` reserved,
    taking a job, in the first, and in the second where it is ``busy`` too.
    ``Sweep``'s reset arc has a filter over all that returns the workers with two jobs
    to do: its filter is handed no carrier in use, so it cannot say it would not take
    the first, and ``Sweep`` waits for it, refused for the firing in its net, a token
    its filter would be handed, saying why it waits: what its filter is handed. Where
    the second, then with two to do, is busy too, the refusal names it first, a token
    it would take, and why it passes over it. Once the reservations are cancelled,
    ``Sweep`` takes the third alone."""
    workers = [
        NetOperations.build([
            Place("Todo", int, list(range(jobs)), port=True), Place("Done", int),
            Transition("Work", lambda n: n, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("m", "Done")],
                       waits_for_launch=True),
        ]) for jobs in (1, 3, 2)
    ]
    net = NetOperations.build([
        Place("Yard", Net, workers, nested=True, stepping="passive"), Place("Swept", int),
        Transition("Sweep", sweep, inputs=[Arcs.take("yard", "Yard", list_of="all", filter=Filters.over_all(two_to_do))],
                   outputs=[Arcs.output("n", "Swept")]),
    ], exposed=True)
    for index in busy:
        assert asyncio.run(NetOperations.fire(workers[index], "Work")).reserved
    with pytest.raises(CarrierBusyError) as refused:
        asyncio.run(NetOperations.fire(net, "Sweep"))
    named, what = (workers[0], "its filter would be handed") if busy == [0] else (workers[1], "it would take")
    why = (
        "its filter is handed every token the other arcs leave, none in use, so it waits while one is. Fire it "
        "again once that firing has landed or has been cancelled."
    ) if busy == [0] else (
        "an arc that takes passes over a token whose net, at any depth, has a firing reserved, unless every token "
        "the arc takes is passed on, so that the firing lands in the tree it began in, or the arc declares that it "
        "cancels what is reserved. Fire it again once that firing has landed or has been cancelled."
    )
    assert (refused.value.transition, refused.value.holder) == ("Sweep", "Work")
    assert str(refused.value) == (
        f"firing 'Sweep' by name is refused: transition 'Sweep' waits for a free token: a firing of transition "
        f"'Work' is reserved in net '#{named.net_id}', which a token {what} at place 'Yard' carries, until it lands "
        f"or is cancelled, and {why}"
    )
    for index in busy:
        asyncio.run(NetOperations.cancel(workers[index], "Work"))
    asyncio.run(NetOperations.fire(net, "Sweep", wait=True))
    assert net.place_named("Swept").tokens == [1] and net.place_named("Yard").tokens == workers[:2]


def a_busy_post_and_others(
    count: int, *more: Union[Place, Transition],
) -> tuple[Net, Net, Callable[[], Awaitable[Firing]], asyncio.Event]:
    """The net around ``count`` posts in a passive place, with ``Look``, which reads a
    post, its transition function waiting for ``release``, and ``more`` places and
    transitions; and a call that fires the first post's ``File``, its transition
    function waiting for ``release`` too, once it has begun."""
    filing, release = asyncio.Event(), asyncio.Event()

    async def file(letter: str) -> str:
        filing.set()
        await release.wait()
        return letter

    async def look(post: Net, _g: int) -> int:
        await release.wait()
        return 1

    posts = [letter_post(file), *(letter_post() for _ in range(count - 1))]
    outer = NetOperations.build([
        Place("Posts", Net, posts, nested=True, stepping="passive"), Place("G", int, tokens=[1]), Place("Out", int),
        Transition("Look", look, inputs=[Arcs.read("post", "Posts"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("out", "Out")]),
        *more,
    ], exposed=True)

    async def filed() -> Firing:
        firing = await NetOperations.fire(posts[0], "File")
        assert firing is not None
        await asyncio.wait_for(filing.wait(), timeout=5.0)
        return firing

    return outer, posts[0], filed, release


def pair(posts: list[Net]) -> int:
    return len(posts)


@pytest.mark.asyncio
async def test_a_take_of_two_is_refused_for_the_first_of_its_tokens_in_use_a_busy_carrier_before_one_being_read():
    """``Pair`` takes two posts: the first has ``File`` in flight, and ``Look``, which
    passes over it, reads the second. A fire of ``Pair`` by name is refused for the
    first token in use as the search meets them, arcs in declaration order and each
    arc's tokens oldest first: the busy carrier, ``CarrierBusyError``, not the post
    being read (before 2026-12-19, ``TokensBeingReadError`` naming ``Look``)."""
    outer, busy, filed, release = a_busy_post_and_others(
        2, Transition("Pair", pair, inputs=[Arcs.take("posts", "Posts", list_of=2)], outputs=[Arcs.output("n", "Out")]),
    )
    filing = await filed()
    reading = await NetOperations.fire(outer, "Look")
    assert reading is not None and not reading.reserved
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(outer, "Pair")
    assert (refused.value.transition, refused.value.holder) == ("Pair", "File")
    assert str(refused.value) == (
        f"firing 'Pair' by name is refused: transition 'Pair' waits for a free token: a firing of transition 'File' "
        f"is in flight in net '#{busy.net_id}', which a token it would take at place 'Posts' carries, until it "
        f"lands, and a token whose net, at any depth, has a firing in flight is taken only by an arc that only passes "
        f"its tokens on, of a transition that has one try and does not wait for its launch. Fire it again once that "
        f"firing has landed."
    )
    release.set()
    await NetOperations.wait(busy, [filing])
    await NetOperations.wait(outer, [reading])


def stamp(post: Net, ticket: int) -> int:
    return ticket


@pytest.mark.asyncio
async def test_a_refusal_names_the_first_token_in_use_by_its_arcs_in_declaration_order_a_read_arc_first():
    """``Stamp`` reads the post, which has ``File`` in flight, and then takes the
    ticket ``Check`` reads. A fire of ``Stamp`` by name is refused for the post, its
    first arc's, though it is a read arc and the other takes (before 2026-12-19, the
    ticket, every arc that takes looked at first)."""

    async def check(ticket: int) -> int:
        await release.wait()
        return ticket

    outer, busy, filed, release = a_busy_post_and_others(
        1, Place("Tickets", int, tokens=[5]), Place("Stamped", int),
        Transition("Check", check, inputs=[Arcs.read("ticket", "Tickets")], outputs=[Arcs.output("n", "Out")]),
        Transition("Stamp", stamp, inputs=[Arcs.read("post", "Posts"), Arcs.take("ticket", "Tickets")],
                   outputs=[Arcs.output("n", "Stamped")]),
    )
    filing = await filed()
    checking = await NetOperations.fire(outer, "Check")
    assert checking is not None and not checking.reserved
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(outer, "Stamp")
    assert (refused.value.transition, refused.value.holder) == ("Stamp", "File")
    assert (
        f"a firing of transition 'File' is in flight in net '#{busy.net_id}', which a token it would read at "
        f"place 'Posts' carries, until it lands"
    ) in str(refused.value)
    release.set()
    await NetOperations.wait(busy, [filing])
    await NetOperations.wait(outer, [checking])


def all_but_the_oldest_of_three(posts: list[Net]) -> list[Net]:
    return posts[1:] if len(posts) == 3 else []


def count_them(posts: list[Net]) -> int:
    return len(posts)


@pytest.mark.asyncio
async def test_a_survey_whose_filter_over_all_answers_otherwise_without_a_busy_carrier_is_refused_naming_it():
    """``Count`` surveys three posts, at least one, with a filter over all that, handed
    three, returns all but the oldest, and else none. With the first post busy,
    ``Count`` is enabled on the other two, which are free; but a launch is handed
    those two alone, and its filter returns none. A fire by name is refused for the
    busy post, a token at its place, though no token it would read is in use, and a
    run ending there says so (before 2026-12-19, ``TokensBeingReadError`` with a
    sentence that ended in "and ")."""
    survey = Arcs.read("posts", "Posts", list_of="all", at_least=1, filter=Filters.over_all(all_but_the_oldest_of_three))
    outer, busy, filed, release = a_busy_post_and_others(
        3, Transition("Count", count_them, inputs=[survey], outputs=[Arcs.output("n", "Out")]),
    )
    filing = await filed()
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(outer, "Count")
    who = (
        f"a firing of transition 'File' is in flight in net '#{busy.net_id}', which a token at place 'Posts' "
        f"carries, until it lands"
    )
    assert (refused.value.transition, refused.value.holder) == ("Count", "File")
    assert str(refused.value) == (
        f"firing 'Count' by name is refused: transition 'Count' waits for a free token: {who}, and a token "
        f"whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens on, of a "
        f"transition that has one try and does not wait for its launch. Fire it again once that firing has landed."
    )
    assert NetOperations.waiting(outer) is None, "Look can launch"
    NetOperations.switch_off(outer, "Look")
    found = NetOperations.waiting(outer)
    assert isinstance(found, FreeTokenWaiting) and found.words == (
        f"transition 'Count' waits for a free token: {who}, and a token whose net, at any depth, has a "
        f"firing in flight is taken only by an arc that only passes its tokens on, of a transition that has one try and "
        f"does not wait for its launch. Fire it again once that firing has landed"
    )
    release.set()
    await NetOperations.wait(busy, [filing])


@pytest.mark.asyncio
async def test_a_fire_whose_guard_would_answer_otherwise_if_asked_again_is_not_enabled():
    """``Grab``'s guard reads external state: it refuses the post, and would accept it
    if asked again. It is asked once, so a fire by name is refused as not enabled, no
    binding (before 2026-12-19, ``TokensBeingReadError`` with a sentence that ended in
    "and ")."""
    answers = [False]

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    outer = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", one, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
    ], exposed=True)
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(outer, "Grab")
    assert str(refused.value) == "firing 'Grab' by name is refused: transition 'Grab' is not enabled: no binding"
    assert answers == [] and outer.place_named("Out").tokens == []


def test_a_net_whose_guard_would_answer_otherwise_if_asked_again_waits_for_nothing():
    """``Grab``'s guard reads external state: it refuses the post, and would accept it
    if asked again. It is asked once in the reading, so ``Grab`` is not enabled there
    and the net waits for nothing (before 2026-12-21 it was asked a second time and
    the net said ``no_binding``)."""
    answers = [False]

    def door(post: Net) -> bool:
        return answers.pop(0) if answers else True

    outer = NetOperations.build([
        Place("Posts", Net, [letter_post()], nested=True, stepping="passive"), Place("Out", int),
        Transition("Grab", one, guard=Guards.function(door), inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("n", "Out")], reads_external_state=ExternalState(what="a door")),
    ], exposed=True)
    assert NetOperations.waiting(outer) is None and answers == []
    assert NetOperations.waiting(outer) is None, "asked again in the next reading, it can launch"


def one(post: Net) -> int:
    return 1


def one_post(posts: list[Net]) -> bool:
    return len(posts) == 1


def count_posts(posts: list[Net], _g: int) -> int:
    return len(posts)


def counted_posts() -> tuple[Net, Net, asyncio.Event, asyncio.Event]:
    """``posts_and_a_busy_one`` with ``Count``, which surveys the posts, its guard
    passing only when it is handed exactly one."""
    outer, busy, _seen, filing, release = posts_and_a_busy_one()
    posts = NestedNets.take(outer, "Posts", len(outer.place("Posts").tokens))  # a token is in one place
    outer = NetOperations.build([
        *(place.model_copy(update={"tokens": posts}) if place.name == "Posts" else place.model_copy()
          for place in outer.places),  # a place belongs to one net
        Transition("Count", count_posts, guard=Guards.function(one_post),
                   inputs=[Arcs.read("posts", "Posts", list_of="all"), Arcs.take("_g", "G")],
                   outputs=[Arcs.output("out", "Out")]),
    ], exposed=True)
    return outer, busy, filing, release


@pytest.mark.asyncio
async def test_a_survey_that_passes_over_a_busy_post_is_enabled_wherever_it_can_launch():
    """``Count`` surveys the posts and its guard passes only when it is handed exactly
    one. With the first post busy, a launch passes over it and is handed the other,
    so ``Count`` can launch, and is therefore enabled: the enabled answer says so; the
    fuse of a run of one firing at a time is spent before it fires past it, the run
    landing the busy post's firing before its error goes on; and a run fires it, then
    waits for the busy post's firing and lands it (since 2026-12-14)."""
    outer, busy, filing, release = counted_posts()
    filed = await NetOperations.fire(busy, "File")
    await asyncio.wait_for(filing.wait(), timeout=5.0)
    assert is_enabled(outer, "Count"), "it can launch"
    fused = asyncio.ensure_future(Runner.run(RunContext(net=outer, error_after_n_firings=0)))
    for _ in range(20):
        await asyncio.sleep(0)
    assert not fused.done() and FiringCounts.of_net(outer) == Counts()
    release.set()
    with pytest.raises(TooManyFiringsError):
        await asyncio.wait_for(fused, timeout=5.0)
    assert filed is not None and filed.outcome is not None and filed.outcome.landed
    assert FiringCounts.of_net(outer) == Counts()

    outer, busy, filing, release = counted_posts()
    filed = await NetOperations.fire(busy, "File")
    await asyncio.wait_for(filing.wait(), timeout=5.0)
    run = asyncio.ensure_future(Runner.run(RunContext(net=outer)))
    await until(lambda: bool(outer.place_named("Out").tokens))
    for _ in range(20):
        await asyncio.sleep(0)
    assert outer.place_named("Out").tokens == [1] and not run.done(), "Count fired, and the run waits for File"
    release.set()
    summary = await asyncio.wait_for(run, timeout=5.0)
    assert summary.transition_counts == {"Count": Counts(reserved=1, launched=1, landed=1)}
    assert filed is not None and filed.outcome is not None and filed.outcome.landed
    NestedNets.put(outer, "G", [1])
    assert not is_enabled(outer, "Count"), "both posts free: two posts, and the guard wants one"
