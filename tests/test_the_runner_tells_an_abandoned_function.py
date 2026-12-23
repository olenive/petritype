"""The protocol runner and a firing's real-time limit. Its
topology shows how each transition's function ``runs`` and its ``real_time_limit``. A firing
that runs out of time is told ``failed`` of kind ``timed_out``, and its function, still
running on its thread, is abandoned: the net's state lists it under ``abandoned``,
``fire``, ``step``, ``start`` and a ``press`` that fires are refused
``function_still_running``, a ``reset`` does not lift that, and ``function_returned``
is told when it returns, after which the net launches again; after a ``reset`` both
name the generation the firing was of. A synchronous transition function runs on a thread
unless its transition declares it inline, in the runner too."""

import asyncio
import datetime
import threading

import pytest
import pytest_asyncio

from petritype import (
    Arcs, ControlSpec, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Transition, petri_net,
)
from petritype.runner.owner import Owner, Returned
from petritype.runner.registry import Registry
from firing_helpers import HeldStarts

pytestmark = pytest.mark.asyncio

LIMIT = 0.03

GATE = threading.Event()
BEGUN = threading.Event()
THREADS: list = []


class Cracked(Exception):
    """A pot that breaks after its firing has failed."""


def drying(pot: str) -> PassOn[str]:
    """Says it has begun, then waits for ``GATE``, far past its limit; a cracked pot
    cracks then."""
    BEGUN.set()
    GATE.wait(5)
    if pot.startswith("Cracked"):
        raise Cracked(f"{pot} cracked as it cooled")
    return PassOn(pot)


def noting(pot: str) -> PassOn[str]:
    THREADS.append(threading.current_thread())
    return PassOn(pot)


@petri_net(name="drying-room", controls={"dry": ControlSpec.fire("Dry", "Dry")})
def drying_room() -> Net:
    return NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str), Place("Desk", str, ["Note"]),
        Transition("Dry", drying, inputs=[Arcs.take("pot", "Rack")],
                   outputs=[Arcs.output("pot", "Shelf", passes_on="pot")], real_time_limit=LIMIT),
        Transition("Note", noting, inputs=[Arcs.take("pot", "Desk")],
                   outputs=[Arcs.output("pot", "Shelf", passes_on="pot")], inline=True),
    ], real_time_limit=7, exposed=True)


@petri_net(name="cracking-room")
def cracking_room() -> Net:
    """``Dry`` for a cracked teapot, which cracks once its firing has run out of time;
    and ``Sweep``, whose function, once its firing has, puts a shard on the shelf of
    its own net, which is refused, the refusal let go on out of it."""
    built: list[Net] = []

    def sweep(dust: str) -> PassOn[str]:
        BEGUN.set()
        GATE.wait(5)
        NestedNets.put(built[0], "Shelf", ["Shard"])
        return PassOn(dust)

    net = NetOperations.build([
        Place("Rack", str, ["Cracked teapot"]), Place("Floor", str, ["Dust"]), Place("Shelf", str),
        Transition("Dry", drying, inputs=[Arcs.take("pot", "Rack")],
                   outputs=[Arcs.output("pot", "Shelf", passes_on="pot")], real_time_limit=LIMIT),
        Transition("Sweep", sweep, inputs=[Arcs.take("dust", "Floor")],
                   outputs=[Arcs.output("dust", "Shelf", passes_on="dust")], real_time_limit=LIMIT),
    ], exposed=True)
    built.append(net)
    return net


class Runner:
    """Feeds the owner, lands every launch at once, and keeps what it hands over to
    await as functions are abandoned. Its nets count real time moved by hand
    (``source``): a transition function that has not begun when its firing runs out
    of time never runs, so a test moves it past a limit only once the transition
    function has begun."""

    def __init__(self):
        self.source = ManualTime(datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc))
        self.owner = Owner(Registry.from_factories([drying_room, cracking_room]), real_time=self.source)
        self.next_id = 0
        self.returning: list = []

    async def _follow(self, out) -> list[dict]:
        lines = list(out.lines)
        self.returning.extend(out.returning)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            self.returning.extend(out.returning)
            queue.extend(out.launches)
        return lines

    async def send(self, method: str, params: dict | None = None) -> list[dict]:
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method, "params": params or {}}
        return await self._follow(await self.owner.handle(request))

    async def returned(self) -> list[dict]:
        returned = await asyncio.wait_for(self.returning.pop(0), 2.0)
        assert isinstance(returned, Returned)
        return await self._follow(await self.owner.function_returned(returned))


def methods(lines: list[dict]) -> list[str]:
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


