"""Why a transition is not enabled, where the key ``quiescent`` of a token is false on account of a
function that failed in a net the token carries (``rules/nets-inside-nets.md`` 24): the status, a fire
by name and the wire name the failure."""

from typing import Any

import pytest

from petritype import (
    Arcs, FailureInside, Filters, Guards, Key, NestedNets, Net, NetOperations, PathStep, Place, Port, SubnetPlace, Transition,
    TransitionStatuses, petri_net,
)
from petritype.core.net_components import NotEnabledError
from scrapped_cars import QUIESCENT, Counted, Yard, drain, external
from tests.test_runner_owner import Harness, result

BROKEN = ValueError("the clock on the wall is broken")
WORDS = (
    "firing 'Crush' by name is refused: transition 'Crush' is not enabled: no binding; key 'quiescent' of token {token} at {place} "
    "is false because transition 'Drain oil' in its net could not be judged: ValueError: the clock on the wall is broken"
)


def broken(*more: Any) -> Net:
    return Yard.car(1, drain, *more, guard=Guards.function(Counted(BROKEN), name="looks at the clock"))


def deeper(net: Net, depth: int) -> Net:
    for _ in range(depth):
        net = Yard.trailer_in(net)
    return net


def crush(car: Net) -> int:
    return 1


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1, 2])
async def test_why_a_transition_is_not_enabled_names_a_failure_inside(depth: int):
    yard = Yard.yard(deeper(broken(), depth))
    status = TransitionStatuses.of(yard, "Crush")
    told = status.failure_inside
    assert told == FailureInside(
        key="quiescent", place="Cars", token=1, path=(PathStep("Cars", 1, ""), *[PathStep("Hitch", 1, "")] * depth), transition="Drain oil", error=BROKEN,
    )
    assert TransitionStatuses.of_net(yard)["Crush"].failure_inside == told
    assert not status.enabling_failed and status.waiting_for_work_inside is None and status.held_back is None
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(yard, "Crush")
    assert str(refused.value) == WORDS.format(token=1, place="place 'Cars'")
    assert refused.value.failure_inside == told and refused.value.__cause__ is BROKEN


@pytest.mark.asyncio
async def test_a_failure_is_named_only_where_it_alone_keeps_the_key_false():
    radio = (Place("Radio", int, [1]), Transition(
        "Remove radio", drain, inline=True, inputs=[Arcs.take("oil", "Radio")], outputs=[Arcs.output("drained", "Drained")],
    ))
    enabled_beside = Yard.yard(broken(*radio))
    at_work = Yard.yard(broken(Place("Spare", int, [1]), Transition(
        "Mend", drain, inline=True, waits_for_launch=True, inputs=[Arcs.take("oil", "Spare")], outputs=[Arcs.output("drained", "Drained")],
    )))
    await NetOperations.fire(at_work.place("Cars").tokens[0], "Mend")
    enabled_in_the_next = Yard.yard(Yard.trailer_in(broken(), Yard.car(1)))
    for yard in (enabled_beside, at_work, enabled_in_the_next):
        assert Yard.quiescent(yard) == [False]
        assert TransitionStatuses.of(yard, "Crush").failure_inside is None
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(yard, "Crush")
        assert str(refused.value).endswith("is not enabled: no binding") and refused.value.__cause__ is None


@pytest.mark.parametrize(("filter", "named"), [
    (QUIESCENT, 2),
    (Filters.all_of(Filters.function(lambda car: car.params["old"], name="old"), QUIESCENT), 3),
    (Filters.all_of(QUIESCENT, Filters.function(lambda car: False, name="never")), 2),
    (Filters.all_of(Filters.equal("quiescent", False), Filters.function(lambda car: False, name="never")), None),
    (Filters.present("quiescent"), None),
], ids=["the first token", "the first that comes to the key", "the key first", "another part refuses", "nothing reads it"])
def test_the_failure_named_is_that_of_the_first_token_the_key_refused(filter: Any, named: Any):
    """The oldest car has work and no failure. The next two are broken, and the last of them is old."""
    cars = [Yard.car(1, params={"old": True}), *(
        Yard.car(1, params={"old": old}, guard=Guards.function(Counted(BROKEN), name="looks at the clock")) for old in (False, True)
    )]
    yard = Yard.yard(*cars, filter=filter, guard=Guards.function(lambda car: False, name="refuses"))
    failure = TransitionStatuses.of(yard, "Crush").failure_inside
    assert (None if failure is None else failure.token) == named


