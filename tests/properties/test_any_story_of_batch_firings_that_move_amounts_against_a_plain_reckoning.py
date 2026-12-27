"""Any story of batch firings and single ones at one quantitative place, against a plain reckoning
that tries each number of times: a batch firing does its transition the most times that fit, with
the tokens there are, and moves that many times each amount at once; the number is what landed work
and writes come to, and at rest it never passes a limit. Also where the place is a port, and
transitions of its own net and of the net around act there."""

import asyncio
from typing import Any, Optional

import pytest
from hypothesis import given, strategies as st

from petritype import (
    Arcs, NestedNets, NetOperations, Place, Port, QuantitativePlace, SubnetPlace, Transition, TransitionStatuses,
)

pytestmark = pytest.mark.property

# Transition by transition: what one time takes, puts and reads, 0 for no such arc; the least of its
# survey and the amount of its inhibitor arc, None for no such arc; whether each time takes a token;
# and the least and the most of its batch, None for one that does not fire in batches.
MOVES = st.lists(st.tuples(
    st.integers(0, 4), st.integers(0, 4), st.integers(0, 6), st.none() | st.integers(-9, 9), st.none() | st.integers(1, 20),
    st.booleans(), st.none() | st.tuples(st.integers(1, 3), st.none() | st.integers(3, 6)),
), min_size=1, max_size=3)
ACTS = st.lists(
    st.tuples(st.sampled_from(["reserve", "reserve", "reserve", "land", "cancel", "add", "order"]), st.integers(0, 20)), max_size=14,
)


@given(st.sampled_from(["whole", "real"]), st.integers(-20, 5), st.none() | st.integers(9, 30), st.integers(-20, 25), MOVES, ACTS)
def test_any_story_is_that_of_a_plain_reckoning(kind, minimum, span, start, moves, acts):
    asyncio.run(story(kind, minimum, span, start, moves, acts))


@given(st.sampled_from(["whole", "real"]), st.integers(-20, 5), st.none() | st.integers(9, 30), st.integers(-20, 25), MOVES, ACTS,
       st.lists(st.booleans(), min_size=3, max_size=3))
def test_any_story_at_a_port_is_that_of_one_place_for_both_nets(kind, minimum, span, start, moves, acts, around):
    asyncio.run(story(kind, minimum, span, start, moves, acts, around))


def most_times(present: int, held: int, reading: int, orders: int, minimum: int, capacity: Optional[int], move: tuple) -> int:
    """The most times ``move`` may be done as one firing, each number of times tried, 0 for none;
    ``held`` is the room firings under way keep and what they took."""
    take, put, read, at_least, full, token, bounds = move
    least, most = bounds or (1, 1)
    if full is not None and present >= full or (read and present < read):
        return 0

    def fits(times: int) -> bool:
        left = present - times * take
        return (
            (not take or left >= max(minimum, read or minimum, reading)) and (at_least is None or left - read >= at_least)
            and (not put or capacity is None or left + held + times * put <= capacity)
            and (not token or times <= orders)
        )

    return max((times for times in range(least, (400 if most is None else most) + 1) if fits(times)), default=0)


