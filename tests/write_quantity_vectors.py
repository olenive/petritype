"""Writes ``tests/quantity_vectors.json``: questions of the arithmetic of a quantitative
place, with their inputs and this library's answers, for a second library to replay and
agree with to the bit.

Usage, from the repository root::

    uv run python tests/write_quantity_vectors.py

The file is the same at every run: the cases are the figures of worked examples, then
random ones from a fixed seed, then those of a place's tolerances, made the same way
with the next seed, then those of what a tolerance may be and of an amount no more than
it, by hand, then those of a level made by hand, the last of them random ones with the
seed after, then those added since (``Later``), at the end, the last of them random ones
with the next seed, then those of an amount that the difference allowed does not help (``Larger``),
then those of a firing that takes and puts at one place, and of an amount too small to change its
number (``Beyond``), then those of a put no more than the room its firing's take leaves (``Leaves``), each with
random ones from the next seed, then those of a sliver that is left, and of a batch whose whole amounts
would pass the range, and last those where a step of a reckoning passes the range (``StepsPastTheRange``). ``tests/test_the_quantity_vectors_are_current.py`` holds it to that.

``{"seed", "cases": [{"name"?, "question", "kind", ..., "answer"}]}``. A number of a whole
place is a JSON integer; a real is ``{"bits", "repr"}``, the 16 hexadecimal digits of its 64
bits, the sign first, and its text, so that no reader needs an exact parser of floats. An
absent amount, capacity or figure is ``null``.

A *place* is ``{"minimum", "capacity", "number", "holds"}``, each hold ``{"take", "coming",
"read", "before_set"}``, in the order they are added in. A real place has its
``"absolute_tolerance"`` and its ``"relative_tolerance"`` too, always both, and so have a
landing and a failure there; a whole one has neither. The questions:

- ``number``: is ``offered`` a number of the kind? ``null``, or the number as it is kept.
  ``offered`` is ``{"int": digits}``, ``{"float": real}`` or ``{"bool": true}``.
- ``declaration``: may a place have this ``minimum``, ``capacity``, initial ``amount`` and
  tolerances, each ``null`` where it declares none?
- ``text``: ``number`` in writing.
- ``total``: ``amounts`` added up.
- ``hold``: what a firing with this ``take``, ``put`` and ``read`` holds.
- ``level``: the level of ``place``, as the fixed arcs ``own`` (``take``, ``put``,
  ``read``) of the transition that asks leave it, all ``null`` for a reading from outside.
- ``take`` (with ``own_read``), ``put`` (less the ``own_take`` of its firing there, a fixed one,
  or the ``named_take``, judged alike), ``read``, ``survey`` (with its ``at_least`` and its firing's ``take`` and
  ``read``) and ``inhibitor``: every reason ``asked`` does not fit at ``place``,
  ``{"by", "asked", "had"}``, none where it fits. A survey also answers what it ``hands``.
- ``as_much_as_fits``: the largest amount that fits, ``least`` and ``most`` given, ``null``
  where nothing can move, at ``places``, each ``{"place", "takes", "puts"}``, with a
  ``fixed_take`` where the firing takes a fixed amount there beside a put of this one.
- ``land`` (with ``put``) and ``fail``: the number once the firing of ``hold`` ends, at a
  place of ``minimum`` and ``capacity`` that keeps ``number``.
- ``save``: the number a save of ``place`` writes.
- ``add``, ``remove`` and ``set``, of ``asked`` at ``place``: ``{"number", "refused"}``, the
  number after it, or ``null`` and every reason, ``{"reason", "asked", "had"}``.
- ``compare``: of ``first`` and ``second``, in a comparison that uses ``numbers``, at a place
  of these tolerances: the difference ``allowed``, whether the first is ``no_more`` than the
  second, whether it is ``less``, and whether they are the ``same`` amount, each where that
  difference helps.
- ``arc_limits``: which limit of its arc, from ``at_least`` to ``at_most``, ``null`` for any,
  ``asked``, that a function gave, passes: ``"at_least"``, ``"at_most"`` or ``null``.
- ``times``: the most times, up to ``limit``, for which a batch firing fits at every one of
  ``places``, each ``{"place", "take", "put", "read", "at_least"}``, one time's amounts.
- ``fixed_amount``: may an arc declare the fixed amount ``asked``, above 0, at a place of
  these tolerances?
- ``moves_nothing``: does a firing that takes and puts ``amounts`` move no amount? Each has
  the ``kind`` and the tolerances of its place and its ``amount``, and ``kind`` is the first
  one's.
- ``level_by_hand``: the level made by hand with the ``figures`` stated, any of the ten but
  what is present left out: ``{"level", "refused"}``, its ten figures, each worked out
  where it was left out, and no reason; or ``null`` and every reason in words, in order.
"""

import json
import math
import random
import struct
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

