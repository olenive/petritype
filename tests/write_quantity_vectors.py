"""Writes ``tests/quantity_vectors.json``: questions of the arithmetic of a quantitative
place, with their inputs and this library's answers, for a second library to replay and
agree with to the bit.

Usage, from the repository root::

    uv run python tests/write_quantity_vectors.py

The file is the same at every run: the cases are the figures of worked examples, then random
ones from a fixed seed. ``tests/test_the_quantity_vectors_are_current.py`` holds it to that.

``{"seed", "cases": [{"name"?, "question", "kind", ..., "answer"}]}``. A number of a whole
place is a JSON integer; a real is ``{"bits", "repr"}``, the 16 hexadecimal digits of its 64
bits, the sign first, and its text, so that no reader needs an exact parser of floats. An
absent amount, capacity or figure is ``null``.

A *place* is ``{"minimum", "capacity", "number", "holds"}``, each hold ``{"take", "coming",
"read", "before_set"}``, in the order they are added in. The questions:

- ``number``: is ``offered`` a number of the kind? ``null``, or the number as it is kept.
  ``offered`` is ``{"int": digits}``, ``{"float": real}`` or ``{"bool": true}``.
- ``declaration``: may a place have this ``minimum``, ``capacity`` and initial ``amount``?
- ``text``: ``number`` in writing.
- ``total``: ``amounts`` added up.
- ``hold``: what a firing with this ``take``, ``put`` and ``read`` holds.
- ``level``: the level of ``place``, as the fixed arcs ``own`` (``take``, ``put``,
  ``read``) of the transition that asks leave it, all ``null`` for a reading from outside.
- ``take`` (with ``own_read``), ``put`` (with the fixed ``own_take`` and the ``named_take``
  beside it), ``read``, ``survey`` (with its ``at_least`` and its firing's ``take`` and
  ``read``) and ``inhibitor``: every reason ``asked`` does not fit at ``place``,
  ``{"by", "asked", "had"}``, none where it fits. A survey also answers what it ``hands``.
- ``as_much_as_fits``: the largest amount that fits, ``least`` and ``most`` given, ``null``
  where nothing can move, at ``places``, each ``{"place", "takes", "puts"}``.
- ``land`` (with ``put``) and ``fail``: the number once the firing of ``hold`` ends, at a
  place of ``minimum`` and ``capacity`` that keeps ``number``.
- ``save``: the number a save of ``place`` writes.
- ``add``, ``remove`` and ``set``, of ``asked`` at ``place``: ``{"number", "refused"}``, the
  number after it, or ``null`` and every reason, ``{"reason", "asked", "had"}``.
"""

import json
import math
import random
import struct
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

from petritype.core.quantities import (
    NamedAmountAt, NamedAmounts, QuantityHold, QuantityHolds, QuantityJudging, QuantityKinds, QuantityLevels,
    QuantityLimits, QuantityNumbers, QuantityPlaces, QuantityWrites,
)

SEED = 20261224
VECTORS = Path(__file__).parent / "quantity_vectors.json"

Case = dict[str, Any]
Place = tuple[QuantityLimits, Any, tuple[QuantityHold, ...]]


class Written:
    """Functions that write a value as the file holds it."""

    @staticmethod
    def number(value: Any) -> Any:
        """A whole number as it is, a real as its bits and its text, ``None`` as it is."""
        if isinstance(value, float):
            return {"bits": struct.pack(">d", value).hex(), "repr": repr(value)}
        return value

    @staticmethod
    def fields(value: Any) -> dict[str, Any]:
        """A frozen value of the arithmetic, field by field."""
        return {name: Written.number(field) for name, field in value}

    @staticmethod
    def limits(limits: QuantityLimits) -> dict[str, Any]:
        """A place's limits, with its tolerance only where it declares one."""
        written = {"minimum": Written.number(limits.minimum), "capacity": Written.number(limits.capacity)}
        return written if limits.tolerance is None else {**written, "tolerance": Written.number(limits.tolerance)}

    @staticmethod
    def place(place: Place) -> dict[str, Any]:
        limits, number, holds = place
        return {
            **Written.limits(limits), "number": Written.number(number), "holds": [Written.fields(hold) for hold in holds],
        }

    @staticmethod
    def without_rounding(case: Case) -> Case:
        """``case`` as it was written before a reason told of rounding."""
        answer = case["answer"]
        reasons = answer if isinstance(answer, list) else []
        if isinstance(answer, dict):
            reasons = answer.get("held_back") or answer.get("refused") or []
        for reason in reasons:
            del reason["rounding"]
        return case

    @staticmethod
    def offered(value: Any) -> dict[str, Any]:
        if isinstance(value, bool):
            return {"bool": value}
        return {"float": Written.number(value)} if isinstance(value, float) else {"int": str(value)}


