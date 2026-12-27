"""The vectors a second library replays (``tests/quantity_vectors.json``) are what
``tests/write_quantity_vectors.py`` writes, byte for byte, so that they hold this library's
answers of today; and a reader can read them: every real's bits and text agree."""

import json
import struct
from collections import Counter
from fractions import Fraction
from typing import Any

import pytest
from pydantic import ValidationError

from petritype import Level
from petritype.core.quantities import QuantityHold, QuantityHolds, QuantityLevels, QuantityLimits

from write_quantity_vectors import VECTORS, Vectors


def numbers_in(value: Any) -> Any:
    """``value`` as it is read back, each real from its bits alone, held to its text."""
    if isinstance(value, dict):
        if set(value) == {"bits", "repr"}:
            (number,) = struct.unpack(">d", bytes.fromhex(value["bits"]))
            assert len(value["bits"]) == 16 and repr(number) == value["repr"]
            return number
        return {name: numbers_in(field) for name, field in value.items()}
    return [numbers_in(item) for item in value] if isinstance(value, list) else value


def test_the_script_writes_the_file_that_is_checked_in():
    assert VECTORS.read_bytes() == Vectors.text().encode("utf-8")


def test_reals_halfway_between_two_shortest_texts_end_the_file():
    """Two shortest texts are as close to each of these: the one whose last digit is even is written."""
    cases = [numbers_in(case) for case in json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]]
    halfway = {
        1010791494722.40625: "1010791494722.4062", 80268389491067.125: "80268389491067.12",
        233115890514796.125: "233115890514796.12", 1690060720831323.25: "1690060720831323.2",
    }
    assert [case for case in cases if case.get("name") == "text: a real halfway between two shortest texts"] == [
        {"name": "text: a real halfway between two shortest texts", "question": "text", "kind": "real",
         "number": number, "answer": text}
        for number, text in halfway.items()
    ]
    for number, text in halfway.items():
        # The text with its last digit one higher is exactly as far from the number.
        higher = Fraction(text) + Fraction(1, 10 ** len(text.split(".")[1]))
        assert higher - Fraction(number) == Fraction(number) - Fraction(text)


def test_every_question_is_asked_of_both_kinds_and_answered_both_ways():
    cases = [numbers_in(case) for case in json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]]
    assert 300 <= len(cases) <= 1400
    asked = Counter((case["question"], case["kind"]) for case in cases)
    questions = {
        "number", "declaration", "text", "total", "hold", "level", "take", "put", "read", "survey", "inhibitor",
        "as_much_as_fits", "land", "fail", "save", "add", "remove", "set", "compare", "arc_limits", "times",
        "fixed_amount", "moves_nothing", "level_by_hand",
    }
    assert set(asked) == {(question, kind) for question in questions for kind in ("whole", "real")}
    for question in ("take", "put", "read", "inhibitor", "fixed_amount", "moves_nothing"):
        fits = {bool(case["answer"]) for case in cases if case["question"] == question}
        assert fits == {True, False}, f"{question} only ever fits, or never does"
    for question, reasons in (
        ("take", {"minimum", "own_read", "read"}), ("add", {"within_tolerance", "place_full"}),
        ("remove", {"within_tolerance", "below_minimum", "amount_being_read"}), ("set", {"place_full", "below_minimum", "amount_being_read"}),
    ):
        told = [case["answer"] for case in cases if case["question"] == question]
        found = {
            reason.get("by") or reason.get("reason")
            for answer in told for reason in (answer if question == "take" else answer["refused"])
        }
        assert found == reasons, question
    assert None in [case["answer"] for case in cases if case["question"] == "as_much_as_fits"]
    by_hand = [case["answer"] for case in cases if case["question"] == "level_by_hand"]
    assert all((answer["level"] is None) == bool(answer["refused"]) for answer in by_hand)
    assert {0, 1, 2, 3} <= {len(answer["refused"]) for answer in by_hand}


def test_a_level_made_by_hand_is_refused_in_the_words_of_the_file():
    refused = 0
    for case in map(numbers_in, json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]):
        if case["question"] == "level_by_hand" and case["answer"]["refused"]:
            with pytest.raises(ValidationError) as told:
                (Level[float] if case["kind"] == "real" else Level)(**case["figures"])
            assert [error["msg"] for error in told.value.errors()] == [
                "Value error, " + "; also, ".join(case["answer"]["refused"]),
            ]
            refused += 1
    assert refused >= 30


def test_every_question_a_tolerance_bears_on_is_asked_with_an_absolute_one_and_answered_both_ways():
    asked: dict[str, set[bool]] = {}
    for case in map(numbers_in, json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]):
        place = case.get("place", case)
        if not place.get("absolute_tolerance"):
            continue
        answer = case["answer"]
        if case["question"] in ("add", "remove", "set", "survey"):
            answer = answer["refused" if "refused" in answer else "held_back"]
        if case["question"] == "land":
            answer = answer in (case["minimum"], case["capacity"])
        asked.setdefault(case["question"], set()).add(bool(answer))
    for question in ("take", "put", "read", "survey", "inhibitor", "land", "add", "remove", "set", "declaration"):
        assert asked[question] == {True, False}, question
    assert {"level", "fail", "save", "compare"} <= set(asked)


