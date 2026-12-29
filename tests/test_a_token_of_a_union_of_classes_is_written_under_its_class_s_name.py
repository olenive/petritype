"""At a place whose type is a union with two or more pydantic models among its members, a token that
is one of those is written under its class's name, ``{"Refund": {"amount": 5}}``, in a save and on the
wire, and is read back only so: whatever the fields of the two, and wherever the union stands in
the place's type. The other members of the union are written as a place of their own type writes them."""

import asyncio
import json
import math
from typing import Any, Iterator, Literal, Optional, Union

import pytest
from pydantic import BaseModel, RootModel, create_model

from petritype import NestedNets, Net, NetJson, NetOperations, NotSerializableError, Place, Templates, TypeMismatchError, petri_net
from petritype.core.serialisation import JsonForm
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire


class Sale(BaseModel):
    amount: int


class Refund(BaseModel):
    amount: int


class Return(BaseModel):
    amount: int
    reason: str


class SpecialRefund(Refund):
    pass


class Tip(RootModel[int]):
    pass


class Reading(BaseModel):
    value: float


class Remark(BaseModel):
    value: str


class Drawer(BaseModel):
    till: Net


OTHER_REFUND = create_model("Refund", text=(str, ...))

type Slip = Sale | Refund
type Slips = list[Slip]

ONE_KEY = 'expected an object with one key, "Sale" or "Refund"'


def shop(kind: Any, *tokens: Any) -> Net:
    return NetOperations.build([Place("Till", kind, list(tokens))], exposed=True)


@pytest.fixture(autouse=True)
def the_template() -> Iterator[None]:
    yield
    if "Shop" in Templates.names():
        Templates.forget("Shop")


def through_a_save(kind: Any, *tokens: Any) -> tuple[list, list]:
    """What a save writes for ``tokens`` at a place of ``kind``, and what its restore gives."""
    Templates.register("Shop", lambda: shop(kind))
    net = Templates.build("Shop")
    NestedNets.put(net, "Till", list(tokens))
    text = json.dumps(NetJson.save(net), allow_nan=False)
    return json.loads(text)["marking"]["Till"], list(NetJson.restore(json.loads(text)).place("Till").tokens)


# --- written, and read back as it was ---


@pytest.mark.parametrize("kind, tokens, written", [
    (Union[Sale, Refund], [Sale(amount=5), Refund(amount=5), Sale(amount=1)],
     [{"Sale": {"amount": 5}}, {"Refund": {"amount": 5}}, {"Sale": {"amount": 1}}]),
    (Union[Sale, Return], [Sale(amount=5), Return(amount=5, reason="late")],
     [{"Sale": {"amount": 5}}, {"Return": {"amount": 5, "reason": "late"}}]),
    (Union[Sale, Refund, None], [None, Refund(amount=5)], [None, {"Refund": {"amount": 5}}]),
    (Union[Sale, Refund, int, Literal["void"]], [3, "void", Sale(amount=5)], [3, "void", {"Sale": {"amount": 5}}]),
    (list[Union[Sale, Refund]], [[Sale(amount=1), Refund(amount=1)], []], [[{"Sale": {"amount": 1}}, {"Refund": {"amount": 1}}], []]),
    (dict[str, Union[Sale, Refund]], [{"a": Refund(amount=1)}], [{"a": {"Refund": {"amount": 1}}}]),
    (dict[str, list[Optional[Slip]]], [{"a": [None, Refund(amount=1)]}], [{"a": [None, {"Refund": {"amount": 1}}]}]),
    (Slip, [Refund(amount=1)], [{"Refund": {"amount": 1}}]), (Slips, [[Refund(amount=1)]], [[{"Refund": {"amount": 1}}]]),
    (Union[Slip, None], [Refund(amount=1), None], [{"Refund": {"amount": 1}}, None]),
    (Union[Sale, Refund, list[Slip]], [Refund(amount=1), [Refund(amount=2)]], [{"Refund": {"amount": 1}}, [{"Refund": {"amount": 2}}]]),
    (Union[list[int], list[Slip]], [[1], [Refund(amount=2)]], [[1], [{"Refund": {"amount": 2}}]]),
    (Union[dict[str, Slip], None], [{"a": Refund(amount=2)}, None], [{"a": {"Refund": {"amount": 2}}}, None]),
    (Union[Sale, Tip, int], [Tip(5), 5], [{"Tip": 5}, 5]),
])
def test_each_token_is_written_under_its_class_s_name_and_comes_back_as_the_class_it_was(kind, tokens, written):
    found, back = through_a_save(kind, *tokens)
    assert found == written
    assert back == tokens and list(map(repr, back)) == list(map(repr, tokens))


