"""A parameter keeps the kind its factory declares, or else the kind it was built with.

A string, a whole number, true or false, and a number with a fraction are four
kinds: a parameter of one takes only that kind, a whole number serving, as a number
with a fraction, for the last, and true and false being no numbers. A parameter of
another type takes only that type. A factory's annotation, a class or a class or
``None``, is the kind; any other annotation, or none, leaves the type of the value
built with, and one built as ``None`` then takes any value. A set of another kind,
by every path, is refused and changes nothing: ``NetParams.set``,
``NestedNets.set_param``, the runtime's ``SetParam``, a control, the wire's
``set_param`` (``invalid_params``) and a load or restore that lists parameters, which
decodes each by its kind first, so that a save restores.
"""

import asyncio
import datetime
import enum
import logging
import pickle
from copy import deepcopy
from typing import Any, Optional, Union

import pytest
from pydantic import BaseModel

from petritype import Arcs, Filters, NestedNets, NetJson, NetOperations, Parameter, Place, SubnetPlace, Templates
from petritype import ParamTypeMismatchError, Transition, petri_net
from petritype.core.events import ParamChanged
from petritype.core.net_components import Net, NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec, RunContext, Runner, SetParam, apply_control
from firing_helpers import refusals_told

NINE = datetime.datetime(2026, 12, 13, 9, 0, tzinfo=datetime.timezone.utc)


class Point(BaseModel):
    x: int


def through(n: int) -> int:
    return n


def net_with(value) -> Net:
    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int),
        Transition("Move", through, inputs=[Arcs.take("n", "In")], outputs=[Arcs.output("out", "Out")]),
    ], params={"p": value}, record_events=True, exposed=True)


REFUSED = [
    ("Ada", 3, "a string", "a whole number"),
    ("Ada", None, "a string", "None"),
    (3, "three", "a whole number", "a string"),
    (3, True, "a whole number", "true or false"),
    (3, 2.5, "a whole number", "a number with a fraction"),
    (3, None, "a whole number", "None"),
    (True, 1, "true or false", "a whole number"),
    (False, "no", "true or false", "a string"),
    (2.5, True, "a number with a fraction", "true or false"),
    (2.5, "2.5", "a number with a fraction", "a string"),
    (NINE, "2026-12-13T09:00:00Z", "a value of type datetime", "a string"),
    ([1, 2], (1, 2), "a value of type list", "a value of type tuple"),
    (Point(x=1), {"x": 2}, "a value of type Point", "a value of type dict"),
]


@pytest.mark.parametrize("built, given, has, was", REFUSED)
def test_a_set_of_another_kind_is_refused_naming_the_parameter_and_both_kinds(built, given, has, was):
    for set_it in (NetParams.set, NestedNets.set_param):
        net = net_with(built)
        with pytest.raises(TypeError) as refused:
            set_it(net, "p", given)
        assert str(refused.value).startswith(
            f"setting parameter 'p' is refused: parameter 'p' is {has}, and was given {was}"
        ), str(refused.value)
        assert net.params["p"] == built and type(net.params["p"]) is type(built), "nothing changed"
        assert net.drain_events() == [], "nothing told"


@pytest.mark.parametrize("built, given", [
    ("Ada", "Bo"), (3, 4), (True, False), (2.5, 3.5), (NINE, NINE + datetime.timedelta(hours=1)),
    ([1, 2], [3]), (Point(x=1), Point(x=2)),
])
def test_a_set_of_the_same_kind_is_taken(built, given):
    net = net_with(built)
    NetParams.set(net, "p", given)
    assert net.params["p"] == given and net.drain_events() == [ParamChanged("p")]


def test_a_whole_number_serves_for_a_number_with_a_fraction_and_is_kept_as_one():
    net = net_with(2.5)
    NetParams.set(net, "p", 3)
    assert net.params["p"] == 3.0 and type(net.params["p"]) is float
    NetParams.set(net, "p", 4.5)
    assert net.params["p"] == 4.5