@pytest.mark.parametrize(("least", "named"), [(0, False), (1, True)])
def test_an_arc_that_needs_no_token_names_no_failure(least: int, named: bool):
    """The guard of ``Tow all`` refuses. Its arc on the cars keeps it waiting only where it must take one."""
    def tow(cars: list[Net], hook: int) -> int:
        return hook

    yard = Yard.yard(broken(), more=(Place("Hooks", int, [1]), Transition(
        "Tow all", tow, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
        inputs=[Arcs.take("cars", "Cars", list_of="all", at_least=least, filter=QUIESCENT), Arcs.take("hook", "Hooks")],
        guard=Guards.function(lambda cars, hook: False, name="refuses"),
    )))
    status = TransitionStatuses.of(yard, "Tow all")
    assert not status.enabling.enabled and (status.failure_inside is not None) is named


def shredder(cars: list[Net], arc: Any, **declared: Any) -> Net:
    """A yard in which ``Shred`` takes cars along ``arc``, and a permit, of which there is none."""
    return Yard.yard(*cars, more=(Place("Permits", int), Transition(
        "Shred", declared.pop("function"), inline=True, inputs=[arc, Arcs.take("permit", "Permits", list_of=1 if "batch" in declared else None)], outputs=[Arcs.output("scrap", "Scrap")],
        **declared,
    )))


def shred_one(car: Net, permit: int) -> int:
    return permit


def shred_all(car: list[Net], permit: int) -> int:
    return permit


def shred_in_batches(car: list[Net], permit: list[int]) -> list[int]:
    return permit


def look_in_batches(car: Net, permit: list[int]) -> list[int]:
    return permit


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", ["first", "last"])
@pytest.mark.parametrize(("needs", "function", "arc", "declared"), [
    (1, shred_one, {}, {}),
    (2, shred_all, {"list_of": 2}, {}),
    (1, shred_all, {"list_of": "all", "at_least": 1}, {}),
    (2, shred_all, {"list_of": "all", "at_least": 2}, {}),
    (2, shred_in_batches, {"list_of": 1}, {"batch": True, "batch_at_least": 2}),
    (1, look_in_batches, {"does": Arcs.read}, {"batch": True, "batch_at_least": 2}),
], ids=["one", "two", "all, one at least", "all, two at least", "one, twice in a batch", "one read, twice in a batch"])
async def test_an_arc_that_found_its_tokens_names_no_failure_inside(needs: int, function: Any, arc: dict, declared: dict, failing: str):
    """The missing permit keeps ``Shred`` waiting where enough cars are quiescent, and the failure
    in the broken car as well where one is wanting. The search for a batch asks for the first
    time's car alone, and the filter is asked of the rest to name the failure."""
    for quiescent, named in ((needs, False), (needs - 1, True)):
        cars = [Yard.car(0) for _ in range(quiescent)]
        cars.insert(0 if failing == "first" else quiescent, broken())
        arcs = {key: value for key, value in arc.items() if key != "does"}
        yard = shredder(cars, arc.get("does", Arcs.take)("car", "Cars", filter=QUIESCENT, **arcs), function=function, **declared)
        if named and "batch" in declared:  # so that the search comes to the last car
            NestedNets.put(yard, "Permits", [1])
        told = TransitionStatuses.of(yard, "Shred").failure_inside
        assert (None if told is None else told.token) == ((1 if failing == "first" else quiescent + 1) if named else None)
        assert TransitionStatuses.of_net(yard)["Shred"].failure_inside == told
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(yard, "Shred")
        assert refused.value.failure_inside == told and refused.value.__cause__ is (BROKEN if named else None)
        assert str(refused.value).endswith("the clock on the wall is broken" if named else "is not enabled: no binding")


