"""A placement function runs with its transition's function, as one seat.

It is asked where the transition function ran, right after it returned without
failing: on its thread, in an async one's task, or on the caller's thread for an
inline one; also when the firing has meanwhile ended, its answer then let go of as
the transition function's result is. Its time counts under the real-time limit and the
deadline on the net's clock, and a slow one is abandoned as a transition function is. What it raises fails the
firing as the transition function raising would, but of kind
``placement_function``, and is tried again where the transition declares tries, the
function asked afresh at each try. It is handed what the transition function
returned and nothing else, reads no net and changes none, and one that asks for
more is refused when the net is built. What it answers, a ``Placement``, is judged
as the firing lands, of kind ``result``, and that is not tried again.

The net is ``Sorting``: ``Sort`` takes a parcel's weight from ``In``, and the
placement function sends it to ``Light`` or ``Heavy``, each of which may get none.
Clocks stand still or read a source of real time moved by hand, and transition
functions wait on events, so no test sleeps."""

import asyncio
import datetime
import functools
import threading
from typing import Any, Callable, Optional, Union

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, DeadlinePassedError, Failed, FunctionStillRunningError, ManualTime, Net,
    NetOperations, NotCarriedError, Place, Placement, PlacementFunction, Placements, ReadOnlyError, TimedOutError,
    Timings, Transition, TransitionFailedError, TryFailed,
)
from petritype.core.firings import Flights
from petritype.core.net_components import NestedNets

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
HOWS = ["inline", "thread", "async"]


class NoRoute(Exception):
    """No place takes the parcel."""


def where() -> tuple[int, Optional[asyncio.Task]]:
    """The thread this runs on, and the task, if any."""
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return threading.get_ident(), task


def route(weight: int) -> Placement:
    """Light under ten, heavy otherwise."""
    return Placement([("light" if weight < 10 else "heavy", weight)])


def weigher(how: str, seen: Optional[list] = None, fails: bool = False) -> Callable[..., Any]:
    """``Sort``'s function, run as ``how`` says: it notes where it ran in ``seen``
    and hands the weight on, or raises ``NoRoute`` when it ``fails``."""
    if how == "async":
        async def weigh_async(parcel: int) -> int:
            if seen is not None:
                seen.append(("function", where()))
            if fails:
                raise NoRoute(f"no route for {parcel}")
            return parcel
        return weigh_async

    def weigh(parcel: int) -> int:
        if seen is not None:
            seen.append(("function", where()))
        if fails:
            raise NoRoute(f"no route for {parcel}")
        return parcel
    return weigh


def sorting(
    function: Callable[..., Any], placement: Union[Callable[..., Any], PlacementFunction, None], *, how: str = "thread",
    clock: Optional[Clock] = None, params: Optional[dict[str, Any]] = None, **transition: Any,
) -> Net:
    """``Sorting``: ``Sort`` takes one weight, 7, from ``In`` and gives it to
    ``Light`` or ``Heavy`` as ``placement`` says; its transition function inline
    when ``how`` says so. On a clock that stands still at nine unless given, with
    ``params``. Its events are kept."""
    return NetOperations.build([
        Place("In", int, [7]), Place("Light", int), Place("Heavy", int),
        Transition(
            "Sort", function, placement_function=placement, inline=how == "inline",
            inputs=[Arcs.take("parcel", "In")],
            outputs=[
                Arcs.output("light", "Light", at_least=0, at_most=1),
                Arcs.output("heavy", "Heavy", at_least=0, at_most=1),
            ],
            **transition,
        ),
    ], clock=clock or Clock.simulated(NINE), params=params or {}, record_events=True, exposed=True)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


def failures(net: Net) -> list[tuple[str, str, str]]:
    """Each ``TryFailed`` and ``Failed`` told, with its kind and error."""
    return [
        (type(event).__name__, event.kind, event.error)
        for event in net.drain_events() if isinstance(event, (TryFailed, Failed))
    ]


# --- where it is asked ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_it_is_asked_where_the_transition_function_ran_right_after_it_returned(how: str):
    seen: list = []

    def placement(weight: int) -> Placement:
        seen.append(("placement", where()))
        return route(weight)

    net = sorting(weigher(how, seen), placement, how=how)

    async def go():
        caller = where()
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(first, function_at), (second, placement_at)] = seen
        assert (first, second) == ("function", "placement")
        assert placement_at == function_at, "on the transition function's thread and in its task"
        if how == "inline":
            assert function_at == caller
        elif how == "thread":
            assert function_at[0] != caller[0]
        else:
            assert function_at[1] is not None and function_at[1] is not caller[1]
        assert tokens(net, "Light") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("how", HOWS)
