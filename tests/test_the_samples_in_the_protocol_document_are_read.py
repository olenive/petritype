"""Each JSON sample in ``PROTOCOL.md`` that is a whole object or a whole line is read by
the library's own reader for it, and what is read is written back the same, so that no
sample lacks a field the protocol always sends or shows one that is gone.

A sample's fence says after ``json`` what the sample is a whole of: a wire model of
``petritype.runner.protocol`` by its name, or one of ``READERS``. One that is part of a
whole says ``partial`` and is not read. A sample of several objects, one after another or
in a list, is read object by object. What is not checked: that the values of a sample
agree with each other, and the shorter JSON in the text's backticks."""

import json
import re
from pathlib import Path
from typing import Any, Iterator

import pytest

from examples.tokens_as_nets.transit import Vehicle
from petritype.core.filters import FilterJson, GuardJson
from petritype.core.serialisation import JsonForm
from petritype.runner import protocol as wire

DOCUMENT = Path(__file__).resolve().parent.parent / "PROTOCOL.md"
FENCE = re.compile(r"^ *```json *([^\n]*)\n(.*?)^ *```$", flags=re.M | re.S)
PARTIAL = "partial"
NOTIFICATIONS = {
    kind.method: kind for kind in vars(wire).values()
    if isinstance(kind, type) and issubclass(kind, wire.Notification) and hasattr(kind, "method")
}


def not_declared(value: Any) -> list[str]:
    """The fields kept in ``value``, a model that keeps those it does not know, or in a
    model within it, that the wire models do not declare."""
    if isinstance(value, dict):
        return [name for each in value.values() for name in not_declared(each)]
    if isinstance(value, (list, tuple)):
        return [name for each in value for name in not_declared(each)]
    if isinstance(value, wire.Wire):
        return [*(value.model_extra or {}), *not_declared(dict(value.__dict__))]
    return []


def read_as(model: type[wire.Wire], sample: Any) -> None:
    read = model.model_validate(sample)
    assert read.wire() == sample
    assert not not_declared(read)


def read_notification(sample: Any) -> None:
    assert set(sample) == {"method", "params"}
    read_as(NOTIFICATIONS[sample["method"]], sample["params"])
    if sample["method"] == "nested":
        read_notification(sample["params"]["event"])


def read_error(sample: Any) -> None:
    error = sample["error"]
    assert wire.Lines.error(sample["id"], wire.ErrorCode(error["code"]), error["message"], error.get("data")) == sample
    if "also" in error.get("data", {}):
        read_as(wire.RefusedWrite, error["data"])


def read_filter(sample: Any) -> None:
    assert FilterJson.write(FilterJson.read(sample, by_name=True)) == sample


def read_guard(sample: Any) -> None:
    assert GuardJson.write(GuardJson.read(sample, by_name=True)) == sample


def read_token(sample: Any) -> None:
    """A token that carries a net, in the JSON form of the example ``transit``."""
    assert JsonForm.encode(JsonForm.decode(Vehicle, sample)) == sample


READERS = {
    "notification": read_notification,
    "error": read_error,
    "filter": read_filter,
    "guard": read_guard,
    "binding function": wire._BindingFunctionJson.read,
    "token": read_token,
}


def values(text: str) -> Iterator[Any]:
    """The JSON values of ``text``, one after another, a list's one by one."""
    decoder, at = json.JSONDecoder(), 0
    while text[at:].strip():
        at += len(text[at:]) - len(text[at:].lstrip())
        value, at = decoder.raw_decode(text, at)
        yield from value if isinstance(value, list) else [value]


SAMPLES = [
    pytest.param(kind, text, id=f"line {DOCUMENT.read_text()[:start].count(chr(10)) + 1}, {kind or 'unmarked'}")
    for kind, text, start in (
        (found[1], found[2], found.start()) for found in FENCE.finditer(DOCUMENT.read_text())
    )
]


def test_every_json_sample_is_found():
    assert len(SAMPLES) == len(re.findall(r"^ *```json", DOCUMENT.read_text(), flags=re.M)) > 10


@pytest.mark.parametrize(("kind", "text"), SAMPLES)
def test_a_sample_is_read_by_the_librarys_reader_and_written_back_the_same(kind, text):
    if kind == PARTIAL:
        pytest.skip("part of a whole")
    samples = list(values(text))
    assert samples
    for sample in samples:
        if kind in READERS:
            READERS[kind](sample)
        else:
            assert kind, "say after ```json what the sample is a whole of, or that it is partial"
            read_as(getattr(wire, kind), sample)
