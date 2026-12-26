"""Counts the calls made in the library's own code, for the tests that hold what a call
costs to a budget with no clock: each function or generator of the ``petritype`` package
that starts on the thread that counts (``sys.monitoring``'s ``PY_START``; a generator
resumed is not a call). Calls in the standard library, pydantic or a test are not
counted, so the count is the same on every platform and does not move with their
versions. The garbage collector is off while it counts."""

import gc
import os
import sys
import threading
from contextlib import contextmanager
from types import CodeType
from typing import Iterator

import petritype

LIBRARY = os.path.dirname(os.path.abspath(petritype.__file__)) + os.sep


class CallCount:
    """The calls counted so far."""

    def __init__(self) -> None:
        self.calls = 0


@contextmanager
def library_calls() -> Iterator[CallCount]:
    """Around what is counted: the calls it makes in the library's code on this thread."""
    monitoring = sys.monitoring
    tool = next(each for each in range(6) if monitoring.get_tool(each) is None)
    thread = threading.get_ident()
    count = CallCount()

    def started(code: CodeType, offset: int) -> None:
        if code.co_filename.startswith(LIBRARY) and threading.get_ident() == thread:
            count.calls += 1

    collecting = gc.isenabled()
    gc.collect()
    gc.disable()
    monitoring.use_tool_id(tool, "call budget")
    monitoring.register_callback(tool, monitoring.events.PY_START, started)
    monitoring.set_events(tool, monitoring.events.PY_START)
    try:
        yield count
    finally:
        monitoring.set_events(tool, monitoring.events.NO_EVENTS)
        monitoring.register_callback(tool, monitoring.events.PY_START, None)
        monitoring.free_tool_id(tool)
        if collecting:
            gc.enable()
