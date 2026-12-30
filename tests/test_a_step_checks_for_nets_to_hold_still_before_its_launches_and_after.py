"""A step, a round of a run and a fire with no transition named check for nets to hold
still twice, before the first launch and after the last (``rules/nets-inside-nets.md``
21). What a limit ends, without an error, checks both times; what ends in a failure checks
only the first time. A fire by name checks never.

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
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Clock, ExecutionMode, Filters, Guards, Launched, ManualTime, NestedNets, Net, NetOperations, Place,
    Priorities, Results, RunContext, Runner, Selectors, ThreadUnavailableError, Timings, TooManyFiringsError, Transition,
    TransitionStatuses,
)
from petritype.core.binding_functions import Candidates
from petritype.core.firings import Launching
from petritype.core.net_components import Firable
from tests.scrapyard import Car, Scrapyard, lunch, tow, weigh

pytestmark = pytest.mark.asyncio

MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
HOW = pytest.mark.parametrize("how", ["step", "fire"])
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
    done by then, and what the run raised."""

    held: Optional[str]
    story: list[str]
    raised: Optional[BaseException]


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
    try:
        await Runner.run(RunContext(net=yard, mode=mode, error_after_n_firings=fails_after), **limits)
    except (Exception, SystemExit) as error:
        raised = error
    await looking
    [(held, story)] = seen
    return Ran(held, story, raised)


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


@pytest.mark.parametrize("minutes, held", [(1, None), (2, "Crush"), (3, "Crush")])
async def test_a_timed_transition_holds_nothing_while_one_due_earlier_is_firable(minutes: int, held: Optional[str]):
    """``Crush`` is due at 9:02, and the clock reads 9:02. ``Wash``, due at 9:01, 9:02 or
    9:03, waits for a van that ``Look``, reserved, reads: due earlier, it is ahead of
    ``Crush``, which holds nothing, as the step finds before ``Weigh`` launches and after."""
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
    await NetOperations.step(yard)
    assert story == ["Weigh, truck 1"]
    assert Scrapyard.held(car_2) == held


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


ASKED = pytest.mark.parametrize("kind", ["guard", "filter", "binding function", "priority"])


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


@ASKED
async def test_a_function_that_fails_in_the_check_after_the_last_launch_leaves_the_holds_and_the_next_step_raises(kind: str):
    """The step has launched all it could, and ends without an error: the holds stay as
    they were at its first offer."""
    car_2, story = one_car()
    asked: list[str] = []
    yard = Scrapyard.build([car_2], *lunch(story), operators=1, declared=asking(kind, asked))
    NestedNets.put(yard, "Operators", ["bad operator"])
    await Scrapyard.busy(car_2)
    assert [firing.transition for firing in await NetOperations.step(yard)] == ["Lunch"]
    assert Scrapyard.held(car_2) == "Crush"
    with pytest.raises(Broken):
        await NetOperations.step(yard)
    assert Scrapyard.held(car_2) == "Crush"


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
