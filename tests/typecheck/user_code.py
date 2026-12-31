"""Code a user writes against the public API, as the README teaches it, which a
type checker must accept.

``just typecheck`` (pyright, in CI) checks this file in pyright's standard mode,
and checks none of the library's own code: it is the promise that ``py.typed``
makes, that a program written this way type-checks in its author's editor. A
change to the public API that makes a checker reject such code fails here; a
use the README gains belongs here too.

It is checked, not run: pytest does not collect it, and the wheel does not hold
it. It is valid code all the same, and ``python tests/typecheck/user_code.py``
runs it.

``Net.place_named`` returns ``None`` for a name the net does not
have, so this code narrows the place before it reads its tokens.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal, Optional, Union, assert_type

from pydantic import BaseModel

from petritype import (
    FailureInside,
    AbandonedFunction,
    DeadlinePassedError,
    AbandonedFunctions,
    ArcToken,
    Arcs,
    BeingReadError,
    BelowMinimumError,
    BeyondReachError,
    BindingFunction,
    BindingFunctions,
    Candidates,
    CarrierBusyError,
    Clock,
    ClockNotSimulatedError,
    CommandRefused,
    CompletionCriterion,
    Counts,
    DueFirstError,
    Enabling,
    EnablingDegrees,
    EncapsulatedNetError,
    EndReason,
    ExternalState,
    FiringCounts,
    FiringInfo,
    Firing,
    FiringInFlight,
    FiringOutcome,
    FiringReserved,
    FunctionStillRunningError,
    FreeTokenWaiting,
    Guard,
    Guards,
    HeldBackBy,
    HeldByFiringError,
    Holder,
    HorizonForRunsInside,
    InFlightSummary,
    InputArc,
    Key,
    InFlightError,
    KeptAnswerError,
    KeyFailedError,
    LaterFailure,
    LaunchWaiting,
    Level,
    ManualTime,
    LaunchedToken,
    LongestFiring,
    IncompleteSaveError,
    MalformedSaveError,
    Mutated,
    OutputArc,
    Net,
    NetCheck,
    NetInTwoPlacesError,
    NetHeldError,
    NetJson,
    NetOperations,
    NoSuchTokenError,
    NotDueError,
    NotEnabledError,
    NotReservedError,
    Observation,
    Observer,
    ExecutionMode,
    OutrankedError,
    Outranker,
    PassOn,
    Placement,
    PlacementFunction,
    Placements,
    Priorities,
    Selectors,
    ThreadLimits,
    Timing,
    Timings,
    Transition,
    WaitedFor,
    Place,
    PlaceFullError,
    PlaceStyle,
    ParamNotSerializableError,
    ParamTypeMismatchError,
    PetritypeError,
    RealTime,
    Reach,
    ReadOnlyConstants,
    ReadOnlyParams,
    ReadOnlyTokens,
    ReachWithoutMostError,
    ReadOnlyError,
    RemovalBeyondReachError,
    RemovedAlreadyError,
    Results,
    RunContext,
    RunSummary,
    Runner,
    Shared,
    SubnetHeldError,
    SubnetNotSavedError,
    SubnetPlace,
    SwitchWaiting,
    Templates,
    ThreadLimit,
    ThreadUnavailableError,
    ThreadWaiting,
    TokensBeingReadError,
    TooFewTokensError,
    TooManyFiringsError,
    TransitionFailedError,
    TransitionStatus,
    TransitionStatuses,
    TypeMismatchError,
    UndeclaredReachError,
    UnknownTransitionError,
    WaitingForThreadError,
    ClockWaiting,
    HeldWaiting,
    Waiting,
    WaitingHolder,
    WaitingToken,
    petri_net,
    WorkInside,
)
from petritype.core.events import Added, Event, Landed, Launched, PathStep, Reserved
from petritype.core.filters import Filter, Filters, Parameter
from petritype.core.keys import Match, Query
from petritype.core.nested import NestedNets, Port
from petritype.runtime import (
    Cancel, ControlSpec, Extend, Fire, Launch, Remove, Replace, SetParam, SetTokens, SwitchOff, SwitchOn,
)


# --- The quickstart, by position and by keyword ----------------------------------------------


def double(x: int) -> int:
    return x * 2


def quickstart() -> Net:
    return NetOperations.build([
        Place("Input", int, [1, 2, 3]),
        Transition("Double", double, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("doubled", "Output")]),
        Place("Output", int),
    ])


def quickstart_by_keyword() -> Net:
    return NetOperations.build([
        Place(name="Input", type=int, tokens=[1, 2, 3]),
        Transition(
            name="Double", function=double,
            inputs=[Arcs.take(name="x", place="Input")],
            outputs=[Arcs.output(name="doubled", place="Output")],
        ),
        Place(name="Output", type=int),
    ], expect_acyclic=True)


def tokens_of(net: Net, name: str) -> Sequence[Any]:
    """The tokens of a place, narrowed: ``place_named`` may return ``None``, and a
    subnet place holds no tokens of its own. Read-only: a ``ReadOnlyTokens``."""
    place = net.place_named(name)
    if not isinstance(place, Place):
        raise KeyError(name)
    return place.tokens


async def fire_until_rest(net: Net) -> int:
    """The quickstart's loop: fire the net's choice and wait for it, until nothing fires."""
    fired = 0
    while await NetOperations.fire(net, wait=True):
        fired += 1
    return fired


async def run_the_quickstart() -> None:
    NetCheck.assert_acyclic(quickstart())
    NetCheck.assert_no_source_transitions(quickstart())
    net = quickstart()
    fired = await fire_until_rest(net)
    assert fired == 3
    output = net.place_named("Output")
    assert output is not None
    assert output.tokens == [2, 4, 6]
    assert tokens_of(net, "Output") == [2, 4, 6]
    assert net.place("Output").tokens == [2, 4, 6]  # the lookup that raises for a name the net lacks

    net = await Runner.run_to_completion(RunContext(quickstart_by_keyword()))
    assert tokens_of(net, "Output") == [2, 4, 6]

    # Launch, then land: the calls return at launch, and wait or catch_up lands.
    net = quickstart()
    firing: Optional[Firing] = await NetOperations.fire(net, "Double", threads=2)
    assert firing is not None
    await NetOperations.until_returned(net)  # woken by the transition function's return, landing nothing
    step: list[Firing] = await NetOperations.step(net, threads=2)
    outcomes: list[Optional[FiringOutcome]] = await NetOperations.wait(net, [firing, *step])
    outcome = outcomes[0]
    assert outcome is not None  # only a firing reserved, which no wait waits on, has none
    landed: bool = outcome.landed
    produced: tuple[ArcToken, ...] = outcome.produced
    caught_up: list[Firing] = await NetOperations.catch_up(net)
    # What a reader that joins now draws: the firings in flight, what they hold, what outranks.
    for flying in NetOperations.firings_in_flight(net):
        assert_type(flying, FiringInFlight)
        tokens: tuple[LaunchedToken, ...] = flying.tokens
        values: tuple[object, ...] = flying.values
        print(flying.firing, flying.transition, flying.launched_at.isoformat(), [(t.arc, t.id, t.does) for t in tokens], values)
    holders: tuple[Holder, ...] = NetOperations.token_held_by(net, "Input", 1)
    held: tuple[Holder, ...] = NetOperations.net_held_by(net)
    double: TransitionStatus = TransitionStatuses.of(net, "Double")
    inside: WorkInside | None = double.waiting_for_work_inside
    waited_for: tuple[int | None, str] | None = None if inside is None else (inside.holder.firing, inside.holder.transition)
    lacking: WaitingToken | None = double.no_completion_criteria
    failed_inside: FailureInside | None = double.failure_inside
    judged = None if failed_inside is None else (failed_inside.key, failed_inside.transition, failed_inside.criterion)
    completed: bool | None = NetOperations.completed(net)
    goals: list[tuple[object, ...]] = [(each.place, each.at_least, each.at_most, each.filter) for each in net.completion_criteria]
    print(None if lacking is None else (lacking.place, lacking.id), judged, completed, goals)
    outranker: Optional[Outranker] = double.outranked_by
    failing: bool = double.priority_failed or double.enabling_failed
    print([(each.firing, each.transition, each.net.net_id) for each in (*holders, *held)], outranker, failing, waited_for)
    if outranker is not None:
        print(outranker.transition, outranker.priority, outranker.firing)
    summary: InFlightSummary = NetOperations.in_flight_summary(net)
    longest: Optional[LongestFiring] = summary.longest
    print(summary.in_flight, summary.abandoned, longest and (longest.firing, longest.launched_at, longest.path))
    abandoned: tuple[AbandonedFunction, ...] = AbandonedFunctions.of(net)
    print([(record.firing, record.kind, record.launched_at) for record in abandoned])
    cancelled: list[Firing] = await NetOperations.cancel_in_flight(net)
    print(firing.id, firing.transition, firing.path, firing.outcome, landed, produced, caught_up, cancelled)
    every: list[Firing] = await NetOperations.step(net, wait=True)
    for each in every:
        outcome = each.outcome
        if outcome is not None and not outcome.landed:
            print(outcome.kind, outcome.error)
    refusals: tuple[type[PetritypeError], ...] = (
        UnknownTransitionError, NetHeldError, NotEnabledError, TokensBeingReadError, CarrierBusyError,
        WaitingForThreadError,
    )
    try:
        await NetOperations.fire(net, "Double")
    except WaitingForThreadError as waiting:
        in_flight: dict[int, int] = waiting.in_flight
        print("waits for a thread:", waiting.limit, waiting.in_use, in_flight, waiting.refused)
    except FunctionStillRunningError as still:
        paths: tuple[Optional[tuple[PathStep, ...]], ...] = still.paths
        print("still running:", still.firings, paths)
    except ThreadUnavailableError as unavailable:
        path: Optional[tuple[PathStep, ...]] = unavailable.path
        print("no thread:", unavailable.transition, path)
    except refusals as refused:
        print("refused:", refused)


# --- Every input arc, keys and filters --------------------------------------------------------


class Courier(BaseModel):
    name: str
    parcels: int = 0


class Order(BaseModel):
    item: str
    courier: str


class Tally(BaseModel):
    loaded: int = 0


class Inspection(BaseModel):
    by: str
    courier: str


def courier_of(order: Order) -> str:
    return order.courier


def load(order: Order, courier: Courier, rate: float, tally: Tally, promotions: list[str]) -> Results:
    """Takes an order, the courier it names and the tally; reads the rate and surveys
    every promotion; and puts back the courier with one more parcel and the tally
    counted on, each a new token."""
    return Results(
        receipts=f"{order.item} on {courier.name} at {rate} with {len(promotions)} promotions",
        courier=courier.model_copy(update={"parcels": courier.parcels + 1}),
        tally=Tally(loaded=tally.loaded + 1),
    )


def dispatch(courier: Courier, waste: list[str]) -> Courier:
    """Takes the courier the filter keeps, and every piece of waste, none or more."""
    return courier


def inspect_courier(inspection: Inspection, courier: Courier) -> str:
    return f"{inspection.by}: {courier.name} carries {courier.parcels}"


def front_courier(ticket: str, courier: Courier) -> str:
    return f"{ticket}: {courier.name} is in front"


def roll_call(ticket: str, couriers: list[Courier]) -> str:
    return f"{ticket}: {len(couriers)} couriers"


def has_room(courier: Courier, most_parcels: int) -> bool:
    """A guard: its arguments name the input arc and the net parameter it asks for."""
    return courier.parcels < most_parcels


def order_pressure(order: Order, most_parcels: int) -> float:
    """A priority function: handed the order its arc takes and a parameter."""
    return float(len(order.item) - most_parcels)


def first_offered(offered: list[str], most_parcels: int) -> str:
    """A selector: handed the names of the transitions offered and a parameter."""
    return offered[0] if most_parcels else offered[-1]


def named_by(arc: str, key: str) -> Guard:
    """The courier whose ``name`` is the key ``key`` of the token of the input arc ``arc``."""
    return Guards.same_key((arc, key), ("courier", "name"))


@petri_net(name="depot", mode="batch", description="Orders loaded onto couriers, every input arc used once")
def depot() -> Net:
    return NetOperations.build([
        Place("Orders", Order, [Order(item="Lamp", courier="Ada"), Order(item="Book", courier="Ben")],
                      keys={"courier": courier_of}),
        Place("Couriers", Courier, [Courier(name="Ada"), Courier(name="Ben")], keys=("name",)),
        Place("Rate", float, [1.5]),
        Place("Tally", Tally, [Tally()]),
        Place("Promotions", str, ["Spring"]),
        Place("Waste", str, ["Box"]),
        Place("Inspections", Inspection, [Inspection(by="Audit", courier="Ben")], keys=["courier"]),
        Place("Tickets", str, ["Front", "Roll"]),
        Place("Receipts", str),
        Place("Reports", str),
        Place("On Road", Courier),
        Transition(
            "Load", load, guard=Guards.all_of(named_by("order", "courier"), Guards.function(has_room)),
            priority=Priorities.function(order_pressure),
            inputs=[
                Arcs.take("order", "Orders"),
                Arcs.take("courier", "Couriers"),
                Arcs.read("rate", "Rate"),
                Arcs.take("tally", "Tally"),
                Arcs.read("promotions", "Promotions", list_of="all"),
            ],
            outputs=[
                Arcs.output("receipts", "Receipts"), Arcs.output("courier", "Couriers"), Arcs.output("tally", "Tally"),
            ],
        ),
        Transition(
            "Dispatch", dispatch, group="Road", real_time_limit=30.0, auto_concurrency=2, per_thread=10,
            inputs=[
                Arcs.take("courier", "Couriers", filter=Filters.equal("name", "Ada")),
                Arcs.take("waste", "Waste", list_of="all"),
            ],
            outputs=[Arcs.output("on_road", "On Road")],
        ),
        Transition(
            "Inspect", inspect_courier, guard=named_by("inspection", "courier"),
            inputs=[
                Arcs.take("inspection", "Inspections"),
                Arcs.read("courier", "Couriers"),
            ],
            outputs=[Arcs.output("reports", "Reports")],
        ),
        Transition(
            "Front", front_courier,
            inputs=[Arcs.take("ticket", "Tickets"), Arcs.read("courier", "Couriers")],
            outputs=[Arcs.output("reports", "Reports")],
        ),
        Transition(
            "Roll Call", roll_call,
            inputs=[Arcs.take("ticket", "Tickets"), Arcs.read("couriers", "Couriers", list_of="all")],
            outputs=[Arcs.output("reports", "Reports")],
        ),
    ], params={"most_parcels": 3}, tie_break="round_robin", record_events=True,
        transition_selector=Selectors.function(first_offered))


def every_arc_by_keyword() -> list[object]:
    """Each arc constructor with all it takes, by keyword after its name and its
    place; the arc classes built by keyword, as the constructors build them; a
    transition built by keyword with its arcs; and a key declared outright."""
    inputs: list[InputArc] = [
        Arcs.take("unit", "Field", reaches=("Orders In",)),
        Arcs.take("courier", "Couriers", list_of=1, at_least=0, filter=Filters.one_of("name", ["Ada", "Ben"]), reaches=()),
        Arcs.take("waste", "Waste", list_of="all"),
        Arcs.take("orders", "Orders", list_of="all", at_least=1),
        Arcs.read("courier", Port("Level 1", "Lobby")),
        Arcs.read("courier", "Couriers", filter=Filters.equal("name", Parameter("favourite"))),
        Arcs.read("couriers", "Couriers", list_of="all", at_least=0),
        Arcs.take("unit", "Field", reaches=["Orders In", "Shots Out"]),
        Arcs.take("garage", "Garages", reaches=[
            "Log", Arcs.reach("Bays", passes_on="bus"), Arcs.reach("Seats", at_least=0, at_most=4),
            Arcs.reach("Hall", count=Arcs.as_many_as("bus")), Arcs.reach("Yard", at_least=1, at_most="any"),
            Arcs.reach("Pit", removes_at_most="any"), Arcs.reach("Driver", count=1, removes=1),
            Arcs.reach("Dock", at_most=2, removes_at_least=1, removes_at_most=3),
        ]),
        Arcs.take("pair", "Orders", list_of=2, filter=Filters.equal("courier", "Ada")),
        Arcs.read("first_three", "Couriers", list_of=3),
        Arcs.take("small", "Waste", list_of="all", at_least=2, filter=Filters.equal("kind", "small")),
        Arcs.take("crate", "Crates", cancels_reserved=True),
        Arcs.take("crates", "Crates", list_of="all", cancels_reserved=False),
        Arcs.read("ready", "Couriers", list_of="all", at_least=1, filter=Filters.equal("name", "Ada")),
        Arcs.inhibit("busy", "On Road"),
        Arcs.inhibit("crowd", Port("Level 1", "Lobby"), count=2, filter=Filters.equal("name", "Ada")),
        InputArc(name="tally", place="Tally", does="read", list_of=1, count=None, at_least=0, filter=None, reaches=(),
                 cancels_reserved=False),
        InputArc(name="closed", place="Closed", does="inhibit", list_of=None, count=1, at_least=0, filter=None,
                 reaches=()),
    ]
    assert_type(Arcs.weight(inputs[1]), Union[int, Literal["all"]])
    entry: Reach = Reach(place="Bays", count=None, at_least=0, at_most=2, passes_on=None)
    assert_type(Arcs.allows(entry, None), tuple[int, Optional[int]])
    assert_type(inputs[0].reaches, tuple[Reach, ...])
    assert_type(inputs[0].cancels_reserved, bool)
    outputs: list[OutputArc] = [
        Arcs.output("receipt", "Receipts"),
        Arcs.output("first", "Receipts"),
        OutputArc(name="report", place=Port("Level 1", "Lobby")),
    ]
    return [
        *inputs,
        *outputs,
        Transition(name="Load", function=load, kwargs=None, guard=Guards.function(has_room), priority=2.5,
                   group=None, inputs=inputs[:1], outputs=outputs[:1], inline=True),
        Place("Prices", Order, keys={"table": Key(lambda order: len(order.item), kind=int),
                                      "courier": Key(function=courier_of, kind=str)}),
    ]


def short_item(order: Order) -> bool:
    """A designer's filter of one token, named by its own name."""
    return len(order.item) < 5


