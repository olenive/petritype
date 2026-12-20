"""Stage 5 property and stateful tests: nets inside nets.

Covers ``rules/nets-inside-nets.md`` and ``rules/time.md`` 7:
- Encapsulation shielding at arbitrary depth against outside writes and
  single-net loads (both subnet places and token-carried nets).
- All-or-nothing writes through ``reaches`` (including ``passes_on``,
  removals, capacity/minimum room reservation, and rollback on failure or
  failed retry).
- Shared port capacity and minimum counted once across outer and inner nets,
  plus subnet hold refusal while an outer firing holds a port.
- ``cancels_reserved`` cancelling inner reservations and between-tries firings
  only when the outer firing lands (never when it fails).
- Moving a net into a tree with another clock switches its clock and restarts
  its waits; moving within the same tree keeps them.
- Stepping rules (``inner_first``, ``take_turns``, ``outer_first``, ``passive``).
"""

from __future__ import annotations

import asyncio
import datetime
from typing import Any, Literal, Optional

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs,
    Clock,
    EnablingDegrees,
    EncapsulatedNetError,
    FiringCounts,
    HeldByFiringError,
    Net,
    NetJson,
    NetOperations,
    NestedNets,
    PassOn,
    PetritypeError,
    Place,
    PlaceLimits,
    Port,
    Results,
    RunContext,
    Runner,
    SetTokens,
    SubnetHeldError,
    SubnetPlace,
    Timings,
    Transition,
    UndeclaredReachError,
)

from .strategies import utc_ms_datetimes

pytestmark = pytest.mark.property

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


def _marking_and_ids(net: Net) -> dict[str, tuple[list[Any], tuple[int, ...]]]:
    return {p.name: (list(p.tokens), p.token_ids) for p in net.places if isinstance(p, Place)}


# --- 1. Encapsulation shielding at depth (nets-inside-nets.md 7-10, from-outside.md 14) --------


@given(
    outer_exposed=st.booleans(),
    middle_exposed=st.booleans(),
    inner_exposed=st.booleans(),
    via_subnet=st.booleans(),
    target_place=st.sampled_from(("PortIn", "Private")),
    write_op=st.sampled_from(("put", "take", "remove", "replace", "set_tokens")),
)
def test_encapsulation_shields_inner_nets_at_depth_from_outside_writes_and_loads(
    outer_exposed: bool,
    middle_exposed: bool,
    inner_exposed: bool,
    via_subnet: bool,
    target_place: str,
    write_op: str,
) -> None:
    inner = NetOperations.build(
        [
            Place("PortIn", int, [10, 20], port=True),
            Place("Private", int, [30, 40]),
            Place("Done", int),
            Transition(
                "Step",
                lambda x: x + 1,
                inputs=[Arcs.take("x", "PortIn")],
                outputs=[Arcs.output("out", "Done")],
                inline=True,
            ),
        ],
        params={"k": 1},
        exposed=inner_exposed,
    )
    middle_node: Any = (
        SubnetPlace("SubInner", inner)
        if via_subnet
        else Place("CarriedInner", Net, [inner], nested=True, port=True)
    )
    middle = NetOperations.build([middle_node], exposed=middle_exposed)
    outer_node: Any = (
        SubnetPlace("SubMiddle", middle)
        if via_subnet
        else Place("CarriedMiddle", Net, [middle], nested=True)
    )
    _outer = NetOperations.build([outer_node], exposed=outer_exposed)

    around_all_exposed = outer_exposed and middle_exposed
    write_allowed = around_all_exposed and (target_place == "PortIn" or inner_exposed)
    load_allowed = around_all_exposed

    before = _marking_and_ids(inner)

    def do_write() -> None:
        if write_op == "put":
            NestedNets.put(inner, target_place, [99])
        elif write_op == "take":
            NestedNets.take(inner, target_place, 1)
        elif write_op == "remove":
            tid = inner.place(target_place).token_ids[0]
            NestedNets.remove(inner, target_place, tid)
        elif write_op == "replace":
            tid = inner.place(target_place).token_ids[0]
            NestedNets.replace(inner, target_place, tid, 77)
        else:
            inbox: asyncio.Queue[Any] = asyncio.Queue()
            ctx = RunContext(net=inner, strict=True, inbox=inbox)
            inbox.put_nowait(SetTokens(target_place, [55]))
            Runner.drain_inbox(ctx)

    if write_allowed:
        do_write()
    else:
        with pytest.raises(EncapsulatedNetError):
            do_write()
        assert _marking_and_ids(inner) == before

    # Single-net load into inner is allowed iff every enclosing net around it is exposed (nets-inside-nets.md 9)
    before_load = _marking_and_ids(inner)
    if load_allowed:
        NetJson.import_marking(inner, {"PortIn": [1], "Private": [2], "Done": []})
        assert list(inner.place("PortIn").tokens) == [1]
    else:
        with pytest.raises(EncapsulatedNetError):
            NetJson.import_marking(inner, {"PortIn": [1], "Private": [2], "Done": []})
        assert _marking_and_ids(inner) == before_load

    # Parameters, switches, and firing from outside stay allowed regardless of encapsulation (nets-inside-nets.md 10)
    NestedNets.set_param(inner, "k", 2)
    assert inner.params["k"] == 2
    NetOperations.switch_off(inner, "Step")
    assert "Step" in inner.switched_off
    NetOperations.switch_on(inner, "Step")
    assert "Step" not in inner.switched_off


