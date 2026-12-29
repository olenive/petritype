"""A place whose tokens are an optional, one of several types or a list has a JSON form where each
type in it has one and JSON tells them apart: a token is written as a place of its own type would
write it, ``None`` as ``null`` and a list as an array, and read back as the type it was."""

import asyncio
import json
import math
from typing import Annotated, Any, Iterator, Literal, Optional, Union

import pytest
from pydantic import BaseModel, ConfigDict, Field, RootModel, computed_field, field_serializer, model_serializer

from petritype import NestedNets, Net, NetJson, NetOperations, NotSerializableError, Place, Templates, TypeMismatchError, petri_net
from petritype.core.serialisation import JsonForm
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire


class Colour(str):
    pass


class Order(BaseModel):
    id: int


class Refund(BaseModel):
    id: int
    why: str


class Note(BaseModel):
    id: int
    text: str = ""


class Twin(BaseModel):
    id: int


class Cat(BaseModel):
    kind: Literal["cat"] = "cat"
    name: str


class ByAlias(BaseModel):
    number: int = Field(alias="id")


class Numbers(RootModel[list[int]]):
    pass


class Opaque:
    pass


class Worked(BaseModel):
    id: int

    @computed_field
    @property
    def why(self) -> str:
        return "worked out"


class Open(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int


class Hidden(BaseModel):
    id: int
    secret: str = Field(exclude=True)


class Spelt(BaseModel):
    id: int
    name: int

    @field_serializer("name")
    def _as_text(self, name: int) -> str:
        return str(name)


class Written(BaseModel):
    id: int
    name: str

    @model_serializer
    def _as_a_list(self) -> list:
        return [self.id, self.name]


class TwoNames(BaseModel):
    id: int
    why: str = Field(validation_alias="reason", serialization_alias="because")


class Read(BaseModel):
    value: float


class Named(BaseModel):
    value: str


class Rover(BaseModel):
    speed: float
    log: Net


class Counts(BaseModel):
    of: dict[str, int]


class Dog(BaseModel):
    kind: Literal["dog"] = "dog"
    name: str


def shelf(kind: Any, *tokens: Any) -> Net:
    return NetOperations.build([Place("Shelf", kind, list(tokens))], exposed=True)


def through_a_save(kind: Any, *tokens: Any) -> tuple[Any, list]:
    """What a save writes for ``tokens`` at a place of ``kind``, as text, and what its restore gives."""
    Templates.register("Shelf", lambda: shelf(kind))
    net = Templates.build("Shelf")
    NestedNets.put(net, "Shelf", list(tokens))
    text = json.dumps(NetJson.save(net), allow_nan=False)
    return json.loads(text)["marking"]["Shelf"], list(NetJson.restore(json.loads(text)).place("Shelf").tokens)


@pytest.fixture(autouse=True)
def the_template() -> Iterator[None]:
    yield
    if "Shelf" in Templates.names():
        Templates.forget("Shelf")


# --- what has a form ---


@pytest.mark.parametrize("kind, tokens, written", [
    (Optional[int], [1, None], [1, None]),
    (int | None, [1, None], [1, None]),
    (Union[int, str], [1, "1"], [1, "1"]),
    (Union[bool, int, None], [True, 1, None], [True, 1, None]),
    (list[int], [[], [1, 2]], [[], [1, 2]]),
    (list[Optional[int]], [[1, None]], [[1, None]]),
    (Optional[list[int]], [None, []], [None, []]),
    (list[list[str]], [[["a"], []]], [[["a"], []]]),
    (Optional[Colour], [Colour("red"), None], ["red", None]),
    (list[Order], [[Order(id=1)]], [[{"id": 1}]]),
    (Optional[ByAlias], [ByAlias(id=1)], [{"id": 1}]),
    (Union[Order, list[Order], str], [Order(id=1), [Order(id=2)], "x"], [{"id": 1}, [{"id": 2}], "x"]),
    (Union[Order, Refund], [Order(id=1), Refund(id=1, why="late")], [{"id": 1}, {"id": 1, "why": "late"}]),
    (Union[Refund, Order], [Order(id=1), Refund(id=1, why="late")], [{"id": 1}, {"id": 1, "why": "late"}]),
    (Union[list[int], list[str]], [[1], ["a"], []], [[1], ["a"], []]),
    (Union[Order, Cat], [Cat(name="Tib")], [{"kind": "cat", "name": "Tib"}]),
    (Union[Cat, Dog], [Dog(name="Rex"), Cat(name="Tib")], [{"kind": "dog", "name": "Rex"}, {"kind": "cat", "name": "Tib"}]),
    (Union[Read, Named], [Read(value=1.5), Named(value="1.5")], [{"value": 1.5}, {"value": "1.5"}]),
    (list[Union[Order, Refund]], [[Refund(id=1, why="late")]], [[{"id": 1, "why": "late"}]]),
])
def test_a_token_is_written_as_its_own_type_is_and_read_back_as_it_was(kind, tokens, written):
    found, back = through_a_save(kind, *tokens)
    assert found == written and [type(each) for each in found] == [type(each) for each in written]
    assert back == tokens and [type(each) for each in back] == [type(each) for each in tokens]
    for one, other in zip(back, tokens):
        if isinstance(other, list):
            assert [type(each) for each in one] == [type(each) for each in other]


@pytest.mark.parametrize("kind", [Optional[float], list[float], Union[float, Order, None]])
def test_a_real_that_is_not_a_number_is_written_as_its_text_there_too(kind):
    tokens = [[math.nan, 1.0]] if kind == list[float] else [math.nan, 1.0]
    found, back = through_a_save(kind, *tokens)
    assert json.dumps(found) == ('[["NaN", 1.0]]' if kind == list[float] else '["NaN", 1.0]')
    [first, second] = back[0] if kind == list[float] else back
    assert math.isnan(first) and type(second) is float and second == 1.0


def test_so_it_is_in_one_of_two_lists():
    found, [[back]] = through_a_save(Union[list[float], list[Order]], [math.nan])
    assert found == [["NaN"]] and math.isnan(back)


def test_a_whole_number_given_for_a_real_is_read_as_the_real():
    assert [type(JsonForm.decode(Optional[float], given)) for given in (1, None)] == [float, type(None)]


def test_a_net_in_a_list_is_written_as_its_saved_form():
    Templates.register("A Cabin In A List", lambda: NetOperations.build([Place("Seats", Optional[str], [None, "Ann"])], exposed=True))
    try:
        [[written, other]], [[back, none]] = through_a_save(list[Optional[Net]], [Templates.build("A Cabin In A List"), None])
        assert written["marking"] == {"Seats": [None, "Ann"]} and other is None
        assert list(back.place("Seats").tokens) == [None, "Ann"] and none is None
        with pytest.raises(ValueError, match="the net was not built from a template"):
            shelf(list[Net], [NetOperations.build([])]).export_marking()
    finally:
        Templates.forget("A Cabin In A List")


@pytest.mark.parametrize("kind, number, text", [
    (Union[float, str], math.nan, "NaN"), (list[Union[float, str]], [1.0, math.inf], [1.0, "Infinity"]),
    (Union[list[float], list[str]], [-math.inf], ["-Infinity"]), (Union[Read, Named], Read(value=math.nan), Named(value="NaN")),
])
def test_where_the_text_may_be_meant_it_is_and_the_number_is_not_saved(kind, number, text):
    assert through_a_save(kind, text)[1] == [text]
    with pytest.raises(ValueError, match="token 1 of 'Shelf' will not encode as JSON: its .* would be written .*, which is read back as a text there"):
        shelf(kind, number).export_marking()


def test_a_save_builds_no_net_to_ask_what_becomes_of_such_a_real_in_one_of_two_models():
    built = []
    Templates.register("A Counted Log", lambda: built.append(True) or NetOperations.build([], exposed=True))
    try:
        rover = Rover(speed=math.nan, log=Templates.build("A Counted Log"))
        assert JsonForm.encode(rover, Union[Order, Rover], saving=True)["speed"] == "NaN" and built == [True]
    finally:
        Templates.forget("A Counted Log")


@pytest.mark.parametrize("kind, token", [
    (list[str], ["a", "\ud800"]), (list[Refund], [Refund(id=1, why="\ud800")]), (list[Counts], [Counts(of={"\ud800": 1})]),
])
def test_a_list_with_half_a_character_is_not_saved(kind, token):
    with pytest.raises(ValueError, match="token 1 of 'Shelf' will not encode as JSON: it holds half a character"):
        shelf(kind, token).export_marking()


# --- what has none ---


DOUBTFUL = [
    Union[int, float], Optional[Union[int, float]], list[Union[int, float]], Union[list[int], list[float]], Union[str, Colour],
    Union[Order, Twin], Union[Order, Note], Union[Order, Numbers], Union[list[int], Numbers], Union[Order, Net], Optional[Numbers],
    Union[Refund, Worked], Union[Refund, Open], Union[Refund, Hidden], Union[Named, Spelt], Union[list[int], Written],
    Union[Order, TwoNames], Union[list[Order], list[Refund]],
]
NO_FORM = [
    Optional[Opaque], list[Opaque], Union[int, Opaque], list, dict[str, int], Optional[dict[str, int]], Union[Order, dict[str, int]],
    tuple[int, str], set[int], Any, Literal["a", "b"], Annotated[int, "metres"], bytes,
]


@pytest.mark.parametrize("kind, why", [
    *((kind, ", since JSON cannot tell a value of .* from one of .*") for kind in DOUBTFUL), *((kind, "") for kind in NO_FORM),
], ids=str)
def test_a_place_of_any_other_type_has_no_form_and_its_save_says_so(kind, why):
    net = shelf(kind)
    assert not JsonForm.place_type(kind)
    with pytest.raises(NotSerializableError, match=f"place 'Shelf' .* has no JSON form{why}, so the marking cannot be saved"):
        net.export_marking()
    with pytest.raises(TypeMismatchError, match="has no JSON form"):
        net.import_marking({"Shelf": [1]})


def test_a_type_json_cannot_tell_apart_says_which_two():
    for kind, one, other in (
        (Optional[Union[int, float]], "int", "float"), (Union[Order, str, Note], "Order", "Note"),
        (list[Union[str, Colour]], "str", "Colour"),
    ):
        with pytest.raises(NotSerializableError) as refused:
            shelf(kind).export_marking()
        assert f"JSON cannot tell a value of {one} from one of {other}" in str(refused.value)


# --- what is refused at a place that has one ---


@pytest.mark.parametrize("kind, given, why", [
    (Optional[int], "a", "expected an integer, got \"a\""),
    (Optional[int], 1.0, "expected an integer, got 1.0"),
    (Optional[int], True, "expected int, got a boolean"),
    (Union[int, str], None, "expected int | str, got null"),
    (Union[int, str], [1], "expected int | str, got [1]"),
    (Union[int, str], 1.5, "expected an integer, got 1.5"),
    (list[int], 3, "expected a list, got 3"),
    (list[int], [1, "a"], "[1]: expected an integer, got \"a\""),
    (list[list[int]], [[], [1, None]], "[1][1]: expected a JSON scalar for int, got NoneType"),
    (Optional[list[int]], {"a": 1}, "expected a list, got {\"a\": 1}"),
    (list[str], ["\ud800"], "[0]: it holds half a character"),
    (Union[list[int], list[str]], [1, "a"], "expected list[int] | list[str], got [1, \"a\"]"),
])
def test_what_is_no_such_token_is_refused_and_says_where(kind, given, why):
    net = shelf(kind)
    with pytest.raises(TypeMismatchError) as refused:
        net.import_marking({"Shelf": [given]})
    assert str(refused.value).endswith(why) or f"{why};" in str(refused.value)
    assert list(net.place("Shelf").tokens) == []


# --- on the wire ---


def test_the_wire_calls_such_a_place_serializable_and_takes_and_gives_its_tokens():
    def mixed() -> Net:
        return NetOperations.build([
            Place("Maybe", Optional[int]), Place("Lists", list[int]), Place("Numbers", Union[int, float]),
            Place("Either", Union[float, str], [math.nan]),
        ], exposed=True)

    async def go() -> None:
        wire = Wire(petri_net(name="mixed")(mixed))
        await wire.send("load", {"net": "mixed"})
        told = (await wire.answer("get_state", {}))["result"]["topology"]["places"]
        assert [(place["name"], place["type_name"], place["serializable"]) for place in told] == [
            ("Maybe", "int | None", True), ("Lists", "list[int]", True), ("Numbers", "int | float", False),
            ("Either", "float | str", True),
        ]
        for place, token in (("Maybe", None), ("Lists", [1, 2])):
            assert "result" in await wire.answer("inject", {"place": place, "token": token})
            [entry] = (await wire.answer("get_place_tokens", {"place": place}))["result"]["tokens"]
            answer = (await wire.answer("get_token", {"id": entry["id"]}))["result"]
            assert (answer["kind"], answer["value"]) == ("json", token)
            [match] = (await wire.answer("query", {"places": [place]}))["result"]["matches"]
            assert match["json"] == token
        # Its text would say a text, so the wire gives no JSON value for it.
        [entry] = (await wire.answer("get_place_tokens", {"place": "Either"}))["result"]["tokens"]
        answer = (await wire.answer("get_token", {"id": entry["id"]}))["result"]
        assert (answer["kind"], answer["text"]) == ("text", "nan") and "value" not in answer
        [match] = (await wire.answer("query", {"places": ["Either"]}))["result"]["matches"]
        assert "json" not in match
        refused = await wire.answer("inject", {"place": "Maybe", "token": "a"})
        assert refused["error"]["code"] == "invalid_token"

    asyncio.run(go())