class Asked:
    """Functions that each make one case: a question, its inputs and the answer."""

    @staticmethod
    def number(kind: Any, offered: Any) -> Case:
        fits = QuantityKinds.contradiction(kind, offered) is None
        answer = Written.number(QuantityKinds.settled(kind, offered)) if fits else None
        return {"question": "number", "kind": kind, "offered": Written.offered(offered), "answer": answer}

    @staticmethod
    def declaration(kind: Any, minimum: Any, capacity: Any, amount: Any) -> Case:
        fits = QuantityPlaces.limits_contradiction(kind, minimum, capacity) is None and (
            QuantityPlaces.amount_contradiction(QuantityLimits(kind=kind, minimum=minimum, capacity=capacity), amount)
            is None
        )
        return {
            "question": "declaration", "kind": kind, "minimum": Written.number(minimum),
            "capacity": Written.number(capacity), "amount": Written.number(amount), "answer": fits,
        }

    @staticmethod
    def text(kind: Any, number: Any) -> Case:
        return {
            "question": "text", "kind": kind, "number": Written.number(number),
            "answer": QuantityKinds.text(kind, number),
        }

    @staticmethod
    def total(kind: Any, amounts: list[Any]) -> Case:
        return {
            "question": "total", "kind": kind, "amounts": [Written.number(amount) for amount in amounts],
            "answer": Written.number(QuantityHolds.total(kind, amounts)),
        }

    @staticmethod
    def hold(kind: Any, take: Any, put: Any, read: Any) -> Case:
        return {
            "question": "hold", "kind": kind, "take": Written.number(take), "put": Written.number(put),
            "read": Written.number(read), "answer": Written.fields(QuantityHolds.of_firing(kind, take, put, read)),
        }

    @staticmethod
    def level(place: Place, take: Any = None, put: Any = None, read: Any = None) -> Case:
        left = QuantityLevels.as_own_arcs_leave(QuantityLevels.standing(*place), take, put, read)
        figures = Written.fields(QuantityLevels.level(left))
        if figures["tolerance"] is None:
            del figures["tolerance"]
        return Asked._at(
            "level", place, figures,
            own={"take": Written.number(take), "put": Written.number(put), "read": Written.number(read)},
        )

    @staticmethod
    def take(place: Place, asked: Any, own_read: Any = None) -> Case:
        answer = QuantityJudging.take(QuantityLevels.standing(*place), asked, own_read)
        return Asked._at("take", place, Asked._reasons(answer), asked=asked, own_read=own_read)

    @staticmethod
    def put(place: Place, asked: Any, own_take: Any = None, named_take: Any = None) -> Case:
        left = QuantityLevels.as_own_arcs_leave(QuantityLevels.standing(*place), take=own_take)
        answer = QuantityJudging.put(left, asked, named_take)
        return Asked._at("put", place, Asked._reasons(answer), asked=asked, own_take=own_take, named_take=named_take)

    @staticmethod
    def read(place: Place, asked: Any) -> Case:
        answer = QuantityJudging.read(QuantityLevels.standing(*place), asked)
        return Asked._at("read", place, Asked._reasons(answer), asked=asked)

    @staticmethod
    def survey(place: Place, at_least: Any, take: Any = None, read: Any = None) -> Case:
        standing = QuantityLevels.standing(*place)
        answer = {
            "hands": Written.number(QuantityJudging.surveyed(standing, take, read)),
            "held_back": Asked._reasons(QuantityJudging.survey(standing, at_least, take, read)),
        }
        return Asked._at("survey", place, answer, at_least=at_least, take=take, read=read)

    @staticmethod
    def inhibitor(place: Place, asked: Any) -> Case:
        answer = QuantityJudging.inhibitor(QuantityLevels.standing(*place), asked)
        return Asked._at("inhibitor", place, Asked._reasons(answer), asked=asked)

    @staticmethod
    def as_much_as_fits(places: list[tuple[Place, bool, bool]], least: Any, most: Any) -> Case:
        at = tuple(
            NamedAmountAt(standing=QuantityLevels.standing(*place), takes=takes, puts=puts)
            for place, takes, puts in places
        )
        return {
            "question": "as_much_as_fits", "kind": places[0][0][0].kind,
            "places": [{"place": Written.place(place), "takes": takes, "puts": puts} for place, takes, puts in places],
            "least": Written.number(least), "most": Written.number(most),
            "answer": Written.number(NamedAmounts.as_much_as_fits(at, least, most)),
        }

    @staticmethod
    def land(limits: QuantityLimits, number: Any, hold: QuantityHold, put: Any = None) -> Case:
        return {
            **Asked._ending("land", limits, number, hold), "put": Written.number(put),
            "answer": Written.number(QuantityNumbers.landed(limits, number, hold, put)),
        }

    @staticmethod
    def fail(limits: QuantityLimits, number: Any, hold: QuantityHold) -> Case:
        return {
            **Asked._ending("fail", limits, number, hold),
            "answer": Written.number(QuantityNumbers.failed(limits, number, hold)),
        }

    @staticmethod
    def save(place: Place) -> Case:
        return Asked._at("save", place, Written.number(QuantityNumbers.saved(*place)))

    @staticmethod
    def write(question: str, place: Place, asked: Any) -> Case:
        """``question`` is ``add``, ``remove`` or ``set``."""
        does = {"add": QuantityWrites.added, "remove": QuantityWrites.removed, "set": QuantityWrites.set_to}[question]
        outcome = does(*place, asked)
        answer = {"number": Written.number(outcome.number), "refused": Asked._reasons(outcome.refused)}
        return Asked._at(question, place, answer, asked=asked)

    @staticmethod
    def _reasons(reasons: Any) -> list[dict[str, Any]]:
        return [Written.fields(reason) for reason in reasons]

    @staticmethod
    def _at(question: str, place: Place, answer: Any, own: Optional[dict[str, Any]] = None, **inputs: Any) -> Case:
        return {
            "question": question, "kind": place[0].kind, "place": Written.place(place),
            **({} if own is None else {"own": own}),
            **{name: Written.number(value) for name, value in inputs.items()}, "answer": answer,
        }

    @staticmethod
    def _ending(question: str, limits: QuantityLimits, number: Any, hold: QuantityHold) -> Case:
        return {
            "question": question, "kind": limits.kind, **Written.limits(limits), "number": Written.number(number),
            "hold": Written.fields(hold),
        }


