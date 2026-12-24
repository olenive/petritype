"""A control gives one command, which the net applies whole or refuses whole
(rules/from-outside.md, rule 7; PROTOCOL.md §6.6).

The runtime's ``Remove`` and ``Replace`` change one token of a place by its id,
refused as ``NestedNets.remove`` and ``NestedNets.replace`` refuse, nothing changed;
``SetParam`` sets one of the net's parameters. A control's function reads the net and
changes nothing: it is asked as a guard is, so a change it asks of a net is refused
with ``ReadOnlyError``. A press whose command is refused answers the code that refusal
has elsewhere on the wire.
"""

import asyncio
import logging
from typing import Any, Callable, Optional

import pytest

import petritype
from petritype import (
    Arcs,
    BelowMinimumError,
    ControlSpec,
    EncapsulatedNetError,
    HeldByFiringError,
    Key,
    Mutated,
    NestedNets,
    Net,
    NetOperations,
    PassOn,
    Place,
    Port,
    ReadOnlyError,
    Remove,
    Removed,
    Replace,
    RunContext,
    Runner,
    SetParam,
    SubnetPlace,
    Transition,
    apply_control,
    petri_net,
    runtime,
)
from petritype.core.keys import Keys
from petritype.runtime import Command, Extend, SetTokens, SwitchOn, by_control
from tests.test_runner_owner import Harness, methods, result
from tests.firing_helpers import HeldStarts
from firing_helpers import refusals_told


def tenfold(n: int) -> int:
    return n * 10


def same(n: int) -> int:
    return n


def shelf() -> Net:
    """``Shelf`` keeps one token at least and keys each by ten times itself, ``Box``
    holds one at most, ``Door`` is the one port, ``Look`` reads ``Seen``, and ``Level``
    is a subnet place whose port is ``Lobby``. Encapsulated."""
    return NetOperations.build([
        Place("Shelf", int, [1, 2, 3], minimum=1, keys={"k": Key(tenfold, kind=int)}),
        Place("Box", int, capacity=1),
        Place("Door", int, [4], port=True),
        Place("Seen", int, [7]),
        Place("Log", int),
        SubnetPlace("Level", NetOperations.build([Place("Lobby", int, port=True)])),
        Transition("Look", same, inputs=[Arcs.read("n", "Seen")], outputs=[Arcs.output("log", "Log")]),
    ], params={"speed": 1}, record_events=True)


def drained(net: Net, command: Any, strict: bool = True) -> int:
    """``command`` applied by the runtime, as a program drains its input."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(command)
    return Runner.drain_inbox(ctx)


def marking(net: Net) -> dict:
    """Every place's tokens, each with its id."""
    return {place.name: list(zip(place.token_ids, place.tokens)) for place in net.places if isinstance(place, Place)}


def ids(net: Net, place: Any = "Shelf") -> tuple[int, ...]:
    return net.place(place).token_ids


# --- the runtime's commands ----------------------------------------------------------------------


