"""A union with two or more pydantic models among its members that stands inside a model's fields, at any
depth, is written as it is at a place of its own: a value that is one of those models under its class's
name, ``{"item": {"Refund": {"amount": 5}}}``, and read back only so. So is the value of a net parameter
whose factory declares such a type. A model with no such field is written as pydantic writes it."""

import asyncio
import dataclasses
import datetime
import json
import math
from typing import Annotated, Any, Generic, Iterator, Literal, Optional, TypedDict, TypeVar, Union

import pytest
from pydantic import (
    AfterValidator, BaseModel, Discriminator, Field, RootModel, Tag, create_model, field_serializer,
    model_serializer, model_validator,
)
from pydantic.dataclasses import dataclass as pydantic_dataclass

from petritype import (
    NestedNets, Net, NetJson, NetOperations, NotSerializableError, ParamNotSerializableError,
    ParamTypeMismatchError, Place, Templates, TypeMismatchError, petri_net,
)
from petritype.core.serialisation import JsonForm
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire


class Sale(BaseModel):
    amount: int


class Refund(BaseModel):
    amount: int


class Return(BaseModel):
    amount: int = 0
    reason: str = "none"


type Slip = Sale | Refund
type Slips = dict[str, Slips | Sale | Refund]


class Basket(BaseModel):
    item: Sale | Refund


class Baskets(BaseModel):
    items: list[Sale | Refund] = []
    by_name: dict[str, Slip] = {}
    pair: tuple[int, Slip | None] = (0, None)
    others: set[int] = set()


class Trolley(BaseModel):
    basket: Basket
    spare: Optional[Basket] = None
    more: list["Trolley"] = []
    either: Basket | int = 0


class Shelf(BaseModel):
    slot: Sale | Refund | int | list[str] | None = None


class Aliased(BaseModel):
    class_: Sale | Refund = Field(alias="class")
    when: datetime.date = datetime.date(2026, 12, 29)


class Kept(BaseModel):
    left: Sale
    right: Sale
    item: Slip


T = TypeVar("T")


class Box(BaseModel, Generic[T]):
    held: T


class Root(RootModel[list[Sale | Refund]]):
    pass


class Deep(BaseModel):
    slips: Slips = {}


class Leaf(BaseModel):
    kind: Literal["leaf"] = "leaf"


class Branch(BaseModel):
    kind: Literal["branch"] = "branch"
    under: list[Annotated[Union[Leaf, "Branch"], Field(discriminator="kind")]] = []


class ByTag(BaseModel):
    item: Annotated[
        Union[Annotated[Sale, Tag("s")], Annotated[Refund, Tag("r")]],
        Discriminator(lambda given: "s" if isinstance(given, Sale) else "r"),
    ]


class Checked(BaseModel):
    item: Annotated[Sale, AfterValidator(lambda sale: sale)] | Refund

    @model_validator(mode="after")
    def _look(self) -> "Checked":
        LOOKED.append(type(self.item).__name__)
        return self


class Before(BaseModel):
    item: Slip

    @model_validator(mode="before")
    @classmethod
    def _look(cls, given: Any) -> Any:
        return given


class Wrapped(BaseModel):
    item: Slip

    @model_validator(mode="wrap")
    @classmethod
    def _look(cls, given: Any, handler: Any) -> Any:
        return handler(given)


class Around(BaseModel):
    item: Slip

    @model_serializer(mode="wrap")
    def _more(self, handler: Any) -> dict:
        return {**handler(self), "more": 1}


class Outer(BaseModel):
    checked: Checked
    before: Before
    wrapped: Wrapped
    around: Around


class Reading(BaseModel):
    value: float


class Remark(BaseModel):
    value: str


class Probe(BaseModel):
    last: Reading | Remark


@dataclasses.dataclass
class Line:
    item: Sale | Refund


@pydantic_dataclass
class Row:
    item: Sale | Refund


class Entry(TypedDict):
    item: Sale | Refund


class Sheet(BaseModel):
    line: Line
    row: Row
    entry: Entry


