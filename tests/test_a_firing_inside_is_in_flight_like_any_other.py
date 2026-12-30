"""A firing in a net inside is a firing in flight like any other (``rules/firing.md`` 2, 4
and 27, ``rules/nets-inside-nets.md`` 22): a fire that leaves the choice to the net answers
as it launches there, a wait asked of a net serves a firing of any net of its tree, and a
run that fires one firing at a time waits for the firing it launched inside.

The net is the scrapyard (``tests/scrapyard.py``), and the turn is the car's. The
function of a car's ``Remove radio`` runs on a thread, says that it has begun, and waits at
a gate that the test opens. Each test is named as the Rust library's test of the same case
is."""

import asyncio
import datetime
import threading
from collections.abc import Coroutine
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Landed, Launched, ManualTime, NestedNets, Net, NetOperations, Place, RunContext,
    PassOn, Port, Runner, SubnetPlace, Timings, Transition, TryFailed, TryLaunched,
)
from petritype.core.firings import Firing
from tests.scrapyard import Car, Scrapyard, lunch, tow
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio

NINE = datetime.datetime(2026, 12, 30, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)


class Stuck(Exception):
    """The bolt of the radio is stuck."""


class Radio:
    """The function of a car's ``Remove radio``: its first ``fails`` calls fail at once, and
    each other says that it has begun and waits at the gate."""

    def __init__(self, fails: int = 0) -> None:
        self.fails = fails
        self.begun = threading.Event()
        self.gate = threading.Event()

    def __call__(self, radio: int) -> int:
        if self.fails:
            self.fails -= 1
            raise Stuck("the bolt is stuck")
        self.begun.set()
        assert self.gate.wait(5), "the gate was never opened"
        return radio

    async def at_the_gate(self) -> None:
        assert await asyncio.to_thread(self.begun.wait, 5), "the function never began"


def car(radio: Radio, **remove: Any) -> Net:
    """A car's net. ``remove`` is what ``Remove radio`` declares besides."""
    return NetOperations.build([
        Place("Radio", int, [1]), Place("Oil", int, [1]), Place("Parts", int),
        Transition("Remove radio", radio, inputs=[Arcs.take("radio", "Radio")], outputs=[Arcs.output("part", "Parts")],
                   **remove),
        Transition("Drain oil", lambda oil: oil, inline=True,
                   inputs=[Arcs.take("oil", "Oil")], outputs=[Arcs.output("part", "Parts")]),
    ], params={"name": "car 1"}, exposed=True)


def yard(inside: Net, *more: Any, operators: int = 1, clock: Optional[Clock] = None) -> Net:
    """The scrapyard with the net ``inside`` in its place of cars, on a clock that stands
    still unless given. The turn is the car's."""
    return after_its_turn(Scrapyard.build(
        [Car(inside, asyncio.Event())], *more, operators=operators,
        clock=clock or Clock.simulated(NINE),
    ))


def tries_twice() -> dict[str, Any]:
    """What a ``Remove radio`` declares whose next try is due a minute after a failed one."""
    return {"tries": 2, "wait_between_tries": Timings.after(MINUTE)}


def telling(net: Net) -> list[str]:
    """A list to which each moment of a firing of ``net``'s tree is added as it is told."""
    moments = {
        Launched: "launched", TryLaunched: "tried again", Landed: "landed", TryFailed: "failed a try", Failed: "failed",
    }
    told: list[str] = []

    def seen(event: Any, _path: Any, _net: Net) -> None:
        if type(event) in moments:
            told.append(f"{event.transition} {moments[type(event)]}")

    NetOperations.observe(net, seen)
    return told


async def fired(net: Net, transition: Optional[str] = None, **options: Any) -> Firing:
    firing = await NetOperations.fire(net, transition, **options)
    assert firing is not None
    return firing


async def answers_once_returned(asked: Coroutine[Any, Any, Any], radio: Radio) -> Any:
    """What the call ``asked`` answers, which it does only once the function at the gate has
    returned."""
    answer = asyncio.ensure_future(asked)
    await radio.at_the_gate()
    for _ in range(5):  # turns of the loop in which it could answer
        await asyncio.sleep(0)
    assert not answer.done(), "it answered while the function was at the gate"
    radio.gate.set()
    return await asyncio.wait_for(answer, 5)


def landed(firing: Firing) -> bool:
    return firing.outcome is not None and firing.outcome.landed


# --- a fire ----------------------------------------------------------------------------------