def first_two(orders: list[Order]) -> list[Order]:
    """A filter over all the tokens, for an arc whose count is all."""
    return orders[:2]


def lettered(order: Order) -> Optional[str]:
    """A key that may be absent, as its return annotation says."""
    return order.item[0] if order.item else None


def every_filter() -> list[Filter]:
    """Each filter constructor, a net parameter named in place of a fixed value."""
    return [
        Filters.equal("courier", "Ada"),
        Filters.not_equal("courier", Parameter("favourite")),
        Filters.less_than("table", 3),
        Filters.nothing_in_flight_inside(),
        Filters.at_most("table", Parameter("tables")),
        Filters.greater_than("price", 2.5),
        Filters.at_least("price", 2),
        Filters.one_of("courier", ["Ada", "Ben"]),
        Filters.all_of(Filters.present("courier"), Filters.absent("note")),
        Filters.function(short_item),
        Filters.function(lambda order: True, name="every_order"),
        Filters.over_all(first_two),
    ]


def same_courier(order: Order, inspection: Inspection) -> bool:
    """A designer's guard across two input arcs."""
    return order.courier == inspection.courier


def every_guard() -> list[Guard]:
    """Each guard constructor: a designer's, named by its own name or by the name
    given; one that pairs two input arcs by a key of each; and all_of."""
    return [
        Guards.function(has_room),
        Guards.function(lambda courier: courier.parcels == 0, name="idle"),
        Guards.same_key(("order", "courier"), ("courier", "name")),
        Guards.all_of(Guards.function(same_courier), Guards.same_key(("inspection", "courier"), ("courier", "name"))),
    ]


