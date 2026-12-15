"""An output distribution function runs with its transition's body, as one seat.

It is asked where the body ran, right after the body returned without failing: on
the body's thread, in an async body's task, or on the caller's thread for an inline
body; also when the firing has meanwhile ended, its answer then let go of as the
body's result is. Its time counts under the real-time limit, and a slow one is
abandoned as a body is. What it raises fails the firing as the body raising would,
of kind ``body``, and is tried again where the transition declares tries, the
function asked afresh at each try. It is handed what the body returned and nothing
else, reads no net and changes none, and one that asks for more is refused when the
net is built. What it answers is judged as the firing lands, of kind ``result``, and
that is not tried again.

The net is ``Sorting``: ``Sort`` takes a parcel's weight from ``In``, and the
distribution function sends it to ``Light`` or ``Heavy``, each of which may get none.
Clocks stand still or read a source of real time moved by hand, and bodies wait on
events, so no test sleeps."""

import asyncio
import datetime
import functools
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, Failed, FunctionStillRunningError, ManualTime, Net, NetOperations,
    NotCarriedError, Place, ReadOnlyError, Results, TimedOutError, Transition, TransitionFailedError, TryFailed,
)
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


def route(weight: int) -> Results:
    """Light under ten, heavy otherwise."""
    return Results(light=weight) if weight < 10 else Results(heavy=weight)


def weigher(how: str, seen: Optional[list] = None, fails: bool = False) -> Callable[..., Any]:
    """``Sort``'s body, run as ``how`` says: it notes where it ran in ``seen`` and
    hands the weight on, or raises ``NoRoute`` when it ``fails``."""
    if how == "async":
        async def weigh_async(parcel: int) -> int:
            if seen is not None:
                seen.append(("body", where()))
            if fails:
                raise NoRoute(f"no route for {parcel}")
            return parcel
        return weigh_async

    def weigh(parcel: int) -> int:
        if seen is not None:
            seen.append(("body", where()))
        if fails:
            raise NoRoute(f"no route for {parcel}")
        return parcel
    return weigh