def test_two_numbers_are_compared_as_exact_ones_are_but_for_one_rounding():
    """As a second library may check itself, with exact fractions: what is allowed is rounded at its
    multiplication and at its addition, and the difference compared with it once."""
    compared = 0
    for case in map(numbers_in, json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]):
        if case["question"] != "compare" or max(map(abs, case["numbers"])) > 1e300:
            continue
        answer = case["answer"]
        exact = Fraction(case["absolute_tolerance"] or 0) + Fraction(case["relative_tolerance"] or 0) * max(
            abs(Fraction(number)) for number in case["numbers"]
        )
        assert abs(Fraction(answer["allowed"]) - exact) <= exact * Fraction(1, 2**52) + Fraction(5e-324)
        apart, allowed = Fraction(case["first"] - case["second"]), Fraction(answer["allowed"])
        assert answer == {
            "allowed": answer["allowed"], "no_more": apart <= allowed, "less": -apart > allowed, "same": abs(apart) <= allowed,
        }
        compared += 1
    assert compared >= 25


def test_an_amount_is_nothing_up_to_its_places_absolute_tolerance_as_exact_numbers_are_compared():
    """As a second library may check itself, with exact fractions, in every question that asks it."""
    asked = Counter()
    for case in map(numbers_in, json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]):
        question, answer = case["question"], case["answer"]
        if question in ("add", "remove"):
            tolerance, number = case["place"].get("absolute_tolerance"), case["place"]["number"]
            told = [reason["reason"] for reason in answer["refused"]]
            answer, moved = told == ["within_tolerance"], [(tolerance, case["asked"])]
            assert answer == ("within_tolerance" in told)
            if number + case["asked"] * (1 if question == "add" else -1) == number:
                assert answer, "an amount too small to change the number is nothing there too"
                asked["too small"] += 1
                continue
        elif question == "fixed_amount":
            answer, moved = not answer, [(case["absolute_tolerance"], case["asked"])]
        elif question == "moves_nothing":
            moved = [(each["absolute_tolerance"], each["amount"]) for each in case["amounts"]]
        else:
            continue
        assert answer == all(Fraction(amount) <= Fraction(tolerance or 0) for tolerance, amount in moved)
        asked[question, answer] += 1
    assert min(asked[question, answer] for question in ("add", "remove", "fixed_amount", "moves_nothing")
               for answer in (True, False)) >= 5
    assert asked["too small"] >= 5


def test_a_level_can_be_worked_out_again_from_what_the_file_says_alone():
    """As a second library does it, with nothing but the file's own numbers."""
    replayed = 0
    for case in map(numbers_in, json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]):
        if case["question"] != "level":
            continue
        place = case["place"]
        limits = QuantityLimits(
            kind=case["kind"], minimum=place["minimum"], capacity=place["capacity"],
            absolute_tolerance=place.get("absolute_tolerance"), relative_tolerance=place.get("relative_tolerance"),
        )
        standing = QuantityLevels.standing(limits, place["number"], [QuantityHold(**hold) for hold in place["holds"]])
        left = QuantityLevels.as_own_arcs_leave(standing, **case["own"])
        assert QuantityLevels.level(left).model_dump() == case["answer"]
        assert case["answer"]["out"] == min(
            QuantityHolds.total(case["kind"], [hold["take"] for hold in place["holds"]]),
            1.7976931348623157e308 if case["kind"] == "real" else 2**63 - 1,
        )
        replayed += 1
    assert replayed >= 50


def test_what_a_level_made_by_hand_leaves_out_is_what_a_plain_reckoning_gives():
    """As a second library may check itself, a whole number at a time."""
    ends, left_out = (-(2**63), 2**63 - 1), Counter()
    for case in json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]:
        if case["question"] != "level_by_hand" or case["kind"] != "whole" or case["answer"]["refused"]:
            continue
        stated, level = case["figures"], case["answer"]["level"]
        assert set(level) == {
            "amount", "out", "coming", "minimum", "capacity", "available", "room", "reading", "absolute_tolerance",
            "relative_tolerance",
        }
        assert stated.items() <= level.items()
        for name in ("out", "coming", "minimum", "capacity", "reading", "absolute_tolerance", "relative_tolerance"):
            assert level[name] == stated.get(name, 0 if name in ("out", "coming", "minimum") else None)
        floor = level["minimum"] if level["reading"] is None else max(level["minimum"], level["reading"])
        assert level["available"] == min(max(level["amount"] - floor, 0), ends[1])
        if "room" not in stated:
            capacity = level["capacity"]
            left = None if capacity is None else capacity - level["amount"] - level["out"] - level["coming"]
            assert level["room"] == (left if left is None else min(max(left, 0), ends[1]))
        left_out.update(set(level) - set(stated))
    assert min(left_out[name] for name in ("out", "coming", "minimum", "capacity", "available", "room", "reading")) >= 2