def test_it_is_not_asked_when_the_transition_function_fails(how: str):
    seen: list = []

    def noted(weight: int) -> Placement:
        seen.append(weight)
        return route(weight)

    net = sorting(weigher(how, fails=True), noted, how=how)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "transition_function"
        assert seen == []

    asyncio.run(go())


@pytest.mark.parametrize("ends", ["timed_out", "cancelled"])
def test_it_is_asked_when_the_transition_function_returns_after_its_firing_ended_and_its_answer_is_let_go_of(ends: str):
    source = ManualTime(NINE)
    begun, release = threading.Event(), threading.Event()
    seen: list = []

    def weigh(parcel: int) -> int:
        begun.set()
        assert release.wait(5), "the test never released the transition function"
        seen.append(("function", where()))
        return parcel

    def placement(weight: int) -> Placement:
        seen.append(("placement", where()))
        return route(weight)

    net = sorting(weigh, placement, clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
        if ends == "timed_out":
            source.move_on(2 * SECOND)
            await NetOperations.catch_up(net)
        else:
            await NetOperations.cancel_in_flight(net)
        assert firing.outcome is not None and firing.outcome.kind == ends
        [record] = AbandonedFunctions.of(net)
        release.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)
        assert [who for who, _ in seen] == ["function", "placement"]
        assert seen[0][1] == seen[1][1], "on the transition function's own thread"
        assert tokens(net, "Light") == [] and tokens(net, "In") == [7], "its answer went nowhere"

    asyncio.run(go())


# --- its time counts under the real-time limit -----------------------------------------------------------------


def test_its_time_counts_under_the_real_time_limit_of_an_inline_transition_function():
    source = ManualTime(NINE)

    def slow(weight: int) -> Placement:
        source.move_on(2 * SECOND)
        return route(weight)

    net = sorting(weigher("inline"), slow, how="inline", clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, TimedOutError) and not cause.abandoned
        assert str(cause).endswith(": it ended late, and its result is refused")
        assert tokens(net, "Light") == [] and tokens(net, "In") == [7]

    asyncio.run(go())


def test_a_slow_one_on_a_thread_times_its_firing_out_and_is_abandoned_as_a_transition_function_is():
    source = ManualTime(NINE)
    entered, release = threading.Event(), threading.Event()

    def slow(weight: int) -> Placement:
        source.move_on(2 * SECOND)
        entered.set()
        assert release.wait(5), "the test never released the placement function"
        return route(weight)

    net = sorting(weigher("thread"), slow, clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        assert await asyncio.to_thread(entered.wait, 5), "the placement function was asked in flight"
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, TimedOutError) and cause.abandoned
        [record] = AbandonedFunctions.of(net)
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Sort")
        release.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)
        assert AbandonedFunctions.of(net) == ()
        assert tokens(net, "Light") == [] and tokens(net, "In") == [7], "its late answer went nowhere"

    asyncio.run(go())


def test_one_still_running_when_the_clock_reads_its_firing_s_deadline_fails_the_firing_as_past_it():
    """On a thread and on a clock that stands still, the holder moves the clock to the
    deadline while the placement function runs (``rules/time.md`` 17)."""
    entered, release = threading.Event(), threading.Event()

    def slow(weight: int) -> Placement:
        entered.set()
        assert release.wait(5), "the test never released the placement function"
        return route(weight)

    seen: list = []
    net = sorting(weigher("thread", seen), slow, net_time_deadline=Timings.after(5 * SECOND))

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        assert await asyncio.to_thread(entered.wait, 5), "the placement function was asked in flight"
        assert [name for name, _where in seen] == ["function"], "the transition function has returned"
        assert NetOperations.advance(net) == NINE + 5 * SECOND, "the deadline is what is due"
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned
        assert tokens(net, "In") == [7], "the token is back"
        [record] = AbandonedFunctions.of(net)
        release.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)
        assert AbandonedFunctions.of(net) == ()
        assert tokens(net, "Light") == [] and tokens(net, "In") == [7], "its late answer went nowhere"

    asyncio.run(go())


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("limit, kind", [
    ({"real_time_limit": 1.0}, "timed_out"), ({"net_time_deadline": Timings.after(SECOND)}, "deadline_passed"),
])
@pytest.mark.parametrize("together, late", [(1200, True), (800, False)])
def test_its_time_is_added_to_the_transition_function_s_under_either_limit(how: str, limit, kind: str, together: int, late: bool):
    """Each takes half of ``together``, in milliseconds, under a limit of a second:
    neither passes it alone."""
    source = ManualTime(NINE)
    half = datetime.timedelta(milliseconds=together / 2)

    def takes_its_time(parcel: int) -> int:
        source.move_on(half)
        return parcel

    async def takes_its_time_async(parcel: int) -> int:
        return takes_its_time(parcel)

    def slow(weight: int) -> Placement:
        source.move_on(half)
        return route(weight)

    net = sorting(
        takes_its_time_async if how == "async" else takes_its_time, slow, how=how,
        clock=Clock.simulated(NINE, rate=1, source=source), **limit,
    )
    firing = asyncio.run(NetOperations.fire(net, "Sort", wait=True))
    assert firing is not None and firing.outcome is not None
    assert firing.outcome.kind == (kind if late else None)
    assert (tokens(net, "In"), tokens(net, "Light")) == (([7], []) if late else ([], [7]))