def of(owner: Any, oil: int = 0) -> Net:
    """A car of ``owner``, quiescent unless it has ``oil`` to drain."""
    return Yard.car(oil, params={"owner": owner})


def failing(owner: Any) -> Net:
    return Yard.car(1, params={"owner": owner}, guard=Guards.function(Counted(BROKEN), name="looks at the clock"))


OWNER = {"owner": Key(lambda car: car.params["owner"], kind=str)}
SLIP = {"owner": Key(lambda slip: slip, kind=str)}
EITHER_FIRST = pytest.mark.parametrize("cars_first", [False, True])


def crushes_for(slip: str, car: Net, permit: int) -> int:
    return permit


def crushes_in_batches(slip: list[str], car: list[Net], permit: list[int]) -> list[int]:
    return permit


def crushes_in_batches_for_one(slip: str, car: list[Net], permit: list[int]) -> list[int]:
    return permit


def crushing_for(
    slips: list[str], cars: list[Net], cars_first: bool, reads: bool = False, batch: bool = False, permits: int = 0,
) -> Net:
    """A yard whose ``Crush for`` takes a slip, or ``reads`` it, a car of the owner that the slip
    names, and a permit; twice at least in a ``batch``."""
    each = {"list_of": 1} if batch else {}
    slip = Arcs.read("slip", "Slips") if reads else Arcs.take("slip", "Slips", **each)
    arcs = [slip, Arcs.take("car", "Cars", filter=QUIESCENT, **each)]
    return Yard.yard(*cars, keys=OWNER, more=(
        Place("Slips", str, slips, keys=SLIP), Place("Permits", int, [1] * permits),
        Transition(
            "Crush for", crushes_for if not batch else crushes_in_batches_for_one if reads else crushes_in_batches, inline=True,
            guard=Guards.same_key(("slip", "owner"), ("car", "owner")),
            inputs=[*(reversed(arcs) if cars_first else arcs), Arcs.take("permit", "Permits", **each)],
            outputs=[Arcs.output("scrap", "Scrap")], **({"batch": True, "batch_at_least": 2} if batch else {}),
        ),
    ))


def car_named(yard: Net, transition: str = "Crush for") -> Any:
    """The position among the cars of the one whose failure the status of ``transition`` names."""
    status = TransitionStatuses.of(yard, transition)
    assert not status.enabling.enabled and not status.enabling_failed
    assert TransitionStatuses.of_net(yard)[transition].failure_inside == status.failure_inside
    return None if status.failure_inside is None else status.failure_inside.token - 1


@EITHER_FIRST
def test_an_arc_paired_by_a_key_names_the_failure_of_a_token_of_that_key(cars_first: bool):
    """The slip names Ann, whose car is broken. Ben has a quiescent car, which is of no use to
    ``Crush for``, and a broken one, of which nothing is said."""
    def named(*cars: Net) -> Any:
        return car_named(crushing_for(["Ann"], list(cars), cars_first))

    assert named(failing("Ann"), failing("Ben"), of("Ben")) == 0
    assert named(failing("Ben"), of("Ben"), failing("Ann")) == 2
    assert named(failing("Ben"), of("Ann", oil=1), failing("Ann"), of("Ben")) == 2, "Ann's other car has work left"


