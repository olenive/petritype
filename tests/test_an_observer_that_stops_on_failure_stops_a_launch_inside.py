"""An observer attached with ``stop_on_failure`` that raises as it is told of a launch or
a reservation in a net inside has its error go on out of the call that made it, as for one
in the net itself (``NetOperations.observe``): from a fire, a step, a launch, a turn and
a run of each mode, whether it observes the loaded net or the net inside. The launch or
the reservation stands and is told, an inline function's firing lands, and one on a
thread is in flight until the next call, or lands as the run ends. It was the net's turn
inside. On the wire a ``fire`` is answered ``net_function_failed`` after what it did, and
takes its number. Such an error was lost, and the call went on.

A function on a thread or as a task waits at a gate that only its test, or the observer,
opens, a second at most, reached only where the call waits for it."""

import asyncio
import datetime
import threading
from typing import Any, Awaitable, Callable, Optional

import pytest

from petritype import (
    Arcs, ExecutionMode, Landed, Launched, NestedNets, Net, NetOperations, Place, Reserved, RunContext, Runner,
    SubnetPlace, Timings, Transition, TryFailed, petri_net,
)
from tests.test_runner_owner import Harness

RUNS = {"sequential run": ExecutionMode.SEQUENTIAL, "concurrent run": ExecutionMode.CONCURRENT}


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot, in ``net``; ``outer`` holds it, ``depth`` nets
    down, or is it with none. ``Dry`` runs ``runs``, ``"inline"``, ``"thread"`` or
    ``"async"``, the last two waiting at ``gate``; with two ``tries`` its first is
    declined, the next due at once, and with ``fails`` every try is."""

    def __init__(
        self, depth: int = 1, runs: str = "inline", tries: int = 1, waits_for_launch: bool = False, fails: bool = False,
    ) -> None:
        self.gate, self.gate_of_the_loop = threading.Event(), asyncio.Event()
        self.calls = 0

        def dry(pot: str) -> str:
            self.calls += 1
            if runs == "thread":
                assert self.gate.wait(5), "the test never opened the gate"
            if fails or tries > 1 and self.calls == 1:
                raise ValueError("declined")
            return pot

        async def dry_async(pot: str) -> str:
            await asyncio.wait_for(self.gate_of_the_loop.wait(), 5)
            return pot

        more: dict[str, Any] = {} if tries == 1 else {
            "tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0)),
        }
        self.net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", dry_async if runs == "async" else dry, inline=runs == "inline",
                waits_for_launch=waits_for_launch, inputs=[Arcs.take("pot", "Rack")],
                outputs=[Arcs.output("pot", "Shelf")], **more,
            ),
        ], exposed=True)
        self.outer = self.net
        for _ in range(depth):
            self.outer = NetOperations.build([SubnetPlace("Hall", self.outer)], exposed=True)
        self.told: list[str] = []

    def open(self) -> None:
        self.gate.set()
        self.gate_of_the_loop.set()

    def observed(self, by: str, *kinds: type, opens: bool = False) -> None:
        """Note each event told, and attach to the net ``by`` names, ``"outermost"`` or
        ``"inside"``, an observer that raises as each of ``kinds`` is told, opening the
        gate first with ``opens``."""
        NetOperations.observe(self.outer, lambda event, _path, _net: self.told.append(type(event).__name__))

        def seen(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, kinds):
                if opens:
                    self.open()
                raise KeyError(f"seen {type(event).__name__}")

        NetOperations.observe(self.outer if by == "outermost" else self.net, seen, stop_on_failure=True)

    async def call(self, call: str) -> Optional[Exception]:
        """What ``call`` raises: a fire, a turn or a run of the outermost net, or a step
        or a launch of the net inside, whose own these are."""
        calls: dict[str, Callable[[], Awaitable[Any]]] = {
            "fire": lambda: NetOperations.fire(self.outer),
            "turn": lambda: NestedNets.take_turn(self.outer, "ahead"),
            "step": lambda: NetOperations.step(self.net),
            "launch": lambda: NetOperations.launch(self.net, "Dry"),
            **{name: lambda mode=mode: Runner.run(RunContext(net=self.outer, mode=mode)) for name, mode in RUNS.items()},
        }
        try:
            await calls[call]()
        except Exception as error:
            return error
        return None


@pytest.mark.parametrize("runs", ["inline", "thread", "async"])
@pytest.mark.parametrize("by", ["outermost", "inside"])
@pytest.mark.parametrize("call", ["fire", "turn", "step", "launch", *RUNS])
def test_its_error_at_a_launch_inside_goes_out_of_the_call_and_the_launch_stands(call: str, by: str, runs: str):
    kiln = Kiln(runs=runs, waits_for_launch=call == "launch")

    async def go() -> None:
        if call == "launch":
            await NetOperations.fire(kiln.outer)
        kiln.observed(by, Launched, opens=call in RUNS)
        raised = await kiln.call(call)
        assert isinstance(raised, KeyError) and raised.args == ("seen Launched",)
        if runs == "inline" or call in RUNS:
            assert kiln.told == ["Launched", "Landed"] and kiln.net.place("Shelf").tokens == ["Teapot"]
            return
        assert kiln.told == ["Launched"] and kiln.net.in_flight == {"Dry"}, "in flight, waited for by no call"
        kiln.open()
        await NetOperations.until_returned(kiln.outer)
        await NetOperations.catch_up(kiln.outer)
        assert kiln.told == ["Launched", "Landed"] and kiln.net.place("Shelf").tokens == ["Teapot"]

    asyncio.run(go())


@pytest.mark.parametrize("by", ["outermost", "inside"])
@pytest.mark.parametrize("call", ["fire", "turn", "step", *RUNS])
def test_its_error_at_a_reservation_inside_goes_out_of_the_call_and_the_reservation_stands(call: str, by: str):
    kiln = Kiln(waits_for_launch=True)

    async def go() -> None:
        kiln.observed(by, Reserved)
        raised = await kiln.call(call)
        assert isinstance(raised, KeyError) and raised.args == ("seen Reserved",)
        assert kiln.told == ["Reserved"]
        await NetOperations.launch(kiln.net, "Dry")
        assert kiln.net.place("Shelf").tokens == ["Teapot"]

    asyncio.run(go())


@pytest.mark.parametrize("depth", [1, 2])
@pytest.mark.parametrize("tries", [1, 2])
@pytest.mark.parametrize("kinds", [(Launched,), (Launched, Landed), (Launched, TryFailed)], ids=lambda kinds: kinds[-1].__name__)
@pytest.mark.parametrize("call", ["fire", *RUNS])
def test_a_call_ends_on_it_as_on_one_in_the_net_itself(call: str, kinds: tuple[type, ...], tries: int, depth: int):
    """The same error with the same notes, the same events, and as many tries run: a fire
    runs an inline firing's tries due at once, and a run that ends launches none."""
    async def ended(kiln: Kiln) -> tuple[Any, ...]:
        kiln.observed("outermost", *kinds)
        raised = await kiln.call(call)
        assert raised is not None
        return raised.args, getattr(raised, "__notes__", []), kiln.told, kiln.net.place("Shelf").tokens

    own = asyncio.run(ended(Kiln(depth=0, tries=tries)))
    assert own[0] == ("seen Launched",)
    assert asyncio.run(ended(Kiln(depth=depth, tries=tries))) == own