def sweep(waste: list[str]) -> str:
    return f"{len(waste)} swept"


def fill_from_waste(waste: Candidates[str], receipts: Level, most_parcels: int) -> Optional[dict[str, list[str]]]:
    """A binding function: it decides the arc of all it asks for as ``Candidates``,
    handed the free tokens there, oldest first, with their place's level, and reads
    the level of an output arc's place and a parameter. Every argument carries its
    type hint."""
    room = receipts.room if receipts.room is not None else most_parcels
    chosen = list(waste)[:min(room, waste.level.available)]
    return {"waste": chosen} if chosen else None


def half_empty(tank: Level[float]) -> bool:
    """A guard's question of a real quantitative place: whether it holds less than half
    of its capacity, which a place without one never does."""
    return tank.capacity is not None and tank.amount < tank.capacity / 2


def levels_of_both_kinds() -> None:
    """Plain ``Level`` is ``Level[int]``, whose figures are ``int``; those of a
    ``Level[float]`` are ``float``."""
    shelf: Level[int] = Level(amount=1, out=0, coming=0, minimum=0, capacity=3, available=1, room=2)
    plain: Level = shelf
    assert_type(plain.amount, int)
    assert_type(plain.room, Optional[int])
    boxes = ["Box 1", "Box 2", "Box 3"]
    assert list(boxes)[:plain.room] == ["Box 1", "Box 2"]
    tank = Level[float](amount=0.5, out=0.0, coming=0.0, minimum=0.0, capacity=2.0, available=0.5, room=1.5)
    assert_type(tank.amount, float)
    assert_type(tank.room, Optional[float])
    assert_type(tank.reading, Optional[float])
    assert half_empty(tank)
    # What a checker refuses: a slice by a real, a level in reals as a plain one, and a
    # capacity used without asking whether there is one.
    try:
        print(list(boxes)[:tank.room])  # pyright: ignore[reportCallIssue, reportArgumentType]
    except TypeError as error:
        print("a list is sliced by whole numbers", error)
    plain = tank  # pyright: ignore[reportAssignmentType]
    assert tank.amount < tank.capacity / 2  # pyright: ignore[reportOptionalOperand]


def fill_within_the_arc_s_limits(waste: Candidates[str]) -> Optional[dict[str, Sequence[str]]]:
    """A binding function that reads the limits of the arc it decides."""
    assert_type(waste.at_least, int)
    assert_type(waste.at_most, Optional[int])
    if len(waste) < waste.at_least:
        return None
    return {"waste": waste[:waste.at_most]}