@pytest_asyncio.fixture
async def runner():
    GATE.clear()
    BEGUN.clear()
    THREADS.clear()
    runner = Runner()
    await runner.send("load", {"net": "drying-room", "threads": 4})
    yield runner
    GATE.set()
    for waiting in runner.returning:
        await asyncio.wait_for(waiting, 2.0)


async def timed_out(runner: Runner) -> list[dict]:
    pressing = asyncio.ensure_future(runner.send("press", {"control": "dry"}))
    assert await asyncio.to_thread(BEGUN.wait, 5), "the transition function began"
    runner.source.move_on(datetime.timedelta(seconds=1))
    lines = await pressing
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert failed["params"]["kind"] == "timed_out" and failed["params"]["firing"] == 1
    assert "real_time_limit of 0.03 s" in failed["params"]["error"]
    assert len(runner.returning) == 1
    return lines


def told(lines: list[dict]) -> list[dict]:
    return [line["params"]["transitions"] for line in lines if line.get("method") == "enabled"]


async def test_the_topology_shows_how_each_transition_function_runs_and_its_limit(runner):
    [line] = await runner.send("get_state")
    transitions = line["result"]["topology"]["transitions"]
    assert [(t["name"], t["runs"], t["real_time_limit"]) for t in transitions] == [
        ("Dry", "thread", LIMIT), ("Note", "inline", 7.0),
    ]
    assert line["result"]["abandoned"] == []


async def test_an_inline_transition_function_runs_on_the_runners_own_thread_and_another_on_a_thread_of_its_own(runner):
    await runner.send("switch_off", {"transition": "Dry"})
    lines = await runner.send("step")
    assert [firing["transition"] for firing in lines[-1]["result"]["firings"]] == ["Note"]
    assert THREADS == [threading.current_thread()]


async def test_a_timed_out_firing_is_told_and_its_function_holds_the_net_until_it_returns(runner):
    lines = await timed_out(runner)
    # The press is answered at launch; the time-out is told when the limit passes.
    assert methods(lines) == ["launched", "enabled", "result", "failed", "enabled"]
    waiting = {"Dry": {"enabling_degree": 0, "waiting_for_free_token": True, "firable": True,
                       "waiting_for_thread": False}}
    in_flight = {"Dry": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                         "waiting_for_thread": False}}
    assert told(lines) == [in_flight, waiting], (
        "the token it put back is in use while its function runs"
    )
    assert lines[3]["params"]["kind"] == "timed_out" and lines[3]["params"]["abandoned"] is True
    [state] = await runner.send("get_state")
    [entry] = state["result"]["abandoned"]
    assert entry == {"firing": 1, "transition": "Dry", "kind": "timed_out", "launched_at": entry["launched_at"]}
    assert state["result"]["marking"]["places"]["Rack"]["count"] == 1, "its token is back"
    held = state["result"]["marking"]["places"]["Rack"]["tokens"][0]["held_by"]
    assert held == [{"firing": 1, "transition": "Dry"}], "and kept by the function"
    dry = state["result"]["transitions"]["Dry"]
    assert (dry["enabled"], dry["enabling_degree"], dry["waiting_for_free_token"], dry["firable"]) == (
        True, 0, True, True,
    ), "firable as usual while the net refuses every launch"
    for method, params in (("fire", {}), ("fire", {"transition": "Note"}), ("step", {}), ("start", {}),
                           ("press", {"control": "dry"})):
        [refused] = await runner.send(method, params)
        assert refused["error"]["code"] == "function_still_running", method
        assert refused["error"]["message"].split(" is refused: ", 1)[1] == (
            "the function of firing 1 of transition 'Dry' has not returned, and neither its net, the nets around it "
            "nor the nets inside them launch anything until it returns: it was abandoned when its firing ran out of "
            "time"
        ), method
    [running] = await runner.send("get_state")
    assert running["result"]["running"] is False
    assert methods(await runner.send("inject", {"place": "Desk", "token": "Memo"})) == ["added", "result"]
    GATE.set()
    lines = await runner.returned()
    assert [line["method"] for line in lines] == ["function_returned", "enabled"]
    assert lines[0]["params"]["firing"] == 1 and lines[0]["params"]["transition"] == "Dry"
    assert "error" not in lines[0]["params"], "it raised nothing"
    assert told(lines) == [{"Dry": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                                    "waiting_for_thread": False}}], "its token is free"
    [state] = await runner.send("get_state")
    assert state["result"]["abandoned"] == []
    lines = await runner.send("fire", {"transition": "Note", "wait": True})
    assert lines[-1]["result"]["firings"][0]["status"] == "landed"


