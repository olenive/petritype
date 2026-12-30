"""``petritype.runner.owner.Owner``: the protocol's state machine, driven directly.

Every test feeds requests and reads back the lines, awaiting each ``Launch``
inline and handing its ``Landing`` to ``completed`` — exactly how the transcript
harness and the process layer drive it. Every firing is told at
both its moments, ``launched`` when it is launched and ``landed`` (or
``failed``) when it lands, each with the firing's id and each raising
``marking_stamp`` by one, and each followed by ``enabled`` when it changed the
enabling degree or the waiting of a transition (a transition in flight at its
auto-concurrency is not enabled). ``duration_ms``
of a ``landed`` is the engine's own measurement of the transition function, so it
is masked.
"""

import asyncio
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runpy

import pytest
from pydantic import BaseModel

from petritype import Guards, ManualTime, PassOn, Priorities, QuantitativePlace, Results, petri_net
from petritype.core.net_components import (
    Key,
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.filters import Filters
from petritype.runner.owner import METHODS, Owner
from petritype.runner.process import Frames, Gauges
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec
from tests.firing_helpers import HeldStarts

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 10, 3, 9, 15, 2, 413000, tzinfo=timezone.utc)
ISO_NOW = "2026-10-03T09:15:02.413Z"
MS = object()  # matches any number
WHEN = object()  # matches any time, written as the protocol writes every time
ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")


def masked(expected, actual) -> bool:
    if expected is MS:
        return isinstance(actual, (int, float))
    if expected is WHEN:
        return isinstance(actual, str) and ISO.fullmatch(actual) is not None
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and expected.keys() == actual.keys()
            and all(masked(expected[k], actual[k]) for k in expected)
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(masked(e, a) for e, a in zip(expected, actual))
        )
    return expected == actual and type(expected) is type(actual)


def assert_lines(expected: list, actual: list) -> None:
    assert masked(expected, actual), f"\nexpected: {expected}\nactual:   {actual}"


# The thread limit every harness loads a net with.
THREADS = 4


class Harness:
    """Assigns ids "1", "2", ... and follows every launch the owner hands out, in the
    order handed out, landing each as its wait ends, unless told not to: then the
    launches are held, oldest first, for ``land``."""

    def __init__(self, *factories, real_time=None):
        self.owner = Owner(Registry.from_factories(factories), real_time=real_time)
        self.real_time = real_time
        self.next_id = 0
        self.pending: list = []  # launches held back by ``land=False``, oldest first
        self.returning: list = []  # the returns of abandoned functions handed out, to await
        self.exit = False

    async def send(self, method, params=None, *, land=True, raw=None):
        self.next_id += 1
        request = raw if raw is not None else {"id": str(self.next_id), "method": method}
        if raw is None and params is not None:
            request["params"] = params
        out = await self.owner.handle(request)
        return await self._follow(out, land)

    async def land(self, *, again=True):
        """Await the oldest held launch and hand its landing back; keep following
        what is handed out then, and what is still held, if ``again``."""
        assert self.pending, "nothing in flight"
        launch = self.pending.pop(0)
        landing = await launch.coroutine
        out = await self.owner.completed(landing)
        if again:
            out.launches[:0] = self.pending
            self.pending = []
        return await self._follow(out, again)

    async def _follow(self, out, land):
        lines = list(out.lines)
        self.exit = self.exit or out.exit
        self.returning.extend(out.returning)
        queue = list(out.launches)
        if not land:
            self.pending.extend(queue)
            return lines
        while queue:
            landing = await queue.pop(0).coroutine
            out = await self.owner.completed(landing)
            lines.extend(out.lines)
            queue.extend(out.launches)
            self.returning.extend(out.returning)
            self.exit = self.exit or out.exit
        return lines

    async def returned(self):
        """Await the oldest abandoned function handed out and hand its return back."""
        returned = await self.returning.pop(0)
        return await self._follow(await self.owner.function_returned(returned), True)

    async def loaded(self, net, params=None, threads=THREADS):
        lines = await self.send("load", {"net": net, "params": params or {}, "threads": threads})
        assert "result" in lines[-1], lines
        return lines


def methods(lines):
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


def result(lines):
    assert lines and "result" in lines[-1], lines
    return lines[-1]["result"]


# What a result says of running, of a net never started (§6).
AT_REST = {"running": False, "running_stamp": 0}


def note(method, marking_stamp, running=False, running_stamp=None, **params):
    """A notification of a net started once at most: ``running_stamp`` 1 while it runs and
    0 otherwise, unless given."""
    return {"method": method, "params": {
        **params, "marking_stamp": marking_stamp, "running": running,
        "running_stamp": int(running) if running_stamp is None else running_stamp,
    }}


def told(**degrees):
    """An ``enabled``'s transitions: each named with its enabling degree, none waiting
    for a free token or a thread, and firable when its degree is above 0, as in a net
    where no priority holds a transition back."""
    return {
        name: {"enabling_degree": degree, "waiting_for_free_token": False, "firable": degree > 0,
               "waiting_for_thread": False}
        for name, degree in degrees.items()
    }


def thread_limit(*in_use, limit=THREADS):
    """An ``enabled``'s or a state's ``threads``: the thread limit and the threads in
    use, as ``(per_thread, count)`` pairs."""
    return {"limit": limit, "in_use": [list(pair) for pair in in_use]}


def fired(lines):
    """The one firing a ``fire`` answered with, its F (§6.3)."""
    [firing] = result(lines)["firings"]
    return firing


def took(arc, place, token_id, does="take"):
    """A token in a ``launched``'s ``tokens``."""
    return {"arc": arc, "place": place, "id": token_id, "does": does}


def made(arc, place, token_id, label, **more):
    """A token in a ``landed``'s ``produced``: ``fill`` and ``keys`` in ``more``."""
    return {"arc": arc, "place": place, "id": token_id, "label": label, **more}


def back(arc, place, token_id):
    """A token in a ``failed``'s ``put_back``."""
    return {"arc": arc, "place": place, "id": token_id}


# --- nets ----------------------------------------------------------------------------------


def double(x: int) -> int:
    """Double a number."""
    return x * 2