async def test_a_fire_that_leaves_the_choice_to_the_net_answers_at_launch_for_a_firing_inside():
    radio = Radio()
    inside = car(radio)
    net = yard(inside)
    firing = await asyncio.wait_for(fired(net), 4)
    await radio.at_the_gate()
    assert not firing.ended and not firing.reserved and not firing.between_tries
    assert firing.transition == "Remove radio"
    assert NestedNets.resolve(net, firing.path) is inside
    radio.gate.set()
    await NetOperations.until_returned(net)
    assert not firing.ended, "nothing has landed it"
    await NetOperations.catch_up(net)
    assert landed(firing)


@pytest.mark.parametrize("case", ["returns", "fails", "fails with a try due later"])
async def test_an_inline_firing_inside_has_ended_its_first_try_when_the_fire_answers(case: str):
    radio = Radio(fails=0 if case == "returns" else 1)
    radio.gate.set()
    net = yard(car(radio, inline=True, **(tries_twice() if case == "fails with a try due later" else {})))
    firing = await fired(net)
    assert firing.transition == "Remove radio"
    if case == "returns":
        assert landed(firing)
    elif case == "fails":
        assert firing.outcome is not None and firing.outcome.error is not None
        assert isinstance(firing.outcome.error.__cause__, Stuck)
    else:
        assert firing.between_tries


@pytest.mark.parametrize("wait", [False, True])
async def test_a_firing_inside_that_waits_for_its_launch_is_handed_back_reserved(wait: bool):
    radio = Radio()
    inside = car(radio, waits_for_launch=True)
    net = yard(inside)
    firing = await fired(net, wait=wait)
    assert firing.reserved and firing.transition == "Remove radio"
    assert await NetOperations.wait(net, [firing]) == [None], "nor does a wait wait for it"

    # The reservation is launched on its own net.
    launch = NetOperations.launch(inside, firing=firing.id, wait=wait)
    if wait:
        assert await answers_once_returned(launch, radio) is firing
        assert landed(firing)
    else:
        assert await launch is firing
        await radio.at_the_gate()
        assert not firing.ended and not firing.reserved
        radio.gate.set()
        await NetOperations.wait(net, [firing])
        assert landed(firing)


async def test_the_net_around_fires_while_a_function_of_a_net_inside_runs():
    """``Crush`` waits for the car and holds it still, until no operator is left."""
    radio = Radio()
    net = yard(car(radio), *lunch([]), operators=2)
    names = []
    for _ in range(5):
        firing = await asyncio.wait_for(NetOperations.fire(net), 4)
        names.append(None if firing is None else firing.transition)
        await radio.at_the_gate()
    assert names == ["Remove radio", "Lunch", "Lunch", "Drain oil", None]
    told = telling(net)
    radio.gate.set()
    await NetOperations.until_returned(net)
    await NetOperations.catch_up(net)
    assert told == ["Remove radio landed"]
    assert await NetOperations.fire(net) is None, "no operator is left"
    assert len(net.place("Cars").tokens) == 1, "the car is never crushed"


async def test_a_fire_that_waits_for_the_end_waits_for_a_firing_inside():
    radio = Radio()
    net = yard(car(radio), *lunch([]), operators=2)
    firing = await answers_once_returned(fired(net, wait=True), radio)
    assert firing.transition == "Remove radio" and landed(firing)

    net = yard(car(Radio(fails=1), **tries_twice()), *lunch([]), operators=2)
    firing = await asyncio.wait_for(fired(net, wait=True), 5)
    assert firing.transition == "Remove radio" and firing.between_tries


@pytest.mark.parametrize("moves", [True, False], ids=["a clock that moves", "a clock that stands still"])
@pytest.mark.parametrize("call", ["a step", "a launch"])
async def test_a_step_or_a_launch_that_waits_for_the_end_behaves_as_a_wait_does(call: str, moves: bool):
    radio, hand = Radio(fails=1), ManualTime(NINE)
    radio.gate.set()
    inside = car(radio, waits_for_launch=call == "a launch", **tries_twice())
    net = yard(inside, clock=Clock.real(hand) if moves else None)

    def moves_on(event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, TryFailed):
            hand.move_on(MINUTE)

    NetOperations.observe(net, moves_on)
    if call == "a step":
        firing = next(
            each for each in await asyncio.wait_for(NetOperations.step(inside, wait=True), 5)
            if each.transition == "Remove radio"
        )
    else:
        reserved = await fired(inside, "Remove radio")
        firing = await asyncio.wait_for(NetOperations.launch(inside, firing=reserved.id, wait=True), 5)
    assert landed(firing) is moves
    assert firing.between_tries is not moves


# --- a wait ----------------------------------------------------------------------------------


