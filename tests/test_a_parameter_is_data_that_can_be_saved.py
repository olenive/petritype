"""A net's parameter is always data that a save writes and a restore reads back as it was.

Checked as the parameter is declared, by its value and by what its factory's annotation
says, and at every set: ``NetParams.set``, ``NestedNets.set_param``, the runtime's
``SetParam``, a control, a load and the wire's ``set_param``. A type or a value that has no
saved form, or that comes back as something else, is refused with
``ParamNotSerializableError``, which names the net, the parameter and why, and never tells
the value. So no save fails, or loses a value unseen, because of a parameter.
"""

import asyncio
import dataclasses
import datetime
import decimal
import enum
import io
import json
import math
import uuid
from collections import Counter, OrderedDict, defaultdict, deque
from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Any, NamedTuple, Optional, Protocol, Union

import pytest
from pydantic import BaseModel, PydanticUserError, SecretStr

from petritype import (
    Arcs, HeldByFiringError, NestedNets, Net, NetJson, NetOperations, ParamNotSerializableError, Place, Templates,
    Transition, petri_net,
)
from petritype.core.events import ParamChanged
from petritype.core.net_components import NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec, RunContext, Runner, SetParam, apply_control
from firing_helpers import refusals_told

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


class Colour(str, enum.Enum):
    RED = "red"


class Size(enum.IntEnum):
    SMALL = 1


class Mood(enum.Enum):
    FINE = "fine"


class Name(str):
    pass


class Inked(str):
    """A string that carries more than its text."""

    def __new__(cls, text: str, ink: str = "black"):
        made = super().__new__(cls, text)
        made.ink = ink
        return made


class Pair(NamedTuple):
    left: int
    right: int


class Address(BaseModel):
    host: str
    ports: tuple[int, ...] = ()
    since: Optional[datetime.datetime] = None


class Loose(BaseModel):
    held: Any = None


class Keyed(BaseModel):
    key: SecretStr


class Cab(BaseModel):
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


class Listed(list):
    pass


@dataclasses.dataclass
class Spot:
    x: int


class Client:
    """A live thing, whose text would tell a secret."""

    def __repr__(self) -> str:
        return "Client(token='hunter2')"


class Sender(Protocol):
    def send(self) -> None: ...


def small() -> Net:
    return NetOperations.build([Place("In", int)], template="Small")


def net_with(value: Any) -> Net:
    return NetOperations.build([Place("In", int, port=True)], params={"p": value}, record_events=True, template="Desk")


SAVED = {
    "nothing": None, "true": True, "a whole number": 3, "a large whole number": 10**30, "a fraction": 2.5,
    "a string": "Ada", "a string of whole characters": "\u0416 caf\u00e9 \U0001f600", "a string subclass": Name("Ada"), "a string enumeration": Colour.RED,
    "a number enumeration": Size.SMALL, "a list": [1, "a", None, {"k": 2.5}], "a tuple": (1, "a"),
    "a named tuple": Pair(1, 2), "a dict": {"b": [1], "a": None}, "an ordered dict": OrderedDict(a=1),
    "a counter": Counter("aab"), "a length": 1.5 * SECOND, "a length of microseconds": 9 * SECOND / 1_000_000,
    "a length below nothing": -SECOND,
    "an instant": NINE + 250 * SECOND / 1000, "a model": Address(host="a", ports=(1, 2), since=NINE),
}
LOST = {
    "not a number": math.nan, "an infinity": math.inf, "a list of one": [math.inf], "a number too long": 10**5000,
    "a list of tuples": [(1, 2)], "a tuple of tuples": ((1, 2),), "a dict of a tuple": {"a": (1,)},
    "a dict by numbers": {1: "a"}, "a list of an enumeration": [Colour.RED], "a list subclass": Listed([1]),
    "a default dict": defaultdict(int, a=1), "a string with an attribute": Inked("x", "red"),
    "a set": {1}, "a frozen set": frozenset({1}), "a deque": deque([1]), "bytes": b"x",
    "a plain enumeration": Mood.FINE, "a decimal": decimal.Decimal("1.5"), "a uuid": uuid.UUID(int=1),
    "a date": NINE.date(), "a dataclass": Spot(1), "a list of lengths": [SECOND],
    "a length too long": datetime.timedelta.max,
    "an instant of a microsecond": NINE.replace(microsecond=1), "an instant with no zone": NINE.replace(tzinfo=None),
    "an instant elsewhere": NINE.astimezone(datetime.timezone(datetime.timedelta(hours=1))),
    "an instant before 1970": NINE.replace(year=1960),
    "a model of a secret": Keyed(key=SecretStr("hunter2")), "a model of a tuple": Loose(held=(1, 2)),
    "a model of a net": Cab(cabin=small()), "a net": small(),
    "half a character": "\ud800", "half a character in a list": ["a\ud83d"], "a dict by half a character": {"\udc00": 1},
    "a model of half a character": Address(host="\ud800"),
    "a function": lambda: None, "a class": int, "a client": Client(), "an open file": io.StringIO("x"),
}