class Drawer(BaseModel):
    till: Net
    last: Sale | Refund


class Plain(BaseModel):
    one: Sale
    maybe: Sale | None = None
    either: Sale | int = 3
    many: list[Sale] = []


class Itself(BaseModel):
    item: Sale | Refund
    items: list[Sale | Refund] = []

    @field_serializer("item")
    def _amount(self, item: Any) -> dict:
        return {"amount": item.amount}

    @field_serializer("items")
    def _amounts(self, items: list) -> list:
        return [{"amount": item.amount} for item in items]


class Cart(BaseModel):
    drawer: Drawer


class SaleOrNet(BaseModel):
    item: Sale | Net


OTHER_REFUND = create_model("Refund", text=(str, ...))


class TwoNamed(BaseModel):
    item: Union[Refund, OTHER_REFUND]


LOOKED: list[str] = []
ONE_KEY = 'expected an object with one key, "Sale" or "Refund"'
S, R = {"Sale": {"amount": 5}}, {"Refund": {"amount": 5}}
SALE, REFUND = Sale(amount=5), Refund(amount=5)


def shop(kind: Any, *tokens: Any) -> Net:
    return NetOperations.build([Place("Till", kind, list(tokens))], exposed=True)


@pytest.fixture(autouse=True)
def the_templates() -> Iterator[None]:
    LOOKED.clear()
    yield
    for name in {"Shop", "Deal"} & set(Templates.names()):
        Templates.forget(name)


def through_a_save(kind: Any, *tokens: Any) -> tuple[list, list]:
    """What a save writes for ``tokens`` at a place of ``kind``, and what its restore gives."""
    Templates.register("Shop", lambda: shop(kind))
    net = Templates.build("Shop")
    NestedNets.put(net, "Till", list(tokens))
    text = json.dumps(NetJson.save(net), allow_nan=False)
    return json.loads(text)["marking"]["Till"], list(NetJson.restore(json.loads(text)).place("Till").tokens)


# --- a field, at any depth ---


@pytest.mark.parametrize("token, written", [
    (Basket(item=REFUND), {"item": R}),
    (Basket(item=SALE), {"item": S}),
    (Baskets(items=[SALE, REFUND], by_name={"a": REFUND}, pair=(1, REFUND)),
     {"items": [S, R], "by_name": {"a": R}, "pair": [1, R], "others": []}),
    (Trolley(basket=Basket(item=REFUND), spare=Basket(item=SALE), either=Basket(item=REFUND),
             more=[Trolley(basket=Basket(item=REFUND))]),
     {"basket": {"item": R}, "spare": {"item": S}, "either": {"item": R},
      "more": [{"basket": {"item": R}, "spare": None, "more": [], "either": 0}]}),
    (Shelf(slot=REFUND), {"slot": R}), (Shelf(slot=3), {"slot": 3}), (Shelf(slot=["a"]), {"slot": ["a"]}), (Shelf(), {"slot": None}),
    (Aliased(**{"class": REFUND}), {"class": R, "when": "2026-12-29"}),
    (Kept(left=SALE, right=SALE, item=REFUND), {"left": {"amount": 5}, "right": {"amount": 5}, "item": R}),
    (Box[Sale | Refund](held=REFUND), {"held": R}),
    (Box[Basket](held=Basket(item=REFUND)), {"held": {"item": R}}),
    (Root([SALE, REFUND]), [S, R]),
    (Deep(slips={"a": REFUND, "b": {"c": REFUND}}), {"slips": {"a": R, "b": {"c": R}}}),
    (Branch(under=[Leaf(), Branch(under=[Leaf()])]),
     {"kind": "branch", "under": [{"Leaf": {"kind": "leaf"}}, {"Branch": {"kind": "branch", "under": [{"Leaf": {"kind": "leaf"}}]}}]}),
    (ByTag(item=REFUND), {"item": R}),
    (Sheet(line=Line(REFUND), row=Row(REFUND), entry={"item": REFUND}),
     {"line": {"item": R}, "row": {"item": R}, "entry": {"item": R}}),
], ids=lambda each: type(each).__name__)
def test_a_value_in_a_field_is_written_under_its_class_s_name_and_comes_back_as_the_class_it_was(token, written):
    [found], [back] = through_a_save(type(token), token)
    assert found == written
    assert type(back) is type(token) and back == token and repr(back) == repr(token)