@petri_net(name="chain", description="Doubles numbers")
def chain(n: int = 2, start: int = 1):
    """``Input`` is a port, where the runner injects."""
    return NetOperations.build([
        Place("Input", int, list(range(start, start + n)), port=True),
        Transition("Double", double, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
    ])


@petri_net(name="needs", mode="batch")
def needs(count: int, label: str = "x"):
    """Needs a count.

    More text that is not the description."""
    return chain(n=count)


@petri_net(name="broken")
def broken():
    raise RuntimeError("factory exploded")


@petri_net(name="not-a-net")
def not_a_net():
    return {"places": []}


def explode(x: int) -> int:
    raise ValueError(f"cannot take {x}")


@petri_net(name="fails")
def fails():
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Transition("Explode", explode, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


@petri_net(name="lands-then-fails")
def lands_then_fails():
    """``Double`` lands, and then ``Explode`` fails on what it made."""
    return NetOperations.build([
        Place("In", int, [1]),
        Transition("Double", double, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("mid", "Mid")]),
        Place("Mid", int),
        Transition("Explode", explode, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


@petri_net(name="watcher", mode="24/7")
def watcher():
    return chain(n=1)


class Parcel(BaseModel):
    id: int
    weight: int
    fill: str | None = None


class HeavyParcel(Parcel):
    pass


def sort(parcel: Parcel) -> Parcel:
    return parcel


@petri_net(name="parcels")
def parcels():
    return NetOperations.build([
        Place("Receiving", Parcel, [
            Parcel(id=1, weight=5, fill="red"),
            HeavyParcel(id=2, weight=50, fill="#123456"),
            Parcel(id=3, weight=7, fill="chartreuse"),
        ]),
        Transition("Sort", sort, inputs=[Arcs.take("parcel", "Receiving")], outputs=[Arcs.output("sorted", "Sorted")]),
        Place("Sorted", Parcel, port=True),  # where the runner injects
    ])


class Opaque:
    def __init__(self, text):
        self.text = text

    def __repr__(self):
        return f"Opaque({self.text})"


def keep(item: Opaque) -> Opaque:
    return item


@petri_net(name="opaque")
def opaque(length: int = 10):
    return NetOperations.build([
        Place("Things", Opaque, [Opaque("a" * length)]),
        Transition("Keep", keep, inputs=[Arcs.take("item", "Things")], outputs=[Arcs.output("kept", "Kept")]),
        Place("Kept", Opaque),
    ])


@petri_net(name="words")
def words(word: str = "w"):
    return NetOperations.build([
        Place("Words", str, [word]),
        Transition("Echo", echo, inputs=[Arcs.take("text", "Words")], outputs=[Arcs.output("echoed", "Echoed")]),
        Place("Echoed", str),
    ])


def echo(text: str) -> str:
    return text


# Shared by the test of a transition function that blocks: the function waits on ``RELEASE``
# on its thread.
RELEASE = threading.Event()
ENTERED = threading.Event()


def slow_double(x: int) -> int:
    ENTERED.set()
    assert RELEASE.wait(5), "the test never released the transition function"
    return x * 2


@petri_net(name="slow")
def slow():
    return NetOperations.build([
        Place("Input", int, [1, 2]),
        Transition("Slow", slow_double, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
    ])


def scale(x: int, factor: int = 1, offset: int = 0) -> int:
    return x * factor + offset


@petri_net(name="tunable")
def tunable():
    return NetOperations.build([
        Place("In", int, [3], port=True),
        Transition(
            "Scale", scale, kwargs={"factor": 4}, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")],
        ),
        Place("Out", int),
    ], params={"offset": 0})


def bump(counters: list[int], total: list[int]) -> Results:
    return Results(sum=sum(total), len=len(total), counters=[counter + 100 for counter in counters])


@petri_net(name="shapes")
def shapes():
    return NetOperations.build([
        Place("Counters", int, [1]),
        Place("Totals", int, [2, 3]),
        Place("Sum", int),
        Place("Len", int),
        Transition(
            "Bump", bump,
            inputs=[
                Arcs.take("counters", "Counters", list_of="all", at_least=1),
                Arcs.take("total", "Totals", list_of="all", at_least=1),
            ],
            outputs=[Arcs.output("sum", "Sum"), Arcs.output("len", "Len"), Arcs.output("counters", "Counters")],
        ),
    ])


def peek(seen: list[int], x: int) -> int:
    return x + len(seen)


def high(x: int) -> float:
    return 2.5


def boom(x: int) -> float:
    raise ZeroDivisionError("no priority")


@petri_net(name="prioritised")
def prioritised():
    return NetOperations.build([
        Place("A", int, [1]),
        Place("B", int, [1]),
        Place("Seen", int, [9]),
        Place("Out", int),
        Transition(
            "Low", peek, priority=Priorities.function(boom),
            inputs=[Arcs.read("seen", "Seen", list_of="all", at_least=1), Arcs.take("x", "A")],
            outputs=[Arcs.output("out", "Out")],
        ),
        Transition("High", double, priority=Priorities.function(high), inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("out", "Out")]),
    ])


class Item(BaseModel):
    name: str
    tag: str
    value: int = 0


class Order(BaseModel):
    oid: str
    courier: str


class Courier(BaseModel):
    name: str
    load: int = 0


# --- describe, load and the errors before a load -------------------------------------------


async def test_describe_lists_decorated_nets_with_their_params():
    h = Harness(chain, needs)
    [line] = await h.send("describe")
    result = line["result"]
    assert result["protocol_version"] == 4 and result["runtime"] == "python"
    assert isinstance(result["runtime_version"], str)
    assert result["nets"] == [
        {"name": "chain", "description": "Doubles numbers", "mode": "manual", "params": [
            {"name": "n", "type_name": "int", "required": False, "default": 2},
            {"name": "start", "type_name": "int", "required": False, "default": 1},
        ]},
        {"name": "needs", "description": "Needs a count.", "mode": "batch", "params": [
            {"name": "count", "type_name": "int", "required": True},
            {"name": "label", "type_name": "str", "required": False, "default": "x"},
        ]},
    ]
    assert h.owner.describe() == result


async def test_methods_need_a_load_except_describe_load_and_shutdown():
    h = Harness(chain)
    for method in ("get_state", "step", "start", "reset", "inject", "get_log", "set_param"):
        [line] = await h.send(method)
        assert line["error"]["code"] == "not_loaded", (method, line)
    [line] = await h.send("frobnicate")
    assert line == {"id": str(h.next_id), "error": {"code": "unknown_method", "message": "no such method: 'frobnicate'"}}
    [line] = await h.send("shutdown")
    assert line["result"] == {"status": "ok"} and h.exit


async def test_malformed_requests_and_params_that_are_not_objects():
    h = Harness(chain)
    [line] = await h.send(None, raw={"method": "describe"})
    assert line == {"id": "", "error": {"code": "invalid_params", "message": 'a request needs a string "id"'}}
    [line] = await h.send(None, raw={"id": "x"})
    assert line["id"] == "x" and line["error"]["code"] == "invalid_params"
    [line] = await h.send("describe", [1, 2])
    assert line["error"]["code"] == "invalid_params"
    # Missing params read as {}.
    [line] = await h.send(None, raw={"id": "y", "method": "describe"})
    assert "result" in line


async def test_load_writes_progress_then_reloaded_then_the_response():
    h = Harness(chain)
    lines = await h.send("load", {"net": "chain", "params": {"n": 3}})
    assert_lines([
        note("load_progress", 0, step="build", message="building chain"),
        note("reloaded", 0, generation=1, reason="load"),
        {"id": "1", "result": {"status": "loaded", "generation": 1, "marking_stamp": 0, **AT_REST}},
    ], lines)
    assert h.owner.loaded and not h.owner.running and h.owner.marking_stamp == 0


async def test_load_errors():
    h = Harness(chain, needs, broken, not_a_net)
    cases = [
        ({"net": "nope"}, "unknown_net"),
        ({}, "invalid_params"),
        ({"net": "chain", "params": [1]}, "invalid_params"),
        ({"net": "chain", "params": {"bogus": 1}}, "invalid_params"),
        ({"net": "chain", "params": {"n": "lots"}}, "invalid_params"),
        ({"net": "needs"}, "invalid_params"),
        ({"net": "broken"}, "load_failed"),
        ({"net": "not-a-net"}, "load_failed"),
    ]
    for params, code in cases:
        lines = await h.send("load", params)
        assert lines[-1]["error"]["code"] == code, (params, lines)
    lines = await h.send("load", {"net": "broken"})
    assert lines[-1]["error"]["message"] == "RuntimeError: factory exploded"
    assert methods(lines) == ["load_progress", "error"]
    assert not h.owner.loaded


async def test_a_failed_load_keeps_the_previous_net():
    h = Harness(chain, broken)
    await h.loaded("chain")
    await h.send("load", {"net": "broken"})
    [line] = await h.send("get_state")
    assert line["result"]["net"] == "chain" and line["result"]["generation"] == 1


async def test_version_0_load_form_imports_the_module_and_finds_the_function():
    h = Harness()  # nothing registered: the v0 form needs no registry entry
    lines = await h.send("load", {"module": __name__, "function": "chain", "factory_params": {"n": 1}})
    assert lines[-1]["result"] == {"status": "loaded", "generation": 1, "marking_stamp": 0, **AT_REST}
    [line] = await h.send("get_state")
    assert line["result"]["net"] == "chain"
    assert line["result"]["marking"]["places"]["Input"]["count"] == 1
    lines = await h.send("load", {"module": __name__, "function": "no_such_factory"})
    assert lines[-1]["error"]["code"] == "unknown_net"
    lines = await h.send("load", {"module": "no_such_module_anywhere", "function": "f"})
    assert lines[-1]["error"]["code"] == "unknown_net"
    lines = await h.send("load", {"module": __name__})
    assert lines[-1]["error"]["code"] == "invalid_params"


# --- state ---------------------------------------------------------------------------------


async def test_get_state_shape():
    h = Harness(chain, real_time=ManualTime(NOW))
    await h.loaded("chain")
    [line] = await h.send("get_state")
    assert line["result"] == {
        "protocol_version": 4,
        "runtime": "python",
        "net": "chain",
        "generation": 1,
        "marking_stamp": 0,
        "running": False, "running_stamp": 0,
        "clock": {"kind": "real", "now": ISO_NOW},
        "topology": {
            "places": [
                {"name": "Input", "type_name": "int", "serializable": True, "port": True},
                {"name": "Output", "type_name": "int", "serializable": True},
            ],
            "transitions": [{"name": "Double", "detail": {
                "function_name": "double", "signature": "(x: int) -> int", "docstring": "Double a number.",
            }, "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0, "auto_concurrency": 1,
                "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": False}],
            "arcs": [
                {"name": "x", "place": "Input", "transition": "Double", "direction": "in", "does": "take"},
                {"name": "output", "place": "Output", "transition": "Double", "direction": "out", "count": 1},
            ],
            "tie_break": "first_declared",
        },
        "transitions": {"Double": {
            "switched_on": True, "enabled": True, "enabling_degree": 1, "waiting_for_free_token": False,
            "firable": True, "waiting_for_thread": False, "reserved": [], "in_flight": [], "between_tries": [],
            "counts": {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}, "priority": 0.0,
        }},
        "marking": {"places": {
            "Input": {"count": 2, "tokens": [{"id": "1", "label": "1"}, {"id": "2", "label": "2"}]},
            "Output": {"count": 0, "tokens": []},
        }},
        "progress": {
            "counts": {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}, "last_landed": None, "last_progress_at": None,
        },
        "abandoned": [],
        "threads": thread_limit(),
    }


async def test_arcs_with_their_counts_and_priorities_and_outputs_with_theirs():
    h = Harness(shapes, prioritised)
    await h.loaded("shapes")
    [line] = await h.send("get_state")
    assert line["result"]["topology"]["arcs"] == [  # as declared
        {"name": "counters", "place": "Counters", "transition": "Bump", "direction": "in", "does": "take",
         "list_of": "all", "at_least": 1},
        {"name": "total", "place": "Totals", "transition": "Bump", "direction": "in", "does": "take", "list_of": "all",
         "at_least": 1},
        {"name": "sum", "place": "Sum", "transition": "Bump", "direction": "out", "count": 1},
        {"name": "len", "place": "Len", "transition": "Bump", "direction": "out", "count": 1},
        {"name": "counters", "place": "Counters", "transition": "Bump", "direction": "out", "count": 1},
    ]
    await h.loaded("prioritised")
    [line] = await h.send("get_state")
    state = line["result"]
    assert {"name": "seen", "place": "Seen", "transition": "Low", "direction": "in", "does": "read",
            "list_of": "all", "at_least": 1} in state["topology"]["arcs"]
    assert state["transitions"]["High"]["priority"] == 2.5 and state["transitions"]["High"]["firable"] is True
    assert "priority" not in state["transitions"]["Low"]  # it raised
    assert state["transitions"]["Low"]["enabled"] is True and state["transitions"]["Low"]["firable"] is False


async def test_a_priority_that_is_no_finite_number_is_omitted_and_the_step_fails():
    """A priority function answering NaN or an infinity is left out of the state, its
    transition not firable, and the state encodes as strict JSON; a step and a fire
    meet the error before launch, ``net_function_failed``, as when a priority raises."""
    def noop(x: int) -> int:
        return x

    def not_a_number(x: int) -> float:
        return float("nan")

    def infinite(x: int) -> float:
        return float("inf")

    def minus_infinite(x: int) -> float:
        return float("-inf")

    def finite(x: int) -> float:
        return 3.5

    @petri_net(name="wild-priorities")
    def wild_priorities() -> Net:
        return NetOperations.build([
            Place("In", int, [1]),
            Place("Out", int),
            *(
                Transition(
                    name, noop, priority=Priorities.function(priority),
                    inputs=[Arcs.take("x", "In")],
                    outputs=[Arcs.output("out", "Out")],
                )
                for name, priority in [
                    ("T1", not_a_number), ("T2", infinite), ("T3", minus_infinite), ("T4", finite),
                ]
            ),
        ])

    harness = Harness(wild_priorities)
    await harness.send("load", {"net": "wild-priorities"})
    [line] = await harness.send("get_state")
    transitions = line["result"]["transitions"]
    for name in ("T1", "T2", "T3"):
        assert "priority" not in transitions[name] and transitions[name]["firable"] is False, name
    assert transitions["T4"]["priority"] == 3.5 and transitions["T4"]["firable"] is True
    # Must encode cleanly as strict RFC 8259 JSON without raising.
    encoded = Frames.encode([line])
    assert b"NaN" not in encoded and b"Infinity" not in encoded
    for method in ("step", "fire"):
        [answer] = await harness.send(method)
        assert answer["error"]["code"] == "net_function_failed", method
        assert "the priority of transition 'T1', 'not_a_number', answered nan" in answer["error"]["message"]
    [line] = await harness.send("get_state")
    assert line["result"]["marking"]["places"]["In"]["count"] == 1


async def test_token_limit_caps_tokens_but_not_count():
    h = Harness(chain)
    await h.loaded("chain", {"n": 5})
    [line] = await h.send("get_state", {"token_limit": 2})
    marking = line["result"]["marking"]["places"]["Input"]
    assert marking["count"] == 5 and [t["id"] for t in marking["tokens"]] == ["1", "2"]
    [line] = await h.send("get_state", {"token_limit": 0})  # clamped to 1
    assert len(line["result"]["marking"]["places"]["Input"]["tokens"]) == 1
    [line] = await h.send("get_state", {"token_limit": -1})
    assert line["error"]["code"] == "invalid_params"


async def test_get_place_tokens_pages():
    h = Harness(chain)
    await h.loaded("chain", {"n": 5})
    [line] = await h.send("get_place_tokens", {"place": "Input", "offset": 1, "limit": 2})
    assert line["result"] == {
        "place": "Input", "marking_stamp": 0, **AT_REST, "count": 5, "offset": 1, "limit": 2,
        "tokens": [{"id": "2", "label": "2"}, {"id": "3", "label": "3"}], "has_more": True,
    }
    [line] = await h.send("get_place_tokens", {"place": "Input", "offset": 3})
    assert line["result"]["limit"] == 200 and line["result"]["has_more"] is False
    assert [t["id"] for t in line["result"]["tokens"]] == ["4", "5"]
    [line] = await h.send("get_place_tokens", {"place": "Input", "limit": 5000})
    assert line["result"]["limit"] == 1000
    [line] = await h.send("get_place_tokens", {"place": "Nowhere"})
    assert line["error"]["code"] == "unknown_place"
    [line] = await h.send("get_place_tokens", {})
    assert line["error"]["code"] == "invalid_params"


async def test_labels_are_capped_at_1000_characters_including_the_marker():
    h = Harness(words)
    await h.loaded("words", {"word": "y" * 2000})
    [line] = await h.send("get_state")
    [token] = line["result"]["marking"]["places"]["Words"]["tokens"]
    assert len(token["label"]) == 1000
    assert token["label"] == ("'" + "y" * 996) + "..."
    # A repr of exactly 1000 characters is not cut.
    await h.loaded("words", {"word": "z" * 998})
    [line] = await h.send("get_state")
    [token] = line["result"]["marking"]["places"]["Words"]["tokens"]
    assert token["label"] == "'" + "z" * 998 + "'"
    # Counted in Unicode scalar values, not bytes.
    await h.loaded("words", {"word": "é" * 1500})
    [line] = await h.send("get_state")
    [token] = line["result"]["marking"]["places"]["Words"]["tokens"]
    assert len(token["label"]) == 1000 and token["label"].endswith("é...")


async def test_pydantic_labels_fills_and_per_token_type_names():
    h = Harness(parcels)
    await h.loaded("parcels")
    [line] = await h.send("get_state")
    state = line["result"]
    assert state["topology"]["places"][0] == {"name": "Receiving", "type_name": "Parcel", "serializable": True}
    assert state["marking"]["places"]["Receiving"]["tokens"] == [
        {"id": "1", "label": '{"id":1,"weight":5,"fill":"red"}', "fill": "#ef4444"},
        {"id": "2", "label": '{"id":2,"weight":50,"fill":"#123456"}', "fill": "#123456",
         "type_name": "HeavyParcel"},
        # An unknown colour name has no hex form, so no fill is sent.
        {"id": "3", "label": '{"id":3,"weight":7,"fill":"chartreuse"}'},
    ]
    lines = await h.send("fire", {"wait": True})
    assert methods(lines) == ["launched", "enabled", "landed", "enabled", "result"]
    assert_lines([
        note("launched", 1, firing=1, transition="Sort", launched_at=WHEN, tokens=[took("parcel", "Receiving", "1")]),
    ], lines[:1])
    assert lines[2] == note(
        "landed", 2, firing=1, transition="Sort",
        produced=[made("sorted", "Sorted", "4", '{"id":1,"weight":5,"fill":"red"}', fill="#ef4444")],
        duration_ms=lines[2]["params"]["duration_ms"],
    )


# --- get_token -----------------------------------------------------------------------------


async def test_get_token_is_json_for_a_serializable_place_and_text_otherwise():
    h = Harness(parcels, opaque)
    await h.loaded("parcels")
    [line] = await h.send("get_token", {"id": "2"})
    assert line["result"] == {
        "id": "2", "place": "Receiving", "type_name": "HeavyParcel", "kind": "json",
        "value": {"id": 2, "weight": 50, "fill": "#123456"}, "marking_stamp": 0, **AT_REST,
    }
    await h.loaded("opaque", {"length": 3000})
    [line] = await h.send("get_state")
    assert line["result"]["topology"]["places"][0]["serializable"] is False
    [line] = await h.send("get_token", {"id": "1"})
    result = line["result"]
    assert result["kind"] == "text" and "value" not in result
    assert result["text"] == "Opaque(" + "a" * 3000 + ")"  # never truncated


async def test_get_token_errors():
    h = Harness(chain)
    await h.loaded("chain")
    await h.send("fire", {"wait": True})  # consumes token 1
    for wanted in ("1", "99", "abc", "01", "-2"):
        [line] = await h.send("get_token", {"id": wanted})
        assert line["error"]["code"] == "unknown_token", wanted
    [line] = await h.send("get_token", {"id": 2})
    assert line["error"]["code"] == "invalid_params"


# --- fire, step, notifications and the log ---------------------------------------------------


async def test_a_fire_that_waits_writes_launched_landed_and_enabled_before_its_answer():
    """Its answer comes once the firing has ended, after its lines, the firing with its
    end (§6.3); ``enabled`` follows each batch, the threads in use on the loaded net's
    whenever it moved, so the landing that moves no transition still tells it."""
    h = Harness(chain, real_time=ManualTime(NOW))
    await h.loaded("chain", {"n": 1})
    lines = await h.send("fire", {"wait": True})
    assert_lines([
        note("launched", 1, firing=1, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "1")]),
        # In flight, it is not enabled; nothing moves again when it lands but the threads in use.
        note("enabled", 1, transitions=told(Double=0), threads=thread_limit((1, 1))),
        note("landed", 2, firing=1, transition="Double", produced=[made("output", "Output", "2", "2")],
             duration_ms=MS),
        note("enabled", 2, transitions={}, threads=thread_limit()),
        {"id": "2", "result": {"firings": [{
            "firing": 1, "transition": "Double", "status": "landed", "produced": [made("output", "Output", "2", "2")],
        }], "marking_stamp": 2, "running": False, "running_stamp": 0}},
    ], lines)
    lines = await h.send("fire", {"wait": True})
    assert lines == [{"id": "3", "result": {"firings": [], "marking_stamp": 2, "running": False, "running_stamp": 0}}]
    [line] = await h.send("get_state")
    assert line["result"]["progress"] == {
        "counts": {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}, "last_landed": "Double", "last_progress_at": ISO_NOW,
    }
    assert line["result"]["transitions"]["Double"]["counts"] == {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}


async def test_get_log_entries_and_paging():
    """An entry's ``started_at`` is its firing's ``launched_at``, the library's time
    of the launch, on the net's clock: here real, on a source moved by hand a second
    between the firings."""
    source = ManualTime(NOW)
    h = Harness(chain, real_time=source)
    await h.loaded("chain", {"n": 3})
    launches = []
    for _ in range(3):
        lines = await h.send("fire", {"wait": True})
        launches += [line["params"]["launched_at"] for line in lines if line.get("method") == "launched"]
        source.move_on(timedelta(seconds=1))
    assert launches == [ISO_NOW, "2026-10-03T09:15:03.413Z", "2026-10-03T09:15:04.413Z"]
    [line] = await h.send("get_log")
    entries = line["result"]["entries"]
    assert [e["seq"] for e in entries] == [1, 2, 3]
    assert [e["firing"] for e in entries] == [1, 2, 3]
    assert [e["started_at"] for e in entries] == launches
    assert_lines([{
        "seq": 1, "firing": 1, "transition": "Double", "started_at": launches[0], "duration_ms": MS,
        "outcome": "landed", "consumed": [{"arc": "x", "place": "Input", "id": "1"}],
        "produced": [{"arc": "output", "place": "Output", "id": "4"}],
    }], entries[:1])
    [line] = await h.send("get_log", {"after": 1, "limit": 1})
    assert [e["seq"] for e in line["result"]["entries"]] == [2]
    [line] = await h.send("get_log", {"after": "x"})
    assert line["error"]["code"] == "invalid_params"


async def test_tokens_put_back_land_with_the_firings_other_results():
    h = Harness(shapes)
    await h.loaded("shapes")
    lines = await h.send("fire", {"wait": True})
    produced = [made("sum", "Sum", "4", "5"), made("len", "Len", "5", "2"), made("counters", "Counters", "6", "101")]
    assert_lines([
        # A take-all arc: every token of the place, in order, arc by arc.
        note("launched", 1, firing=1, transition="Bump", launched_at=WHEN, tokens=[
            took("counters", "Counters", "1"), took("total", "Totals", "2"), took("total", "Totals", "3"),
        ]),
        note("enabled", 1, transitions=told(Bump=0), threads=thread_limit((1, 1))),
        note("landed", 2, firing=1, transition="Bump", produced=produced, duration_ms=MS),
        note("enabled", 2, transitions={}, threads=thread_limit()),
        {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Bump", "status": "landed",
                                            "produced": produced}], "marking_stamp": 2, "running": False, "running_stamp": 0}},
    ], lines)