@pytest.mark.parametrize("value", SAVED.values(), ids=SAVED)
def test_what_can_be_saved_is_declared_and_set_and_reads_back_as_itself(value):
    net = net_with(value)
    NetParams.set(net, "p", value)
    saved = json.loads(json.dumps(NetJson.save(net), allow_nan=False))
    other = NetJson.load_into(net_with(value), saved)
    assert other.params["p"] == value and type(other.params["p"]) is type(value)


@pytest.mark.parametrize("value", LOST.values(), ids=LOST)
def test_what_cannot_be_saved_is_refused_as_it_is_declared(value):
    with pytest.raises(ParamNotSerializableError) as refused:
        net_with(value)
    error = refused.value
    assert (error.net, error.parameter, error.act, error.also) == ("Desk", "p", None, ())
    assert error.why and error.why in str(error) and str(error).startswith("parameter 'p' cannot be saved: ")
    assert "made by a transition function from details held in parameters" in str(error)
    assert "hunter2" not in str(error), "a parameter's value is never told"


@pytest.mark.parametrize("value", LOST.values(), ids=LOST)
def test_a_parameter_of_any_kind_takes_nothing_that_cannot_be_saved(value):
    net = net_with(None)
    with pytest.raises(ParamNotSerializableError) as refused:
        NetParams.set(net, "p", value)
    assert (refused.value.net, refused.value.parameter, refused.value.act) == ("Desk", "p", "setting parameter 'p'")
    assert str(refused.value).startswith("setting parameter 'p' is refused: parameter 'p' cannot be saved: ")
    assert net.params["p"] is None and net.drain_events() == []


@pytest.mark.parametrize("value", [(1, 2), Colour.RED, SECOND, NINE, Address(host="a")])
def test_a_parameter_of_any_kind_takes_only_what_plain_json_holds(value):
    """Nothing says which type to read such a parameter back as."""
    with pytest.raises(ParamNotSerializableError, match="is written as JSON and reads back as a value of type"):
        NetParams.set(net_with(None), "p", value)


@pytest.mark.parametrize("value, why", [
    ("\ud800", "a value of type str holds half a character"),
    (Name("\ud800"), "a value of type Name holds half a character"),
    ({"a": ["b", "\ud800"]}, "a value of type dict holds half a character at ['a'][1]"),
    ({"a": {"\ud800": 1}}, r"a value of type dict holds half a character at ['a']['\ud800']"),
    (Address(host="\ud800"), "a value of type Address holds half a character at ['host']"),
])
def test_why_says_where_a_value_holds_half_a_character(value, why):
    with pytest.raises(ParamNotSerializableError) as refused:
        net_with(value)
    assert refused.value.why == why


@pytest.mark.parametrize("value, back", [(Listed([1]), "list"), (defaultdict(int, a=1), "dict")])
def test_a_type_pydantic_itself_refuses_is_refused_with_its_error_as_the_cause(value, back):
    """Its error is a ``TypeError`` in one version of pydantic and a ``RuntimeError`` in a later."""
    with pytest.raises(ParamNotSerializableError) as refused:
        net_with(value)
    name = type(value).__name__
    assert refused.value.why == f"a value of type {name} is written as JSON and reads back as a value of type {back}"
    assert isinstance(refused.value.__cause__, PydanticUserError)


def test_a_template_s_argument_of_a_type_pydantic_refuses_is_left_to_its_default():
    one = Listed([1])

    def shop(clients: list[Client] = None, shelf=one) -> Net:
        return NetOperations.build([Place("In", int, [int(clients is not None), len(shelf)])])

    Templates.register("A shop of clients", shop)
    try:
        built = Templates.build("A shop of clients", {"clients": [1], "shelf": [1, 2]})
    finally:
        Templates.forget("A shop of clients")
    assert built.place("In").tokens == [0, 1]


