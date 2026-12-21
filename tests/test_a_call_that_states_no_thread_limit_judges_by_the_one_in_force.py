"""The thread limit a call states is in force in the whole tree of nets until another
is stated; a call that states none, a ``fire``, ``step``, ``launch`` or run included,
judges by the one in force and leaves it in force, and 16 applies only where none was
ever stated in the tree (``rules/firing.md`` 15). A ``Fire`` or ``Launch`` command
applied outside a run judges alike.

Transition functions wait at gates the test opens; no test waits by time."""

import asyncio
from typing import Optional

import pytest

from petritype import (
    Arcs,
    ExecutionMode,
    Fire,
    Firing,
    Landed,
    Launch,
    Launched,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    ThreadCapacities,
    Transition,
    WaitingForThreadError,
)
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, double
from tests.test_a_run_goes_by_rounds import RoundMarks

construct = NetOperations.build


def jobs(gates: Gates) -> list:
    """``Hold``, on a thread at ``gates``, from ``Holding``; ``Own``, on a thread, from
    ``Jobs``; and ``Booked``, on a thread, which waits for its launch, from
    ``Bookings``."""
    return [
        Place("Holding", int, [1]), Place("Jobs", int, [5]), Place("Bookings", int, [7]), Place("Done", int),
        Transition("Hold", gates.function, inputs=[Arcs.take("x", "Holding")], outputs=[Arcs.output("y", "Done")]),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                   waits_for_launch=True),
    ]


def a_tree(gates: Gates) -> tuple[Net, Net]:
    """The outermost net, with ``jobs`` of its own, and a subnet with ``jobs`` too."""
    inner = construct(jobs(gates), exposed=True)
    return construct([SubnetPlace("Room", inner), *jobs(gates)], exposed=True), inner


@pytest.mark.parametrize("stated_on", ["the same net", "the net around", "the net inside"])
@pytest.mark.parametrize("call", ["fire by name", "fire", "step", "launch"])
@pytest.mark.asyncio
async def test_a_fire_a_step_and_a_launch_that_state_none_judge_by_the_limit_in_force(stated_on, call):
    """A fire of ``Hold`` states one thread, which ``Hold`` then holds; a fire, a step
    or a launch that states none, on that net or another of the tree, is judged by the
    one thread in force: a fire by name and a launch are refused for want of a thread,
    and the net's choice and a step launch nothing. One thread is still in force after
    it, in every net of the tree."""
    gates = Gates(1)
    outer, inner = a_tree(gates)
    called = {"the same net": outer, "the net around": inner, "the net inside": outer}[stated_on]
    stater = {"the same net": outer, "the net around": outer, "the net inside": inner}[stated_on]
    for net in (inner, outer):
        await NetOperations.fire(net, "Booked", threads=1)
    [reserved] = NetOperations.firings_reserved(called)
    hold = await NetOperations.fire(stater, "Hold", threads=1)
    assert hold is not None and ThreadCapacities.of_net(outer).in_flight == {1: 1}
    if call == "fire by name":
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.fire(called, "Own")
        assert (refused.value.cap, refused.value.in_use) == (1, 1)
    elif call == "fire":
        assert await NetOperations.fire(called) is None
    elif call == "step":
        assert await NetOperations.step(called) == []
    else:
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.launch(called, "Booked")
        assert (refused.value.cap, refused.value.in_use) == (1, 1)
    assert called.place("Jobs").tokens == [5] and NetOperations.firings_reserved(called) == (reserved,), "nothing launched"
    for net in (outer, inner):
        assert ThreadCapacities.of_net(net).cap == 1, "one thread is still in force"
    gates.open[1].set()
    await NetOperations.wait(stater, [hold])
    own = await NetOperations.fire(called, "Own", wait=True)
    assert own is not None and own.outcome is not None and own.outcome.landed
    assert ThreadCapacities.of_net(outer).cap == 1


@pytest.mark.asyncio
async def test_sixteen_is_the_limit_only_where_none_was_ever_stated_in_the_tree():
    """Before any call states a limit, and after calls that state none, every net of
    the tree reads 16; once one states a number, that number is in force, and a call
    stating another replaces it."""
    gates = Gates(1)
    gates.open[1].set()
    outer, inner = a_tree(gates)
    for net in (outer, inner):
        assert ThreadCapacities.of_net(net).cap == 16
    await NetOperations.fire(inner, "Own", wait=True)
    assert [ThreadCapacities.of_net(net).cap for net in (outer, inner)] == [16, 16], "none stated yet"
    await NetOperations.fire(inner, "Hold", threads=3, wait=True)
    assert [ThreadCapacities.of_net(net).cap for net in (outer, inner)] == [3, 3]
    launched = await NetOperations.step(outer, wait=True)
    assert len(launched) == 3, "Hold and Own launched, Booked reserved"
    assert [ThreadCapacities.of_net(net).cap for net in (outer, inner)] == [3, 3], "a step stating none left it"
    await NetOperations.launch(outer, "Booked", threads=2, wait=True)
    assert [ThreadCapacities.of_net(net).cap for net in (outer, inner)] == [2, 2]


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@pytest.mark.asyncio
async def test_a_run_that_states_no_limit_judges_by_the_one_in_force(mode):
    """A fire states one thread; a run whose context states none (``threads`` left
    out, ``None``) judges every round by the one thread in force, and a concurrent run
    launches the next call on a thread only once the last has landed."""
    gates = Gates(1, 2)
    gates.open[1].set()
    gates.open[2].set()
    net = construct([
        Place("In", int, [1, 2]), Place("Out", int), Place("Jobs", int, [5]), Place("Done", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   auto_concurrency=2),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True, record_events=True)
    await NetOperations.fire(net, "Own", threads=1, wait=True)
    net.drain_events()
    caps: list[int] = []
    ctx = RunContext(net=net, mode=mode)
    ctx.inbox = RoundMarks(lambda: caps.append(ctx.capacity.cap if ctx.capacity is not None else 0))
    assert ctx.threads is None
    summary = await asyncio.wait_for(Runner.run(ctx), 5)
    assert summary.quiesced and sorted(net.place("Out").tokens) == [10, 20]
    assert caps and set(caps) == {1}, "every round judged by the one thread in force"
    launches = [
        (type(event).__name__, event.firing) for event in net.drain_events() if isinstance(event, (Launched, Landed))
    ]
    assert launches == [("Launched", 2), ("Landed", 2), ("Launched", 3), ("Landed", 3)]
    assert ThreadCapacities.of_net(net).cap == 1


@pytest.mark.parametrize("command", ["Fire", "Launch"])
@pytest.mark.asyncio
async def test_a_command_applied_outside_a_run_judges_by_the_limit_in_force(command):
    """A fire of ``Hold`` states one thread, which ``Hold`` holds; a ``Fire`` or a
    ``Launch`` applied outside a run, through a context that states no limit, is
    refused for want of the one thread in force."""
    gates = Gates(1)
    outer, _inner = a_tree(gates)
    await NetOperations.fire(outer, "Booked", threads=1)
    hold: Optional[Firing] = await NetOperations.fire(outer, "Hold", threads=1)
    assert hold is not None
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(Fire("Own") if command == "Fire" else Launch(transition="Booked"))
    ctx = RunContext(net=outer, strict=True, inbox=inbox)
    with pytest.raises(WaitingForThreadError) as refused:
        Runner.drain_inbox(ctx)
    assert (refused.value.cap, refused.value.in_use) == (1, 1)
    gates.open[1].set()
    await NetOperations.wait(outer, [hold])
