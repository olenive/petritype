"""Every contradiction of a level made by hand is told, and no other, against a plain
reckoning that knows nothing of words: which figures are refused for themselves, and which
of the checks of the rest fail (``Level``)."""

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from petritype import Level

pytestmark = pytest.mark.property

FIGURES = ("amount", "out", "coming", "minimum", "capacity", "available", "room", "reading")
WORDS = {
    "amount": "what is present", "out": "what is out", "coming": "what is coming", "minimum": "the minimum",
    "capacity": "the capacity", "available": "what is available", "room": "the room", "reading": "what is being read",
}


def reckoned(stated: dict[str, int]) -> list[str]:
    """What is wrong with ``stated``, each told by the figures it is about."""
    refused = [
        name for name in FIGURES if name in stated and (
            abs(stated[name]) > 2**63 - 1 or (stated[name] < 0 and name not in ("amount", "minimum", "capacity"))
        )
    ]
    given_ = {"out": 0, "coming": 0, "minimum": 0, "capacity": None, "reading": None, **stated}
    amount, out, coming, minimum, capacity, available, room, reading = (
        "refused" if name in refused else given_.get(name, "left out") for name in FIGURES
    )
    numbers = {name for name in FIGURES if isinstance(given_.get(name), int) and name not in refused}
    wrong = [f"refused {name}" for name in refused]
    if {"capacity", "minimum"} <= numbers and minimum > capacity:
        wrong.append("minimum")
    if {"capacity", "amount"} <= numbers:
        if amount > capacity:
            wrong.append("present")
        elif "out" in numbers and amount + out > capacity:
            wrong.append("present and out")
    if capacity is None and "coming" in numbers and coming > 0:
        wrong.append("coming")
    if {"available", "amount", "minimum"} <= numbers and reading != "refused":
        if available != max(amount - max([minimum, *([] if reading is None else [reading])]), 0):
            wrong.append("available")
    if capacity is None and "room" in numbers:
        wrong.append("room under none")
    if {"room", "capacity", "amount", "out", "coming"} <= numbers:
        if room != max(capacity - amount - out - coming, 0):
            wrong.append("room")
    return wrong


def told(stated: dict[str, int]) -> list[str]:
    """What ``Level`` says is wrong, in the words of ``reckoned``."""
    try:
        level = Level(**stated)
    except ValidationError as refused:
        [error] = refused.errors()
        return [about(words) for words in error["msg"].removeprefix("Value error, ").split("; also, ")]
    assert stated.items() <= level.model_dump().items()
    return []


def about(words: str) -> str:
    for name, called in WORDS.items():
        if words.startswith(f"a level says that {called} is "):
            return f"refused {name}"
    starts = {
        "no minimum is above": "minimum", "present is over its": "present", "out is over its": "present and out",
        "room is reserved under": "coming", " available, what is present": "available",
        "room is under a capacity": "room under none", "a level has a room of": "room",
    }
    [found] = [what for part, what in starts.items() if part in words]
    return found


def some(number: st.SearchStrategy[int]) -> Any:
    return st.fixed_dictionaries({"amount": number}, optional={name: number for name in FIGURES[1:]})


@given(some(st.integers(-2, 7)) | some(st.integers(0, 4) | st.sampled_from([-1, 9, 2**63, -(2**63) - 1])))
def test_every_contradiction_is_told_in_order_and_no_other(stated: dict[str, int]):
    assert told(stated) == reckoned(stated)