async def test_a_failing_transition_function_answers_a_fire_that_waits_with_its_failure():
    h = Harness(fails)
    await h.loaded("fails")
    lines = await h.send("fire", {"wait": True})
    assert_lines([
        note("launched", 1, firing=1, transition="Explode", launched_at=WHEN, tokens=[took("x", "In", "1")]),
        note("enabled", 1, transitions=told(Explode=0), threads=thread_limit((1, 1))),  # in flight
        note("failed", 2, firing=1, transition="Explode", kind="transition_function", error="ValueError: cannot take 1",
             put_back=[back("x", "In", "1")]),
        note("enabled", 2, transitions=told(Explode=1), threads=thread_limit()),
        {"id": "2", "result": {"firings": [{
            "firing": 1, "transition": "Explode", "status": "failed", "kind": "transition_function",
            "error": "ValueError: cannot take 1",
        }], "marking_stamp": 2, "running": False, "running_stamp": 0}},
    ], lines)
    [line] = await h.send("get_log")
    assert_lines([{
        "seq": 1, "firing": 1, "transition": "Explode", "started_at": lines[0]["params"]["launched_at"],
        "duration_ms": MS, "outcome": "failed", "consumed": [{"arc": "x", "place": "In", "id": "1"}], "produced": [],
        "error": "ValueError: cannot take 1",
    }], line["result"]["entries"])
    [line] = await h.send("get_state")
    failed_once = {"reserved": 1, "launched": 1, "landed": 0, "failed": 1}  # a failed firing counts as failed, not landed
    assert line["result"]["progress"]["counts"] == failed_once
    assert line["result"]["transitions"]["Explode"]["counts"] == failed_once
    assert line["result"]["progress"]["last_landed"] is None


