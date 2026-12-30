"""A step, a round of a run and a fire with no transition named check for nets to hold
still twice, before the first launch and after the last (``rules/nets-inside-nets.md``
21). What a limit ends, without an error, checks both times; what ends in a failure checks
only the first time. A function that fails in the second check fails the call there. A
fire by name checks never.

The cases are those of the scrapyard (``tests/scrapyard.py``), named by their letter:

- A: ``Crush`` takes car 1 and then waits for car 2, which is busy.
- B: ``Crush`` waits for car 2, and ``Lunch`` takes its operator in the same step.
- C: ``Crush`` waits for car 2, and ``Weigh`` launches.
- D: ``Crush`` waits for car 2, and ``Tow`` moves it in the same step.
- E: a fire by name.
- F: a hold stands as the step begins.

No test waits by time: a function that must run on waits at a gate the test opens."""

import asyncio
import datetime
import math
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Clock, ExecutionMode, Filters, FiringCounts, Guards, Launched, ManualTime, NestedNets, Net, NetOperations, Place,
    Priorities, QuantitativePlace, Results, RunContext, Runner, Selectors, SubnetPlace, ThreadUnavailableError, Timings, TooManyFiringsError, Transition,
    TransitionStatuses,
)
from petritype.core.binding_functions import Candidates
from petritype.core.firings import Firing, Launching
from petritype.core.net_components import Firable, NetParams, ThreadLimits
from tests.scrapyard import Car, Scrapyard, lunch, tow, weigh

pytestmark = pytest.mark.asyncio

MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
HOW = pytest.mark.parametrize("how", ["step", "fire"])
ONE_AT_A_TIME, CONCURRENT = "a run, one firing at a time", "a concurrent run"
ACTS = pytest.mark.parametrize("act", ["step", "fire", ONE_AT_A_TIME, CONCURRENT])
NINE = datetime.datetime(2026, 12, 30, 9, tzinfo=datetime.timezone.utc)


def two_cars() -> tuple[Car, Car, list[str]]:
    """Car 1, its jobs done, and car 2, with both its jobs to do."""
    story: list[str] = []
    return Scrapyard.car("car 1", story, jobs=False), Scrapyard.car("car 2", story), story


def one_car() -> tuple[Car, list[str]]:
    """Car 2 alone, with both its jobs to do."""
    story: list[str] = []
    return Scrapyard.car("car 2", story), story


async def launches(yard: Net, how: str) -> None:
    """A step of ``yard``, or a fire of it with no transition named."""
    await getattr(NetOperations, how)(yard)


@dataclass
class Ran:
    """A run that ended: what held the car still while its function ran on, what had been
    done by then, what the run raised, and the launches it counted."""

    held: Optional[str]
    story: list[str]
    raised: Optional[BaseException]
    launched: int = 0


async def run(yard: Net, car: Car, mode: ExecutionMode, *, fails_after: Optional[int] = None, **limits: Any) -> Ran:
    """A run of ``yard``. Once it can do nothing but wait for the function in ``car``,
    what holds ``car`` still is noted, and the gate opened: a run lands what is in flight
    before it ends, whatever ends it."""
    seen: list[Any] = []

    async def looks() -> None:
        for _ in range(100):
            await asyncio.sleep(0)
        seen.append((Scrapyard.held(car), list(car.story)))
        car.gate.set()

    looking = asyncio.ensure_future(looks())
    raised: Optional[BaseException] = None
    ctx = RunContext(net=yard, mode=mode, error_after_n_firings=fails_after)
    try:
        await Runner.run(ctx, **limits)
    except (Exception, SystemExit) as error:
        raised = error
    await looking
    [(held, story)] = seen
    return Ran(held, story, raised, ctx.n_launched)


# --- A: Crush takes car 1, then waits for car 2 ---------------------------------------------------


@HOW
async def test_case_a_a_step_holds_the_car_that_crush_waits_for_after_its_launch(how: str):
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], operators=2)
    await Scrapyard.busy(car_2)
    await launches(yard, how)
    assert story == ["Crush, car 1"]
    await Scrapyard.assert_held(car_2)


@MODES
async def test_case_a_a_round_holds_the_car_that_crush_waits_for_before_the_car_has_its_turn(mode: ExecutionMode):
    """Car 2 starts no ``Drain oil`` in the round in which ``Crush`` took car 1, nor
    after, and ``Crush`` takes it once its function has landed."""
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], operators=2)
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode)
    assert (ran.held, ran.story, ran.raised) == ("Crush", ["Crush, car 1"], None)
    assert story == ["Crush, car 1", "Crush, car 2"]


async def test_case_a_a_reservation_counts_as_a_launch():
    """``Crush`` waits for its launch: a step reserves it with car 1, and it then waits
    for car 2."""
    car_1, car_2, _story = two_cars()
    yard = Scrapyard.build([car_1, car_2], operators=2, declared={"waits_for_launch": True})
    await Scrapyard.busy(car_2)
    [firing, *_more] = await NetOperations.step(yard)
    assert firing.reserved
    await Scrapyard.assert_held(car_2)


# --- A, a limit: both checks ----------------------------------------------------------------------


@MODES
async def test_case_a_a_round_that_the_limit_on_launches_ends_checks_after_its_launch(mode: ExecutionMode):
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], *weigh(story), operators=2)
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode, stop_after_n_firings=1)
    assert (ran.held, ran.story, ran.raised) == ("Crush", ["Crush, car 1"], None)
    assert story == ["Crush, car 1"], "the limit is spent"
    assert Scrapyard.held(car_2) == "Crush", "until the next check"


async def test_case_a_a_round_that_the_run_s_instant_ends_checks_after_its_launch():
    """The clock passes the run's instant as ``Crush`` runs, so ``Weigh`` launches no more."""
    car_1, car_2, story = two_cars()
    source = ManualTime(NINE)

    def crush(car: Net, operator: str) -> Results:
        story.append(f"Crush, {car.params['name']}")
        source.move_on(datetime.timedelta(seconds=2))
        return Results(scrap="", operator=operator)

    yard = Scrapyard.build(
        [car_1, car_2], *weigh(story), operators=2, crush=crush, clock=Clock.simulated(NINE, rate=1, source=source),
    )
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT, until=NINE + datetime.timedelta(seconds=1))
    assert (ran.held, ran.story, ran.raised) == ("Crush", ["Crush, car 1"], None)
    assert story == ["Crush, car 1"]


def cannot_start(self: threading.Thread) -> None:
    raise RuntimeError("can't start new thread")


async def test_case_a_a_step_that_a_refused_thread_ends_after_a_launch_checks_after_it(monkeypatch: pytest.MonkeyPatch):
    """``Weigh`` needs a thread, and the system refuses it: the step keeps what it
    launched, and raises nothing."""
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], *weigh(story, inline=False), operators=2)
    await Scrapyard.busy(car_2)
    with monkeypatch.context() as patched:
        patched.setattr(threading.Thread, "start", cannot_start)
        assert [firing.transition for firing in await NetOperations.step(yard)] == ["Crush"]
    await Scrapyard.assert_held(car_2)


# --- A and C, a failure: the first check only -----------------------------------------------------


class Broken(Exception):
    """What a function of the yard raises at the bad truck."""


def judged(truck: str) -> bool:
    if truck == "bad truck":
        raise Broken(truck)
    return True


def chosen(truck: Candidates[str]) -> dict[str, list[str]]:
    judged(truck[0])
    return {"truck": [truck[0]]}


def only_among_two(names: list[str]) -> str:
    if len(names) == 1:
        raise Broken(names[0])
    return names[0]


def raises_at(transition: str) -> Callable[[Any, Any, Any], None]:
    def seen(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Launched) and event.transition == transition:
            raise Broken(transition)
    return seen


# What ``Weigh`` declares for each function that fails at the bad truck, which a step asks after its first launch.
AT_THE_BAD_TRUCK: dict[str, Callable[[], dict[str, Any]]] = {
    "a guard": lambda: {"guard": Guards.function(judged)},
    "a filter": lambda: {"inputs": [Arcs.take("truck", "Trucks", filter=Filters.function(judged))]},
    "a binding function": lambda: {"binding_function": BindingFunctions.function(chosen)},
    "a priority function": lambda: {"priority": Priorities.function(lambda truck: 0 * judged(truck), name="none")},
}
KINDS = [*AT_THE_BAD_TRUCK, "a selector", "an observer", "what no firing catches"]


def with_a_failure(kind: str, cars: list[Car]) -> Net:
    """The yard, in which a step ends in a failure of ``kind`` after its first launch: of
    ``Crush`` where car 1 is there, which is free, else of another transition."""
    story, free = cars[0].story, len(cars) == 2
    operators = len(cars)
    if kind in AT_THE_BAD_TRUCK:
        trucks = ("good truck", "bad truck")
        return Scrapyard.build(cars, *weigh(story, trucks, auto_concurrency=2, **AT_THE_BAD_TRUCK[kind]()), operators=operators)
    if kind == "a selector":  # handed two transitions, then one
        rest = [] if free else [Place("Bench", int, [1]), Place("Rested", int), Transition(
            "Rest", lambda seat: seat, inline=True, inputs=[Arcs.take("seat", "Bench")],
            outputs=[Arcs.output("rested", "Rested")],
        )]
        return Scrapyard.build(
            cars, *weigh(story, ("good truck",)), *rest, operators=operators,
            transition_selector=Selectors.function(only_among_two),
        )
    if kind == "an observer":
        yard = Scrapyard.build(cars, *weigh(story), operators=operators)
        NetOperations.observe(yard, raises_at("Crush" if free else "Weigh"), stop_on_failure=True)
        return yard

    def leaves(**_taken: Any) -> Any:
        story.append("leaves")
        raise SystemExit("the yard is closed")

    if free:
        return Scrapyard.build(cars, *weigh(story), operators=operators, crush=lambda car, operator: leaves())
    closing = Transition("Close", lambda key: leaves(), inline=True, inputs=[Arcs.take("key", "Keys")],
                         outputs=[Arcs.output("shut", "Shut")])
    return Scrapyard.build(cars, Place("Keys", int, [1]), Place("Shut", int), closing, operators=operators)


