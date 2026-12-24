"""Whether a function the library is given is async, and what to say of an awaitable a
function that looked synchronous answered with."""

import functools
import inspect
from typing import Any, Callable, Optional


class AsyncFunctions:
    """Whether a function is async: a coroutine function, or a callable object whose
    ``__call__`` is one, as its class answers for it, either of them alone or within any
    nesting of ``functools.partial``; likewise an async generator function. A transition
    function may be async and runs as a task of the event loop running at its launch; a
    guard, filter, priority, selector, timing, wait, placement function or
    observer answers at once, so one that is async is refused as it is given, a
    placement function when its net is built.

    A synchronous wrapper around an async function, one made with ``functools.wraps`` or
    ``functools.lru_cache``, or an object whose ``__call__`` is another object, cannot be
    seen until it is called: what it answers is then a coroutine (``hidden``)."""

    @staticmethod
    def is_async(function: Callable) -> bool:
        """Whether a call of ``function`` gives a coroutine to run, not a value."""
        wrapped = AsyncFunctions._within_partials(function)
        return inspect.iscoroutinefunction(wrapped) or inspect.iscoroutinefunction(type(wrapped).__call__)

    @staticmethod
    def is_async_generator(function: Callable) -> bool:
        """Whether a call of ``function`` gives an async generator."""
        wrapped = AsyncFunctions._within_partials(function)
        return inspect.isasyncgenfunction(wrapped) or inspect.isasyncgenfunction(type(wrapped).__call__)

    @staticmethod
    def hidden(answer: Any) -> Optional[str]:
        """``None`` for an answer that is no awaitable. For one that is, what it is, in
        words that fit after "answered with" or "returned": a coroutine is closed here,
        so that nothing warns it was never awaited."""
        if not inspect.isawaitable(answer):
            return None
        if inspect.iscoroutine(answer):
            answer.close()
            return (
                "a coroutine: an async function hidden behind a synchronous wrapper, such as one made with "
                "functools.wraps or functools.lru_cache, or an object whose __call__ is another object"
            )
        return f"an awaitable, {type(answer).__name__}, which nothing awaits"

    @staticmethod
    def _within_partials(function: Callable) -> Callable:
        """What ``function`` calls once every ``functools.partial`` around it is
        looked through."""
        while isinstance(function, functools.partial):
            function = function.func
        return function
