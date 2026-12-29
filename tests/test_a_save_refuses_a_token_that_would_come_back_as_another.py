"""A save reads back each token it writes, and refuses one that would come back as another
(``rules/from-outside.md`` 10): one of another class, at any depth, or one written again as other JSON. So
does an export of the marking, and a net's own JSON, and so is each parameter's value read back. The
refusal names the token and, where its class is a subclass of the one read back, says the way out."""

import collections
import dataclasses
import datetime
import json
import math
from decimal import Decimal
from functools import cached_property
from typing import Any, Iterator, Literal, Optional, Sequence, Union

import pytest
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass
from pydantic_core import PydanticSerializationError

from petritype import NestedNets, Net, NetJson, NetOperations, ParamNotSerializableError, Place, Templates
from petritype.core.serialisation import JsonForm

ANOTHER = "it is written as JSON and reads back as another value"


class Refund(BaseModel):
    amount: int


class SpecialRefund(Refund):
    why: str


class VerySpecialRefund(SpecialRefund):
    pass


class LateRefund(Refund):
    """A subclass with no field of its own, so its JSON says nothing of it."""


class Sale(BaseModel):
    amount: int


class Colour(str):
    pass


class Basket(BaseModel):
    item: Refund
    more: list[Refund] = []
    by_name: dict[str, Refund] = {}


class Parcel(BaseModel):
    what: Any = None


class Listed(BaseModel):
    items: Sequence[int] = ()


class Doubled(BaseModel):
    amount: int

    @field_validator("amount")
    @classmethod
    def _double(cls, amount: int) -> int:
        return amount * 2


class Renamed(BaseModel):
    count: int = Field(validation_alias="is", serialization_alias="was")


class Fussy(BaseModel):
    amount: int

    @model_validator(mode="after")
    def _small(self) -> "Fussy":
        if self.amount > 3:
            raise RuntimeError("no more than three")
        return self


@dataclasses.dataclass
class Line:
    item: Refund


class Bill(BaseModel):
    line: Line


@pydantic_dataclass
class Row:
    at: datetime.datetime


class Whole(BaseModel):
    """Everything that comes back as it was, though its JSON does not say all of it."""

    model_config = ConfigDict(extra="allow")
    names: set[str]
    speed: float
    reading: float
    price: Decimal
    row: Row
    pair: tuple[int, Optional[str]]
    recent: collections.deque[int]
    by_number: dict[int, str]
    kind: Literal["a", "b"]
    secret: Optional[str] = Field(default=None, exclude=True)
    _seen: int = PrivateAttr(default=0)

    @cached_property
    def total(self) -> int:
        return len(self.names)


class Van(BaseModel):
    cabin: Net
    item: Refund


class Strict(BaseModel):
    """Read only with a place in its net."""

    cabin: Net

    @model_validator(mode="after")
    def _look(self) -> "Strict":
        self.cabin.place("Till")
        return self


def shop(kind: Any, *tokens: Any) -> Net:
    return NetOperations.build([Place("Till", kind, list(tokens))], exposed=True)


@pytest.fixture(autouse=True)
def the_templates() -> Iterator[None]:
    yield
    for name in {"Shop", "Garage"} & set(Templates.names()):
        Templates.forget(name)


def refused(kind: Any, *tokens: Any) -> str:
    """Why a net with ``tokens`` at a place of ``kind`` is not saved, the same of each way to save it."""
    net = shop(kind, *tokens)
    said = []
    for save in (NetJson.save, NetJson.export_marking, Net.export_marking):
        with pytest.raises(ValueError) as error:
            save(net)
        said.append(str(error.value))
    with pytest.raises(PydanticSerializationError) as error:
        net.model_dump_json()
    assert said[0] in str(error.value) and len(set(said)) == 1
    return said[0]


# --- a subclass ---