@pytest.mark.parametrize("kind", KINDS)
async def test_case_a_a_step_that_ends_in_a_failure_holds_nothing(kind: str):
    """The first check found ``Crush`` offered."""
    car_1, car_2, story = two_cars()
    yard = with_a_failure(kind, [car_1, car_2])
    await Scrapyard.busy(car_2)
    with pytest.raises((Broken, SystemExit)):
        await NetOperations.step(yard)
    assert story[0] in ("Crush, car 1", "leaves"), "it launched before the failure"
    await Scrapyard.assert_not_held(car_2)


@pytest.mark.parametrize("kind", KINDS)
async def test_case_a_a_round_that_ends_in_a_failure_holds_nothing(kind: str):
    car_1, car_2, story = two_cars()
    yard = with_a_failure(kind, [car_1, car_2])
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT)
    assert isinstance(ran.raised, (Broken, SystemExit)) and ran.held is None
    assert story[0] in ("Crush, car 1", "leaves") and "Drain oil, car 2" not in story
    assert Scrapyard.held(car_2) is None


@pytest.mark.parametrize("kind", ["an observer", "what no firing catches"])
async def test_case_a_a_fire_that_ends_in_a_failure_holds_nothing(kind: str):
    car_1, car_2, story = two_cars()
    yard = with_a_failure(kind, [car_1, car_2])
    await Scrapyard.busy(car_2)
    with pytest.raises((Broken, SystemExit)):
        await NetOperations.fire(yard)
    assert story[0] in ("Crush, car 1", "leaves")
    await Scrapyard.assert_not_held(car_2)


async def test_case_a_a_round_that_the_run_s_failing_limit_ends_holds_nothing():
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], *weigh(story), operators=2)
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT, fails_after=1)
    assert isinstance(ran.raised, TooManyFiringsError)
    assert (ran.held, story) == (None, ["Crush, car 1"])


@pytest.mark.parametrize("kind", KINDS)
async def test_case_c_a_step_that_ends_in_a_failure_holds_the_car_by_its_first_check(kind: str):
    car_2, story = one_car()
    yard = with_a_failure(kind, [car_2])
    await Scrapyard.busy(car_2)
    with pytest.raises((Broken, SystemExit)):
        await NetOperations.step(yard)
    assert story, "it launched before the failure"
    await Scrapyard.assert_held(car_2)


@pytest.mark.parametrize("kind", KINDS)
async def test_case_c_a_round_that_ends_in_a_failure_holds_the_car_by_its_first_check(kind: str):
    car_2, story = one_car()
    yard = with_a_failure(kind, [car_2])
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT)
    assert isinstance(ran.raised, (Broken, SystemExit)) and ran.held == "Crush"
    assert "Drain oil, car 2" not in story


async def test_case_c_a_round_that_the_run_s_failing_limit_ends_holds_the_car_by_its_first_check():
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story))
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT, fails_after=1)
    assert isinstance(ran.raised, TooManyFiringsError)
    assert (ran.held, story) == ("Crush", ["Weigh, truck 1"])


async def test_case_c_a_step_refused_its_first_thread_holds_the_car_by_its_first_check(monkeypatch: pytest.MonkeyPatch):
    """No function is on a thread, and nothing was launched, so the refusal is an error."""
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story, inline=False))
    await Scrapyard.busy(car_2)
    with monkeypatch.context() as patched:
        patched.setattr(threading.Thread, "start", cannot_start)
        with pytest.raises(ThreadUnavailableError):
            await NetOperations.step(yard)
    assert story == []
    await Scrapyard.assert_held(car_2)


@HOW
@pytest.mark.parametrize("stands", [False, True], ids=["none stood", "a hold stood"])
async def test_a_step_whose_first_offer_fails_changes_no_hold(stands: bool, how: str):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story, (), guard=Guards.function(judged)))
    await Scrapyard.busy(car_2)
    if stands:
        assert await NetOperations.step(yard) == []
    NestedNets.put(yard, "Trucks", ["bad truck"])
    with pytest.raises(Broken):
        await launches(yard, how)
    assert Scrapyard.held(car_2) == ("Crush" if stands else None)


# --- B: Lunch takes the operator ------------------------------------------------------------------


@HOW
async def test_case_b_the_car_is_let_go_as_lunch_takes_the_operator_that_crush_needs(how: str):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *lunch(story))
    await Scrapyard.busy(car_2)
    await launches(yard, how)
    assert story == ["Lunch"]
    await Scrapyard.assert_not_held(car_2)


async def test_case_b_the_car_starts_its_next_job_in_the_round_in_which_lunch_takes_the_operator():
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *lunch(story))
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, ExecutionMode.CONCURRENT, stop_after_n_firings=2)
    assert (ran.held, ran.story, ran.raised) == (None, ["Lunch", "Drain oil, car 2"], None)


# --- C: Weigh launches while Crush waits ----------------------------------------------------------


@MODES
async def test_case_c_a_round_that_a_limit_ends_holds_the_car_that_crush_waits_for(mode: ExecutionMode):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story))
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode, stop_after_n_firings=1)
    assert (ran.held, ran.story, ran.raised) == ("Crush", ["Weigh, truck 1"], None)
    again = await run(yard, car_2, mode, stop_after_n_firings=1)
    assert again.raised is None
    assert story == ["Weigh, truck 1", "Crush, car 2"], "its function has landed, and Drain oil never started"


async def test_case_c_repeated_steps_each_ended_by_a_limit_of_one_launch_hold_the_car_until_crush_takes_it():
    """The step of a round is asked for here with its limit, since a run that ends at its
    limit lands first what is in flight, the function in car 2 too."""
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story))
    firing = await Scrapyard.busy(car_2)

    def limited_step() -> None:
        launched: list[Any] = []
        Launching.maximal_step(
            yard, Launching.thread_limit(yard, None), after_launch=launched.append, goes_on=lambda: not launched,
        )
        assert len(launched) == 1

    for truck in ("truck 1", "truck 2"):
        limited_step()
        assert story.pop() == f"Weigh, {truck}"
        await Scrapyard.assert_held(car_2)
        await NetOperations.catch_up(yard)
    await Scrapyard.radio_removed(car_2, firing)
    await Scrapyard.assert_held(car_2)  # until the next check
    limited_step()
    assert story == ["Crush, car 2"]


async def test_case_c_repeated_fires_hold_the_car_until_crush_takes_it():
    """Each fire is one launch; car 2, held, is passed over at its turns."""
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story))
    firing = await Scrapyard.busy(car_2)
    for truck in ("truck 1", "truck 2"):
        await NetOperations.fire(yard)
        assert story.pop() == f"Weigh, {truck}"
        await Scrapyard.assert_held(car_2)
    await Scrapyard.radio_removed(car_2, firing)
    await NetOperations.fire(yard)
    assert story == ["Crush, car 2"]


# --- D: Tow moves the car -------------------------------------------------------------------------


@HOW
async def test_case_d_a_car_that_tow_moves_is_not_held(how: str):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *tow(story, "car 2"))
    await Scrapyard.busy(car_2)
    await launches(yard, how)
    assert story == ["Tow, car 2"] and yard.place("Road").tokens == [car_2.net]
    await Scrapyard.assert_not_held(car_2)


@MODES
async def test_case_d_a_car_that_tow_moves_in_a_round_is_not_held(mode: ExecutionMode):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *tow(story, "car 2"))
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode, stop_after_n_firings=1)
    assert (ran.held, ran.story, ran.raised) == (None, ["Tow, car 2"], None)


# --- E: a fire by name ----------------------------------------------------------------------------


async def test_case_e_a_fire_by_name_applies_no_hold():
    car_1, car_2, story = two_cars()
    yard = Scrapyard.build([car_1, car_2], operators=2)
    await Scrapyard.busy(car_2)
    await NetOperations.fire(yard, "Crush")
    assert story == ["Crush, car 1"] and TransitionStatuses.of_net(yard)["Crush"].enabling.waiting_for_free_token
    await Scrapyard.assert_not_held(car_2)


async def test_case_e_a_fire_by_name_releases_no_hold():
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *lunch(story))
    await Scrapyard.busy(car_2)
    NetOperations.switch_off(yard, "Lunch")
    assert await NetOperations.step(yard) == []
    NetOperations.switch_on(yard, "Lunch")
    await NetOperations.fire(yard, "Lunch")
    assert story == ["Lunch"]
    await Scrapyard.assert_held(car_2)


# --- F: a hold stands as the step begins ----------------------------------------------------------