@EITHER_FIRST
def test_an_arc_paired_by_a_key_that_found_its_token_names_no_failure_inside(cars_first: bool):
    """Ann has a second car, which is quiescent, so that a permit alone is wanting. With a slip for
    each owner, a car of either is enough."""
    def named(slips: list[str], *cars: Net) -> Any:
        return car_named(crushing_for(slips, list(cars), cars_first))

    assert named(["Ann"], failing("Ann"), of("Ann"), of("Ben", oil=1)) is None
    assert named(["Ann", "Ben"], failing("Ann"), of("Ben")) is None
    assert named(["Ann"], failing("Ann"), of("Ben")) == 0
    if cars_first:  # with no slip, the arc on the cars is judged by itself
        assert named([], failing("Ann"), of("Ann")) is None
        assert named([], failing("Ann"), of("Ann", oil=1)) == 0


@EITHER_FIRST
def test_an_arc_paired_by_a_key_needs_a_token_for_each_time_of_a_batch_firing(cars_first: bool):
    """Each slip has found its car, though no owner has two. Where one has not, the failure in the
    car that it would take is named."""
    def named(slips: list[str], permits: int) -> Any:
        cars = [failing("Ann"), of("Ann"), of("Ben"), of("Cat")]
        return car_named(crushing_for(slips, cars, cars_first, batch=True, permits=permits))

    assert named(["Ann", "Ben"], 0) is None
    assert named(["Ann", "Ann"], 2) == 0


@EITHER_FIRST
def test_an_arc_paired_by_a_key_with_one_that_reads_needs_every_token_of_one_key(cars_first: bool):
    """One slip is read for all the times of a firing, so its cars are all of one owner. Ann is one
    quiescent car short, on account of the failure."""
    def named(permits: int, *cars: Net) -> Any:
        return car_named(crushing_for(["Ann", "Ben"], list(cars), cars_first, reads=True, batch=True, permits=permits))

    assert named(2, failing("Ann"), of("Ann"), of("Ben")) == 0
    assert named(0, failing("Ann"), of("Ann"), of("Ben"), of("Ann")) is None


def coupling(
    *cars: Net, filters: tuple[Any, Any] = (QUIESCENT, Filters.equal("quiescent", True)), back: Any = Arcs.take, hitches: int = 1,
) -> Net:
    """A yard in which ``Couple`` takes a front car and a ``back`` car along two arcs, and a hitch."""
    return Yard.yard(*cars, more=(Place("Hitches", int, [1] * hitches), Transition(
        "Couple", lambda front, back, hitch: hitch, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
        inputs=[Arcs.take("front", "Cars", filter=filters[0]), back("back", "Cars", filter=filters[1]), Arcs.take("hitch", "Hitches")],
    )))


def has_a_tank(tanks: int) -> Any:
    """A filter by a closure that captures ``tanks``: two made apart are not the same, and a net has
    each under a name of its own."""
    return Filters.all_of(QUIESCENT, Filters.function(lambda car: len(car.places) >= tanks, name=f"has {tanks} tanks"))


@pytest.mark.asyncio
@pytest.mark.parametrize("back", [Arcs.take, Arcs.read], ids=["takes", "reads"])
async def test_two_arcs_with_one_filter_at_one_place_name_the_failure_that_keeps_them_short(back: Any):
    """No token is given to two arcs, so ``Couple`` needs two quiescent cars. One car is broken."""
    one = has_a_tank(1)
    for filters in ((QUIESCENT, QUIESCENT), (QUIESCENT, Filters.equal("quiescent", True)), (one, one)):
        for cars, hitches, named in (
            ([broken(), Yard.car(0)], 1, 0), ([Yard.car(0), broken()], 1, 1), ([broken(), Yard.car(0), Yard.car(0)], 0, None),
        ):
            yard = coupling(*cars, filters=filters, back=back, hitches=hitches)
            assert car_named(yard, "Couple") == named
            with pytest.raises(NotEnabledError) as refused:
                await NetOperations.fire(yard, "Couple")
            assert refused.value.__cause__ is (None if named is None else BROKEN)
    for filters in ((has_a_tank(1), has_a_tank(2)), (QUIESCENT, Filters.not_equal("quiescent", False))):
        assert car_named(coupling(broken(), Yard.car(0), filters=filters, back=back), "Couple") is None, "each arc by itself"