def test_a_parameter_built_as_none_takes_any_value_plain_json_holds():
    net = net_with(None)
    for value in ("Ada", 3, True, 2.5, None, [1], {"x": 1}):
        NetParams.set(net, "p", value)
        assert net.params["p"] == value and type(net.params["p"]) is type(value)


class Parcel(BaseModel):
    zone: int


def test_the_build_refuses_a_parameter_built_as_none_that_a_filter_compares_a_key_with():
    with pytest.raises(ValueError, match="with parameter 'home', which is null"):
        NetOperations.build([
            Place("Dock", Parcel, keys=("zone",)), Place("Out", Parcel),
            Transition("Move", lambda parcel: parcel, inputs=[
                Arcs.take("parcel", "Dock", filter=Filters.equal("zone", Parameter("home"))),
            ], outputs=[Arcs.output("out", "Out")]),
        ], params={"home": None})


# --- the runtime's command and a control ---------------------------------------------------


def drained(net: Net, command, *, strict: bool) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)


def test_the_runtime_refuses_a_set_net_param_of_another_kind(caplog):
    net = net_with(3)
    with pytest.raises(ValueError, match="setting parameter 'p' is refused: parameter 'p' is a whole number, and was given a string"):
        drained(net, SetParam("p", "three"), strict=True)
    with caplog.at_level(logging.WARNING):
        drained(net, SetParam("p", "three"), strict=False)
    assert "parameter 'p' is a whole number, and was given a string" in caplog.text
    assert net.params["p"] == 3 and [type(each) for each in refusals_told(net)] == [ParamTypeMismatchError] * 2
    drained(net, SetParam("p", 4), strict=True)
    assert net.params["p"] == 4 and net.drain_events() == [ParamChanged("p")]


def test_the_runtime_takes_a_whole_number_for_a_number_with_a_fraction_as_one():
    net = net_with(2.5)
    drained(net, SetParam("p", 3), strict=True)
    assert net.params["p"] == 3.0 and type(net.params["p"]) is float


def test_a_control_that_sets_a_parameter_to_another_kind_is_refused():
    net = net_with(3)
    spec = ControlSpec("", "text", "Say", lambda text: SetParam("p", text))
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    apply_control(ctx, spec, "three")
    with pytest.raises(ValueError, match="parameter 'p' is a whole number, and was given a string") as refused:
        Runner.drain_inbox(ctx)
    assert net.params["p"] == 3 and refusals_told(net) == [refused.value]


# --- the wire ---------------------------------------------------------------------------


@petri_net(name="kinds", controls={
    "say": ControlSpec("", "text", "Say", lambda text: SetParam("count", text)),
    "clear": ControlSpec("", "button", "Clear", lambda _clicked: SetParam("label", None)),
})
def kinds(label: Optional[str] = "Ada", note: Optional[str] = None, code: Union[int, str] = 3):
    """``label`` and ``note`` decode by their annotations, a string or ``null``, which
    is their kind; ``code``'s annotation, a union of two kinds, decodes it, and its kind
    is the type it was built with, a whole number; ``tags`` and ``pair`` decode by the
    type they were built with, a list and a tuple."""
    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int),
        Transition("Move", through, inputs=[Arcs.take("n", "In")], outputs=[Arcs.output("out", "Out")]),
    ], params={
        "count": 3, "rate": 2.5, "mode": None, "label": label, "note": note, "code": code, "tags": ["a"], "pair": (1, 2),
    })


async def wire(*requests) -> tuple[Owner, list[dict]]:
    """The owner, loaded with ``kinds``, and the line answering each request."""
    owner = Owner(Registry.from_factories([kinds]))
    answers = []
    for n, (method, params) in enumerate([("load", {"net": "kinds", "threads": 4}), *requests]):
        out = await owner.handle({"id": str(n), "method": method, "params": params})
        [answer] = [line for line in out.lines if line.get("id") == str(n)]
        answers.append(answer)
    return owner, answers[1:]