@HOW
async def test_case_f_a_hold_stays_while_crush_waits_and_is_released_once_it_waits_no_more(how: str):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2], *weigh(story, ("truck 1",)))
    await Scrapyard.busy(car_2)
    NetOperations.switch_off(yard, "Weigh")
    assert await NetOperations.step(yard) == []
    await Scrapyard.assert_held(car_2)
    NetOperations.switch_on(yard, "Weigh")
    await launches(yard, how)
    assert story == ["Weigh, truck 1"]
    await Scrapyard.assert_held(car_2)
    NetOperations.switch_off(yard, "Crush")
    await NetOperations.step(yard)  # launches nothing: its first check releases the hold
    await Scrapyard.assert_not_held(car_2)


@MODES
async def test_case_f_a_run_releases_a_hold_once_crush_waits_no_more(mode: ExecutionMode):
    car_2, story = one_car()
    yard = Scrapyard.build([car_2])
    await Scrapyard.busy(car_2)
    assert await NetOperations.step(yard) == []
    await Scrapyard.assert_held(car_2)
    NetOperations.switch_off(yard, "Crush")
    ran = await run(yard, car_2, mode)
    assert (ran.held, ran.story, ran.raised) == (None, ["Drain oil, car 2"], None)


@HOW
async def test_case_f_a_hold_stays_after_a_launch_while_crush_waits_for_a_thread(how: str):
    """Car 2 is free, and ``Crush``, which held it, needs the one thread, which ``Press``
    has: ``Weigh`` launches, and the hold stands until ``Crush`` can launch."""
    car_2, story = one_car()
    pressed = threading.Event()
    yard = Scrapyard.build(
        [car_2], *weigh(story), Place("Bales", int, [1]), Place("Pressed", int),
        Transition("Press", lambda bale: bale if pressed.wait(5) else 0, inputs=[Arcs.take("bale", "Bales")],
                   outputs=[Arcs.output("pressed", "Pressed")]),
        declared={"inline": False},
    )
    removing = await Scrapyard.busy(car_2)
    pressing = await NetOperations.fire(yard, "Press")
    NetOperations.switch_off(yard, "Weigh")
    assert await NetOperations.step(yard, threads=1) == []
    await Scrapyard.radio_removed(car_2, removing)
    NetOperations.switch_on(yard, "Weigh")
    await getattr(NetOperations, how)(yard, threads=1)
    assert story == ["Weigh, truck 1"]
    await Scrapyard.assert_held(car_2)
    pressed.set()
    await NetOperations.wait(yard, [pressing])
    crushing = await NetOperations.fire(yard, "Crush", wait=True)
    assert crushing.outcome.landed


async def with_an_idle_car_come(
    car_2: Car, car_3: Car, *, crush: Optional[Callable] = None, params: Optional[dict[str, Any]] = None, **declared: Any,
) -> tuple[Net, Callable[[], Any]]:
    """The yard in which ``Crush`` holds the busy car 2 and needs the one thread, which
    ``Press`` has, as the idle car 3 comes; and what lets ``Press`` end."""
    pressed = threading.Event()
    yard = Scrapyard.build(
        [car_2], *weigh(car_2.story), Place("Bales", int, [1]), Place("Pressed", int),
        Transition("Press", lambda bale: bale if pressed.wait(5) else 0, inputs=[Arcs.take("bale", "Bales")],
                   outputs=[Arcs.output("pressed", "Pressed")]),
        declared={"inline": False, **declared}, crush=crush, params=params or {},
    )
    await Scrapyard.busy(car_2)
    pressing = await NetOperations.fire(yard, "Press")
    NetOperations.switch_off(yard, "Weigh")
    assert await NetOperations.step(yard, threads=1) == []
    await Scrapyard.assert_held(car_2)
    NestedNets.put(yard, "Cars", [car_3.net])

    async def press_ends() -> None:
        pressed.set()
        await NetOperations.wait(yard, [pressing])

    return yard, press_ends


@HOW
async def test_case_f_crush_holds_the_busy_car_on_while_it_waits_for_a_thread_though_an_idle_car_comes(how: str):
    """Car 2 is still the car of its oldest binding, tokens in use counted: ``Crush`` holds
    it, and not car 3, which a launch would take, before a launch and after one, until it
    has a thread."""
    story: list[str] = []
    car_2, car_3 = Scrapyard.car("car 2", story), Scrapyard.car("car 3", story)
    yard, press_ends = await with_an_idle_car_come(car_2, car_3)
    assert await NetOperations.step(yard, threads=1) == []
    assert (Scrapyard.held(car_2), Scrapyard.held(car_3)) == ("Crush", None)
    NetOperations.switch_on(yard, "Weigh")
    await getattr(NetOperations, how)(yard, threads=1)
    assert story == ["Weigh, truck 1"]
    await Scrapyard.assert_held(car_2)
    await Scrapyard.assert_not_held(car_3)
    NetOperations.switch_off(yard, "Weigh")
    await press_ends()
    [crushing] = await NetOperations.step(yard, threads=1, wait=True)
    assert (crushing.transition, story) == ("Crush", ["Weigh, truck 1", "Crush, car 3"])
    await Scrapyard.assert_not_held(car_2)


@pytest.mark.counts_calls
async def test_case_f_a_guard_that_fails_for_the_busy_car_alone_fails_the_step_and_keeps_the_hold():
    """A launch would take car 3, for which the guard passes; which car is held on is for
    car 2 to say, for which it fails, once, before anything launches."""
    story: list[str] = []
    asked: list[str] = []
    car_2, car_3 = Scrapyard.car("car 2", story), Scrapyard.car("car 3", story)

    def judge(car: Net, broken: str) -> bool:
        asked.append(car.params["name"])
        if car.params["name"] == broken:
            raise Broken(broken)
        return True

    yard, press_ends = await with_an_idle_car_come(car_2, car_3, guard=Guards.function(judge), params={"broken": ""})
    NetOperations.switch_on(yard, "Weigh")
    NetParams.set(yard, "broken", "car 2")
    asked.clear()
    with pytest.raises(Broken, match="^car 2$"):
        await NetOperations.step(yard, threads=1)
    assert (story, asked) == ([], ["car 3", "car 2"])
    await Scrapyard.assert_held(car_2)
    NetOperations.switch_off(yard, "Weigh")
    NetParams.set(yard, "broken", "")
    asked.clear()
    for _ in range(2):  # and the second asks nothing again, since nothing has changed
        assert await NetOperations.step(yard, threads=1) == []
        assert asked == ["car 3", "car 2"]
    await Scrapyard.assert_held(car_2)
    await press_ends()


async def test_case_f_a_transition_with_no_binding_but_the_one_a_launch_would_take_holds_nothing():
    """``Crush`` accepts a car that stands alone in the yard. Car 3 stands alone for a launch,
    whose arcs pass over the busy car 2; with car 2 counted, neither car does."""
    story: list[str] = []
    car_2, car_3 = Scrapyard.car("car 2", story), Scrapyard.car("car 3", story)

    def crushes(car: Net, others: list[Net], operator: str) -> Results:
        raise AssertionError("nobody crushes")

    yard, press_ends = await with_an_idle_car_come(
        car_2, car_3, crush=crushes, guard=Guards.function(lambda others: not others, name="alone"),
        inputs=[Arcs.take("car", "Cars"), Arcs.read("others", "Cars", list_of="all"), Arcs.take("operator", "Operators")],
    )
    assert await NetOperations.step(yard, threads=1) == []
    assert (Scrapyard.held(car_2), Scrapyard.held(car_3)) == (None, None)
    await press_ends()


# --- which transition holds: priority and due order -----------------------------------------------


@pytest.mark.parametrize("inspect, held", [(1, None), (0, "Crush"), (-1, "Crush")])
@pytest.mark.parametrize("function", [False, True], ids=["declared", "a function"])
async def test_a_transition_that_a_launch_leaves_outranked_holds_nothing(function: bool, inspect: int, held: Optional[str]):
    """``Inspect`` waits for a token being read once ``Lunch`` has the only lamp's stand:
    it is enabled after the step's launch, and holds ``Crush`` back where it ranks above."""
    car_2, story = one_car()
    rank = Priorities.function(lambda clear: inspect, name="rank") if function else inspect
    yard = Scrapyard.build(
        [car_2], *lunch(story), Place("Barrier", int, [1]), Place("Clear", int, [1]), Place("Inspected", int),
        Transition("Open", lambda bar: bar, inline=True, inputs=[Arcs.take("bar", "Barrier")],
                   outputs=[Arcs.output("inspected", "Inspected")]),
        Transition("Inspect", lambda clear: clear, inline=True, priority=rank,
                   inputs=[Arcs.take("clear", "Clear"), Arcs.inhibit("no_bar", "Barrier")],
                   outputs=[Arcs.output("inspected", "Inspected")]),
    )
    NetOperations.switch_off(yard, "Lunch")
    await Scrapyard.busy(car_2)
    [opened] = await NetOperations.step(yard)
    assert opened.transition == "Open"
    assert Scrapyard.held(car_2) == held


