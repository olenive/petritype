"""A net inside a held net is held too: what is refused in a net while a firing holds
it, by taking or reading the token that carries it, is refused at every depth inside
it, nothing changed, until that firing lands (``EncapsulatedNets.ensure_not_held_still``,
``HeldByFiringError``, holder ``"other"``, ``held_by_firing`` on the wire): its settings,
by the library and by the runtime's commands, the program's and a control's; a press
of one of its controls, before the control is asked; a load into it.
"""

import asyncio
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    ControlSpec,
    HeldByFiringError,
    Net,
    NetJson,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SetParam,
    SwitchOff,
    SwitchOn,
    Transition,
    apply_control,
)
from petritype.core.net_components import NetParams
from petritype.core.pass_on import PassOn
from petritype.runtime import by_control

DEPTHS = {"one level inside": 1, "two levels inside": 2}


def worker() -> Net:
    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Go", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], template="Worker", exposed=True, params={"rate": 1.0})


def held(work: Net, depth: int, does: str, gate: threading.Event) -> Net:
    """The net around ``work``, ``depth`` levels down, whose ``Hold`` takes, passing it
    on, or reads the token that carries the outermost of them, its transition function
    waiting for ``gate``; every net exposed, so that only the hold refuses a load."""
    carried = work
    for _ in range(depth):
        carried = NetOperations.build(
            [Place("Seats", Net, [carried], nested=True, port=True)], template="Middle", exposed=True,
        )

    def hold(m: Net) -> Any:
        assert gate.wait(5), "the test never opened the gate"
        return PassOn(m) if does == "take" else 1

    arc = Arcs.take("m", "Dock") if does == "take" else Arcs.read("m", "Dock")
    out = Arcs.output("m", "Yard", passes_on="m") if does == "take" else Arcs.output("n", "Gone")
    return NetOperations.build([
        Place("Dock", Net, [carried], nested=True), Place("Yard", Net, nested=True), Place("Gone", int),
        Transition("Hold", hold, inputs=[arc], outputs=[out]),
    ], exposed=True)


def drain(net: Net, command: Any) -> int:
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=True))


def standing(work: Net) -> tuple:
    return dict(work.params), set(work.switched_off), list(work.place("In").tokens), list(work.place("Out").tokens)


async def refused_while_held(depth: int, does: str, acts: dict[str, Callable[[Net], Any]]) -> Net:
    """Each of ``acts`` on the worker while ``Hold`` holds a net it is inside: refused,
    naming the firing, nothing changed; each goes once the firing has landed. The
    worker is handed back."""
    gate = threading.Event()
    work = worker()
    net = held(work, depth, does, gate)
    holding = await NetOperations.fire(net, "Hold")
    verb = "has" if does == "take" else "reads"
    before = standing(work)
    for act, call in acts.items():
        with pytest.raises(HeldByFiringError) as refusal:
            call(work)
        assert refusal.value.holder == "other"
        assert str(refusal.value).startswith(
            f"{act} on net 'Worker' is refused: firing {holding.id} of transition 'Hold' of net '#{net.net_id}' "
            f"{verb} the token that carries a net it is inside, until it lands"
        ), str(refusal.value)
        assert standing(work) == before, f"{act}: nothing changed"
    gate.set()
    await NetOperations.wait(net, [holding])
    assert holding.outcome is not None and holding.outcome.landed
    return work


SETTINGS: dict[str, dict[str, Callable[[Net], Any]]] = {
    "the library": {
        "setting parameter 'rate'": lambda work: NetParams.set(work, "rate", 2.0),
        "switching 'Go' off": lambda work: NetOperations.switch_off(work, "Go"),
        "switching 'Go' on": lambda work: NetOperations.switch_on(work, "Go"),
        "setting the clock's rate": lambda work: NetOperations.set_clock_rate(work, 2.0),
    },
    "the program's commands": {
        "setting parameter 'rate'": lambda work: drain(work, SetParam("rate", 2.0)),
        "switching 'Go' off": lambda work: drain(work, SwitchOff("Go")),
        "switching 'Go' on": lambda work: drain(work, SwitchOn("Go")),
    },
    "a control's commands": {
        "setting parameter 'rate'": lambda work: drain(work, by_control(SetParam("rate", 2.0))),
        "switching 'Go' off": lambda work: drain(work, by_control(SwitchOff("Go"))),
        "switching 'Go' on": lambda work: drain(work, by_control(SwitchOn("Go"))),
    },
}


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["take", "read"])
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
@pytest.mark.parametrize("by", SETTINGS)
async def test_the_settings_of_a_net_inside_a_held_net_are_refused(by, depth, does):
    work = await refused_while_held(depth, does, SETTINGS[by])
    if by != "the library":
        drain(work, SetParam("rate", 2.0))
        drain(work, SwitchOff("Go"))
    else:
        NetParams.set(work, "rate", 2.0)
        NetOperations.switch_off(work, "Go")
    assert (work.params["rate"], work.switched_off) == (2.0, {"Go"}), "they go once the firing has landed"


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["take", "read"])
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
async def test_a_press_of_a_control_of_a_net_inside_a_held_net_is_refused_before_the_control_is_asked(depth, does):
    asked: list[Any] = []

    def give(value: Any) -> SetParam:
        asked.append(value)
        return SetParam("rate", 3.0)

    control = ControlSpec("", "button", "Speed up", give)
    inbox: asyncio.Queue = asyncio.Queue()

    def press(work: Net) -> Any:
        return apply_control(RunContext(net=work, inbox=inbox, strict=True), control, None)

    work = await refused_while_held(depth, does, {"pressing control 'Speed up'": press})
    assert asked == [] and inbox.empty(), "the control is not asked, and nothing is queued"
    assert press(work) == by_control(SetParam("rate", 3.0)) and asked == [None], "asked once the firing has landed"


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["take", "read"])
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
async def test_a_load_into_a_net_inside_a_held_net_is_refused(depth, does):
    saved: dict[str, Any] = {}

    def load(work: Net) -> None:
        saved.setdefault("form", NetJson.save(work))
        NetJson.load_into(work, saved["form"])

    work = await refused_while_held(depth, does, {
        "loading a marking": lambda work: NetJson.import_marking(work, {"In": [7]}),
        "loading a saved form": load,
    })
    NetJson.import_marking(work, {"In": [7]})
    assert work.place("In").tokens == [7], "it loads once the firing has landed"