async def test_a_failing_transition_function_puts_the_launched_tokens_back_where_they_were(monkeypatch):
    h = Harness(fails)
    await h.loaded("fails")
    starts = HeldStarts(monkeypatch)
    lines = await h.send("fire", land=False)
    assert_lines([
        note("launched", 1, firing=1, transition="Explode", launched_at=WHEN, tokens=[took("x", "In", "1")]),
        note("enabled", 1, transitions=told(Explode=0), threads=thread_limit((1, 1))),
        {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Explode"}], "marking_stamp": 1,
                               "running": False, "running_stamp": 0}},
    ], lines)
    [line] = await h.send("get_place_tokens", {"place": "In"})  # while the function runs: token 1 has left
    assert [t["id"] for t in line["result"]["tokens"]] == ["2"]
    starts.open.set()
    lines = await h.land()
    assert lines == [
        note("failed", 2, firing=1, transition="Explode", kind="transition_function", error="ValueError: cannot take 1",
             put_back=[back("x", "In", "1")]),
        note("enabled", 2, transitions=told(Explode=1), threads=thread_limit()),
    ]
    [line] = await h.send("get_place_tokens", {"place": "In"})
    assert line["result"]["tokens"] == [{"id": "1", "label": "1"}, {"id": "2", "label": "2"}]
    assert line["result"]["marking_stamp"] == 2


# --- requests while a firing is in flight -----------------------------------------------------


async def test_every_request_is_answered_at_once_while_a_firing_is_in_flight():
    """No request waits for a landing (§6.3): reads answer from the marking as it
    stands, an ``inject`` lands, a ``fire`` is judged at once."""
    entered, release = threading.Event(), threading.Event()

    def held_double(x: int) -> int:
        entered.set()
        assert release.wait(5), "the test never released the transition function"
        return x * 2

    @petri_net(name="chain")
    def held_chain(n: int = 2) -> Net:
        return NetOperations.build([
            Place("Input", int, list(range(1, n + 1)), port=True),
            Transition("Double", held_double, inputs=[Arcs.take("x", "Input")],
                       outputs=[Arcs.output("output", "Output")]),
            Place("Output", int),
        ])

    h = Harness(held_chain)
    await h.loaded("chain", {"n": 2})
    # id 2: answered at launch; ``launched`` goes out first, and ``enabled``
    # without the transition, which is in flight at its auto-concurrency, 1.
    assert_lines([
        note("launched", 1, firing=1, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "1")]),
        note("enabled", 1, transitions=told(Double=0), threads=thread_limit((1, 1))),
        {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Double"}], "marking_stamp": 1,
                               "running": False, "running_stamp": 0}},
    ], await h.send("fire", land=False))
    beat = h.owner.beat  # a transition function of the loaded net: no path, no nested id
    assert beat is not None and beat.in_flight == 1 and beat.longest is not None
    assert (beat.longest.transition, beat.longest.path, beat.longest.nested_id) == ("Double", None, None)
    [line] = await h.send("get_state")  # id 3
    state = line["result"]
    assert state["marking_stamp"] == 1
    # The taken token has left.
    assert state["marking"]["places"]["Input"] == {"count": 1, "tokens": [{"id": "2", "label": "2"}]}
    assert state["marking"]["places"]["Output"]["count"] == 0
    # The firing in flight, with the token it took, drawn: the library's own launch time.
    launched_at = state["transitions"]["Double"]["in_flight"][0]["launched_at"]
    assert state["transitions"]["Double"] == {
        "switched_on": True, "enabled": False, "enabling_degree": 0, "waiting_for_free_token": False,
        "firable": False, "waiting_for_thread": False, "reserved": [],
        "in_flight": [{"firing": 1, "launched_at": launched_at,
                       "tokens": [{"arc": "x", "place": "Input", "does": "take", "id": "1", "label": "1"}]}],
        "between_tries": [],
        "counts": {"reserved": 1, "launched": 1, "landed": 0, "failed": 0},
    }
    assert state["threads"] == thread_limit((1, 1))
    [line] = await h.send("get_place_tokens", {"place": "Input"})  # id 4
    assert line["result"]["count"] == 1 and line["result"]["marking_stamp"] == 1
    [line] = await h.send("get_token", {"id": "2"})  # id 5: not handed to the transition function
    assert line["result"]["value"] == 2
    [line] = await h.send("get_log")  # id 6
    assert line["result"] == {"entries": [], **AT_REST}
    [line] = await h.send("describe")  # id 7
    assert "result" in line
    assert await h.send("inject", {"place": "Input", "token": 10}) == [  # id 8: at once
        note("added", 2, place="Input", id="3", label="10"),
        {"id": "8", "result": {"status": "injected", "id": "3", "marking_stamp": 2, **AT_REST}},
    ]
    [line] = await h.send("fire", {"transition": "Double"})  # id 9: judged at once
    assert line["error"] == {"code": "not_enabled", "message": (
        "firing 'Double' by name is refused: transition 'Double' is not enabled: its auto-concurrency, 1, is reached"
    )}
    assert await h.send("fire") == [  # id 10: nothing can launch, and nothing forbids it
        {"id": "10", "result": {"firings": [], "marking_stamp": 2, "running": False, "running_stamp": 0}},
    ]
    # id 11: the transition function took token 1, so it is in no place (as the Rust runner
    # answers).
    assert await h.send("get_token", {"id": "1"}) == [
        {"id": "11", "error": {"code": "unknown_token", "message": "no live token '1'"}},
    ]
    assert await asyncio.to_thread(entered.wait, 5)
    release.set()
    lines = await h.land()
    assert_lines([
        note("landed", 3, firing=1, transition="Double", produced=[made("output", "Output", "4", "2")],
             duration_ms=MS),
        note("enabled", 3, transitions=told(Double=1), threads=thread_limit()),
    ], lines)
    assert h.pending == []


async def test_get_token_waits_for_no_token_a_firing_took_and_finds_the_one_it_put_back(monkeypatch):
    h = Harness(shapes)
    await h.loaded("shapes")
    starts = HeldStarts(monkeypatch)
    lines = await h.send("fire", land=False)
    assert_lines([
        note("launched", 1, firing=1, transition="Bump", launched_at=WHEN, tokens=[
            took("counters", "Counters", "1"), took("total", "Totals", "2"), took("total", "Totals", "3"),
        ]),
        note("enabled", 1, transitions=told(Bump=0), threads=thread_limit((1, 1))),
        {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Bump"}], "marking_stamp": 1,
                               "running": False, "running_stamp": 0}},
    ], lines)
    [line] = await h.send("get_state")
    places = line["result"]["marking"]["places"]
    assert places["Totals"] == {"count": 0, "tokens": []}  # a take-all arc took both
    assert places["Counters"] == {"count": 0, "tokens": []}  # and the counter, to put a new one back
    for taken in ("1", "2"):  # in no place, and answered at once
        [line] = await h.send("get_token", {"id": taken})
        assert line["error"]["code"] == "unknown_token"
    starts.open.set()
    lines = await h.land()
    # ``Bump`` is no more enabled once it lands than while it was in flight: ``enabled``
    # tells only the threads in use.
    assert methods(lines) == ["landed", "enabled"]
    assert lines[1]["params"]["transitions"] == {} and lines[1]["params"]["threads"] == thread_limit()
    [line] = await h.send("get_token", {"id": "6"})
    assert line["result"] == {"id": "6", "place": "Counters", "type_name": "int", "kind": "json", "value": 101,
                              "marking_stamp": 2, **AT_REST}


async def test_get_token_does_not_wait_for_a_plain_token_handed_over_through_a_read_arc():
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def look(trigger: int, item: Item) -> str:
        entered.set()
        await gate.wait()
        return item.name

    @petri_net(name="read-plain")
    def read_plain() -> Net:
        return NetOperations.build([
            Place("Triggers", int, [1]),
            Place("Items", Item, [Item(name="widget", tag="x", value=5)]),
            Place("Done", str),
            Transition(
                "Look", look,
                inputs=[Arcs.take("trigger", "Triggers"), Arcs.read("item", "Items")],
                outputs=[Arcs.output("done", "Done")],
            ),
        ])

    harness = Harness(read_plain)
    await harness.send("load", {"net": "read-plain"})
    item_id = result(await harness.send("get_state"))["marking"]["places"]["Items"]["tokens"][0]["id"]

    await harness.send("fire", land=False)
    task = asyncio.create_task(harness.pending.pop(0).coroutine)
    await entered.wait()

    # Non-nested read token does not block get_token.
    token = result(await harness.send("get_token", {"id": item_id}))
    assert token["value"]["name"] == "widget"

    gate.set()
    landing = await task
    await harness._follow(await harness.owner.completed(landing), True)


