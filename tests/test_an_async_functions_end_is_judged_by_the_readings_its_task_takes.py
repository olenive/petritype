"""An async transition function's end is judged by the readings its task takes as the
function, and its placement function, return or raise: the real time passed, for its
real-time limit, and its net's clock, for its net-time deadline. The loop may run the
task's done callback well after the function ended, and a call may find the task ended
before that callback runs; either way the firing is told as the function ended. One that
ended before its limit is told in time on every path, a landing, a wait, a cancel and a
run that lets go of it, however late the loop turns; one that ended after it is told by
the limit. It was told late wherever the source moved between the function's end and its
task's done callback.

Each function is gated on events; the test goes on before the task's done callback runs,
and time passes only when a source moved by hand is moved."""

import asyncio
import datetime

import pytest

from petritype import (
    Arcs, Clock, Failed, FunctionReturned, Landed, ManualTime, NetOperations, Place, Placement, RunContext, Runner,
    Timings, Transition,
)

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
PATHS = ["catch_up", "said_first", "wait", "cancel_in_flight", "run_lets_go"]
OWN = {
    "raises": ("transition_function", "Cracked: Teapot cracked as it cooled"),
    "places": ("placement_function", "Cracked: no room on the shelf for Teapot"),
}
LIMIT_WORDS = {
    "timed_out": "TimedOutError: firing 1 of transition 'Dry' ran out of its real_time_limit of 0.03 s",
    "deadline_passed": (
        "DeadlinePassedError: firing 1 of transition 'Dry' had not landed by its net-time deadline, "
        "2026-12-12T09:05:00.000Z"
    ),
}


class Cracked(Exception):
    """A pot that breaks as it cools."""


async def one_turn() -> None:
    """Let every callback the loop has already scheduled run, a task's done callback
    among them, and no more: a future set by the callback scheduled after them."""
    loop = asyncio.get_running_loop()
    turned = loop.create_future()
    loop.call_soon(turned.set_result, None)
    await turned


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack. ``Dry`` is async: it says it has
    begun, waits for ``go_on`` and ends as ``ends`` says, ``"raises"``, ``"returns"`` or
    ``"places"``, returning to a placement function that raises; it says ``ending`` as
    it ends, so the test goes on before its task's done callback runs. Its firing has a
    real-time limit of 0.03 s, or, for ``"deadline_passed"``, a net-time deadline five
    minutes on, on a simulated clock. Real time is ``source``, moved by hand."""

    def __init__(self, ends: str, limit: str) -> None:
        self.ends = ends
        self.limit = limit
        self.entered, self.go_on, self.ending = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.source = ManualTime(NINE)
        limits: dict = {"real_time_limit": 0.03} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        self.net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", self.dry, placement_function=self.place if ends == "places" else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **limits,
            ),
        ], record_events=True, exposed=True, clock=(
            Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        ))

    async def dry(self, pot: str) -> str:
        self.entered.set()
        try:
            await self.go_on.wait()
        finally:
            self.ending.set()
        if self.ends == "raises":
            raise Cracked(f"{pot} cracked as it cooled")
        return pot

    @staticmethod
    def place(pot: str) -> Placement:
        raise Cracked(f"no room on the shelf for {pot}")

    def past_the_limit(self) -> None:
        self.source.move_on(datetime.timedelta(seconds=1) if self.limit == "timed_out" else 6 * MINUTE)

    async def ends_and_the_source_moves(self, before: bool) -> None:
        """Let the function end, and move the source past the limit: after the function
        ended, ``before`` (it ended in time), or before it resumes. The test goes on
        before its task's done callback runs."""
        self.go_on.set()
        if not before:
            self.past_the_limit()  # the function resumes after this
        await self.ending.wait()
        if before:
            self.past_the_limit()


async def told(path: str, ends: str, limit: str, before: bool) -> tuple:
    """End ``Dry``'s function as the case says, look by ``path``, and hand back how the
    firing was told: ``("landed",)`` or the kind and the error of its ``Failed``."""
    kiln = Kiln(ends, limit)
    net = kiln.net
    if path == "run_lets_go":
        run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
        await kiln.entered.wait()
        await kiln.ends_and_the_source_moves(before)
        run.cancel()  # its clean-up runs after the task's done callback, the firing not landed
        with pytest.raises(asyncio.CancelledError):
            await run
    else:
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing._flight is not None
        flight = firing._flight
        await kiln.entered.wait()
        await kiln.ends_and_the_source_moves(before)
        assert flight.task is not None and flight.task.done() and flight.done is None, (
            "its task ended, and its done callback has not run"
        )
        if path == "catch_up":
            await NetOperations.catch_up(net)
        elif path == "said_first":
            await one_turn()
            assert flight.done is not None, "its task's done callback ran"
            await NetOperations.catch_up(net)
        elif path == "wait":
            await NetOperations.wait(net, [firing])
        else:
            await NetOperations.cancel_in_flight(net)
        assert firing.outcome is not None
    await NetOperations.catch_up(net)
    events = net.drain_events()
    assert not any(isinstance(event, FunctionReturned) for event in events), "nothing was abandoned"
    failed = [event for event in events if isinstance(event, Failed)]
    if any(isinstance(event, Landed) for event in events):
        assert failed == [] and net.place("Shelf").tokens == ["Teapot"]
        return ("landed",)
    [one] = failed
    assert not one.abandoned and net.place("Rack").tokens == ["Teapot"]
    return (one.kind, one.error)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
@pytest.mark.parametrize("ends", ["raises", "returns", "places"])
def test_an_async_function_that_ended_before_its_limit_is_told_in_time_however_late_its_task_says_so(
    path: str, limit: str, ends: str,
):
    """It ends before its limit, and the source moves past the limit before its task's
    done callback runs: told as in time, its own failure, its placement function's, or
    landed. A run that lets go of it tells a failure as a landing would, and a return as
    the run's cancel, since it lands nothing. It was told by the limit, saying it failed
    late, or ended late with its result refused."""
    got = asyncio.run(told(path, ends, limit, before=True))
    if ends == "returns":
        expected = ("landed",) if path != "run_lets_go" else (
            "cancelled", "CancelledError: the firing was cancelled before it landed",
        )
    else:
        expected = OWN[ends]
    assert got == expected


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
@pytest.mark.parametrize("ends", ["raises", "returns", "places"])
def test_an_async_function_that_ended_after_its_limit_is_told_late_however_its_task_says_so(
    path: str, limit: str, ends: str,
):
    """It ends after its limit, the source moved before it resumed: told by the limit
    on every path, saying it failed late, then its failure, or that it ended late and
    its result is refused."""
    kind, error = asyncio.run(told(path, ends, limit, before=False))
    assert kind == limit
    if ends == "returns":
        assert error == f"{LIMIT_WORDS[limit]}: it ended late, and its result is refused"
    else:
        function = "transition" if ends == "raises" else "placement"
        assert error == f"{LIMIT_WORDS[limit]}: it failed late; then its {function} function failed: {OWN[ends][1]}"