def couples_the_rest(front: Net, back: list[Net], hitch: int) -> int:
    return hitch


def couples_in_batches(front: list[Net], back: list[Net], hitch: list[int]) -> list[int]:
    return hitch


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("quiescent", [0, 2, 3, 4])
def test_arcs_with_one_filter_at_one_place_need_the_sum_of_what_each_needs(batch: bool, quiescent: int):
    """One car and all the rest, two at least; or one along each arc of a batch firing, for two
    times at least."""
    named = quiescent < (4 if batch else 3)
    each = {"list_of": 1} if batch else {}
    rest = each or {"list_of": "all", "at_least": 2}
    yard = Yard.yard(broken(), *(Yard.car(0) for _ in range(quiescent)), more=(
        Place("Hitches", int, [1, 2] if named else []),
        Transition(
            "Couple", couples_in_batches if batch else couples_the_rest, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
            inputs=[Arcs.take("front", "Cars", filter=QUIESCENT, **each), Arcs.take("back", "Cars", filter=QUIESCENT, **rest),
                    Arcs.take("hitch", "Hitches", **each)],
            **({"batch": True, "batch_at_least": 2} if batch else {}),
        ),
    ))
    assert car_named(yard, "Couple") == (0 if named else None)


@pytest.mark.parametrize("by_a_slip", [False, True])
def test_two_paired_arcs_with_one_filter_at_one_place_need_two_tokens_of_one_key(by_a_slip: bool):
    """``Couple`` takes two cars of one owner. Its two arcs are paired with each other, or each with
    a slip. Ben's one quiescent car makes no pair."""
    def pair(one: str, other: str) -> Any:
        return Guards.same_key((one, "owner"), (other, "owner"))

    def named(*cars: Net) -> Any:
        return car_named(Yard.yard(*cars, keys=OWNER, more=(
            Place("Slips", str, ["Ann", "Ben"], keys=SLIP), Place("Hitches", int),
            Transition(
                "Couple", lambda slip, front, back, hitch: hitch, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
                inputs=[Arcs.take("slip", "Slips"), Arcs.take("front", "Cars", filter=QUIESCENT),
                        Arcs.take("back", "Cars", filter=QUIESCENT), Arcs.take("hitch", "Hitches")],
                guard=Guards.all_of(pair("slip", "front"), pair("slip", "back")) if by_a_slip else pair("front", "back"),
            ),
        )), "Couple")

    assert named(of("Ben"), failing("Ann"), of("Ann")) == 1
    assert named(of("Ben"), failing("Ann"), of("Ann"), of("Ann")) is None


@EITHER_FIRST
def test_two_arcs_paired_apart_with_one_filter_at_one_place_are_short_together(cars_first: bool):
    """Each of two arcs takes a car for a slip of its own place. Both slips name Ann."""
    def named(*cars: Net) -> Any:
        slips = [Arcs.take("one", "Slips"), Arcs.take("other", "More slips")]
        taken = [Arcs.take("front", "Cars", filter=QUIESCENT), Arcs.take("back", "Cars", filter=QUIESCENT)]
        return car_named(Yard.yard(*cars, keys=OWNER, more=(
            Place("Slips", str, ["Ann"], keys=SLIP), Place("More slips", str, ["Ann"], keys=SLIP), Place("Hitches", int),
            Transition(
                "Couple", lambda one, other, front, back, hitch: hitch, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
                inputs=[*(taken + slips if cars_first else slips + taken), Arcs.take("hitch", "Hitches")],
                guard=Guards.all_of(
                    Guards.same_key(("one", "owner"), ("front", "owner")), Guards.same_key(("other", "owner"), ("back", "owner")),
                ),
            ),
        )), "Couple")

    assert named(failing("Ann"), of("Ann")) == 0
    assert named(failing("Ann"), of("Ann"), of("Ann")) is None


