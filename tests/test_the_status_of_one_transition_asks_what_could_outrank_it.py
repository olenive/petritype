"""What the status of one transition asks of a net's functions, recorded call by call
(``TransitionStatuses.of``, ``rules/nets-and-tokens.md`` 14, ``rules/enabling.md`` 13).

A net carries parcels: ``Load`` takes one from ``Dock`` to ``Belt``, ``Scan`` from
``Belt`` to ``Scanned`` and ``Ship`` from ``Scanned`` to ``Shipped``, each with a guard
that records its call. Each place holds one parcel, so each transition is enabled. The
status of one transition asks its own functions once. Whether it is firable, and what
outranks it, turn on the rest of the net, so it asks of the other transitions only
those whose priority could be above its own, and of those with a declared priority only
until the highest among them is found. An answer the net keeps costs nothing: only a
transition that reads external state, and a call that failed, are asked again in a new
piece of work.

``ASKED`` holds what each act asks, by situation; ``|`` marks where the program's next
call begins. Nothing fires and nothing waits."""

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExternalState, Guards, Net, NetOperations, Outranker, Place, Priorities, Timings, Transition,
    TransitionStatuses, UnknownTransitionError,
)
from tests.test_what_a_net_asks_of_its_functions import Asked

pytestmark = pytest.mark.counts_calls

NINE = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
NAMES = ("Load", "Scan", "Ship")


def parcels(situation: str, asked: Asked) -> Net:
    """The net of ``situation``:

    - ``no_priority``: no transition declares a priority.
    - ``scan_higher``: ``Scan``'s priority is a function, which answers 5.
    - ``scan_external``: ``Scan`` reads external state, and no transition declares a
      priority.
    - ``scan_external_higher``: ``Scan`` reads external state and its priority is a
      function, which answers 5.
    - ``declared``: ``Scan`` declares priority 5 and ``Ship`` 3.
    - ``declared_scan_refuses``: so, and ``Scan``'s guard says no.
    - ``declared_scan_fails_later``: so, ``Belt`` holds a second parcel, 4, and
      ``Scan`` may fire twice at once, its guard raising for parcel 4, which only its
      enabling degree asks of.
    - ``ship_timed_external``: ``Ship`` declares a timing and reads external state,
      and no transition declares a priority.

    Its clock stands still."""

    @asked.records
    def load_guard(parcel: int) -> bool:
        return True

    @asked.records
    def scan_guard(parcel: int) -> bool:
        if parcel == 4:
            raise ValueError("Scan's guard fails")
        return situation != "declared_scan_refuses"

    @asked.records
    def ship_guard(parcel: int) -> bool:
        return True

    @asked.records
    def scan_priority(parcel: int) -> float:
        return 5.0

    @asked.records
    def ship_timing(start: datetime) -> datetime:
        return start + timedelta(seconds=10)

    scan: dict[str, Any] = {}
    ship: dict[str, Any] = {}
    if situation in ("scan_higher", "scan_external_higher"):
        scan["priority"] = Priorities.function(scan_priority)
    if situation.startswith("scan_external"):
        scan["reads_external_state"] = ExternalState()
    if situation.startswith("declared"):
        scan["priority"], ship["priority"] = 5, 3
    if situation == "declared_scan_fails_later":
        scan["auto_concurrency"] = 2
    if situation == "ship_timed_external":
        ship.update(timing=Timings.function(ship_timing), reads_external_state=ExternalState())
    return NetOperations.build([
        Place("Dock", int, [1]), Place("Belt", int, [2, 4] if situation == "declared_scan_fails_later" else [2]),
        Place("Scanned", int, [3]), Place("Shipped", int),
        Transition("Load", lambda parcel: parcel, inputs=[Arcs.take("parcel", "Dock")],
                   outputs=[Arcs.output("on", "Belt")], guard=Guards.function(load_guard), inline=True),
        Transition("Scan", lambda parcel: parcel, inputs=[Arcs.take("parcel", "Belt")],
                   outputs=[Arcs.output("on", "Scanned")], guard=Guards.function(scan_guard), inline=True, **scan),
        Transition("Ship", lambda parcel: parcel, inputs=[Arcs.take("parcel", "Scanned")],
                   outputs=[Arcs.output("on", "Shipped")], guard=Guards.function(ship_guard), inline=True, **ship),
    ], clock=Clock.simulated(NINE), exposed=True)


