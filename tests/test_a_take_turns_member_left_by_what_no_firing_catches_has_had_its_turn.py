"""A take-turns member whose inline transition function raises what no firing catches
has had its turn, as one whose function on a thread raised the same: the firing fails,
the error leaves the call, and the ring's cursor moves to the member, so the next turn
is the next member's. Before, the cursor stayed where it was, and the next call gave the
same member its turn again. A run's own step left so was the net's turn as well; a step the
program asks for never is one."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import Arcs, ExecutionMode, FiringCounts, Net, NetOperations, Place, RunContext, Runner, Transition
from petritype.core.net_components import NestedNets


def member(name: str, *, inline: bool, exits: bool) -> Net:
    """``In -(Work)-> Out``, one token; ``Work`` raises ``SystemExit`` where ``exits``."""
    def work(x: int) -> int:
        if exits:
            raise SystemExit(f"{name} was switched off")
        return x

    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", work, inline=inline, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)


CALLS: dict[str, Callable[[Net], Any]] = {
    "fire": lambda net: NetOperations.fire(net, wait=True),
    "sequential run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL)),
    "concurrent run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=1),
}


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
@pytest.mark.parametrize("call", list(CALLS))
def test_the_next_turn_is_the_next_members_after_one_left_by_what_no_firing_catches(call: str, inline: bool):
    first, second = member("A", inline=inline, exits=True), member("B", inline=inline, exits=False)
    outer = NetOperations.build([Place("Ring", Net, [first, second], nested=True, stepping="take_turns")])

    async def go() -> None:
        try:
            done = await CALLS[call](outer)
            if call == "fire":
                assert done is not None and done.outcome is not None and done.outcome.kind == "cancelled"
        except BaseException as error:  # SystemExit inline, the firing's failure on a thread
            assert isinstance(error, SystemExit) == inline
        assert list(first.place("In").tokens) == [1], "A's firing failed, its token back"
        fired = await NetOperations.fire(outer, wait=True)
        assert fired is not None and fired.outcome is not None and fired.outcome.landed
        assert list(second.place("Out").tokens) == [1], "B had the next turn"
        assert list(first.place("In").tokens) == [1] and list(first.place("Out").tokens) == []

    asyncio.run(go())


def ringed(*, inline: bool) -> tuple[Net, Net]:
    """A net whose own step launches ``A``, inline, which returns, then ``B``, which raises
    ``SystemExit``, inline or on a thread, and whose take-turns place holds ``M``, a member
    with nothing to fire until the test puts a token in its ``In``; and that member."""
    def b(x: int) -> int:
        raise SystemExit("B was switched off")

    inner = NetOperations.build([
        Place("In", int), Place("Out", int),
        Transition("Work", lambda x: x, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)
    outer = NetOperations.build([
        Place("InA", int, [1]), Place("OutA", int), Place("InB", int, [2]), Place("OutB", int),
        Place("Ring", Net, [inner], nested=True, stepping="take_turns"),
        Transition("A", lambda x: x, inline=True, inputs=[Arcs.take("x", "InA")], outputs=[Arcs.output("y", "OutA")]),
        Transition("B", b, inline=inline, inputs=[Arcs.take("x", "InB")], outputs=[Arcs.output("y", "OutB")]),
    ], exposed=True)
    return outer, inner


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_runs_own_step_left_by_what_no_firing_catches_was_its_turn_so_its_member_goes_next(inline: bool):
    """A concurrent run's step of the net launched ``A`` and ``B``, ``B``'s function
    raising what no firing catches: the step was the net's own turn in its ring, so the
    next deep step gives ``M`` its turn first, as where ``B`` ran on a thread. Before, an
    inline ``B`` left the ring's cursor where it was, and the net took its own turn again."""
    outer, inner = ringed(inline=inline)

    async def go() -> None:
        try:
            await Runner.run(RunContext(outer, mode=ExecutionMode.CONCURRENT))
        except BaseException as error:  # SystemExit inline, B's failure on a thread
            assert isinstance(error, SystemExit) == inline
        NestedNets.put(inner, "In", [1])
        await NetOperations.fire(outer)
        assert list(inner.place("Out").tokens) == [1], "M had the next turn"

    asyncio.run(go())


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_step_the_program_asked_for_is_no_turn_though_what_no_firing_catches_left_it(inline: bool):
    """The program's step launched ``A`` and ``B``, ``B``'s function raising what no firing
    catches. A step is no turn, however it ends: none has had one yet, so the next fire
    that names no transition is the net's own, ``B`` again, and the one after it is ``M``'s."""
    outer, inner = ringed(inline=inline)

    async def unwinding(call: Callable[[], Any]) -> None:
        """``call``, which launches ``B``: inline, what ``B`` raises leaves the call."""
        if inline:
            with pytest.raises(SystemExit):
                await call()
        else:
            await call()

    async def go() -> None:
        await unwinding(lambda: NetOperations.step(outer, wait=True))
        assert (list(outer.place("OutA").tokens), list(outer.place("InB").tokens)) == ([1], [2]), "A landed, B failed"
        NestedNets.put(inner, "In", [1])
        await unwinding(lambda: NetOperations.fire(outer, wait=True))
        assert FiringCounts.of_transition(outer, "B").failed == 2, "the net's own turn: B again"
        assert list(inner.place("Out").tokens) == []
        await NetOperations.fire(outer)
        assert list(inner.place("Out").tokens) == [1], "then M's turn"

    asyncio.run(go())