def every_binding_function() -> list[object]:
    """A binding function, named by its own name or by the name given, declared by
    keyword on a transition; and what it is handed."""
    made: BindingFunction = BindingFunctions.function(fill_from_waste)
    level = Level(amount=1, out=0, coming=0, minimum=0, capacity=None, available=1, room=None)
    handed: Candidates[str] = Candidates(["Box"], level)
    assert_type(handed[0], str)
    assert_type(handed.level, Level)
    assert_type(made.asks, tuple[str, ...])
    standard: list[BindingFunction] = [
        BindingFunctions.as_much_as_fits("waste"),
        BindingFunctions.cut_to_limits(fill_from_waste),
        BindingFunctions.declaration_order(),
        BindingFunctions.declaration_order("waste", "spill"),
        BindingFunctions.even_shares("waste"),
    ]
    assert_type(standard[0].call, Optional[Callable[..., Any]])
    # A standard one's members, as the wire lists them, and the arcs it decides.
    assert_type(standard[1].arc, Optional[str])
    assert_type(standard[1].cuts, Optional[str])
    try:
        BindingFunctions.as_much_as_fits("waste", most=4)  # pyright: ignore[reportArgumentType]
    except TypeError as error:
        print("the limits are declared on the arc", error)
    assert_type(standard[3].arcs, tuple[str, ...])
    assert fill_within_the_arc_s_limits(Candidates(["Box"], level, at_least=1, at_most=2)) is not None
    sweeping = Transition(
        "Sweep", sweep, binding_function=made,
        inputs=[Arcs.take("waste", "Waste", list_of="all", at_least=1, at_most=Parameter("most_parcels"))], outputs=[Arcs.output("receipts", "Receipts")],
    )
    assert_type(BindingFunctions.arcs_of(sweeping), tuple[str, ...])
    return [
        BindingFunctions.function(fill_from_waste, name="fill"),
        handed,
        sweeping,
        *[
            Transition(
                "Sweep", sweep, binding_function=each,
                inputs=[Arcs.take("waste", "Waste", list_of="all")], outputs=[Arcs.output("receipts", "Receipts")],
            )
            for each in standard
        ],
    ]


def keys_that_may_be_absent() -> list[Place]:
    return [
        Place("Orders", Order, keys={"letter": lettered, "courier": Key(courier_of, kind=str, optional=True)}),
        Place("Couriers", Courier, keys=("name",)),
    ]


async def query_the_depot() -> None:
    net = await Runner.run_to_completion(RunContext(depot()))
    matches: list[Match] = Query.matches(net, Filters.equal("courier", "Ada"))
    for match in matches:
        print(match.place, match.token_id, match.keys, match.token)
    print(Query.matches(net, Filters.equal("name", "Ben"), places=["Couriers", "On Road"], prefix=None))
    print(Query.matches(net, prefix="On"), len(Query.matches(net, Filters.present("name"), places=["Couriers"])))
    print(Query.distinct(net, "name"))
    print(tokens_of(net, "Reports"), net.drain_events()[:1], FiringCounts.by_transition(net))


def every_reason_of_a_refused_write(net: Net) -> list[Exception]:
    """Each reason a write is refused for, by its type, the first by its own ``except``."""
    try:
        NestedNets.replace(net, "Truck", 9, "bag")
    except NoSuchTokenError as none:
        missing: int = none.token
        print(none.place, missing)
        return [none, *none.also]
    except (TypeMismatchError, ParamTypeMismatchError) as other:
        found: type = other.found
        print(other.expected, found)
        return [other, *other.also]
    except ParamNotSerializableError as unsaved:
        whose: tuple[str, str, Optional[str]] = (unsaved.net, unsaved.parameter, unsaved.act)
        print(whose, unsaved.why)
    except BeingReadError as read:
        reader: tuple[Optional[int], Optional[int], Optional[str]] = (read.token, read.firing, read.transition)
        print(read.place, reader)
    except InFlightError as busy:
        waits: tuple[bool, bool] = (busy.reserved, busy.between_tries)
        print(busy.place, busy.token, waits)
    except TooFewTokensError as few:
        lacking: int = few.count - few.holds
        print(lacking)
    except NetInTwoPlacesError as twice:
        elsewhere: Optional[str] = twice.other_place
        print(twice.net, elsewhere, twice.firing)
    except ReachWithoutMostError as reach:
        print(reach.transition, reach.arc, reach.reached, reach.capacity)
    except BeyondReachError as over:
        would_put: int = over.put + over.adding - over.most
        print(over.net, over.place, over.transition, over.arc, would_put)
    except RemovalBeyondReachError as over:
        would_remove: int = over.removed + over.removing - over.most
        print(over.net, over.place, over.transition, over.arc, would_remove)
    except RemovedAlreadyError as again:
        twice_removed: tuple[int, str] = (again.token, again.act)
        print(again.place, twice_removed)
    except PetritypeError as refused:
        others: tuple[Exception, ...] = refused.also
        return [refused, *others]
    return []


def a_key_that_failed(error: KeyFailedError) -> str:
    """A key that cannot be worked out, by its fields: the key, its place and the token."""
    token_id: Optional[int] = error.token_id
    return f"{error.key} of {token_id} in {error.place}"


# --- Nets as tokens, ports and subnet places -------------------------------------------------


def fire_order(order: str) -> str:
    return f"Shot: {order}"


def build_unit() -> Net:
    return NetOperations.build([
        Place("Orders In", str, port=True),
        Place("Shots Out", str, port=True),
        Transition(
            "Fire", fire_order,
            inputs=[Arcs.take("order", "Orders In")],
            outputs=[Arcs.output("shots_out", "Shots Out")],
        ),
    ])


def hand_over(order: str, unit: Net) -> PassOn[Net]:
    """Writes the order into the unit's net, at the port its arc reaches, and passes
    the unit on back to its place."""
    NestedNets.put(unit, "Orders In", [order])
    return PassOn(unit)


def enter(hero: str) -> str:
    return hero


def leave(hero: str) -> str:
    return f"{hero} has left"


def build_level() -> Net:
    return NetOperations.build([
        Place("Lobby", str, port=True),
        Place("Exit Hall", str, port=True),
        Transition("Walk", enter, inputs=[Arcs.take("hero", "Lobby")], outputs=[Arcs.output("exit_hall", "Exit Hall")]),
    ])


def world() -> Net:
    """Declared exposed, so that the program may put a hero at a level's port from
    outside the world; each level stays encapsulated."""
    return NetOperations.build([
        Place("Orders", str, ["Advance"]),
        Place("Field", Net, [build_unit()], nested=True),
        Transition(
            "Hand Over", hand_over,
            inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Field", reaches=("Orders In",))],
            outputs=[Arcs.output("unit", "Field", passes_on="unit")],
        ),
        Place("Heroes", str, ["Ada"]),
        Place("Home", str),
        SubnetPlace("Level 1", build_level()),
        SubnetPlace(name="Level 2", subnet=build_level(), autonomous=False, group="Dungeon"),
        Transition(
            "Enter", enter,
            inputs=[Arcs.take("hero", "Heroes")],
            outputs=[Arcs.output("lobby", Port("Level 1", "Lobby"))],
        ),
        Transition(
            "Leave", leave,
            inputs=[Arcs.take("hero", Port("Level 1", "Exit Hall"))],
            outputs=[Arcs.output("home", "Home")],
        ),
    ], exposed=True)


async def run_the_world() -> None:
    net = await Runner.run_to_completion(RunContext(world()))
    assert tokens_of(net, "Home") == ["Ada has left"]
    level = net.subnet("Level 1")
    assert level is not None and level.is_encapsulated
    NestedNets.put(level, "Lobby", ["Ben"])
    assert tokens_of(level, "Lobby") == ["Ben"]

    post = NetOperations.build([
        Place("Inbox", str, port=True),
        Place("Ledger", str),
    ])
    NestedNets.put(post, "Inbox", ["Dear Ada"])
    try:
        NestedNets.put(post, "Ledger", ["IOU"])
    except EncapsulatedNetError as error:
        print(error.net, error.place, error.act)


@Templates.template("Unit")
def unit_from_a_template() -> Net:
    return build_unit()


def save_and_restore() -> None:
    """The marking alone, as JSON, and the whole net, rebuilt through its template; and
    a copy, whose nets are new ones."""
    unit = unit_from_a_template()
    marking: dict[str, list] = unit.export_marking()
    unit.import_marking({**marking, "Orders In": ["Advance"]})
    saved: dict = NetJson.save(unit)
    restored: Net = NetJson.restore(saved)
    copy = NestedNets.duplicate(restored)
    assert tokens_of(copy, "Orders In") == ["Advance"] and copy.net_id != restored.net_id
    try:
        NetJson.load_into(unit, saved)
    except IncompleteSaveError as incomplete:
        left_out: tuple[str, ...] = incomplete.missing[()]["params"]
        print(left_out, incomplete.act)
    except MalformedSaveError as malformed:
        part: tuple[str, str] = (malformed.what, malformed.act)
        print(part, malformed.also)
    except SubnetNotSavedError as unsaved:
        subnet: tuple[str, str] = (unsaved.place, unsaved.act)
        print(subnet, unsaved.also)