def test_the_wire_refuses_a_set_param_of_another_kind_with_invalid_params():
    owner, answers = asyncio.run(wire(
        ("set_param", {"param": "count", "value": 2.5}),
        ("set_param", {"param": "rate", "value": True}),
        ("set_param", {"param": "note", "value": 3}),
        ("set_param", {"param": "code", "value": "x"}),
        ("set_param", {"param": "tags", "value": "b"}),
        ("set_param", {"param": "count", "value": 4}),
        ("set_param", {"param": "rate", "value": 3}),
        ("set_param", {"param": "code", "value": 5}),
        ("set_param", {"param": "tags", "value": ["b"]}),
        ("set_param", {"param": "pair", "value": [3, 4]}),
    ))
    refused, taken = answers[:5], answers[5:]
    assert [answer["error"]["code"] for answer in refused] == ["invalid_params"] * 5
    assert refused[3]["error"]["message"] == (
        "parameter 'code' is a whole number, and was given a string: a parameter keeps the kind it was declared or "
        "built with"
    )
    assert refused[4]["error"]["message"].startswith("parameter 'tags' is a value of type list, and was given a string")
    assert all("result" in answer for answer in taken), taken
    params = owner._loaded.outer.net.params
    assert (params["count"], params["rate"], params["code"], params["tags"]) == (4, 3.0, 5, ["b"])
    assert type(params["rate"]) is float and params["pair"] == (3, 4)


def plain(label: Optional[str] = "Ada"):
    """A factory with no decorator, which the runner serves all the same."""
    return NetOperations.build([Place("In", int, [1], port=True)], params={"label": label})


def test_the_runner_keeps_the_kind_a_factory_with_no_decorator_declares():
    async def go():
        owner = Owner(Registry.from_factories([plain]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "plain"}})
        out = await owner.handle({"id": "2", "method": "set_param", "params": {"param": "label", "value": None}})
        return owner, out.lines
    owner, lines = asyncio.run(go())
    assert "result" in lines[-1], lines
    assert owner._loaded.outer.net.params["label"] is None


def test_the_wire_clears_an_optional_parameter_built_with_a_value_and_sets_it_again():
    owner, answers = asyncio.run(wire(
        ("set_param", {"param": "label", "value": None}),
        ("set_param", {"param": "label", "value": "Bo"}),
        ("press", {"control": "clear"}),
        ("set_param", {"param": "note", "value": "x"}),
        ("set_param", {"param": "note", "value": None}),
    ))
    assert all("result" in answer for answer in answers), answers
    params = owner._loaded.outer.net.params
    assert params["label"] is None and params["note"] is None


def test_a_load_with_an_override_keeps_the_declared_kind():
    async def go():
        owner = Owner(Registry.from_factories([kinds]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "kinds", "params": {"label": "Cy"}}})
        out = await owner.handle({"id": "2", "method": "set_param", "params": {"param": "label", "value": None}})
        return owner, out.lines
    owner, lines = asyncio.run(go())
    assert "result" in lines[-1], lines
    assert owner._loaded.outer.net.params["label"] is None, "an override can be cleared over the wire"


def test_the_wire_lets_a_parameter_built_as_none_take_any_value():
    owner, answers = asyncio.run(wire(
        ("set_param", {"param": "mode", "value": 3}),
        ("set_param", {"param": "mode", "value": "fast"}),
        ("set_param", {"param": "mode", "value": None}),
        ("set_param", {"param": "mode", "value": [1, 2]}),
    ))
    assert all("result" in answer for answer in answers), answers
    assert owner._loaded.outer.net.params["mode"] == [1, 2]


def test_a_press_whose_control_sets_a_parameter_to_another_kind_is_invalid_params_as_set_param_is():
    owner, [answer] = asyncio.run(wire(("press", {"control": "say", "value": "three"})))
    assert answer["error"] == {"code": "invalid_params", "message": (
        "a press of 'say' is refused: parameter 'count' is a whole number, and was given a string: "
        "a parameter keeps the kind it was declared or built with"
    )}
    assert owner._loaded.outer.net.params["count"] == 3