@pytest.mark.parametrize("inhibitor", [False, True])
def test_an_arc_at_another_place_or_an_inhibitor_arc_adds_nothing_to_what_an_arc_needs(inhibitor: bool):
    yard = Yard.yard(broken(), Yard.car(0), more=(
        Place("Street", Net, [Yard.car(0)], nested=True), Place("Hitches", int),
        Transition(
            "Couple", lambda car, other, hitch: hitch, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
            inputs=[Arcs.take("car", "Cars", filter=QUIESCENT), Arcs.take("other", "Street", filter=QUIESCENT),
                    Arcs.take("hitch", "Hitches"), *([Arcs.inhibit("full", "Cars", count=2, filter=QUIESCENT)] if inhibitor else [])],
        ),
    ))
    assert car_named(yard, "Couple") is None


class NoAnswer(Exception):
    """What a designer's filter raises."""


@pytest.mark.asyncio
@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", [True, False])
@pytest.mark.parametrize("batch", [True, False], ids=["a batch short of cars", "a closed inhibitor arc"])
async def test_a_filter_that_fails_of_a_further_car_names_no_failure_inside(batch: bool, fails: bool):
    """No search came to the last car, and whether the broken car 1 is the reason turns on it. The
    filter is asked of it once, and where it fails, nothing is named and nothing is raised."""
    cars = [broken(), *([Yard.car(0)] if batch else []), Yard.car(0, params={"last": True})]
    asked: list[bool] = []

    def has_a_tank(car: Net) -> bool:
        asked.append(car.params.get("last", False))
        if asked[-1] and fails:
            raise NoAnswer()
        return not asked[-1]

    filters = [Filters.function(has_a_tank, name="has a tank"), QUIESCENT if batch else WORK_LEFT]
    if batch:
        yard = shredder(cars, Arcs.take("car", "Cars", list_of=1, filter=Filters.all_of(*filters)), function=shred_in_batches,
                        batch=True, batch_at_least=2)
    else:
        yard = closing(*cars, filter=Filters.all_of(*filters))
    name = "Shred" if batch else "Close yard"
    status = TransitionStatuses.of(yard, name)
    assert not status.enabling.enabled and not status.enabling_failed and (status.failure_inside is None) is fails
    assert asked == [False, *([False] if batch else []), True]
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(yard, name)
    assert (refused.value.failure_inside is None) is fails


WORK_LEFT = Filters.equal("quiescent", False)


def closing(*cars: Net, count: int = 1, filter: Any = WORK_LEFT, keys: int = 1) -> Net:
    """A yard in which ``Close yard`` waits until fewer than ``count`` cars have work left."""
    return Yard.yard(*cars, more=(Place("Keys", int, [1] * keys), Transition(
        "Close yard", lambda key: key, inline=True, outputs=[Arcs.output("scrap", "Scrap")],
        inputs=[Arcs.take("key", "Keys"), Arcs.inhibit("work left", "Cars", count=count, filter=filter)],
    )))


CARS = {"broken": broken, "idle": lambda: Yard.car(0), "at work": lambda: Yard.car(1)}


@pytest.mark.asyncio
@pytest.mark.parametrize(("count", "cars", "named"), [
    (1, ["broken"], 1),
    (1, ["idle", "broken", "broken"], 2),
    (1, ["broken", "at work"], None),
    (1, ["at work", "broken"], None),
    (2, ["broken", "broken"], 1),
    (2, ["at work", "broken"], 2),
    (2, ["broken", "idle", "at work"], 1),
    (2, ["broken", "at work", "at work"], None),
    (2, ["at work", "broken", "at work"], None),
])
async def test_an_inhibitor_arc_that_a_failure_inside_closes_names_it(count: int, cars: list[str], named: Any):
    """Each car whose key is false counts. ``None``: the cars with real work close the arc anyway."""
    yard = closing(*[CARS[each]() for each in cars], count=count)
    status = TransitionStatuses.of(yard, "Close yard")
    told = status.failure_inside
    assert not status.enabling.enabled and not status.enabling_failed
    assert told == (None if named is None else FailureInside(
        key="quiescent", place="Cars", token=named, path=(PathStep("Cars", named, ""),), transition="Drain oil", error=BROKEN,
    ))
    assert TransitionStatuses.of_net(yard)["Close yard"].failure_inside == told
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(yard, "Close yard")
    assert refused.value.failure_inside == told and refused.value.__cause__ is (None if named is None else BROKEN)
    assert str(refused.value) == (
        "firing 'Close yard' by name is refused: transition 'Close yard' is not enabled: no binding" if named is None
        else WORDS.format(token=named, place="place 'Cars'").replace("Crush", "Close yard")
    )


