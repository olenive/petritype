"""Once a run's limit on launches is spent it takes no command from its inbox, one firing
at a time and concurrently alike: it lands what is in flight and launches the tries due,
and the commands wait in the inbox, in the order sent, for the next run.

No test waits by time: a function on a thread runs until its gate opens."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, ExecutionMode, Extend, Fire, Launch, NetOperations, Place, RunContext, Runner, RunSummary, SubnetPlace,
    Transition,
)

MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
WHERE = pytest.mark.parametrize("inside", [False, True], ids=["in the net run", "in a net inside"])


class Inbox(asyncio.Queue):
    """An inbox that says when a run waits on it (``waited_on``) and how often a run about
    to wait has looked at it (``looks``)."""

    def __init__(self) -> None:
        super().__init__()
        self.waited_on, self.looks = asyncio.Event(), 0

    def empty(self) -> bool:
        self.looks += 1
        return super().empty()

    async def get(self) -> Any:
        self.waited_on.set()
        return await super().get()

    def left(self) -> list[Any]:
        return [self.get_nowait() for _each in range(self.qsize())]


class Bakery:
    """``Bake``, on a thread, runs until ``gate`` opens; ``Taste``, inline, waits for its
    launch. ``Bake`` is in the net run, or in a subnet ``inside`` it."""

    def __init__(self, *, inside: bool = False) -> None:
        self.gate, self.begun = threading.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()

        def bake(loaf: int) -> int:
            loop.call_soon_threadsafe(self.begun.set)
            assert self.gate.wait(5)
            return loaf

        baking = [
            Place("Dough", int, [0]), Place("Baked", int),
            Transition("Bake", bake, inputs=[Arcs.take("loaf", "Dough")], outputs=[Arcs.output("out", "Baked")]),
        ]
        rest = [
            Place("Plates", int, [1]), Place("Tasted", int), Place("Post", str),
            Transition("Taste", lambda plate: plate, inputs=[Arcs.take("plate", "Plates")],
                       outputs=[Arcs.output("out", "Tasted")], waits_for_launch=True, inline=True),
        ]
        if inside:
            self.oven = NetOperations.build(baking, exposed=True)
            self.net = NetOperations.build([*rest, SubnetPlace("Oven", self.oven)], exposed=True)
        else:
            self.oven = self.net = NetOperations.build([*rest, *baking], exposed=True)

    def tokens(self, place: str) -> list[Any]:
        return list(self.net.place(place).tokens)

    async def run(self, mode: ExecutionMode, inbox: Inbox, limit: Any) -> RunSummary:
        return await asyncio.wait_for(
            Runner.run(RunContext(net=self.net, mode=mode, inbox=inbox, strict=True), stop_after_n_firings=limit), 5,
        )


@MODES
def test_a_run_that_may_launch_nothing_leaves_its_inbox_to_the_next(mode: ExecutionMode):
    async def go() -> None:
        bakery, inbox = Bakery(), Inbox()
        inbox.put_nowait(Extend("Post", ["letter"]))
        summary = await bakery.run(mode, inbox, 0)
        assert (summary.quiesced, summary.counts.launched) == (False, 0)
        assert bakery.tokens("Post") == [] and inbox.qsize() == 1
        bakery.gate.set()
        await bakery.run(mode, inbox, None)
        assert bakery.tokens("Post") == ["letter"] and inbox.empty()

    asyncio.run(go())


@MODES
@WHERE
def test_a_command_sent_while_a_run_at_its_limit_lands_what_is_in_flight_waits_for_the_next(
    inside: bool, mode: ExecutionMode,
):
    """A ``Launch`` among them, whose launch would have gone past the limit. They wake no
    run that waits: it does not look at its inbox."""
    async def go() -> None:
        bakery, inbox = Bakery(inside=inside), Inbox()
        await NetOperations.fire(bakery.net, "Taste")
        run = asyncio.ensure_future(bakery.run(mode, inbox, 1))
        await bakery.begun.wait()
        inbox.looks = 0
        sent = [Launch("Taste"), Extend("Post", ["letter"])]
        for command in sent:
            inbox.put_nowait(command)
        bakery.gate.set()
        summary = await run
        assert (summary.counts.launched, summary.counts.landed) == (1, 1)
        assert len(bakery.oven.place("Baked").tokens) == 1, "what was in flight landed"
        assert bakery.tokens("Tasted") == [] and bakery.tokens("Post") == []
        assert inbox.qsize() == 2 and inbox.looks == 0
        summary = await bakery.run(mode, inbox, None)
        assert bakery.tokens("Tasted") == [1] and bakery.tokens("Post") == ["letter"]
        assert summary.counts.launched == 1 and inbox.empty()

    asyncio.run(go())


@MODES
def test_a_command_that_spends_the_limit_is_the_last_the_run_takes(mode: ExecutionMode):
    async def go() -> None:
        bakery, inbox = Bakery(), Inbox()
        await NetOperations.fire(bakery.net, "Taste")
        sent = [Extend("Post", ["first"]), Launch("Taste"), Extend("Post", ["second"]), Fire("Bake")]
        for command in sent:
            inbox.put_nowait(command)
        summary = await bakery.run(mode, inbox, 1)
        assert summary.counts.launched == 1 and bakery.tokens("Tasted") == [1]
        assert bakery.tokens("Post") == ["first"] and inbox.left() == sent[2:]

    asyncio.run(go())


@MODES
def test_a_command_a_wait_took_as_the_limit_was_spent_goes_back_before_those_sent_after(mode: ExecutionMode):
    """The run waits on its inbox beside a firing in a net inside, launched before it
    began, and then the program's own launch spends its limit."""
    async def go() -> None:
        bakery, inbox = Bakery(inside=True), Inbox()
        await NetOperations.fire(bakery.oven, "Bake")
        await NetOperations.fire(bakery.net, "Taste")
        run = asyncio.ensure_future(bakery.run(mode, inbox, 1))
        await inbox.waited_on.wait()
        sent = [Extend("Post", ["first"]), Extend("Post", ["second"]), Extend("Post", ["third"])]
        for command in sent:
            inbox.put_nowait(command)
        await NetOperations.launch(bakery.net, "Taste")
        bakery.gate.set()
        summary = await run
        assert (summary.counts.launched, summary.counts.landed) == (1, 2)
        assert bakery.tokens("Post") == [] and inbox.left() == sent

    asyncio.run(go())