async def story(kind: Any, minimum: int, span: Optional[int], start: int, moves: list, acts: list,
                around: Any = None) -> None:
    """``around``, given, says of each transition whether it is one of the net around, where the
    place is a port of the net inside, which that net's firings on the port hold still."""
    def number(units: int) -> Any:
        return units if kind == "whole" else units / 8  # exact in a float

    capacity = None if span is None else minimum + span
    kept = []
    for move in moves:
        take, put, read, at_least, full, token, bounds = move
        least = bounds[0] if bounds else 1
        if not (take or token) or (capacity is not None and (
            read > capacity or least * take + read + max(at_least or 0, 0) > capacity
            or max(least * take, least * put) > capacity - minimum
        )):
            continue  # what no firing could do, and a batch that counts nothing, is refused as the net is built
        kept.append(move)
    present, orders, waiting = start if capacity is None else min(start, capacity), 6, {}

    def pump(**_: Any) -> None:
        return None

    def ship(order: list[str], **_: Any) -> None:
        return None

    sides = [around is not None and around[at] for at in range(len(kept))]

    def transition(at: int, vat: Any) -> Transition:
        take, put, read, at_least, full, token, bounds = kept[at]
        return Transition(
            f"T{at}", ship if token else pump, inline=True, waits_for_launch=True, auto_concurrency=3,
            inputs=[
                *([Arcs.take("take", vat, amount=number(take))] if take else []),
                *([Arcs.read("read", vat, amount=number(read))] if read else []),
                *([Arcs.read("rest", vat, amount="all", at_least=number(at_least))] if at_least is not None else []),
                *([Arcs.inhibit("full", vat, amount=number(full))] if full is not None else []),
                *([Arcs.take("order", "Orders", list_of=1)] if token else []),
            ],
            outputs=[Arcs.output("put", vat, amount=number(put))] if put else [],
            **({} if bounds is None else {"batch_at_least": bounds[0], "batch_at_most": bounds[1]}),
        )

    inner = NetOperations.build([
        QuantitativePlace("Vat", kind, number(present), minimum=number(minimum), port=True,
                          capacity=None if capacity is None else number(capacity)),
        Place("Orders", str, ["order"] * orders),
        *(transition(at, "Vat") for at, outside in enumerate(sides) if not outside),
    ], exposed=True, record_events=True)
    outer = NetOperations.build([
        SubnetPlace("Cellar", inner), Place("Orders", str, ["order"] * orders),
        *(transition(at, Port("Cellar", "Vat")) for at, outside in enumerate(sides) if outside),
    ], exposed=True, record_events=True)
    nets, stocks = [outer if outside else inner for outside in sides], [orders, orders]
    holds = [outside and any((move[0], move[1], move[2], move[3] is not None)) for outside, move in zip(sides, kept)]

    def held() -> bool:
        """Whether a firing of the net around holds the net inside still."""
        return any(holds[each[3]] for each in waiting.values())

    def times_now(at: int, present: int, orders: int, under_way: list) -> int:
        held = sum(max(took, put) for took, put, *_ in under_way)
        reading = max((read for _took, _put, read, *_ in under_way), default=0)
        return most_times(present, held, reading or -10**9, orders, minimum, capacity, kept[at])

    for act, which in acts:
        if act == "reserve" and kept:
            at = which % len(kept)
            net, (take, put, read, *_rest, token, bounds) = nets[at], kept[at]
            running = [each for each in waiting.values() if each[3] == at]
            times = times_now(at, present, stocks[sides[at]], list(waiting.values())) if len(running) < 3 else 0
            status = TransitionStatuses.of(net, f"T{at}").enabling
            assert bool(times) == (status.enabling_degree > 0)
            if not times or (held() and not sides[at]):
                continue
            net.drain_events()
            firing = await NetOperations.fire(net, f"T{at}")
            [reserved] = net.drain_events()
            assert reserved.times == (times if bounds else None)
            assert [each.amount for each in reserved.amounts] == [
                *([number(times * take)] if take else []), *([number(read)] if read else []), *([number(times * put)] if put else []),
            ]
            waiting[int(sides[at]), firing.id] = times * take, times * put, read, at, times * token
            present -= times * take
            stocks[sides[at]] -= times * token
        elif act in ("land", "cancel") and waiting:
            free = [key for key in sorted(waiting) if key[0] or not held()]
            key = free[which % len(free)]
            took, put, _read, at, tokens = waiting.pop(key)
            if act == "cancel":
                await NetOperations.cancel(nets[at], firing=key[1])
                present += took
                stocks[sides[at]] += tokens
            else:
                assert (await NetOperations.launch(nets[at], firing=key[1])).outcome.landed
                present += put
        elif act == "add" and not held() and (
            capacity is None or present + sum(max(each[:2]) for each in waiting.values()) + which + 1 <= capacity
        ):
            NestedNets.add_amount(inner, "Vat", number(which + 1))
            present += which + 1
        elif act == "order":
            NestedNets.put(outer, "Orders", ["order"])
            stocks[1] += 1
        level = NestedNets.level(inner, "Vat")
        assert NestedNets.level(outer, Port("Cellar", "Vat")) == level
        out = sum(each[0] for each in waiting.values())
        coming = sum(max(each[1] - each[0], 0) for each in waiting.values())
        assert (level.amount, level.out) == (number(present), number(out))
        assert level.coming == (0 if capacity is None else number(coming))
        assert inner.export_marking()["Vat"] == number(present + out)
        for at, (take, put, read, *_rest, token, _bounds) in enumerate(kept):
            ahead, left, stock, degree = list(waiting.values()), present, stocks[sides[at]], 0
            while sum(1 for each in ahead if each[3] == at) < 3:
                times = times_now(at, left, stock, ahead)
                if not times:
                    break
                ahead.append((times * take, times * put, read, at, times * token))
                left, stock, degree = left - times * take, stock - times * token, degree + 1
            assert TransitionStatuses.of(nets[at], f"T{at}").enabling.enabling_degree == degree