def test_an_inhibitor_arc_that_is_met_names_no_failure_inside():
    """One broken car is fewer than two: the arc is met, and only a token at ``Keys`` is wanting."""
    yard = closing(broken(), count=2)
    assert TransitionStatuses.of(yard, "Close yard").enabling.enabled
    yard = closing(broken(), count=2, keys=0)
    status = TransitionStatuses.of(yard, "Close yard")
    assert not status.enabling.enabled and status.failure_inside is None


@pytest.mark.counts_calls
@pytest.mark.parametrize(("cars", "named", "asks"), [
    ([broken, "old"], None, 2), ([broken, "old broken"], 2, 2), (["old broken", broken], 1, 2), (["old broken", "old"], None, 2),
    (["old broken", CARS["at work"]], 1, 2), (["old broken", "old", "old"], None, 2),
])
def test_an_inhibitor_arc_with_a_further_filter_names_the_failure_of_a_car_that_it_counts(cars: list, named: Any, asks: int):
    """The filter counts old cars with work left. The designer's part is asked of the cars after
    the one that closed the arc too, once each, until one with real work closes it."""
    asked: list[Net] = []

    def is_old(car: Net) -> bool:
        asked.append(car)
        return car.params.get("old", False)

    old = {
        "old": lambda: Yard.car(1, params={"old": True}),
        "old broken": lambda: Yard.car(1, params={"old": True}, guard=Guards.function(Counted(BROKEN), name="looks at the clock")),
    }
    yard = closing(*[old[each]() if isinstance(each, str) else each() for each in cars], filter=Filters.all_of(Filters.function(is_old, name="old"), WORK_LEFT))
    status = TransitionStatuses.of(yard, "Close yard")
    told = status.failure_inside
    assert not status.enabling.enabled and (None if told is None else told.token) == named
    assert len(asked) == asks


@petri_net(name="open yard")
def open_yard() -> Net:
    return closing(broken())


@pytest.mark.asyncio
async def test_the_wire_names_a_failure_inside_that_closes_an_inhibitor_arc():
    harness = Harness(open_yard)
    await harness.loaded("open yard")
    state = result(await harness.send("get_state"))
    [car] = state["marking"]["places"]["Cars"]["tokens"][0]["nets"]
    assert state["transitions"]["Close yard"]["failure_inside"] == {
        "key": "quiescent", "place": "Cars", "token": "1", "path": [{"place": "Cars", "token": "1", "net": ""}], "nested_id": car["nested_id"],
        "transition": "Drain oil", "error_type": "ValueError", "message": "the clock on the wall is broken",
    }
    [refused] = await harness.send("fire", {"transition": "Close yard"})
    assert refused["error"]["code"] == "not_enabled"
    assert refused["error"]["message"].endswith(WORDS.format(token=1, place="place 'Cars'").split("; ")[1])


def test_the_failure_told_is_that_of_the_piece_of_work():
    guard = Counted(BROKEN)
    yard = Yard.yard(Yard.car(1, guard=Guards.function(guard, name="looks at the clock")))
    assert TransitionStatuses.of(yard, "Crush").failure_inside.error is BROKEN
    guard.says = other = ValueError("the clock has stopped")
    assert TransitionStatuses.of(yard, "Crush").failure_inside.error is other
    guard.says = True
    status = TransitionStatuses.of(yard, "Crush")
    assert status.failure_inside is None and not status.enabling.enabled