async def test_get_state_does_not_wait_for_a_transition_function_running_on_its_thread():
    RELEASE.clear()
    ENTERED.clear()
    h = Harness(slow)
    await h.loaded("slow")
    await h.send("fire", land=False)
    task = asyncio.ensure_future(h.pending.pop(0).coroutine)
    assert await asyncio.to_thread(ENTERED.wait, 5)  # the transition function is now blocked on its thread
    [line] = await h.send("get_state")
    assert line["result"]["marking"]["places"]["Input"]["count"] == 1  # the transition function took one
    assert [entry["firing"] for entry in line["result"]["transitions"]["Slow"]["in_flight"]] == [1]
    [line] = await h.send("stop")
    assert line["result"] == {"status": "stopped", "marking_stamp": 1, "running": False, "running_stamp": 0}
    RELEASE.set()
    landing = await task
    out = await h.owner.completed(landing)
    assert methods(out.lines) == ["landed", "enabled"]  # the fire was answered at launch
    assert out.lines[1]["params"]["transitions"] == told(Slow=1)


async def test_shutdown_is_answered_while_airborne(monkeypatch):
    h = Harness(chain)
    await h.loaded("chain")
    starts = HeldStarts(monkeypatch)
    await h.send("fire", land=False)
    [line] = await h.send("shutdown")
    assert line["result"] == {"status": "ok"} and h.exit
    starts.open.set()
    for launch in h.pending:
        launch.coroutine.close()  # abandoned with the process


async def test_a_stale_landing_is_ignored():
    h = Harness(chain)
    await h.loaded("chain")
    await h.send("fire", land=False)
    landing = await h.pending.pop(0).coroutine
    first = await h.owner.completed(landing)
    assert methods(first.lines) == ["landed", "enabled"]
    again = await h.owner.completed(landing)
    assert again.lines == [] and again.launches == []
    await h.send("reset")
    await h.send("fire", land=False)
    old = await h.pending.pop(0).coroutine
    await h.send("reset")  # the firing has returned and lands; the wake belongs to an earlier generation
    assert (await h.owner.completed(old)).lines == []


# --- what a firing hands over, as launched and the reads while it is in flight show it ---------------------


def ids_by_place(state) -> dict:
    return {name: [token["id"] for token in place["tokens"]] for name, place in state["marking"]["places"].items()}


async def test_what_take_reset_read_and_survey_arcs_hand_over(monkeypatch):
    """``launched`` names what the argument arcs take and read, arc by arc: the
    front token of a take or a read, and every token of one of list_of "all", an
    empty one's none. While the transition function runs, the taken tokens are
    gone from the state; ``get_token`` answers at once for what the read arcs
    handed over."""
    def work(a: int, t_all: list[int], empty: list[int], r_one: str, r_all: list[str]) -> int:
        return a

    @petri_net(name="mixed-arcs")
    def mixed_arcs() -> Net:
        return NetOperations.build([
            Place("Plain", int, [10, 20]),
            Place("TAll", int, [30, 40]),
            Place("TEmpty", int, []),
            Place("ROne", str, ["r0", "r1"]),
            Place("RAll", str, ["a0", "a1"]),
            Place("Out", int),
            Transition(
                "Work", work,
                inputs=[
                    Arcs.take("a", "Plain"),
                    Arcs.take("t_all", "TAll", list_of="all"),
                    Arcs.take("empty", "TEmpty", list_of="all"),
                    Arcs.read("r_one", "ROne"),
                    Arcs.read("r_all", "RAll", list_of="all"),
                ],
                outputs=[Arcs.output("out", "Out")],
            ),
        ])

    h = Harness(mixed_arcs)
    starts = HeldStarts(monkeypatch)
    await h.loaded("mixed-arcs")
    assert_lines([
        note("launched", 1, firing=1, transition="Work", launched_at=WHEN, tokens=[
            took("a", "Plain", "1"), took("t_all", "TAll", "3"), took("t_all", "TAll", "4"),
            took("r_one", "ROne", "5", "read"), took("r_all", "RAll", "7", "read"), took("r_all", "RAll", "8", "read"),
        ]),
        note("enabled", 1, transitions=told(Work=0), threads=thread_limit((1, 1))),
    ], (await h.send("fire", land=False))[:2])
    assert ids_by_place(result(await h.send("get_state"))) == {
        "Plain": ["2"], "TAll": [], "TEmpty": [], "ROne": ["5", "6"], "RAll": ["7", "8"], "Out": [],
    }
    for read in ("5", "6", "7", "8"):
        assert result(await h.send("get_token", {"id": read}))["id"] == read
    [line] = await h.send("get_token", {"id": "1"})
    assert line["error"]["code"] == "unknown_token"
    starts.open.set()
    lines = await h.land()
    assert methods(lines) == ["landed", "enabled"], "no read waited for the landing"


async def test_a_keyed_take_beside_a_plain_take_on_one_place_hands_over_both():
    """The two takes leave the place at two indices apart, or at the two at the
    front taken in the other order; either way the state while the transition
    function runs lacks exactly the two that ``launched`` names, as the place
    does after it."""
    def pair(first: int, second: int) -> int:
        return first + second

    @petri_net(name="multi-same-place")
    def multi_same_place(transition: str = "NonContig") -> Net:
        arcs = {
            # The front (10) by the plain arc, then 30 by the keyed one.
            "NonContig": [
                Arcs.take("first", "Nums"),
                Arcs.take("second", "Nums", filter=Filters.equal("v", 30)),
            ],
            # 20 by the keyed arc, then the front (10) by the plain one.
            "Contig": [
                Arcs.take("first", "Nums", filter=Filters.equal("v", 20)),
                Arcs.take("second", "Nums"),
            ],
        }
        return NetOperations.build([
            Place("Nums", int, [10, 20, 30, 40], keys={"v": Key(lambda x: x, kind=int)}),
            Place("Out", int),
            Transition(transition, pair, inputs=arcs[transition], outputs=[Arcs.output("out", "Out")]),
        ])

    for transition, tokens, left in (
        ("NonContig", [took("first", "Nums", "1"), took("second", "Nums", "3")], ["2", "4"]),
        ("Contig", [took("first", "Nums", "2"), took("second", "Nums", "1")], ["3", "4"]),
    ):
        h = Harness(multi_same_place)
        await h.loaded("multi-same-place", {"transition": transition})
        assert_lines([
            note("launched", 1, firing=1, transition=transition, launched_at=WHEN, tokens=tokens),
            note("enabled", 1, transitions=told(**{transition: 0}), threads=thread_limit((1, 1))),
        ], (await h.send("fire", land=False))[:2])
        assert ids_by_place(result(await h.send("get_state")))["Nums"] == left, transition
        await h.land()
        assert ids_by_place(result(await h.send("get_state")))["Nums"] == left, transition


async def test_arcs_paired_by_same_key_hand_over_what_the_order_names(monkeypatch):
    """The order taken is the one whose courier is there; the arc paired with the
    order by its courier takes that courier, and puts it back with one more load,
    a new token, and the read arc paired with it hands over that courier's entry."""
    def dispatch(order: Order, courier: Courier, info: Courier) -> Results:
        return Results(
            log=f"{order.oid}:{courier.name}:{info.name}", courier=courier.model_copy(update={"load": courier.load + 1}),
        )

    @petri_net(name="bound-handover")
    def bound_handover() -> Net:
        return NetOperations.build([
            Place(
                "Orders", Order,
                [Order(oid="o1", courier="missing"), Order(oid="o2", courier="bob")],
                keys=("courier",),
            ),
            Place(
                "Couriers", Courier,
                [Courier(name="alice"), Courier(name="bob")],
                keys=("name",),
            ),
            Place(
                "Directory", Courier,
                [Courier(name="carol"), Courier(name="bob")],
                keys=("name",),
            ),
            Place("Log", str),
            Transition(
                "Dispatch", dispatch,
                guard=Guards.all_of(
                    Guards.same_key(("order", "courier"), ("courier", "name")),
                    Guards.same_key(("order", "courier"), ("info", "name")),
                ),
                inputs=[
                    Arcs.take("order", "Orders"), Arcs.take("courier", "Couriers"), Arcs.read("info", "Directory"),
                ],
                outputs=[Arcs.output("log", "Log"), Arcs.output("courier", "Couriers")],
            ),
        ])

    h = Harness(bound_handover)
    starts = HeldStarts(monkeypatch)
    await h.loaded("bound-handover")
    assert_lines([
        note("launched", 1, firing=1, transition="Dispatch", launched_at=WHEN, tokens=[
            took("order", "Orders", "2"), took("courier", "Couriers", "4"), took("info", "Directory", "6", "read"),
        ]),
        note("enabled", 1, transitions=told(Dispatch=0), threads=thread_limit((1, 1))),
    ], (await h.send("fire", land=False))[:2])
    assert ids_by_place(result(await h.send("get_state"))) == {
        "Orders": ["1"], "Couriers": ["3"], "Directory": ["5", "6"], "Log": [],
    }
    for untouched in ("3", "5", "6"):
        assert result(await h.send("get_token", {"id": untouched}))["id"] == untouched
    [line] = await h.send("get_token", {"id": "4"})
    assert line["error"]["code"] == "unknown_token"
    starts.open.set()
    lines = await h.land()
    assert_lines([
        note("landed", 2, firing=1, transition="Dispatch", duration_ms=MS, produced=[
            made("log", "Log", "7", "'o2:bob:bob'"),
            made("courier", "Couriers", "8", '{"name":"bob","load":1}', keys={"name": "bob"}),
        ]),
    ], [line for line in lines if line.get("method") == "landed"])
    assert ids_by_place(result(await h.send("get_state")))["Couriers"] == ["3", "8"]