@HOW
@pytest.mark.parametrize("weighs", [True, False], ids=["Weigh launches", "nothing launches"])
@pytest.mark.parametrize("minutes", [1, 2, 3])
async def test_a_timed_transition_holds_a_net_still_though_one_due_earlier_is_firable(minutes: int, weighs: bool, how: str):
    """``Crush`` is due at 9:02, and the clock reads 9:02. ``Wash``, due at 9:01, 9:02 or
    9:03, waits for a van that ``Look``, reserved, reads. Due earlier, it keeps ``Crush`` off
    the offer, but ``Crush`` is firable, and holds the car it waits for, as the step finds
    before ``Weigh`` launches and after."""
    minute = datetime.timedelta(minutes=1)
    source = ManualTime(NINE)
    car_2, story = one_car()
    yard = Scrapyard.build(
        [car_2], *weigh(story), Place("Vans", int, [1]), Place("Washed", int),
        Transition("Wash", lambda van: van, inline=True, timing=Timings.after(minutes * minute),
                   inputs=[Arcs.take("van", "Vans")], outputs=[Arcs.output("washed", "Washed")]),
        Transition("Look", lambda van: van, inline=True, waits_for_launch=True,
                   inputs=[Arcs.read("van", "Vans")], outputs=[Arcs.output("washed", "Washed")]),
        declared={"timing": Timings.after(2 * minute)}, clock=Clock.simulated(NINE, rate=1, source=source),
    )
    await Scrapyard.busy(car_2)
    await NetOperations.fire(yard, "Look")
    source.move_on(2 * minute)
    if not weighs:
        NetOperations.switch_off(yard, "Weigh")
    await launches(yard, how)
    assert story == (["Weigh, truck 1"] if weighs else [])
    await Scrapyard.assert_held(car_2)


async def test_a_timed_transition_that_waits_for_a_thread_holds_on_though_one_due_earlier_is_firable():
    """``Crush``, due at 9:02, holds car 2. The car is idle now, and ``Press`` has the one
    thread: ``Crush`` holds the car on, though ``Wash``, due at 9:01, came first and waits for
    a van that ``Look``, reserved, reads."""
    minute = datetime.timedelta(minutes=1)
    source = ManualTime(NINE)
    car_2, story = one_car()
    pressed = threading.Event()
    yard = Scrapyard.build(
        [car_2], *weigh(story), Place("Vans", int, [1]), Place("Bales", int, [1]),
        Transition("Wash", lambda van: None, inline=True, timing=Timings.after(minute), inputs=[Arcs.take("van", "Vans")]),
        Transition("Look", lambda van: None, inline=True, waits_for_launch=True, inputs=[Arcs.read("van", "Vans")]),
        Transition("Press", lambda bale: None if pressed.wait(5) else None, inputs=[Arcs.take("bale", "Bales")]),
        declared={"inline": False, "timing": Timings.after(2 * minute)}, clock=Clock.simulated(NINE, rate=1, source=source),
    )
    removing = await Scrapyard.busy(car_2)
    await NetOperations.fire(yard, "Look")
    pressing = await NetOperations.fire(yard, "Press")
    source.move_on(2 * minute)
    NetOperations.switch_off(yard, "Weigh")
    assert await NetOperations.step(yard, threads=1) == []
    await Scrapyard.radio_removed(car_2, removing)
    assert await NetOperations.step(yard, threads=1) == []
    await Scrapyard.assert_held(car_2)
    NetOperations.switch_on(yard, "Weigh")
    await NetOperations.step(yard, threads=1)
    assert story == ["Weigh, truck 1"]
    await Scrapyard.assert_held(car_2)
    pressed.set()
    await NetOperations.wait(yard, [pressing])


# --- a hold ends once its transition is offered, is firable no more or waits for a reservation ------


def behind_wash(cars: list[Car], *more: Any, **options: Any) -> tuple[Net, ManualTime]:
    """The yard in which ``Crush`` is due at 9:02 and ``Wash`` at 9:01, and the clock reads
    9:00. ``Wash`` needs a van, which ``Look`` reads once it is reserved."""
    minute = datetime.timedelta(minutes=1)
    source = ManualTime(NINE)
    story = cars[0].story
    return Scrapyard.build(
        cars, Place("Vans", int, [1]),
        Transition("Wash", lambda van: story.append("Wash"), inline=True, timing=Timings.after(minute), inputs=[Arcs.take("van", "Vans")]),
        Transition("Look", lambda van: None, inline=True, waits_for_launch=True, inputs=[Arcs.read("van", "Vans")]),
        *more, declared={"timing": Timings.after(2 * minute), **options.pop("declared", {})},
        clock=Clock.simulated(NINE, rate=1, source=source), **options,
    ), source


async def held_behind_wash(car: Car, *more: Any, **options: Any) -> Net:
    """That yard at 9:02, where ``Crush`` holds ``car``, which was busy and is idle now, and
    ``Wash`` waits for its van."""
    yard, source = behind_wash([car], *more, **options)
    removing = await Scrapyard.busy(car)
    await NetOperations.fire(yard, "Look")
    source.move_on(datetime.timedelta(minutes=2))
    NetOperations.switch_off(yard, "Weigh")
    assert await NetOperations.step(yard) == []
    await Scrapyard.radio_removed(car, removing)
    await Scrapyard.assert_held(car)
    NetOperations.switch_on(yard, "Weigh")
    return yard


@ACTS
@pytest.mark.parametrize("weighs", [True, False], ids=["Weigh launches", "nothing launches"])
async def test_a_timed_transition_kept_off_the_offer_by_one_due_earlier_holds_its_net_on(weighs: bool, act: str):
    """Car 2 is idle, and there is a thread: ``Crush`` waits only for ``Wash`` to go first.
    ``Drain oil`` does not start in car 2 meanwhile, whatever asks."""
    car_2, story = one_car()
    yard = await held_behind_wash(car_2, *weigh(story, ("truck 1",) if weighs else ()))
    if act in (ONE_AT_A_TIME, CONCURRENT):
        await Runner.run(RunContext(
            net=yard, mode=ExecutionMode.SEQUENTIAL if act == ONE_AT_A_TIME else ExecutionMode.CONCURRENT,
        ), until=NINE + datetime.timedelta(minutes=2))
    else:
        for _ in range(3):
            await launches(yard, act)
    assert story == (["Weigh, truck 1"] if weighs else [])
    await Scrapyard.assert_held(car_2)
    await NetOperations.launch(yard, "Look")
    for _ in range(2):  # a fire launches ``Wash`` and then ``Crush``, and a step both
        await NetOperations.fire(yard)
    assert story[-2:] == ["Wash", "Crush, car 2"]


def scales_first(names: list[str]) -> str:
    return next((name for name in ("Wash", "Weigh") if name in names), names[0])


@ACTS
async def test_a_hold_ends_as_the_timed_transition_is_offered(act: str):
    """The selector prefers ``Weigh``. Once ``Wash`` has its van, ``Crush`` is offered beside
    ``Weigh`` and is not chosen. A step offers it after ``Wash`` launches, so there a limit of two
    launches ends the step once it was offered, and a limit of one before."""
    car_2, story = one_car()
    yard = await held_behind_wash(car_2, *weigh(story), transition_selector=Selectors.function(scales_first))
    await NetOperations.launch(yard, "Look")
    if act in (ONE_AT_A_TIME, CONCURRENT):
        mode = ExecutionMode.SEQUENTIAL if act == ONE_AT_A_TIME else ExecutionMode.CONCURRENT
        await Runner.run(RunContext(net=yard, mode=mode), stop_after_n_firings=1)
        assert story == ["Wash"]
        await Scrapyard.assert_held(car_2)
        await Runner.run(RunContext(net=yard, mode=mode), stop_after_n_firings=1)
    elif act == "step":
        counted = iter([True, True, False])
        [_, _] = Launching.maximal_step(yard, ThreadLimits.of_net(yard), goes_on=lambda: next(counted))
    else:
        await NetOperations.fire(yard)
        await Scrapyard.assert_held(car_2)
        await NetOperations.fire(yard)
    assert story == ["Wash", "Weigh, truck 1"]
    await Scrapyard.assert_not_held(car_2)


@HOW
@pytest.mark.parametrize("weighs", [True, False], ids=["Weigh launches", "nothing launches"])
async def test_a_timed_transition_kept_off_the_offer_takes_no_new_hold(weighs: bool, how: str):
    """``Crush`` held nothing, and the first car it would take is idle, so it waits for no
    token in use, though a job is under way in car 3 beside it."""
    story: list[str] = []
    car_2, car_3 = Scrapyard.car("car 2", story), Scrapyard.car("car 3", story)
    yard, source = behind_wash([car_2, car_3], *weigh(story, ("truck 1",) if weighs else ()))
    await Scrapyard.busy(car_3)
    await NetOperations.fire(yard, "Look")
    source.move_on(datetime.timedelta(minutes=2))
    for _ in range(2):
        await launches(yard, how)
        assert (Scrapyard.held(car_2), Scrapyard.held(car_3)) == (None, None)
    assert "Crush, car 2" not in story and ("Weigh, truck 1" in story) is weighs


async def test_a_timed_transition_that_had_its_turn_in_the_round_holds_on_until_it_is_offered():
    """Once ``Wash`` is switched off nothing keeps ``Crush`` off the offer but the round of a
    run, in which it had its turn: a step of that round passes over it, and the next offers it."""
    car_2, story = one_car()
    yard = await held_behind_wash(car_2, *weigh(story, ()))
    NetOperations.switch_off(yard, "Wash")
    limit = ThreadLimits.of_net(yard)
    assert Launching.maximal_step(yard, limit, timed_chosen=frozenset({"Crush"})) == []
    await Scrapyard.assert_held(car_2)
    [_] = Launching.maximal_step(yard, limit)
    assert story == ["Crush, car 2"]