class Examples:
    """Functions that give the cases worked by hand, each with a name."""

    @staticmethod
    def named(name: str, *cases: Case) -> list[Case]:
        return [{"name": name, **case} for case in cases]

    @staticmethod
    def place(kind: Any, number: Any, *holds: QuantityHold, minimum: Any = 0, capacity: Any = None) -> Place:
        return QuantityLimits(kind=kind, minimum=minimum, capacity=capacity), number, holds

    @staticmethod
    def every() -> list[Case]:
        """The figures of the worked examples, and those at the ends of the range."""
        named, at, of = Examples.named, Examples.place, QuantityHolds.of_firing
        taste = of("whole", 2, None, 5)
        one, two = at("whole", 10, taste, minimum=1), at("whole", 10, taste, taste, minimum=1)
        drain, fill, gauge = of("real", 2.5), of("real", None, 3.0), of("real", None, None, 1.0)
        since = QuantityHolds.as_a_set_leaves((drain, fill))
        tank = at("real", 6.0, drain, fill, minimum=1.0, capacity=10.0)
        tank_set = at("real", 4.0, *since, minimum=1.0, capacity=10.0)
        dissolved, vat = at("real", 0.3, capacity=0.9), at("real", 0.7, minimum=0.1)
        tenth, mix = of("real", 0.1), at("real", 0.3, capacity=0.5)
        three = [of("real", None, put) for put in (0.3, 0.2, 0.1)]
        vessel = QuantityLimits(kind="real", capacity=1.0)
        balance = at("whole", 100, minimum=-500)
        top, low, largest = 2**63 - 1, -(2**63), sys.float_info.max
        whole_range = QuantityLimits(kind="whole", minimum=low)
        real_range = QuantityLimits(kind="real", minimum=-largest)
        return [
            *named("wine", *(Asked.level(place) for place in (one, two)), Asked.take(one, 3), Asked.take(two, 3),
                   Asked.take(two, 2, 5), Asked.survey(at("whole", 10, minimum=1), 1, 2, 5), Asked.survey(one, 1, 2, 5),
                   Asked.write("remove", one, 3), Asked.write("remove", one, 4), Asked.write("set", one, 9),
                   Asked.inhibitor(at("whole", 6, minimum=1), 4), Asked.inhibitor(at("whole", 3, minimum=1), 4)),
            *named("a set while a firing is out", Asked.level(tank), Asked.write("set", tank, 4.0),
                   Asked.write("set", tank, 5.0), Asked.write("set", tank, 0.5),
                   Asked.write("set", (tank[0], 6.0, (drain, fill, gauge)), 4.0), Asked.level(tank_set),
                   Asked.save(tank_set), Asked.fail(tank[0], 4.0, since[0]), Asked.land(tank[0], 4.0, since[0]),
                   Asked.land(tank[0], 6.5, since[1], 3.0), Asked.land(tank[0], 4.0, since[1], 3.0)),
            *named("rounding at a limit", Asked.as_much_as_fits([(dissolved, False, True)], 0.0, None),
                   Asked.land(dissolved[0], 0.3, of("real", None, 0.6000000000000001), 0.6000000000000001),
                   Asked.write("add", dissolved, 0.6000000000000001),
                   Asked.as_much_as_fits([(vat, True, False)], 0.0, None),
                   Asked.level((vat[0], 0.7, (of("real", 0.6),))), Asked.land(vat[0], 0.7, of("real", 0.6)),
                   Asked.write("remove", vat, 0.6), Asked.level(at("real", 1.0, *[tenth] * 10)),
                   Asked.land(QuantityLimits(kind="real"), 0.1000000000000002, tenth)),
            *named("a put beside a take", Asked.level(mix, take=0.1), Asked.put(mix, 0.30000000000000004, 0.1),
                   Asked.land(mix[0], 0.3, of("real", 0.1, 0.30000000000000004), 0.30000000000000004),
                   Asked.level(mix), Asked.put(mix, 0.30000000000000004, None, 0.1)),
            *named("the order firings land in", Asked.level((vessel, 0.0, tuple(three))),
                   Asked.level((vessel, 0.0, tuple(three[::-1]))), Asked.put(at("real", 0.6, capacity=1.0), 0.4),
                   Asked.put(at("real", 0.6000000000000001, capacity=1.0), 0.4)),
            *named("a balance below 0", Asked.take(balance, 600), Asked.take(balance, 601),
                   Asked.survey(balance, None, 600)),
            *named("an inhibitor", Asked.inhibitor(at("real", 2.4, of("real", 1.0)), 1.5)),
            *named("a set to what is present, a step below the minimum", Asked.write(
                "set", at("real", 0.2, of("real", 0.30000000000000004), minimum=-0.1, capacity=1.0),
                -0.10000000000000003)),
            *named("a landing short of its limit", Asked.land(dissolved[0], 0.2, of("real", None, 0.7), 0.7)),
            *named("numbers", *(Asked.number("whole", value) for value in (0, top, low, top + 1, low - 1, True, 2.0)),
                   *(Asked.number("real", value) for value in (
                       0.1, -0.0, 3, 2**53, 2**53 + 1, True, math.inf, -math.inf, math.nan, largest, 5e-324)),
                   *(Asked.text("real", value) for value in (
                       0.1 + 0.2, 0.0, 1.0, 1e15, 1e16, 123456789012345680.0, 0.0001, 1e-05, 1.5e-07, 1e22, 1e100,
                       -2.5, largest, 5e-324)),
                   Asked.text("whole", low)),
            *named("declarations", Asked.declaration("whole", 0, 0, 0), Asked.declaration("whole", -30, -18, -20),
                   Asked.declaration("whole", 5, None, 3), Asked.declaration("whole", 0, -18, -18),
                   Asked.declaration("whole", 0, 10, 11), Asked.declaration("real", 0.30000000000000004, 0.3, 0.0)),
            *named("the range", Asked.put(at("whole", 9_223_372_036_854_775_000, of("whole", None, 500)), 500),
                   Asked.level((whole_range, top, (of("whole", top), of("whole", top)))),
                   Asked.level((QuantityLimits(kind="whole", minimum=low, capacity=top), low,
                                (of("whole", None, top), of("whole", None, top)))),
                   Asked.level((real_range, largest, (of("real", largest), of("real", largest)))),
                   Asked.level((QuantityLimits(kind="real", minimum=-largest, capacity=largest), -largest, ())),
                   Asked.write("set", at("whole", 10, of("whole", 10)), top - 9),
                   Asked.write("set", at("real", largest, of("real", largest)), largest)),
        ]


