"""A standard filter on an arc compares a key with a value of the key's kind alone, so a
set or a load that would give the parameter it names a value of another kind is refused, in
the words a build is refused in, and nothing changes (``rules/arcs.md`` 14): a whole number
too large for a key with a fraction, ``None`` where the parameter may be it, and any other
type a declared kind lets in. Such a value was taken, and the next choice raised
``OverflowError`` or found the arc's filter false for every token."""

import asyncio
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, CommandRefused, ExecutionMode, Filters, Key, Net, NetOperations, Parameter, Place, RunContext, Runner, SetParam,
    SubnetPlace, Transition, petri_net,
)
from petritype.core.net_components import NestedNets, NetParams
from petritype.core.serialisation import NetJson
from petritype.runtime import ControlSpec, apply_control
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

HUGE = 10**400


def weighed(limit: Any, function: Callable = Filters.at_least, kind: type = float) -> Net:
    """``Send`` takes a crate from ``Crates``, whose ``grams`` its filter compares with the
    net's parameter ``limit``."""
    chosen = Filters.all_of(Filters.present("grams"), function("grams", Parameter("limit")))
    return NetOperations.build([
        Place("Crates", int, [2], keys={"grams": Key(lambda crate: kind(crate), kind)}), Place("Sent", int),
        Transition("Send", lambda crate: crate, inline=True, inputs=[Arcs.take("crate", "Crates", filter=chosen)],
                   outputs=[Arcs.output("sent", "Sent")]),
    ], params={"limit": limit}, exposed=True, template="Scales")


@petri_net(name="fractions")
def fractions(limit: int = 1) -> Net:
    return weighed(limit)


@petri_net(name="perhaps")
def perhaps(limit: Optional[int] = 1) -> Net:
    return weighed(limit, Filters.equal, int)


@petri_net(name="anything")
def anything(limit: object = 1) -> Net:
    return weighed(limit, Filters.equal, int)


CASES = {
    "too large": (fractions, HUGE, "a number with a fraction", "a whole number too large for a number with a fraction"),
    "too large below 0": (fractions, -HUGE, "a number with a fraction", "a whole number too large for a number with a fraction"),
    "None": (perhaps, None, "a whole number", "NoneType"),
    "a string": (anything, "one", "a whole number", "a string"),
    "a number with a fraction": (anything, 1.5, "a whole number", "a number with a fraction"),
    "true": (anything, True, "a whole number", "true or false"),
}
OF_ANOTHER_KIND = pytest.mark.parametrize("built, value, kind, given", list(CASES.values()), ids=list(CASES))


def words_of_the_build(built: Callable[..., Net], value: Any) -> str:
    """What the net's build says of ``value``, from the arc it names on."""
    with pytest.raises(ValueError) as refused:
        built(limit=value)
    message = str(refused.value)
    return message[message.index("input arc"):].split(" [type=")[0]


@OF_ANOTHER_KIND
def test_a_set_and_a_load_are_refused_in_the_words_of_the_build(built, value, kind, given):
    net = built()
    saved, said = NetJson.save(net), words_of_the_build(built, value)
    assert said.startswith("input arc 'crate' of transition 'Send': filter ")
    assert f"of 'Crates', {kind}, with parameter 'limit', which is " in said and said.endswith(f", {given}")
    with pytest.raises(ValueError) as refused:
        NetParams.set(net, "limit", value)
    assert str(refused.value) == f"setting parameter 'limit' is refused: {said}"
    with pytest.raises(ValueError) as refused:
        NetJson.load_into(net, {**saved, "params": {"limit": value}, "built_with": {"limit": 1}})
    assert str(refused.value) == f"a load is refused: {said}"
    assert NetJson.save(net) == saved
    fired = asyncio.run(NetOperations.fire(net))
    assert (fired is not None) == (built is fractions), "the net goes on as it was: 2 grams is at least 1, and not 1"


@OF_ANOTHER_KIND
def test_a_command_and_a_control_s_command_are_refused_so(built, value, kind, given):
    net, said = built(), words_of_the_build(built, value)
    refusals: list[str] = []
    NetOperations.observe(net, lambda event, _path, _net: refusals.append(str(event.refusal)) if isinstance(
        event, CommandRefused) else None)
    ctx = RunContext(net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(SetParam("limit", value))
    apply_control(ctx, ControlSpec(kind="button", label="Limit", node="Send", to_command=lambda _value: SetParam("limit", value)), None)
    Runner.drain_inbox(ctx)
    assert refusals == [f"setting parameter 'limit' is refused: {said}"] * 2
    assert net.params["limit"] == 1


@pytest.mark.parametrize("arc", [Arcs.read, Arcs.inhibit], ids=["read", "inhibit"])
def test_so_is_one_that_an_arc_that_takes_nothing_compares(arc):
    net = NetOperations.build([
        Place("Crates", int, [2], keys={"grams": Key(float, float)}), Place("Asks", int, [1]),
        Transition("Send", lambda ask, **_read: None, inputs=[
            Arcs.take("ask", "Asks"), arc("crate", "Crates", filter=Filters.at_least("grams", Parameter("limit"))),
        ]),
    ], params={"limit": 1}, exposed=True)
    with pytest.raises(ValueError, match="arc 'crate' of transition 'Send': filter 'at_least' compares key 'grams'"):
        NetParams.set(net, "limit", HUGE)
    assert net.params["limit"] == 1


def test_a_load_of_the_net_around_is_refused_for_one_in_a_net_inside():
    net = NetOperations.build([SubnetPlace("Dock", weighed(1))], exposed=True)
    saved = NetJson.save(net)
    [dock] = saved["marking"]["Dock"]
    held = {**dock, "params": {"limit": HUGE}, "built_with": {"limit": 1}}
    with pytest.raises(ValueError, match="input arc 'crate' of transition 'Send'.*too large for a number with a fraction"):
        NetJson.load_into(net, {**saved, "marking": {"Dock": [held]}})
    with pytest.raises(ValueError, match="too large for a number with a fraction"):
        NestedNets.set_param(net.subnet("Dock"), "limit", HUGE)
    assert net.subnet("Dock").params["limit"] == 1


def test_a_value_of_the_key_s_kind_and_a_parameter_no_filter_compares_are_taken():
    net = NetOperations.build([
        Place("Crates", int, [2], keys={"grams": Key(float, float)}),
        Transition("Send", lambda crate: None, inline=True,
                   inputs=[Arcs.take("crate", "Crates", filter=Filters.at_least("grams", Parameter("limit")))]),
    ], params={"limit": 1, "other": 1}, exposed=True)
    NetParams.set(net, "other", HUGE)
    NetParams.set(net, "limit", 10**300)
    assert net.params["other"] == HUGE and asyncio.run(NetOperations.fire(net)) is None
    NetParams.set(net, "limit", 2)
    assert asyncio.run(NetOperations.fire(net)) is not None


@pytest.mark.asyncio
async def test_the_wire_answers_it_invalid_params():
    wire = Wire(fractions)
    await wire.answer("load", {"net": "fractions"})
    answer = await wire.answer("set_param", {"param": "limit", "value": HUGE})
    assert answer["error"]["code"] == "invalid_params"
    assert answer["error"]["message"].endswith("a whole number too large for a number with a fraction")
    assert "result" in await wire.answer("fire", {})