def sorting(
    body: Callable[..., Any], distribution: Optional[Callable[..., Any]], *, how: str = "thread",
    clock: Optional[Clock] = None, params: Optional[dict[str, Any]] = None, **transition: Any,
) -> Net:
    """``Sorting``: ``Sort`` takes one weight, 7, from ``In`` and gives it to
    ``Light`` or ``Heavy`` as ``distribution`` says; its body inline when ``how``
    says so. On a clock that stands still at nine unless given, with ``params``. Its
    events are kept."""
    return NetOperations.build([
        Place("In", int, [7]), Place("Light", int), Place("Heavy", int),
        Transition(
            "Sort", body, output_distribution_function=distribution, inline=how == "inline",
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
def test_it_is_asked_where_the_body_ran_right_after_it_returned(how: str):
    seen: list = []

    def distribution(weight: int) -> Results:
        seen.append(("distribution", where()))
        return route(weight)

    net = sorting(weigher(how, seen), distribution, how=how)

    async def go():
        caller = where()
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(first, body_at), (second, distribution_at)] = seen
        assert (first, second) == ("body", "distribution")
        assert distribution_at == body_at, "on the body's thread and in its task"
        if how == "inline":
            assert body_at == caller
        elif how == "thread":
            assert body_at[0] != caller[0]
        else:
            assert body_at[1] is not None and body_at[1] is not caller[1]
        assert tokens(net, "Light") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("how", HOWS)
def test_it_is_not_asked_when_the_body_fails(how: str):
    seen: list = []
    net = sorting(weigher(how, fails=True), lambda weight: seen.append(weight) or route(weight), how=how)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
        assert seen == []

    asyncio.run(go())


@pytest.mark.parametrize("ends", ["timed_out", "cancelled"])
def test_it_is_asked_when_the_body_returns_after_its_firing_ended_and_its_answer_is_let_go_of(ends: str):
    source = ManualTime(NINE)
    begun, release = threading.Event(), threading.Event()
    seen: list = []

    def weigh(parcel: int) -> int:
        begun.set()
        assert release.wait(5), "the test never released the body"
        seen.append(("body", where()))
        return parcel

    def distribution(weight: int) -> Results:
        seen.append(("distribution", where()))
        return route(weight)

    net = sorting(weigh, distribution, clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        assert await asyncio.to_thread(begun.wait, 5), "the body began"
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
        assert [who for who, _ in seen] == ["body", "distribution"]
        assert seen[0][1] == seen[1][1], "on the body's own thread"
        assert tokens(net, "Light") == [] and tokens(net, "In") == [7], "its answer went nowhere"

    asyncio.run(go())


# --- its time counts under the real-time limit -----------------------------------------------------------------


def test_its_time_counts_under_the_real_time_limit_of_an_inline_body():
    source = ManualTime(NINE)

    def slow(weight: int) -> Results:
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


def test_a_slow_one_on_a_thread_times_its_firing_out_and_is_abandoned_as_a_body_is():
    source = ManualTime(NINE)
    entered, release = threading.Event(), threading.Event()

    def slow(weight: int) -> Results:
        source.move_on(2 * SECOND)
        entered.set()
        assert release.wait(5), "the test never released the distribution function"
        return route(weight)

    net = sorting(weigher("thread"), slow, clock=Clock.simulated(NINE, source=source), real_time_limit=1.0)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None
        assert await asyncio.to_thread(entered.wait, 5), "the distribution function was asked in flight"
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


# --- its failure is the body's -----------------------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_what_it_raises_fails_the_firing_as_the_body_raising_would(how: str):
    def no_route(weight: int) -> Results:
        raise NoRoute(f"no route for {weight}")

    distributed = sorting(weigher(how), no_route, how=how)
    raising = sorting(weigher(how, fails=True), route, how=how)

    async def go():
        for net in (distributed, raising):
            firing = await NetOperations.fire(net, "Sort", wait=True)
            assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
            error = firing.outcome.error
            assert isinstance(error, TransitionFailedError) and isinstance(error.__cause__, NoRoute)
            assert tokens(net, "In") == [7] and tokens(net, "Light") == []
        assert failures(distributed) == failures(raising) == [("Failed", "body", "NoRoute: no route for 7")]

    asyncio.run(go())


def test_a_failing_one_is_tried_again_where_tries_are_declared_and_asked_afresh_at_each_try():
    calls = {"body": 0, "distribution": 0}

    def weigh(parcel: int) -> int:
        calls["body"] += 1
        return parcel

    def distribution(weight: int) -> Results:
        calls["distribution"] += 1
        if calls["distribution"] < 3:
            raise NoRoute(f"no route, try {calls['distribution']}")
        return route(weight)

    net = sorting(weigh, distribution, how="inline", tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Sort")
        assert firing is not None and firing.between_tries and firing.try_number == 1
        for _ in range(2):
            NetOperations.advance(net)
            await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 3
        assert calls == {"body": 3, "distribution": 3}
        assert failures(net) == [
            ("TryFailed", "body", "NoRoute: no route, try 1"), ("TryFailed", "body", "NoRoute: no route, try 2"),
        ]
        assert tokens(net, "Light") == [7] and tokens(net, "In") == []

    asyncio.run(go())


# --- it is handed the result alone, and reads and changes no net -------------------------------------------------


def test_it_is_handed_what_the_body_returned_and_nothing_else():
    returned = (7, "fragile")
    handed: list = []

    def weigh(parcel: int) -> tuple[int, str]:
        return returned

    def distribution(*arguments: Any, **keywords: Any) -> Results:
        handed.append((arguments, keywords))
        return route(arguments[0][0])

    net = sorting(weigh, lambda result: distribution(result))

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(arguments, keywords)] = handed
        assert keywords == {} and len(arguments) == 1 and arguments[0] is returned

    asyncio.run(go())


class Unreadable:
    """A callable whose arguments cannot be read."""

    __signature__ = "none to read"

    def __call__(self, weight: int) -> Results:
        return route(weight)


REFUSED: dict[str, tuple[Callable[..., Any], str]] = {
    "a second argument": (lambda weight, firing: route(weight), "asks for 'firing' as well as what the body returned"),
    "a second argument with a default": (
        lambda weight, limit=10: route(weight), "asks for 'limit' as well as what the body returned",
    ),
    "keywords beside": (lambda weight, **more: route(weight), "asks for 'more' as well as what the body returned"),
    "no argument": (lambda: Results(), "has no argument"),
    "an argument by keyword alone": (
        lambda *, weight: route(weight), "has the argument 'weight', which is given by keyword alone",
    ),
    "any number of arguments": (
        lambda *weights: route(weights[0]), "has the argument 'weights', which gathers any number of arguments",
    ),
    "arguments that cannot be read": (Unreadable(), "has arguments that cannot be read"),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_one_that_asks_for_more_than_the_result_is_refused_when_the_net_is_built(case: str):
    distribution, said = REFUSED[case]
    with pytest.raises(TypeError) as raised:
        sorting(weigher("thread"), distribution, params={"limit": 10})
    message = str(raised.value)
    assert message.startswith("the output distribution function of transition 'Sort', ")
    assert said in message
    assert message.endswith(
        "an output distribution function is handed what the body returned and nothing else, as its one argument, "
        "by position: have the body return what the routing needs"
    )


async def route_later(weight: int) -> Results:
    return route(weight)


async def routes_one_by_one(weight: int):
    yield route(weight)


class RouterLater:
    async def route(self, weight: int) -> Results:
        return route(weight)

    async def __call__(self, weight: int) -> Results:
        return route(weight)


@pytest.mark.parametrize("how", ["thread", "inline", "async"])
@pytest.mark.parametrize("distribution", [
    route_later, routes_one_by_one, RouterLater().route, RouterLater(), functools.partial(route_later),
], ids=["an async function", "an async generator", "an async bound method", "an async callable object", "an async partial"])
def test_an_async_one_is_refused_when_the_net_is_built(distribution: Callable[..., Any], how: str):
    with pytest.raises(TypeError) as raised:
        sorting(weigher(how), distribution)
    message = str(raised.value)
    assert message.startswith("the output distribution function of transition 'Sort', ")
    assert message.endswith(
        " is async: an output distribution function answers at once, and an async function cannot answer it. "
        "Await what the routing needs in the body, and have the body return it"
    )


class Router:
    def route(self, weight: int) -> Results:
        return route(weight)

    def __call__(self, weight: int) -> Results:
        return route(weight)


def by_threshold(threshold: int, weight: int) -> Results:
    return Results(light=weight) if weight < threshold else Results(heavy=weight)


def positional_only(weight: int, /) -> Results:
    return route(weight)


@pytest.mark.parametrize("distribution", [
    route, positional_only, lambda weight=0: route(weight), Router().route, Router(), functools.partial(by_threshold, 10),
], ids=["a function", "positional alone", "a default", "a bound method", "a callable object", "a partial"])
def test_one_argument_given_by_position_is_what_it_takes(distribution: Callable[..., Any]):
    net = sorting(weigher("thread"), distribution)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert tokens(net, "Light") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("catches", [False, True])
@pytest.mark.parametrize("reads", ["its own net", "a net no place holds", "a net the body returned"])
@pytest.mark.parametrize("how", HOWS)
def test_it_reads_no_net(how: str, reads: str, catches: bool):
    crate = NetOperations.build([Place("Crate", int, [1])], exposed=True)
    nets: dict[str, Net] = {}

    async def weigh_async(parcel: int) -> tuple[int, Net]:
        return parcel, crate

    def weigh(parcel: int) -> tuple[int, Net]:
        return parcel, crate

    def distribution(result: tuple[int, Net]) -> Results:
        weight, returned = result
        target = {"its own net": nets.get("own"), "a net no place holds": crate, "a net the body returned": returned}
        net = target[reads]
        assert net is not None
        try:
            net.place("Crate" if net is crate else "In")
        except NotCarriedError:
            if not catches:
                raise
        return route(weight)

    net = sorting(weigh_async if how == "async" else weigh, distribution, how=how)
    nets["own"] = net

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
        refusal = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(refusal, NotCarriedError)
        assert refusal.asked == "the output distribution function of transition 'Sort'"
        assert str(refusal).endswith(
            "asked for it, and an output distribution function is handed what the body returned and nothing else: "
            "it reads no net and changes none. Read or change a net in the body, through what it is handed, and "
            "return what the routing needs."
        )
        assert tokens(net, "In") == [7] and tokens(net, "Light") == []

    asyncio.run(go())


@pytest.mark.parametrize("catches", [False, True])
@pytest.mark.parametrize("how", HOWS)
def test_it_changes_no_net(how: str, catches: bool):
    crate = NetOperations.build([Place("Crate", int, [1])], exposed=True)

    def distribution(weight: int) -> Results:
        try:
            NestedNets.put(crate, "Crate", [2])
        except ReadOnlyError:
            if not catches:
                raise
        return route(weight)

    net = sorting(weigher(how), distribution, how=how)

    async def go():
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
        refusal = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(refusal, ReadOnlyError)
        assert refusal.asked == "the output distribution function of transition 'Sort'"
        assert "it reads no net and changes none" in str(refusal)
        assert tokens(crate, "Crate") == [1]
        assert tokens(net, "In") == [7] and tokens(net, "Light") == []

    asyncio.run(go())


# --- what it answers is judged as the firing lands ---------------------------------------------------------------


ANSWERS: dict[str, tuple[Callable[[int], Any], type, str]] = {
    "a place that is no output": (
        lambda weight: Results(nowhere=weight), ValueError, "the result names 'nowhere', which is not an output arc",
    ),
    "a wrong count": (lambda weight: Results(light=[weight, weight]), ValueError, "output arc 'light'"),
    "no Results": (
        lambda weight: {"light": weight}, TypeError,
        "answered with dict; it answers by output arc name: return Results(arc=value, ...)",
    ),
}


@pytest.mark.parametrize("answer", list(ANSWERS))
def test_what_it_answers_is_judged_as_the_firing_lands_and_not_tried_again(answer: str):
    answers, error, said = ANSWERS[answer]
    seen: list = []

    def distribution(weight: int) -> Any:
        seen.append(where())
        return answers(weight)

    net = sorting(weigher("thread", seen=[]), distribution, tries=3)

    async def go():
        caller = where()
        firing = await NetOperations.fire(net, "Sort", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, error) and said in str(cause)
        [asked_at] = seen
        assert asked_at[0] != caller[0], "asked in flight, on the body's thread; judged as the firing lands"
        assert [(kind, what) for kind, what, _ in failures(net)] == [("Failed", "result")], "not tried again"
        assert tokens(net, "In") == [7] and tokens(net, "Light") == [] and tokens(net, "Heavy") == []

    asyncio.run(go())