@pytest.mark.parametrize("call", ["fire", "turn"])
def test_a_firing_inside_that_then_failed_is_noted_on_its_error(call: str):
    kiln = Kiln(fails=True)

    async def go() -> None:
        kiln.observed("outermost", Launched)
        raised = await kiln.call(call)
        assert isinstance(raised, KeyError) and raised.args == ("seen Launched",)
        [note] = raised.__notes__
        assert note.startswith(
            "petritype: 'Dry' (in the net of the subnet place 'Hall'), which the call launched, failed too: "
        ) and "ValueError: declined" in note
        assert kiln.told == ["Launched", "Failed"]

    asyncio.run(go())


@pytest.mark.parametrize("kind", [Launched, Landed])
@pytest.mark.parametrize("call", ["fire", "sequential run", "concurrent run"])
def test_the_net_whose_firing_it_was_told_of_has_had_its_turn(call: str, kind: type):
    """Two nets take turns, two teapots each: after the first's firing the second's comes. A
    run is given a limit of one launch, since a concurrent one launches in both in a round."""
    kilns = [NetOperations.build([
        Place("Rack", str, ["Teapot", "Cup"]), Place("Shelf", str),
        Transition("Dry", lambda pot: pot, inline=True, inputs=[Arcs.take("pot", "Rack")],
                   outputs=[Arcs.output("pot", "Shelf")]),
    ]) for _ in range(2)]
    outer = NetOperations.build([Place("Ring", Net, list(kilns), nested=True, stepping="take_turns")], exposed=True)
    calls: dict[str, Callable[[], Awaitable[Any]]] = {
        "fire": lambda: NetOperations.fire(outer),
        **{name: lambda mode=mode: Runner.run(RunContext(net=outer, mode=mode), stop_after_n_firings=1)
           for name, mode in RUNS.items()},
    }

    def seen(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, kind):
            raise KeyError("seen")

    async def go() -> None:
        observation = NetOperations.observe(outer, seen, stop_on_failure=True)
        with pytest.raises(KeyError):
            await calls[call]()
        assert [len(kiln.place("Shelf").tokens) for kiln in kilns] == [1, 0]
        NetOperations.unobserve(outer, observation)
        await NetOperations.fire(outer)
        assert [len(kiln.place("Shelf").tokens) for kiln in kilns] == [1, 1], "the second net's turn"

    asyncio.run(go())