from petritype import Level
from petritype.core.binding_functions import _Levels
from petritype.core.quantities import (
    ArcAmounts, BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityComparing, QuantityHold,
    QuantityHolds, QuantityJudging, QuantityKinds, QuantityLevels, QuantityLimits, QuantityNumbers, QuantityPlaces,
    QuantityWrites,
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
        """A place's limits, with its tolerances where it is a real one."""
        written = {"minimum": Written.number(limits.minimum), "capacity": Written.number(limits.capacity)}
        return {**written, **Written.tolerances(limits)} if limits.kind == "real" else written

    @staticmethod
    def tolerances(limits: QuantityLimits) -> dict[str, Any]:
        """The tolerances of a place, ``null`` both at a whole one."""
        return {
            "absolute_tolerance": Written.number(limits.absolute_tolerance),
            "relative_tolerance": Written.number(limits.relative_tolerance),
        }

    @staticmethod
    def place(place: Place) -> dict[str, Any]:
        limits, number, holds = place
        return {
            **Written.limits(limits), "number": Written.number(number), "holds": [Written.fields(hold) for hold in holds],
        }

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
    def declaration(kind: Any, minimum: Any, capacity: Any, amount: Any, absolute: Any = None, relative: Any = None) -> Case:
        fits = not QuantityPlaces.contradictions(kind, amount, minimum, capacity, absolute, relative)
        return {
            "question": "declaration", "kind": kind, "minimum": Written.number(minimum),
            "capacity": Written.number(capacity), "amount": Written.number(amount),
            "absolute_tolerance": Written.number(absolute), "relative_tolerance": Written.number(relative), "answer": fits,
        }

    @staticmethod
    def at(kind: Any, tolerances: Any) -> QuantityLimits:
        """A place of ``kind`` that declares ``tolerances``: an absolute one, both, or ``None``."""
        absolute, relative = tolerances if isinstance(tolerances, tuple) else (tolerances, None)
        return QuantityLimits(kind=kind, absolute_tolerance=absolute, relative_tolerance=relative)

    @staticmethod
    def compare(kind: Any, tolerances: Any, first: Any, second: Any, *others: Any) -> Case:
        """The numbers the comparison uses are ``others``, or, with none, the two compared."""
        limits, numbers = Asked.at(kind, tolerances), others or (first, second)
        answer = {
            "allowed": Written.number(QuantityComparing.allowed(limits, numbers)),
            "no_more": QuantityComparing.no_more(limits, first, second, numbers),
            "less": QuantityComparing.less(limits, first, second, numbers),
            "same": QuantityComparing.same(limits, first, second, numbers),
        }
        return {
            "question": "compare", "kind": kind, **Written.tolerances(limits), "first": Written.number(first),
            "second": Written.number(second), "numbers": [Written.number(number) for number in numbers], "answer": answer,
        }

    @staticmethod
    def arc_limits(kind: Any, tolerances: Any, asked: Any, at_least: Any, at_most: Any) -> Case:
        limits = Asked.at(kind, tolerances)
        return {
            "question": "arc_limits", "kind": kind, **Written.tolerances(limits), "asked": Written.number(asked),
            "at_least": Written.number(at_least), "at_most": Written.number(at_most),
            "answer": ArcAmounts.outside(limits, asked, at_least, at_most),
        }

    @staticmethod
    def times(limit: int, *places: tuple[Place, dict[str, Any]]) -> Case:
        at = tuple(BatchAmountsAt(standing=QuantityLevels.standing(*place), **arcs) for place, arcs in places)
        each = [
            {"place": Written.place(place),
             **{name: Written.number(arcs.get(name)) for name in ("take", "put", "read", "at_least")}}
            for place, arcs in places
        ]
        return {
            "question": "times", "kind": places[0][0][0].kind, "places": each, "limit": limit,
            "answer": BatchAmounts.most_times(at, limit),
        }

    @staticmethod
    def fixed_amount(kind: Any, tolerances: Any, asked: Any) -> Case:
        limits = Asked.at(kind, tolerances)
        return {
            "question": "fixed_amount", "kind": kind, **Written.tolerances(limits),
            "asked": Written.number(asked), "answer": ArcAmounts.contradiction("Syrup", limits, asked) is None,
        }

    @staticmethod
    def moves_nothing(*amounts: tuple[Any, Any, Any]) -> Case:
        moved = [(Asked.at(kind, tolerances), amount) for kind, tolerances, amount in amounts]
        each = [
            {"kind": limits.kind, **Written.tolerances(limits), "amount": Written.number(amount)} for limits, amount in moved
        ]
        return {
            "question": "moves_nothing", "kind": amounts[0][0], "amounts": each, "answer": ArcAmounts.move_nothing(moved),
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
        return Asked._at(
            "level", place, Written.fields(QuantityLevels.level(left)),
            own={"take": Written.number(take), "put": Written.number(put), "read": Written.number(read)},
        )

    @staticmethod
    def level_by_hand(kind: Any, **figures: Any) -> Case:
        found = _Levels.contradictions(kind, figures)
        level = None if found else (Level[float] if kind == "real" else Level)(**figures)
        return {
            "question": "level_by_hand", "kind": kind,
            "figures": {name: Written.number(figure) for name, figure in figures.items()},
            "answer": {"level": None if level is None else Written.fields(level), "refused": list(found)},
        }

    @staticmethod
    def take(place: Place, asked: Any, own_read: Any = None) -> Case:
        answer = QuantityJudging.take(QuantityLevels.standing(*place), asked, own_read)
        return Asked._at("take", place, Asked._reasons(answer), asked=asked, own_read=own_read)

    @staticmethod
    def put(place: Place, asked: Any, own_take: Any = None, named_take: Any = None) -> Case:
        answer = QuantityJudging.put(QuantityLevels.standing(*place), asked, named_take if own_take is None else own_take)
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
    def as_much_as_fits(places: list[tuple[Place, bool, bool]], least: Any, most: Any, *fixed_takes: Any) -> Case:
        """``fixed_takes`` are what the firing takes of a fixed amount at the first of ``places``, in order."""
        taken = [*fixed_takes, *[None] * (len(places) - len(fixed_takes))]
        at = tuple(
            NamedAmountAt(standing=QuantityLevels.standing(*place), takes=takes, puts=puts, fixed_take=take)
            for (place, takes, puts), take in zip(places, taken, strict=True)
        )
        return {
            "question": "as_much_as_fits", "kind": places[0][0][0].kind,
            "places": [
                {"place": Written.place(place), "takes": takes, "puts": puts,
                 **({} if take is None else {"fixed_take": Written.number(take)})}
                for (place, takes, puts), take in zip(places, taken, strict=True)
            ],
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
    def place(
        kind: Any, number: Any, *holds: QuantityHold, minimum: Any = 0, capacity: Any = None, tolerance: Any = None,
        relative: Any = None,
    ) -> Place:
        """A place whose absolute tolerance is ``tolerance`` and whose relative one is ``relative``."""
        limits = QuantityLimits(
            kind=kind, minimum=minimum, capacity=capacity, absolute_tolerance=tolerance, relative_tolerance=relative,
        )
        return limits, number, holds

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


class Tolerances:
    """Functions that give the cases of a place's tolerances: those worked by hand, each with
    a name, and random ones, drawn about the figure where the answer turns."""

    @staticmethod
    def every() -> list[Case]:
        named, at, of = Examples.named, Examples.place, QuantityHolds.of_firing
        inf, largest, top = math.inf, sys.float_info.max, 2**63 - 1
        up, down = (lambda number: math.nextafter(number, inf)), (lambda number: math.nextafter(number, -inf))
        small, eight, short, tenth = 1e-6, 0.7999999999999999, 0.09999999999999992, of("real", 0.1)
        vat = QuantityLimits(kind="real", minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
        account = QuantityLimits(kind="real", minimum=-3.0, capacity=-1.0, absolute_tolerance=0.125)
        syrup = QuantityLimits(kind="real", absolute_tolerance=small)
        below = QuantityLimits(kind="real", minimum=5.0, absolute_tolerance=0.125)
        [taken] = QuantityHolds.as_a_set_leaves([of("real", 1.0)])
        reading = of("real", None, None, 0.75)
        huge = QuantityLimits(kind="real", capacity=1e16, absolute_tolerance=1.5)
        apart = [
            (0.5, 1.0, 1.5), (0.5, 1.5, 1.0), (0.5, 1.0, up(1.5)), (0.5, 1.0, down(1.5)), (down(0.5), 1.0, 1.5),
            (up(0.5), 1.0, 1.5), (0.5, up(1.5), 1.0), (0.5, -1.5, -1.0), (0.25, -1.5, -1.0), (0.5, -0.25, 0.25),
            (0.5, -0.25, 0.5), (5e-324, 0.0, 5e-324), (5e-324, 0.0, 1e-323), (1e-300, 1e-300, 2e-300),
            (small, 1e16, 1e16), (small, 1e16, 1e16 + 2), (1.5, 1e16 + 2, 1e16), (2.0, 1e16, 1e16 + 2),
            (largest, -largest, largest), (largest, largest, -largest), (0.1, 0.8, 0.7), (0.1, 0.6, 0.5),
            (None, 0.1 + 0.2, 0.3), (None, 0.3, 0.3), (None, 0.3, 0.1 + 0.2),
        ]
        ends = (1.125, up(1.125), 1.0625, 1.0, 0.875, 2.0, 2.875, down(2.875), 2.9375, 3.0, 3.125)
        return [
            *named("a tolerance: two numbers", *(Asked.compare("real", *case) for case in apart),
                   Asked.compare("whole", None, 2**53, 2**53 + 1), Asked.compare("whole", None, top, top),
                   Asked.compare("whole", None, -5, -6)),
            *named("a tolerance: declared", *(Asked.declaration(kind, minimum, capacity, 0.0 if kind == "real" else 0, t)
                   for kind, minimum, capacity, t in (
                       ("real", 0.0, None, small), ("real", 0.0, None, 0.0), ("real", 0.0, None, -0.1),
                       ("real", 0.0, None, math.nan), ("real", 0.0, None, inf), ("real", 0.0, 2.0, 2.0),
                       ("real", 0.0, 2.0, down(2.0)), ("real", 0.5, 2.0, 1.5), ("real", 0.0, 0.0, small),
                       ("real", -largest, largest, largest), ("whole", 0, None, 1), ("whole", 0, None, 0.5))),
                   Asked.declaration("real", 0.0, 0.3, 0.30000000000000004, small)),
            *named("a tolerance: a take", Asked.take(at("real", short), 0.1),
                   Asked.take(at("real", short, tolerance=small), 0.1),
                   *(Asked.take(at("real", 1.0, tolerance=0.5), asked) for asked in (1.5, up(1.5), down(1.5))),
                   Asked.take(at("real", -2.0, minimum=-2.5, tolerance=0.25), 0.75),
                   Asked.take(at("real", -2.0, minimum=-2.5, tolerance=0.25), up(0.75)),
                   Asked.take(at("real", 2.0, reading, tolerance=0.25), 1.5, 0.75),
                   Asked.take(at("real", 2.0, reading, tolerance=0.25), 1.75, 0.75),
                   Asked.take((huge, 1e16, ()), 1e16 + 2), Asked.take((huge, 1e16, ()), 1e16)),
            *named("a tolerance: a put", Asked.put(at("real", 0.3, capacity=0.5), 0.1 + 0.2, None, 0.1),
                   Asked.put(at("real", 0.3, capacity=0.5, tolerance=1e-9), 0.1 + 0.2, None, 0.1),
                   *(Asked.put(at("real", 1.0, capacity=2.0, tolerance=0.25), asked) for asked in (1.25, up(1.25))),
                   Asked.put(at("real", -2.0, minimum=-3.0, capacity=-1.0, tolerance=0.25), 1.25),
                   Asked.put(at("real", 1.0, capacity=1.0), 0.1, 0.1),
                   Asked.put(at("real", 1.0, capacity=1.0, tolerance=1e-9), 0.1, 0.1)),
            *named("a tolerance: eight puts of 0.1 against 0.8",
                   *(ask(at("real", eight, tolerance=t), 0.8) for ask in (Asked.read, Asked.survey, Asked.inhibitor)
                     for t in (None, small)),
                   *(ask(at("real", 0.5, tolerance=0.25), asked)
                     for ask in (Asked.read, Asked.survey, Asked.inhibitor) for asked in (0.75, up(0.75)))),
            *named("a tolerance: the level", Asked.level((vat, 2.0, (of("real", 0.5), of("real", None, 0.25), reading))),
                   Asked.level((syrup, 0.09999999999999998, (tenth,))), Asked.level((syrup, 0.7, ()), 0.1)),
            *named("a tolerance: a landing at a limit",
                   *(Asked.land(vat, 3.0, of("real", 3.0 - end)) for end in ends if end < 3.0),
                   *(Asked.land(vat, 0.75, of("real", None, end - 0.75), end - 0.75) for end in ends),
                   *(Asked.land(account, -1.0, of("real", take)) for take in (1.875, up(1.875), down(1.875), 2.125, 1.0)),
                   Asked.land(account, -2.0, of("real", None, 0.9375), 0.9375),
                   Asked.land(below, 2.0, of("real", None, 1.0), 1.0),
                   Asked.land(below, 2.0, of("real", None, 2.875), 2.875),
                   Asked.land(syrup, 0.09999999999999998, tenth), Asked.land(syrup, 0.10000000000000003, tenth),
                   Asked.land(vat, 2.9375, of("real", None, None, 1.0)),
                   Asked.land(vat, 2.9375, of("real", None, 0.5), 0.0),
                   Asked.land(QuantityLimits(kind="real", capacity=0.9, absolute_tolerance=1e-9), 0.2, of("real", None, 0.7), 0.7),
                   Asked.land(huge, 1e16, of("real", 2.0)),
                   Asked.land(QuantityLimits(kind="real", absolute_tolerance=1e300), 1.7e308, of("real", None, 1.0), 1.0)),
            *named("a tolerance: what comes back after a set",
                   *(ask for number in (1.9375, 2.0625, 1.5)
                     for ask in (Asked.fail(vat, number, taken), Asked.save((vat, number, (taken,))))),
                   Asked.save((vat, 2.9375, (of("real", 1.0),)))),
            *named("a tolerance: a write",
                   *(Asked.write("add", (vat, 2.0, ()), asked) for asked in (0.875, 0.75, 1.125, up(1.125))),
                   *(Asked.write("remove", (vat, 2.0, ()), asked) for asked in (0.875, 0.75, 1.125, up(1.125))),
                   *(Asked.write("set", (vat, 2.0, ()), value) for value in (
                       3.125, up(3.125), 2.875, 2.5, 1.125, 0.875, down(0.875))),
                   Asked.write("set", (vat, 2.0, (reading,)), 3.5), Asked.write("set", (below, 2.0, ()), 3.0),
                   Asked.write("set", (syrup, largest, (of("real", largest),)), largest),
                   Asked.write("add", at("real", 0.4, capacity=0.6), 0.2),
                   Asked.write("remove", at("real", 0.3, minimum=0.1), 0.2),
                   Asked.write("set", at("real", 0.4, minimum=0.1), down(0.1)),
                   Asked.write("remove", at("whole", 2**53), 2**53 + 1)),
            *named("a tolerance: a batch's times", *Tolerances.batches()),
        ]

    @staticmethod
    def batches() -> list[Case]:
        at, times, top = Examples.place, Asked.times, 2**63 - 1
        tenth = {"take": 0.1}
        syrup, crates = at("whole", 20), at("whole", 4, capacity=9)
        full = {"take": 0.1, "put": 0.1}
        return [
            times(top, (at("real", 0.7), tenth)), times(top, (at("real", 0.7, tolerance=0.000001), tenth)),
            times(top, (at("whole", 700), {"take": 100})), times(top, (at("real", 0.3), tenth)),
            times(5, (syrup, {"take": 3}), (crates, {"put": 2})),
            times(5, (syrup, {"take": 3, "at_least": 15}), (crates, {"put": 2})),
            times(4, (at("whole", 4), {"read": 5})), times(4, (at("whole", 5), {"read": 5})),
            times(0, (syrup, {"take": 3})),
            times(top, (at("whole", 10, minimum=1), {"take": 2, "read": 5})),
            times(top, (at("whole", 10, QuantityHolds.of_firing("whole", None, None, 7), minimum=1), {"take": 2})),
            times(top, (at("real", -2.0, minimum=-3.0, tolerance=1e-9), tenth)),
            times(top, (at("whole", 9, capacity=9), {"take": 2, "put": 2})),
            times(top, (at("real", 1.0, tolerance=0.5), {"take": 0.5})),
            times(top, (at("real", 1.0, tolerance=math.nextafter(0.5, 0)), {"take": 0.5})),
            times(top, (at("real", 1.0, capacity=2.0, tolerance=0.25), {"put": 0.5})),
            times(4, (at("real", 2.1, capacity=2.1), full)), times(5, (at("real", 2.1, capacity=2.1), full)),
            times(4, (at("real", 2.1, capacity=2.1, tolerance=1e-9), full)),
            times(top, (at("whole", top), {"take": 1})), times(top, (at("whole", 0), {"put": 3})),
            times(top, (at("real", 1e300), {"take": 1.0})), times(top, (at("real", 0.0), {"put": 1e300})),
            times(top, (at("real", 1e9, tolerance=1e-6), {"take": 1e-3})),
        ]

    @staticmethod
    def round(chooser: random.Random) -> Iterator[Case]:
        """One case of each question of an amount at a real place that declares an absolute tolerance,
        each amount drawn within a few steps of where it stops fitting or stops landing at a limit."""
        tolerance = chooser.choice([1e-9, 1e-6, 0.001])

        def place() -> Place:
            minimum, number, capacity = sorted(chooser.sample(range(-90, 91), 3))
            limits = QuantityLimits(
                kind="real", minimum=minimum / 10, capacity=capacity / 10, absolute_tolerance=tolerance,
            )
            holds = [
                QuantityHolds.of_firing("real", *(chooser.choice([None, 0.1, 0.2]) for _ in range(2)))
                for _ in range(chooser.randint(0, 2))
            ]
            return limits, number / 10, tuple(holds)

        def about(figure: float, *signs: int) -> float:
            """``figure`` moved by the absolute tolerance, up or down, and by up to two steps."""
            moved = figure + chooser.choice(signs or (-1, 1)) * tolerance
            for _ in range(chooser.randint(0, 2)):
                moved = math.nextafter(moved, chooser.choice([-math.inf, math.inf]))
            return moved

        def amount(figure: float) -> float:
            """An amount about ``figure``, well above the tolerance."""
            return max(about(figure, 1), 0.1)

        there = place()
        yield Asked.take(there, amount(QuantityLevels.available(QuantityLevels.standing(*there))))
        there = place()
        yield Asked.put(there, amount(QuantityLevels.room(QuantityLevels.standing(*there))))
        for ask in (Asked.read, Asked.survey, Asked.inhibitor):
            there = place()
            yield ask(there, about(QuantityLevels.standing(*there).amount))
        limits, number, _ = place()
        take = number - about(limits.minimum)
        yield Asked.land(limits, number, QuantityHolds.of_firing("real", max(take, 0.0)))
        limits, number, _ = place()
        put = about(limits.capacity or 0.0) - number
        yield Asked.land(limits, number, QuantityHolds.of_firing("real", None, put), put)
        there = place()
        yield Asked.write("add", there, amount(QuantityLevels.room(QuantityLevels.standing(*there))))
        there = place()
        yield Asked.write("remove", there, amount(QuantityLevels.available(QuantityLevels.standing(*there))))
        there = place()
        yield Asked.write("set", there, about(chooser.choice([there[0].minimum, there[0].capacity or 0.0])))
        there = place()
        each = chooser.randint(1, 9) / 10
        yield Asked.times(100, (there, {chooser.choice(["take", "put"]): each}))


class WithinTolerance:
    """Functions that give the cases of what a tolerance may be, and of an amount that is no
    more than one and so is nothing."""

    @staticmethod
    def about(figure: float) -> tuple[float, float, float]:
        """``figure``, and a step of a float to each side of it."""
        return math.nextafter(figure, -math.inf), figure, math.nextafter(figure, math.inf)

    @staticmethod
    def every() -> list[Case]:
        named, at, about, of = Examples.named, Examples.place, WithinTolerance.about, QuantityHolds.of_firing
        largest = sys.float_info.max
        spans = [(0.0, 2.0, 1.0), (0.5, 2.0, 0.75), (-3.0, -1.0, 1.0), (-1.0, 1.0, 1.0), (0.1, 0.4, (0.4 - 0.1) / 2),
                 (0.0, 1e300, 5e299), (0.0, 1e-300, 5e-301), (-largest, largest, largest / 2)]
        half = QuantityLimits(kind="real", capacity=1.0, absolute_tolerance=0.5 - 2e-9)
        reading, busy = of("real", None, None, 2.0), of("real", 1.0, 3.0)
        places = [
            at("real", 2.0, capacity=4.0, tolerance=0.25), at("real", 0.0, capacity=4.0, tolerance=0.25),
            at("real", 4.0, capacity=4.0, tolerance=0.25), at("real", 2.0, minimum=5.0, tolerance=0.25),
            at("real", -2.0, minimum=-3.0, capacity=-1.0, tolerance=0.25), at("real", 2.0, reading, tolerance=0.25),
            at("real", 2.0, busy, capacity=4.0, tolerance=0.25), at("real", 0.3, tolerance=0.1),
            at("real", 1e300, tolerance=1e290),
        ]
        tolerances = (0.25, 0.1, 1e-6, 1e300)
        fine, coarse = ("real", 0.01), ("real", 0.25)
        return [
            *named("a tolerance: half of what lies between the limits", *(
                Asked.declaration("real", minimum, capacity, minimum, t)
                for minimum, capacity, figure in spans for t in about(figure)),
                   *(Asked.land(half, 0.0, of("real", None, put), put) for put in about(0.5))),
            *named("a tolerance: an amount that is nothing, added or removed", *(
                Asked.write(question, place, asked) for place in places for question in ("add", "remove")
                for asked in about(place[0].absolute_tolerance or 0.0)),
                   *(Asked.write(question, at("real", 0.0, tolerance=0.1), 0.05) for question in ("add", "remove")),
                   *(Asked.write(question, at("real", 1.0), 5e-324) for question in ("add", "remove"))),
            *named("a tolerance: a set to about what is present", *(
                Asked.write("set", places[0], value) for value in (2.0, 2.25, 2.125, 1.75))),
            *named("a tolerance: a fixed amount of an arc", *(
                Asked.fixed_amount("real", t, asked) for t in tolerances for asked in about(t)),
                   Asked.fixed_amount("real", 5e-324, 5e-324), Asked.fixed_amount("real", 5e-324, 1e-323),
                   Asked.fixed_amount("real", None, 5e-324), Asked.fixed_amount("whole", None, 1)),
            *named("a tolerance: a firing that moves nothing", *(
                Asked.moves_nothing(("real", t, amount)) for t in tolerances for amount in about(t)),
                   Asked.moves_nothing(("real", None, 0.0)), Asked.moves_nothing(("real", None, 5e-324)),
                   Asked.moves_nothing(("whole", None, 0)), Asked.moves_nothing(("whole", None, 1)),
                   Asked.moves_nothing((*coarse, 0.25), (*fine, 0.01)),
                   Asked.moves_nothing((*coarse, 0.05), (*fine, 0.05)),
                   Asked.moves_nothing((*fine, 0.05), (*coarse, 0.05)),
                   Asked.moves_nothing((*coarse, 0.25), ("whole", None, 0), ("real", None, 0.0)),
                   Asked.moves_nothing(("whole", None, 1), (*coarse, 0.25))),
        ]


class Later:
    """Functions that give the cases added since, each group after all that were there."""

    @staticmethod
    def every() -> list[Case]:
        by_hand = Asked.level_by_hand
        low = Examples.place("real", 0.625, minimum=1.0, capacity=2.0, tolerance=0.25)
        figures = ("amount", "out", "coming", "minimum", "capacity", "available", "room", "reading")
        return [
            *Examples.named("a tolerance: a set below the minimum, compared exactly with what is present", *(
                Asked.write("set", low, value) for value in (0.5, *WithinTolerance.about(0.625), 0.75))),
            *Examples.named("by hand: minus zero is kept as zero", by_hand("real", amount=-0.0),
                            by_hand("real", **dict.fromkeys(figures, -0.0)),
                            by_hand("real", amount=1.0, minimum=-0.0, capacity=1.0, room=-0.0),
                            by_hand("real", amount=-0.0, minimum=-0.0, available=1.0, absolute_tolerance=-0.0)),
            # Two shortest texts are as close to each of these: Python writes the one whose last digit is even.
            *Examples.named("text: a real halfway between two shortest texts", *(Asked.text("real", value) for value in (
                1010791494722.40625, 80268389491067.125, 233115890514796.125, 1690060720831323.25))),
            *Later.both(),
        ]

    @staticmethod
    def both() -> list[Case]:
        """Those of what the absolute and the relative tolerance allow together."""
        named, at, of, compare = Examples.named, Examples.place, QuantityHolds.of_firing, Asked.compare
        largest, top, about = sys.float_info.max, 2**63 - 1, WithinTolerance.about
        fine, coarse = (0.0, 1e-9), (0.25, 0.125)
        huge, tank = 1e12, at("real", 1e12, capacity=1e12)
        out, coming, reads = of("real", huge), of("real", None, huge), of("real", None, None, 5.0)
        full, turned = at("real", 0.4, capacity=0.4), {"take": 0.1, "put": 0.1}
        dose, vat = at("real", 4e-10, capacity=4e-10), QuantityLimits(kind="real", capacity=0.7)
        kept = at("real", 2.1, of("real", None, 0.1 + 2.1 * 1e-9), capacity=2.1, tolerance=0.1)
        return [
            *named("both tolerances: two numbers", *(compare("real", coarse, first, 2.0) for first in about(1.5)),
                   compare("real", coarse, -2.0, -1.5), compare("real", (1.875, 0.125), -1.0, 1.0),
                   compare("real", fine, 0.1 + 0.2, 0.3), compare("real", fine, 0.3, 0.3000001),
                   compare("real", fine, 1.0, 1.5, 1e9), compare("real", fine, 1.0, 2.5, 1e9, -1.0),
                   compare("real", (largest, 0.5), largest, -largest), compare("real", (0.0, 0.5), 0.0, 1.0, math.pi, largest)),
            *named("both tolerances: declared", *(
                Asked.declaration("real", minimum, capacity, minimum, *tolerances) for minimum, capacity, tolerances in (
                    (0.0, None, (0.0, 1e-9)), (0.0, None, (0.0, math.nextafter(1e-9, 0))), (0.0, None, (0.0, 0.0)),
                    (0.0, None, (0.0, math.nextafter(1.0, 0))), (0.0, None, (0.0, 1.0)), (0.0, None, (-5e-324, None)),
                    (0.0, 2.0, (None, 0.5)), (0.0, 2.0, (None, 0.25)), (0.0, 0.0, (5.0, 0.5)), (1e12, 1e12, (None, None)),
                    (1e9, 1e9 + 2.0, (None, None)), (1e9, 1e9 + 3.0, (None, None)))),
                   Asked.declaration("whole", 0, None, 0, None, 0.5)),
            *named("both tolerances: the numbers a comparison uses", Asked.take(at("real", huge, out), 1.0),
                   Asked.take(at("real", 5.0, minimum=5.0, capacity=huge), 0.001),
                   Asked.take(at("real", 10.0, reads, minimum=-huge), 5.001), Asked.take(at("real", -huge, minimum=-huge), 1.0),
                   Asked.put(at("real", 0.0, coming, capacity=huge), 1.0), Asked.put(tank, 1.0), Asked.put(tank, 1001.0),
                   *(Asked.put(at("real", 1.0, capacity=2.0, tolerance=0.25), asked) for asked in (1.250000001, 1.25001)),
                   *(ask(at("real", 0.5, tolerance=0.25), 0.75001) for ask in (Asked.read, Asked.survey, Asked.inhibitor)),
                   Asked.put(at("real", -1.0, capacity=0.0), huge + 2.0, None, huge),
                   Asked.put(at("real", 4.0, minimum=-huge, capacity=4.0), 0.001),
                   Asked.read(at("real", 5.0, minimum=-huge, capacity=huge), 5.001), Asked.survey(tank, 1.0, huge),
                   Asked.inhibitor(at("real", QuantityHolds.total("real", [0.1] * 8)), 0.8),
                   Asked.as_much_as_fits([(at("real", 0.3 - 0.2), True, False)], 0.1, None),
                   Asked.as_much_as_fits([(at("real", 0.3 - 0.2), True, False)], 0.1001, None)),
            *named("both tolerances: a tank of a million million", *(
                Asked.write("add", at("real", number, capacity=huge), 0.001) for number in (0.0, huge - 5000.0, huge)),
                   *(Asked.write("remove", tank, asked) for asked in (0.001, 999.0, 1001.0, huge - 500.0, huge - 1500.0)),
                   Asked.write("remove", at("real", 0.0, capacity=huge), 0.001), Asked.write("set", tank, huge - 500.0)),
            *named("both tolerances: amounts near one in ten thousand million", Asked.take(dose, 1e-10), Asked.put(dose, 1e-10),
                   Asked.put(dose, 1e-10, 1e-10), Asked.write("remove", dose, 4e-10), Asked.write("remove", dose, 4.001e-10)),
            *named("both tolerances: every figure 0", Asked.take(at("real", 0.0, capacity=0.0), 5e-324),
                   Asked.put(at("real", 0.0, capacity=0.0), 5e-324), Asked.write("set", at("real", 0.0, capacity=0.0), 0.0)),
            *named("both tolerances: a landing", Asked.land(vat, 0.7, of("real", 0.1, 0.1), 0.1),
                   Asked.land(vat, 0.7 - 0.6, of("real", 0.1)), Asked.land(vat, 0.1 * 3, of("real", None, 0.4), 0.4),
                   Asked.land(QuantityLimits(kind="real", capacity=huge), 0.0, of("real", None, 0.001), 0.001)),
            *named("both tolerances: a batch's times", *(Asked.times(limit, (full, turned)) for limit in range(1, 6)),
                   *(Asked.times(limit, (kept, turned)) for limit in range(1, 7)),
                   Asked.times(top, (at("real", 1e9), {"take": 1.0})), Asked.times(top, (at("real", 1e9), {"take": 1e-3}))),
            *named("both tolerances: the limits of an arc", *(Asked.arc_limits(*case) for case in (
                ("real", None, 0.1 + 0.2, 0.0, 0.3), ("real", None, 0.301, 0.0, 0.3), ("real", None, 0.7999999999999999, 0.8, None),
                ("real", None, 0.0, 0.0, None), ("real", None, 0.0, 5e-324, None), ("real", coarse, 0.25, 0.25000000000000006, None),
                ("real", coarse, 0.5, 0.8, 1.0), ("real", coarse, 1.4, 0.0, 1.0), ("real", coarse, 1.5, 0.0, 1.0),
                ("whole", None, 3, 0, 3), ("whole", None, 4, 0, 3), ("whole", None, 0, 1, None)))),
            *named("both tolerances: by hand", Asked.level_by_hand("real", amount=1.0, relative_tolerance=1e-6),
                   Asked.level_by_hand("real", amount=1.0, absolute_tolerance=0.0, relative_tolerance=1e-9),
                   Asked.level_by_hand("real", amount=1.0, relative_tolerance=1e-10),
                   Asked.level_by_hand("real", amount=1.0, absolute_tolerance=-1.0, relative_tolerance=1.0),
                   Asked.level_by_hand("real", amount=1e9, minimum=1e9, capacity=1e9 + 2.0),
                   Asked.level_by_hand("whole", amount=1, absolute_tolerance=1, relative_tolerance=0.5)),
        ]

    @staticmethod
    def round(chooser: random.Random) -> Iterator[Case]:
        """One case of each question of an amount at a real place with both tolerances, each amount
        drawn within a few steps of where what they allow ends."""
        def place() -> Place:
            minimum, number, capacity = sorted(chooser.sample(range(-90, 91), 3))
            limits = QuantityLimits(
                kind="real", minimum=minimum / 10, capacity=capacity / 10,
                absolute_tolerance=chooser.choice([0.0, 0.0, 1e-6]), relative_tolerance=chooser.choice([1e-9, 1e-9, 1e-4]),
            )
            some = [None, 0.1, 0.2]
            holds = (QuantityHolds.of_firing("real", chooser.choice(some), chooser.choice(some)),) * chooser.randint(0, 2)
            return limits, number / 10, holds

        def edge(limits: QuantityLimits, figure: float, *used: float, below: bool = False) -> float:
            """The number that is just as far from ``figure`` as itself and those ``used`` allow, moved by up
            to two steps."""
            found = figure
            for _ in range(4):
                allowed = QuantityComparing.allowed(limits, (*used, found))
                found = figure - allowed if below else figure + allowed
            for _ in range(chooser.randint(0, 2)):
                found = math.nextafter(found, chooser.choice([-math.inf, math.inf]))
            return found

        for question in ("take", "remove"):
            there = place()
            standing = QuantityLevels.standing(*there)
            asked = edge(there[0], QuantityLevels.available(standing), standing.amount, standing.out, there[0].minimum)
            yield Asked.take(there, asked) if question == "take" else Asked.write("remove", there, max(asked, 0.1))
        for question in ("put", "add"):
            there = place()
            standing = QuantityLevels.standing(*there)
            used = (standing.amount, standing.out, standing.coming, there[0].capacity or 0.0)
            asked = edge(there[0], QuantityLevels.room(standing), *used)
            yield Asked.put(there, asked) if question == "put" else Asked.write("add", there, max(asked, 0.1))
        for ask in (Asked.read, Asked.survey, Asked.inhibitor):
            there = place()
            standing = QuantityLevels.standing(*there)
            yield ask(there, edge(there[0], standing.amount, standing.amount, standing.out))
        (limits, number, _), below = place(), chooser.random() < 0.5
        top = limits.capacity or 0.0
        put = edge(limits, top, number, top - number, below=below) - number
        yield Asked.land(limits, number, QuantityHolds.of_firing("real", None, put), put)
        there = (limits, number, ())
        yield Asked.write("set", there, edge(limits, limits.minimum, below=below))


class Larger:
    """Functions that give the cases of the rule that the difference allowed helps only an amount
    larger than it: those worked by hand, each with a name, and random ones."""

    @staticmethod
    def every() -> list[Case]:
        named, at, of, small, about = Examples.named, Examples.place, QuantityHolds.of_firing, 1e-6, WithinTolerance.about
        top, tank, low = 2**63 - 1, at("real", 1000.0, capacity=1000.0), at("real", 1000.0, minimum=1000.0)
        coarse, turned = {"tolerance": 0.25}, {"take": 0.1, "put": 0.1}
        gauge, fill = of("real", None, None, 1000.0), of("real", None, 1000.0)
        vat = QuantityLimits(kind="real", minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
        [little, much, reads] = QuantityHolds.as_a_set_leaves([of("real", 0.0625), of("real", 0.5), of("real", None, None, 1.0)])
        kept = at("real", 2.1, of("real", None, 0.05 + 2.1 * 1e-9), capacity=2.1, tolerance=0.05)
        deep, stirred = at("real", -1e10, capacity=1.0), at("real", 0.4, capacity=0.4)
        return [
            *named("a small amount: a full tank", Asked.take(tank, small), Asked.write("remove", tank, small),
                   Asked.write("remove", tank, 1e-5), Asked.write("add", tank, small), Asked.put(tank, small),
                   Asked.write("add", at("real", 999.0, capacity=1000.0), small), Asked.land(tank[0], 1000.0, of("real", small))),
            *named("a small amount: at a minimum far from 0", Asked.write("remove", low, small), Asked.write("add", low, small),
                   Asked.land(low[0], 1000.0, of("real", None, small), small)),
            *named("a small amount: what a firing reads, and the room it keeps",
                   Asked.write("remove", (tank[0], 1000.0, (gauge,)), small), Asked.write("add", (tank[0], 0.0, (fill,)), small)),
            *named("a small amount: a step about the difference allowed", *(
                ask(at("real", 0.1, **coarse), asked) for ask in (Asked.take, Asked.read, Asked.survey, Asked.inhibitor)
                for asked in about(QuantityComparing.allowed(at("real", 0.1, **coarse)[0], (0.25,)))),
                   Asked.write("add", at("real", 0.0, **coarse), 0.25000000001),
                   Asked.write("remove", at("real", 0.0, **coarse), 0.25000000001)),
            *named("a small amount: a put less a named take", Asked.put(at("real", 10.0, capacity=10.0, **coarse), 1.25, None, 1.0),
                   Asked.put(at("real", 9.75, capacity=10.0, **coarse), 1.5, None, 1.0),
                   Asked.put(at("real", 10.0, capacity=10.0, **coarse), 1.0, None, 1.0)),
            *named("a small amount: a survey's least below 0", Asked.survey(at("real", -0.1 - 0.2, minimum=-10.0), -0.3)),
            *named("a small amount: an inhibitor where much is out", Asked.inhibitor(at("real", 1000.0, of("real", 1000.0)), small)),
            *named("a small amount: the limits of an arc", *(Asked.arc_limits("real", (0.25, 0.125), *case) for case in (
                (0.25, 0.26, None), (0.28, 0.3, None), (0.3, 0.31, None), (0.26, 0.0, 0.255), (0.5, 0.0, 0.255)))),
            *named("a small amount: a landing", Asked.land(vat, 2.0, of("real", 0.9)), Asked.land(vat, 1.2, of("real", 0.125)),
                   Asked.land(vat, 2.8, of("real", None, 0.125), 0.125), Asked.land(vat, 2.0, of("real", 0.9, 0.01), 0.01),
                   Asked.land(vat, 2.0, of("real", 0.9, 0.01), 0.0)),
            *named("a small amount: back after a set", Asked.fail(vat, 2.875, little), Asked.fail(vat, 2.4375, much),
                   Asked.fail(vat, 2.9375, reads), Asked.save((vat, 2.75, (little,) * 3)), Asked.save((vat, 2.4375, (much,))),
                   Asked.save((vat, 2.9375, (reads,)))),
            *named("the same amount as both limits", *(
                Asked.write("add", deep, asked) for asked in (9999999995.0, 1e10, 10000000000.75, 10000000009.0)),
                   Asked.land(deep[0], -1e10, of("real", None, 10000000000.75), 10000000000.75)),
            *named("a small amount: a set moves none", Asked.write("set", at("real", 5.0, capacity=10.0, **coarse), 0.125),
                   Asked.write("set", at("real", 0.3, of("real", 0.1), of("real", 0.2), capacity=0.3), 0.0)),
            *named("a small amount: a batch's times", Asked.times(top, (at("real", 1e9), {"take": 1.0})),
                   Asked.times(top, (at("real", 0.0, capacity=1e9), {"put": 1.0})),
                   Asked.times(top, (at("real", 1.25, tolerance=0.25), {"take": 0.5})),
                   Asked.times(top, (at("real", 1.0, tolerance=0.5), {"take": 0.5})),
                   *(Asked.times(limit, (stirred, turned)) for limit in (1, 4, 5)),
                   *(Asked.times(limit, (kept, turned)) for limit in range(1, 7)),
                   *(Asked.times(limit, (tank, {"take": 1e-7, "put": 1e-7})) for limit in range(1, 5))),
        ]

    @staticmethod
    def round(chooser: random.Random) -> Iterator[Case]:
        """One case of each question of an amount moved at a full place, or one at its minimum, the amount
        within a few steps of the difference allowed there."""
        minimum, capacity = chooser.choice([0.0, 0.5, -2.0]), chooser.choice([1.0, 3.7, 1000.0])
        limits = QuantityLimits(
            kind="real", minimum=minimum, capacity=capacity, absolute_tolerance=chooser.choice([0.0, 0.0, 0.01]),
            relative_tolerance=chooser.choice([1e-9, 1e-4]),
        )
        amount = QuantityComparing.allowed(limits, (capacity,)) * chooser.choice([1.0, 1.0, 0.5, 2.0])
        for _ in range(chooser.randint(0, 2)):
            amount = math.nextafter(amount, chooser.choice([-math.inf, math.inf]))
        full, near = (limits, capacity, ()), (limits, capacity - amount * chooser.choice([0.25, 0.5, 0.75]), ())
        yield Asked.write("remove", full, amount)
        yield Asked.write("add", near, amount)
        yield Asked.land(limits, capacity, QuantityHolds.of_firing("real", amount), None)
        yield Asked.land(limits, capacity, QuantityHolds.of_firing("real", amount, amount), amount)
        yield Asked.times(1000, (full, {"take": amount}))
        yield Asked.inhibitor((limits, amount * chooser.choice([0.25, 0.75]), ()), amount)


class Beyond:
    """Functions that give the cases of a firing that takes from a place and puts into it, of a sum that
    goes onto a limit only where it moved towards it, and of an amount too small to change the number:
    those worked by hand, each with a name, and random ones."""

    @staticmethod
    def every() -> list[Case]:
        named, at, of, half = Examples.named, Examples.place, QuantityHolds.of_firing, 5e-14
        tank, coarse = at("real", 1000.0, capacity=1000.0), at("real", 10.0, capacity=10.0, tolerance=0.25)
        half_full, out = at("real", 500.0, capacity=1000.0), at("real", 1000.0, of("real", 900.0), capacity=1000.0)
        vat = QuantityLimits(kind="real", minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
        jitter = at("real", 0.9, capacity=0.9000000000000002), {"take": 0.1, "put": 0.10000000000000006}
        top = 2**63 - 1

        def both(limits: QuantityLimits, number: float, take: Any, put: Any) -> Case:
            return Asked.land(limits, number, of("real", take, put), put)

        return [
            *named("beyond a take: a full place", Asked.put(coarse, 1.25, 1.0), Asked.put(coarse, 1.0, 1.25), Asked.put(coarse, 1.0, 1.0),
                   Asked.put(tank, 1.0000005, 1.0), Asked.put(tank, 1.0, 1.0000005), Asked.put(tank, 1e-7, 1e-7),
                   Asked.put(tank, 0.10000000000002274, 0.1), Asked.put(at("whole", 9, capacity=9), 3, 2),
                   Asked.put(at("real", 0.3, capacity=0.5), 0.1 + 0.2, 0.1)),
            *named("beyond a take: as much as fits", *(
                Asked.as_much_as_fits([(place, False, True)], least, None, take) for place, least, take in (
                    (tank, 0.0, 0.1), (at("real", 0.3, capacity=0.5), 0.0, 0.1), (at("whole", 8, capacity=9), 1, 2),
                    (at("real", 999.9999999, capacity=1000.0), 0.0, 0.1), (tank, 0.1000001, 0.1), (tank, 0.11, 0.1)))),
            *named("beyond a take: a landing", both(coarse[0], 10.0, 1.25, 1.0), both(tank[0], 1000.0, 1.0000005, 1.0),
                   both(tank[0], 0.9, 0.2, 0.2), both(vat, 2.5, 1.0, 1.4), both(vat, 1.5, 1.4, 1.0), both(vat, 2.9375, 1.0, 1.03125)),
            *named("towards a limit: a landing", both(vat, 3.0, 0.126, None), both(vat, 1.0, None, 0.126),
                   both(vat, 0.5, None, 0.4375), both(vat, 1.0625, 0.5, 0.375), both(vat, 2.9375, 0.375, 0.5)),
            *named("towards a limit: a sliver above what is allowed", *(
                ask for amount in (0.0000010000000399900002, 0.0000010000000543)
                for ask in (Asked.write("remove", tank, amount), both(tank[0], 1000.0, amount, None)))),
            *named("too small to change the number: from outside", Asked.write("remove", tank, half), Asked.write("add", half_full, 1e-14),
                   Asked.write("remove", out, half), Asked.write("add", out, half),
                   Asked.write("remove", at("real", 100.0, capacity=1000.0), half),
                   Asked.write("add", at("real", 1e30, tolerance=0.25), 0.125)),
            *named("too small to change the number: an arc", Asked.take(tank, half), Asked.take(out, half), Asked.put(half_full, 1e-14),
                   Asked.put(half_full, 1.00000000000001, 1.0), Asked.put(half_full, 1.0, 1.00000000000001), Asked.read(tank, half),
                   Asked.survey(tank, half), Asked.inhibitor(tank, half)),
            *named("beyond a take: a batch's times", Asked.times(8, (coarse, {"take": 1.0, "put": 1.25})),
                   Asked.times(8, (at("real", 9.0, capacity=10.0, tolerance=0.25), {"take": 1.0, "put": 1.25})),
                   Asked.times(8, (at("real", 9.0, capacity=10.0, tolerance=0.25), {"take": 1.0, "put": 1.4})),
                   *(Asked.times(limit, jitter) for limit in range(4, 9)),
                   *(Asked.times(top, (half_full, arcs)) for arcs in ({"take": 1e-14}, {"put": 1e-14}))),
        ]

    @staticmethod
    def round(chooser: random.Random) -> Iterator[Case]:
        """One case of each question of a firing that takes from a full place, or one near a limit, and
        puts there what it took or about as much, what lies between them within a few steps of the difference
        allowed, or about half a step of a float."""
        minimum, capacity = chooser.choice([0.0, 0.5, -2.0]), chooser.choice([1.0, 3.7, 1000.0])
        limits = QuantityLimits(
            kind="real", minimum=minimum, capacity=capacity, absolute_tolerance=chooser.choice([0.0, 0.0, 0.01]),
            relative_tolerance=chooser.choice([1e-9, 1e-4]),
        )
        allowed = QuantityComparing.allowed(limits, (capacity,))
        apart = chooser.choice([allowed, 2 * allowed, 0.5 * allowed, 0.0, math.ulp(capacity)]) * chooser.choice([-1, 1])
        number = capacity - chooser.choice([0.0, 0.0, 0.5, 1.5]) * allowed
        take = (capacity - minimum) / chooser.choice([3, 4, 7, 10])
        put = take + apart
        place, hold = (limits, number, ()), QuantityHolds.of_firing("real", take, put)
        yield Asked.put(place, put, take)
        yield Asked.land(limits, number, hold, put)
        yield Asked.land(limits, minimum + take + apart, QuantityHolds.of_firing("real", take), None)
        yield Asked.times(6, (place, {"take": take / 6, "put": take / 6 + apart / 6}))
        small = math.ulp(number) * chooser.choice([0.25, 0.5, 0.5, 0.75])
        yield Asked.take(place, small)
        yield Asked.write(chooser.choice(["add", "remove"]), (limits, capacity / 2, ()), small)


class Leaves:
    """Functions that give the cases of a put that is no more than the room its firing's own take leaves,
    the room a binding function is told: those worked by hand, each with a name, and random ones."""

    @staticmethod
    def every() -> list[Case]:
        named, at, of, huge = Examples.named, Examples.place, QuantityHolds.of_firing, sys.float_info.max
        tank, half_full = at("real", 1000.0, capacity=1000.0), at("real", 500.0, capacity=1000.0)
        nearly, coarse = at("real", 999.9999999, capacity=1000.0), at("real", 10.0, capacity=10.0, tolerance=0.25)
        shared = at("real", 960.0, of("real", 60.0), of("real", None, 40.0), capacity=1000.0)
        room, above, sliver = 1000.0 - (1000.0 - 0.1), math.nextafter(1000.0 - (1000.0 - 0.1), 1.0), 1.0000000000000002
        batch = tank, {"take": 0.1, "put": room}
        return [
            *named("the room a take leaves: a full place", Asked.level(tank, 0.1), *(
                Asked.put(place, put, 0.1) for place in (tank, shared) for put in (room, above, room / 2))),
            *named("the room a take leaves: nearly full", Asked.level(nearly, 0.1), Asked.put(nearly, 1000.0 - (999.9999999 - 0.1), 0.1),
                   Asked.put(nearly, math.nextafter(1000.0 - (999.9999999 - 0.1), 1.0), 0.1)),
            *named("the room a take leaves: no difference is allowed", Asked.put(coarse, 1.25, 1.0), Asked.put(tank, 1.00000000000005, 1.0)),
            *named("the room a take leaves: a sliver more than was taken", Asked.put(half_full, sliver, 1.0),
                   Asked.put(at("real", 500.0), sliver, 1.0), Asked.put(half_full, sliver, None, 1.0), Asked.put(half_full, 1e-14, 0.0),
                   Asked.put(at("real", huge), huge - (huge - 1e299), 1e299)),
            *named("the room a take leaves: a landing", *(
                Asked.land(place[0], place[1], of("real", take, put), put) for place, take, put in (
                    (tank, 0.1, room), (nearly, 0.1, 1000.0 - (999.9999999 - 0.1)), (half_full, 1.0, sliver),
                    (at("real", 0.9, capacity=2.0), 0.21, 0.21000000000000002)))),
            *named("the room a take leaves: a batch's times", *(Asked.times(limit, batch) for limit in (1, 2, 3)),
                   Asked.times(5, (half_full, {"take": 1.0, "put": sliver})),
                   Asked.times(10**6, (half_full, {"take": 1.0, "put": sliver}))),
            *named("beside a take: as much as fits while another firing has taken", *(
                Asked.as_much_as_fits([(at("real", 1.0, of("real", out), capacity=1.0), False, True)], 0.0, None, 0.1)
                for out in (0.02, 0.05))),
        ]

    @staticmethod
    def bounded_elsewhere() -> list[Case]:
        """As much as fits where another place's figure is held back beside a fixed take."""
        named, at, of = Examples.named, Examples.place, QuantityHolds.of_firing
        cup, bowl = at("real", 0.49999999999999994, of("real", 0.105), capacity=0.5), at("real", 0.9999999999999999, of("real", 0.47), capacity=1.0)
        tank, keg = (at("real", 3.9999999999999996, of("real", out), capacity=4.0) for out in (0.28800000000000003, 0.28))
        return named(
            "beside a take: as much as fits, bounded by another place",
            Asked.as_much_as_fits(
                [(cup, False, True), (tank, False, True), (at("real", 0.03000000000000004), True, False)], 0.0, None,
                0.03, 0.030000000000000016,
            ),
            Asked.as_much_as_fits(
                [(bowl, False, True), (keg, False, True), (at("real", 0.05000000000000005), True, False)], 0.0, None,
                0.05, 0.050000000000000044,
            ),
        )

    @staticmethod
    def slivers() -> list[Case]:
        """As much as fits where a sliver is left, too small to change the number of its place, or lies above
        a fixed take; and a batch's times where the whole put, or the whole take, would be an infinity."""
        named, at, of, end = Examples.named, Examples.place, QuantityHolds.of_firing, sys.float_info.max
        tanks = [at("real", holds, of("real", None, kept), capacity=1.0) for holds, kept in ((0.9, 0.1), (0.98, 0.02), (0.7, 0.3))]
        wells = [at("real", 1.0, of("real", taken), minimum=left) for taken, left in ((0.5, 0.5), (0.98, 0.02), (0.7, 0.3))]
        fits, times, roomy = Asked.as_much_as_fits, Asked.times, at("real", 5.0)
        return [
            *named("as much as fits: what is left is too small", *(fits([(tank, False, True)], 0.0, None) for tank in tanks),
                   *(fits([(well, True, False)], 0.0, None) for well in wells),
                   fits([(roomy, True, False), (tanks[1], False, True)], 0.0, None)),
            *named("as much as fits: what is left is too small, with a least", *(
                fits([(place, takes, not takes)], least, None) for place, takes in ((tanks[1], False), (wells[1], True))
                for least in (0.1, math.nextafter(1e-9, 1.0)))),
            *named("a batch's times: the whole amounts are finite", times(10**9, (at("real", 1e9), {"take": 1.0, "put": 1e300})),
                   times(10**9, (at("real", end), {"take": 1e300, "put": 1e300})), times(10**9, (at("real", end), {"take": 1e300}))),
            *named("beside a take: as much as fits, a sliver above it elsewhere", fits(
                [(at("real", 4.0, of("real", 0.53), capacity=4.0), False, True), (at("real", 0.19000000000000006), True, False)],
                0.0, None, 0.19,
            )),
        ]

    @staticmethod
    def slivers_elsewhere() -> list[Case]:
        """As much as fits where what is left is too small at a place that does not bound it, at one of two that
        bound it alike, in either order, or where its most is too small."""
        named, at, of, fits = Examples.named, Examples.place, QuantityHolds.of_firing, Asked.as_much_as_fits
        half_full = at("real", 0.5, capacity=1.0), False, True
        wells = [(at("real", holds), True, False) for holds in (1.734723475976807e-17, 0.1 + 0.2 - 0.3)]
        cup, bowl = ((at("real", holds, of("real", out), capacity=0.5), False, True) for holds, out in ((0.49999999999999994, 0.156), (0.5, 0.15)))
        vat = at("real", 0.9999999999999999, of("real", 0.875), capacity=1.0), False, True
        spring, sea = (at("real", 0.12500000000000003), True, False), (at("real", 2.0**50), False, True)
        return [
            *named("as much as fits: too small at another place", *(fits([well, half_full], 0.0, None) for well in wells),
                   fits([half_full, wells[1]], 0.0, None), fits([wells[1], half_full], 1e-17, None),
                   fits([vat, spring, sea], 0.0, None, 0.125)),
            *named("as much as fits: too small at one of two that bound it alike", fits([cup, bowl], 0.0, None), fits([bowl, cup], 0.0, None)),
            *named("as much as fits: its most is too small", fits([(at("real", 1.0), True, False), half_full], 0.0, 1e-17)),
        ]

    @staticmethod
    def past_the_range() -> list[Case]:
        """A batch's times where its whole put, or its whole take, would be past the range: in whole numbers at a
        place whose range is all there, and beside a read in both kinds."""
        named, at, times = Examples.named, Examples.place, Asked.times
        end, top, deep = sys.float_info.max, 2**63 - 1, {"minimum": -(2**63)}
        return [
            *named("a batch's times: the whole amounts are of 64 bits",
                   times(1, (at("whole", 0, **deep), {"take": 2**61, "put": 2**62})),
                   *(times(limit, (at("whole", 0, **deep), {"take": 2**61, "put": 2**62})) for limit in (2, 3, 10**9)),
                   times(3, (at("whole", 0, **deep), {"take": 2**62 - 2, "put": 2**62 - 1})),
                   times(3, (at("whole", 0, **deep), {"take": 1, "put": top})),
                   times(3, (at("whole", 0, **deep), {"put": 2**62})),
                   times(3, (at("whole", top, **deep), {"take": 2**62})),
                   times(top, (at("whole", 0, **deep), {"take": 600, "put": 1000}))),
            *named("a batch's times: a take beside a read where the place spans the range",
                   times(10**9, (at("real", end, minimum=-end, capacity=end), {"take": 1e300, "read": 1.0})),
                   times(3, (at("whole", top, **deep, capacity=top), {"take": 2**62, "read": 1}))),
        ]

    @staticmethod
    def held_past_the_range() -> list[Case]:
        """The level of a place where what firings hold adds up to more than the range, each figure told as its end."""
        at, of, level = Examples.place, QuantityHolds.of_firing, Asked.level
        end, top, deep = sys.float_info.max, 2**63 - 1, {"minimum": -(2**63)}
        taken = of("real", 1e308)
        return Examples.named(
            "a level: what firings hold is past the range",
            level(at("whole", top, *[of("whole", 5 * 10**18)] * 2, **deep)),
            level(at("whole", -(2**63), *[of("whole", None, 5 * 10**18)] * 3, **deep, capacity=top)),
            level(at("real", 0.0, *QuantityHolds.as_a_set_leaves([taken]), taken, minimum=-end)),
        )

    @staticmethod
    def round(chooser: random.Random) -> Iterator[Case]:
        """A firing that takes from a full place, or one near full, and puts the room that leaves, or a step
        of a float more: whether the put fits, and the number it leaves where it does."""
        capacity = chooser.choice([0.4, 3.7, 1000.0, 1e6 * chooser.random()])
        limits = QuantityLimits(kind="real", capacity=capacity, absolute_tolerance=chooser.choice([0.0, 0.01 * capacity]))
        number = capacity - chooser.choice([0.0, math.ulp(capacity), 1e-10 * capacity])
        take = capacity * chooser.choice([0.0123, 0.1, 0.3])
        room = QuantityLevels.room(QuantityLevels.as_own_arcs_leave(QuantityLevels.standing(limits, number), take))
        yield Asked.put((limits, number, ()), room, take)
        yield Asked.put((limits, number, ()), math.nextafter(room, math.inf), take)
        yield Asked.land(limits, number, QuantityHolds.of_firing("real", take, room), room)


class StepsPastTheRange:
    """Functions that give the cases where a step of the reckoning of a real figure passes the range, at its
    upper end and at its lower one: the figure is worked out on halves and cut at its end alone."""

    @staticmethod
    def every() -> list[Case]:
        named, at, of, end = Examples.named, Examples.place, QuantityHolds.of_firing, sys.float_info.max
        deep: dict[str, Any] = {"minimum": -end}
        full: dict[str, Any] = {**deep, "capacity": end}
        taken, coming = of("real", 1e308), of("real", None, 9e307)
        earlier = QuantityHolds.as_a_set_leaves([taken])[0]
        drawn = at("real", end, taken, taken, **full)  # two takes of it add up to more than the range
        low = at("real", -1e308, coming, minimum=-1e308, capacity=1e308)  # its room passes it on the way
        filling = at("real", -end, coming, coming, **full)  # and here what is coming adds up to more
        between = at("real", 0.0, earlier, taken, **full)  # and here what is out, but not what is in the number
        spent = at("real", 0.0, QuantityHolds.as_a_set_leaves([of("real", 5e307)])[0], of("real", None, 5e307), **{**deep, "capacity": 1e308})
        level, fits = Asked.level, Asked.as_much_as_fits
        return [
            *named("a step past the range: the level", *(level(place) for place in (drawn, low, filling, between)),
                   level(at("real", -5e299, of("real", None, 5e307), minimum=-1e300, capacity=end)),
                   level(at("real", -end, **full)), level(at("real", -1e308, of("real", 1e307), of("real", None, 1.7e308), **full)),
                   level(at("real", end, taken, of("real", 1e308, None, 1e307), **full)),
                   level(at("real", end, of("real", 1.7e308), of("real", 1.7e308), **full)),
                   level(at("real", 1e308, *[of("real", 9e307, 1.7e308)] * 3, **full))),
            *named("a step past the range: the level as own arcs leave it", level(drawn, 1e307, 2e307, 1e306), level(low, None, 5e307),
                   level(at("real", 0.0, of("real", 9e307), **full), 8e307, 1.7e308), level(between, 7e307, None),
                   level(at("real", -end, of("real", None, 1e308), **full), None, 1e308)),
            *named("a step past the range: a take", Asked.take(drawn, 1.5e308), Asked.take(drawn, 1.7e308), Asked.take(between, 7e307),
                   Asked.take(at("real", end, taken, of("real", 1e308, None, 1e307), **full), 1e307, 5e306)),
            *named("a step past the range: a put", Asked.put(low, 1e308), Asked.put(low, 1.2e308), Asked.put(filling, 1.7e308),
                   Asked.put(between, 7e307), Asked.put(between, 9e307)),
            *named("a step past the range: a put beside a take", Asked.put(spent, 1.5e308, 1.5e308), Asked.put(spent, 1.6e308, 1.5e308),
                   Asked.put(low, 1.2e308, None, 2e307), Asked.put(between, 1.7e308, 1e308), Asked.put(between, 1.79e308, 9e307)),
            *named("a step past the range: a read, a survey and an inhibitor",
                   *(asks(place, 5e307) for asks in (Asked.read, Asked.inhibitor) for place in (
                       at("real", end, *[of("real", 5e307)] * 2, earlier, **full), drawn)),
                   Asked.survey(drawn, -3e307), Asked.survey(drawn, -1e307), Asked.survey(drawn, -3e307, 1e307, 1e306)),
            *named("a step past the range: as much as fits", fits([(drawn, True, False)], 0.0, None), fits([(low, False, True)], 0.0, None),
                   fits([(drawn, True, False), (low, False, True)], 1e308, None), fits([(between, False, True)], 0.0, None, 5e307)),
            *named("a step past the range: a batch's times", Asked.times(100, (drawn, {"take": 1e307})), Asked.times(100, (low, {"put": 1e307})),
                   Asked.times(100, (between, {"take": 1e306, "put": 2e306}))),
            *named("a step past the range: a set", *(Asked.write("set", place, value) for place, value in (
                       (drawn, -1e308), (drawn, 0.0), (drawn, -end), (filling, -1e308), (filling, 0.0), (between, -5e307), (between, 0.0))),
                   *(Asked.write("set", at("real", -1e308, earlier, earlier, minimum=-end, capacity=capacity), value)
                     for capacity, value in ((1e307, -1e308), (1e308, -1e308), (1e308, -9.99999999e307), (end, end)))),
            *named("a step past the range: an amount added or removed", Asked.write("add", low, 1e308), Asked.write("add", low, 1.2e308),
                   Asked.write("add", between, 5e307), Asked.write("add", filling, 1.7e308), Asked.write("remove", drawn, 1.5e308),
                   Asked.write("remove", drawn, 1.7e308)),
            *named("a step past the range: a save", *(
                Asked.save(at("real", number, earlier, earlier, minimum=-end)) for number in (-end, -1e308, 0.0))),
            *named("a step past the range: by hand", *(Asked.level_by_hand("real", **figures) for figures in (
                {"amount": -1e308, "coming": 9e307, "minimum": -1e308, "capacity": 1e308},
                {"amount": -end, "out": end, **full}, {"amount": -end, "out": end, **full, "room": 1e308},
                {"amount": 0.0, "out": end, **full, "room": 1.0}, {"amount": -end, "coming": end, **full, "room": 1e308},
                {"amount": -end, **deep, "capacity": 0.0, "out": 1e308, "room": 9e307},
                {"amount": -1e308, "out": 1e308, **full, "room": 1e308},
            ))),
        ]


class ByHand:
    """Functions that give the cases of a level made by hand."""

    @staticmethod
    def every() -> list[Case]:
        named, by_hand = Examples.named, Asked.level_by_hand
        low, top, largest = -(2**63), 2**63 - 1, sys.float_info.max
        syrup = {"amount": 1.5, "minimum": 0.5, "capacity": 2.0, "absolute_tolerance": 0.01}
        shelf = {"amount": 3, "out": 1, "coming": 2, "minimum": 1, "capacity": 8, "available": 1, "room": 2, "reading": 2}
        keg = {name: float(figure) for name, figure in shelf.items()}
        return [
            *named("by hand: only what is present", by_hand("whole", amount=3), by_hand("real", amount=1.5),
                   by_hand("whole", amount=-3), by_hand("real", amount=-1.5)),
            *named("by hand: a syrup tank", by_hand("real", **syrup),
                   by_hand("real", **syrup, out=0.0, coming=0.0, available=1.0, room=0.5)),
            *named("by hand: every figure stated, then each left out alone", *(
                by_hand(kind, **{name: figure for name, figure in {**figures, **changed}.items() if name != left_out})
                for kind, figures in (("whole", shelf), ("real", keg)) for left_out, changed in (
                    (None, {}), ("available", {}), ("room", {}), ("out", {"room": figures["amount"]}),
                    ("coming", {"room": figures["minimum"] + figures["amount"]}), ("minimum", {}),
                    ("reading", {"available": figures["coming"]})))),
            *named("by hand: worked out as 0", by_hand("whole", amount=2, minimum=5, capacity=9),
                   by_hand("whole", amount=4, coming=4, capacity=5), by_hand("real", amount=0.5, reading=0.75),
                   by_hand("real", amount=0.9 - 0.3, out=0.3, capacity=0.9)),
            *named("by hand: below 0", by_hand("whole", amount=-20, out=3, coming=1, minimum=-30, capacity=-10),
                   by_hand("whole", amount=100, minimum=-500), by_hand("whole", amount=100, minimum=-500, reading=0),
                   by_hand("real", amount=-2.0, minimum=-2.5, capacity=-1.0)),
            *named("by hand: the order of the room", by_hand("real", amount=0.1, out=0.2, coming=0.3, capacity=0.9),
                   by_hand("real", amount=0.1, out=0.1, coming=0.1, capacity=0.5)),
            *named("by hand: the ends of the range", by_hand("whole", amount=top, minimum=low),
                   by_hand("whole", amount=low, minimum=low, capacity=top),
                   by_hand("whole", amount=low, out=top, minimum=low, capacity=top),
                   by_hand("whole", amount=low, out=top, minimum=low, capacity=top, room=0),
                   by_hand("whole", amount=0, coming=top, capacity=top),
                   by_hand("real", amount=largest, minimum=-largest),
                   by_hand("real", amount=-largest, minimum=-largest, capacity=largest)),
            *ByHand.refused(),
        ]

    @staticmethod
    def refused() -> list[Case]:
        named, by_hand = Examples.named, Asked.level_by_hand
        top, nan, inf = 2**63 - 1, math.nan, math.inf
        return [
            *named("by hand: one reason", by_hand("whole", amount=3, minimum=1, available=3),
                   by_hand("whole", amount=3, minimum=1, reading=2, available=2),
                   by_hand("whole", amount=3, capacity=5, room=1), by_hand("real", amount=1.5, capacity=2.0, room=0.25),
                   by_hand("whole", amount=3, room=1), by_hand("whole", amount=3, coming=1),
                   by_hand("whole", amount=4, out=2, capacity=5), by_hand("whole", amount=-10, capacity=-5),
                   by_hand("real", amount=1.0, absolute_tolerance=0.0), by_hand("real", amount=1.0, absolute_tolerance=-0.5),
                   by_hand("real", amount=1.0, capacity=2.0, absolute_tolerance=1.0),
                   by_hand("whole", amount=-(2**63), out=top - 1, minimum=-(2**63), capacity=top, room=5)),
            *named("by hand: every reason, in order", by_hand("whole", amount=6, minimum=7, capacity=5),
                   by_hand("whole", amount=3, coming=1, minimum=1, available=3, room=1),
                   by_hand("whole", amount=6, capacity=5, room=1),
                   by_hand("real", amount=6.0, coming=-1.0, minimum=4.0, capacity=5.0, available=4.0, room=9.0,
                           absolute_tolerance=1.0),
                   by_hand("real", amount=1.5, out=-1.0, minimum=nan, available=-2.0, room=-0.5, reading=inf,
                           absolute_tolerance=-0.5)),
            *named("by hand: a figure refused for itself judges no other",
                   by_hand("whole", amount=6, out=-1, capacity=5), by_hand("whole", amount=6, out=-1, capacity=5, room=1),
                   by_hand("whole", amount=4, out=-1, capacity=5, room=1), by_hand("whole", amount=1, coming=-1, room=1),
                   by_hand("whole", amount=1, coming=-1, capacity=5, room=1), by_hand("whole", amount=1, available=-1),
                   by_hand("whole", amount=1, capacity=5, room=-1), by_hand("whole", amount=1, room=-1),
                   by_hand("whole", amount=1, reading=-1, available=9),
                   by_hand("real", amount=nan, capacity=5.0, available=1.0, room=1.0),
                   by_hand("real", amount=nan, minimum=7.0, capacity=5.0),
                   by_hand("real", amount=1.0, minimum=inf, capacity=5.0, absolute_tolerance=4.0, available=9.0),
                   by_hand("real", amount=1.0, minimum=-inf, capacity=5.0, absolute_tolerance=0.0),
                   by_hand("real", amount=1.0, coming=1.0, capacity=nan, room=1.0, absolute_tolerance=4.0)),
            *named("by hand: a reason that follows from one told", by_hand("whole", amount=6, out=1, capacity=5),
                   by_hand("real", amount=1.0, minimum=7.0, capacity=5.0, absolute_tolerance=0.5),
                   by_hand("real", amount=1.0, minimum=7.0, capacity=5.0, absolute_tolerance=0.0)),
        ]

    @staticmethod
    def drawn(chooser: random.Random, kind: Any) -> Case:
        """A level with what is present and half of the other figures drawn, seldom below 0
        where none may be, so that most have a reason or two."""
        figures = {"amount": Drawn.number(chooser, kind, -1)}
        names = ["out", "coming", "minimum", "capacity", "available", "room", "reading"]
        for name in names + ["absolute_tolerance"] * (kind == "real"):
            if chooser.random() < 0.5:
                figures[name] = Drawn.number(chooser, kind, -1)
        return Asked.level_by_hand(kind, **figures)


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
        first = [*Examples.every(), *drawn]
        chooser = random.Random(SEED + 1)
        drawn = [case for _ in range(12) for case in Tolerances.round(chooser)]
        chooser = random.Random(SEED + 2)
        by_hand = [ByHand.drawn(chooser, kind) for _ in range(15) for kind in ("real", "whole")]
        chooser = random.Random(SEED + 3)
        later = [*Later.every(), *(case for _ in range(8) for case in Later.round(chooser))]
        chooser = random.Random(SEED + 4)
        larger = [*Larger.every(), *(case for _ in range(4) for case in Larger.round(chooser))]
        chooser = random.Random(SEED + 5)
        beyond = [*Beyond.every(), *(case for _ in range(4) for case in Beyond.round(chooser))]
        chooser = random.Random(SEED + 6)
        leaves = [
            *Leaves.every(), *(case for _ in range(4) for case in Leaves.round(chooser)), *Leaves.bounded_elsewhere(), *Leaves.slivers(),
            *Leaves.slivers_elsewhere(), *Leaves.past_the_range(), *Leaves.held_past_the_range(),
            *StepsPastTheRange.every(),
        ]
        return [
            *first, *Tolerances.every(), *drawn, *WithinTolerance.every(), *ByHand.every(), *by_hand, *later, *larger, *beyond,
            *leaves,
        ]

    @staticmethod
    def text() -> str:
        """The file: one case to a line, so that a change shows which case it changed."""
        lines = ",\n".join(json.dumps(case, allow_nan=False) for case in Vectors.cases())
        return f'{{"seed": {SEED}, "cases": [\n{lines}\n]}}\n'


if __name__ == "__main__":
    VECTORS.write_text(Vectors.text(), encoding="utf-8", newline="\n")
