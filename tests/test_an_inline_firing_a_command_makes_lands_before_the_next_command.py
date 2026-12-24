"""In a run, a ``Fire`` or a ``Launch`` taken from the inbox whose transition function is
inline has landed, failed or gone between tries before the next command is applied, as the
program's own fire has by the time it answers (``rules/firing.md`` 2). A failure is told,
the commands after it are applied all the same, and the run then ends with it.
``Runner.drain_inbox``, a synchronous call, lands nothing.

A kitchen: ``Fill`` fills a kettle, ``Boil`` boils what is filled. Both are switched on or
off, or wait for their launch, so that what the run itself would choose is out of the way."""

import asyncio
import datetime
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, CommandRefused, ExecutionMode, Extend, Failed, Fire, Landed, Launch, Launched, ManualTime, Net,
    NetOperations, NotEnabledError, Place, Reserved, RunContext, Runner, SetParam, Timings, Transition,
    TransitionFailedError, TryFailed, TryLaunched,
)

NINE = datetime.datetime(2026, 12, 24, 9, 0, tzinfo=datetime.timezone.utc)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


def kitchen(fill: Callable[[str], str] = lambda kettle: kettle, *, clock: Optional[Clock] = None, **filling: Any) -> Net:
    """``Boil`` takes only what ``Fill`` gives."""
    return NetOperations.build([
        Place("Empty", str, ["kettle"]), Place("Full", str), Place("Hot", str),
        Transition("Fill", fill, inline=True, inputs=[Arcs.take("kettle", "Empty")],
                   outputs=[Arcs.output("full", "Full")], **filling),
        Transition("Boil", lambda kettle: kettle, inline=True, inputs=[Arcs.take("kettle", "Full")],
                   outputs=[Arcs.output("hot", "Hot")]),
    ], params={"heat": 1}, exposed=True, record_events=True, clock=clock or Clock.simulated(NINE))


def queued(net: Net, mode: ExecutionMode, *commands: Any) -> RunContext:
    inbox: asyncio.Queue = asyncio.Queue()
    for command in commands:
        inbox.put_nowait(command)
    return RunContext(net=net, mode=mode, inbox=inbox)


def tokens(net: Net, place: str) -> list[str]:
    return list(net.place_named(place).tokens)


def told(net: Net) -> list[tuple[str, Any]]:
    """What happened in ``net``, each event with the transition it tells of."""
    return [
        (type(event).__name__, getattr(event, "transition", None)) for event in net.drain_events()
        if isinstance(event, (Launched, Landed, Failed, TryFailed, TryLaunched, Reserved, CommandRefused))
    ]


@pytest.mark.parametrize("mode", MODES)
def test_what_a_fire_gives_is_there_for_the_next_fire(mode):
    net = kitchen()
    summary = asyncio.run(Runner.run(queued(net, mode, Fire("Fill"), Fire("Boil"))))
    assert told(net) == [("Launched", "Fill"), ("Landed", "Fill"), ("Launched", "Boil"), ("Landed", "Boil")]
    assert summary.quiesced and summary.counts.launched == 2 and tokens(net, "Hot") == ["kettle"]


@pytest.mark.parametrize("mode", MODES)
def test_a_run_at_its_limit_has_fired_both_though_it_could_choose_neither(mode):
    net = kitchen()
    summary = asyncio.run(Runner.run(queued(net, mode, Fire("Fill"), Fire("Boil")), stop_after_n_firings=2))
    assert tokens(net, "Hot") == ["kettle"] and summary.counts.landed == 2


@pytest.mark.parametrize("mode", MODES)
def test_what_a_launch_gives_is_there_for_the_next_fire(mode):
    net = kitchen(waits_for_launch=True)
    asyncio.run(Runner.run(queued(net, mode, Fire("Fill"), Launch("Fill"), Fire("Boil"))))
    assert told(net) == [
        ("Reserved", "Fill"), ("Launched", "Fill"), ("Landed", "Fill"), ("Launched", "Boil"), ("Landed", "Boil"),
    ]


