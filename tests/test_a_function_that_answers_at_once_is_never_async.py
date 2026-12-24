"""A guard, filter, priority, selector, timing, wait or observer answers at once, so an
async one is refused as it is given, whatever its form: a coroutine function, a callable
object whose ``__call__`` is one, either within ``functools.partial``, or an async
generator function or object (``AsyncFunctions``). Before, a callable object whose
``__call__`` is a coroutine function was taken for a plain function: as a guard its
coroutine was truthy, so the guard always said yes.

An async function hidden behind a synchronous wrapper, one made with ``functools.wraps``
or ``functools.lru_cache``, or an object whose ``__call__`` is another object, cannot be
seen until it is called. Its coroutine is closed, so nothing warns it was never awaited,
and it is never an answer: a guard, filter, timing or wait that answers with one fails
with ``TypeError`` saying what happened, and a transition function that returns one, or
a placement function that answers with one, fails its firing as it lands, of kind
``"result"`` as before, saying so."""

import asyncio
import datetime
import functools
import gc
import warnings
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    Clock,
    Filters,
    Guards,
    NetOperations,
    Place,
    Placement,
    Priorities,
    Selectors,
    Timings,
    Transition,
)
from petritype.core.async_functions import AsyncFunctions

NINE = datetime.datetime(2026, 12, 18, 9, tzinfo=datetime.timezone.utc)
HIDDEN = (
    "answered with a coroutine: an async function hidden behind a synchronous wrapper, such as one made with "
    "functools.wraps or functools.lru_cache, or an object whose __call__ is another object. It answers at once and "
    "cannot be async: give it a plain function that returns its answer"
)


class Never:
    """A callable object whose ``__call__`` is a coroutine function answering no."""

    async def __call__(self, *arguments: Any, **keywords: Any) -> bool:
        return False


class Pages:
    """A callable object whose ``__call__`` is an async generator function."""

    async def __call__(self, *arguments: Any, **keywords: Any):
        yield False


async def pages(*arguments: Any, **keywords: Any):
    yield False


ASYNC = {
    "an async callable object": Never(),
    "a partial of an async callable object": functools.partial(Never()),
    "an async generator function": pages,
    "an async generator object": Pages(),
}

MAKERS: dict[str, Callable[[Any], Any]] = {
    "Guards.function": lambda call: Guards.function(call, name="fits"),
    "Filters.function": lambda call: Filters.function(call, name="fits"),
    "Filters.over_all": lambda call: Filters.over_all(call, name="fits"),
    "Priorities.function": lambda call: Priorities.function(call, name="urgency"),
    "Selectors.function": lambda call: Selectors.function(call, name="prefer"),
    "Timings.function": lambda call: Timings.function(call, name="opening"),
    "Timings.wait_function": lambda call: Timings.wait_function(call, name="pause"),
}


def hide(function: Callable[..., Any]) -> Callable[..., Any]:
    """``function`` behind a synchronous wrapper made with ``functools.wraps``."""

    @functools.wraps(function)
    def wrapper(*arguments: Any, **keywords: Any) -> Any:
        return function(*arguments, **keywords)

    return wrapper


class Outer:
    """An object whose ``__call__`` is another object, a callable object whose
    ``__call__`` is a coroutine function."""

    class Inner:
        async def __call__(self, x: int) -> int:
            return x + 1

    __call__ = Inner()


async def no(x: int) -> bool:
    return False


async def opening(start: datetime.datetime) -> datetime.datetime:
    return start


async def pause(start: datetime.datetime, try_number: int) -> datetime.datetime:
    return start


async def plus_one(x: int) -> int:
    return x + 1