async def test_a_read_in_flight_lacks_the_keyed_taken_tokens_and_what_is_passed_on_goes_back_to_its_place(monkeypatch):
    """Two keyed takes from one place, and one from each of two others whose token
    the transition function passes on back: while the transition function runs the
    state lists the rest of each place in order and ``get_token`` answers at once,
    and once it lands the tokens passed on are back with their ids at their
    places."""
    def work(first: Item, second: Item, one: Item, other: Item) -> Results:
        return Results(done=first.name + second.name, one=PassOn(one), other=PassOn(other))

    @petri_net(name="two-keyed-takes")
    def two_keyed_takes() -> Net:
        return NetOperations.build([
            Place("Items", Item, [
                Item(name="k0", tag="keep"), Item(name="t1", tag="take-1"), Item(name="k2", tag="keep"),
                Item(name="t3", tag="take-2"), Item(name="k4", tag="keep"),
            ], keys=("tag",)),
            Place("Targets", Item, [
                Item(name="k5", tag="keep"), Item(name="m6", tag="mut"), Item(name="k7", tag="keep"),
            ], keys=("tag",)),
            Place("Others", Item, [
                Item(name="k8", tag="keep"), Item(name="m9", tag="mut"), Item(name="k10", tag="keep"),
            ], keys=("tag",)),
            Place("Done", str),
            Transition(
                "Work", work,
                inputs=[
                    Arcs.take("first", "Items", filter=Filters.equal("tag", "take-1")),
                    Arcs.take("second", "Items", filter=Filters.equal("tag", "take-2")),
                    Arcs.take("one", "Targets", filter=Filters.equal("tag", "mut")),
                    Arcs.take("other", "Others", filter=Filters.equal("tag", "mut")),
                ],
                outputs=[
                    Arcs.output("done", "Done"), Arcs.output("one", "Targets", passes_on="one"),
                    Arcs.output("other", "Others", passes_on="other"),
                ],
            ),
        ])

    h = Harness(two_keyed_takes)
    await h.loaded("two-keyed-takes")
    starts = HeldStarts(monkeypatch)
    assert_lines([
        note("launched", 1, firing=1, transition="Work", launched_at=WHEN, tokens=[
            took("first", "Items", "2"), took("second", "Items", "4"), took("one", "Targets", "7"),
            took("other", "Others", "10"),
        ]),
        note("enabled", 1, transitions=told(Work=0), threads=thread_limit((1, 1))),
    ], (await h.send("fire", land=False))[:2])
    shown = ids_by_place(result(await h.send("get_state")))
    assert (shown["Items"], shown["Targets"], shown["Others"]) == (["1", "3", "5"], ["6", "8"], ["9", "11"])
    for untouched in ("1", "3", "5", "6", "8", "9", "11"):
        assert result(await h.send("get_token", {"id": untouched}))["id"] == untouched
    for taken in ("7", "10"):
        [line] = await h.send("get_token", {"id": taken})
        assert line["error"]["code"] == "unknown_token"
    starts.open.set()
    lines = await h.land()
    [landed] = [line["params"] for line in lines if line.get("method") == "landed"]
    assert [[entry["arc"], entry["place"], entry["id"]] for entry in landed["produced"]] == [
        ["done", "Done", "12"], ["one", "Targets", "7"], ["other", "Others", "10"],
    ]
    shown = ids_by_place(result(await h.send("get_state")))
    assert (shown["Items"], shown["Targets"], shown["Others"]) == (
        ["1", "3", "5"], ["6", "7", "8"], ["9", "10", "11"],
    ), "each token passed on is back with its id at its place"


# --- start, quiescence, idle -----------------------------------------------------------------


async def test_start_runs_to_quiescence_and_stops():
    h = Harness(chain)
    await h.loaded("chain", {"n": 2})
    lines = await h.send("start")
    assert_lines([
        {"id": "2", "result": {"status": "started", "marking_stamp": 0, "running": True, "running_stamp": 1}},
        note("launched", 1, True, firing=1, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "1")]),
        note("enabled", 1, True, transitions=told(Double=0), threads=thread_limit((1, 1))),
        note("landed", 2, True, firing=1, transition="Double", produced=[made("output", "Output", "3", "2")],
             duration_ms=MS),
        note("enabled", 2, True, transitions=told(Double=1), threads=thread_limit()),
        note("launched", 3, True, firing=2, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "2")]),
        note("enabled", 3, True, transitions=told(Double=0), threads=thread_limit((1, 1))),
        note("landed", 4, True, firing=2, transition="Double", produced=[made("output", "Output", "4", "4")],
             duration_ms=MS),
        note("enabled", 4, True, transitions={}, threads=thread_limit()),
        note("execution_stopped", 4, running_stamp=2, reason="no_enabled_transitions", ended_because="at_rest",
             reasons=["at_rest"]),
    ], lines)
    assert not h.owner.running


async def test_stop_cancels_nothing_and_ends_the_run(monkeypatch):
    h = Harness(chain)
    await h.loaded("chain", {"n": 3})
    starts = HeldStarts(monkeypatch)
    assert methods(await h.send("start", land=False)) == ["result", "launched", "enabled"]
    [line] = await h.send("stop")
    assert line["result"]["running"] is False
    starts.open.set()
    lines = await h.land()
    assert methods(lines) == ["landed", "enabled"]  # landed and reported; nothing more launched
    assert h.pending == [] and not h.owner.running


async def test_a_continuous_net_goes_idle_once_per_spell():
    """``idle_since`` is told on the net's clock, here real on a source moved by hand."""
    source = ManualTime(NOW)
    h = Harness(watcher, real_time=source)
    await h.loaded("watcher")
    lines = await h.send("start")
    assert_lines([
        {"id": "2", "result": {"status": "started", "marking_stamp": 0, "running": True, "running_stamp": 1}},
        note("launched", 1, True, firing=1, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "1")]),
        note("enabled", 1, True, transitions=told(Double=0), threads=thread_limit((1, 1))),
        note("landed", 2, True, firing=1, transition="Double", produced=[made("output", "Output", "2", "2")],
             duration_ms=MS),
        note("enabled", 2, True, transitions={}, threads=thread_limit()),
        note("idle", 2, True, idle_since=ISO_NOW),
    ], lines)
    assert h.owner.running
    for _ in range(2):  # each request looks for a firing; the spell goes on, told once
        [answer] = await h.send("get_state")
        assert answer["result"]["running"] is True
    source.move_on(timedelta(seconds=5))
    lines = await h.send("inject", {"place": "Input", "token": 5})
    assert_lines([
        note("added", 3, True, place="Input", id="3", label="5"),
        note("enabled", 3, True, transitions=told(Double=1)),
        {"id": "5", "result": {"status": "injected", "id": "3", "marking_stamp": 3, "running": True, "running_stamp": 1}},
        note("launched", 4, True, firing=2, transition="Double", launched_at=WHEN, tokens=[took("x", "Input", "3")]),
        note("enabled", 4, True, transitions=told(Double=0), threads=thread_limit((1, 1))),
        note("landed", 5, True, firing=2, transition="Double", produced=[made("output", "Output", "4", "10")],
             duration_ms=MS),
        note("enabled", 5, True, transitions={}, threads=thread_limit()),
        note("idle", 5, True, idle_since="2026-10-03T09:15:07.413Z"),  # a new spell
    ], lines)


async def test_a_failure_while_running_stops_the_run():
    h = Harness(fails)
    await h.loaded("fails")
    lines = await h.send("start")
    assert_lines([
        {"id": "2", "result": {"status": "started", "marking_stamp": 0, "running": True, "running_stamp": 1}},
        note("launched", 1, True, firing=1, transition="Explode", launched_at=WHEN, tokens=[took("x", "In", "1")]),
        note("enabled", 1, True, transitions=told(Explode=0), threads=thread_limit((1, 1))),
        note("failed", 2, True, firing=1, transition="Explode", kind="transition_function", error="ValueError: cannot take 1",
             put_back=[back("x", "In", "1")]),
        note("enabled", 2, True, transitions=told(Explode=1), threads=thread_limit()),
        note("execution_stopped", 2, running_stamp=2, reason="transition_failed", error_type="ValueError",
             message="cannot take 1"),
    ], lines)
    assert not h.owner.running