class TestTheCommands:

    def test_set_param_sets_a_parameter_and_set_net_param_is_gone(self):
        net = shelf()
        assert drained(net, SetParam("speed", 2)) == 1 and net.params["speed"] == 2
        assert not hasattr(petritype, "SetNetParam") and not hasattr(runtime, "SetNetParam")

    def test_a_remove_takes_one_token_by_its_id_and_the_others_keep_theirs(self):
        net = shelf()
        net.drain_events()
        first, second, third = ids(net)
        assert drained(net, by_control(Remove("Shelf", second))) == 1
        assert marking(net)["Shelf"] == [(first, 1), (third, 3)]
        assert net.drain_events() == [Removed("Shelf", second)]

    def test_a_replace_keeps_the_id_and_the_position_and_works_the_keys_out_at_once(self):
        net = shelf()
        net.drain_events()
        first, second, third = ids(net)
        assert drained(net, by_control(Replace("Shelf", second, 5))) == 1
        assert marking(net)["Shelf"] == [(first, 1), (second, 5), (third, 3)]
        assert Keys.kept_at(net.place("Shelf"), 1, 5) == {"k": 50}
        assert net.drain_events() == [Mutated("Shelf", second)]

    def test_both_at_a_port_of_a_subnet_place_by_its_pair(self):
        net = shelf()
        lobby = Port("Level", "Lobby")
        drained(net, by_control(Extend(lobby, [5, 6])))
        net.drain_events()
        first, second = ids(net, lobby)
        drained(net, by_control(Replace(lobby, second, 8)))
        drained(net, by_control(Remove(lobby, first)))
        assert list(zip(ids(net, lobby), net.place(lobby).tokens)) == [(second, 8)]
        assert net.drain_events() == [Mutated(lobby, second), Removed(lobby, first)]

    def test_the_program_writes_at_a_port_only_and_a_control_at_any_place(self):
        """The rule on encapsulated nets, as for ``Extend``: raised in every context."""
        net = shelf()
        [door] = ids(net, "Door")
        first = ids(net)[0]
        for command in (Remove("Shelf", first), Replace("Shelf", first, 5)):
            with pytest.raises(EncapsulatedNetError):
                drained(net, command, strict=False)
        assert drained(net, Replace("Door", door, 5)) == 1 and net.place("Door").tokens == [5]
        assert drained(net, Remove("Door", door)) == 1 and net.place("Door").tokens == []
        assert drained(net, by_control(Replace("Shelf", first, 5))) == 1
        assert drained(net, by_control(Remove("Shelf", first))) == 1
        assert net.place("Shelf").tokens == [2, 3]

    @pytest.mark.parametrize("make, refusal, words", [
        (lambda shelf_ids: Remove("Nowhere", shelf_ids[0]), ValueError, "invalid command: unknown place 'Nowhere'"),
        (lambda shelf_ids: Replace("Level", shelf_ids[0], 5), ValueError,
         "'Level' is a subnet place, which holds no tokens of its own; name one of its ports"),
        (lambda _ids: Remove("Shelf", True), ValueError, "a Remove names its token by its id, a whole number, not True"),
        (lambda _ids: Replace("Shelf", "1", 5), ValueError, "a Replace names its token by its id, a whole number"),
        (lambda _ids: Remove("Shelf", 99), KeyError, "place 'Shelf' holds no token 99"),
        (lambda _ids: Replace("Shelf", 99, 5), KeyError, "place 'Shelf' holds no token 99"),
        (lambda shelf_ids: Replace("Shelf", shelf_ids[0], "five"), ValueError,
         "token 'five' does not match place 'Shelf'"),
        (lambda shelf_ids: Replace("Shelf", shelf_ids[0], PassOn(5)), ValueError,
         "a Replace at place 'Shelf' is refused: a PassOn is no new token, and a replacement is one"),
        (lambda _ids: Replace("Shelf", 99, "five"), ValueError, "token 'five' does not match", ),
    ], ids=[
        "unknown place", "subnet place", "a boolean for an id", "a text for an id", "Remove of no token",
        "Replace of no token", "another type", "a PassOn", "the type before the token",
    ])
    def test_a_refused_command_changes_nothing(self, make: Callable, refusal: type, words: str):
        net = shelf()
        net.drain_events()
        before = marking(net)
        with pytest.raises(refusal) as refused:
            drained(net, by_control(make(ids(net))))
        assert words in str(refused.value)
        assert marking(net) == before and refusals_told(net) == [refused.value]

    def test_a_removal_below_the_minimum_is_refused_and_a_token_a_firing_took_is_no_token(self):
        net = shelf()
        assert drained(net, by_control(SetTokens("Shelf", [1]))) == 1
        [last] = ids(net)
        with pytest.raises(BelowMinimumError, match="place 'Shelf' keeps 1, and it would be left with 0 of the 1"):
            drained(net, by_control(Remove("Shelf", last)))
        assert marking(net)["Shelf"] == [(last, 1)]

    def test_a_token_a_firing_reads_is_neither_removed_nor_replaced_until_it_lands(self):
        net = shelf()
        [seen] = ids(net, "Seen")

        async def go() -> None:
            firing = await NetOperations.fire(net, "Look")
            assert firing is not None
            for command in (Remove("Seen", seen), Replace("Seen", seen, 8)):
                with pytest.raises(HeldByFiringError, match=f"firing {firing.id} of transition 'Look' reads a token there"):
                    drained(net, by_control(command))
            assert marking(net)["Seen"] == [(seen, 7)]
            await NetOperations.wait(net, [firing])
            assert drained(net, by_control(Replace("Seen", seen, 8))) == 1
            assert drained(net, by_control(Remove("Seen", seen))) == 1

        asyncio.run(go())
        assert net.place("Seen").tokens == [] and net.place("Log").tokens == [7]

    def test_a_context_that_is_not_strict_drops_a_refused_command_and_says_why(self, caplog):
        net = shelf()
        with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
            assert drained(net, by_control(Remove("Shelf", 99)), strict=False) == 0
            assert drained(net, by_control(Replace("Shelf", ids(net)[0], "five")), strict=False) == 0
        assert "place 'Shelf' holds no token 99" in caplog.text and "does not match place 'Shelf'" in caplog.text
        assert net.place("Shelf").tokens == [1, 2, 3]


# --- a control's function ------------------------------------------------------------------------