# --- its failure is the transition function's --------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_what_it_raises_fails_the_firing_as_the_transition_function_raising_would(how: str):
    def no_route(weight: int) -> Placement:
        raise NoRoute(f"no route for {weight}")

    placing = sorting(weigher(how), no_route, how=how)
    raising = sorting(weigher(how, fails=True), route, how=how)

    async def go():
        for net, kind in ((placing, "placement_function"), (raising, "transition_function")):
            firing = await NetOperations.fire(net, "Sort", wait=True)
            assert firing is not None and firing.outcome is not None and firing.outcome.kind == kind
            error = firing.outcome.error
            assert isinstance(error, TransitionFailedError) and isinstance(error.__cause__, NoRoute)
            assert tokens(net, "In") == [7] and tokens(net, "Light") == []
            assert failures(net) == [("Failed", kind, "NoRoute: no route for 7")], "a kind of its own"

    asyncio.run(go())


def test_a_failing_one_is_tried_again_where_tries_are_declared_and_asked_afresh_at_each_try():
    calls = {"function": 0, "placement": 0}

    def weigh(parcel: int) -> int:
        calls["function"] += 1
        return parcel

    def placement(weight: int) -> Placement:
        calls["placement"] += 1
        if calls["placement"] < 3:
            raise NoRoute(f"no route, try {calls['placement']}")
        return route(weight)

    net = sorting(weigh, placement, how="inline", tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None and firing.between_tries and firing.try_number == 1
        for _ in range(2):
            NetOperations.advance(net)
            await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 3
        assert calls == {"function": 3, "placement": 3}
        assert failures(net) == [
            ("TryFailed", "placement_function", "NoRoute: no route, try 1"),
            ("TryFailed", "placement_function", "NoRoute: no route, try 2"),
        ]
        assert tokens(net, "Light") == [7] and tokens(net, "In") == []

    asyncio.run(go())


def test_one_that_raises_past_the_real_time_limit_of_an_inline_transition_function_times_its_firing_out_with_its_error():
    """The limit is told, as for a transition function that raised late, and
    what the placement function raised is the cause of the ``TimedOutError``
    itself."""
    source = ManualTime(NINE)

    def late(weight: int) -> Placement:
        source.move_on(2 * SECOND)
        raise NoRoute(f"no route for {weight}")

    net = sorting(weigher("inline"), late, how="inline", clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, TimedOutError) and isinstance(cause.__cause__, NoRoute)
        assert tokens(net, "In") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("fails, kind", [("function", "transition_function"), ("placement", "placement_function")])
def test_a_firing_let_go_of_after_its_function_failed_fails_of_that_functions_kind(fails: str, kind: str):
    """A run that is cancelled lets go of each firing it has not landed (``Flights.drop``):
    one whose transition function or placement function had already failed fails as it
    would have landed, of that function's kind, with what it raised."""

    def no_route(weight: int) -> Placement:
        raise NoRoute(f"no route for {weight}")

    net = sorting(weigher("thread", fails=fails == "function"), no_route if fails == "placement" else route)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        await asyncio.wait_for(NetOperations.until_returned(net), 5)
        flight = firing._flight
        assert flight is not None and firing.outcome is None, "returned, and not landed"
        Flights.drop(flight)
        assert firing.outcome is not None and firing.outcome.kind == kind
        assert firing.outcome.error is not None and isinstance(firing.outcome.error.__cause__, NoRoute)
        assert failures(net) == [("Failed", kind, "NoRoute: no route for 7")]
        assert tokens(net, "In") == [7]

    asyncio.run(go())


# --- it is handed the result alone, and reads and changes no net -------------------------------------------------


def test_it_is_handed_what_the_transition_function_returned_and_nothing_else():
    returned = (7, "fragile")
    handed: list = []

    def weigh(parcel: int) -> tuple[int, str]:
        return returned

    def placement(*arguments: Any, **keywords: Any) -> Placement:
        handed.append((arguments, keywords))
        return route(arguments[0][0])

    net = sorting(weigh, Placements.function(lambda result: placement(result), name="placement"))

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(arguments, keywords)] = handed
        assert keywords == {} and len(arguments) == 1 and arguments[0] is returned

    asyncio.run(go())