def test_why_names_where_a_value_is_lost_and_keeps_the_error_met():
    said = {
        "tuple in a list": ([0, {"a": (1,)}], "a value of type list is written as JSON and reads back at [1]['a'] as a value of type list, not tuple"),
        "microsecond": (LOST["an instant of a microsecond"], "a save keeps whole milliseconds, in UTC"),
        "model": (Loose(held=(1, 2)), "a value of type Loose is written as JSON and reads back at held as a value of type list, not tuple"),
        "net": (small(), "a value of type Net holds a net, which a token or a subnet place carries"),
    }
    for value, words in said.values():
        with pytest.raises(ParamNotSerializableError) as refused:
            net_with(value)
        assert words in refused.value.why
    with pytest.raises(ParamNotSerializableError) as refused:
        net_with({1})
    assert isinstance(refused.value.__cause__, TypeError) and "set is not JSON serializable" in refused.value.why


# --- what a factory declares ---------------------------------------------------------------


def built(annotation: Any, value: Any = None) -> Net:
    def desk(p=value) -> Net:
        return NetOperations.build([Place("In", int)], params={"p": p})
    desk.__annotations__["p"] = annotation
    return petri_net(name="desk")(desk)()


@pytest.mark.parametrize("annotation, named", [
    (Optional[Client], "Client"), (Client | None, "Client"), (Optional[Callable[[int], int]], "Callable"),
    (Optional[Sender], "Sender"), (Optional[set[int]], "set"), (Union[int, Client, None], "Client"),
    (Optional[Mood], "Mood"),
])
def test_a_declared_type_with_no_saved_form_is_refused_though_built_as_none(annotation, named):
    with pytest.raises(ParamNotSerializableError, match="a type that has no saved form") as refused:
        built(annotation)
    assert named in refused.value.why and refused.value.parameter == "p"


@pytest.mark.parametrize("annotation", [
    Optional[str], Optional[Address], Optional[datetime.timedelta], Optional[datetime.datetime], Optional[Colour],
    Optional[list[int]], Optional[Pair], Union[int, str, None], Optional[Any], Optional[Sequence], None, "Unknown",
])
def test_a_declared_type_with_a_saved_form_is_taken_though_built_as_none(annotation):
    assert built(annotation).params["p"] is None


def test_a_value_that_does_not_read_back_as_the_declared_type_is_refused():
    assert built(Sequence, [1]).params["p"] == [1]
    with pytest.raises(ParamNotSerializableError, match="reads back as a value of type list"):
        built(Sequence, (1, 2))
    assert built(float, 2).params["p"] == 2, "a whole number serves for a number with a fraction"


def test_a_template_is_refused_as_it_builds():
    def desk(client: Optional[Client] = None) -> Net:
        return NetOperations.build([Place("In", int)], params={"client": client})
    Templates.register("Client Desk", desk)
    try:
        with pytest.raises(ParamNotSerializableError):
            Templates.build("Client Desk")
    finally:
        Templates.forget("Client Desk")


# --- every way to set one ------------------------------------------------------------------


def by_command(net: Net, name: str, value: Any) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(SetParam(name, value))
    Runner.drain_inbox(ctx)


def by_control(net: Net, name: str, value: Any) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    apply_control(ctx, ControlSpec("", "text", "Set", lambda _text: SetParam(name, value)), "go")
    Runner.drain_inbox(ctx)


def by_load(net: Net, name: str, value: Any) -> None:
    NetJson.load_into(net, {"marking": {"In": [1]}, "params": {name: value}, "switched_on": {}, "autonomous": {}})


@pytest.mark.parametrize("set_it", [NetParams.set, NestedNets.set_param, by_command, by_control, by_load])
def test_every_set_refuses_what_cannot_be_saved_and_changes_nothing(set_it):
    net = net_with(2.5)
    with pytest.raises(ParamNotSerializableError, match="float has no saved form") as refused:
        set_it(net, "p", math.inf)
    told = [refused.value] if set_it in (by_command, by_control) else []
    assert net.params["p"] == 2.5 and refusals_told(net) == told and net.place_named("In").tokens == []
    NetParams.set(net, "p", 3)
    assert net.params["p"] == 3.0 and net.drain_events() == [ParamChanged("p")]


