"""When a call stops a firing's async function, for its real-time limit, its net-time
deadline or a cancel, the firing's failure says that nothing runs on once the function's
code can no longer run, however the function ended as it was stopped (``rules/firing.md``
18). Where the function goes on past the stop it is abandoned, and the failure does not
say so; nor does that of a firing whose function the library did not stop: one that had
ended by itself, one the program cancelled, one on a thread, one between tries.

Each function waits on events that only its test sets; time passes only when a source
moved by hand is moved."""

import asyncio
import datetime
import threading
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, ManualTime, Net, NetOperations, Place, RunContext, Runner, Timings,
    Transition, TryFailed,
)
from petritype.core.net_components import AbandonedFunctions

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
STOPPED = ": its async function was stopped, and nothing runs on"
NEVER_BEGAN = ": its transition function had not begun, and never runs"
ABANDONED = ": its function, abandoned, has not returned, and no net launches beside it until it returns"
CANCEL = "CancelledError: the firing was cancelled before it landed"
FIRST = {
    "limit": "TimedOutError: firing 1 of transition 'Dry' ran out of its real_time_limit of 60 s",
    "deadline": "DeadlinePassedError: firing 1 of transition 'Dry' had not landed by its net-time deadline, "
    "2026-12-23T09:01:00.000Z",
    "cancel": CANCEL,
    "a sequential run cancelled": CANCEL,
    "a concurrent run cancelled": CANCEL,
}
RUNS = {
    "a sequential run cancelled": ExecutionMode.SEQUENTIAL, "a concurrent run cancelled": ExecutionMode.CONCURRENT,
}


def kiln(dry: Callable[..., Any], how: str, source: ManualTime, **settings: Any) -> Net:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry`` with the limit ``how``
    ends it by."""
    limits: dict[str, Any] = (
        {"net_time_deadline": Timings.after(MINUTE), "real_time_limit": 600} if how == "deadline"
        else {"real_time_limit": 60}
    )
    return NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str),
        Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")],
                   **limits, **settings),
    ], record_events=True, exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))


async def ended(net: Net, how: str, source: ManualTime, begun: Callable[[], Awaitable[Any]]) -> Failed | TryFailed:
    """Fire ``Dry`` and, once ``begun``, end its firing, or its try, as ``how`` says;
    what the net tells of its failure."""
    if how in RUNS:
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=RUNS[how])))
        await begun()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
    else:
        assert await NetOperations.fire(net, "Dry") is not None
        await begun()
        if how == "cancel":
            await NetOperations.cancel_in_flight(net)
        else:
            source.move_on(MINUTE)
            await NetOperations.catch_up(net)
    [failed] = [event for event in net.drain_events() if isinstance(event, (Failed, TryFailed))]
    return failed


@pytest.mark.parametrize("ends", ["stops", "returns", "raises"])
@pytest.mark.parametrize("how", FIRST)
def test_once_the_function_stopped_can_no_longer_run_its_failure_says_nothing_runs_on(how: str, ends: str):
    async def go() -> None:
        began = asyncio.Event()

        async def dry(pot: str) -> str:
            began.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                if ends == "stops":
                    raise
                if ends == "raises":
                    raise ValueError("it cracked") from None
            return pot

        source = ManualTime(NINE)
        net = kiln(dry, how, source)
        failed = await ended(net, how, source, began.wait)
        then = "; then its transition function failed: ValueError: it cracked" if ends == "raises" else ""
        assert failed.error == f"{FIRST[how]}{STOPPED}{then}"
        assert not failed.abandoned and AbandonedFunctions.of(net) == (), "nothing runs on"

    asyncio.run(go())


@pytest.mark.parametrize("how", FIRST)
def test_while_a_function_stopped_goes_on_its_failure_does_not_say_so(how: str):
    async def go() -> None:
        began, release = asyncio.Event(), asyncio.Event()
        tasks: list[asyncio.Task] = []

        async def dry(pot: str) -> str:
            task = asyncio.current_task()
            assert task is not None
            tasks.append(task)
            began.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
            return pot

        source = ManualTime(NINE)
        net = kiln(dry, how, source)
        failed = await ended(net, how, source, began.wait)
        assert failed.abandoned and len(AbandonedFunctions.of(net)) == 1, "its code may still run"
        assert failed.error == FIRST[how] + ("" if FIRST[how] == CANCEL else ABANDONED)
        release.set()
        await asyncio.wait(tasks)
        await NetOperations.catch_up(net)
        assert AbandonedFunctions.of(net) == ()

    asyncio.run(go())


@pytest.mark.parametrize("how", ["limit", "deadline", "cancel"])
def test_a_function_stopped_before_it_began_is_said_never_to_run(how: str):
    async def go() -> None:
        async def dry(pot: str) -> str:
            raise AssertionError("it never runs")

        async def at_once() -> None:
            """No turn of the loop: the task has not taken its first step."""

        source = ManualTime(NINE)
        net = kiln(dry, how, source)
        failed = await ended(net, how, source, at_once)
        assert failed.error == f"{FIRST[how]}{NEVER_BEGAN}"
        assert not failed.abandoned and AbandonedFunctions.of(net) == ()

    asyncio.run(go())


def test_a_try_stopped_at_its_limit_says_nothing_runs_on():
    async def go() -> None:
        began = asyncio.Event()

        async def dry(pot: str) -> str:
            began.set()
            await asyncio.Event().wait()
            return pot

        source = ManualTime(NINE)
        net = kiln(dry, "limit", source, tries=2, wait_between_tries=Timings.after(MINUTE))
        failed = await ended(net, "limit", source, began.wait)
        assert isinstance(failed, TryFailed) and failed.error == FIRST["limit"] + STOPPED
        await NetOperations.cancel_in_flight(net)
        [cancelled] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert cancelled.error == f"{CANCEL}; its try had failed: {failed.error}", (
            "the cancel, between tries, stopped nothing: the try's words alone say it"
        )

    asyncio.run(go())


def test_a_cancel_of_a_firing_whose_function_the_program_cancelled_says_nothing_of_a_stop():
    """The program's cancel ends the function in the turn the library's cancel gives."""
    async def go() -> None:
        began = asyncio.Event()
        tasks: list[asyncio.Task] = []

        async def dry(pot: str) -> str:
            task = asyncio.current_task()
            assert task is not None
            tasks.append(task)
            began.set()
            await asyncio.Event().wait()
            return pot

        async def the_program_cancels() -> None:
            await began.wait()
            tasks[0].cancel("the program's")

        source = ManualTime(NINE)
        net = kiln(dry, "cancel", source)
        failed = await ended(net, "cancel", source, the_program_cancels)
        assert failed.kind == "cancelled" and "the program's" in failed.error and "runs on" not in failed.error
        assert not failed.abandoned

    asyncio.run(go())


def test_a_cancel_that_abandons_a_function_on_a_thread_says_nothing_of_a_stop():
    async def go() -> None:
        began, release = threading.Event(), threading.Event()
        threads: list[threading.Thread] = []

        def dry(pot: str) -> str:
            threads.append(threading.current_thread())
            began.set()
            release.wait(5)
            return pot

        source = ManualTime(NINE)
        net = kiln(dry, "cancel", source)
        failed = await ended(net, "cancel", source, lambda: asyncio.to_thread(began.wait, 5))
        assert failed.error == CANCEL and failed.abandoned
        release.set()
        await asyncio.to_thread(threads[0].join, 5)

    asyncio.run(go())
