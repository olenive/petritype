"""A firing takes all its tokens or none. Its launch makes every
copy it hands over, a take's, a read arc's and a survey arc's, and asks
which nets the tokens it hands a transition function live carry, before it removes
any token. A copy that raises, or a ``__petritype_nets__`` that raises anything
but ``TypeError``, is an error before launch, as a guard that raises is: no firing
launches, so none is recorded and no id is given, every
token stays where it was with its id, the error itself reaches the caller with a
note naming the transition and the token, and a run stops. The copies a take and a
read hand a transition function are in
``test_copies_handed_to_a_transition_function.py``."""

import asyncio
from dataclasses import dataclass
from typing import Optional

import pytest

from petritype import Shared, petri_net
from petritype.core.filters import Guards
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


class Fragile:
    """A token that cannot be copied."""

    def __deepcopy__(self, memo):
        raise RuntimeError("this token cannot be copied")


class Hesitant(Fragile):
    """A token whose first copy raises and whose every later copy is made."""

    def __init__(self) -> None:
        self.copies_asked = 0

    def __deepcopy__(self, memo):
        self.copies_asked += 1
        if self.copies_asked == 1:
            raise RuntimeError("this token cannot be copied yet")
        return Hesitant()


def look(order: str, view: Fragile) -> str:
    return order


def look_at_all(order: str, views: list[Fragile]) -> str:
    return order


def take(order: Fragile) -> str:
    return "taken"


def looking(arc: str, view: Optional[Fragile] = None) -> Net:
    """``Look`` takes an order and copies a fragile view, ``view`` or a new one,
    through a read arc or a survey arc."""
    function, arc_node = {
        "read": (look, Arcs.read("view", "Views")),
        "survey": (look_at_all, Arcs.read("views", "Views", list_of="all")),
    }[arc]
    return NetOperations.build([
        Place("Orders", str, ["Order"]),
        Place("Views", Fragile, [view if view is not None else Fragile()]),
        Place("Done", str),
        Transition("Look", function, inputs=[Arcs.take("order", "Orders"), arc_node], outputs=[Arcs.output("done", "Done")]),
    ], record_events=True, exposed=True)


async def fire(net: Net, how: str, **settings) -> None:
    if how == "execute_net":
        await fire_and_land(net, **settings)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))


HOW = ["execute_net", "sequential", "concurrent"]


def marking(net: Net) -> dict:
    """Every place's tokens, the objects themselves, with their ids."""
    return {place.name: (list(place.tokens), place.token_ids) for place in net.places}


def assert_not_launched(net: Net, error: BaseException, before: dict, transition: str, what: str) -> None:
    """An error before launch, as a guard that raises gives: the caller meets the
    error itself, with a note saying that ``transition`` did not launch and that
    ``what`` raised; every token is where it was, with its id, nothing is in
    flight, and no firing is recorded."""
    assert type(error) is RuntimeError
    assert error.__notes__ == [
        f"Transition {transition!r} did not launch: {what} raised this before any token was taken, "
        "so nothing changed and no firing was recorded."
    ]
    assert marking(net) == before, "every token is where it was, with its id"
    assert not net.in_flight
    assert net.drain_events() == [], "no firing launched, so none is recorded"


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("arc", ["read", "survey"])
def test_a_copy_that_raises_is_an_error_before_launch_and_takes_nothing(how, arc):
    net = looking(arc)
    before, views = marking(net), net.place("Views").token_ids
    with pytest.raises(RuntimeError, match="this token cannot be copied") as raised:
        asyncio.run(fire(net, how))
    name = "view" if arc == "read" else "views"
    assert_not_launched(
        net, raised.value, before, "Look", f"copying the token {views[0]} of place 'Views', which its arc '{name}' reads,",
    )


class Moody:
    """A token that carries a net, and whose ``__petritype_nets__`` raises once
    when ``fail_next`` is set: what the launch meets when it asks which nets the
    token hands the transition function."""

    def __init__(self) -> None:
        self.net = NetOperations.build([Place("In", int, port=True)])
        self.fail_next = False

    def __petritype_nets__(self) -> dict[str, Net]:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("cannot say which nets it carries")
        return {"net": self.net}


def arming(unit: Moody) -> bool:
    """A guard, handed the unit, that passes and arms it, so that the unit's next
    answer, the launch's, raises."""
    unit.fail_next = True
    return True


ARCS = {
    "take": lambda: Arcs.take("unit", "Units"),
    "read": lambda: Arcs.read("unit", "Units"),
}


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("arc", ARCS)
def test_a_token_that_cannot_say_which_nets_it_carries_is_an_error_before_launch_and_takes_nothing(how, arc):
    """The launch asks which nets the tokens carry before it removes any, so the order
    and the unit stay where they were."""
    unit = Moody()
    net = NetOperations.build([
        Place("Units", Moody, [unit], nested=True),
        Place("Orders", str, ["Order"]),
        Place("Done", str),
        Transition(
            "Use", lambda unit, order: "done", guard=Guards.function(arming),
            inputs=[Arcs.take("order", "Orders"), ARCS[arc]()],
            outputs=[Arcs.output("done", "Done")],
        ),
    ], record_events=True, exposed=True)
    before, units = marking(net), net.place("Units").token_ids
    with pytest.raises(RuntimeError, match="cannot say which nets it carries") as raised:
        asyncio.run(fire(net, how))
    assert_not_launched(
        net, raised.value, before, "Use", f"copying the token {units[0]} of place 'Units', which its arc 'unit' {arc}s,",
    )
    assert not unit.net._holds, "nothing holds the unit's net"