@given(st.floats(0.05, 1.0), st.floats(0.05, 1.0), st.none() | st.floats(1e-9, 1e-3), st.integers(1, 3))
def test_a_batch_of_real_amounts_never_passes_a_limit_and_fits_no_more_times(take, put, tolerance, least):
    asyncio.run(at_rest(take, put, tolerance, least))


async def at_rest(take: float, put: float, tolerance: Optional[float], least: int) -> None:
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 4.2, minimum=0.1, absolute_tolerance=tolerance),
        QuantitativePlace("Tank", "real", 0.3, capacity=5.1, absolute_tolerance=tolerance),
        Transition("Pour", None, batch_at_least=least, inputs=[Arcs.take("take", "Vat", amount=take)],
                   outputs=[Arcs.output("put", "Tank", amount=put)]),
    ], record_events=True)
    available, room, near = 4.2 - 0.1, 5.1 - 0.3, tolerance or 0.0
    times = max(n for n in range(200) if n * take - available <= near and n * put - room <= near)
    if times < least:
        assert not TransitionStatuses.of(net, "Pour").enabling.enabled
        return
    await NetOperations.fire(net, "Pour")
    assert net.drain_events()[0].times == times
    vat, tank = NestedNets.level(net, "Vat").amount, NestedNets.level(net, "Tank").amount
    assert 0.1 <= vat and tank <= 5.1
    assert abs(vat - (4.2 - times * take)) <= near + 1e-12 and abs(tank - (0.3 + times * put)) <= near + 1e-12


@given(st.sampled_from([0.1, 0.2, 0.3, 0.7]), st.sampled_from([0.1, 0.2, 0.3]), st.integers(1, 9), st.integers(1, 2),
       st.sampled_from([0.9, 2.1, 2.3, 4.7]))
def test_where_rounding_lets_more_times_fit_and_not_fewer_the_degree_is_the_firings_that_start(take, put, orders, least, full):
    asyncio.run(stirred(take, put, orders, least, full))


async def stirred(take: float, put: float, orders: int, least: int, full: float) -> None:
    def stir(order: list[str], **_: Any) -> None:
        return None

    if least * max(take, put) > full:
        return
    net = NetOperations.build([
        QuantitativePlace("Mix", "real", full, capacity=full), Place("Orders", str, ["order"] * orders),
        Transition("Stir", stir, inline=True, waits_for_launch=True, auto_concurrency=9, batch_at_least=least,
                   inputs=[Arcs.take("order", "Orders", list_of=1), Arcs.take("old", "Mix", amount=take)],
                   outputs=[Arcs.output("new", "Mix", amount=put)]),
    ], record_events=True)
    degree = TransitionStatuses.of(net, "Stir").enabling.enabling_degree
    started = []
    while TransitionStatuses.of(net, "Stir").enabling.enabling_degree:
        net.drain_events()
        started.append((await NetOperations.fire(net, "Stir")).id)
        [reserved] = net.drain_events()
        assert reserved.times == len(reserved.tokens) >= least
        assert NestedNets.level(net, "Mix").amount >= 0
    assert len(started) == degree
    for firing in started:
        assert (await NetOperations.launch(net, firing=firing)).outcome.landed
        assert 0 <= NestedNets.level(net, "Mix").amount <= full