async def what_holds_a_net_and_a_places_limits() -> None:
    """The errors that refuse a write, a setting or a firing, each read by its fields: a
    net that a firing holds, a place's limits, and a change that a question asks for."""
    net = NetOperations.build([
        Place("Heroes", str, ["Ada"]),
        SubnetPlace("Level 1", build_level()),
        Transition("Enter", enter, waits_for_launch=True, inputs=[Arcs.take("hero", "Heroes")],
                   outputs=[Arcs.output("lobby", Port("Level 1", "Lobby"))]),
    ], exposed=True)
    await NetOperations.fire(net, "Enter")
    level = net.subnet("Level 1")
    assert level is not None
    try:
        NestedNets.put(level, "Lobby", ["Ben"])
    except SubnetHeldError as held:
        place: str = held.place
        waits: tuple[bool, bool] = (held.reserved, held.between_tries)
        print(place, held.transition_name, waits)
    except HeldByFiringError as held:
        holder: str = held.holder
        print(held.net, held.act, holder)
    except NetHeldError as still:
        print(still.act, still.transition, still.around)
    truck = NetOperations.build([Place("Truck", str, ["crate", "box"], capacity=2, minimum=2, port=True)])
    try:
        NestedNets.put(truck, "Truck", ["bag"])
    except PlaceFullError as full:
        room: int = full.capacity - full.held
        print(full.act, full.place, room, full.present, full.adding)
    try:
        NestedNets.take(truck, "Truck")
    except BelowMinimumError as low:
        short: int = low.minimum - low.left
        print(low.act, low.place, short, low.present)
    except ReadOnlyError as question:
        print(question.asked, question.net, question.act)


def why_a_transition_function_was_refused(failed: TransitionFailedError) -> str:
    """Names the transition, the arc, the net and the place of a transition
    function's write its arc's reach does not name."""
    cause = failed.__cause__
    if isinstance(cause, UndeclaredReachError):
        transition: str = cause.transition
        arc: str = cause.arc
        return f"{transition} {arc} {cause.net} {cause.place} {cause.act}"
    return str(failed)


def what_failed_after(failed: TransitionFailedError) -> Optional[str]:
    """Names the failure that followed the first in the same firing, if one did."""
    later: Optional[LaterFailure] = failed.later
    if later is None:
        return None
    assert_type(later.kind, Literal["transition_function", "placement_function", "result", "timed_out"])
    error: BaseException = later.error
    in_its_try: Optional[LaterFailure] = later.later
    return f"{later.kind}: {type(error).__name__}: {error}{'' if in_its_try is None else '; then ...'}"


# --- The runtime: Runner, RunContext and the inbox ------------------------------------------


def scale(x: int, factor: int = 2) -> int:
    return x * factor


def scaler() -> Net:
    """Its input and output are ports, which the program writes through the inbox."""
    return NetOperations.build([
        Place("Input", int, [1, 2, 3], port=True),
        Transition(
            "Scale", scale, kwargs={"factor": 2},
            inputs=[Arcs.take("x", "Input")],
            outputs=[Arcs.output("output", "Output")],
        ),
        Place("Output", int, port=True),
    ], params={"speed": 1})


def rescaled() -> Transition:
    """A transition's constants are read-only: a change is a new transition, built
    with its checks from the old one's, or by ``model_copy``."""
    scale_transition = scaler().transition_named("Scale")
    assert scale_transition is not None
    constants: Optional[ReadOnlyConstants] = scale_transition.kwargs
    factor: Any = constants["factor"] if constants is not None else 1
    again = Transition("Scale Again", scale, kwargs=constants, inputs=[Arcs.take("x", "Input")])
    print(again.kwargs == constants, dict(constants or {}))
    return scale_transition.model_copy(update={"kwargs": {"factor": factor + 1}})


def knobs_and_tokens(net: Net) -> None:
    """A program reads a place's tokens, the parameters and the switches read-only,
    and changes them through the library. A type checker flags an edit of the tokens
    or of the parameters before it runs: each line below must be flagged, or the
    comment that silences it is reported unnecessary (``pyproject.toml``)."""
    place = net.place("Output")
    assert_type(place.tokens, Sequence[Any])
    assert_type(net.params, Mapping[str, Any])
    assert_type(net.switched_off, frozenset[str])
    first: Any = place.tokens[0] if place.tokens else None
    print(first, list(place.tokens), dict(net.params), sorted(net.switched_off))
    try:
        place.tokens.append(1)  # pyright: ignore[reportAttributeAccessIssue]
    except TypeError:
        pass
    try:
        net.params["factor"] = 3  # pyright: ignore[reportIndexIssue]
    except TypeError:
        pass
    assert isinstance(place.tokens, ReadOnlyTokens) and isinstance(net.params, ReadOnlyParams)
    NetOperations.switch_off(net, "Scale")
    NetOperations.switch_on(net, "Scale")


def no_such_attribute(net: Net) -> None:
    """Reading an attribute a net, a place or a transition does not have is flagged
    before it runs: the library hides from type checkers how it reads its own private
    attributes. Each line below must be flagged, or the comment that silences it is
    reported unnecessary (``pyproject.toml``)."""
    place = net.place("Output")
    transition = net.transitions[0]
    for read in (
        lambda: net.no_such_attribute,  # pyright: ignore[reportAttributeAccessIssue]
        lambda: net._no_such_attribute,  # pyright: ignore[reportAttributeAccessIssue]
        lambda: place.no_such_attribute,  # pyright: ignore[reportAttributeAccessIssue]
        lambda: place._no_such_attribute,  # pyright: ignore[reportAttributeAccessIssue]
        lambda: transition.no_such_attribute,  # pyright: ignore[reportAttributeAccessIssue]
    ):
        try:
            print(read())
        except AttributeError:
            pass


def after_nine(x: int, hour: int) -> bool:
    return hour >= 9


def kept_between_calls() -> None:
    """A net keeps what it worked out between calls; a guard that reads what the net
    does not hold marks its transition, and a test can have a net check what it keeps.
    A token is removed or replaced by its id."""
    net = NetOperations.build([
        Place("In", int, [1, 2], port=True),
        Transition(
            "Open", scale, guard=Guards.function(after_nine), kwargs={"factor": 1},
            inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("output", "Out")],
            reads_external_state=ExternalState(what="the clock", recheck_every=timedelta(minutes=1)),
        ),
        Place("Out", int),
    ], params={"hour": 10})
    NetOperations.check_kept_answers(net)
    checked: bool = NetOperations.checks_kept_answers(net)
    recheck: Optional[timedelta] = NetOperations.recheck_in(net)
    removed: Any = NestedNets.remove(net, "In", net.place("In").token_ids[0])
    NestedNets.replace(net, "In", net.place("In").token_ids[0], 5)
    told: type = Mutated
    error: type[PetritypeError] = KeptAnswerError
    print(checked, recheck, removed, told, error)


def report(event: Event, path: tuple[PathStep, ...], net: Net) -> None:
    if isinstance(event, CommandRefused):
        refusal: Exception = event.refusal
        others = refusal.also if isinstance(refusal, PetritypeError) else ()
        print(event.command, refusal, others)