@dataclass(frozen=True)
class SealedUnit:
    """A frozen token that carries a net, handed to a transition function as
    itself, so that only the launch's question of which nets it carries meets the
    error, raised once when ``armed`` holds anything."""

    carried: Shared[Net]
    armed: Shared[list]

    def __petritype_nets__(self) -> dict[str, Net]:
        if self.armed.value:
            self.armed.value.clear()
            raise RuntimeError("cannot say which nets it carries")
        return {"net": self.carried.value}


def arming_sealed(unit: SealedUnit) -> bool:
    """``arming`` for a ``SealedUnit``."""
    unit.armed.value.append(True)
    return True


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("arc", ARCS)
def test_a_frozen_token_that_cannot_say_which_nets_it_carries_is_an_error_before_launch(how, arc):
    unit = SealedUnit(Shared(NetOperations.build([Place("In", int, port=True)])), Shared([]))
    net = NetOperations.build([
        Place("Units", SealedUnit, [unit], nested=True),
        Place("Orders", str, ["Order"]),
        Place("Done", str),
        Transition(
            "Use", lambda unit, order: "done", guard=Guards.function(arming_sealed),
            inputs=[Arcs.take("order", "Orders"), ARCS[arc]()],
            outputs=[Arcs.output("done", "Done")],
        ),
    ], record_events=True, exposed=True)
    before = marking(net)
    with pytest.raises(RuntimeError, match="cannot say which nets it carries") as raised:
        asyncio.run(fire(net, how))
    assert_not_launched(net, raised.value, before, "Use", "asking the tokens it hands its transition function which nets they carry")
    assert not unit.carried.value._holds, "nothing holds the unit's net"


# --- the protocol runner -------------------------------------------------------------------


@petri_net(name="fragile-view", description="A read of a token that cannot be copied")
def fragile_view() -> Net:
    return looking("read")


@petri_net(name="hesitant-view", description="A read of a token whose first copy raises")
def hesitant_view() -> Net:
    return looking("read", Hesitant())


class Wire:
    """An owner driven inline: ids "1", "2", ..., every launch landed at once."""

    def __init__(self, factory) -> None:
        self.owner = Owner(Registry.from_factories([factory]))
        self.sent = 0

    def send(self, method: str, params: Optional[dict] = None) -> list[dict]:
        self.sent += 1

        async def go():
            out = await self.owner.handle({"id": str(self.sent), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await self.owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        return asyncio.run(go())


def told(lines: list[dict], method: str) -> list[dict]:
    return [line["params"] for line in lines if line.get("method") == method]


class TestOverTheWire:
    """As for a guard that raises (``test_filters.py``): a ``fire`` or a ``step`` is
    answered ``net_function_failed``, an error before launch, with nothing told or
    changed, a run stops, and the next firing gets the id the failed launch would have
    had."""

    @pytest.mark.parametrize("method", ["fire", "step"])
    def test_a_fire_or_a_step_is_answered_net_function_failed_and_nothing_is_told_or_changed(self, method):
        runner = Wire(fragile_view)
        runner.send("load", {"net": "fragile-view"})
        before = runner.send("get_state")[-1]["result"]
        lines = runner.send(method)
        assert [line.get("method") for line in lines] == [None], "nothing launched or told"
        assert lines[-1]["error"]["code"] == "net_function_failed"
        assert "met an error before any launch: RuntimeError: this token cannot be copied" in (
            lines[-1]["error"]["message"]
        )
        after = runner.send("get_state")[-1]["result"]
        assert after["marking_version"] == before["marking_version"] and after["marking"] == before["marking"]
        assert after["progress"]["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}
        assert runner.send("get_log")[-1]["result"]["entries"] == []

    def test_a_run_stops_as_for_a_guard_that_raises(self):
        runner = Wire(fragile_view)
        runner.send("load", {"net": "fragile-view"})
        lines = runner.send("start")
        [stopped] = told(lines, "execution_stopped")
        assert stopped["reason"] == "transition_failed" and "this token cannot be copied" in stopped["message"]
        assert not told(lines, "launched") and not told(lines, "failed")
        assert runner.send("get_state")[-1]["result"]["running"] is False

    def test_the_next_firing_gets_the_id_the_failed_launch_would_have_had(self):
        runner = Wire(hesitant_view)
        runner.send("load", {"net": "hesitant-view"})
        assert runner.send("fire")[-1]["error"]["code"] == "net_function_failed"
        lines = runner.send("fire", {"wait": True})
        assert told(lines, "launched")[0]["firing"] == 1 and lines[-1]["result"]["firings"][0]["firing"] == 1