def test_a_model_with_validators_and_a_serializer_of_its_own_around_its_fields_keeps_them():
    token = Outer(
        checked=Checked(item=REFUND), before=Before(item=REFUND), wrapped=Wrapped(item=REFUND), around=Around(item=REFUND),
    )
    for each, written in (
        (token, {"checked": {"item": R}, "before": {"item": R}, "wrapped": {"item": R}, "around": {"item": R, "more": 1}}),
        (token.checked, {"item": R}), (token.before, {"item": R}), (token.wrapped, {"item": R}),
        (token.around, {"item": R, "more": 1}),
    ):
        assert JsonForm.encode(each) == written
        LOOKED.clear()
        back = JsonForm.decode(type(each), written)
        assert back == each and repr(back) == repr(each)
        assert LOOKED == ["Refund"] * (each in (token, token.checked))  # checked once, of the class it is


def test_a_place_of_several_such_models_writes_the_name_at_both_depths():
    token = Basket(item=REFUND)
    assert through_a_save(Union[Basket, Shelf], token, Shelf(slot=SALE)) == (
        [{"Basket": {"item": R}}, {"Shelf": {"slot": S}}], [token, Shelf(slot=SALE)],
    )


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf])
def test_a_real_that_is_not_a_number_is_written_as_its_text_under_the_name(number):
    [found], [back] = through_a_save(Probe, Probe(last=Reading(value=number)))
    assert found == {"last": {"Reading": {"value": {"nan": "NaN", "inf": "Infinity", "-inf": "-Infinity"}[str(number)]}}}
    assert type(back.last) is Reading and repr(back.last.value) == repr(number)


def test_a_token_that_carries_a_net_writes_the_names_in_the_net_and_beside_it():
    Templates.register("Shop", lambda: shop(Basket))
    inner = Templates.build("Shop")
    NestedNets.put(inner, "Till", [Basket(item=REFUND)])
    token = Drawer(till=inner, last=REFUND)
    written = JsonForm.encode(token, saving=True)
    assert written["till"]["marking"] == {"Till": [{"item": R}]} and written["last"] == R
    back = JsonForm.decode(Drawer, written)
    assert type(back.last) is Refund and type(back.till.place("Till").tokens[0].item) is Refund
    assert json.loads(inner.model_dump_json())["marking"] == {"Till": [{"item": R}]}


@pytest.mark.parametrize("kind", [Drawer, Cart])
def test_a_net_no_template_built_is_still_refused_beside_such_a_field(kind):
    Templates.register("Shop", lambda: shop(kind))
    net = Templates.build("Shop")
    token = Drawer(till=shop(int), last=REFUND)
    NestedNets.put(net, "Till", [token if kind is Drawer else Cart(drawer=token)])
    with pytest.raises(ValueError, match="the net was not built from a template"):
        NetJson.save(net)


# --- what stays as it is ---


def test_a_model_with_no_such_field_is_written_as_pydantic_writes_it():
    token = Plain(one=SALE, maybe=SALE, either=SALE, many=[SALE])
    assert JsonForm.encode(token) == token.model_dump(mode="json", by_alias=True)
    assert JsonForm.encode(Trolley(basket=Basket(item=SALE)).model_copy(update={"basket": SALE}).basket) == {"amount": 5}


def test_a_net_is_not_one_of_the_classes_a_name_tells_apart():
    assert JsonForm.encode(SaleOrNet(item=SALE)) == {"item": {"amount": 5}}


def test_the_class_s_own_json_is_as_it_was():
    token = Trolley(basket=Basket(item=REFUND))
    through_a_save(Trolley, token)
    assert json.loads(token.model_dump_json())["basket"] == {"item": {"amount": 5}}
    assert Basket.model_validate_json('{"item": {"amount": 5}}') == Basket(item=SALE)


