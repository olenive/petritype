"""A cancellation keeps its own words on every path. An async transition function that
raises ``CancelledError("...")`` itself, or whose task the program cancels with
``cancel("...")``, before its first step or as it runs, fails its firing as
``cancelled`` in those words, on its ``Failed`` and as its outcome's cause, whichever
call finds it: a landing before or after its task's done callback runs, a wait, a run,
a run that lets go of it, and ``cancel_in_flight``, which lands it as what has ended.
One with no words is told ``"the transition function's task was cancelled"``. A task
that ended so as ``cancel_in_flight`` was cancelling the nets around it is told after
the library's cancel, as any failure of its function is.

They were told ``"the transition function's task was cancelled"``, and
``cancel_in_flight`` that reached the task before its done callback ran told the
library's own cancel, the cancellation's words nowhere; a landing that came first
found nothing to land.

Each function is gated on events; nothing waits by time."""

import asyncio

import pytest

from petritype import (
    Arcs, Failed, Firing, Net, NetOperations, Place, RunContext, Runner, SubnetPlace, Transition,
    TransitionFailedError,
)

GENERIC = "the transition function's task was cancelled"
WORDS = {"raises_its_own": "it gave up", "cancelled_with_words": "the kiln was switched off", "cancelled_bare": GENERIC}
PATHS = ["catch_up", "said_first", "wait", "cancel_in_flight", "run", "run_lets_go"]


async def one_turn() -> None:
    """Let every callback the loop has already scheduled run, a task's done callback
    among them, and no more."""
    loop = asyncio.get_running_loop()
    turned = loop.create_future()
    loop.call_soon(turned.set_result, None)
    await turned


def told(net: Net, firing: Firing) -> tuple[str, str, str]:
    """The kind and error of the firing's ``Failed``, and its outcome's cause in words."""
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    outcome = firing.outcome
    assert outcome is not None and isinstance(outcome.error, TransitionFailedError)
    cause = outcome.error.__cause__
    assert isinstance(cause, asyncio.CancelledError)
    assert net.place("Rack").tokens == ["Teapot"]
    return failed.kind, failed.error, str(cause)


async def cancelled(how: str, path: str) -> tuple[str, str, str]:
    """``Dry``'s async function ends cancelled as ``how`` says, and ``path`` finds it."""
    entered, go_on, ending = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def dry(pot: str) -> str:
        entered.set()
        try:
            await go_on.wait()
        finally:
            ending.set()
        raise asyncio.CancelledError("it gave up")

    net = NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str),
        Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
    ], record_events=True, exposed=True)
    run = None
    if path in ("run", "run_lets_go"):
        run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
        await entered.wait()
        [flight] = net._live.values()
        firing = flight.handle
    else:
        handle = await NetOperations.fire(net, "Dry")
        assert handle is not None and handle._flight is not None
        firing, flight = handle, handle._flight
        await entered.wait()
    assert flight.task is not None
    if how == "raises_its_own":
        go_on.set()
    elif how == "cancelled_with_words":
        flight.task.cancel("the kiln was switched off")
    else:
        flight.task.cancel()
    await ending.wait()  # its task has ended; its done callback has not run
    if run is not None:
        if path == "run_lets_go":
            run.cancel()  # its clean-up lets go of the firing, which nobody landed
            with pytest.raises(asyncio.CancelledError):
                await run
        else:
            with pytest.raises(TransitionFailedError) as raised:
                await run  # cancelled at no one's asking, it ends the run
            assert str(raised.value.__cause__) == WORDS[how]
    elif path == "catch_up":
        await NetOperations.catch_up(net)
    elif path == "said_first":
        await one_turn()
        assert flight.done is not None, "its task's done callback ran"
        await NetOperations.catch_up(net)
    elif path == "wait":
        await NetOperations.wait(net, [firing])
    else:
        assert flight.done is None
        await NetOperations.cancel_in_flight(net)
    assert firing.outcome is not None, "found ended by the first call that looked"
    return told(net, firing)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("how", list(WORDS))
def test_an_async_functions_cancellation_is_told_in_its_own_words_on_every_path(how: str, path: str):
    words = WORDS[how]
    assert asyncio.run(cancelled(how, path)) == ("cancelled", f"CancelledError: {words}", words)


def test_a_task_cancelled_before_its_first_step_is_told_in_the_cancels_words():
    """The program cancels the task before its function was ever called: the task holds
    the cancellation's words, and the firing is told in them."""
    async def go() -> tuple[str, str, str]:
        async def dry(pot: str) -> str:
            return pot

        net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ], record_events=True)
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing._flight is not None and firing._flight.task is not None
        firing._flight.task.cancel("the kiln was switched off before it began")
        await NetOperations.wait(net, [firing])
        return told(net, firing)

    words = "the kiln was switched off before it began"
    assert asyncio.run(go()) == ("cancelled", f"CancelledError: {words}", words)


def test_a_task_cancelled_as_the_nets_around_it_are_cancelled_is_told_after_the_cancel_in_its_own_words():
    """The program cancels the task of a firing in a subnet just before
    ``cancel_in_flight`` on the net around it; the task ends while the cancel stops the
    outer net's task, before it reaches the subnet. The subnet's firing is told by the
    library's cancel, then its function's cancellation in its own words, which is the
    cancel's cause."""
    async def go() -> tuple[str, str, str]:
        began, inner_began = asyncio.Event(), asyncio.Event()

        async def slow(x: int) -> int:
            began.set()
            await asyncio.Event().wait()
            return x

        async def dry(pot: str) -> str:
            inner_began.set()
            await asyncio.Event().wait()
            return pot

        inner = NetOperations.build([
            Place("Rack", str, ["Teapot"], port=True), Place("Shelf", str, port=True),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ], template="Kiln", record_events=True, exposed=True)
        outer = NetOperations.build([
            Place("In", int, [1]), Place("Out", int), SubnetPlace("Kiln", inner),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
        ])
        await NetOperations.fire(outer, "Slow")
        firing = await NetOperations.fire(inner, "Dry")
        assert firing is not None and firing._flight is not None and firing._flight.task is not None
        await began.wait()
        await inner_began.wait()
        task = firing._flight.task
        task.cancel("the kiln was switched off")
        await NetOperations.cancel_in_flight(outer)
        assert task.done() and firing.outcome is not None
        kind, error, _cause = told(inner, firing)
        assert firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert cause is not None
        return kind, error, str(cause.__cause__)

    assert asyncio.run(go()) == (
        "cancelled",
        "CancelledError: the firing was cancelled before it landed; then its transition function failed: "
        "CancelledError: the kiln was switched off",
        "the kiln was switched off",
    )