def loaded_with(
    kind: type, waits_for_launch: bool = False, dry: Optional[Callable[[str], str]] = None,
) -> Callable[[], Net]:
    """A net ``yard`` that holds two teapots in a net inside, whose ``Dry`` is inline, or
    does ``dry`` on a thread; an observer raises as it is told of a ``kind``."""
    @petri_net(name="yard")
    def yard() -> Net:
        inner = NetOperations.build([
            Place("Rack", str, ["Teapot", "Cup"]), Place("Shelf", str),
            Transition("Dry", dry or (lambda pot: pot), inline=dry is None, waits_for_launch=waits_for_launch,
                       auto_concurrency=2, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ])
        net = NetOperations.build([SubnetPlace("Hall", inner)])

        def seen(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, kind):
                raise KeyError(f"seen {kind.__name__}")

        NetOperations.observe(net, seen, stop_on_failure=True)
        return net

    return yard


def inner_events(lines: list[dict[str, Any]]) -> list[str]:
    return [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"
            and line["params"]["event"]["method"] != "enabled"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, waits_for_launch, done, told", [
    (Launched, False, "after 1 launch", ["launched", "landed"]),
    (Reserved, True, "after 1 reservation", ["reserved"]),
], ids=["launched", "reserved"])
async def test_a_request_to_fire_is_answered_with_what_it_did_and_takes_its_number(
    kind: type, waits_for_launch: bool, done: str, told: list[str],
):
    h = Harness(loaded_with(kind, waits_for_launch))
    await h.loaded("yard")
    number = {"viewer": "anna", "request_number": 1}
    *lines, answer = await h.send("fire", number)
    assert answer["error"] == {
        "code": "net_function_failed", "message": f"a firing met an error {done}: KeyError: 'seen {kind.__name__}'",
    }
    assert inner_events(lines) == told, "told before the answer"
    [again] = await h.send("fire", number)
    assert again["error"]["code"] == "overtaken", "sent again it fires nothing more"


@pytest.mark.asyncio
async def test_a_request_whose_firing_inside_is_in_flight_is_answered_so_too_and_the_firing_lands_after():
    gate = threading.Event()

    def dry(pot: str) -> str:
        assert gate.wait(5), "the test never opened the gate"
        return pot

    h = Harness(loaded_with(Launched, dry=dry))
    await h.loaded("yard")
    *lines, answer = await h.send("fire", land=False)
    assert answer["error"]["code"] == "net_function_failed" and inner_events(lines) == ["launched"]
    assert answer["error"]["message"] == "a firing met an error after 1 launch: KeyError: 'seen Launched'"
    gate.set()
    assert inner_events(await h.land()) == ["landed"]


@pytest.mark.asyncio
async def test_a_started_net_stops_on_it():
    h = Harness(loaded_with(Launched))
    await h.loaded("yard")
    lines = await h.send("start")
    [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
    assert (stopped["reason"], stopped["error_type"], stopped["message"]) == (
        "transition_failed", "KeyError", "'seen Launched'",
    )
    assert inner_events(lines) == ["launched", "landed"], "the second teapot is not fired"