def lane(function: Callable[..., Any] = lambda x: x, *, out: Any = int, arc=None, **transition):
    """``In -(Work)-> Out`` with one token, 1, on a clock that stands still."""
    return NetOperations.build([
        Place("In", int, [1]), Place("Out", out),
        Transition("Work", function, inputs=[arc or Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   **transition),
    ], exposed=True, clock=Clock.simulated(NINE))


class NoNeverAwaitedWarning:
    """A block after which no coroutine was left never awaited."""

    def __enter__(self):
        self._catching = warnings.catch_warnings(record=True)
        self.caught = self._catching.__enter__()
        warnings.simplefilter("always")
        return self

    def __exit__(self, *exc: Any) -> None:
        gc.collect()
        self._catching.__exit__(*exc)
        assert not [w for w in self.caught if "never awaited" in str(w.message)], [str(w.message) for w in self.caught]


class TestAnAsyncOneIsRefusedAsItIsGiven:
    @pytest.mark.parametrize("call", list(ASYNC.values()), ids=list(ASYNC))
    @pytest.mark.parametrize("maker", list(MAKERS), ids=list(MAKERS))
    def test_whatever_its_form(self, maker, call):
        assert AsyncFunctions.is_async(call) or AsyncFunctions.is_async_generator(call)
        with pytest.raises(TypeError, match=f"{maker} takes a function that answers at once; an async function"):
            MAKERS[maker](call)

    @pytest.mark.parametrize("call", list(ASYNC.values()), ids=list(ASYNC))
    def test_an_observer_whatever_its_form(self, call):
        with pytest.raises(TypeError, match="so it is a plain function, not the async function"):
            NetOperations.observe(lane(), call)


class TestAnAsyncFunctionHiddenBehindASynchronousWrapper:
    def test_as_a_guard_is_an_error_never_a_yes(self):
        net = lane(guard=Guards.function(hide(no), name="fits"))
        with NoNeverAwaitedWarning():
            with pytest.raises(TypeError, match=f"^the guard of transition 'Work' {HIDDEN}$"):
                asyncio.run(NetOperations.fire(net, "Work"))
        assert net.place("In").tokens == [1] and net.place("Out").tokens == []

    def test_as_a_filter_is_an_error_never_a_yes(self):
        net = lane(arc=Arcs.take("x", "In", filter=Filters.function(hide(no), name="fits")))
        with NoNeverAwaitedWarning():
            with pytest.raises(TypeError, match=f"^the filter 'fits' {HIDDEN}$"):
                asyncio.run(NetOperations.fire(net, "Work"))
        assert net.place("In").tokens == [1] and net.place("Out").tokens == []

    def test_as_a_timing_is_an_error(self):
        net = lane(timing=Timings.function(hide(opening), name="opening"))
        with NoNeverAwaitedWarning():
            with pytest.raises(TypeError, match=f"^the timing of transition 'Work' {HIDDEN}$"):
                asyncio.run(NetOperations.fire(net, "Work"))

    def test_as_a_wait_between_tries_fails_the_firing_with_its_error(self):
        calls: list[int] = []

        def coat(x: int) -> int:
            calls.append(x)
            if len(calls) == 1:
                raise RuntimeError("the first coat did not take")
            return x

        net = lane(coat, tries=2, wait_between_tries=Timings.wait_function(hide(pause), name="pause"))
        with NoNeverAwaitedWarning():
            firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
        assert firing is not None and firing.outcome is not None and not firing.outcome.landed
        error = firing.outcome.error
        assert error is not None and str(error.__cause__) == f"the wait between tries of transition 'Work' {HIDDEN}"
        assert calls == [1] and net.place("In").tokens == [1]

    @pytest.mark.parametrize("function, out", [
        (hide(plus_one), int), (hide(plus_one), Any), (functools.lru_cache(maxsize=None)(plus_one), int),
        (Outer(), int),
    ], ids=[
        "functools.wraps into a place of int", "functools.wraps into a place of Any", "functools.lru_cache",
        "an object whose __call__ is another object",
    ])
    def test_as_a_transition_function_fails_its_firing_as_it_lands_saying_so(self, function, out):
        """At a place of ``Any`` the coroutine landed as a token before. An object
        whose ``__call__`` is another object has no return annotation the library
        reads, so it goes to a place of ``int`` alone."""
        net = lane(function, out=out)
        with NoNeverAwaitedWarning():
            firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        error = firing.outcome.error
        assert error is not None and str(error.__cause__) == (
            "the transition function of transition 'Work' returned a coroutine: an async function hidden behind a "
            "synchronous wrapper, such as one made with functools.wraps or functools.lru_cache, or an object whose "
            "__call__ is another object. Give the transition the async function itself, which runs as a task of the "
            "event loop"
        )
        assert net.place("Out").tokens == [] and net.place("In").tokens == [1]

    def test_as_a_transition_function_its_placement_function_is_not_asked(self):
        asked: list[Any] = []

        def note(value: int) -> Placement:
            asked.append(value)
            return Placement([("y", 1)])

        net = lane(hide(plus_one), placement_function=note)
        with NoNeverAwaitedWarning():
            firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        assert asked == []

    def test_as_a_placement_function_fails_the_firing_as_it_lands_saying_so(self):
        async def route(value: int) -> Placement:
            return Placement([("y", value)])

        net = lane(placement_function=hide(route))
        with NoNeverAwaitedWarning():
            firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        error = firing.outcome.error
        assert error is not None and str(error.__cause__).startswith(
            "the placement function of transition 'Work' answered with a coroutine: an async function "
            "hidden behind a synchronous wrapper"
        )
        assert net.place("Out").tokens == []