def redraw(event: Event, path: tuple[PathStep, ...], net: Net) -> None:
    counts: Counts = FiringCounts.of_net(net)
    if isinstance(event, Added):
        print(event.place, event.token_id, event.firing)
    print(event, path, sorted(net.in_flight), net.last_landed, counts.reserved, counts.landed, counts.unended)
    if isinstance(event, Launched):
        when: datetime = event.launched_at
        print(event.firing, event.transition, when.isoformat(), event.tokens, event.launch_value)
    if isinstance(event, Reserved):
        print(event.firing, event.transition, event.reserved_at.isoformat(), event.tokens)
    if isinstance(event, Landed):
        said: Optional[str] = event.note
        print(event.firing, said)


# --- Batch firing: one firing does its transition several times ----------------------------------


def throw(lumps: list[str], wheel: str, firing: FiringInfo) -> list[str]:
    times: Optional[int] = firing.times
    assert times is not None and len(lumps) == 2 * times
    return [f"pot of {first} and {second} on the {wheel}" for first, second in zip(lumps[::2], lumps[1::2])]


async def throw_a_batch() -> None:
    net = NetOperations.build([
        Place("Clay", str, [f"lump {n}" for n in range(1, 8)]),
        Place("Wheel", str, ["wheel"]),
        Transition("Throw", throw, batch=True, batch_at_least=2, batch_at_most=3,
                   inputs=[Arcs.take("lumps", "Clay", list_of=2), Arcs.read("wheel", "Wheel")],
                   outputs=[Arcs.output("pot", "Greenware")]),
        Place("Greenware", str),
    ])
    thrown: Optional[Firing] = await NetOperations.fire(net, "Throw", wait=True)
    assert thrown is not None and len(net.place("Greenware").tokens) == 3
    assert len(net.place("Clay").tokens) == 1


# --- A firing reserved, then launched on request -------------------------------------------------


def approve(order: int, firing: FiringInfo) -> int:
    rush = firing.launch_value
    firing.note("rushed" if rush is True else "")
    return order * 2 if rush is True else order


async def reserve_and_launch() -> None:
    net = NetOperations.build([
        Place("Orders", int, [1, 2, 3]),
        Transition("Approve", approve, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True, auto_concurrency=2),
        Place("Approved", int),
    ])
    reserved: Optional[Firing] = await NetOperations.fire(net, "Approve")
    assert reserved is not None and reserved.reserved and reserved.reserved_at is not None
    waiting: tuple[FiringReserved, ...] = NetOperations.firings_reserved(net)
    print([(each.firing, each.transition, each.reserved_at.isoformat(), each.tokens) for each in waiting])
    launched: Firing = await NetOperations.launch(net, "Approve", value=True, wait=True)
    assert launched is reserved
    note: Optional[str] = launched.outcome.note if launched.outcome is not None else None
    print(note)
    second = await NetOperations.fire(net, "Approve")
    assert second is not None
    await NetOperations.launch(net, firing=second.id, value="later", threads=2, wait=True)
    try:
        await NetOperations.launch(net, "Approve")
    except NotReservedError as refusal:
        print(refusal.net, refusal.transition, refusal.firing, refusal.waits)
    button = ControlSpec.launch("Approve", "Approve")
    slider = ControlSpec.launch("Approve", "Rate", kind="slider", config={"start": 0, "stop": 5})
    command: Launch = Launch("Approve", 3)
    print(button.action, slider.kind, command, FiringCounts.of_net(net).reserved)
    third = await NetOperations.fire(net, "Approve")
    assert third is not None
    NetOperations.switch_off(net, "Approve")
    cancelled: Firing = await NetOperations.cancel(net, firing=third.id)
    print(cancelled.outcome.kind if cancelled.outcome is not None else None)
    try:
        await NetOperations.cancel(net, "Approve")
    except NotReservedError as refusal:
        print(refusal.cancel)
    stop = ControlSpec.cancel("Approve", "Stop", kind="toggle")
    cancel: Cancel = Cancel(firing=3)
    print(stop.action, cancel, Cancel("Approve"))


def approver() -> dict[str, ControlSpec]:
    """Declared controls: a press adds a token, fires, switches or launches."""
    return {
        "order": ControlSpec.inject("Orders", len, "+ Order", kind="text", config={"placeholder": "item"}),
        "check": ControlSpec.fire("Check", "Check"),
        "on": ControlSpec.switch("Check", "Checking", value=True),
        "approve": ControlSpec.launch("Approve", "Approve"),
    }