@pytest.mark.parametrize("kind, tokens, written", [
    (Sale, [Sale(amount=5)], [{"amount": 5}]), (Optional[Sale], [Sale(amount=5), None], [{"amount": 5}, None]),
    (Union[Sale, int], [Sale(amount=5), 5], [{"amount": 5}, 5]), (list[Sale], [[Sale(amount=5)]], [[{"amount": 5}]]),
])
def test_where_one_class_is_among_the_types_no_name_is_written(kind, tokens, written):
    assert through_a_save(kind, *tokens) == (written, tokens)


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf])
def test_a_real_that_is_not_a_number_is_written_as_its_text_under_the_name(number):
    [found], [back] = through_a_save(Union[Reading, Remark], Reading(value=number))
    assert found == {"Reading": {"value": {"nan": "NaN", "inf": "Infinity", "-inf": "-Infinity"}[str(number)]}}
    assert type(back) is Reading and repr(back.value) == repr(number)


def test_a_net_a_token_carries_writes_its_own_tokens_so():
    Templates.register("Shop", lambda: shop(Slip))
    inner = Templates.build("Shop")
    NestedNets.put(inner, "Till", [Refund(amount=5)])
    written = JsonForm.encode(Drawer(till=inner))
    assert written["till"]["marking"] == {"Till": [{"Refund": {"amount": 5}}]}
    [back] = JsonForm.decode(Drawer, written).till.place("Till").tokens
    assert type(back) is Refund


# --- a subclass of a member ---


def test_an_instance_of_a_subclass_of_a_member_is_written_under_the_member_s_name():
    """As ``get_token`` gives it; a save refuses it, since it would come back as the member."""
    assert JsonForm.encode(SpecialRefund(amount=5), Union[Sale, Refund]) == {"Refund": {"amount": 5}}
    with pytest.raises(ValueError, match="of type Refund and not SpecialRefund. Declare the place as one of both classes, for example Sale | Refund | SpecialRefund"):
        through_a_save(Union[Sale, Refund], SpecialRefund(amount=5))


@pytest.mark.parametrize("kind", [Union[Refund, SpecialRefund], Union[SpecialRefund, Refund]])
def test_where_a_class_and_its_subclass_are_both_members_each_token_has_its_own_name(kind):
    found, back = through_a_save(kind, Refund(amount=1), SpecialRefund(amount=2))
    assert found == [{"Refund": {"amount": 1}}, {"SpecialRefund": {"amount": 2}}]
    assert [type(each) for each in back] == [Refund, SpecialRefund]


# --- what is no longer refused, and what is ---


@pytest.mark.parametrize("kind, why", [
    (Union[Refund, Sale, OTHER_REFUND], "since two of its classes are named Refund, the name by which JSON tells them apart"),
    (list[Union[Refund, OTHER_REFUND]], "since two of its classes are named Refund, the name by which JSON tells them apart"),
    (Union[Sale, Refund, dict[str, int]], "since JSON cannot tell a value of Sale from one of dict[str, int]"),
    (Union[Sale, Refund, Net], "since JSON cannot tell a value of Sale from one of Net"),
    (Union[Net, Sale, Refund], "since JSON cannot tell a value of Net from one of Sale"),
    (Union[Sale, Refund, int, float], "since JSON cannot tell a value of int from one of float"),
    (Union[list[Sale], list[Refund]], "since JSON cannot tell a value of list[Sale] from one of list[Refund]"),
])
def test_a_union_whose_tokens_a_name_would_not_tell_apart_has_no_form(kind, why):
    assert not JsonForm.place_type(kind)
    with pytest.raises(NotSerializableError) as refused:
        shop(kind).export_marking()
    assert str(refused.value) == f"place 'Till' ({kind}) has no JSON form, {why}, so the marking cannot be saved"