SITUATIONS = (
    "no_priority", "scan_higher", "scan_external", "scan_external_higher", "declared", "declared_scan_refuses",
    "declared_scan_fails_later", "ship_timed_external",
)
# The status of one transition, then the same again, and the listing.
ACTS = ("Load", "Load, Load", "Scan", "Ship", "listing")


def asked_by(act: str, situation: str) -> list[str]:
    """What ``act`` asks in ``situation``, on a net of its own built for it, nothing
    asked yet."""
    asked = Asked()
    net = parcels(situation, asked)
    asked.calls.clear()
    if act == "listing":
        TransitionStatuses.of_net(net)
        return asked.calls
    for position, name in enumerate(act.split(", ")):
        if position:
            asked.next_call()
        TransitionStatuses.of(net, name)
    return asked.calls


# What each act asks, by situation.
ASKED: dict[str, dict[str, str]] = {
    "no_priority": {
        "Load": "load_guard(1)",
        "Load, Load": "load_guard(1) |",
        "Scan": "scan_guard(2)",
        "Ship": "ship_guard(3)",
        "listing": "load_guard(1) scan_guard(2) ship_guard(3)",
    },
    "scan_higher": {
        "Load": "load_guard(1) scan_guard(2) scan_priority(2)",
        "Load, Load": "load_guard(1) scan_guard(2) scan_priority(2) |",
        "Scan": "scan_guard(2) scan_priority(2)",
        "Ship": "ship_guard(3) scan_guard(2) scan_priority(2)",
        "listing": "load_guard(1) scan_guard(2) scan_priority(2) ship_guard(3)",
    },
    "scan_external": {
        "Load": "load_guard(1)",
        "Load, Load": "load_guard(1) |",
        "Scan": "scan_guard(2)",
        "Ship": "ship_guard(3)",
        "listing": "load_guard(1) scan_guard(2) ship_guard(3)",
    },
    "scan_external_higher": {
        "Load": "load_guard(1) scan_guard(2) scan_priority(2)",
        "Load, Load": "load_guard(1) scan_guard(2) scan_priority(2) | scan_guard(2) scan_priority(2)",
        "Scan": "scan_guard(2) scan_priority(2)",
        "Ship": "ship_guard(3) scan_guard(2) scan_priority(2)",
        "listing": "load_guard(1) scan_guard(2) scan_priority(2) ship_guard(3)",
    },
    "declared": {
        "Load": "load_guard(1) scan_guard(2)",
        "Load, Load": "load_guard(1) scan_guard(2) |",
        "Scan": "scan_guard(2)",
        "Ship": "ship_guard(3) scan_guard(2)",
        "listing": "load_guard(1) scan_guard(2) ship_guard(3)",
    },
    "declared_scan_refuses": {
        "Load": "load_guard(1) scan_guard(2) ship_guard(3)",
        "Load, Load": "load_guard(1) scan_guard(2) ship_guard(3) |",
        "Scan": "scan_guard(2)",
        "Ship": "ship_guard(3) scan_guard(2)",
        "listing": "load_guard(1) scan_guard(2) ship_guard(3)",
    },
    "declared_scan_fails_later": {
        "Load": "load_guard(1) scan_guard(2)",
        "Load, Load": "load_guard(1) scan_guard(2) |",
        "Scan": "scan_guard(2) scan_guard(4)",
        "Ship": "ship_guard(3) scan_guard(2)",
        "listing": "load_guard(1) scan_guard(2) scan_guard(4) ship_guard(3)",
    },
    "ship_timed_external": {
        "Load": "load_guard(1)",
        "Load, Load": "load_guard(1) |",
        "Scan": "scan_guard(2)",
        "Ship": "ship_guard(3)",
        "listing": "ship_guard(3) load_guard(1) scan_guard(2)",
    },
}