def test_a_value_of_another_kind_is_told_as_that_alone_and_what_holds_the_net_after_what_cannot_be_saved():
    with pytest.raises(TypeError, match="was given a value of type Client") as refused:
        NetParams.set(net_with(3), "p", Client())
    assert refused.value.also == ()

    inner = NetOperations.build([Place("Door", int, port=True)], params={"p": 2.5}, template="Cabin")
    net = NetOperations.build([
        Place("Bay", Cab, [Cab(cabin=inner)], nested=True), Place("Road", Cab, nested=True),
        Transition("Go", lambda cab: cab, inputs=[Arcs.take("cab", "Bay")], outputs=[Arcs.output("out", "Road")],
                   waits_for_launch=True),
    ])
    asyncio.run(NetOperations.fire(net, "Go"))
    with pytest.raises(ParamNotSerializableError) as held:
        NetParams.set(inner, "p", math.nan)
    assert [type(each) for each in held.value.also] == [HeldByFiringError] and held.value.net == "Cabin"


@petri_net(name="desk", controls={
    "mix": ControlSpec("", "button", "Mix", lambda _clicked: SetParam("rate", math.inf)),
})
def desk(
    rate: float = 2.5, wait: datetime.timedelta = SECOND, since: datetime.datetime = NINE,
    cells: tuple[tuple[int, int], ...] = (),
) -> Net:
    """``cells`` is declared as more than a save reads back: a tuple, whatever it holds."""
    return NetOperations.build(
        [Place("In", int, port=True)], params={"rate": rate, "wait": wait, "since": since, "cells": cells},
    )


@petri_net(name="clients")
def clients(client: Optional[Client] = None) -> Net:
    return NetOperations.build([Place("In", int, port=True)], params={"client": client})


def undecorated(client: Optional[Client] = None) -> Net:
    return NetOperations.build([Place("In", int, port=True)], params={"client": client})


async def wire(net: str, *requests: tuple[str, dict]) -> tuple[Owner, list[dict]]:
    owner = Owner(Registry.from_factories([desk, clients, undecorated]))
    answers = []
    for n, (method, params) in enumerate([("load", {"net": net}), *requests]):
        out = await owner.handle({"id": str(n), "method": method, "params": params})
        answers += [line for line in out.lines if line.get("id") == str(n)]
    return owner, answers


def test_the_wire_refuses_a_set_and_a_press_of_what_cannot_be_saved():
    owner, [_, pressed, given, length, instant] = asyncio.run(wire(
        "desk", ("press", {"control": "mix"}), ("set_param", {"param": "cells", "value": [[1, 2]]}),
        ("set_param", {"param": "wait", "value": 0.25}),
        ("set_param", {"param": "since", "value": "2026-12-13T10:00:00Z"}),
    ))
    assert pressed["error"]["code"] == given["error"]["code"] == "invalid_params"
    assert pressed["error"]["message"].startswith("a press of 'mix' is refused: parameter 'rate' cannot be saved: ")
    assert "result" in length and "result" in instant
    params = NetJson.save(owner._loaded.outer.net)["params"]
    assert given["error"]["message"].startswith("setting parameter 'cells' is refused: parameter 'cells' cannot be saved")
    assert params == {"rate": 2.5, "wait": 0.25, "since": "2026-12-13T10:00:00.000Z", "cells": []}


@pytest.mark.parametrize("net", ["clients", "undecorated"])
def test_the_wire_answers_load_failed_for_a_net_that_declares_what_cannot_be_saved(net):
    _owner, [answer] = asyncio.run(wire(net))
    assert answer["error"]["code"] == "load_failed" and "ParamNotSerializableError" in answer["error"]["message"]


def test_a_length_and_an_instant_are_saved_as_the_wire_writes_them():
    Templates.register("Timed Desk", desk)
    try:
        net = Templates.build("Timed Desk")
        saved = NetJson.save(net)
        assert saved["params"] == {"rate": 2.5, "wait": 1.0, "since": "2026-12-13T09:00:00.000Z", "cells": []}
        restored = NetJson.restore(saved)
        assert dict(restored.params) == dict(deepcopy(net).params) == {
            "rate": 2.5, "wait": SECOND, "since": NINE, "cells": (),
        }
        for name, given in {"wait": "PT1S", "since": "2026-12-13T10:00:00+01:00"}.items():
            with pytest.raises(TypeError, match=f"parameter '{name}' is a value of type"):
                NetJson.load_into(net, {**saved, "params": {**saved["params"], name: given}})
    finally:
        Templates.forget("Timed Desk")