def test_a_field_the_program_writes_itself_is_left_to_it():
    token, written = Itself(item=SALE, items=[SALE]), {"item": {"amount": 5}, "items": [{"amount": 5}]}
    assert JsonForm.encode(token) == written
    assert JsonForm.decode(Itself, written) == token


# --- what is refused ---


@pytest.mark.parametrize("kind, given, why", [
    (Basket, {"item": {"amount": 5}}, f'{ONE_KEY}, got {{"amount": 5}}'),
    (Basket, {"item": {"Gift": {"amount": 5}}}, f'{ONE_KEY}, got {{"Gift": {{"amount": 5}}}}'),
    (Basket, {"item": {**S, **R}}, f"{ONE_KEY}, got {json.dumps({**S, **R})}"),
    (Basket, {"item": 5}, f"{ONE_KEY}, got 5"), (Basket, {"item": None}, f"{ONE_KEY}, got null"),
    (Baskets, {"items": [S, {"amount": 5}]}, f'{ONE_KEY}, got {{"amount": 5}}'),
    (Baskets, {"pair": [1, {"amount": 5}]}, f'{ONE_KEY}, or null, got {{"amount": 5}}'),
    (Shelf, {"slot": {"amount": 5}}, f'{ONE_KEY}, or int, or list[str], or null, got {{"amount": 5}}'),
    (Trolley, {"basket": {"item": {"amount": 5}}}, f'{ONE_KEY}, got {{"amount": 5}}'),
    (Basket, {"item": {"Sale": {"amount": "x"}}}, "Input should be a valid integer"),
    (Basket, {"item": {"Sale": {}}}, "Field required"),
    (Aliased, {"class": S, "when": 3}, "Input should be a valid date"),
])
def test_a_load_takes_the_named_form_alone_and_says_what_it_takes(kind, given, why):
    net = shop(kind)
    with pytest.raises(TypeMismatchError) as refused:
        net.import_marking({"Till": [given]})
    assert str(refused.value) == f"a load is refused: a token of 'Till' does not decode as {kind}: {why}"
    assert list(net.place("Till").tokens) == []


def test_a_class_with_two_classes_of_one_name_in_a_field_has_no_form():
    why = "since two classes of a union in it are named Refund, the name by which JSON tells them apart"
    assert not JsonForm.place_type(TwoNamed)
    with pytest.raises(NotSerializableError) as refused:
        shop(TwoNamed).export_marking()
    assert str(refused.value) == f"place 'Till' ({TwoNamed}) has no JSON form, {why}, so the marking cannot be saved"


# --- a net parameter ---


def deal_net(deal: Any) -> Net:
    return NetOperations.build([Place("Till", int)], params={"deal": deal})


def the_template_of(annotation: Any, default: Any) -> None:
    def build(deal: Any = default) -> Net:
        return deal_net(deal)

    build.__annotations__["deal"] = annotation
    Templates.register("Deal", build)


@pytest.mark.parametrize("annotation, default, value, written", [
    (Sale | Refund, REFUND, Sale(amount=7), {"Sale": {"amount": 7}}),
    (Slip, REFUND, Sale(amount=7), {"Sale": {"amount": 7}}),
    (Sale | Refund | None, None, Sale(amount=7), {"Sale": {"amount": 7}}),
    (Sale | Refund | None, REFUND, None, None),
    (Sale | Refund | int, REFUND, 7, 7),
    # ``Return`` has a default for every field, and would read the other's object as an empty one.
    (Sale | Return, Return(), Sale(amount=7), {"Sale": {"amount": 7}}),
    (Basket, Basket(item=SALE), Basket(item=REFUND), {"item": R}),
])
def test_a_parameter_of_such_a_type_is_restored_as_the_class_it_was(annotation, default, value, written):
    the_template_of(annotation, default)
    net = Templates.get("Deal")(value)
    text = json.dumps(NetJson.save(net))
    assert json.loads(text)["params"] == {"deal": written}
    back = NetJson.restore(json.loads(text))
    assert type(back.params["deal"]) is type(value) and back.params["deal"] == value
    assert NetJson.save(back) == json.loads(text)