@pytest.mark.parametrize("kind, token, why", [
    (Refund, SpecialRefund(amount=5, why="late"),
     f"{ANOTHER}, of type Refund and not SpecialRefund. Declare the place as one of both classes, for example Refund | SpecialRefund"),
    (Refund, LateRefund(amount=5),
     f"{ANOTHER}, of type Refund and not LateRefund. Declare the place as one of both classes, for example Refund | LateRefund"),
    (Optional[Refund], LateRefund(amount=5),
     f"{ANOTHER}, of type Refund and not LateRefund. Declare the place as one of both classes, for example Refund | None | LateRefund"),
    (Union[Sale, Refund], LateRefund(amount=5),
     f"{ANOTHER}, of type Refund and not LateRefund. Declare the place as one of both classes, for example Sale | Refund | LateRefund"),
    (list[Refund], [Refund(amount=1), LateRefund(amount=5)],
     f"{ANOTHER} at [1], of type Refund and not LateRefund. Declare the type there as one of both classes, for example Refund | LateRefund"),
    (Basket, Basket(item=SpecialRefund(amount=5, why="late")),
     f"{ANOTHER} at item, of type Refund and not SpecialRefund. Declare the type there as one of both classes, for example Refund | SpecialRefund"),
    (Basket, Basket(item=Refund(amount=5), more=[Refund(amount=5), LateRefund(amount=5)]),
     f"{ANOTHER} at more[1], of type Refund and not LateRefund. Declare the type there as one of both classes, for example Refund | LateRefund"),
    (Basket, Basket(item=Refund(amount=5), by_name={"a": LateRefund(amount=5)}),
     f"{ANOTHER} at by_name.a, of type Refund and not LateRefund. Declare the type there as one of both classes, for example Refund | LateRefund"),
    (Bill, Bill.model_construct(line=Line(LateRefund(amount=5))),
     f"{ANOTHER} at line.item, of type Refund and not LateRefund. Declare the type there as one of both classes, for example Refund | LateRefund"),
], ids=lambda each: getattr(each, "__name__", None) or type(each).__name__)
def test_a_token_of_a_subclass_is_refused_with_the_way_out(kind, token, why):
    assert refused(kind, token) == f"token 1 of 'Till' cannot be saved: {why}"


@pytest.mark.parametrize("kind", [Union[Refund, SpecialRefund, LateRefund], Union[LateRefund, SpecialRefund, Refund]])
def test_the_way_out_is_one(kind):
    tokens = [Refund(amount=1), SpecialRefund(amount=2, why="late"), LateRefund(amount=3)]
    Templates.register("Shop", lambda: shop(kind, *tokens))
    back = NetJson.restore(json.loads(json.dumps(NetJson.save(Templates.build("Shop"))))).place("Till").tokens
    assert list(back) == tokens and list(map(type, back)) == list(map(type, tokens))


# --- another value ---


@pytest.mark.parametrize("kind, token, why", [
    (str, Colour("red"), f"{ANOTHER}, of type str and not Colour"),
    (Parcel, Parcel(what=Refund(amount=5)), f"{ANOTHER} at what, of type dict and not Refund"),
    (Parcel, Parcel(what=(1, 2)), f"{ANOTHER} at what, of type list and not tuple"),
    (Listed, Listed(items=(1, 2)), f"{ANOTHER} at items, of type list and not tuple"),
    (Doubled, Doubled(amount=5), f"{ANOTHER} at amount"),
    (list[Doubled], [Doubled(amount=0), Doubled(amount=5)], f"{ANOTHER} at [1].amount"),
    (Renamed, Renamed(**{"is": 5}), "it is written as JSON, an object, which does not read back as its type: Field required"),
    (Fussy, Fussy.model_construct(amount=4), "it is written as JSON, an object, which does not read back as its type: no more than three"),
], ids=lambda each: getattr(each, "__name__", None) or type(each).__name__)
def test_a_token_whose_json_is_read_otherwise_is_refused(kind, token, why):
    assert refused(kind, token) == f"token 1 of 'Till' cannot be saved: {why}"


def test_the_error_of_a_token_that_does_not_read_back_is_the_cause():
    with pytest.raises(ValueError) as error:
        NetJson.save(shop(Fussy, Fussy.model_construct(amount=4)))
    assert isinstance(error.value.__cause__, RuntimeError)