@petri_net(name="approvals", controls=approver(), place_styles={"Approved": PlaceStyle(fill="token")})
def approvals() -> Net:
    return NetOperations.build([
        Place("Orders", int, port=True),
        Transition("Check", enter_order, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Checked")],
                   tries=3, wait_between_tries=Timings.after(timedelta(seconds=1)), switched_off_when_failed=True),
        Place("Checked", int),
        Transition("Approve", approve, inputs=[Arcs.take("order", "Checked")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True),
        Place("Approved", int),
    ])


def enter_order(order: int) -> int:
    return order


# --- A net's clock ---------------------------------------------------------------------------------


def stamp(order: int, firing: FiringInfo) -> int:
    launched: datetime = firing.launched_at
    left: float = firing.real_time_left
    print(launched.isoformat(), left, firing.abandoned)
    return order


async def keep_time() -> None:
    by_hand: Clock = Clock.real(ManualTime(datetime(2026, 1, 5, 9, tzinfo=timezone.utc)))
    print(by_hand.kind)
    source: RealTime = ManualTime(datetime(2026, 12, 12, 9, 0).astimezone())
    clock: Clock = Clock.simulated(datetime(2026, 12, 12, 9, 0).astimezone(), rate=0, source=source)
    net = NetOperations.build([
        Place("Orders", int, [1]),
        Transition("Stamp", stamp, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Done")]),
        Place("Done", int),
    ], clock=clock)
    now: datetime = NetOperations.now(net)
    moved: datetime = NetOperations.advance(net, by=timedelta(seconds=30))
    NetOperations.advance(net, to=moved + timedelta(minutes=1))
    NetOperations.set_clock_rate(net, 60)
    NetOperations.set_horizon_for_runs_inside(net, HorizonForRunsInside.up_to(datetime(2026, 12, 12, 10).astimezone()))
    horizon: HorizonForRunsInside = NetOperations.horizon_for_runs_inside(net)
    assert_type(horizon.instant, Optional[datetime])
    NetOperations.build([Place("P", int)], horizon_for_runs_inside=HorizonForRunsInside.not_at_all())
    rate: Optional[float] = NetOperations.clock_rate(net)
    if isinstance(source, ManualTime):
        source.move_on(timedelta(seconds=1))
    named: Optional[RealTime] = clock.source
    print(now, rate, clock.kind, clock.rate, named, RealTime().time_of_day(), RealTime().elapsed())
    await NetOperations.fire(net, wait=True)
    try:
        NetOperations.advance(net)
    except DueFirstError as refusal:
        print(refusal.transition, refusal.net, refusal.due)
    except ValueError as nothing_due:
        print(nothing_due)
    try:
        NetOperations.set_clock_rate(NetOperations.build([Place("P", int)]), 1)
    except ClockNotSimulatedError as refusal:
        print(refusal.act)
    restored = NetOperations.build([Place("P", int)])
    NetOperations.set_clock(restored, Clock.simulated(datetime(2026, 12, 12, 9, 0).astimezone(), rate=1))
    print(NetOperations.clock_rate(restored), NetOperations.now(restored))


def opening_hours(start: datetime, opens: int) -> datetime:
    return start.replace(hour=opens, minute=0, second=0, microsecond=0) + timedelta(days=1)


def ping(beat: int, firing: FiringInfo) -> int:
    due_at: Optional[datetime] = firing.due_at
    print(due_at)
    return beat


async def wait_for_the_clock() -> None:
    cadence: Timing = Timings.every(timedelta(seconds=10), anchor=datetime(2026, 12, 12, 9, 0, 7).astimezone())
    words: str = Timings.length_words(timedelta(minutes=5))
    assert words == "5min"
    net = NetOperations.build([
        Place("Beat", int, [1]), Place("Door", int, [1]), Place("Opened", int),
        Transition("Ping", ping, inputs=[Arcs.take("beat", "Beat")], outputs=[Arcs.output("again", "Beat")],
                   timing=cadence),
        Transition("Open", lambda door: door, inputs=[Arcs.take("door", "Door")], outputs=[Arcs.output("o", "Opened")],
                   timing=Timings.function(opening_hours, name="opening_hours")),
        Transition("Chase", lambda beat: beat, inputs=[Arcs.read("beat", "Beat")], outputs=[],
                   timing=Timings.after(timedelta(minutes=5))),
        Transition("Report", lambda beat: beat, inputs=[Arcs.read("beat", "Beat")], outputs=[],
                   timing=Timings.daily_at("08:00", "+01:00")),
    ], params={"opens": 9}, clock=Clock.simulated(datetime(2026, 12, 12, 9, 0).astimezone()))
    pinging: TransitionStatus = TransitionStatuses.of(net, "Ping")
    since: Optional[datetime] = pinging.enabled_since
    due: Optional[datetime] = pinging.due
    next_due: Optional[datetime] = NetOperations.next_due(net)
    failed: bool = TransitionStatuses.of(net, "Open").timing_failed
    binding_failed: bool = TransitionStatuses.of(net, "Open").binding_failed
    status: TransitionStatus = TransitionStatuses.of_net(net)["Ping"]
    print(since, due, next_due, failed, binding_failed, status.enabled_since, status.due, status.timing_failed)
    print(pinging.firable, pinging.outranked_by, pinging.held_back)
    try:
        await NetOperations.fire(net, "Ping")
    except NotDueError as refusal:
        print(refusal.net, refusal.transition, refusal.due, refusal.act)
    summary: RunSummary = await Runner.run(RunContext(net=net), until=datetime(2026, 12, 12, 9, 1).astimezone())
    fired = await NetOperations.fire(net)
    if fired is not None:
        print(fired.due_at)
    print(NetOperations.real_time(net).elapsed())
    what_it_waits_for(NetOperations.waiting(net))
    what_it_waits_for(summary.waiting)


def what_it_waits_for(waiting: Optional[Waiting]) -> None:
    """Each kind read by its fields, narrowed by ``kind``; the words are for people."""
    if waiting is None:
        return
    words: str = waiting.words
    path: tuple[PathStep, ...] = waiting.path
    if waiting.kind == "launch":
        assert_type(waiting, LaunchWaiting)
        firing: int = waiting.firing
        beside: Optional[ClockWaiting] = waiting.clock
        print(firing, waiting.transition, None if beside is None else beside.at)
    elif waiting.kind == "clock":
        assert_type(waiting, ClockWaiting)
        at: datetime = waiting.at
        what: Literal["fire", "recheck", "try", "deadline"] = waiting.what
        tried: Optional[int] = waiting.firing
        print(at, what, waiting.transition, tried, waiting.switched_off)
    elif waiting.kind == "switch":
        assert_type(waiting, SwitchWaiting)
        print(waiting.firing, waiting.transition)
    elif waiting.kind == "free_token":
        assert_type(waiting, FreeTokenWaiting)
        token: WaitingToken = waiting.token
        place: Union[str, Port] = token.place
        use: Literal["take", "read", "handed", "at_place", "change"] = waiting.use
        holder: WaitingHolder = waiting.holder
        down: Optional[tuple[PathStep, ...]] = holder.path
        state: Literal["reads", "keeps", "in_flight", "reserved", "between_tries"] = holder.state
        print(waiting.transition, place, token.id, use, holder.firing, holder.transition, down, state)
    elif waiting.kind == "thread":
        assert_type(waiting, ThreadWaiting)
        due_try: Optional[int] = waiting.firing
        print(waiting.transition, due_try, waiting.holder.firing, waiting.holder.transition)
    else:
        assert_type(waiting, HeldWaiting)
        which: Optional[WaitingToken] = waiting.token  # ``None`` where the net asked itself is held
        print("this net" if which is None else which.id, waiting.holder.state)
    print(words, path)


def ship(parcel: int, firing: FiringInfo) -> int:
    deadline_at: Optional[datetime] = firing.deadline_at
    print(deadline_at)
    return parcel


async def land_by_a_deadline() -> None:
    within: Timing = Timings.after(timedelta(minutes=5))
    net = NetOperations.build([
        Place("Parcels", int, [1]), Place("Shipped", int),
        Transition("Ship", ship, inputs=[Arcs.take("parcel", "Parcels")], outputs=[Arcs.output("p", "Shipped")],
                   net_time_deadline=within),
    ], clock=Clock.simulated(datetime(2026, 12, 12, 9, 0).astimezone()))
    shipping = await NetOperations.fire(net, "Ship")
    for flying in NetOperations.firings_in_flight(net):
        print(flying.deadline_at)
    if shipping is not None:
        deadline_at: Optional[datetime] = shipping.deadline_at
        print(deadline_at, await NetOperations.wait(net, [shipping]))
    try:
        raise DeadlinePassedError("Ship", 1, datetime(2026, 12, 12, 9, 5).astimezone(), abandoned=False)
    except DeadlinePassedError as late:
        print(late.transition_name, late.firing, late.deadline_at, late.abandoned)


def why_it_ended(summary: RunSummary) -> list[str]:
    ended: Optional[EndReason] = summary.ended_because
    if ended == "at_rest" or "waiting" not in summary.reasons:
        return [str(ended)]
    waits: tuple[WaitedFor, ...] = summary.waits_for
    said = [each.words for each in waits if each.at is None or each.at.year > 2000]
    by: list[HeldBackBy] = [by for each in waits for by in each.held_back_by]
    return said + [f"{each.kind}: {each.holder.transition}" for each in by if each.holder is not None]


async def drive() -> RunSummary:
    inbox: asyncio.Queue = asyncio.Queue()
    ctx = RunContext(net=scaler(), mode=ExecutionMode.CONCURRENT, inbox=inbox, error_after_n_firings=100, threads=4)
    watching: Observation = NetOperations.observe(ctx.net, redraw)
    own: Observer = redraw
    NetOperations.unobserve(ctx.net, watching)
    NetOperations.observe(ctx.net, own, inside=False, stop_on_failure=True)
    failures: int = ctx.net.observer_failures
    print(failures)
    thread_limit: Optional[ThreadLimit] = ctx.thread_limit
    if thread_limit is not None:
        in_use = ThreadLimits.in_use(thread_limit)
        print(thread_limit.limit, thread_limit.in_flight, in_use, ThreadLimits.waiting(ctx.net, thread_limit))
    tree: ThreadLimit = ThreadLimits.of_net(ctx.net, limit=ThreadLimits.checked_limit(4))
    print(tree.limit, tree.in_flight, tree.refused, ThreadLimits.fits(tree, ctx.net.transitions[0]))
    nothing_launched: None = ThreadLimits.set(ctx.net, 4)  # states the limit as ``threads=4`` does
    print(nothing_launched)
    stated: Optional[int] = RunContext(net=scaler()).threads  # None: the thread limit in force in the tree
    limit: int = (stated if stated is not None else 0) + ThreadLimits.available()
    inbox.put_nowait(Extend("Input", [4]))
    inbox.put_nowait(SwitchOff("Scale"))
    inbox.put_nowait(SwitchOn("Scale"))
    inbox.put_nowait(Fire("Scale"))
    inbox.put_nowait(SetParam("speed", 2))
    inbox.put_nowait(SetTokens("Output", []))
    last: int = ctx.net.place("Input").token_ids[-1]
    inbox.put_nowait(Replace("Input", last, 5))
    inbox.put_nowait(Remove("Input", last))
    assert ctx.inbox is inbox and ctx.error_after_n_firings == 100
    applied: int = Runner.drain_inbox(ctx)
    summary = await Runner.run(ctx, stop_after_n_firings=1)
    if not summary.quiesced:
        summary = await Runner.run(ctx)
    scaled: Counts = FiringCounts.of_transition(ctx.net, "Scale")
    firable: dict[str, TransitionStatus] = TransitionStatuses.of_net(ctx.net)
    enabling: Enabling = firable["Scale"].enabling
    degree: int = enabling.enabling_degree + EnablingDegrees.room(ctx.net, ctx.net.transitions[0])
    waiting: bool = TransitionStatuses.of(ctx.net, ctx.net.transitions[0].name).enabling.waiting_for_free_token
    outranked: bool = firable["Scale"].firable and firable["Scale"].priority is not None
    held_back = firable["Scale"].held_back
    limited: Optional[str] = None if held_back is None else f"{held_back.limit} of {held_back.place} by {held_back.arc}"
    refusal: type[Exception] = OutrankedError
    print(applied, summary.counts.launched, summary.transition_counts, scaled.failed, ctx.n_launched)
    print(tokens_of(ctx.net, "Output"), degree, waiting, outranked, limited, refusal, limit)

    sequential = RunContext(scaler(), ExecutionMode.SEQUENTIAL, stop=asyncio.Event())
    one: Optional[Firing] = await NetOperations.fire(sequential.net, wait=True)
    fired_now = 0 if one is None else 1
    net: Net = await Runner.run_to_completion(sequential)
    assert sequential.stop is not None
    sequential.stop.set()
    stopped: RunSummary = await Runner.run_indefinitely(sequential, pace=0.01)
    print(fired_now, tokens_of(net, "Output"), why_it_ended(stopped))
    return summary


# --- Large data, shared ------------------------------------------------------------------------


class Frame:
    """Stands for a data frame: large, and of a class pydantic has no schema for."""

    def __init__(self, rows: list[float]) -> None:
        self.rows = rows


class Batch(BaseModel, frozen=True):
    name: str
    frame: Shared[Frame]


class Summary(BaseModel):
    name: str
    rows: int


def summarise(batch: Batch) -> Summary:
    frame = batch.frame.value
    assert_type(frame, Frame)
    return Summary(name=batch.name, rows=len(frame.rows))


async def share() -> None:
    net = NetOperations.build([
        Place("Batches", Batch, [Batch(name="May", frame=Shared(Frame([1.0, 2.0])))]),
        Transition("Summarise", summarise, inputs=[Arcs.take("batch", "Batches")],
                   outputs=[Arcs.output("summary", "Summaries")]),
        Place("Summaries", Summary),
    ])
    await NetOperations.fire(net, wait=True)
    print(tokens_of(net, "Summaries"))


# --- Passing a token on -----------------------------------------------------------------------


def sort(order: Order) -> PassOn[Order]:
    passed = PassOn(order)
    assert_type(passed.token, Order)
    return passed


def sift(orders: list[Order]) -> Results:
    """The orders with a courier passed on, a new one for each other: two arcs, since an
    arc passes tokens on or carries new ones."""
    passed: list[PassOn[Order]] = [PassOn(order) for order in orders if order.courier]
    return Results(sifted=passed, assigned=[Order(item=o.item, courier="Ada") for o in orders if not o.courier])


async def pass_on() -> None:
    net = NetOperations.build([
        Place("Orders", Order, [Order(item="Kite", courier="Dot")]),
        Transition("Sort", sort, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("sorted", "Sorted", passes_on="order")]),
        Place("Sorted", Order),
        Transition("Sift", sift, inputs=[Arcs.take("orders", "Sorted", list_of="all", at_least=1)],
                   outputs=[Arcs.output("sifted", "Sifted", passes_on="orders", at_least=0),
                            Arcs.output("assigned", "Assigned", at_most=Arcs.as_many_as("orders"))]),
        Place("Sifted", Order),
        Place("Assigned", Order),
    ])
    await Runner.run(RunContext(net))
    print(tokens_of(net, "Sifted"))


# --- What a transition function returns: by arc name, by type, through a placement function ---


def deliver(order: Order) -> Results:
    return Results(delivered=PassOn(order), receipts=[f"receipt for {order.item}"])


def label(order: Order) -> Order:
    return order


def by_courier(order: Order) -> Placement:
    return Placement([("by courier" if order.courier else "unassigned", order)])


async def give_results() -> None:
    net = NetOperations.build([
        Place("Orders", Order, [Order(item="Kite", courier="Dot"), Order(item="Bell", courier="")]),
        Place("Delivered", Order),
        Place("Receipts", str),
        Place("Labelled", Order),
        Place("By Courier", Order),
        Place("Unassigned", Order),
        Transition("Deliver", deliver, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("delivered", "Delivered", passes_on="order"),
                            Arcs.output("receipts", "Receipts")]),
        Transition("Label", label, inputs=[Arcs.take("order", "Delivered")],
                   outputs=[Arcs.output("labelled", "Labelled")]),
        Transition("Sort", label, placement_function=by_courier,
                   inputs=[Arcs.take("order", "Labelled")],
                   outputs=[Arcs.output("by courier", "By Courier", at_least=0, at_most=1),
                            Arcs.output("unassigned", "Unassigned", at_least=0, at_most=1)]),
    ])
    assert_type(Results(receipts="a").by_arc["receipts"], Any)
    named = Placements.function(lambda order: by_courier(order), name="by_courier_again")
    assert_type(Transition("Sort Again", label, placement_function=named).placement_function,
                Optional[PlacementFunction])
    await Runner.run(RunContext(net))
    print(tokens_of(net, "By Courier"), tokens_of(net, "Unassigned"))


