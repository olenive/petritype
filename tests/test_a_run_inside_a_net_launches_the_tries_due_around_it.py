"""A run on a net inside another launches the tries due in the nets around it too, as a call
there does (rules/firing.md 2, rules/nets-inside-nets.md 22): the earliest due in the whole
tree first, then from the outermost net down. So a run whose net a firing around it holds
between tries wakes as that firing's next try is due, launches it, and goes on once it lets
go, though no other call lands. How that firing ends is none of the run's.

No test waits by time: the clocks stand still or read a source moved by hand. A bound of 5
seconds is reached only by a run that never goes on."""

import asyncio
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ManualTime, Nested, Net, NetOperations, Place, RunContext, Runner, SubnetPlace, Timings, Transition,
    TryFailed, TryLaunched,
)
from petritype import runtime
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import (
    BEFORE, HOLDS, JOBS, MINUTE, MODES, NINE, City, fired, jobs, looks, running,
)


def declined(x: Any) -> None:
    raise ValueError("declined")


@MODES
@pytest.mark.parametrize("rate", [0, 1], ids=["standing still", "moving"])
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
@pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])
@pytest.mark.parametrize("holds", HOLDS)
def test_one_that_holds_the_runs_net_is_tried_again_and_the_run_goes_on(
    holds: str, deep: bool, inline: bool, rate: float, mode: ExecutionMode,
):
    """``Move`` is declined three times, a minute between, and then fails. No other call lands. A
    clock that stands still is moved to each try by the run, given an instant."""
    async def go() -> None:
        city = City(holds, deep=deep, rate=rate, inline=inline, declines=True, tries=3,
                    wait_between_tries=Timings.after(MINUTE))
        failed: asyncio.Queue[int] = asyncio.Queue()
        NetOperations.observe(
            city.net, lambda event, *_where: failed.put_nowait(event.try_number) if isinstance(event, TryFailed) else None,
        )
        run = running(city.ran, mode, None if rate else NINE + 2 * MINUTE)
        [move] = await city.held(run)
        for tries in (1, 2):
            assert await asyncio.wait_for(failed.get(), 5) == tries, "a try on a thread is landed by the run"
            if rate:
                assert move.between_tries and city.done() == BEFORE and not run.done()
                await looks()
                city.source.move_on(MINUTE)
        summary = await asyncio.wait_for(run, 5)
        assert move.outcome is not None and move.outcome.kind == "transition_function"
        assert summary.quiesced and city.done() == JOBS
        assert (summary.counts.landed, summary.counts.failed) == (JOBS, 0), "a failure around is none of the run's"

    asyncio.run(go())


class Street:
    """``Shop``, run on its own, in a ``Street`` whose ``Charge``, inline, is declined once and
    waits ``waits`` minutes for its second try; ``more`` in the street and in the shop."""

    def __init__(self, *more: Any, shop: tuple[Any, ...] = (), waits: float = 1, rate: float = 0, **charge: Any) -> None:
        self.source, self.tried, self.order = ManualTime(NINE), 0, []

        def charges(x: int) -> None:
            self.tried += 1
            self.order.append("Charge")
            if self.tried == 1:
                raise ValueError("declined")

        self.shop = NetOperations.build([*jobs(), *shop], exposed=True)
        self.net = NetOperations.build([
            SubnetPlace("Shop", self.shop), Place("Orders", int, [7]),
            Transition("Charge", charges, inputs=[Arcs.take("x", "Orders")], tries=2,
                       wait_between_tries=Timings.after(waits * MINUTE), **{"inline": True, **charge}),
            *more,
        ], exposed=True, record_events=True, clock=Clock.simulated(NINE, rate=rate, source=self.source))

    async def run(self, mode: ExecutionMode, limit: Optional[int] = None, **of: Any) -> Any:
        return await asyncio.wait_for(Runner.run(RunContext(net=self.shop, mode=mode), stop_after_n_firings=limit, **of), 5)


@MODES
@pytest.mark.parametrize("limit", [None, 0], ids=["to its end", "at its limit"])
def test_one_that_holds_nothing_is_launched_by_the_runs_first_round(limit: Optional[int], mode: ExecutionMode):
    async def go() -> None:
        street = Street()
        charge = await fired(street.net, "Charge")
        NetOperations.advance(street.net, by=MINUTE)
        street.net.drain_events()
        summary = await street.run(mode, limit)
        assert charge.outcome is not None and charge.outcome.landed
        assert summary.counts.launched == summary.counts.landed == (JOBS if limit is None else 0)
        told = [event for event in street.net.drain_events() if isinstance(event, (TryLaunched, Nested))]
        assert isinstance(told[0], TryLaunched), "before the run's own, in the log of the net around"

    asyncio.run(go())


