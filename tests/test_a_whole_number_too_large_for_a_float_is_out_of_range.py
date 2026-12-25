"""A whole number too large for a float, 1 and 400 zeros say, is JSON, and a number out of range
wherever a number with a fraction belongs: refused with the code of any bad value there
(PROTOCOL.md §6.3, §6.4), never ``internal``, and nothing changes. Where a whole number
belongs it is one."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import Clock, Key, Net, NetOperations, Place, TypeMismatchError, petri_net
from petritype.core.net_components import NetParams, ParamNotSerializableError, ParamTypeMismatchError
from petritype.core.serialisation import NetJson
from petritype.runner.process import Reading
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

HUGE = 10**400
HUGES = pytest.mark.parametrize("huge", [HUGE, -HUGE], ids=["huge", "huge below 0"])
START = {"kind": "simulated", "start": "2026-01-01T00:00:00Z"}


class Celsius(float):
    pass


class Crate(BaseModel):
    kilograms: int


def oven(
    heat: float = 1.0, most: Optional[float] = None, rest: timedelta = timedelta(seconds=1), many: int = 1,
) -> Net:
    return NetOperations.build([
        Place("Readings", float), Place("Degrees", Celsius), Place("Counts", int),
        Place("Crates", Crate, keys={"kilograms": Key(lambda crate: crate.kilograms, float)}),
    ], params={"heat": heat, "most": most, "rest": rest, "many": many}, exposed=True)


def answers(*requests: tuple[str, dict[str, Any]], clock: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """The answers to ``requests``, each read from its line, once an oven is loaded with ``clock``."""
    async def go() -> list[dict[str, Any]]:
        wire = Wire(petri_net(name="oven")(oven))
        await wire.answer("load", {"net": "oven", "clock": clock or START})
        return [await wire.answer(method, params) for method, params in requests]

    return asyncio.run(go())


def test_its_line_is_read():
    line = '{"id": "a", "method": "inject", "params": {"place": "Readings", "token": 1%s}}' % ("0" * 400)
    assert Reading.parse(line.encode()).params["token"] == HUGE


@HUGES
@pytest.mark.parametrize("place", ["Readings", "Degrees"])
def test_an_inject_at_a_place_of_floats_is_an_invalid_token(place, huge):
    refused, tokens = answers(("inject", {"place": place, "token": huge}), ("get_place_tokens", {"place": place}))
    assert refused["error"]["code"] == "invalid_token"
    assert "expected a finite number" in refused["error"]["message"]
    assert tokens["result"]["tokens"] == []


@HUGES
def test_an_inject_whose_key_would_be_one_is_refused_as_for_a_key_not_finite(huge):
    refused, tokens = answers(
        ("inject", {"place": "Crates", "token": {"kilograms": huge}}), ("get_place_tokens", {"place": "Crates"}),
    )
    assert refused["error"]["code"] == "invalid_token"
    assert "a key with a fraction is a finite number" in refused["error"]["message"]
    assert tokens["result"]["tokens"] == []


@HUGES
@pytest.mark.parametrize("method, params", [
    ("advance", lambda huge: {"by": huge}),
    ("set_clock_rate", lambda huge: {"rate": huge}),
    ("load", lambda huge: {"net": "oven", "clock": {**START, "rate": huge}}),
    *[
        (method, lambda huge, method=method, name=name: (
            {"param": name, "value": huge} if method == "set_param" else {"net": "oven", "params": {name: huge}}
        ))
        for method in ("load", "set_param") for name in ("heat", "most", "rest")
    ],
], ids=["advance", "set_clock_rate", "load's rate", *[
    f"{method} {name}" for method in ("load", "set_param") for name in ("heat", "most", "rest")
]])
def test_every_other_number_with_a_fraction_is_an_invalid_param(method, params, huge):
    before, refused, after = answers(("get_state", {}), (method, params(huge)), ("get_state", {}))
    assert refused["error"]["code"] == "invalid_params", refused
    assert "result" in before and before["result"] == after["result"]


@HUGES
def test_a_whole_number_may_be_as_large(huge):
    for answer in answers(
        ("inject", {"place": "Counts", "token": huge}), ("set_param", {"param": "many", "value": huge}),
        ("load", {"net": "oven", "params": {"many": huge}}),
    ):
        assert "result" in answer


@HUGES
def test_a_saved_form_that_gives_one_is_refused(huge):
    net = oven()
    saved = NetJson.save(net)
    with pytest.raises(TypeMismatchError, match="expected a finite number"):
        NetJson.import_marking(net, {"Readings": [20.5, huge]})
    for name in ("heat", "rest"):
        with pytest.raises(ParamTypeMismatchError):
            NetJson.load_into(net, {**saved, "params": {**saved["params"], name: huge}})
    assert NetJson.save(net) == saved


@HUGES
def test_a_program_is_refused_one_as_a_parameter_and_as_a_clock_s_rate(huge):
    net = oven()
    with pytest.raises(ParamTypeMismatchError, match="parameter 'heat' is a number with a fraction, .* too large"):
        NetParams.set(net, "heat", huge)
    assert net.params["heat"] == 1.0
    with pytest.raises(ParamNotSerializableError, match="too large"):
        petri_net(name="oven")(oven)(heat=huge)
    with pytest.raises(ValueError, match="a clock's rate is a finite number"):
        Clock.simulated(datetime(2026, 1, 1, tzinfo=timezone.utc), rate=huge)