# --- a load and a restore ------------------------------------------------------------------


def register_kinds(templates) -> None:
    templates.append("Kinds Inner")
    templates.append("Kinds Outer")
    Templates.register("Kinds Inner", lambda: NetOperations.build([
        Place("Lobby", int, [1], port=True),
    ], params={"speed": 1}, template="Kinds Inner"))
    Templates.register("Kinds Outer", lambda: NetOperations.build([
        Place("In", int, [1, 2]), SubnetPlace("Level", Templates.build("Kinds Inner")),
    ], params={"count": 3, "rate": 2.5, "mode": None}, template="Kinds Outer"))


@pytest.fixture
def templates():
    names: list[str] = []
    yield names
    for name in names:
        Templates.forget(name)


@pytest.mark.parametrize("change, message", [
    (lambda saved: saved["params"].update(count="three"), "a load is refused: parameter 'count' is a whole number, and was given a string"),
    (lambda saved: saved["params"].update(rate=None), "a load is refused: parameter 'rate' is a number with a fraction, and was given None"),
    (lambda saved: saved["marking"]["Level"][0]["params"].update(speed=True),
     "a load of subnet place 'Level' is refused: parameter 'speed' is a whole number, and was given true or false"),
])
def test_a_load_and_a_restore_that_list_a_parameter_of_another_kind_are_refused(templates, change, message):
    register_kinds(templates)
    net = Templates.build("Kinds Outer")
    saved = NetJson.save(net)
    saved["marking"]["In"] = [7]
    change(saved)
    before = NetJson.save(net)
    with pytest.raises(TypeError) as refused:
        NetJson.load_into(net, saved)
    assert str(refused.value).startswith(message), str(refused.value)
    assert NetJson.save(net) == before, "nothing changed"
    with pytest.raises(TypeError, match=message):
        NetJson.restore(saved)


def test_a_load_takes_a_whole_number_for_a_number_with_a_fraction_as_one_and_any_value_where_built_as_none(templates):
    register_kinds(templates)
    saved = NetJson.save(Templates.build("Kinds Outer"))
    saved["built_with"] = dict(saved["params"])
    saved["params"].update(rate=3, mode="fast")
    restored = NetJson.restore(saved)
    assert restored.params["rate"] == 3.0 and type(restored.params["rate"]) is float
    assert restored.params["mode"] == "fast"


# --- a declared kind -------------------------------------------------------------------------


class Colour(str, enum.Enum):
    RED = "red"
    BLUE = "blue"


class Size(enum.IntEnum):
    SMALL = 1
    BIG = 2


def tagged(
    label: Optional[str] = "Ada", note: Optional[str] = None, rate: float = 2, code: Union[int, str] = 3,
    either: Optional[Union[int, str]] = 3, anything: Any = 1, size: str = "5",
) -> Net:
    """``label`` and ``note`` declare a string or nothing, ``rate`` a number with a
    fraction, built with a whole number; ``code`` and ``either``, unions of two
    kinds, ``anything``, and ``size``, built as a whole number its annotation does not
    admit, keep the kind they were built with."""
    return NetOperations.build([
        Place("In", int, [1], port=True),
    ], params={
        "label": label, "note": note, "rate": rate, "code": code, "either": either, "anything": anything,
        "size": int(size),
    },
        template="Tagged", record_events=True, exposed=True)


def kept() -> Net:
    return NetOperations.build([Place("In", int)], params={
        "pair": (1, 2), "colour": Colour.RED, "size": Size.SMALL, "rate": 2.5, "label": "Ada",
    }, template="Kept")


@pytest.fixture
def declared():
    Templates.register("Tagged", tagged)
    Templates.register("Kept", kept)
    yield
    Templates.forget("Tagged")
    Templates.forget("Kept")


def set_by_command(net: Net, name: str, value) -> None:
    drained(net, SetParam(name, value), strict=True)