@HOW
async def test_a_transition_that_a_launch_lets_launch_holds_on_until_it_is_offered(how: str):
    """``Crush`` takes every car, and waits for the busy car 2. ``Tow`` moves car 2 to the
    road, so that ``Crush`` could launch as the step ends, but no step has offered it: it holds
    car 3 on, and the next step crushes that."""
    story: list[str] = []
    car_2, car_3 = Scrapyard.car("car 2", story), Scrapyard.car("car 3", story)

    def crushes(cars: list[Net], operator: str) -> Results:
        story.append(f"Crush, {[car.params['name'] for car in cars]}")
        return Results(scrap="scrap", operator=operator)

    yard = Scrapyard.build(
        [car_2, car_3], *tow(story, "car 2"), crush=crushes,
        declared={"inputs": [Arcs.take("cars", "Cars", list_of="all", at_least=1), Arcs.take("operator", "Operators")]},
    )
    await Scrapyard.busy(car_2)
    await launches(yard, how)
    assert story == ["Tow, car 2"]
    await Scrapyard.assert_held(car_3)
    await launches(yard, how)
    assert story == ["Tow, car 2", "Crush, ['car 3']"]


def with_water(cars: list[Car], gate: asyncio.Event, *readers: str) -> Net:
    """The yard in which ``Crush`` takes 3 of the 5 of ``Water`` beside a car, and those named of
    ``Look``, which reads 4 of them until the gate opens, ``Glance``, which reads 1, ``Book``,
    which reads 4, and ``Pump``, which reads 4 and fails. Each waits for its launch, and is
    switched off, so that no step chooses it."""
    async def looks(water: AmountArc[int]) -> None:
        await asyncio.wait_for(gate.wait(), 5)

    def fails(water: AmountArc[int]) -> None:
        raise ValueError("the pump is stuck")

    def crushes(car: Net, operator: str, water: AmountArc[int]) -> Results:
        return Results(scrap=car.params["name"], operator=operator)

    hour = datetime.timedelta(hours=1)
    yard = Scrapyard.build(
        cars, *weigh(cars[0].story), QuantitativePlace("Water", "whole", 5),
        *[Transition(name, function, waits_for_launch=True, inputs=[Arcs.read("water", "Water", amount=amount)], **declared)
          for name, function, amount, declared in (
              ("Look", looks, 4, {}), ("Glance", looks, 1, {}), ("Book", looks, 4, {}),
              ("Pump", fails, 4, {"inline": True, "tries": 2, "wait_between_tries": Timings.after(hour)})) if name in readers],
        crush=crushes,
        declared={"inputs": [Arcs.take("car", "Cars"), Arcs.take("operator", "Operators"), Arcs.take("water", "Water", amount=3)]},
    )
    for name in readers:
        NetOperations.switch_off(yard, name)
    return yard


async def reads(yard: Net, name: str, launched: bool) -> Firing:
    """A firing of the reader ``name``, launched or left reserved."""
    NetOperations.switch_on(yard, name)
    firing = await NetOperations.fire(yard, name)
    assert firing is not None
    if launched:
        await NetOperations.launch(yard, name)
    NetOperations.switch_off(yard, name)
    assert firing.outcome is None
    return firing


@HOW
@pytest.mark.parametrize(("launched", "reserved", "held"), [
    ("Look", None, True), ("Look", "Book", True), (None, "Book", False), ("Glance", "Book", False), ("Pump", None, True),
], ids=lambda each: str(each))
async def test_a_hold_goes_on_for_an_amount_that_a_launched_firing_reads(launched: Any, reserved: Any, held: bool, how: str):
    """``Crush`` holds car 2, which was busy and is idle now. The hold goes on where a launched
    firing alone reads so much that ``Crush`` waits for it, one between tries among them."""
    car_2, story = one_car()
    gate = asyncio.Event()
    yard = with_water([car_2], gate, *(name for name in (launched, reserved) if name is not None))
    NetOperations.switch_off(yard, "Weigh")
    removing = await Scrapyard.busy(car_2)
    assert await NetOperations.step(yard) == []
    await Scrapyard.radio_removed(car_2, removing)
    await Scrapyard.assert_held(car_2)
    for name in (launched, reserved):
        if name is not None:
            await reads(yard, name, name == launched)
    NetOperations.switch_on(yard, "Weigh")
    await launches(yard, how)
    if held:
        assert story == ["Weigh, truck 1"]
        await Scrapyard.assert_held(car_2)
    else:
        await Scrapyard.assert_not_held(car_2)
    gate.set()
    await NetOperations.cancel_in_flight(yard)


@HOW
async def test_an_amount_that_a_launched_firing_reads_begins_no_hold(how: str):
    """The oldest binding of ``Crush`` has car 1, which is idle, and what it waits for is the
    water that ``Look`` reads. It holds nothing, though car 2 is busy."""
    car_1, car_2, story = two_cars()
    gate = asyncio.Event()
    yard = with_water([car_1, car_2], gate, "Look")
    await Scrapyard.busy(car_2)
    await reads(yard, "Look", True)
    await launches(yard, how)
    assert story == ["Weigh, truck 1"]
    assert (Scrapyard.held(car_1), Scrapyard.held(car_2)) == (None, None)
    gate.set()
    await NetOperations.cancel_in_flight(yard)


# --- what the checks ask, and what they cost ------------------------------------------------------


def asking(kind: str, asked: list[str]) -> dict[str, Any]:
    """What ``Crush`` declares for a function of ``kind`` that notes each operator it is
    asked about, and raises at a bad one."""
    def judge(operator: str) -> bool:
        asked.append(operator)
        if operator == "bad operator":
            raise Broken(operator)
        return True

    def picks(operator: Candidates[str]) -> dict[str, list[str]]:
        judge(operator[0])
        return {"operator": [operator[0]]}

    car = Arcs.take("car", "Cars")
    return {
        "guard": lambda: {"guard": Guards.function(judge)},
        "filter": lambda: {"inputs": [car, Arcs.take("operator", "Operators", filter=Filters.function(judge))]},
        "binding function": lambda: {"binding_function": BindingFunctions.function(picks)},
        "priority": lambda: {"priority": Priorities.function(lambda operator: 0 * judge(operator), name="none")},
    }[kind]()


@pytest.mark.parametrize("kind", ["guard", "filter", "priority"])
@pytest.mark.counts_calls
async def test_the_next_step_asks_no_function_again_what_the_check_after_a_launch_asked(kind: str):
    """``Lunch`` takes the operator ``Crush`` would have had: the check after it asks of the
    next one, once, and the next step reads that answer."""
    car_2, story = one_car()
    asked: list[str] = []
    yard = Scrapyard.build([car_2], *lunch(story), operators=4, declared=asking(kind, asked))
    await Scrapyard.busy(car_2)
    for operators in (2, 3):
        await NetOperations.step(yard)
        assert asked == [f"operator {n + 1}" for n in range(operators)]
        assert Scrapyard.held(car_2) == "Crush"
    NetOperations.switch_off(yard, "Lunch")
    assert await NetOperations.step(yard) == []
    assert asked == ["operator 1", "operator 2", "operator 3"]


@pytest.mark.counts_calls
async def test_a_binding_function_is_asked_once_of_what_it_is_handed_by_both_checks():
    """It is handed the level of ``Operators`` too, which the landing of ``Lunch`` changes,
    so the step after it asks again, of something else."""
    car_2, story = one_car()
    asked: list[Any] = []

    def picks(operator: Candidates[str]) -> dict[str, list[str]]:
        asked.append((tuple(operator), operator.level.out))
        return {"operator": [operator[0]]}

    yard = Scrapyard.build(
        [car_2], *lunch(story), operators=4, declared={"binding_function": BindingFunctions.function(picks)},
    )
    await Scrapyard.busy(car_2)
    for _ in range(2):
        await NetOperations.step(yard)
    assert Scrapyard.held(car_2) == "Crush"
    names = tuple(f"operator {n + 1}" for n in range(4))
    assert asked == [(names, 0), (names[1:], 1), (names[1:], 0), (names[2:], 1)]


@pytest.mark.counts_calls
async def test_a_step_asks_a_transition_with_no_arc_at_a_place_of_nets_nothing_after_its_last_launch():
    """``Paint``, of lower priority, would take the truck ``Weigh`` took: only the next
    step asks it of the next one, though the car is held still at the end of each."""
    car_2, story = one_car()
    asked: list[str] = []
    yard = Scrapyard.build([car_2], *weigh(story), *paint(asked))
    await Scrapyard.busy(car_2)
    await NetOperations.step(yard)
    assert asked == ["truck 1"] and Scrapyard.held(car_2) == "Crush"
    await NetOperations.step(yard)
    assert asked == ["truck 1", "truck 2"] and Scrapyard.held(car_2) == "Crush"


@HOW
@pytest.mark.counts_calls
async def test_a_net_with_no_place_of_nets_does_no_work_for_holds(how: str, monkeypatch: pytest.MonkeyPatch):
    """It asks what it asked before the check after the last launch was made, and works
    out no hold."""
    story: list[str] = []
    asked: list[str] = []
    net = NetOperations.build([*weigh(story), *paint(asked)])

    def never(*_args: Any, **_options: Any) -> Any:
        raise AssertionError("a net with no place of nets worked out a hold")

    for name in ("_hold", "_hold_after"):
        monkeypatch.setattr(Firable, name, staticmethod(never))
    for expected in (["truck 1"], ["truck 1", "truck 2"]):
        await launches(net, how)
        assert asked == expected