# Why each situation asks what it does of the transitions not asked about.
WHY = {
    "no_priority": "every priority is 0, so none is above another and only the transition asked about is asked",
    "scan_higher": "Scan's priority function may answer above 0, so the status of Load or Ship asks Scan's "
                   "guard and priority; Ship's priority is 0, never above Load's or Scan's",
    "scan_external": "every priority is 0, so Scan, though it reads external state, is asked only about itself",
    "scan_external_higher": "as scan_higher; Scan reads external state, so a new piece of work asks it again, "
                            "while Load's answer is kept",
    "declared": "Scan's 5 is above Load's 0, so Load's status asks whether Scan is enabled, which it is, so "
                "Ship's 3 cannot be the highest and is not asked; nothing is above Scan's 5",
    "declared_scan_refuses": "Scan is not enabled, so Load's status goes on to Ship's 3; Scan's status, not "
                             "enabled, asks nothing more",
    "declared_scan_fails_later": "Scan's 5 is above Load's 0 and Ship's 3, so their status asks whether Scan is "
                                 "enabled, which it is with parcel 2, so Load's does not ask Ship's 3; Scan's enabling "
                                 "degree, whose count stops at a failure on parcel 4, changes nothing there and is "
                                 "asked by Scan's own status and the listing alone",
    "ship_timed_external": "every priority is 0; the listing notes Ship's timing first, asking its guard, while "
                           "the status of Load or Scan leaves Ship alone",
}


@pytest.mark.parametrize("act", ACTS)
@pytest.mark.parametrize("situation", SITUATIONS)
def test_an_act_asks_what_is_recorded(situation: str, act: str):
    assert " ".join(asked_by(act, situation)) == ASKED[situation][act]


@pytest.mark.parametrize("situation", SITUATIONS)
def test_load_s_functions_are_asked_once(situation: str):
    """Once by its status, however often it is asked within one piece of work or the
    next, and once by the listing."""
    for act in ("Load", "Load, Load", "listing"):
        assert asked_by(act, situation).count("load_guard(1)") == 1, act


def test_every_situation_and_act_is_recorded_with_its_reason():
    assert set(ASKED) == set(WHY) == set(SITUATIONS)
    assert all(set(acts) == set(ACTS) for acts in ASKED.values())


@pytest.mark.parametrize("situation", SITUATIONS)
def test_the_status_of_one_transition_is_its_entry_in_the_listing(situation: str):
    for name in NAMES:
        alone = TransitionStatuses.of(parcels(situation, Asked()), name)
        assert alone == TransitionStatuses.of_net(parcels(situation, Asked()))[name], name


@pytest.mark.parametrize(
    ("situation", "outranker"),
    [
        ("no_priority", None),
        ("scan_higher", Outranker(transition="Scan", priority=5.0)),
        ("declared", Outranker(transition="Scan", priority=5.0)),
        ("declared_scan_refuses", Outranker(transition="Ship", priority=3.0)),
        ("declared_scan_fails_later", Outranker(transition="Scan", priority=5.0)),
    ],
)
def test_load_s_status_says_what_outranks_it(situation: str, outranker: Optional[Outranker]):
    status = TransitionStatuses.of(parcels(situation, Asked()), "Load")
    assert status.enabling.enabled and status.outranked_by == outranker
    assert status.firable == (outranker is None)


def test_a_name_the_net_has_no_transition_by_is_refused():
    with pytest.raises(UnknownTransitionError) as refused:
        TransitionStatuses.of(parcels("no_priority", Asked()), "Nowhere")
    assert str(refused.value) == "a reading of 'Nowhere' is refused: the net has no transition 'Nowhere'"