def set_by_control(net: Net, name: str, value) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    apply_control(ctx, ControlSpec("", "text", "Set", lambda _text: SetParam(name, value)), "go")
    Runner.drain_inbox(ctx)


def set_by_load(net: Net, name: str, value) -> None:
    saved = NetJson.save(net)
    saved.setdefault("built_with", dict(saved["params"]))
    saved["params"][name] = value
    NetJson.load_into(net, saved)


EVERY_PATH = [NetParams.set, NestedNets.set_param, set_by_command, set_by_control, set_by_load]


@pytest.mark.parametrize("set_it", EVERY_PATH)
def test_an_optional_parameter_built_with_a_value_is_cleared_and_set_again_by_every_path(declared, set_it):
    net = Templates.build("Tagged")
    set_it(net, "label", None)
    assert net.params["label"] is None
    set_it(net, "label", "Bo")
    assert net.params["label"] == "Bo"


@pytest.mark.parametrize("set_it", EVERY_PATH)
def test_an_optional_parameter_built_as_nothing_takes_its_declared_kind_and_refuses_another(declared, set_it):
    net = Templates.build("Tagged")
    set_it(net, "note", "x")
    assert net.params["note"] == "x"
    with pytest.raises((TypeError, ValueError), match="parameter 'note' is a string or None, and was given a whole number"):
        set_it(net, "note", 3)
    assert net.params["note"] == "x"
    set_it(net, "note", None)
    assert net.params["note"] is None


def test_a_declared_number_with_a_fraction_built_with_a_whole_number_takes_a_fraction(declared):
    net = Templates.build("Tagged")
    NetParams.set(net, "rate", 2.5)
    assert net.params["rate"] == 2.5


@pytest.mark.parametrize("name, given, was", [
    ("code", "x", "a string"), ("either", None, "None"), ("anything", "x", "a string"), ("size", "6", "a string"),
])
def test_an_annotation_that_is_no_one_kind_or_not_of_the_value_built_with_leaves_the_built_kind(
    declared, name, given, was,
):
    net = Templates.build("Tagged")
    with pytest.raises(TypeError, match=f"parameter '{name}' is a whole number, and was given {was}:"):
        NetParams.set(net, name, given)


def test_a_decorated_factory_a_restore_a_copy_and_a_pickle_keep_the_declared_kind(declared):
    net = Templates.build("Tagged")
    for other in (kinds(), NetJson.restore(NetJson.save(net)), deepcopy(net), pickle.loads(pickle.dumps(net))):
        NetParams.set(other, "label", None)
        assert other.params["label"] is None


# --- a save restores -------------------------------------------------------------------------


def test_a_save_of_a_tuple_an_enumeration_a_fraction_and_nothing_restores_as_it_was(declared):
    net = Templates.build("Kept")
    for name, value in {"pair": (3, 4), "colour": Colour.BLUE, "size": Size.BIG, "rate": 4.0}.items():
        NetParams.set(net, name, value)
    saved = NetJson.save(net)
    assert saved["params"] == {"pair": [3, 4], "colour": "blue", "size": 2, "rate": 4.0, "label": "Ada"}
    restored = NetJson.restore(saved)
    assert dict(restored.params) == dict(net.params)
    assert [type(restored.params[name]) for name in ("pair", "colour", "size", "rate")] == [tuple, Colour, Size, float]
    saved["params"]["rate"] = 4
    assert type(NetJson.restore(saved).params["rate"]) is float, "a whole number saved for a fraction"
    tagged_net = Templates.build("Tagged")
    NetParams.set(tagged_net, "label", None)
    assert NetJson.restore(NetJson.save(tagged_net)).params["label"] is None, "an optional one saved as nothing"


def test_a_load_refuses_a_value_that_does_not_decode_to_its_kind(declared):
    net = Templates.build("Kept")
    saved = NetJson.save(net)
    saved["params"]["colour"] = "green"
    with pytest.raises(TypeError, match="parameter 'colour' is a value of type Colour, and was given a string"):
        NetJson.load_into(net, saved)
    assert net.params["colour"] is Colour.RED