@petri_net(name="broken yard")
def broken_yard() -> Net:
    lot = NetOperations.build([Place("Bay", Net, [broken()], nested=True, port=True)], exposed=True)
    return Yard.yard(Yard.trailer_in(broken()), crush=crush, more=(SubnetPlace("Garage", lot), Transition(
        "Crush in the bay", lambda car: 1, inline=True, inputs=[Arcs.take("car", Port("Garage", "Bay"), filter=QUIESCENT)],
        outputs=[Arcs.output("scrap", "Scrap")],
    )))


@pytest.mark.asyncio
async def test_the_wire_names_a_failure_inside():
    harness = Harness(broken_yard)
    await harness.loaded("broken yard")
    state = result(await harness.send("get_state"))
    [hitched] = state["marking"]["places"]["Cars"]["tokens"][0]["nets"]
    down = [{"place": "Cars", "token": "1", "net": ""}]
    inside = result(await harness.send("get_state", {"path": down}))
    [car] = inside["marking"]["places"]["Hitch"]["tokens"][0]["nets"]
    assert hitched["nested_id"] != car["nested_id"]
    error = {"transition": "Drain oil", "error_type": "ValueError", "message": "the clock on the wall is broken"}
    assert state["transitions"]["Crush"]["failure_inside"] == {
        "key": "quiescent", "place": "Cars", "token": "1", "path": [*down, {"place": "Hitch", "token": "1", "net": ""}], "nested_id": car["nested_id"], **error,
    }
    [bay] = state["marking"]["places"]["Garage"]["ports"]["Bay"]["tokens"][0]["nets"]
    told = state["transitions"]["Crush in the bay"]["failure_inside"]
    assert told == {
        "key": "quiescent", "place": "Garage", "port": "Bay", "token": "1", "path": [{"place": "Garage"}, {"place": "Bay", "token": "1", "net": ""}],
        "nested_id": bay["nested_id"], **error,
    }
    assert list(told) == ["key", "place", "port", "token", "path", "nested_id", "transition", "error_type", "message"]
    [refused] = await harness.send("fire", {"transition": "Crush"})
    assert refused["error"]["code"] == "not_enabled"
    assert refused["error"]["message"].endswith(WORDS.format(token=1, place="place 'Cars'").split("; ")[1])


GUARD = Counted()


@petri_net(name="clock yard")
def clock_yard() -> Net:
    """``Wind`` changes the yard, and nothing in the car."""
    return Yard.yard(Yard.car(1, **external(GUARD)), crush=crush, autonomous=False, more=(
        Place("Shed", Net, [Yard.car(1, **external(GUARD))], nested=True),
        Place("Key", int, [1, 1]),
        Transition("Wind", drain, inline=True, inputs=[Arcs.take("oil", "Key")], outputs=[Arcs.output("scrap", "Scrap")]),
        Transition("Sell", lambda car: 1, inline=True, inputs=[Arcs.take("car", "Shed", filter=QUIESCENT)],
                   outputs=[Arcs.output("scrap", "Scrap")]),
    ))


@pytest.mark.asyncio
async def test_an_enabled_line_tells_that_a_failure_came_and_went():
    GUARD.says = True
    harness = Harness(clock_yard)
    await harness.loaded("clock yard")
    result(await harness.send("get_state"))

    async def told() -> Any:
        lines = await harness.send("fire", {"transition": "Wind"})
        [entry] = [line["params"]["transitions"]["Sell"] for line in lines
                   if line.get("method") == "enabled" and "Sell" in line["params"]["transitions"]]
        return entry

    GUARD.says = BROKEN
    assert (await told())["failure_inside"]["message"] == "the clock on the wall is broken"
    GUARD.says = True
    assert "failure_inside" not in await told()