class TestAControlsFunctionChangesNoNet:
    """Asked as a guard is (``Questions``): a change it asks of any net, a port of its
    own net included, is refused, and the refusal is raised when it returns even if it
    caught it."""

    @staticmethod
    def pressed(function: Callable) -> tuple[Net, RunContext, Callable[[], Optional[Command]]]:
        net = shelf()
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        return net, ctx, lambda: apply_control(ctx, ControlSpec("", "button", "Meddle", function), None)

    def test_a_change_it_asks_is_refused_and_nothing_changes(self):
        def puts(_value: None, net: Net) -> None:
            NestedNets.put(net, "Door", [5])

        net, ctx, press = self.pressed(puts)
        with pytest.raises(ReadOnlyError) as refused:
            press()
        assert str(refused.value).endswith(
            "is refused: the function of control 'Meddle' asked for it, and a control's function reads the net and "
            "changes nothing: it gives one command, which the net applies whole or refuses whole. Give the change as "
            "the command the function returns."
        )
        assert net.place("Door").tokens == [4] and ctx.inbox is not None and ctx.inbox.empty()

    def test_a_refusal_it_caught_is_raised_when_it_returns(self):
        def catches(_value: None, net: Net) -> Extend:
            try:
                NetOperations.switch_off(net, "Look")
            except ReadOnlyError:
                pass
            return Extend("Door", [6])

        net, ctx, press = self.pressed(catches)
        with pytest.raises(ReadOnlyError, match="the function of control 'Meddle' asked for it"):
            press()
        assert "Look" not in net.switched_off and ctx.inbox is not None and ctx.inbox.empty()

    def test_it_reads_what_it_likes(self):
        net, ctx, press = self.pressed(lambda _clicked, net: Extend("Door", [len(net.place("Shelf").tokens)]))
        assert press() == by_control(Extend("Door", [3]))
        assert ctx.inbox is not None and ctx.inbox.get_nowait() == Extend("Door", [3])


# --- a press over the wire -----------------------------------------------------------------------


def oldest(net: Net, place: str) -> int:
    """The id of the oldest token of ``place``, as a control's function reads it."""
    return net.place(place).token_ids[0]


BENCH = {
    "take_first": lambda _clicked, net: Remove("Shelf", oldest(net, "Shelf")),
    "double_last": lambda _clicked, net: Replace(
        "Shelf", net.place("Shelf").token_ids[-1], 2 * net.place("Shelf").tokens[-1],
    ),
    "unknown_place": lambda _clicked: Extend("Nowhere", [1]),
    "unknown_port": lambda _clicked: Remove(Port("Level", "Nowhere"), 1),
    "subnet_place": lambda _clicked: Extend("Level", [1]),
    "another_type": lambda _clicked, net: Replace("Shelf", oldest(net, "Shelf"), "five"),
    "no_token": lambda _clicked: Remove("Shelf", 99),
    "full": lambda _clicked: Extend("Box", [1, 2]),
    "below": lambda _clicked: SetTokens("Shelf", []),
    "read": lambda _clicked, net: Remove("Seen", oldest(net, "Seen")),
    "no_transition": lambda _clicked: SwitchOn("Nowhere"),
    "no_param": lambda _clicked: SetParam("nope", 1),
    "another_kind": lambda _clicked: SetParam("speed", "fast"),
    "no_command": lambda _clicked: [SwitchOn("Look")],
    "no_list": lambda _clicked: Extend("Door", 5),
    "no_id": lambda _clicked: Remove("Shelf", "1"),
    "idle": lambda _clicked: None,
}


@petri_net(name="bench", controls={
    name: ControlSpec("", "button", name.replace("_", " ").title(), function) for name, function in BENCH.items()
})
def bench() -> Net:
    return shelf()


async def bench_loaded() -> Harness:
    h = Harness(bench)
    await h.loaded("bench")
    return h


def the_net(h: Harness) -> Net:
    loaded = h.owner._loaded
    assert loaded is not None
    return loaded.outer.net