def forge(toll_fails: bool):
    """``Toll``, async and gated by the event it is handed, is a running forge's own
    firing, failing once let go when ``toll_fails``; ``Strike``, async, is the host's,
    and fails on a 0 and lands on anything else once the gate is open. While ``Toll``
    is in flight the run launches nothing else, so ``Strike`` is the host's to fire."""
    gate = asyncio.Event()

    async def toll(x: int) -> int:
        await gate.wait()
        if toll_fails:
            raise ValueError("the bell cracked")
        return x

    async def strike(x: int) -> int:
        if x == 0:
            raise ValueError("the anvil split")
        await gate.wait()
        return x

    @petri_net(name="forge")
    def factory() -> Net:
        return NetOperations.build([
            Place("Bells", int, [1]), Place("Tolled", int), Place("Iron", int), Place("Struck", int),
            Transition("Toll", toll, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Tolled")]),
            Transition("Strike", strike, inputs=[Arcs.take("x", "Iron")], outputs=[Arcs.output("y", "Struck")]),
        ], exposed=True)

    return factory, gate


async def a_running_forge(toll_fails: bool, iron: int):
    """The forge loaded and started, ``Toll`` in flight, and ``Strike`` fired by the
    host with ``wait``, its answer waiting: the lines the fire gave."""
    factory, gate = forge(toll_fails)
    h = Harness(factory)
    await h.loaded("forge")
    assert methods(await h.send("start", land=False))[:2] == ["result", "launched"]
    await h.send("inject", {"place": "Iron", "token": iron}, land=False)
    lines = await h.send("fire", {"transition": "Strike", "wait": True}, land=False)
    assert methods(lines) == ["launched", "enabled"], "launched, its answer waiting for its end"
    return h, gate


async def test_the_answer_to_a_hosts_waited_fire_that_fails_while_running_comes_before_execution_stopped():
    """As in the Rust runner: the answer of the request whose firing failed, then
    the ``execution_stopped`` its failure gives (PROTOCOL.md §6.3)."""
    h, gate = await a_running_forge(toll_fails=False, iron=0)
    lines = await h.land(again=False)
    assert methods(lines) == ["failed", "enabled", "result", "execution_stopped"], lines
    answer, stopped = lines[2], lines[3]["params"]
    assert answer["id"] == "4" and answer["result"]["running"] is True
    assert [(f["transition"], f["status"]) for f in answer["result"]["firings"]] == [("Strike", "failed")]
    assert (stopped["reason"], stopped["error_type"], stopped["message"], stopped["running"]) == (
        "transition_failed", "ValueError", "the anvil split", False,
    )
    assert not h.owner.running
    gate.set()
    assert "landed" in methods(await h.land()), "Toll lands; nothing more launches"


async def test_the_answer_to_a_waited_fire_that_lands_with_the_runs_failing_firing_comes_before_execution_stopped():
    """The run's own firing fails in the same landing as the host's waited one
    lands: the host's answer first, then the ``execution_stopped`` the run's
    failure gives."""
    h, gate = await a_running_forge(toll_fails=True, iron=7)
    gate.set()
    for _ in range(10):  # both transition functions return before the landing
        await asyncio.sleep(0)
    lines = await h.land(again=False)
    said = methods(lines)
    assert said[-2:] == ["result", "execution_stopped"] and {"failed", "landed"} <= set(said), said
    assert said.index("failed") < said.index("result") and said.index("landed") < said.index("result")
    answer, stopped = lines[-2], lines[-1]["params"]
    assert answer["id"] == "4" and answer["result"]["running"] is True
    assert [(f["transition"], f["status"]) for f in answer["result"]["firings"]] == [("Strike", "landed")]
    assert (stopped["reason"], stopped["error_type"], stopped["message"]) == (
        "transition_failed", "ValueError", "the bell cracked",
    )
    assert not h.owner.running


# --- generations and stamps --------------------------------------------------------------


async def test_a_failed_firing_leaves_last_landed_as_it_was():
    h = Harness(lands_then_fails)
    await h.loaded("lands-then-fails")
    assert fired(await h.send("fire", {"wait": True}))["status"] == "landed"
    assert fired(await h.send("fire", {"wait": True}))["status"] == "failed"
    [line] = await h.send("get_state")
    progress = line["result"]["progress"]
    assert progress["counts"] == {"reserved": 2, "launched": 2, "landed": 1, "failed": 1}
    assert progress["last_landed"] == "Double"


async def test_generation_rises_on_load_and_reset_and_the_stamp_never_resets():
    h = Harness(chain)
    await h.loaded("chain", {"n": 1})
    await h.send("fire", {"wait": True})  # stamp 2: launched, then landed
    lines = await h.send("reset")
    assert lines == [
        note("reloaded", 2, generation=2, reason="reset"),
        {"id": "3", "result": {"status": "reset", "generation": 2, "marking_stamp": 2, **AT_REST}},
    ]
    [line] = await h.send("get_state")
    state = line["result"]
    assert state["generation"] == 2 and state["marking_stamp"] == 2
    assert state["marking"]["places"]["Input"]["tokens"] == [{"id": "1", "label": "1"}]  # same params, fresh ids
    assert state["progress"]["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}
    assert state["progress"]["last_landed"] is None
    lines = await h.send("load", {"net": "chain", "params": {"n": 2}})
    assert lines[-1]["result"] == {"status": "loaded", "generation": 3, "marking_stamp": 2, **AT_REST}
    lines = await h.send("inject", {"place": "Input", "token": 4})
    assert lines[0]["params"]["marking_stamp"] == 3
    [line] = await h.send("get_log")
    assert line["result"]["entries"] == []  # the log belongs to a generation


async def test_load_while_running_replaces_the_run():
    h = Harness(watcher, chain)
    await h.loaded("watcher")
    await h.send("start")
    assert h.owner.running
    lines = await h.send("load", {"net": "chain"})
    assert lines[0]["params"]["running"] is True  # load_progress: the old net was still running
    assert lines[1] == note("reloaded", 2, running_stamp=2, generation=2, reason="load")
    assert not h.owner.running


# --- running and its stamp -------------------------------------------------------------------


def runs(lines):
    """``(running, running_stamp)`` as each line tells it, a notification or a result, and
    a ``nested`` as its wrapper and its event both do."""
    found = []
    for line in lines:
        body = line["params"] if "method" in line else line["result"]
        found.append((body["running"], body["running_stamp"]))
        if line.get("method") == "nested":
            inner = body["event"]["params"]
            assert (inner["running"], inner["running_stamp"]) == found[-1], line
    return found


def judged(x: int) -> int:
    return x


def undecided(x: int) -> bool:
    raise LookupError("the guard broke")


@petri_net(name="undecided")
def undecided_net():
    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Judge", judged, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], guard=Guards.function(undecided)),
    ])


@petri_net(name="berths", mode="24/7")
def berths():
    """``Moor`` waits for its launch, so a run reserves it and idles."""
    return NetOperations.build([
        Place("Quay", int, [1]), Place("Moored", int),
        Transition("Moor", judged, inputs=[Arcs.take("x", "Quay")], outputs=[Arcs.output("y", "Moored")],
                   waits_for_launch=True),
    ])


async def test_running_stamp_counts_the_changes_of_running_and_no_request():
    """§4: 0 until the first ``start``; a ``start`` of a running net and a ``stop`` of one at
    rest change nothing."""
    h = Harness(watcher)
    assert runs(await h.loaded("watcher")) == [(False, 0)] * 3
    told = [runs(await h.send(method))[0] for method in ("start", "start", "stop", "stop")]
    assert told == [(True, 1), (True, 1), (False, 2), (False, 2)]
    assert runs(await h.send("get_state")) == [(False, 2)]
    assert runs(await h.send("start"))[0] == (True, 3)


@pytest.mark.parametrize("factory, net, reason", [
    (chain, "chain", "no_enabled_transitions"), (fails, "fails", "transition_failed"),
    (undecided_net, "undecided", "transition_failed"),
], ids=["ends by itself", "a firing fails", "its choice fails"])
async def test_the_end_of_a_run_raises_running_stamp_by_one_as_it_is_told(factory, net, reason):
    h = Harness(factory)
    await h.loaded(net)
    *before, stopped = await h.send("start")
    assert (stopped["method"], stopped["params"]["reason"]) == ("execution_stopped", reason)
    assert set(runs(before)) == {(True, 1)} and runs([stopped]) == [(False, 2)]
    assert runs(await h.send("get_state")) == [(False, 2)]


@pytest.mark.parametrize("method, params", [("reset", {}), ("load", {"net": "berths"})])
async def test_a_reset_or_load_ends_the_run_before_it_tells_anything_else(method, params):
    """§6.3: the run ends first, so the line of the reservation it cancels says
    ``running: false`` already, at the raised stamp, and so does every line after it but
    a ``load_progress``, written before the net is built. The stamp goes on."""
    h = Harness(berths)
    await h.loaded("berths")
    assert methods(await h.send("start")) == ["result", "reserved", "enabled", "idle"]
    lines = await h.send(method, params)
    building = [line for line in lines if line.get("method") == "load_progress"]
    assert len(building) == (method == "load") and set(runs(building)) <= {(True, 1)}
    rest = lines[len(building):]
    assert methods(rest) == ["failed", "enabled", "reloaded", "result"]
    assert rest[0]["params"]["kind"] == "cancelled"
    assert runs(rest) == [(False, 2)] * 4
    assert runs(await h.send("start"))[0] == (True, 3), "the stamp goes on in the net built next"


async def test_a_reset_ends_the_run_before_an_answer_that_waited_is_written():
    """As above with firings in flight, the run's own and the host's, whose waiting answer
    is written as the reset cancels them."""
    h, _gate = await a_running_forge(toll_fails=False, iron=7)
    lines = await h.send("reset", land=False)
    assert methods(lines).count("failed") == 2 and methods(lines)[-1] == "result"
    assert set(runs(lines)) == {(False, 2)}, lines
    await h.land()


async def test_a_load_refused_leaves_the_run_and_its_stamp():
    h = Harness(watcher, broken)
    await h.loaded("watcher")
    await h.send("start")
    building, refused = await h.send("load", {"net": "broken"})
    assert runs([building]) == [(True, 1)] and refused["error"]["code"] == "load_failed"
    assert runs(await h.send("get_state")) == [(True, 1)]


@petri_net(name="desk", mode="24/7", controls={
    "add": ControlSpec.inject("In", lambda _clicked: 3, "Add"),
    "sign": ControlSpec.launch("Sign", "Sign"),
    "idle": ControlSpec("", "button", "Idle", lambda _clicked: None),
})
def desk():
    """A run fires ``Move`` until ``In`` is empty, reserves ``Sign``, and idles."""
    return NetOperations.build([
        Place("Shelf", int, [1]), Place("In", int, [2], port=True), Place("Out", int),
        Place("Forms", int, [4]), Place("Signed", int), QuantitativePlace("Till", "whole", 20, port=True),
        Transition("Move", judged, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Sign", judged, inline=True, inputs=[Arcs.take("x", "Forms")],
                   outputs=[Arcs.output("y", "Signed")], waits_for_launch=True),
    ], params={"offset": 0})


# A request of every method but ``describe`` and ``shutdown`` that the desk answers with a
# result, whether or not it runs; the ``press`` of each shape of answer.
ANSWERED = [
    ("load", {"net": "desk"}), ("reset", {}), ("start", {}), ("stop", {}), ("fire", {}), ("step", {}),
    ("launch", {"transition": "Sign"}), ("cancel", {"transition": "Sign"}), ("press", {"control": "add"}),
    ("press", {"control": "sign"}), ("press", {"control": "idle"}), ("inject", {"place": "In", "token": 5}),
    ("switch_on", {"transition": "Move"}), ("switch_off", {"transition": "Move"}),
    ("set_param", {"param": "offset", "value": 1}), ("advance", {"by": 1}), ("set_clock_rate", {"rate": 0}),
    ("get_state", {}), ("get_place_tokens", {"place": "Shelf"}), ("get_token", {"id": "1"}), ("get_log", {}),
    ("query", {}), ("distinct", {"key": "size"}), ("set_filter", {}),
    ("remove_amount", {"place": "Till", "amount": 5}), ("set_amount", {"place": "Till", "amount": 5}),
]


