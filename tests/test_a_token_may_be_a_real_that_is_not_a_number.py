"""NaN and the two infinities are tokens at a place of reals: a broken sensor stops no net. JSON has
no number for them, so in a save and on the wire each is a text, ``"NaN"``, ``"Infinity"`` or
``"-Infinity"``, read back as the number wherever a real is asked for, within a larger token too.
Where a text is asked for they are texts."""

import asyncio
import copy
import json
import math
from typing import Any, Callable, Iterator, Optional, Union

import pytest
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from petritype import (
    Arcs, NestedNets, Net, NetJson, NetOperations, Place, QuantitativePlace, Templates, Transition, TypeMismatchError, petri_net,
)
from petritype.core.net_components import NetParams
from petritype.core.serialisation import JsonForm
from tests.firing_helpers import fire_and_land
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

WRITTEN = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}
every = pytest.mark.parametrize("text, number", WRITTEN.items(), ids=WRITTEN)


class Celsius(float):
    pass


class Probe(BaseModel):
    at: str
    reading: float
    offset: Optional[float] = None


class Survey(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    note: str = ""
    class_: float = Field(0.0, alias="class")
    probes: list[Probe] = []
    by_name: dict[str, float] = {}
    pair: tuple[float, float] = (0.0, 0.0)
    count: Union[int, float] = 0


class Loose(BaseModel):
    value: Union[float, str]


class Bounded(BaseModel):
    value: FiniteFloat


class Rover(BaseModel):
    speed: float
    log: Net


class Read(BaseModel):
    value: float


class Named(BaseModel):
    value: str


class Either(BaseModel):
    held: Union[Read, Named]


class Holder(BaseModel):
    held: Loose


def read(reading: float) -> float:
    return reading


def station() -> Net:
    return NetOperations.build([
        Place("Sensor", float, port=True), Place("Read", float), Place("Degrees", Celsius), Place("Probes", Probe), Place("Surveys", Survey),
        Place("Notes", str), Place("Counts", int),
        Transition("Read out", read, inputs=[Arcs.take("reading", "Sensor")], outputs=[Arcs.output("read", "Read")], inline=True),
    ], exposed=True)


def log() -> Net:
    return NetOperations.build([Place("Lines", float)], exposed=True)


@pytest.fixture(autouse=True)
def templates() -> Iterator[None]:
    Templates.register("Station", station)
    Templates.register("Log", log)
    yield
    Templates.forget("Station")
    Templates.forget("Log")


def filled(place: str, *tokens: Any) -> Net:
    net = Templates.build("Station")
    NestedNets.put(net, place, list(tokens))
    return net


def saved(net: Net) -> Any:
    """The save of ``net`` as another reader is given it: the text of valid JSON, read."""
    return json.loads(json.dumps(NetJson.save(net), allow_nan=False), parse_constant=pytest.fail)


def same(one: float, other: float) -> bool:
    """Whether two reals are one, a NaN, which equals nothing, among them."""
    return type(one) is type(other) and (one == other or (math.isnan(one) and math.isnan(other)))


# --- a token that is one ---


@every
@pytest.mark.asyncio
async def test_a_firing_lands_one_and_a_save_writes_its_text(text, number):
    net = filled("Sensor", 1.5, number)
    assert await fire_and_land(net, None) == 2
    form = saved(net)
    assert form["marking"]["Read"] == [1.5, text]
    [first, back] = NetJson.restore(form).place("Read").tokens
    assert first == 1.5 and same(back, number)


@every
@pytest.mark.parametrize("way", [
    lambda net: NetJson.restore(saved(net)), lambda net: NetJson.load_into(station(), saved(net)),
    lambda net: Net.model_validate_json(net.model_dump_json()), NestedNets.duplicate, copy.deepcopy, copy.copy,
])
def test_every_way_back_gives_the_number(way: Callable[[Net], Net], text, number):
    back = way(filled("Sensor", number, 2.0)).place("Sensor").tokens
    assert same(back[0], number) and back[1] == 2.0


@every
def test_a_subclass_of_float_is_written_so_and_read_as_itself(text, number):
    form = saved(filled("Degrees", Celsius(number)))
    assert form["marking"]["Degrees"] == [text]
    [back] = NetJson.restore(form).place("Degrees").tokens
    assert same(back, Celsius(number))


# --- within a larger token ---


@every
def test_a_real_within_a_model_is_written_and_read_so_at_any_depth(text, number):
    survey = Survey(
        note=text, class_=number, probes=[Probe(at=text, reading=number, offset=number), Probe(at="b", reading=1.0)],
        by_name={"NaN": number, "b": 2.0}, pair=(1.0, number), count=number,
    )
    form = saved(filled("Surveys", survey))
    assert form["marking"]["Surveys"] == [{
        "note": text, "class": text,
        "probes": [{"at": text, "reading": text, "offset": text}, {"at": "b", "reading": 1.0, "offset": None}],
        "by_name": {"NaN": text, "b": 2.0}, "pair": [1.0, text], "count": text,
    }]
    [back] = NetJson.restore(form).place("Surveys").tokens
    assert back.note == text and [probe.at for probe in back.probes] == [text, "b"]
    assert all(same(each, number) for each in (
        back.class_, back.probes[0].reading, back.probes[0].offset, back.by_name["NaN"], back.pair[1], back.count,
    ))
    assert back.pair[0] == 1.0 and back.by_name["b"] == 2.0 and back.probes[1].offset is None


@every
def test_a_token_that_carries_a_net_keeps_its_own_and_those_in_the_net(text, number):
    inner = Templates.build("Log")
    NestedNets.put(inner, "Lines", [number])
    written = JsonForm.encode(Rover(speed=number, log=inner), saving=True)
    assert written["speed"] == text and written["log"]["marking"]["Lines"] == [text]
    back = JsonForm.decode(Rover, json.loads(json.dumps(written, allow_nan=False)))
    assert same(back.speed, number) and same(back.log.place("Lines").tokens[0], number)


def test_a_save_builds_no_net_to_ask_what_becomes_of_such_a_real():
    built = []
    Templates.register("Counted", lambda: built.append(True) or log())
    try:
        inner = Templates.build("Counted")
        JsonForm.encode(Rover(speed=math.nan, log=inner), saving=True)
        assert built == [True], "the template was asked for the net alone"
    finally:
        Templates.forget("Counted")


def test_a_whole_number_too_large_for_a_real_is_refused_beside_one():
    with pytest.raises(ValueError, match="expected a finite number at reading, got a whole number too large"):
        JsonForm.decode(Probe, {"at": "a", "reading": 10**400, "offset": "NaN"})


# --- where it is a text, or nothing at all ---


@every
def test_a_place_of_texts_keeps_the_text(text, number):
    form = saved(filled("Notes", text))
    assert form["marking"]["Notes"] == [text] and NetJson.restore(form).place("Notes").tokens == [text]


@pytest.mark.parametrize("place, given", [
    ("Counts", "NaN"), ("Sensor", "nan"), ("Sensor", "inf"), ("Sensor", "+Infinity"), ("Sensor", " NaN"), ("Sensor", "1.5"),
    ("Sensor", math.nan), ("Probes", {"at": "a", "reading": "nan"}), ("Probes", {"at": "a", "reading": "1.5"}),
    ("Probes", {"at": "a", "reading": math.inf}),
])
def test_no_other_text_and_no_other_place_reads_as_one(place, given):
    net = station()
    with pytest.raises(TypeMismatchError):
        NetJson.import_marking(net, {place: [given]})
    assert list(net.place(place).tokens) == []


def test_a_field_of_finite_reals_reads_none():
    for text in WRITTEN:
        with pytest.raises(ValueError, match="finite number"):
            JsonForm.decode(Bounded, {"value": text})


@every
def test_a_field_of_reals_or_texts_cannot_tell_the_two_apart_so_the_number_is_not_saved(text, number):
    assert JsonForm.decode(Loose, {"value": text}) == Loose(value=text)
    assert JsonForm.encode(Loose(value=text)) == {"value": text} and JsonForm.encode(Loose(value=1.5)) == {"value": 1.5}
    for token, at in ((Loose(value=number), "value"), (Holder(held=Loose(value=number)), "held.value")):
        with pytest.raises(ValueError) as refused:
            JsonForm.encode(token)
        assert str(refused.value) == f"its {number} at '{at}' would be written {text!r}, which is read back as a text there"
    # Of two classes the name tells which, so the text is the number's in one and a text in the other.
    assert JsonForm.encode(Either(held=Read(value=number))) == {"held": {"Read": {"value": text}}}
    assert JsonForm.decode(Either, {"held": {"Named": {"value": text}}}) == Either(held=Named(value=text))


@every
def test_what_stays_finite_does(text, number):
    vat = NetOperations.build([QuantitativePlace("Vat", "real", 1.0)], params={"rate": 1.0}, exposed=True)
    for form in ({"marking": {"Vat": text}}, {"params": {"rate": text}}):
        with pytest.raises((TypeError, ValueError)):
            NetJson.load_into(vat, {**NetJson.save(vat), **form})
    with pytest.raises(ValueError):
        NetParams.set(vat, "rate", number)
    with pytest.raises(ValueError, match=f"Out of range float values are not JSON compliant: {number} at 'reading'"):
        NetOperations.build([], params={"probe": Probe(at="a", reading=number)})


@every
def test_a_parameter_given_as_the_text_is_refused_as_the_text_it_is(text, number):
    net = NetOperations.build([], params={"rate": 1.0, "probe": Probe(at="a", reading=1.0)}, exposed=True)
    for name, given, shown in (("rate", text, "a string"), ("probe", {"at": "a", "reading": text, "offset": None}, "a value of type dict")):
        with pytest.raises((TypeError, ValueError), match=f"parameter '{name}' is .*, and was given {shown}: "):
            NetJson.load_into(net, {**NetJson.save(net), "params": {**NetJson.save(net)["params"], name: given}})


# --- on the wire ---


@every
def test_the_wire_takes_and_gives_the_text(text, number):
    async def go() -> None:
        wire = Wire(petri_net(name="station")(station))
        await wire.send("load", {"net": "station"})
        for place, token in (("Sensor", text), ("Probes", {"at": "a", "reading": text, "offset": None}), ("Notes", text)):
            answer = await wire.answer("inject", {"place": place, "token": token})
            assert "result" in answer, answer
            [entry] = (await wire.answer("get_place_tokens", {"place": place}))["result"]["tokens"]
            told = (await wire.answer("get_token", {"id": entry["id"]}))["result"]
            assert (told["kind"], told["value"]) == ("json", token)
        found = (await wire.answer("query", {"places": ["Sensor"]}))["result"]
        assert [match["json"] for match in found["matches"]] == [text]
        refused = await wire.answer("inject", {"place": "Counts", "token": text})
        assert refused["error"]["code"] == "invalid_token"

    asyncio.run(go())