async def test_a_reset_does_not_lift_the_refusal(runner):
    await timed_out(runner)
    assert methods(await runner.send("reset")) == ["reloaded", "result"]
    [state] = await runner.send("get_state")
    [entry] = state["result"]["abandoned"]
    assert entry == {"firing": 1, "transition": "Dry", "kind": "timed_out", "launched_at": entry["launched_at"],
                     "generation": 1}
    [refused] = await runner.send("fire")
    assert refused["error"]["code"] == "function_still_running"
    assert state["result"]["threads"]["in_use"] == [[1, 1]], "it holds its thread in the net built next"
    GATE.set()
    lines = await runner.returned()
    assert [line["method"] for line in lines] == ["function_returned", "enabled"]
    assert lines[0]["params"]["generation"] == 1, "the firing was of the generation the reset replaced"
    assert lines[1]["params"]["threads"]["in_use"] == [], "its thread given back as its return is told"
    lines = await runner.send("fire", {"transition": "Note", "wait": True})
    assert lines[-1]["result"]["firings"][0]["firing"] == 2


async def test_a_firing_out_of_time_before_its_thread_called_the_function_is_told_as_one_that_ran(
    runner, monkeypatch: pytest.MonkeyPatch,
):
    """The transition function's thread is held back from calling it (``HeldStarts``)
    until its firing has run out of time: the wire tells the same lines as for a
    function that runs on, the net refuses to launch until the thread lets go of it,
    which is told as its return, and the function never runs."""
    held = HeldStarts(monkeypatch)
    pressing = asyncio.ensure_future(runner.send("press", {"control": "dry"}))
    await held.at_the_gate()
    runner.source.move_on(datetime.timedelta(seconds=1))
    lines = await pressing
    assert methods(lines) == ["launched", "enabled", "result", "failed", "enabled"]
    assert lines[3]["params"]["kind"] == "timed_out" and lines[3]["params"]["abandoned"] is True
    assert len(runner.returning) == 1
    [state] = await runner.send("get_state")
    [entry] = state["result"]["abandoned"]
    assert entry == {"firing": 1, "transition": "Dry", "kind": "timed_out", "launched_at": entry["launched_at"]}
    held_by = state["result"]["marking"]["places"]["Rack"]["tokens"][0]["held_by"]
    assert held_by == [{"firing": 1, "transition": "Dry"}], "its token is back, and kept by the function"
    [refused] = await runner.send("fire", {"transition": "Note"})
    assert refused["error"]["code"] == "function_still_running"
    held.open.set()
    lines = await runner.returned()
    assert [line["method"] for line in lines] == ["function_returned", "enabled"]
    assert lines[0]["params"]["firing"] == 1 and lines[0]["params"]["transition"] == "Dry"
    assert "error" not in lines[0]["params"], "it raised nothing"
    assert not BEGUN.is_set(), "the function never ran"
    lines = await runner.send("fire", {"transition": "Note", "wait": True})
    assert lines[-1]["result"]["firings"][0]["status"] == "landed"


async def fired_out_of_time(runner: Runner, transition: str) -> None:
    """Fire ``transition`` of the cracking room and, once its transition function
    has begun, move real time past its limit: its firing fails, its function
    abandoned."""
    firing = asyncio.ensure_future(runner.send("fire", {"transition": transition}))
    assert await asyncio.to_thread(BEGUN.wait, 5), "the transition function began"
    runner.source.move_on(datetime.timedelta(seconds=1))
    lines = await firing
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert failed["params"]["kind"] == "timed_out" and failed["params"]["abandoned"] is True


async def test_a_function_that_raises_once_abandoned_is_told_returned_with_its_error(runner):
    await runner.send("load", {"net": "cracking-room", "threads": 4})
    await fired_out_of_time(runner, "Dry")
    GATE.set()
    lines = await runner.returned()
    assert [line["method"] for line in lines] == ["function_returned", "enabled"]
    params = lines[0]["params"]
    assert list(params) == ["firing", "transition", "error", "marking_stamp", "running", "running_stamp"]
    assert (params["firing"], params["transition"], params["error"]) == (
        1, "Dry", "Cracked: Cracked teapot cracked as it cooled",
    )


async def test_a_refusal_it_raises_is_worded_as_the_runner_names_the_net(runner):
    """As in a ``failed``, the runner names the net as its requests address it."""
    await runner.send("load", {"net": "cracking-room", "threads": 4})
    await fired_out_of_time(runner, "Sweep")
    GATE.set()
    lines = await runner.returned()
    assert lines[0]["params"]["error"] == (
        "ReadOnlyError: a put at place 'Shelf' on net 'cracking-room' is refused: the abandoned transition function "
        "of firing 1 of transition 'Sweep' asked for it, and its firing ran out of time: a transition function changes "
        "no net of its tree once abandoned, since what it writes was to land with its firing, which will not land."
    )
    [state] = await runner.send("get_state")
    assert state["result"]["marking"]["places"]["Shelf"]["count"] == 0, "nothing it wrote landed"