async def at_the_desk(running: bool) -> Harness:
    """The desk loaded on a clock that stands still, ``Sign`` reserved, by its run when
    ``running``."""
    h = Harness(desk)
    [*_, answer] = await h.send("load", {
        "net": "desk", "clock": {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z"},
    })
    assert "result" in answer, answer
    lines = await h.send("start") if running else await h.send("fire", {"transition": "Sign"})
    assert "reserved" in methods(lines) and h.owner.running is running
    return h


@pytest.mark.parametrize("running", [False, True], ids=["at rest", "running"])
@pytest.mark.parametrize("method, params", ANSWERED, ids=[" ".join([m, p.get("control", "")]).strip() for m, p in ANSWERED])
async def test_every_result_carries_running_and_its_stamp(method, params, running):
    """§6: whatever is asked, the answer says whether the net runs once it was done."""
    h = await at_the_desk(running)
    [answer] = [line for line in await h.send(method, params) if "result" in line]
    ends, begins = method in ("load", "reset", "stop"), method == "start"
    after = (False, 2) if running and ends else (True, 1) if running or begins else (False, 0)
    assert runs([answer]) == [after], answer


async def test_only_describe_and_shutdown_say_nothing_of_running():
    assert {method for method, _params in ANSWERED} == METHODS - {"describe", "shutdown"}, "every other method is asked"
    h = await at_the_desk(running=True)
    for method in ("describe", "shutdown"):
        said = result(await h.send(method))
        assert "running" not in said and "running_stamp" not in said, method


async def test_a_heartbeat_carries_running_and_its_stamp():
    h = Harness(watcher)
    await h.loaded("watcher")
    for method, told in (("start", (True, 1)), ("stop", (False, 2)), ("stop", (False, 2))):
        await h.send(method)
        assert runs([Gauges.of(h.owner).heartbeat()]) == [told]


# --- input -----------------------------------------------------------------------------------


async def test_inject_decodes_per_place_type_and_reports_added():
    h = Harness(parcels)
    await h.loaded("parcels")
    lines = await h.send("inject", {"place": "Sorted", "token": {"id": 9, "weight": 1, "fill": "blue"}})
    assert lines == [
        note("added", 1, place="Sorted", id="4", label='{"id":9,"weight":1,"fill":"blue"}', fill="#3b82f6"),
        {"id": "2", "result": {"status": "injected", "id": "4", "marking_stamp": 1, **AT_REST}},
    ]


async def test_inject_errors():
    h = Harness(parcels, opaque, chain)
    await h.loaded("parcels")
    for params, code in [
        ({"place": "Nowhere", "token": 1}, "unknown_place"),
        ({"place": "Sorted", "token": {"id": "nine"}}, "invalid_token"),
        ({"place": "Sorted"}, "invalid_params"),
        ({"token": 1}, "invalid_params"),
    ]:
        [line] = await h.send("inject", params)
        assert line["error"]["code"] == code, (params, line)
    await h.loaded("opaque")
    [line] = await h.send("inject", {"place": "Things", "token": "a"})
    assert line["error"]["code"] == "not_serializable"
    await h.loaded("chain")
    # Scalars are as strict as models: no numeric strings, no floats for an
    # int, no bools for a number (the same answers the Rust runner gives).
    for token in ("seven", "9", 1.5, 2.0, True, None, [1]):
        [line] = await h.send("inject", {"place": "Input", "token": token})
        assert line["error"]["code"] == "invalid_token", token
    lines = await h.send("inject", {"place": "Input", "token": 2})
    assert lines[-1]["result"]["status"] == "injected"


async def test_enabled_is_sent_only_when_it_changes():
    h = Harness(chain)
    await h.loaded("chain", {"n": 1})
    lines = await h.send("switch_off", {"transition": "Double"})
    assert lines == [
        note("switched", 1, transition="Double", switched_on=False),
        note("enabled", 1, transitions=told(Double=0)),
        {"id": "2", "result": {"marking_stamp": 1, **AT_REST}},
    ]
    assert await h.send("switch_off", {"transition": "Double"}) == [{"id": "3", "result": {"marking_stamp": 1, **AT_REST}}]
    [line] = await h.send("get_state")
    assert line["result"]["transitions"]["Double"]["switched_on"] is False
    assert (await h.send("fire"))[-1]["result"]["firings"] == []  # a switched-off transition is not chosen
    lines = await h.send("switch_on", {"transition": "Double"})
    assert lines == [
        note("switched", 2, transition="Double", switched_on=True),
        note("enabled", 2, transitions=told(Double=1)),
        {"id": "6", "result": {"marking_stamp": 2, **AT_REST}},
    ]
    lines = await h.send("inject", {"place": "Input", "token": 3})  # still enabled: no enabled line
    assert methods(lines) == ["added", "result"]
    [line] = await h.send("switch_on", {"transition": "Nope"})
    assert line["error"]["code"] == "unknown_transition"
    [line] = await h.send("switch_on", {})
    assert line["error"]["code"] == "invalid_params"


async def test_set_param_sets_a_net_parameter_and_no_constant_of_a_transition():
    """A transition's constants are fixed when the net is built:
    a ``set_param`` that names a transition is refused, whatever else it says, and
    the transition function reads the built value; a net parameter is set."""
    h = Harness(tunable)
    await h.loaded("tunable")
    for params in [
        {"param": "factor", "value": 5, "transition": "Scale"},
        {"param": "factor", "value": 5, "transition": "Nope"},
        {"param": "offset", "value": 5, "transition": "Scale"},
        {"param": "x", "value": 5, "transition": "Scale"},
        {"param": "factor", "value": "big", "transition": "Scale"},
        {"param": "factor", "transition": "Scale"},
        {"param": "factor", "value": 5, "transition": 7},
    ]:
        [line] = await h.send("set_param", params)
        assert line["error"]["code"] == "invalid_params", (params, line)
        message = line["error"]["message"]
        assert "constant is fixed when the net is built" in message and "net parameter" in message, message
    lines = await h.send("fire", {"wait": True})
    assert methods(lines) == ["launched", "enabled", "landed", "enabled", "result"]
    assert lines[2]["params"]["produced"] == [made("out", "Out", "2", "12")], "3 times the built constant 4"
    lines = await h.send("set_param", {"param": "offset", "value": 5})
    assert methods(lines) == ["param_changed", "result"]
    assert lines[0]["params"] == {"param": "offset", "marking_stamp": lines[0]["params"]["marking_stamp"],
                                  "running": False, "running_stamp": 0}, "names the net parameter, and no transition"
    assert methods(await h.send("inject", {"place": "In", "token": 1})) == ["added", "enabled", "result"]
    lines = await h.send("fire", {"wait": True})
    assert lines[-3]["params"]["produced"] == [made("out", "Out", "4", "9")], "1 times 4, plus the offset 5"
    for params in [
        {"param": "factor", "value": 5},  # a constant is no net parameter
        {"param": "offset"},
        {"param": "offset", "value": "big"},
    ]:
        [line] = await h.send("set_param", params)
        assert line["error"]["code"] == "invalid_params", (params, line)


# --- a transition function's direct edit and async transition functions -------------------


@petri_net(name="grower")
def grower():
    log = Place("Log", int, [0])

    def grow(x: int) -> int:
        log.tokens.append(x)  # refused: a place's tokens change only through the library
        return x

    return NetOperations.build([
        log,
        Place("In", int, [7]),
        Place("Out", int),
        Transition("Grow", grow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
    ])


async def test_a_transition_function_that_resizes_a_place_directly_fails_its_firing_and_nothing_is_resynced():
    h = Harness(grower)
    await h.loaded("grower")
    lines = await h.send("fire", {"wait": True})
    assert methods(lines) == ["launched", "enabled", "failed", "enabled", "result"]
    assert lines[2]["params"]["kind"] == "transition_function" and "change only through the library" in lines[2]["params"]["error"]
    [line] = await h.send("get_place_tokens", {"place": "Log"})
    assert [t["label"] for t in line["result"]["tokens"]] == ["0"]


async def halve(x: int) -> int:
    await asyncio.sleep(0)
    return x // 2


@petri_net(name="async-function")
def async_function():
    return NetOperations.build([
        Place("In", int, [8]),
        Transition("Halve", halve, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


async def test_an_async_transition_function_fires_on_the_loop():
    h = Harness(async_function)
    await h.loaded("async-function")
    lines = await h.send("fire", {"wait": True})
    # An async transition function runs on no thread: the threads in use never move.
    assert methods(lines) == ["launched", "enabled", "landed", "result"]
    assert "threads" not in lines[1]["params"]
    assert lines[2]["params"]["produced"] == [made("out", "Out", "2", "4")]


class Halver:
    """A callable object whose ``__call__`` is a coroutine function: an async transition function."""

    async def __call__(self, x: int) -> int:
        return await halve(x)


def thirds(x: int) -> int:
    return x // 3


@petri_net(name="three-ways")
def three_ways():
    return NetOperations.build([
        Place("In", int, [8]),
        Transition("On A Thread", thirds, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Transition("Inline", thirds, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")], inline=True),
        Transition("Coroutine", halve, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Transition("Callable", Halver(), inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


async def test_the_topology_says_how_each_transition_function_runs_and_no_message_says_inline():
    """``runs`` (PROTOCOL.md §5.1, version 4) in place of ``inline``: ``"thread"``,
    ``"inline"`` or ``"async"``, a callable object whose ``__call__`` is a coroutine
    function among the async ones."""
    h = Harness(three_ways)
    described = await h.send("describe")
    loaded = await h.loaded("three-ways")
    [state] = await h.send("get_state")
    transitions = state["result"]["topology"]["transitions"]
    assert [(t["name"], t["runs"]) for t in transitions] == [
        ("On A Thread", "thread"), ("Inline", "inline"), ("Coroutine", "async"), ("Callable", "async"),
    ]
    assert state["result"]["protocol_version"] == described[0]["result"]["protocol_version"] == 4
    fired = await h.send("fire", {"transition": "Callable", "wait": True})
    assert methods(fired) == ["launched", "enabled", "landed", "result"]
    assert "threads" not in fired[1]["params"], "an async launch changes no threads in use"
    every = json.dumps([described, loaded, state, fired])
    assert '"inline":' not in every


# --- an example from examples/ ---------------------------------------------------------------

# The README quickstart runs as a script (it fires its own net at import); the
# runner hosts a factory that builds the same net from its definitions.
QUICKSTART = runpy.run_path(str(Path(__file__).resolve().parent.parent / "examples" / "quickstart.py"))


@petri_net(name="quickstart", description="The README quickstart")
def quickstart_net():
    arcs = QUICKSTART["Arcs"]
    return QUICKSTART["NetOperations"].build([
        QUICKSTART["Place"]("Input", int, [1, 2, 3]),
        QUICKSTART["Transition"](
            "Double", QUICKSTART["double"], inputs=[arcs.take("x", "Input")], outputs=[arcs.output("doubled", "Output")],
        ),
        QUICKSTART["Place"]("Output", int),
    ])


async def test_the_quickstart_net_runs_to_the_readme_marking():
    h = Harness(quickstart_net)
    await h.loaded("quickstart")
    lines = await h.send("start")
    assert methods(lines) == (
        ["result"] + ["launched", "enabled", "landed", "enabled"] * 3 + ["execution_stopped"]
    )
    [line] = await h.send("get_place_tokens", {"place": "Output"})
    assert [t["label"] for t in line["result"]["tokens"]] == ["2", "4", "6"]