@pytest.mark.parametrize("where", [
    "one level down", "two levels down", "the net around", "moved in flight", "moved between tries",
])
async def test_a_wait_asked_of_a_net_serves_a_firing_of_any_net_in_its_tree(where: str):
    between = where == "moved between tries"
    radio = Radio(fails=1 if between else 0)
    inside = car(radio, **(tries_twice() if between else {}))
    if where == "two levels down":
        transporter = NetOperations.build([Place("Deck", Net, [inside], nested=True)], params={"name": "t"}, exposed=True)
        net = yard(transporter)
        asked, firing = net, await fired(inside, "Remove radio")
    elif where == "the net around":
        weighs = Transition("Weigh", radio, inputs=[Arcs.take("radio", "Loads")], outputs=[Arcs.output("done", "Done")])
        net = yard(car(Radio()), Place("Loads", int, [1]), Place("Done", int), weighs)
        asked, firing = net.place("Cars").tokens[0], await fired(net, "Weigh")
    else:
        net = yard(inside, *tow([], "car 1"))
        asked, firing = net, await asyncio.wait_for(fired(inside, "Remove radio") if between else fired(net), 4)
    if between:
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
        assert firing.between_tries
    if where.startswith("moved"):
        assert landed(await fired(net, "Tow"))
        assert net.place("Road").tokens == [inside]
    if between:
        NetOperations.advance(net, by=MINUTE)
    outcome, = await answers_once_returned(NetOperations.wait(asked, [firing]), radio)
    assert outcome is firing.outcome and landed(firing)


@pytest.mark.parametrize("leaves", ["crushed", "taken out"])
@pytest.mark.parametrize("ends", ["lands", "fails"])
async def test_a_wait_for_a_firing_that_has_ended_answers_at_once_with_what_it_came_to(ends: str, leaves: str):
    radio = Radio(fails=1 if ends == "fails" else 0)
    radio.gate.set()
    inside = car(radio)
    net = yard(inside)
    firing = await fired(inside, "Remove radio")
    await NetOperations.until_returned(net)
    await NetOperations.catch_up(net)

    async def assert_told() -> None:
        outcome, = await NetOperations.wait(net, [firing])
        assert outcome is not None and outcome is firing.outcome
        assert outcome.landed is (ends == "lands")
        if outcome.error is not None:
            assert isinstance(outcome.error.__cause__, Stuck)

    await assert_told()
    if leaves == "crushed":
        assert landed(await fired(net, "Crush"))
    else:
        NestedNets.take(net, "Cars", 1)
    assert net.place("Cars").tokens == []
    await assert_told()


async def test_a_wait_for_a_firing_that_the_call_cannot_reach_is_refused():
    radio = Radio()
    first, inside = yard(car(Radio())), car(radio)
    second = yard(inside)
    firing = await fired(inside, "Remove radio")
    with pytest.raises(ValueError) as refused:
        await asyncio.wait_for(NetOperations.wait(first, [firing]), 5)
    assert str(refused.value) == (
        f"a wait on net '#{first.net_id}' cannot reach firing 1 of transition 'Remove radio': its net is in another "
        f"tree; wait for it on a net of that tree"
    )
    assert not firing.ended, "it waited for nothing"
    radio.gate.set()
    await NetOperations.wait(second, [firing])
    assert landed(firing), "a net of its own tree waits for it"


@pytest.mark.parametrize("state", ["reserved", "between tries"])
async def test_a_wait_for_a_firing_that_does_not_run_and_that_the_call_cannot_reach_is_refused_too(state: str):
    reserves = state == "reserved"
    first, inside = yard(car(Radio())), car(Radio(fails=1), waits_for_launch=reserves, **tries_twice())
    yard(inside)
    firing = await fired(inside, "Remove radio", wait=not reserves)
    assert firing.reserved is reserves and firing.between_tries is not reserves
    with pytest.raises(ValueError, match="its net is in another tree"):
        await NetOperations.wait(first, [firing])