@HOW
@pytest.mark.counts_calls
async def test_a_net_that_holds_none_still_with_nothing_in_flight_inside_looks_at_no_transition(
    how: str, monkeypatch: pytest.MonkeyPatch,
):
    """``Crush``, of lower priority than ``Weigh``, is asked of its operator once."""
    car_2, story = one_car()
    asked: list[str] = []
    declared = {**asking("guard", asked), "priority": -1}
    yard = Scrapyard.build([car_2], *weigh(story), *lunch(story), operators=2, declared=declared, stepping="passive")

    looked: list[str] = []
    looks = Firable._waiting_for_nets
    monkeypatch.setattr(Firable, "_waiting_for_nets", staticmethod(lambda *args: (looked.append("looked"), looks(*args))[1]))
    await launches(yard, how)
    assert asked == ["operator 1"] and looked == [], "nothing is in flight inside"
    await Scrapyard.busy(car_2)
    await launches(yard, how)
    assert looked == ["looked"]


def paint(asked: list[str]) -> list[Any]:
    """``Paint``, of lower priority than ``Weigh``, whose guard notes each truck."""
    def judge(truck: str) -> bool:
        asked.append(truck)
        return True

    return [Place("Painted", str), Transition(
        "Paint", lambda truck: truck, inline=True, priority=-1, guard=Guards.function(judge),
        inputs=[Arcs.take("truck", "Trucks")], outputs=[Arcs.output("painted", "Painted")],
    )]


# --- a function that fails in the check after the last launch -------------------------------------

FUNCTIONS = ["guard", "filter", "binding function", "priority", "priority that is no number"]


def failing(kind: str, name: str, place: str, asked: list[str], *more: Any) -> dict[str, Any]:
    """What a transition declares for a function of ``kind`` that notes ``name`` in
    ``asked`` and raises it for a bad token of ``place``, which it takes besides ``more``;
    a timing raises whatever its start, and a priority that is no number is answered."""
    def judge(token: str) -> bool:
        if token.startswith("bad"):
            asked.append(name)
            raise Broken(name)
        return True

    def picks(token: Candidates[str]) -> dict[str, list[str]]:
        judge(token[0])
        return {"token": [token[0]]}

    def due(start: datetime.datetime) -> datetime.datetime:
        judge("bad start")
        return start

    named = f"the {kind} of {name}"
    def rank(token: str) -> float:
        try:
            return 0 * judge(token)
        except Broken:
            return math.nan

    accepts = Filters.function(judge, name=named) if kind == "filter" else None
    return {"inputs": [*more, Arcs.take("token", place, filter=accepts)], **{
        "guard": lambda: {"guard": Guards.function(judge, name=named)},
        "filter": lambda: {},
        "binding function": lambda: {"binding_function": BindingFunctions.function(picks, name=named)},
        "priority": lambda: {"priority": Priorities.function(lambda token: 0 * judge(token), name=named)},
        "priority that is no number": lambda: {"priority": Priorities.function(rank, name=named)},
        "timing": lambda: {"timing": Timings.function(due, name=named)},
    }[kind]()}


def fails_with(kind: str, name: str) -> Any:
    """What a function of ``kind`` of the transition ``name`` fails a call with."""
    if kind == "priority that is no number":
        return pytest.raises(ValueError, match=f"'{name}'.*nan")
    return pytest.raises(Broken, match=f"^{name}$")


def office(story: list[str]) -> SubnetPlace:
    """An office whose net can answer the phone at its turn, which comes after the yard's own."""
    def answers(call: int) -> int:
        story.append("Answer")
        return call

    return SubnetPlace("Office", NetOperations.build([
        Place("Calls", int, [1]), Place("Answered", int), Transition(
            "Answer", answers, inline=True, inputs=[Arcs.take("call", "Calls")], outputs=[Arcs.output("answered", "Answered")],
        ),
    ], exposed=True), stepping="take_turns")


def where_lunch_leaves_the_bad_operator(kind: str, car: Car, asked: list[str], *more: Any) -> Net:
    """``Crush`` waits for ``car``, and once ``Lunch`` has the good operator its function of
    ``kind`` fails for the other. Its timing is asked as it becomes enabled, which it is
    only once ``Lunch`` has the lunch box."""
    arcs = [Arcs.take("car", "Cars")]
    if kind == "timing":
        arcs.append(Arcs.inhibit("no_box", "Boxes"))

    def crushes(car: Net, token: str) -> Results:
        raise AssertionError("nobody crushes")

    def eats(operator: str, box: int) -> str:
        car.story.append("Lunch")
        return operator

    yard = Scrapyard.build(
        [car], Place("Boxes", int, [1]), Place("Away", str),
        Transition("Lunch", eats, inline=True, inputs=[Arcs.take("operator", "Operators"), Arcs.take("box", "Boxes")],
                   outputs=[Arcs.output("away", "Away")]),
        office(car.story), *more, crush=crushes, declared=failing(kind, "Crush", "Operators", asked, *arcs),
    )
    NestedNets.put(yard, "Operators", ["bad operator"])
    return yard


async def what_failed(yard: Net, car: Car, act: str, **limits: Any) -> tuple[BaseException, Optional[str], list[str]]:
    """What ``act`` on ``yard`` raised, and what held ``car`` still and had been done by
    then: for a run, once nothing but the function in ``car`` ran on."""
    if act in (ONE_AT_A_TIME, CONCURRENT):
        ran = await run(yard, car, ExecutionMode.SEQUENTIAL if act == ONE_AT_A_TIME else ExecutionMode.CONCURRENT, **limits)
        assert ran.raised is not None, "the run gave a summary"
        return ran.raised, ran.held, ran.story
    with pytest.raises(Exception) as raised:
        await launches(yard, act)
    return raised.value, Scrapyard.held(car), list(car.story)


def raised_in(error: BaseException) -> str:
    """The name of the function that raised ``error``, the last its traceback comes to."""
    return traceback.extract_tb(error.__traceback__)[-1].name


async def fails_there(kind: str, act: str, stands: bool) -> None:
    car_2, _story = one_car()
    asked: list[str] = []
    yard = where_lunch_leaves_the_bad_operator(kind, car_2, asked)
    await Scrapyard.busy(car_2)
    stood = {"Crush": frozenset({car_2.net.net_id})} if stands else {}
    error, held, story = await what_failed(yard, car_2, act)
    with fails_with(kind, "Crush"):
        raise error
    assert type(error) in (Broken, ValueError) and error.__cause__ is None and getattr(error, "__notes__", []) == []
    assert type(error) is ValueError or raised_in(error) == "judge", "as its function raised it"
    assert asked == ["Crush"] or yard._check, "asked once, but by the check of what a net keeps"
    assert story == ["Lunch"] and yard.place("Away").tokens == ["operator 1"]
    assert yard._holding == stood and held == next(iter(stood), None)
    with fails_with(kind, "Crush"):
        await NetOperations.step(yard)
    assert yard._holding == stood and car_2.story == ["Lunch"]
    assert asked == ["Crush", "Crush"] or yard._check, "asked again, once"


@ACTS
@pytest.mark.parametrize("kind", FUNCTIONS)
async def test_a_function_that_fails_in_the_check_after_the_last_launch_fails_the_step_there(kind: str, act: str):
    """``Lunch`` has launched and lands, and nothing more launches, the office's ``Answer``
    neither. The holds are those of the first offer, and the next step fails again."""
    await fails_there(kind, act, stands=True)


@ACTS
async def test_a_timing_that_fails_in_the_check_after_the_last_launch_fails_the_step_there(act: str):
    """``Crush`` is enabled, and so its timing asked, only as ``Lunch`` launches: it held
    nothing at the first offer."""
    await fails_there("timing", act, stands=False)


@MODES
@pytest.mark.parametrize("kind", [*FUNCTIONS, "timing"])
async def test_a_run_that_reaches_its_limit_on_launches_fails_where_the_check_after_its_last_launch_fails(
    kind: str, mode: ExecutionMode,
):
    car_2, story = one_car()
    yard = where_lunch_leaves_the_bad_operator(kind, car_2, [])
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode, stop_after_n_firings=1)
    assert type(ran.raised) is (ValueError if kind == "priority that is no number" else Broken) and story == ["Lunch"]


@MODES
async def test_the_error_of_a_run_counts_the_firing_that_its_failed_round_launched(mode: ExecutionMode):
    """What the run counted, its context tells, whatever it ended with."""
    car_2, _story = one_car()
    yard = where_lunch_leaves_the_bad_operator("guard", car_2, [])
    await Scrapyard.busy(car_2)
    ran = await run(yard, car_2, mode)
    assert type(ran.raised) is Broken and ran.launched == 1
    assert (ran.held, ran.story) == ("Crush", ["Lunch"])


