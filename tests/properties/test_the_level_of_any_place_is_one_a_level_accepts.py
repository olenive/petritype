"""The level the library hands is not checked as it is made, so this holds it to the check a
hand-made level meets (``Level``): whatever fitted at a quantitative place, over the whole
range of its kind, and at a place of tokens, whatever its firings hold there, its figures
agree; and what is available and the room, left out, are worked out as the library does."""

import asyncio
from collections.abc import Iterator
from typing import Any, NamedTuple, Optional

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from petritype import (
    Arcs, BindingFunctions, Candidates, Firing, Level, Net, NetOperations, NotEnabledError, Place, Port, Results,
    SubnetPlace, Transition, TransitionStatuses,
)
from petritype.core.quantities import (
    QuantityHold, QuantityHolds, QuantityJudging, QuantityKinds, QuantityLevels, QuantityLimits, QuantityNumbers,
    QuantityStanding, QuantityWrites,
)

pytestmark = pytest.mark.property


def assert_accepted(level: Any) -> None:
    """The check takes the level's figures, and what it makes of them is that level."""
    made = Level[float] if isinstance(level.amount, float) else Level
    figures = level.model_dump()
    checked = made(**figures)
    assert checked == level and type(checked) is type(level) and repr(checked) == repr(level)
    for unset in (False, True):
        assert checked.model_dump_json(exclude_unset=unset) == level.model_dump_json(exclude_unset=unset)
    worked_out = made(**{name: figure for name, figure in figures.items() if name not in ("available", "room")})
    assert repr(worked_out.available) == repr(level.available)
    kind = "real" if made is Level[float] else "whole"
    past = QuantityKinds.highest(kind) in (level.out, level.coming) or kind == "real" and level.amount == QuantityKinds.lowest(kind)
    if not past:  # the end of the range stands for more
        assert repr(worked_out) == repr(level)


def assert_standing_accepted(standing: QuantityStanding) -> None:
    assert_accepted(QuantityLevels.level(standing))


def numbers(kind: Any) -> st.SearchStrategy[Any]:
    """Numbers of ``kind``: near 0, in tenths for a real, or anywhere in its range."""
    lowest, highest = QuantityKinds.lowest(kind), QuantityKinds.highest(kind)
    if kind == "whole":
        return st.integers(-30, 30) | st.integers(lowest, highest) | st.sampled_from([lowest, highest])
    tenths = st.integers(-30, 30).map(lambda n: n / 10)
    return (tenths | st.floats(lowest, highest) | st.sampled_from([lowest, highest])).map(lambda n: n + 0.0)