@pytest.mark.parametrize("kind, given, why", [
    (Slip, {"amount": 5}, f'{ONE_KEY}, got {{"amount": 5}}'),
    (Union[Sale, Return], {"amount": 5, "reason": "late"}, 'expected an object with one key, "Sale" or "Return", got {"amount": 5, "reason": "late"}'),
    (Slip, {"Gift": {"amount": 5}}, f'{ONE_KEY}, got {{"Gift": {{"amount": 5}}}}'),
    (Slip, {"Sale": {"amount": 5}, "Refund": {"amount": 5}}, f'{ONE_KEY}, got {{"Sale": {{"amount": 5}}, "Refund": {{"amount": 5}}}}'),
    (Slip, {}, f"{ONE_KEY}, got {{}}"), (Slip, 5, f"{ONE_KEY}, got 5"), (Slip, None, f"{ONE_KEY}, got null"),
    (Slip, "Sale", f'{ONE_KEY}, got "Sale"'), (Optional[Slip], {"amount": 5}, f'{ONE_KEY}, or null, got {{"amount": 5}}'),
    (Union[None, Sale, int, Refund, str], [5], f"{ONE_KEY}, or int, or str, or null, got [5]"),
    (Union[Sale, Refund, int], "a", f'{ONE_KEY}, or int, got "a"'),
    (Union[Sale, Refund, Return], {}, 'expected an object with one key, "Sale", "Refund" or "Return", got {}'),
    (list[Slip], [{"Sale": {"amount": 1}}, {"amount": 5}], f'[1]: {ONE_KEY}, got {{"amount": 5}}'),
    (dict[str, Slip], {"a": {"amount": 5}}, f'["a"]: {ONE_KEY}, got {{"amount": 5}}'),
    (Slip, {"Sale": {"amount": "x"}}, "Input should be a valid integer"), (Slip, {"Sale": {}}, "Field required"),
    (Sale, {"Sale": {"amount": 5}}, "Field required"),
])
def test_a_load_takes_the_named_form_alone_and_says_what_it_takes(kind, given, why):
    net = shop(kind)
    with pytest.raises(TypeMismatchError) as refused:
        net.import_marking({"Till": [given]})
    assert str(refused.value) == f"a load is refused: a token of 'Till' does not decode as {kind}: {why}"
    assert list(net.place("Till").tokens) == []


def test_a_restore_refuses_a_bare_object_too():
    Templates.register("Shop", lambda: shop(Slip))
    saved = NetJson.save(Templates.build("Shop"))
    saved["marking"]["Till"] = [{"amount": 5}]
    with pytest.raises(TypeMismatchError, match=ONE_KEY):
        NetJson.restore(saved)


# --- on the wire ---


def test_the_wire_takes_and_gives_such_a_token_under_its_name():
    async def go() -> None:
        wire = Wire(petri_net(name="shop")(lambda: shop(Union[Sale, Refund])))
        await wire.send("load", {"net": "shop"})
        [place] = (await wire.answer("get_state", {}))["result"]["topology"]["places"]
        assert (place["type_name"], place["serializable"]) == ("Sale | Refund", True)
        for given in ({"Refund": {"amount": 5}}, {"Sale": {"amount": 5}}):
            *told, answer = (await wire.send("inject", {"place": "Till", "token": given})).lines
            [added] = [line["params"] for line in told if line["method"] == "added"]
            assert added["id"] == answer["result"]["id"] and added["label"] == '{"amount":5}'
            read = (await wire.answer("get_token", {"id": added["id"]}))["result"]
            assert (read["kind"], read["value"], read["type_name"]) == ("json", given, *given)
        matches = (await wire.answer("query", {"places": ["Till"]}))["result"]["matches"]
        assert [match["json"] for match in matches] == [{"Refund": {"amount": 5}}, {"Sale": {"amount": 5}}]
        assert [match["token"]["type_name"] for match in matches] == ["Refund", "Sale"]
        for given in ({"amount": 5}, {"Gift": {"amount": 5}}):
            error = (await wire.answer("inject", {"place": "Till", "token": given}))["error"]
            assert error["code"] == "invalid_token"
            assert error["message"].endswith(f"not a Sale | Refund: {ONE_KEY}, got {json.dumps(given)}")

    asyncio.run(go())