@HOW
@pytest.mark.parametrize("of_second", FUNCTIONS)
@pytest.mark.parametrize("of_first", FUNCTIONS)
@pytest.mark.parametrize("first, second", [("Crush", "Press"), ("Press", "Crush")])
async def test_the_check_after_the_last_launch_stops_at_the_first_failure_in_the_order_declared(
    first: str, second: str, of_first: str, of_second: str, how: str,
):
    """Each takes a car and an operator, and a function of each fails for the bad one."""
    car_2, story = one_car()
    asked: list[str] = []

    def crushes(car: Net, token: str) -> None:
        raise AssertionError("nobody crushes")

    yard = NetOperations.build([
        Place("Cars", Net, [car_2.net], nested=True, stepping="take_turns"),
        Place("Operators", str, ["good operator", "bad operator"]), *lunch(story),
        *(Transition(name, crushes, inline=True, **failing(kind, name, "Operators", asked, Arcs.take("car", "Cars")))
          for name, kind in ((first, of_first), (second, of_second))),
    ], exposed=True)
    await Scrapyard.busy(car_2)
    with fails_with(of_first, first):
        await launches(yard, how)
    assert asked == [first] and story == ["Lunch"]


def opened(story: list[str]) -> list[Any]:
    """``Open`` takes the barrier: each transition with ``NO_BAR`` is enabled only then."""
    def opens(bar: int) -> int:
        story.append("Open")
        return bar

    return [Place("Barrier", int, [1]), Place("Opened", int), Transition(
        "Open", opens, inline=True, inputs=[Arcs.take("bar", "Barrier")], outputs=[Arcs.output("opened", "Opened")],
    )]


NO_BAR = Arcs.inhibit("no_bar", "Barrier")


def another(name: str, kind: str, asked: list[str], *arcs: Any, **declared: Any) -> list[Any]:
    """A transition with no arc at ``Cars``, whose function of ``kind`` fails for the one
    token of its place: enabled once ``Open`` has the barrier, unless ``arcs`` say else."""
    def never(**_taken: Any) -> None:
        raise AssertionError(f"{name} never launches")

    arcs = arcs or (NO_BAR,)
    return [Place(f"{name} form", str, [f"bad form of {name}"]), Transition(
        name, lambda **taken: never(**taken), inline=True,
        **{**failing(kind, name, f"{name} form", asked, *arcs), **declared},
    )]


@pytest.mark.parametrize("kind", [*FUNCTIONS, "timing"])
async def test_each_function_of_one_that_could_outrank_a_waiting_transition_can_fail_the_check_after_the_last_launch(kind: str):
    """``Open`` enables ``Inspect``, of number 1, or whose priority is a function."""
    car_2, story = one_car()
    ranks = {} if kind.startswith("priority") else {"priority": 1}
    yard = Scrapyard.build([car_2], *opened(story), *another("Inspect", kind, [], **ranks))
    await Scrapyard.busy(car_2)
    with fails_with(kind, "Inspect"):
        await NetOperations.step(yard)
    assert story == ["Open"]
    await Scrapyard.assert_held(car_2)


NO_LOAD = Arcs.inhibit("no_load", "Loads")


def beside(
    asked: list[str], name: str, rank: float, *, function: bool = False, guard: bool = False, ranks: bool = False,
    timed: bool = False,
) -> list[Any]:
    """``name``, enabled once ``Haul`` has the last load, of the priority ``rank``, a number
    or, with ``function``, one that a function answers. Its guard notes that it is asked;
    ``guard`` and ``ranks`` say which of the two fails. ``timed``, it is due at once."""
    def any_permit(permit: int) -> bool:
        asked.append(name)
        if guard:
            raise Broken(name)
        return True

    def ranked(permit: int) -> float:
        if ranks:
            raise Broken(name)
        return rank

    return [Place(f"Permits of {name}", int, [1]), Transition(
        name, lambda permit: None, inline=True, guard=Guards.function(any_permit, name=f"any of {name}"),
        priority=Priorities.function(ranked, name=f"rank of {name}") if function else rank,
        timing=Timings.after(datetime.timedelta(0)) if timed else None,
        inputs=[Arcs.take("permit", f"Permits of {name}"), NO_LOAD],
    )]


def hauling(car: Car, before: list[Any], after: list[Any], *, crush_fails: bool = False) -> Net:
    """The yard in which ``Haul`` takes an operator and the last load, which leaves
    ``Crush`` waiting for ``car``, and enables what stands ``beside`` it, declared
    ``before`` it and ``after``."""
    def hauls(operator: str, load: int) -> None:
        car.story.append("Haul")

    def crushes(car: Net, operator: str) -> None:
        raise AssertionError("nobody crushes")

    def fits(operator: str) -> bool:
        if crush_fails and operator == "bad operator":
            raise Broken("Crush")
        return True

    return NetOperations.build([
        Place("Cars", Net, [car.net], nested=True, stepping="take_turns"),
        Place("Operators", str, ["good operator", "bad operator"]), Place("Loads", int, [1]),
        Transition("Haul", hauls, inline=True, inputs=[Arcs.take("operator", "Operators"), Arcs.take("load", "Loads")]),
        *before,
        Transition("Crush", crushes, inline=True, guard=Guards.function(fits),
                   inputs=[Arcs.take("car", "Cars"), Arcs.take("operator", "Operators")]),
        *after,
    ], exposed=True)


# By case: what stands beside ``Crush``, before it and after; whether its own guard fails; what fails, and whom was asked.
Beside = Callable[[list[str]], list[Any]]
COULD_COME_BEFORE: dict[str, tuple[Beside, Beside, bool, Optional[str], list[str]]] = {
    "one that ranks above": (
        lambda asked: [], lambda asked: beside(asked, "Scan", 1, guard=True), False, "Scan", ["Scan"]),
    "one of a priority that is a function": (
        lambda asked: [], lambda asked: beside(asked, "Scan", -1, function=True, guard=True), False, "Scan", ["Scan"]),
    "a priority that fails": (
        lambda asked: [], lambda asked: beside(asked, "Scan", -1, function=True, ranks=True), False, "Scan", ["Scan"]),
    "a timed one that ranks above, due before it": (
        lambda asked: [], lambda asked: beside(asked, "Scan", 1, guard=True, timed=True), False, "Scan", ["Scan"]),
    "a function's before a number's": (
        lambda asked: beside(asked, "Sort", 5, guard=True),
        lambda asked: beside(asked, "Scan", 0, function=True, guard=True), False, "Scan", ["Scan"]),
    "the highest number first": (
        lambda asked: beside(asked, "Sort", 1, guard=True), lambda asked: beside(asked, "Scan", 2, guard=True),
        False, "Scan", ["Scan"]),
    "none below one found to outrank it": (
        lambda asked: beside(asked, "Sort", 1, guard=True), lambda asked: beside(asked, "Scan", 2),
        False, None, ["Scan"]),
    "its own first": (
        lambda asked: beside(asked, "Sort", 1, guard=True),
        lambda asked: beside(asked, "Scan", 0, function=True, guard=True), True, "Crush", []),
}


@HOW
@pytest.mark.counts_calls
@pytest.mark.parametrize("case", COULD_COME_BEFORE)
async def test_the_check_after_the_last_launch_asks_for_a_waiting_transition_what_could_come_before_it(case: str, how: str):
    """Of those that could outrank ``Crush``, first each whose priority is a function, in
    the order declared, and then the others from the highest number down, until one is
    found to."""
    car_2, story = one_car()
    asked: list[str] = []
    before, after, crush_fails, fails, asks = COULD_COME_BEFORE[case]
    yard = hauling(car_2, before(asked), after(asked), crush_fails=crush_fails)
    await Scrapyard.busy(car_2)
    if fails is None:
        await launches(yard, how)
    else:
        with pytest.raises(Broken, match=f"^{fails}$"):
            await launches(yard, how)
    assert (story, asked) == (["Haul"], asks)
    assert Scrapyard.held(car_2) == (None if fails is None else "Crush"), "let go where one outranks it, else as at first"


@ACTS
async def test_a_failing_guard_of_a_timed_transition_due_earlier_fails_nothing_in_the_check_after_the_last_launch(act: str):
    """``Crush``, timed and due at 9:02, waits for the busy car. ``Wash``, due at 9:01, of the
    same priority, waits for a van that ``Look``, reserved, reads, and takes a truck too:
    once ``Weigh`` has the good one, its guard fails for the bad one. The check does not ask
    it, since it ranks no higher than ``Crush``, which holds the car. The next step meets it."""
    minute = datetime.timedelta(minutes=1)
    car_2, story = one_car()
    source = ManualTime(NINE)

    def washes(van: int, token: str) -> None:
        raise AssertionError("nobody washes")

    yard = Scrapyard.build(
        [car_2], *weigh(story, ("truck 1", "bad truck")), Place("Vans", int, [1]),
        Transition("Look", lambda van: None, inline=True, waits_for_launch=True, inputs=[Arcs.read("van", "Vans")]),
        Transition("Wash", washes, inline=True, timing=Timings.after(minute),
                   **failing("guard", "Wash", "Trucks", [], Arcs.take("van", "Vans"))),
        declared={"timing": Timings.after(2 * minute)}, clock=Clock.simulated(NINE, rate=1, source=source),
    )
    await Scrapyard.busy(car_2)
    await NetOperations.fire(yard, "Look")
    source.move_on(2 * minute)
    if act in (ONE_AT_A_TIME, CONCURRENT):
        mode = ExecutionMode.SEQUENTIAL if act == ONE_AT_A_TIME else ExecutionMode.CONCURRENT
        ran = await run(yard, car_2, mode, stop_after_n_firings=1)
        assert (ran.raised, ran.held) == (None, "Crush")
    else:
        await launches(yard, act)
        assert Scrapyard.held(car_2) == "Crush"
    assert story == ["Weigh, truck 1"]
    with pytest.raises(Broken, match="^Wash$"):
        await NetOperations.step(yard)
    assert Scrapyard.held(car_2) == "Crush"


