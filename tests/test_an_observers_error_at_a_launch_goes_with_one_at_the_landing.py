"""An observer that raises as an inline firing's launch, or its later try's, is told has
its error raised once the launch is whole; where an observer raises again as the firing
then lands within the same call, both go out of the call: the launch's error, the first
raised, with the landing's noted on it, as within one change. Before, the landing's error
left the call alone and the launch's was lost. So for a fire by name and unnamed, a step,
a launch of a reserved firing and both runs. A run that lands the firing as it ends notes
the landing's error as an observer's, with its type, as a run stopped notes a second
landing's."""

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


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_runs_note_of_an_observers_error_at_a_landing_says_an_observer_raised(mode: ExecutionMode):
    """A run ends with the launch's error and lands the inline firing as it ends; the
    note on the error says that an observer raised there, with its type, where it said
    that the firing failed as it landed, which it did not."""
    net = kiln()

    async def go() -> Exception:
        NetOperations.observe(net, at_the(Launched, Landed), stop_on_failure=True)
        return await raised_by(net, "run", {"run": lambda net: Runner.run(RunContext(net=net, mode=mode))})

    raised = asyncio.run(go())
    assert isinstance(raised, KeyError) and raised.args == ("seen Launched",)
    assert raised.__notes__ == [
        "petritype: an observer raised at the landing of 'Dry' as the run ended: KeyError: 'seen Landed'"
    ]
    assert net.place("Shelf").tokens == ["Teapot"], "the firing landed"


def test_a_stopped_runs_note_of_a_second_observers_error_at_a_landing_says_an_observer_raised():
    """A concurrent run stopped with two async firings in flight lands both as it ends,
    and an observer raises at each landing: the first error leaves the run, the second
    noted on it as an observer's, where it said the firing failed too."""
    gate = asyncio.Event()

    async def slow(x: int) -> int:
        await gate.wait()
        return x

    net = NetOperations.build([
        Place("In", int, [1, 2]), Place("Out", int),
        Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], auto_concurrency=2),
    ], exposed=True)

    def at_each_landing(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Landed):
            raise KeyError(f"seen Landed {event.firing}")

    async def go() -> Exception:
        NetOperations.observe(net, at_each_landing, stop_on_failure=True)
        stop = asyncio.Event()
        for _ in range(2):
            assert await NetOperations.fire(net, "Slow") is not None
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net, mode=ExecutionMode.CONCURRENT, stop=stop)))
        await turns()
        stop.set()
        await turns()
        assert not run.done(), "the stopped run waits for what is in flight"
        gate.set()
        try:
            await run
        except Exception as error:
            return error
        raise AssertionError("the run raised nothing")

    raised = asyncio.run(go())
    assert isinstance(raised, KeyError) and raised.args == ("seen Landed 1",)
    assert raised.__notes__ == [
        "petritype: an observer raised at the landing of 'Slow' as the run stopped: KeyError: 'seen Landed 2'"
    ]
    assert net.place("Out").tokens == [1, 2], "both landed"


async def turns() -> None:
    """Let a run that goes beside the test take every turn it can."""
    for _ in range(100):
        await asyncio.sleep(0)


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
