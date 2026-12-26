"""A transition with no transition function, ``Transition(name, None, ...)``, moves the amounts
its arcs declare: its firing takes no thread and lands within the call that launches it, as an
inline firing does, and cannot fail (rules/quantitative-places.md)."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    AddAmount, Arcs, Clock, CommandRefused, ExecutionMode, Failed, Fire, Guards, Landed, Launch, Launched, Level, Net,
    NestedNets, NetOperations, NotDueError, Place, QuantitativePlace, RemoveAmount, Reserved, RunContext, Runner, Timings,
    Transition, TransitionStatuses,
)
from petritype.core.events import FiringAmount

pytestmark = pytest.mark.asyncio

START = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def pump(name: str = "Pump", take: Any = 2, put: Any = 2, **declared: Any) -> Transition:
    return Transition(
        name, None, inputs=[Arcs.take("out_of", "Well", amount=take)], outputs=[Arcs.output("into", "Butt", amount=put)],
        **declared,
    )


def garden(*transitions: Transition, well: Any = 10, butt: Any = 0, capacity: Any = 7, **declared: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Well", "whole", well), QuantitativePlace("Butt", "whole", butt, capacity=capacity),
        *(transitions or (pump(),)),
    ], record_events=True, **declared)


def present(net: Net, *places: str) -> tuple:
    return tuple(NestedNets.level(net, place).amount for place in places or ("Well", "Butt"))


# --- one firing ---


async def test_a_firing_by_name_has_landed_as_the_call_returns_and_took_no_thread():
    net, threads = garden(), threading.active_count()
    firing = await NetOperations.fire(net, "Pump")
    assert firing is not None and firing.outcome is not None and firing.outcome.landed and firing.outcome.produced == ()
    assert threading.active_count() == threads
    assert present(net) == (8, 2) and NetOperations.firings_in_flight(net) == ()


async def test_an_observer_is_told_what_a_firing_with_a_function_tells():
    launched, landed = [], []
    for function in (None, lambda: None):
        net = garden(pump() if function is None else Transition(
            "Pump", function, inline=True, inputs=[Arcs.take("out_of", "Well", amount=2)],
            outputs=[Arcs.output("into", "Butt", amount=2)],
        ))
        await NetOperations.fire(net, "Pump")
        first, second = net.drain_events()
        assert isinstance(first, Launched) and isinstance(second, Landed)
        launched.append((first.transition, first.firing, first.tokens, first.amounts))
        landed.append((second.transition, second.firing, second.produced, second.note, second.amounts))
    assert launched[0] == launched[1] and landed[0] == landed[1]
    assert launched[0][3] == (
        FiringAmount("out_of", "Well", "take", 2, Level(amount=8, out=2)),
        FiringAmount("into", "Butt", "put", 2, Level(amount=0, coming=2, capacity=7)),
    )
    assert landed[0][4] == (
        FiringAmount("out_of", "Well", "take", 2, Level(amount=8)),
        FiringAmount("into", "Butt", "put", 2, Level(amount=2, capacity=7)),
    )


async def test_it_takes_and_reads_tokens_and_reads_surveys_and_is_inhibited_by_amounts():
    net = NetOperations.build([
        Place("Orders", str, ["ale", "stout"]), Place("Licence", str, ["valid"]),
        QuantitativePlace("Keg", "real", 5.0), QuantitativePlace("Tray", "real", 0.0),
        Transition(
            "Serve", None, guard=Guards.function(lambda order: order != "stout", name="no stout"),
            inputs=[
                Arcs.take("order", "Orders"), Arcs.read("licence", "Licence"), Arcs.take("beer", "Keg", amount=0.5),
                Arcs.read("kept", "Keg", amount=1.0), Arcs.read("rest", "Keg", amount="all", at_least=2.0),
                Arcs.inhibit("full", "Tray", amount=1.0),
            ],
            outputs=[Arcs.output("glass", "Tray", amount=0.5)],
        ),
    ], record_events=True)
    firing = await NetOperations.fire(net, "Serve")
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert net.place("Orders").tokens == ["stout"] and net.place("Licence").tokens == ["valid"]
    assert present(net, "Keg", "Tray") == (4.5, 0.5)
    launched, landed = net.drain_events()
    assert isinstance(launched, Launched) and isinstance(landed, Landed) and launched.tokens is not None
    assert [(token.arc, token.does) for token in launched.tokens] == [("order", "take"), ("licence", "read")]
    assert [(each.arc, each.does, each.amount) for each in landed.amounts] == [
        ("beer", "take", 0.5), ("kept", "read", 1.0), ("glass", "put", 0.5),
    ]
    assert not TransitionStatuses.of(net, "Serve").enabling.enabled, "the stout is refused by the guard"


async def test_a_take_alone_and_a_put_alone_are_firings():
    net = garden(
        Transition("Leak", None, inputs=[Arcs.take("lost", "Well", amount=3)]),
        Transition("Rain", None, outputs=[Arcs.output("rain", "Butt", amount=4)]),
    )
    await NetOperations.fire(net, "Leak")
    await NetOperations.fire(net, "Rain")
    assert present(net) == (7, 4)
    assert await NetOperations.fire(net) is not None and present(net) == (4, 4), "a second Rain has no room"


async def test_it_takes_several_tokens_and_all_of_them():
    net = NetOperations.build([
        Place("Bottles", int, [1, 2, 3]), Place("Corks", int, [7, 8]), QuantitativePlace("Shelf", "whole"),
        Transition("Rack", None, inputs=[Arcs.take("two", "Bottles", list_of=2), Arcs.take("every", "Corks", list_of="all")],
                   outputs=[Arcs.output("racked", "Shelf", amount=2)]),
    ])
    await NetOperations.fire(net, "Rack")
    assert (net.place("Bottles").tokens, net.place("Corks").tokens, present(net, "Shelf")) == ([3], [], (2,))


async def test_a_token_that_cannot_be_copied_is_taken_all_the_same():
    """A copy is made for a transition function to be handed."""

    class Sealed:
        def __deepcopy__(self, memo: Any) -> Any:
            raise RuntimeError("a sealed letter is not copied")

    net = NetOperations.build([
        Place("Letters", Sealed, [Sealed()]), Place("Rules", Sealed, [Sealed()]), QuantitativePlace("Stamps", "whole", 3),
        Transition("Post", None, inputs=[
            Arcs.take("letter", "Letters"), Arcs.read("rule", "Rules"), Arcs.take("stamp", "Stamps", amount=1),
        ]),
    ])
    await NetOperations.fire(net, "Post")
    assert net.place("Letters").tokens == [] and present(net, "Stamps") == (2,)


# --- by a step and by a run ---


async def test_in_a_step_it_lands_after_the_step_s_last_launch_and_in_launch_order():
    net = garden(pump("First", 1, 1), Transition(
        "Second", lambda: None, inline=True, inputs=[Arcs.take("water", "Well", amount=1)],
    ), pump("Third", 2, 2, auto_concurrency=2))
    launched = await NetOperations.step(net)
    names = ("First", "Second", "Third", "Third")
    assert tuple(firing.transition for firing in launched) == names
    assert all(firing.outcome is not None and firing.outcome.landed for firing in launched)
    assert [(type(event).__name__, event.transition) for event in net.drain_events()] == [
        *(("Launched", name) for name in names), *(("Landed", name) for name in names),
    ]
    assert present(net) == (4, 5)


@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_run_moves_all_that_fits_and_ends(mode):
    net = garden(pump(auto_concurrency=2), well=100, capacity=61)
    summary = await Runner.run(RunContext(net=net, mode=mode))
    assert summary.quiesced and summary.counts.landed == 30 and present(net) == (40, 60)


async def test_one_a_command_fires_lands_before_the_next_command():
    net = garden(well=2, capacity=2, exposed=True)
    inbox: asyncio.Queue = asyncio.Queue()
    for command in (Fire("Pump"), RemoveAmount("Butt", 2), AddAmount("Well", 2), Fire("Pump")):
        inbox.put_nowait(command)
    summary = await Runner.run(RunContext(net=net, inbox=inbox, strict=True))
    assert summary.counts.landed == 2 and present(net) == (0, 2)


@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_one_in_a_net_inside_fires_as_the_outer_net_runs(mode):
    inner = garden(well=6, capacity=9)
    net = NetOperations.build([Place("Gardens", Net, [inner], nested=True), QuantitativePlace("Sky", "whole", 3), Transition(
        "Rain", None, inputs=[Arcs.take("cloud", "Sky", amount=1)],
    )])
    summary = await Runner.run(RunContext(net=net, mode=mode))
    assert summary.quiesced and present(inner) == (0, 6) and present(net, "Sky") == (0,)


async def test_it_launches_while_every_thread_is_in_use():
    held = threading.Event()

    def slow() -> None:
        held.wait(30)

    net = garden(pump(), Transition("Slow", slow, inputs=[Arcs.take("water", "Well", amount=1)]))
    try:
        waited = await NetOperations.fire(net, "Slow", threads=1)
        assert waited is not None and waited.outcome is None
        firing = await NetOperations.fire(net, "Pump", threads=1)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
    finally:
        held.set()
    await NetOperations.wait(net, [waited])
    assert present(net) == (7, 2)


async def test_a_timed_one_fires_once_it_is_due():
    clock = Clock.simulated(START, rate=0)
    net = garden(pump(timing=Timings.after(datetime.timedelta(minutes=5))), clock=clock)
    with pytest.raises(NotDueError):
        await NetOperations.fire(net, "Pump")
    NetOperations.advance(net, by=datetime.timedelta(minutes=5))
    await NetOperations.fire(net, "Pump")
    assert present(net) == (8, 2)


# --- it waits for its launch ---


async def test_it_may_wait_for_its_launch_and_a_launch_value_is_then_refused():
    net = garden(pump(waits_for_launch=True))
    firing = await NetOperations.fire(net, "Pump")
    assert firing is not None and firing.reserved and present(net) == (8, 0)
    refused = (
        "launching 'Pump' hands a value, and transition 'Pump' has no transition function to hand it to: launch it with no "
        "value"
    )
    for value in (3, False, ""):
        with pytest.raises(ValueError) as error:
            await NetOperations.launch(net, "Pump", value=value)
        assert str(error.value) == refused
    with pytest.raises(ValueError, match="launching firing 1 hands a value, and transition 'Pump' has no"):
        await NetOperations.launch(net, firing=firing.id, value=3)
    assert firing.reserved, "the reservation stands"
    await NetOperations.launch(net, "Pump")
    assert firing.outcome is not None and firing.outcome.landed and present(net) == (8, 2)
    assert [type(event) for event in net.drain_events()] == [Reserved, Launched, Landed]


@pytest.mark.parametrize("names", [{"transition": "Pump"}, {"firing": 1}])
async def test_a_launch_command_that_hands_it_a_value_is_refused_and_told(names):
    net = garden(pump(waits_for_launch=True))
    firing = await NetOperations.fire(net, "Pump")
    net.drain_events()
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(Launch(**names, value=3))
    Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=False))
    [told] = net.drain_events()
    assert isinstance(told, CommandRefused) and "has no transition function to hand it to" in str(told.refusal)
    assert firing is not None and firing.reserved


async def test_a_reserved_one_is_cancelled_and_gives_the_amounts_back():
    net = garden(pump(waits_for_launch=True), switched_off_when_failed=True)
    await NetOperations.fire(net, "Pump")
    await NetOperations.cancel(net, "Pump")
    failed = net.drain_events()[-1]
    assert isinstance(failed, Failed) and failed.kind == "cancelled" and present(net) == (10, 0)
    assert net.switched_off == frozenset()


# --- it cannot fail ---


async def test_the_net_s_tries_and_real_time_limit_say_nothing_of_it():
    """There is nothing to try again and nothing to time."""

    def slow(event: Any, path: Any, net: Net) -> None:
        threading.Event().wait(0.002)

    net = garden(
        pump(), Transition("Drop", lambda: None, inline=True, inputs=[Arcs.take("water", "Well", amount=1)]),
        tries=3, wait_between_tries=Timings.after(datetime.timedelta(seconds=1)), switched_off_when_failed=True,
        real_time_limit=0.001,
    )
    NetOperations.observe(net, slow)
    firing = await NetOperations.fire(net, "Pump")
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert NetOperations.firings_between_tries(net) == () and present(net) == (8, 2)
    inline = await NetOperations.fire(net, "Drop")
    assert inline is not None and inline.outcome is None and inline.between_tries, "where an inline firing runs out of time"


async def test_a_net_whose_only_transitions_have_no_function_declares_no_wait_between_tries():
    with pytest.raises(ValueError, match="none of its transitions' tries come to more than 1"):
        garden(tries=3, wait_between_tries=Timings.after(datetime.timedelta(seconds=1)))


# --- what it costs ---


@pytest.mark.counts_calls
async def test_a_firing_makes_no_more_calls_than_an_inline_one_of_the_same_arcs():
    async def calls(function: Optional[Any]) -> int:
        net = NetOperations.build([
            QuantitativePlace("Well", "real", 9.0),
            Transition("Turn", function, inline=function is not None, inputs=[Arcs.take("out", "Well", amount=1.0)],
                       outputs=[Arcs.output("back", "Well", amount=1.0)]),
        ])
        await NetOperations.fire(net, "Turn")
        with library_calls() as count:
            await NetOperations.fire(net, "Turn")
        return count.calls

    assert await calls(None) < await calls(lambda: None)