def test_a_parameter_set_since_keeps_what_the_net_was_built_with_under_its_name_too():
    the_template_of(Sale | Refund, REFUND)
    net = Templates.get("Deal")(Sale(amount=7))
    NestedNets.set_param(net, "deal", Sale(amount=8))
    saved = NetJson.save(net)
    assert (saved["params"], saved["built_with"]) == ({"deal": {"Sale": {"amount": 8}}}, {"deal": {"Sale": {"amount": 7}}})
    back = NetJson.restore(saved)
    assert back.params["deal"] == Sale(amount=8) and back.built_with["deal"] == Sale(amount=7)
    assert NetJson.save(NetJson.load_into(Templates.get("Deal")(Sale(amount=7)), saved)) == saved


def test_a_parameter_that_was_none_can_be_set_to_one_of_the_classes():
    the_template_of(Sale | Refund | None, None)
    net = Templates.build("Deal")
    NestedNets.set_param(net, "deal", REFUND)
    back = NetJson.restore(NetJson.save(net))
    assert type(back.params["deal"]) is Refund


@pytest.mark.parametrize("given, got", [({"amount": 5}, '{"amount": 5}'), ({"Gift": {}}, '{"Gift": {}}')])
def test_a_parameter_without_its_name_is_refused_and_the_names_are_told(given, got):
    the_template_of(Sale | Refund, REFUND)
    saved = NetJson.save(Templates.build("Deal"))
    saved["params"]["deal"] = given
    with pytest.raises(ParamTypeMismatchError) as refused:
        NetJson.restore(saved)
    assert str(refused.value) == f"a load is refused: parameter 'deal' is a Sale | Refund: {ONE_KEY}, got {got}"


def test_a_parameter_declared_as_two_classes_of_one_name_is_refused_as_it_is_declared():
    the_template_of(Union[Refund, OTHER_REFUND], REFUND)
    with pytest.raises(ParamNotSerializableError, match="two of its classes are named Refund, the name by which JSON tells them apart"):
        Templates.build("Deal")


# --- on the wire ---


def test_the_wire_takes_and_gives_such_a_token_and_such_a_parameter_under_its_name():
    @petri_net(name="shop")
    def build(deal: Sale | Refund = REFUND) -> Net:
        return NetOperations.build([Place("Till", Basket)], params={"deal": deal}, exposed=True)

    async def go() -> None:
        wire = Wire(build)
        answer = await wire.answer("load", {"net": "shop", "params": {"deal": {"amount": 5}}})
        assert answer["error"]["code"] == "invalid_params"
        assert answer["error"]["message"] == f"parameter 'deal' (Sale | Refund): {ONE_KEY}, got {json.dumps({'amount': 5})}"
        assert "result" in await wire.answer("load", {"net": "shop", "params": {"deal": S}})
        assert type(wire.owner._loaded.outer.net.params["deal"]) is Sale
        assert "result" in await wire.answer("set_param", {"param": "deal", "value": {"Sale": {"amount": 9}}})
        assert wire.owner._loaded.outer.net.params["deal"] == Sale(amount=9)
        for given in ({"item": R}, {"item": S}):
            token = (await wire.answer("inject", {"place": "Till", "token": given}))["result"]["id"]
            assert (await wire.answer("get_token", {"id": token}))["result"]["value"] == given
        matches = (await wire.answer("query", {"places": ["Till"]}))["result"]["matches"]
        assert [match["json"] for match in matches] == [{"item": R}, {"item": S}]
        error = (await wire.answer("inject", {"place": "Till", "token": {"item": {"amount": 5}}}))["error"]
        assert error["code"] == "invalid_token" and f'{ONE_KEY}, got {{"amount": 5}}' in error["message"]

    asyncio.run(go())