# --- Errors ------------------------------------------------------------------------------------


def charge(order: Order) -> str:
    raise ValueError(f"card declined for {order.item}")


async def fail() -> None:
    net = NetOperations.build([
        Place("Orders", Order, [Order(item="Kite", courier="Dot")]),
        Transition(
            "Charge", charge,
            inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("receipts", "Receipts")],
        ),
        Place("Receipts", str),
    ])
    charged = await NetOperations.fire(net, "Charge", wait=True)
    failure: Optional[TransitionFailedError] = None if charged is None or charged.outcome is None else charged.outcome.error
    if failure is not None:
        print(failure.transition_name, failure.consumed, repr(failure.__cause__))
    try:
        await Runner.run(RunContext(net))
    except TransitionFailedError as raised:
        print(raised.transition_name)
    try:
        await Runner.run(RunContext(net=quickstart(), error_after_n_firings=1))
    except TooManyFiringsError as error:
        print(error, error.summary)
    except PetritypeError as error:
        print("any library error", error)


async def main() -> None:
    await run_the_quickstart()
    every_arc_by_keyword()
    every_guard()
    levels_of_both_kinds()
    every_binding_function()
    await query_the_depot()
    await run_the_world()
    save_and_restore()
    await what_holds_a_net_and_a_places_limits()
    await drive()
    rescaled()
    knobs_and_tokens(scaler())
    no_such_attribute(scaler())
    kept_between_calls()
    await share()
    await pass_on()
    await give_results()
    await fail()
    await throw_a_batch()
    await reserve_and_launch()
    approvals()
    await keep_time()
    await wait_for_the_clock()
    await land_by_a_deadline()


if __name__ == "__main__":
    asyncio.run(main())


def a_van_with_a_goal(parcels: list[str]) -> Net:
    """Completion criteria among the parts of a net: a place, a port, and a filter."""
    trailer = NetOperations.build([Place("Hold", str, port=True)])
    return NetOperations.build([
        Place("To deliver", str, parcels), SubnetPlace("Trailer", trailer),
        CompletionCriterion("To deliver", at_most=0),
        CompletionCriterion(Port("Trailer", "Hold"), at_least=1, at_most=4, filter=Filters.function(str.isupper, name="is upper")),
    ])