@pytest.mark.parametrize("moves", [True, False], ids=["a clock that moves", "a clock that stands still"])
async def test_a_wait_for_a_firing_whose_due_try_is_held_back_by_a_move_of_its_net(moves: bool):
    """While ``Assign`` has the car, the try that is due there does not launch. On a clock that
    moves a wait goes on until the car is let go, and through the try."""
    radio, assigning, hand = Radio(fails=1), Radio(), ManualTime(NINE)

    def assign(towed: Net) -> PassOn:
        assigning(1)
        return PassOn(towed)

    inside = car(radio, **tries_twice())
    moved = Transition("Assign", assign, inputs=[Arcs.take("towed", "Cars")],
                       outputs=[Arcs.output("road", "Road", passes_on="towed")])
    net = yard(inside, Place("Road", Net, nested=True), moved, clock=Clock.real(hand) if moves else None)
    firing = await fired(inside, "Remove radio")
    await NetOperations.until_returned(net)
    await NetOperations.catch_up(net)
    assert firing.between_tries
    await fired(net, "Assign")
    if moves:
        hand.move_on(MINUTE)
    else:
        NetOperations.advance(net, by=MINUTE)
    if moves:
        asked = asyncio.ensure_future(answers_once_returned(NetOperations.wait(net, [firing]), assigning))
        await radio.at_the_gate()
        assert net.place("Road").tokens == [inside], "the car was let go first"
        radio.gate.set()
        assert await asked == [firing.outcome] and landed(firing)
    else:
        assert await asyncio.wait_for(NetOperations.wait(net, [firing]), 5) == [None]
        assert firing.between_tries
        assigning.gate.set()


# --- a run -----------------------------------------------------------------------------------


async def test_a_run_that_fires_one_firing_at_a_time_waits_for_the_firing_it_launched_inside():
    radio = Radio()
    net = yard(car(radio), *lunch([]), operators=2)
    told = telling(net)
    running = asyncio.ensure_future(Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL)))
    await radio.at_the_gate()
    for _ in range(5):  # turns of the loop in which it could fire
        await asyncio.sleep(0)
    assert told == ["Remove radio launched"]
    radio.gate.set()
    await asyncio.wait_for(running, 5)
    order = ["Remove radio", "Crush", "Lunch", "Lunch"]
    assert told == [f"{name} {moment}" for name in order for moment in ("launched", "landed")]


async def test_a_run_that_fires_one_firing_at_a_time_goes_on_while_a_firing_inside_is_between_tries():
    radio = Radio(fails=1)
    # ``Lunch`` is due as the next try is.
    late_lunch = Transition("Lunch", lambda operator: None, inline=True, timing=Timings.after(MINUTE),
                            inputs=[Arcs.take("operator", "Operators")])
    net = yard(car(radio, **tries_twice()), late_lunch)
    told = telling(net)
    running = asyncio.ensure_future(
        Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL), until=NINE + MINUTE),
    )
    await radio.at_the_gate()
    for _ in range(5):  # turns of the loop in which it could fire
        await asyncio.sleep(0)
    assert told == [
        "Remove radio launched", "Remove radio failed a try",
        "Drain oil launched", "Drain oil landed",  # no try is due: the run goes on
        "Remove radio tried again",  # the try launches first, and the run waits for it
    ]
    radio.gate.set()
    await asyncio.wait_for(running, 5)
    assert told[5:] == ["Remove radio landed", "Crush launched", "Crush landed"]


async def test_a_run_that_fires_one_firing_at_a_time_goes_on_once_the_net_it_launched_in_has_left_it():
    """The run is on the yard, a subnet, and the net around tows the car out of it."""
    radio = Radio()
    inside = car(radio)
    held = NetOperations.build([
        Place("Cars", Net, [inside], nested=True, port=True), Place("Operators", str, ["operator 1"]), *lunch([]),
    ], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Yard", held), Place("Road", Net, nested=True, autonomous=False),
        Transition("Tow", lambda towed: PassOn(towed), inline=True, inputs=[Arcs.take("towed", Port("Yard", "Cars"))],
                   outputs=[Arcs.output("road", "Road", passes_on="towed")]),
    ], exposed=True)
    told = telling(after_its_turn(held))
    running = asyncio.ensure_future(Runner.run(RunContext(held, mode=ExecutionMode.SEQUENTIAL)))
    await radio.at_the_gate()
    assert told == ["Remove radio launched"]
    assert landed(await fired(net, "Tow"))
    await asyncio.wait_for(running, 5)
    assert told == ["Remove radio launched", "Lunch launched", "Lunch landed"]
    radio.gate.set()
    await NetOperations.until_returned(net)


async def test_a_failure_of_a_firing_inside_is_told_by_the_call_that_lands_it():
    radio = Radio(fails=1)
    radio.gate.set()
    net = yard(car(radio))
    told = telling(net)
    firing = await fired(net)
    await asyncio.wait_for(NetOperations.until_returned(net), 5)
    assert not firing.ended, "nothing has landed it"
    assert told == ["Remove radio launched"]
    assert await NetOperations.fire(net) is not None, "a failure is no error of the call"
    assert told[1] == "Remove radio failed", "before the call fires anything"
    assert firing.outcome is not None and firing.outcome.error is not None
    assert isinstance(firing.outcome.error.__cause__, Stuck)