def test_the_refusal_names_each_token_and_a_token_a_firing_took_too():
    tokens = [Refund(amount=1), *(LateRefund(amount=each) for each in range(4))]
    said = refused(Refund, *tokens)
    assert [f"token {each} of 'Till' cannot be saved" in said for each in range(1, 6)] == [False, True, True, True, False]
    assert said.endswith(", and 1 more")


# --- what is kept ---


def test_what_comes_back_as_it_was_is_saved():
    token = Whole(
        names={f"name {each}" for each in range(64)}, speed=1.5, reading=math.nan, price=Decimal("1.50"),
        row=Row(datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)), pair=(1, None), recent=collections.deque([1, 2]),
        by_number={1: "a"}, kind="a", secret="x", more={"a": [1, None, 1.5]},
    )
    assert token.total == 64
    token._seen = 3
    token.speed = 2  # a whole number serves for a real
    [written] = NetJson.save(shop(Whole, token))["marking"]["Till"]
    back = JsonForm.decode(Whole, written)
    assert back.names == token.names and back.recent == token.recent and math.isnan(back.reading)


@pytest.mark.parametrize("kind, tokens", [
    (int, [1, -5]), (float, [1.5, math.nan, math.inf, -0.0]), (bool, [True]), (str, ["a"]), (Colour, [Colour("red")]),
    (Optional[int], [None, 3]), (dict[str, list[float]], [{"a": [math.nan, 1.0]}]), (Literal["a", "b"], ["b"]),
])
def test_a_token_of_a_plain_type_is_saved(kind, tokens):
    marking = NetJson.save(shop(kind, *tokens))["marking"]["Till"]
    assert list(map(repr, (JsonForm.decode(kind, each) for each in marking))) == list(map(repr, tokens))


# --- a token that carries a net ---


def test_a_token_that_carries_a_net_is_read_back_beside_it_and_no_template_is_called():
    built = []

    def build() -> Net:
        built.append(1)
        return shop(Refund)

    Templates.register("Shop", build)
    inner = Templates.build("Shop")
    NestedNets.put(inner, "Till", [Refund(amount=1)])
    net = shop(Van, Van(cabin=inner, item=Refund(amount=5)))
    assert NetJson.save(net)["marking"]["Till"][0]["cabin"]["marking"] == {"Till": [{"amount": 1}]}
    assert built == [1]
    NestedNets.put(net, "Till", [Van(cabin=Templates.build("Shop"), item=LateRefund(amount=5))])
    with pytest.raises(ValueError, match="token 2 of 'Till' cannot be saved: .* at item, of type Refund and not LateRefund"):
        NetJson.save(net)


def test_a_token_in_a_net_that_a_token_carries_is_read_back_by_that_net():
    Templates.register("Shop", lambda: shop(Refund))
    inner = Templates.build("Shop")
    NestedNets.put(inner, "Till", [LateRefund(amount=1)])
    with pytest.raises(ValueError, match="token 1 of 'Till' cannot be saved: .*, of type Refund and not LateRefund"):
        NetJson.save(NetOperations.build([Place("Garage", Van, [Van(cabin=inner, item=Refund(amount=5))])]))


def test_a_token_that_looks_into_its_net_as_it_is_read_is_saved():
    Templates.register("Shop", lambda: shop(int, 1))
    token = Strict(cabin=Templates.build("Shop"))
    [written] = NetJson.save(shop(Strict, token))["marking"]["Till"]
    assert written["cabin"]["marking"] == {"Till": [1]}


# --- a parameter ---


def test_a_parameter_s_value_is_read_back_as_it_is_declared_and_set_and_is_the_net_s_own():
    """So every value a save writes has been read back."""
    with pytest.raises(ParamNotSerializableError, match="parameter 'deal' cannot be saved"):
        NetOperations.build([], params={"deal": Basket(item=LateRefund(amount=5))})
    net = NetOperations.build([], params={"deal": Basket(item=Refund(amount=5))})
    with pytest.raises(ParamNotSerializableError, match="parameter 'deal' cannot be saved"):
        NestedNets.set_param(net, "deal", Basket(item=LateRefund(amount=5)))
    net.params["deal"].item = LateRefund(amount=5)
    assert type(net.params["deal"].item) is Refund
    assert NetJson.save(net)["params"]["deal"]["item"] == {"amount": 5}
