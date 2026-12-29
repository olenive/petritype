"""``NaN``, ``Infinity`` and ``-Infinity`` are no JSON, though Python's ``json`` reads them: a request
line that holds one is refused as any line that is not JSON (PROTOCOL.md §3), and a token given as
JSON is one of them by its text alone, ``"NaN"`` (§2), never by such a number. The net is as it was."""

import asyncio
import json
import math
from typing import Iterator

import pytest

from petritype import Net, NetOperations, Place, TypeMismatchError, petri_net
from petritype.core.serialisation import JsonForm, NetJson, Templates
from petritype.runner.owner import Owner
from petritype.runner.process import Malformed, Reading
from petritype.runner.registry import Registry
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

WORDS = ["NaN", "Infinity", "-Infinity"]
NOT_FINITE = [math.nan, math.inf, -math.inf]


class Celsius(float):
    pass


def oven() -> Net:
    return NetOperations.build([Place("Readings", float), Place("Degrees", Celsius)], exposed=True)


@pytest.fixture(autouse=True)
def the_template() -> Iterator[None]:
    Templates.register("Oven", oven)
    yield
    Templates.forget("Oven")


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("line", [
    '{"id": "a", "method": "inject", "params": {"place": "Readings", "token": %s}}',
    '{"id": "a", "method": "inject", "params": {"place": "Readings", "token": [1, {"at": %s}]}}',
    '{"id": "a", "method": "describe", "nothing": %s}',
    '{"id": %s, "method": "describe"}',
    "%s",
], ids=["a token", "within a token", "a field no request has", "the id", "the line"])
def test_a_line_that_holds_one_is_not_json(line, word):
    refused = Reading.parse((line % word).encode())
    assert refused == Malformed("", f"a request line must be JSON: {word} is not JSON")
    [answer] = asyncio.run(Owner(Registry()).handle(refused)).lines
    assert answer["id"] == "" and answer["error"]["code"] == "invalid_params"


@pytest.mark.parametrize("word", WORDS)
def test_a_text_that_spells_one_is_read(word):
    line = json.dumps({"id": word, "method": "inject", "params": {"place": "Notes", "token": word}})
    request = Reading.parse(line.encode())
    assert (request.id, request.params["token"]) == (word, word)


@pytest.mark.parametrize("place", ["Readings", "Degrees"])
@pytest.mark.parametrize("number", ["1e999", "-1e999"])
def test_an_inject_of_a_number_beyond_a_float_is_an_invalid_token(place, number):
    """It is JSON, so its line is read and its ``id`` answered; Python reads the number as an infinity."""
    async def go() -> None:
        wire = Wire(petri_net(name="oven")(oven))
        await wire.send("load", {"net": "oven"})
        line = '{"id": "a", "method": "inject", "params": {"place": "%s", "token": %s}}' % (place, number)
        error = (await wire.answer("inject", Reading.parse(line.encode()).params))["error"]
        assert error["code"] == "invalid_token" and "expected a finite number" in error["message"]
        assert (await wire.answer("get_place_tokens", {"place": place}))["result"]["tokens"] == []
        assert "result" in await wire.answer("inject", {"place": place, "token": 1e300})

    asyncio.run(go())


@pytest.mark.parametrize("place", ["Readings", "Degrees"])
@pytest.mark.parametrize("number", NOT_FINITE, ids=WORDS)
def test_a_saved_net_and_a_marking_that_give_one_as_a_token_are_refused(place, number):
    net = oven()
    with pytest.raises(TypeMismatchError, match="expected a finite number"):
        NetJson.import_marking(net, {place: [20.5, number]})
    assert net.place_named(place).tokens == []

    saved = NetJson.save(Templates.build("Oven"))
    form = {**saved, "marking": {**saved["marking"], place: [number]}}
    with pytest.raises(TypeMismatchError, match="expected a finite number"):
        NetJson.restore(form)
    with pytest.raises(ValueError, match="expected a finite number"):
        Net.model_validate_json(json.dumps(form))


@pytest.mark.parametrize("number", NOT_FINITE, ids=WORDS)
def test_a_float_does_not_decode_from_one(number):
    with pytest.raises(ValueError, match="expected a finite number"):
        JsonForm.decode(float, number)
    assert JsonForm.decode(float, 2) == 2.0