@pytest.mark.parametrize("mode", MODES)
def test_a_failure_is_told_and_the_commands_after_it_are_applied_before_the_run_ends_with_it(mode):
    def spilt(kettle: str) -> str:
        raise ValueError(f"the {kettle} spilt")

    net = kitchen(spilt)
    ctx = queued(net, mode, Fire("Fill"), Extend("Full", ["pan"]), Fire("Boil"), SetParam("heat", 2))
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(Runner.run(ctx))
    assert str(failed.value.__cause__) == "the kettle spilt"
    assert told(net) == [("Launched", "Fill"), ("Failed", "Fill"), ("Launched", "Boil"), ("Landed", "Boil")]
    assert ctx.inbox is not None and ctx.inbox.empty() and net.params["heat"] == 2
    assert tokens(net, "Empty") == ["kettle"] and tokens(net, "Hot") == ["pan"]


@pytest.mark.parametrize("mode", MODES)
def test_a_try_due_at_once_is_made_before_the_next_command(mode):
    tried: list[str] = []

    def second_time(kettle: str) -> str:
        tried.append(kettle)
        if len(tried) == 1:
            raise ValueError("the tap ran dry")
        return kettle

    net = kitchen(second_time, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0)))
    asyncio.run(Runner.run(queued(net, mode, Fire("Fill"), Fire("Boil"))))
    assert told(net) == [
        ("Launched", "Fill"), ("TryFailed", "Fill"), ("TryLaunched", "Fill"), ("Landed", "Fill"),
        ("Launched", "Boil"), ("Landed", "Boil"),
    ]


@pytest.mark.parametrize("mode", MODES)
def test_one_that_waits_for_its_next_try_gives_nothing_yet(mode):
    def dry(kettle: str) -> str:
        raise ValueError("the tap ran dry")

    net = kitchen(dry, tries=2, wait_between_tries=Timings.after(datetime.timedelta(minutes=5)))
    asyncio.run(Runner.run(queued(net, mode, Fire("Fill"), Fire("Boil"))))
    assert told(net) == [("Launched", "Fill"), ("TryFailed", "Fill"), ("CommandRefused", None)]


@pytest.mark.parametrize("mode", MODES)
def test_no_try_due_at_once_is_made_once_the_run_s_instant_has_passed(mode):
    source = ManualTime(NINE)
    tried: list[str] = []

    def slow(kettle: str) -> str:
        tried.append(kettle)
        source.move_on(datetime.timedelta(minutes=10))
        raise ValueError("the tap ran dry")

    net = kitchen(slow, tries=2, real_time_limit=3600, wait_between_tries=Timings.after(datetime.timedelta(0)), clock=Clock.real(source))
    ctx = queued(net, mode, Fire("Fill"))
    asyncio.run(Runner.run(ctx, until=NINE + datetime.timedelta(minutes=5)))
    assert tried == ["kettle"], "its next try was due after the instant"


@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_instant_passes_while_a_commanded_firing_holds_it_launches_nothing_more(mode):
    source = ManualTime(NINE)

    def slow(kettle: str) -> str:
        source.move_on(datetime.timedelta(minutes=10))
        return kettle

    net = kitchen(slow, clock=Clock.real(source), real_time_limit=3600)
    asyncio.run(Runner.run(queued(net, mode, Fire("Fill")), until=NINE + datetime.timedelta(minutes=5)))
    assert tokens(net, "Full") == ["kettle"], "no last round boils it"


def test_draining_the_inbox_by_a_call_lands_nothing():
    net = kitchen()
    ctx = queued(net, ExecutionMode.SEQUENTIAL, Fire("Fill"), Fire("Boil"))
    assert Runner.drain_inbox(ctx) == 1
    [_launched, refused] = net.drain_events()
    assert isinstance(refused, CommandRefused) and isinstance(refused.refusal, NotEnabledError)
    asyncio.run(NetOperations.catch_up(net))
    assert tokens(net, "Full") == ["kettle"], "the next call that lands lands it"