def where_crush_can_launch(car: Car, asked: list[str]) -> Net:
    """``Crush`` can take car 1 once ``Lunch``, of a higher priority, has the good
    operator: it waits for nothing, and its priority fails for the bad one."""
    def rank(operator: str) -> float:
        asked.append(operator)
        if operator == "bad operator":
            raise Broken("Crush")
        return -1

    yard = Scrapyard.build(
        [Scrapyard.car("car 1", car.story, jobs=False), car], *lunch(car.story),
        declared={"priority": Priorities.function(rank)},
    )
    NestedNets.put(yard, "Operators", ["bad operator"])
    return yard


def where_crush_waits_for_a_reservation(car: Car, *more: Any, **declared: Any) -> Net:
    """``Crush`` waits for car 1, which ``Look``, reserved, reads, and in which nothing
    runs; ``car``, which is busy, is in a place of its own, the lot."""
    return Scrapyard.build(
        [Scrapyard.car("car 1", car.story, jobs=False)], Place("Lot", Net, [car.net], nested=True, stepping="passive"),
        Transition("Look", lambda car: None, inline=True, waits_for_launch=True, inputs=[Arcs.read("car", "Cars")]),
        *more, **declared,
    )


def where_its_own_priority_fails(car: Car, asked: list[str]) -> Net:
    def crushes(car: Net, token: str) -> Results:
        raise AssertionError("nobody crushes")

    yard = where_crush_waits_for_a_reservation(
        car, *lunch(car.story), crush=crushes, declared=failing("priority", "Crush", "Operators", asked, Arcs.take("car", "Cars")),
    )
    NestedNets.put(yard, "Operators", ["bad operator"])
    return yard


# By case: the yard, what launches, what fails at the next step, what then holds the car, and what was asked by then.
NEEDED_BY_NO_HOLD: dict[str, tuple[Callable[[Car, list[str]], Net], str, str, Optional[str], list[str]]] = {
    **{f"Scan, of number {rank}, declared {where} Crush": (
        lambda car, asked, rank=rank, where=where: hauling(car, *(
            (beside(asked, "Scan", rank, guard=True), []) if where == "before" else ([], beside(asked, "Scan", rank, guard=True))
        )), "Haul", "Scan", "Crush", [],
    ) for rank in (0, -1) for where in ("before", "after")},
    **{f"Paint, of number -1, its {kind}": (
        lambda car, asked, kind=kind: Scrapyard.build(
            [car], *opened(car.story), *another("Paint", kind, asked, priority=-1),
        ), "Open", "Paint", "Crush", ["Paint"] if kind == "timing" else [],  # a timing is asked as its transition is enabled
    ) for kind in ("filter", "binding function", "timing")},
    "Crush can launch, its priority": (where_crush_can_launch, "Lunch", "Crush", None, ["operator 1"]),
    "Crush waits for a reservation, its priority": (where_its_own_priority_fails, "Lunch", "Crush", None, []),
    "Crush waits for a reservation, one that could outrank it": (
        lambda car, asked: where_crush_waits_for_a_reservation(
            car, *opened(car.story), *another("Inspect", "guard", asked, priority=1),
        ), "Open", "Inspect", None, [],
    ),
}


@ACTS
@pytest.mark.counts_calls
@pytest.mark.parametrize("case", NEEDED_BY_NO_HOLD)
async def test_a_function_that_no_hold_needs_fails_nothing_in_the_check_after_the_last_launch(case: str, act: str):
    """The call, and a run at its limit, end without an error, and the next step raises it."""
    car_2, story = one_car()
    asked: list[str] = []
    builds, launched, fails, held, asks = NEEDED_BY_NO_HOLD[case]
    yard = builds(car_2, asked)
    await Scrapyard.busy(car_2)
    if yard.transition_named("Look") is not None:
        await NetOperations.fire(yard, "Look")
    if act in (ONE_AT_A_TIME, CONCURRENT):
        ran = await run(
            yard, car_2, ExecutionMode.SEQUENTIAL if act == ONE_AT_A_TIME else ExecutionMode.CONCURRENT, stop_after_n_firings=1,
        )
        assert (ran.raised, ran.held) == (None, held)
    else:
        await launches(yard, act)
        assert Scrapyard.held(car_2) == held
        assert asked == asks, "nothing that no hold needs was asked"
    assert story == [launched]
    with pytest.raises(Broken, match=f"^{fails}$"):
        await NetOperations.step(yard)
    assert len(asked) == len(asks) + 1, "and asks it once"


@HOW
async def test_a_function_of_a_transition_at_the_cars_fails_nothing_in_the_check_while_no_car_is_busy(how: str):
    """Nothing is in flight in a car, so none is held still and nothing is asked."""
    car_2, story = one_car()
    asked: list[str] = []

    def crushes(car: Net, token: str) -> Results:
        raise AssertionError("nobody crushes")

    yard = Scrapyard.build([car_2], *lunch(story), crush=crushes, declared={
        **failing("guard", "Crush", "Operators", asked, Arcs.take("car", "Cars")), "priority": -1,
    })
    NestedNets.put(yard, "Operators", ["bad operator"])
    await launches(yard, how)
    assert (story, asked) == (["Lunch"], [])
    with pytest.raises(Broken, match="Crush"):
        await NetOperations.step(yard)


# --- what a call that the check fails had launched ------------------------------------------------


def eating(story: list[str], *, breaks: bool = False, **declared: Any) -> list[Any]:
    """``Lunch`` as ``declared``; one that ``breaks`` raises."""
    def eats(operator: str) -> str:
        story.append("Lunch")
        if breaks:
            raise ValueError("no lunch")
        return operator

    [away, _lunch] = lunch(story)
    return [away, Transition("Lunch", eats, inputs=[Arcs.take("operator", "Operators")],
                             outputs=[Arcs.output("away", "Away")], **{"inline": True, **declared})]


def with_a_bad_operator_left(car: Car, *more: Any, **options: Any) -> Net:
    """The yard, in which the guard of ``Crush`` fails once the good operator is taken."""
    def crushes(car: Net, token: str) -> Results:
        raise AssertionError("nobody crushes")

    yard = Scrapyard.build(
        [car], *more, crush=crushes, declared=failing("guard", "Crush", "Operators", [], Arcs.take("car", "Cars")), **options,
    )
    NestedNets.put(yard, "Operators", ["bad operator"])
    return yard


@ACTS
async def test_a_check_after_the_last_launch_that_fails_lands_what_has_returned(act: str):
    """``Lunch`` fails as it lands, which is told with the error."""
    car_2, story = one_car()
    yard = with_a_bad_operator_left(car_2, *eating(story, breaks=True))
    await Scrapyard.busy(car_2)
    error, held, _story = await what_failed(yard, car_2, act)
    [note] = getattr(error, "__notes__", [])
    assert type(error) is Broken and "'Lunch'" in note and "no lunch" in note
    assert held == "Crush" and FiringCounts.of_net(yard).failed == 1
    assert yard.place("Operators").tokens == ["operator 1", "bad operator"], "it is back"


@HOW
async def test_a_check_after_the_last_launch_that_fails_launches_no_try_more(how: str):
    """The first try of ``Lunch`` fails, and its next is due at once: a later call's."""
    car_2, story = one_car()
    yard = with_a_bad_operator_left(
        car_2, *eating(story, breaks=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0))),
    )
    await Scrapyard.busy(car_2)
    with pytest.raises(Broken):
        await launches(yard, how)
    assert story == ["Lunch"]


@HOW
async def test_a_check_after_the_last_launch_that_fails_waits_for_no_function_still_running(how: str):
    car_2, story = one_car()
    gate = threading.Event()

    def eats(operator: str) -> str:
        assert gate.wait(5)
        return operator

    yard = with_a_bad_operator_left(car_2, Place("Away", str), Transition(
        "Lunch", eats, inputs=[Arcs.take("operator", "Operators")], outputs=[Arcs.output("away", "Away")],
    ))
    await Scrapyard.busy(car_2)
    with pytest.raises(Broken):
        await launches(yard, how)
    [eating_now] = NetOperations.firings_in_flight(yard)
    assert eating_now.transition == "Lunch"
    gate.set()


async def test_a_fire_that_fails_as_it_looks_at_what_a_net_inside_holds_was_that_net_s_turn():
    """The yard and a second office are in a town: the fire launches ``Lunch`` in the yard,
    lands it, and fails; the next fire goes to the office."""
    car_2, story = one_car()
    yard = with_a_bad_operator_left(car_2, *lunch(story))
    town = NetOperations.build([SubnetPlace("Yard", yard, stepping="take_turns"), office(story)], exposed=True)
    await Scrapyard.busy(car_2)
    with pytest.raises(Broken, match="Crush"):
        await NetOperations.fire(town)
    assert story == ["Lunch"] and yard.place("Away").tokens == ["operator 1"]
    await Scrapyard.assert_held(car_2)
    assert await NetOperations.fire(town) is not None
    assert story == ["Lunch", "Answer"]