# --- 2. All-or-nothing writes through reaches & rollback on failure/retry (nets-inside-nets.md 11-18) ---


@given(
    inner_exposed=st.booleans(),
    initial_bays=st.lists(st.integers(min_value=1, max_value=9), min_size=1, max_size=3),
    extra_buses=st.lists(st.integers(min_value=10, max_value=19), min_size=1, max_size=2),
    capacity=st.one_of(st.none(), st.integers(min_value=3, max_value=6)),
    minimum=st.integers(min_value=0, max_value=1),
    outcome_mode=st.sampled_from(("ok", "function_fail", "bad_outer_output", "undeclared_reach", "retry_then_ok")),
)
def test_reach_writes_are_all_or_nothing_and_roll_back_on_failure_or_retry(
    inner_exposed: bool,
    initial_bays: list[int],
    extra_buses: list[int],
    capacity: Optional[int],
    minimum: int,
    outcome_mode: str,
) -> None:
    # Ensure initial marking fits capacity if capped
    bays_init = initial_bays[:capacity] if capacity is not None else list(initial_bays)
    if not bays_init:
        bays_init = [1]
    if capacity is not None and len(bays_init) < minimum:
        bays_init = [1] * minimum

    garage = NetOperations.build(
        [
            Place("Bays", int, list(bays_init), port=True, capacity=capacity, minimum=minimum),
            Place("Other", int, [0], port=True),
        ],
        exposed=inner_exposed,
    )
    orig_garage_state = _marking_and_ids(garage)
    observed_bays_on_tries: list[list[int]] = []
    calls = 0

    def work(g: Net, bus: int) -> Results:
        nonlocal calls
        calls += 1
        observed_bays_on_tries.append(list(g.place("Bays").tokens))
        # Always write through the declared reach first
        NestedNets.put(g, "Bays", [PassOn(bus)])
        if outcome_mode == "undeclared_reach":
            try:
                NestedNets.put(g, "Other", [999])
            except UndeclaredReachError:
                # Even if the transition function catches UndeclaredReachError, the firing MUST fail
                # (nets-inside-nets.md 15)!
                pass
            return Results(g=PassOn(g), audit=bus)
        if outcome_mode == "function_fail":
            raise RuntimeError("fail after reach write")
        if outcome_mode == "bad_outer_output":
            # Wrong count along audit (requires 1) -> fails at landing!
            return Results(g=PassOn(g), audit=[])
        if outcome_mode == "retry_then_ok" and calls == 1:
            raise RuntimeError("first try fails after reach write")
        return Results(g=PassOn(g), audit=bus)

    tries = 2 if outcome_mode == "retry_then_ok" else 1
    t_kwargs: dict[str, Any] = {"tries": tries, "inline": True}
    if tries > 1:
        t_kwargs["wait_between_tries"] = Timings.after(SECOND)

    depot = NetOperations.build(
        [
            Place("Garages", Net, [garage], nested=True, stepping="passive"),
            Place("Buses", int, list(extra_buses)),
            Place("Audit", int),
            Transition(
                "Park",
                work,
                inputs=[
                    Arcs.take("g", "Garages", reaches=[Arcs.reach("Bays", passes_on="bus")]),
                    Arcs.take("bus", "Buses"),
                ],
                outputs=[
                    Arcs.output("g", "Garages", passes_on="g"),
                    Arcs.output("audit", "Audit"),
                ],
                **t_kwargs,
            ),
        ],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    orig_bus_ids = depot.place("Buses").token_ids
    has_room = capacity is None or len(bays_init) + 1 <= capacity
    en = EnablingDegrees.of(depot, depot.transition_named("Park"))  # type: ignore[arg-type]
    assert en.enabled == has_room
    if not has_room:
        # Carrier lacks room in Bays for the reach put -> passed over!
        return

    firing = asyncio.run(NetOperations.fire(depot, "Park", wait=True))
    assert firing is not None

    if outcome_mode == "retry_then_ok":
        # After try 1 failed, firing is between tries and garage is completely unchanged!
        assert firing.between_tries
        assert _marking_and_ids(garage) == orig_garage_state
        NetOperations.advance(depot)
        ended = asyncio.run(NetOperations.catch_up(depot))
        assert ended == [firing]
        assert firing.outcome is not None and firing.outcome.landed
        # Try 2 saw the exact unmutated Bays from before try 1!
        assert observed_bays_on_tries == [bays_init, bays_init]
        assert list(garage.place("Bays").tokens) == [*bays_init, extra_buses[0]]
        assert list(depot.place("Audit").tokens) == [extra_buses[0]]
    elif outcome_mode == "ok":
        assert firing.outcome is not None and firing.outcome.landed
        assert list(garage.place("Bays").tokens) == [*bays_init, extra_buses[0]]
        assert list(depot.place("Audit").tokens) == [extra_buses[0]]
    else:
        # function_fail, bad_outer_output, or undeclared_reach (even when caught!) ->
        # firing fails and leaves carried net AND outer places unchanged!
        assert firing.outcome is not None and not firing.outcome.landed
        assert _marking_and_ids(garage) == orig_garage_state
        assert list(depot.place("Audit").tokens) == []
        assert depot.place("Buses").token_ids == orig_bus_ids


# --- 3. Port capacity & minimum counted once across both nets (nets-inside-nets.md 4-6, places.md 5) ---


@st.composite
def _port_spec(draw: st.DrawFn) -> dict[str, Any]:
    minimum = draw(st.integers(min_value=0, max_value=2))
    capacity = draw(st.integers(min_value=minimum + 2, max_value=6))
    init_port = draw(st.lists(st.integers(min_value=1, max_value=9), min_size=0, max_size=capacity))
    init_outer_in = draw(st.lists(st.integers(min_value=10, max_value=19), min_size=0, max_size=4))
    init_inner_in = draw(st.lists(st.integers(min_value=20, max_value=29), min_size=0, max_size=4))
    return {
        "minimum": minimum,
        "capacity": capacity,
        "init_port": init_port,
        "init_outer_in": init_outer_in,
        "init_inner_in": init_inner_in,
    }


class PortLimitsMachine(RuleBasedStateMachine):
    """Stateful machine driving outer & inner firings (including reservations) on a shared capped port."""

    def __init__(self) -> None:
        super().__init__()
        self.outer: Optional[Net] = None
        self.sub: Optional[Net] = None
        self.prev_port_present: int = 0

    @initialize(spec=_port_spec())
    def init_nets(self, spec: dict[str, Any]) -> None:
        self.sub = NetOperations.build(
            [
                Place("PortP", int, list(spec["init_port"]), port=True, capacity=spec["capacity"], minimum=spec["minimum"]),
                Place("SubIn", int, list(spec["init_inner_in"])),
                Place("SubOut", int),
                Transition(
                    "SubTake",
                    lambda x: x,
                    inputs=[Arcs.take("x", "PortP")],
                    outputs=[Arcs.output("out", "SubOut")],
                    waits_for_launch=True,
                    auto_concurrency=2,
                    inline=True,
                ),
                Transition(
                    "SubPut",
                    lambda x: x,
                    inputs=[Arcs.take("x", "SubIn")],
                    outputs=[Arcs.output("out", "PortP")],
                    waits_for_launch=True,
                    auto_concurrency=2,
                    inline=True,
                ),
            ],
            exposed=True,
        )
        self.outer = NetOperations.build(
            [
                SubnetPlace("Sub", self.sub, stepping="passive"),
                Place("OuterIn", int, list(spec["init_outer_in"])),
                Place("OuterOut", int),
                Transition(
                    "OuterTake",
                    lambda x: x,
                    inputs=[Arcs.take("x", Port("Sub", "PortP"))],
                    outputs=[Arcs.output("out", "OuterOut")],
                    waits_for_launch=True,
                    auto_concurrency=2,
                    inline=True,
                ),
                Transition(
                    "OuterPut",
                    lambda x: x,
                    inputs=[Arcs.take("x", "OuterIn")],
                    outputs=[Arcs.output("out", Port("Sub", "PortP"))],
                    waits_for_launch=True,
                    auto_concurrency=2,
                    inline=True,
                ),
            ],
            exposed=True,
        )
        self.prev_port_present = len(self.sub.place("PortP").tokens)

    @rule(tname=st.sampled_from(("OuterTake", "OuterPut")))
    def fire_outer(self, tname: str) -> None:
        assert self.outer is not None
        try:
            asyncio.run(NetOperations.fire(self.outer, tname, wait=True))
        except PetritypeError:
            pass

    @rule(tname=st.sampled_from(("OuterTake", "OuterPut")), do_cancel=st.booleans())
    def resolve_outer_reservation(self, tname: str, do_cancel: bool) -> None:
        assert self.outer is not None
        try:
            if do_cancel:
                asyncio.run(NetOperations.cancel(self.outer, tname))
            else:
                asyncio.run(NetOperations.launch(self.outer, tname, wait=True))
        except (PetritypeError, LookupError):
            pass

    @rule(tname=st.sampled_from(("SubTake", "SubPut")))
    def fire_inner(self, tname: str) -> None:
        assert self.outer is not None and self.sub is not None
        outer_holds_port = bool(NetOperations.firings_reserved(self.outer))
        before = _marking_and_ids(self.sub)
        try:
            asyncio.run(NetOperations.fire(self.sub, tname, wait=True))
        except (SubnetHeldError, HeldByFiringError):
            assert outer_holds_port
            assert _marking_and_ids(self.sub) == before
            return
        except PetritypeError:
            assert _marking_and_ids(self.sub) == before
            return
        # If inner fired, outer could NOT have been holding the subnet via a port reservation!
        assert not outer_holds_port

    @rule(tname=st.sampled_from(("SubTake", "SubPut")), do_cancel=st.booleans())
    def resolve_inner_reservation(self, tname: str, do_cancel: bool) -> None:
        assert self.outer is not None and self.sub is not None
        outer_holds_port = bool(NetOperations.firings_reserved(self.outer))
        before = _marking_and_ids(self.sub)
        try:
            if do_cancel:
                asyncio.run(NetOperations.cancel(self.sub, tname))
            else:
                asyncio.run(NetOperations.launch(self.sub, tname, wait=True))
        except (SubnetHeldError, HeldByFiringError):
            assert outer_holds_port
            assert _marking_and_ids(self.sub) == before
            return
        except (PetritypeError, LookupError):
            return
        assert not outer_holds_port

    @rule(add=st.booleans())
    def outside_write_port(self, add: bool) -> None:
        assert self.outer is not None and self.sub is not None
        outer_holds_port = bool(NetOperations.firings_reserved(self.outer))
        before = _marking_and_ids(self.sub)
        try:
            if add:
                NestedNets.put(self.sub, "PortP", [5])
            else:
                NestedNets.take(self.sub, "PortP", 1)
        except (SubnetHeldError, HeldByFiringError):
            assert outer_holds_port
            assert _marking_and_ids(self.sub) == before
            return
        except (PetritypeError, ValueError):
            assert _marking_and_ids(self.sub) == before
            return
        assert not outer_holds_port

    @invariant()
    def check_port_limits_counted_once(self) -> None:
        assert self.outer is not None and self.sub is not None
        port_place = self.sub.place("PortP")
        assert port_place.capacity is not None

        # Holding MUST be identical whether queried from outer via Port(...) or from subnet directly!
        h_outer = PlaceLimits.holding(self.outer, Port("Sub", "PortP"))
        h_sub = PlaceLimits.holding(self.sub, "PortP")
        assert h_outer == h_sub
        assert h_sub.present == len(port_place.tokens)
        assert h_sub.held == h_sub.present + h_sub.out + h_sub.coming
        assert h_sub.held <= port_place.capacity
        assert h_sub.room == port_place.capacity - h_sub.held
        assert h_sub.present >= min(self.prev_port_present, port_place.minimum)
        self.prev_port_present = h_sub.present

        # Port tokens and ids are shared identically
        assert self.outer.place(Port("Sub", "PortP")).token_ids == port_place.token_ids


TestPortLimits = PortLimitsMachine.TestCase
TestPortLimits.settings = settings(stateful_step_count=20)


# --- 4. cancels_reserved on carried nets (nets-inside-nets.md 20, enabling.md 8) ---------------


@given(
    n_reserved=st.integers(min_value=1, max_value=3),
    has_between_tries=st.booleans(),
    pass_on_carrier=st.booleans(),
    outer_fails=st.booleans(),
)
def test_cancels_reserved_cancels_inner_on_landing_and_keeps_on_failure(
    n_reserved: int,
    has_between_tries: bool,
    pass_on_carrier: bool,
    outer_fails: bool,
) -> None:
    def always_fail(x: int) -> int:
        raise RuntimeError("inner fail")

    inner = NetOperations.build(
        [
            Place("Work", int, list(range(1, n_reserved + 1))),
            Place("Retry", int, [99] if has_between_tries else []),
            Place("Done", int),
            Transition(
                "Wait",
                lambda x: x,
                inputs=[Arcs.take("x", "Work")],
                outputs=[Arcs.output("out", "Done")],
                waits_for_launch=True,
                auto_concurrency=n_reserved,
                inline=True,
            ),
            Transition(
                "RetryT",
                always_fail,
                tries=3,
                wait_between_tries=Timings.after(SECOND),
                inputs=[Arcs.take("x", "Retry")],
                outputs=[Arcs.output("out", "Done")],
                inline=True,
            ),
        ],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    def outer_function(c: Net) -> Any:
        if outer_fails:
            raise RuntimeError("outer fails")
        return PassOn(c) if pass_on_carrier else None

    outputs = [Arcs.output("out", "Out", passes_on="c")] if pass_on_carrier else []
    places: list[Any] = [Place("Carriers", Net, [inner], nested=True, stepping="passive")]
    if pass_on_carrier:
        places.append(Place("Out", Net, nested=True, stepping="passive"))

    # Build outer FIRST so inner shares outer's clock, then reserve inside inner (time.md 7).
    transitions: list[Transition] = [
        Transition(
            "Claim",
            outer_function,
            inputs=[Arcs.take("c", "Carriers", cancels_reserved=True)],
            outputs=outputs,
            inline=True,
        ),
    ]
    if not pass_on_carrier:
        transitions.append(
            Transition("TakeNoCancel", lambda c: None, inputs=[Arcs.take("c", "Carriers")], inline=True)
        )

    outer = NetOperations.build(
        [*places, *transitions],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    for _ in range(n_reserved):
        f = asyncio.run(NetOperations.fire(inner, "Wait"))
        assert f is not None and f.reserved
    if has_between_tries:
        fb = asyncio.run(NetOperations.fire(inner, "RetryT", wait=True))
        assert fb is not None and fb.between_tries

    if not pass_on_carrier:
        # Without cancels_reserved (when consuming carrier), busy carrier waits for free token (enabling.md 8)
        en_no = EnablingDegrees.of(outer, outer.transition_named("TakeNoCancel"))  # type: ignore[arg-type]
        assert en_no.enabled and en_no.enabling_degree == 0 and en_no.waiting_for_free_token

    en_claim = EnablingDegrees.of(outer, outer.transition_named("Claim"))  # type: ignore[arg-type]
    assert en_claim.enabled and en_claim.enabling_degree == 1

    firing = asyncio.run(NetOperations.fire(outer, "Claim", wait=True))
    assert firing is not None and firing.outcome is not None

    if outer_fails:
        # Outer failed -> nothing inside inner was cancelled!
        assert not firing.outcome.landed
        assert len(NetOperations.firings_reserved(inner)) == n_reserved
        assert len(NetOperations.firings_between_tries(inner)) == (1 if has_between_tries else 0)
        assert FiringCounts.of_transition(inner, "Wait").failed == 0
    else:
        # Outer landed -> all inner reserved and between-tries firings cancelled, tokens restored!
        assert firing.outcome.landed
        assert NetOperations.firings_reserved(inner) == ()
        assert NetOperations.firings_between_tries(inner) == ()
        assert FiringCounts.of_transition(inner, "Wait").failed == n_reserved
        assert list(inner.place("Work").tokens) == list(range(1, n_reserved + 1))
        if has_between_tries:
            assert FiringCounts.of_transition(inner, "RetryT").failed == 1
            assert list(inner.place("Retry").tokens) == [99]


# --- 5. Moving a net across trees vs within the same tree (time.md 7) --------------------------


@given(
    start_a=utc_ms_datetimes(min_year=2024, max_year=2026),
    start_b=utc_ms_datetimes(min_year=2024, max_year=2026),
    delay_ms=st.integers(min_value=1000, max_value=10_000),
    advance_a_ms=st.integers(min_value=100, max_value=900),
    advance_b_ms=st.integers(min_value=0, max_value=5000),
)
def test_moving_net_across_trees_switches_clock_and_restarts_waits_while_same_tree_keeps_them(
    start_a: datetime.datetime,
    start_b: datetime.datetime,
    delay_ms: int,
    advance_a_ms: int,
    advance_b_ms: int,
) -> None:
    delay = datetime.timedelta(milliseconds=delay_ms)
    carried = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("Out", int),
            Transition(
                "Tick",
                lambda x: x,
                timing=Timings.after(delay),
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
            ),
        ],
        exposed=True,
    )
    tree_a = NetOperations.build(
        [
            Place("A", Net, [carried], nested=True, stepping="passive"),
            Place("B", Net, nested=True, stepping="passive"),
            Transition(
                "MoveWithin",
                lambda c: PassOn(c),
                inputs=[Arcs.take("c", "A")],
                outputs=[Arcs.output("c", "B", passes_on="c")],
                inline=True,
            ),
        ],
        clock=Clock.simulated(start_a, rate=0),
        exposed=True,
    )
    tree_b = NetOperations.build(
        [Place("Drop", Net, nested=True, stepping="passive")],
        clock=Clock.simulated(start_b, rate=0),
        exposed=True,
    )

    assert NetOperations.now(carried) == start_a
    assert NetOperations.enabled_since(carried, "Tick") == start_a
    assert NetOperations.due(carried, "Tick") == start_a + delay

    # Advance tree_a partially (< delay) and move carried WITHIN tree_a -> keeps its wait!
    NetOperations.advance(tree_a, by=datetime.timedelta(milliseconds=advance_a_ms))
    moved = asyncio.run(NetOperations.fire(tree_a, "MoveWithin", wait=True))
    assert moved is not None and moved.outcome is not None and moved.outcome.landed
    assert NetOperations.now(carried) == start_a + datetime.timedelta(milliseconds=advance_a_ms)
    assert NetOperations.enabled_since(carried, "Tick") == start_a
    assert NetOperations.due(carried, "Tick") == start_a + delay

    # Take carried out of tree_a -> standalone tree with copy of clock A, keeping its wait!
    (taken_out,) = NestedNets.take(tree_a, "B", 1)
    assert taken_out is carried
    assert NetOperations.now(carried) == start_a + datetime.timedelta(milliseconds=advance_a_ms)
    assert NetOperations.enabled_since(carried, "Tick") == start_a
    assert NetOperations.due(carried, "Tick") == start_a + delay

    # Advance tree_b and put carried into tree_b -> switches to tree_b's clock AND restarts its wait!
    NetOperations.advance(tree_b, by=datetime.timedelta(milliseconds=advance_b_ms))
    now_b = NetOperations.now(tree_b)
    NestedNets.put(tree_b, "Drop", [carried])
    assert NetOperations.now(carried) == now_b
    assert NetOperations.enabled_since(carried, "Tick") == now_b
    assert NetOperations.due(carried, "Tick") == now_b + delay


# --- 6. Stepping rules (nets-inside-nets.md 22-23) ---------------------------------------------


@given(
    stepping=st.sampled_from(("inner_first", "take_turns", "outer_first", "passive")),
    outer_n=st.integers(min_value=1, max_value=4),
    inner_n=st.integers(min_value=1, max_value=4),
    as_subnet=st.booleans(),
)
def test_stepping_rules_order_unnamed_fires(
    stepping: Literal["inner_first", "take_turns", "outer_first", "passive"],
    outer_n: int,
    inner_n: int,
    as_subnet: bool,
) -> None:
    inner = NetOperations.build(
        [
            Place("In", int, list(range(inner_n))),
            Place("Out", int),
            Transition("InnerT", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")], inline=True),
        ],
        exposed=True,
    )
    nested_node: Any = (
        SubnetPlace("Sub", inner, stepping=stepping)
        if as_subnet
        else Place("Box", Net, [inner], nested=True, stepping=stepping)
    )
    outer = NetOperations.build(
        [
            nested_node,
            Place("OuterIn", int, list(range(outer_n))),
            Place("OuterOut", int),
            Transition("OuterT", lambda x: x, inputs=[Arcs.take("x", "OuterIn")], outputs=[Arcs.output("out", "OuterOut")], inline=True),
        ],
        exposed=True,
    )

    order: list[str] = []
    while True:
        f = asyncio.run(NetOperations.fire(outer, wait=True))
        if f is None:
            break
        assert f.outcome is not None and f.outcome.landed
        order.append("inner" if f.path else "outer")

    if stepping == "inner_first":
        assert order == ["inner"] * inner_n + ["outer"] * outer_n
    elif stepping == "outer_first":
        assert order == ["outer"] * outer_n + ["inner"] * inner_n
    elif stepping == "passive":
        assert order == ["outer"] * outer_n
        assert len(inner.place("In").tokens) == inner_n
    else:  # take_turns: alternates between outer and inner while both have work
        assert order.count("outer") == outer_n and order.count("inner") == inner_n
        both = min(outer_n, inner_n)
        prefix = order[: 2 * both]
        assert all(prefix[i] != prefix[i + 1] for i in range(len(prefix) - 1))
