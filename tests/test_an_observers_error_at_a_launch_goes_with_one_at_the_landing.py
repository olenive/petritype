"""An observer that raises as an inline firing's launch, or its later try's, is told has
its error raised once the launch is whole; where an observer raises again as the firing
then lands within the same call, both go out of the call: the launch's error, the first
raised, with the landing's noted on it, as within one change. Before, the landing's error
left the call alone and the launch's was lost. So for a fire by name and unnamed, a step,
a launch of a reserved firing and both runs."""

import asyncio
import datetime
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ExecutionMode, Landed, Launched, Net, NetOperations, Place, RunContext, Runner, Timings, Transition,
    TryLaunched,
)


class Declined(Exception):
    """The first try is declined."""


def kiln(tries: int = 1, waits_for_launch: bool = False) -> Net:
    """``Rack -(Dry)-> Shelf``, one teapot, ``Dry`` inline; with two ``tries`` its first
    is declined and the next is due at once."""
    calls: list[str] = []

    def dry(pot: str) -> str:
        calls.append(pot)
        if tries > 1 and len(calls) == 1:
            raise Declined("declined")
        return pot

    more: dict[str, Any] = {} if tries == 1 else {
        "tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0)),
    }
    return NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str),
        Transition("Dry", dry, inline=True, waits_for_launch=waits_for_launch, inputs=[Arcs.take("pot", "Rack")],
                   outputs=[Arcs.output("pot", "Shelf")], **more),
    ], exposed=True)


def at_the(*kinds: type, words: str = "seen") -> Callable[[Any, Any, Any], None]:
    """An observer that raises as each event of ``kinds`` is told, naming it."""
    def observer(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, kinds):
            raise KeyError(f"{words} {type(event).__name__}")

    return observer


CALLS: dict[str, Callable[[Net], Any]] = {
    "named fire": lambda net: NetOperations.fire(net, "Dry"),
    "fire": lambda net: NetOperations.fire(net),
    "launch": lambda net: NetOperations.launch(net, "Dry"),
}
WITH_TRIES: dict[str, Callable[[Net], Any]] = {
    **CALLS,
    "step": lambda net: NetOperations.step(net),
    "sequential run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.SEQUENTIAL)),
    "concurrent run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


async def raised_by(net: Net, call: str, calls: dict[str, Callable[[Net], Any]]) -> Exception:
    if call == "launch":
        reserved = await NetOperations.fire(net, "Dry")
        assert reserved is not None and reserved.reserved
    try:
        await calls[call](net)
    except Exception as error:
        return error
    raise AssertionError("the call raised nothing")


@pytest.mark.parametrize("call", list(CALLS))
def test_an_observers_error_at_the_launch_goes_out_with_one_at_the_landing_noted(call: str):
    net = kiln(waits_for_launch=call == "launch")

    async def go() -> Exception:
        NetOperations.observe(net, at_the(Launched, Landed), stop_on_failure=True)
        return await raised_by(net, call, CALLS)

    raised = asyncio.run(go())
    assert isinstance(raised, KeyError) and raised.args == ("seen Launched",)
    assert raised.__notes__ == ["petritype: an observer raised too: KeyError: 'seen Landed'"]
    assert net.place("Shelf").tokens == ["Teapot"], "the firing landed"


@pytest.mark.parametrize("call", list(WITH_TRIES))
def test_an_observers_error_at_a_later_tries_launch_goes_out_with_one_at_its_landing_noted(call: str):
    """The first try is declined and the second, due at once, launches and lands within
    the call."""
    net = kiln(tries=2, waits_for_launch=call == "launch")

    async def go() -> Exception:
        NetOperations.observe(net, at_the(TryLaunched, Landed), stop_on_failure=True)
        return await raised_by(net, call, WITH_TRIES)

    raised = asyncio.run(go())
    assert isinstance(raised, KeyError) and raised.args == ("seen TryLaunched",)
    assert raised.__notes__ == ["petritype: an observer raised too: KeyError: 'seen Landed'"]
    assert net.place("Shelf").tokens == ["Teapot"], "the try landed"


def test_several_observers_that_raise_at_the_landing_are_all_noted_after_the_launchs_error():
    net = kiln()

    async def go() -> Exception:
        NetOperations.observe(net, at_the(Launched, Landed), stop_on_failure=True)
        NetOperations.observe(net, at_the(Landed, words="also"), stop_on_failure=True)
        return await raised_by(net, "named fire", CALLS)

    raised = asyncio.run(go())
    assert raised.args == ("seen Launched",)
    assert raised.__notes__ == [
        "petritype: an observer raised too: KeyError: 'seen Landed'",
        "petritype: another observer raised too: KeyError: 'also Landed'",
    ]