class Drawn:
    """Functions that draw random cases by ``chooser``."""

    @staticmethod
    def number(chooser: random.Random, kind: str, lowest: int = -9) -> Any:
        """A small number, for a real as often in tenths, where rounding shows most, as any."""
        if kind == "whole":
            return chooser.randint(lowest, 9)
        if chooser.random() < 0.6:
            return chooser.randint(10 * lowest, 90) / 10 + 0.0
        return lowest + (9 - lowest) * chooser.random()

    @staticmethod
    def some(chooser: random.Random, kind: str) -> Any:
        """An amount, or ``None`` half the time."""
        return Drawn.number(chooser, kind, 0) if chooser.random() < 0.5 else None

    @staticmethod
    def hold(chooser: random.Random, kind: Any) -> QuantityHold:
        take, put, read = (Drawn.some(chooser, kind) for _ in range(3))
        hold = QuantityHolds.of_firing(kind, take, put, read)
        return QuantityHolds.as_a_set_leaves([hold])[0] if chooser.random() < 0.3 else hold

    @staticmethod
    def place(chooser: random.Random, kind: Any) -> Place:
        minimum, number, capacity = sorted(Drawn.number(chooser, kind) for _ in range(3))
        limits = QuantityLimits(kind=kind, minimum=minimum, capacity=capacity if chooser.random() < 0.7 else None)
        return limits, number, tuple(Drawn.hold(chooser, kind) for _ in range(chooser.randint(0, 3)))

    @staticmethod
    def round(chooser: random.Random, kind: Any) -> Iterator[Case]:
        """One case of each question that has more than a handful of answers."""
        def number(lowest: int = 0) -> Any:
            return Drawn.number(chooser, kind, lowest)

        def some() -> Any:
            return Drawn.some(chooser, kind)

        def place() -> Place:
            return Drawn.place(chooser, kind)

        yield Asked.total(kind, [number() for _ in range(chooser.randint(2, 7))])
        yield Asked.hold(kind, some(), some(), some())
        yield Asked.level(place())
        yield Asked.level(place(), some(), some(), some())
        yield Asked.take(place(), number(), some())
        taken = some()
        yield Asked.put(place(), number(), taken, some() if taken is None else None)
        yield Asked.read(place(), number())
        yield Asked.survey(place(), some(), some(), some())
        yield Asked.inhibitor(place(), number())
        most = chooser.choice([None, number() + 1])
        yield Asked.as_much_as_fits([(place(), True, False), (place(), False, True)], number(0) / 4 if kind == "real"
                                    else chooser.randint(0, 1), most if most is None or most >= 3 else None)
        there, hold = place(), Drawn.hold(chooser, kind)
        yield Asked.land(there[0], there[1], hold, some())
        there, hold = place(), Drawn.hold(chooser, kind)
        yield Asked.fail(there[0], there[1], hold)
        yield Asked.save(place())
        for question in ("add", "remove"):
            yield Asked.write(question, place(), number() + (1 if kind == "whole" else 0.1))
        yield Asked.write("set", place(), number(-9))


class Vectors:
    """Functions that make the file."""

    @staticmethod
    def cases() -> list[Case]:
        chooser = random.Random(SEED)
        drawn = [case for _ in range(7) for kind in ("real", "real", "whole") for case in Drawn.round(chooser, kind)]
        return [Written.without_rounding(case) for case in (*Examples.every(), *drawn)]

    @staticmethod
    def text() -> str:
        """The file: one case to a line, so that a change shows which case it changed."""
        lines = ",\n".join(json.dumps(case, allow_nan=False) for case in Vectors.cases())
        return f'{{"seed": {SEED}, "cases": [\n{lines}\n]}}\n'


if __name__ == "__main__":
    VECTORS.write_text(Vectors.text(), encoding="utf-8", newline="\n")
