"""A take-turns member whose inline transition function raises what no firing catches
has had its turn, as one whose function on a thread raised the same: the firing fails,
the error leaves the call, and the ring's cursor moves to the member, so the next turn
is the next member's. Before, the cursor stayed where it was, and the next call gave the
same member its turn again."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import Arcs, ExecutionMode, Net, NetOperations, Place, RunContext, Runner, Transition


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
    "fire": lambda net: NetOperations.fire(net),
    "sequential run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL)),
    "concurrent run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT)),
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
        fired = await NetOperations.fire(outer)
        assert fired is not None and fired.outcome is not None and fired.outcome.landed
        assert list(second.place("Out").tokens) == [1], "B had the next turn"
        assert list(first.place("In").tokens) == [1] and list(first.place("Out").tokens) == []

    asyncio.run(go())