class Unreadable:
    """A callable whose arguments cannot be read."""

    __signature__ = "none to read"

    def __call__(self, weight: int) -> Placement:
        return route(weight)


REFUSED: dict[str, tuple[PlacementFunction, str]] = {
    "a second argument": (
        Placements.function(lambda weight, firing: route(weight), name="with_firing"),
        "asks for 'firing' as well as what the transition function returned",
    ),
    "a second argument with a default": (
        Placements.function(lambda weight, limit=10: route(weight), name="with_a_limit"),
        "asks for 'limit' as well as what the transition function returned",
    ),
    "keywords beside": (
        Placements.function(lambda weight, **more: route(weight), name="with_more"),
        "asks for 'more' as well as what the transition function returned",
    ),
    "no argument": (Placements.function(lambda: Placement([]), name="with_nothing"), "has no argument"),
    "an argument by keyword alone": (
        Placements.function(lambda *, weight: route(weight), name="by_keyword"),
        "has the argument 'weight', which is given by keyword alone",
    ),
    "any number of arguments": (
        Placements.function(lambda *weights: route(weights[0]), name="any_number"),
        "has the argument 'weights', which gathers any number of arguments",
    ),
    "arguments that cannot be read": (
        Placements.function(Unreadable(), name="unreadable"), "has arguments that cannot be read",
    ),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_one_that_asks_for_more_than_the_result_is_refused_when_the_net_is_built(case: str):
    placement, said = REFUSED[case]
    with pytest.raises(TypeError) as raised:
        sorting(weigher("thread"), placement, params={"limit": 10})
    message = str(raised.value)
    assert message.startswith(f"the placement function of transition 'Sort', {placement.function!r}, ")
    assert said in message
    assert message.endswith(
        "a placement function is handed what the transition function returned and nothing else, as its one argument, by "
        "position: have the transition function return what the routing needs"
    )


async def route_later(weight: int) -> Placement:
    return route(weight)


async def routes_one_by_one(weight: int):
    yield route(weight)


class RouterLater:
    async def route(self, weight: int) -> Placement:
        return route(weight)

    async def __call__(self, weight: int) -> Placement:
        return route(weight)


@pytest.mark.parametrize("how", ["thread", "inline", "async"])
@pytest.mark.parametrize("placement, name", [
    (route_later, "route_later"), (routes_one_by_one, "routes_one_by_one"), (RouterLater().route, "route"),
    (Placements.function(RouterLater(), name="router_later"), "router_later"),
    (Placements.function(functools.partial(route_later), name="route_later_partly"), "route_later_partly"),
], ids=["an async function", "an async generator", "an async bound method", "an async callable object", "an async partial"])
def test_an_async_one_is_refused_when_the_net_is_built(placement: Callable[..., Any], name: str, how: str):
    with pytest.raises(TypeError) as raised:
        sorting(weigher(how), placement)
    assert str(raised.value) == (
        f"the placement function of transition 'Sort', {name!r}, is async: a placement function answers at once, and an "
        "async function cannot answer it. Await what the routing needs in the transition function, and have that "
        "return it"
    )


class Router:
    def route(self, weight: int) -> Placement:
        return route(weight)

    def __call__(self, weight: int) -> Placement:
        return route(weight)


def by_threshold(threshold: int, weight: int) -> Placement:
    return Placement([("light" if weight < threshold else "heavy", weight)])


def positional_only(weight: int, /) -> Placement:
    return route(weight)


@pytest.mark.parametrize("placement", [
    route, positional_only, Placements.function(lambda weight=0: route(weight), name="with_a_default"),
    Router().route, Placements.function(Router(), name="router"),
    Placements.function(functools.partial(by_threshold, 10), name="by_threshold_of_ten"),
], ids=["a function", "positional alone", "a default", "a bound method", "a callable object", "a partial"])
def test_one_argument_given_by_position_is_what_it_takes(placement: Union[Callable[..., Any], PlacementFunction]):
    net = sorting(weigher("thread"), placement)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert tokens(net, "Light") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("catches", [False, True])
@pytest.mark.parametrize("reads", ["its own net", "a net no place holds", "a net the transition function returned"])
@pytest.mark.parametrize("how", HOWS)
def test_it_reads_no_net(how: str, reads: str, catches: bool):
    crate = NetOperations.build([Place("Crate", int, [1])], exposed=True)
    nets: dict[str, Net] = {}

    async def weigh_async(parcel: int) -> tuple[int, Net]:
        return parcel, crate

    def weigh(parcel: int) -> tuple[int, Net]:
        return parcel, crate

    def placement(result: tuple[int, Net]) -> Placement:
        weight, returned = result
        target = {"its own net": nets.get("own"), "a net no place holds": crate, "a net the transition function returned": returned}
        net = target[reads]
        assert net is not None
        try:
            net.place("Crate" if net is crate else "In")
        except NotCarriedError:
            if not catches:
                raise
        return route(weight)

    net = sorting(weigh_async if how == "async" else weigh, placement, how=how)
    nets["own"] = net

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "placement_function"
        refusal = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(refusal, NotCarriedError)
        assert refusal.asked == "the placement function of transition 'Sort'"
        assert str(refusal).endswith(
            "asked for it, and a placement function is handed what the transition function returned and nothing else: "
            "it reads no net and changes none. Read or change a net in the transition function, through what it is "
            "handed, and return what the routing needs."
        )
        assert tokens(net, "In") == [7] and tokens(net, "Light") == []

    asyncio.run(go())


@pytest.mark.parametrize("catches", [False, True])
@pytest.mark.parametrize("how", HOWS)
def test_it_changes_no_net(how: str, catches: bool):
    crate = NetOperations.build([Place("Crate", int, [1])], exposed=True)

    def placement(weight: int) -> Placement:
        try:
            NestedNets.put(crate, "Crate", [2])
        except ReadOnlyError:
            if not catches:
                raise
        return route(weight)

    net = sorting(weigher(how), placement, how=how)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "placement_function"
        refusal = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(refusal, ReadOnlyError)
        assert refusal.asked == "the placement function of transition 'Sort'"
        assert "it reads no net and changes none" in str(refusal)
        assert tokens(crate, "Crate") == [1]
        assert tokens(net, "In") == [7] and tokens(net, "Light") == []

    asyncio.run(go())


# --- what it answers is judged as the firing lands ---------------------------------------------------------------


ANSWERS: dict[str, tuple[Callable[[int], Any], type, str]] = {
    "a place that is no output": (
        lambda weight: Placement([("nowhere", weight)]), ValueError,
        "transition 'Sort': pair 0 of its placement names 'nowhere', which is not an output arc of the transition",
    ),
    "a wrong count": (
        lambda weight: Placement([("light", weight), ("light", weight)]), ValueError, "output arc 'light'",
    ),
    "no Placement": (
        lambda weight: {"light": weight}, TypeError,
        "the placement function of transition 'Sort', 'placement', answered with dict; it answers a Placement, an "
        "ordered list of output arc names and tokens: return Placement([(\"arc\", token), ...])",
    ),
}


@pytest.mark.parametrize("answer", list(ANSWERS))
def test_what_it_answers_is_judged_as_the_firing_lands_and_not_tried_again(answer: str):
    answers, error, said = ANSWERS[answer]
    seen: list = []

    def placement(weight: int) -> Any:
        seen.append(where())
        return answers(weight)

    net = sorting(weigher("thread", seen=[]), placement, tries=3)

    async def go():
        caller = where()
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, error) and said in str(cause)
        [asked_at] = seen
        assert asked_at[0] != caller[0], "asked in flight, on the transition function's thread; judged as the firing lands"
        assert [(kind, what) for kind, what, _ in failures(net)] == [("Failed", "result")], "not tried again"
        assert tokens(net, "In") == [7] and tokens(net, "Light") == [] and tokens(net, "Heavy") == []

    asyncio.run(go())