@example(None, "whole")
@given(st.data(), st.sampled_from(["whole", "real"]))
def test_the_level_of_a_place_whose_firings_fitted_is_one_a_level_accepts(data: Any, kind: Any):
    """Up to 12 acts at one place: firings launched, landed and failed, and sets. The level
    is looked at after each, and as the fixed amounts of a transition that asks leave it."""
    if data is None:  # two takes that come to more than the range holds
        low, high = QuantityKinds.lowest(kind), QuantityKinds.highest(kind)
        holds = [QuantityHolds.of_firing(kind, take=high), QuantityHolds.of_firing(kind, take=5)]
        assert_standing_accepted(QuantityLevels.standing(QuantityLimits(kind=kind, minimum=low, capacity=high), high, holds))
        return
    minimum, number, capacity = sorted(data.draw(numbers(kind)) for _ in range(3))
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=data.draw(st.sampled_from([capacity, None])))
    firings: list[tuple[QuantityHold, Any]] = []

    def some_of(figure: Any) -> Any:
        quarters = data.draw(st.integers(0, 4))
        return (figure * quarters // 4 if kind == "whole" else figure * (quarters / 4)) or None

    for _ in range(data.draw(st.integers(1, 12))):
        held = [hold for hold, _ in firings]
        standing = QuantityLevels.standing(limits, number, held)
        act = data.draw(st.sampled_from(["launch", "launch", "launch", "land", "fail", "set"]))
        if act == "launch":
            read = some_of(QuantityLevels.available(standing))
            take = some_of(QuantityLevels.available(QuantityLevels.as_own_arcs_leave(standing, read=read)))
            left = QuantityLevels.as_own_arcs_leave(standing, take=take)
            put = some_of(QuantityLevels.room(left))
            if (take is None or not QuantityJudging.take(standing, take, read)) and (
                put is None or not QuantityJudging.put(standing, put, take)
            ):
                assert_standing_accepted(QuantityLevels.as_own_arcs_leave(standing, take, put, read))
                firings.append((QuantityHolds.of_firing(kind, take, put, read), put))
        elif act in ("land", "fail") and firings:
            hold, put = firings.pop(data.draw(st.integers(0, len(firings) - 1)))
            number = (
                QuantityNumbers.landed(limits, number, hold, put) if act == "land"
                else QuantityNumbers.failed(limits, number, hold)
            )
        elif act == "set":
            write = QuantityWrites.set_to(limits, number, held, data.draw(numbers(kind)))
            if write.number is not None:
                number = write.number
                firings = list(zip(QuantityHolds.as_a_set_leaves(held), [put for _, put in firings]))
        assert_standing_accepted(QuantityLevels.standing(limits, number, [hold for hold, _ in firings]))


class Count(NamedTuple):
    """What a plain count says a place of tokens has: present, out and coming."""

    present: int
    out: int = 0
    coming: int = 0


# What each firing that is reserved takes and puts: the place, how many, the place, how many.
RESERVED = {"Move": ("Stock", 2, "Box", 1), "Back": ("Box", 1, "Box", 2), "Fill": ("Box", 1, "Stock", 2)}


@st.composite
def depots(draw: Any) -> dict[str, Any]:
    tokens = {name: draw(st.integers(0, 6)) for name in ("Stock", "Box")}
    return {
        "tokens": tokens, "ports": draw(st.booleans()), "chosen": draw(st.integers(0, 2)),
        "capacity": {name: draw(st.none() | st.integers(max(count, 3), 12)) for name, count in tokens.items()},
        "acts": draw(st.lists(st.sampled_from([*RESERVED, *RESERVED, "Put", "launch", "cancel"]), max_size=8)),
        "minimum": draw(st.integers(0, 1)),
    }


def depot(shape: dict[str, Any], handed: list[tuple[Level, Level, Level]]) -> Net:
    """Stock and Box, of the net itself or ports of a subnet, whose tokens ``RESERVED`` move,
    and ``Put``, whose binding function keeps what it is handed: one token of Stock is the
    engine's to pick, and 2 go into Box."""
    def choose(xs: Candidates[int], box: Level, tray: Level) -> dict[str, list[int]]:
        handed.append((xs.level, box, tray))
        return {"xs": list(xs)[:min(shape["chosen"], xs.level.available)]}

    def put(first: int, xs: list[int]) -> Results:
        return Results(box=[first, first], tray=xs)

    def key(name: str) -> Any:
        return Port("Depot", name) if shape["ports"] else name

    def reserved(name: str) -> Transition:
        taken, takes, into, puts = RESERVED[name]

        def move(xs: list[int]) -> list[int]:
            return [0] * puts

        return Transition(
            name, move, inline=True, waits_for_launch=True, auto_concurrency=9,
            inputs=[Arcs.take("xs", key(taken), list_of=takes)], outputs=[Arcs.output("ys", key(into), count=puts)],
        )

    places = [
        Place(name, int, [0] * count, minimum=shape["minimum"], capacity=shape["capacity"][name], port=shape["ports"])
        for name, count in shape["tokens"].items()
    ]
    return NetOperations.build([
        *([SubnetPlace("Depot", NetOperations.build(places))] if shape["ports"] else places), Place("Tray", int),
        *(reserved(name) for name in RESERVED),
        Transition("Put", put, inline=True, auto_concurrency=3, binding_function=BindingFunctions.function(choose),
                   inputs=[Arcs.take("first", key("Stock")), Arcs.take("xs", key("Stock"), list_of="all")],
                   outputs=[Arcs.output("box", key("Box"), count=2), Arcs.output("tray", "Tray", at_most="any")]),
    ])


def counted(shape: dict[str, Any], present: dict[str, int], under_way: list[Firing]) -> Iterator[tuple[Count, ...]]:
    """What ``Put`` may be handed now, by a plain count of the tokens and of the firings
    reserved: for its next firing, and for each further one its enabling degree counts."""
    out, coming = dict.fromkeys(present, 0), dict.fromkeys(present, 0)
    for firing in under_way:
        taken, takes, into, puts = RESERVED[firing.transition]
        out[taken] += takes
        coming[into] += max(puts - (takes if taken == into else 0), 0)
    stock, left = present["Stock"], present["Stock"]
    while left:
        yield tuple(
            count if name == "Tray" or shape["capacity"][name] is not None else count._replace(coming=0)
            for name, count in (
                ("Stock", Count(left - 1, out["Stock"] + stock - left, coming["Stock"])),
                ("Box", Count(present["Box"], out["Box"], coming["Box"] + 2)), ("Tray", Count(present["Tray"])),
            )
        )
        left -= 1 + min(shape["chosen"], max(left - 1 - shape["minimum"], 0))
        coming["Box"] += 2


@given(depots())
def test_the_level_of_a_place_of_tokens_is_the_one_counted_and_one_a_level_accepts(shape: dict[str, Any]):
    """Firings are reserved, launched and cancelled, and ``Put`` fires. After each, every
    level its binding function is handed is held to a plain count and to the check."""
    handed: list[tuple[Level, Level, Level]] = []
    net = depot(shape, handed)
    held = net.subnet("Depot") if shape["ports"] else net
    under_way: list[Firing] = []

    async def act(name: str) -> None:
        if name in ("launch", "cancel"):
            if under_way:
                does = NetOperations.launch if name == "launch" else NetOperations.cancel
                await does(net, firing=under_way.pop(0).id)
            return
        try:
            firing: Optional[Firing] = await NetOperations.fire(net, name)
        except NotEnabledError:
            return
        if name in RESERVED:
            assert firing is not None
            under_way.append(firing)

    async def go() -> None:
        for name in [None, *shape["acts"]]:
            if name is not None:
                await act(name)
            handed.clear()
            assert not TransitionStatuses.of_net(net)["Put"].binding_failed
            present = {place: len((net if place == "Tray" else held).place(place).tokens) for place in ("Stock", "Box", "Tray")}
            expected = list(counted(shape, present, under_way))
            for levels in handed:
                assert tuple(Count(level.amount, level.out, level.coming) for level in levels) in expected
                assert [(level.minimum, level.capacity) for level in levels] == [
                    (shape["minimum"], shape["capacity"]["Stock"]), (shape["minimum"], shape["capacity"]["Box"]), (0, None),
                ]
                for level in levels:
                    assert level.reading is None and level.absolute_tolerance is None
                    assert_accepted(level)

    asyncio.run(go())