class TestAPress:

    @pytest.mark.asyncio
    async def test_a_remove_tells_one_removed_and_a_replace_one_mutated_and_every_other_id_stays(self):
        h = await bench_loaded()
        first_id, second_id, third_id = ids(the_net(h))
        lines = await h.send("press", {"control": "take_first"})
        assert methods(lines) == ["removed", "result"] and lines[0]["params"]["id"] == str(first_id)
        assert result(lines) == {"status": "pressed", "marking_stamp": 1, "running": False, "running_stamp": 0}
        lines = await h.send("press", {"control": "double_last"})
        assert methods(lines) == ["mutated", "result"] and lines[0]["params"]["id"] == str(third_id)
        assert marking(the_net(h))["Shelf"] == [(second_id, 2), (third_id, 6)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("control, code, why", [
        ("unknown_place", "unknown_place", "the net has no place 'Nowhere'"),
        ("unknown_port", "unknown_place", "the net has no port 'Nowhere' of subnet place 'Level'"),
        ("subnet_place", "invalid_params",
         "'Level' is a subnet place, which holds no tokens of its own: name one of its ports"),
        ("another_type", "invalid_token",
         "token 'five' does not match place 'Shelf' type <class 'int'>"),
        ("no_token", "unknown_token", "place 'Shelf' holds no token 99"),
        ("full", "place_full",
         "place 'Box' has a capacity of 1 and holds 0, so it has room for 1 and not for 2"),
        ("below", "below_minimum", "place 'Shelf' keeps 1, and it would be left with 0 of the 3 present"),
        ("no_param", "invalid_params", "the net declares no parameter 'nope'"),
        ("another_kind", "invalid_params",
         "parameter 'speed' is a whole number, and was given a string: a parameter keeps the kind "
         "it was declared or built with"),
        ("no_list", "internal", "Extend.tokens is a list, not 5"),
        ("no_id", "internal", "a Remove names its token by its id, a whole number, not '1'"),
    ])
    async def test_a_refused_command_answers_the_code_its_refusal_has_elsewhere_and_changes_nothing(
        self, control: str, code: str, why: str,
    ):
        h = await bench_loaded()
        before = result(await h.send("get_state"))
        lines = await h.send("press", {"control": control})
        assert lines == [{"id": "3", "error": {"code": code, "message": f"a press of {control!r} is refused: {why}"}}]
        after = result(await h.send("get_state"))
        assert after["marking"] == before["marking"] and after["marking_stamp"] == before["marking_stamp"]

    @pytest.mark.asyncio
    async def test_a_switch_of_no_transition_is_unknown_transition(self):
        h = await bench_loaded()
        assert await h.send("press", {"control": "no_transition"}) == [{"id": "2", "error": {
            "code": "unknown_transition",
            "message": "a press of 'no_transition' is refused: the net has no transition 'Nowhere'",
        }}]

    @pytest.mark.asyncio
    async def test_no_command_answers_nothing_and_what_is_no_command_internal(self):
        h = await bench_loaded()
        assert result(await h.send("press", {"control": "idle"})) == {
            "status": "nothing", "reason": "idle has nothing to do", "marking_stamp": 0, "running": False, "running_stamp": 0,
        }
        assert await h.send("press", {"control": "no_command"}) == [{"id": "3", "error": {
            "code": "internal",
            "message": "control 'no_command' gave [SwitchOn(transition='Look')], which is no command",
        }}]

    @pytest.mark.asyncio
    async def test_a_removal_of_a_token_a_firing_reads_is_tokens_being_read_until_it_lands(self, monkeypatch):
        h = await bench_loaded()
        [seen] = ids(the_net(h), "Seen")
        starts = HeldStarts(monkeypatch)
        await h.send("fire", {"transition": "Look"}, land=False)
        lines = await h.send("press", {"control": "read"})
        assert lines == [{"id": "3", "error": {"code": "tokens_being_read", "message": (
            "a press of 'read' at place 'Seen' on net 'bench' is refused: firing 1 of transition 'Look' reads a "
            "token there, until it lands, and a firing holds the token it reads, shared, until it lands, so that "
            "what it read is still true when it lands, and only a firing that has a token alone takes it. Make the "
            "change once that firing has landed."
        )}}]
        starts.open.set()
        await h.land()
        lines = await h.send("press", {"control": "read"})
        assert methods(lines) == ["removed", "enabled", "result"] and lines[0]["params"]["id"] == str(seen)

    @pytest.mark.asyncio
    async def test_a_net_with_a_firing_reserved_on_another_clock_is_carrier_busy(self):
        """A token that carries a net whose firing is reserved enters no net on
        another clock (``NetClocks.ensure_may_enter``), as for an ``inject``."""
        inner = NetOperations.build([
            Place("A", int, [1]),
            Place("B", int),
            Transition("Work", same, inputs=[Arcs.take("n", "A")], outputs=[Arcs.output("m", "B")],
                       waits_for_launch=True),
        ], template="Inner")
        assert await NetOperations.fire(inner, "Work") is not None

        @petri_net(name="dock", controls={"moor": ControlSpec("", "button", "Moor", lambda _c: Extend("Dock", [inner]))})
        def dock() -> Net:
            return NetOperations.build([Place("Dock", Net, nested=True)])

        h = Harness(dock)
        await h.loaded("dock")
        [line] = await h.send("press", {"control": "moor"})
        assert line["error"]["code"] == "carrier_busy", line
        assert line["error"]["message"].startswith("a press of 'moor' at place 'Dock' on net 'Inner' (not loaded)")
        assert the_net(h).place("Dock").tokens == []