@MODES
def test_one_due_later_that_holds_nothing_is_not_waited_for(mode: ExecutionMode):
    async def go() -> None:
        street = Street(rate=1)
        charge = await fired(street.net, "Charge")
        assert (await street.run(mode)).quiesced and charge.between_tries and street.tried == 1

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("ring_due, order", [(1, ["Ring", "Charge"]), (2, ["Charge", "Ring"]), (3, ["Charge", "Ring"])])
def test_the_earliest_due_in_the_whole_tree_goes_first_then_the_outermost_nets(
    ring_due: float, order: list[str], mode: ExecutionMode,
):
    """``Charge`` is due two minutes on, in the net around; ``Ring``, in the run's."""
    async def go() -> None:
        def ring(x: int) -> None:
            street.order.append("Ring")
            if street.order.count("Ring") == 1:
                raise ValueError("declined")

        street = Street(waits=2, rate=1, shop=(
            Place("Bells", int, [1]),
            Transition("Ring", ring, inputs=[Arcs.take("x", "Bells")], inline=True, tries=2,
                       wait_between_tries=Timings.after(ring_due * MINUTE)),
        ))
        await fired(street.net, "Charge")
        await fired(street.shop, "Ring")
        street.source.move_on(3 * MINUTE)
        await street.run(mode)
        assert street.order == ["Charge", "Ring", *order]
        told = [event.event if isinstance(event, Nested) else event for event in street.net.drain_events()]
        assert [event.transition for event in told if isinstance(event, TryLaunched)] == order, "and the log tells it so"

    asyncio.run(go())


@MODES
def test_none_launches_once_the_runs_instant_has_passed(mode: ExecutionMode):
    """The run's own first job moves the clock past the instant at which the try came due."""
    async def go() -> None:
        street = Street(rate=1, shop=(
            Place("Clocks", int, [1]),
            Transition("Wind", lambda x: street.source.move_on(2 * MINUTE), inputs=[Arcs.take("x", "Clocks")],
                       inline=True, priority=1),
        ))
        charge = await fired(street.net, "Charge")
        summary = await street.run(mode, until=NINE + 1.5 * MINUTE)
        assert charge.between_tries and street.tried == 1 and not summary.quiesced

    asyncio.run(go())


@MODES
def test_one_that_waits_for_a_thread_launches_once_a_firing_around_gives_one_back(mode: ExecutionMode):
    """``Move``, between tries, holds the shop; ``Mix``, beside it, has the one thread as its try
    comes due. No other call lands."""
    async def go() -> None:
        gate, moves, source = threading.Event(), [], ManualTime(NINE)

        def move(shop: Net) -> None:
            moves.append(1)
            if len(moves) == 1:
                raise ValueError("declined")

        shop = NetOperations.build(jobs(), exposed=True)
        net = NetOperations.build([
            Place("Shops", Net, [shop], nested=True, stepping="passive"), Place("Bowls", int, [1]),
            Transition("Move", move, inputs=[Arcs.read("shop", "Shops")], tries=2, wait_between_tries=Timings.after(MINUTE)),
            Transition("Mix", lambda x: gate.wait(5) and None, inputs=[Arcs.take("x", "Bowls")]),
        ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))
        reached = asyncio.Event()
        NetOperations.observe(shop, lambda *_event: reached.set())
        run = asyncio.ensure_future(Runner.run(RunContext(net=shop, mode=mode, threads=1)))
        try:
            await reached.wait()
            moving = await fired(net, "Move")
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
            assert moving.between_tries
            mix = await fired(net, "Mix")
            source.move_on(MINUTE)
            await looks()
            assert moving.between_tries and len(moves) == 1 and not run.done(), "due, with no thread to be had"
        finally:
            gate.set()
        assert (await asyncio.wait_for(run, 5)).quiesced and len(shop.place("Done").tokens) == JOBS
        for each in (mix, moving):
            assert each.outcome is not None and each.outcome.landed, each

    asyncio.run(go())


@MODES
def test_a_run_whose_net_one_holds_that_cannot_launch_looks_once_and_waits_on(mode: ExecutionMode, monkeypatch):
    """``Lock`` holds the run's net, its try due, and ``Move``, reserved, the net ``Lock`` is in."""
    async def go() -> None:
        inner = NetOperations.build(jobs())
        middle = NetOperations.build([
            Place("Bay", Net, [inner], nested=True, stepping="passive"),
            Transition("Lock", declined, inputs=[Arcs.read("x", "Bay")], inline=True, tries=2,
                       wait_between_tries=Timings.after(MINUTE)),
        ], exposed=True)
        net = NetOperations.build([
            Place("Middles", Net, [middle], nested=True, stepping="passive"),
            Transition("Move", lambda middle: None, inputs=[Arcs.read("middle", "Middles")], waits_for_launch=True,
                       inline=True),
        ], clock=Clock.simulated(NINE), exposed=True)
        run = running(inner, mode)
        await asyncio.sleep(0)
        lock = await fired(middle, "Lock")
        await fired(net, "Move")
        await looks()
        rounds: list[RunContext] = []
        launch_due = runtime._launch_due
        monkeypatch.setattr(runtime, "_launch_due", lambda ctx, *given, **named: rounds.append(ctx) or launch_due(ctx, *given, **named))
        NetOperations.advance(net, by=MINUTE)
        await looks()
        assert lock.between_tries and not run.done() and len(rounds) <= 2, "a round's two looks"
        await NetOperations.cancel(net, "Move")
        assert (await asyncio.wait_for(run, 5)).quiesced and len(inner.place("Done").tokens) == JOBS
        assert lock.outcome is not None and lock.outcome.kind == "transition_function"

    asyncio.run(go())
