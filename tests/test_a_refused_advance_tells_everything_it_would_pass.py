"""An advance of a clock that stands still, refused for what is due, tells everything it would
pass: the earliest leads, and ``also`` holds a ``DueFirstError`` for each other, the earliest
first; of one instant, in the order the tree is walked, a net's timed transitions, then its
rechecks, its deadlines and its tries. The message names three and says how many more. On the
wire ``data`` has the others as a refused write's does (PROTOCOL.md §3).

A bakery at nine: ``Bake`` is due at 09:10, ``Ring`` at 09:20, ``Cool`` must land by 09:30,
``Glaze`` tries again at 09:40 and ``Look`` is asked again at 09:50. No test waits by time."""

import asyncio
import datetime
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, DueFirstError, ExternalState, Guards, Net, NetOperations, Place, SubnetPlace, Timings, Transition,
    TransitionStatuses, petri_net,
)
from tests.test_runner_owner import Harness
from tests.test_the_wire_tells_the_clock import code, error, loaded

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
HOUR = 60 * MINUTE


def dark(token: int) -> bool:
    return False


def at(minutes: int) -> str:
    return f"2026-12-24T09:{minutes:02d}:00.000Z"


def bakery(cooled: Optional[asyncio.Event] = None, *, inside: Optional[Net] = None, **due: int) -> Net:
    """What ``due`` names, each due that many minutes after nine."""
    async def cool(token: int) -> None:
        assert cooled is not None
        await cooled.wait()

    def glaze(token: int) -> None:
        raise ValueError("the glaze ran")

    declared: dict[str, tuple[Callable[..., Any], Callable[[datetime.timedelta], dict[str, Any]]]] = {
        "Bake": (lambda token: None, lambda after: {"inline": True, "timing": Timings.after(after)}),
        "Ring": (lambda token: None, lambda after: {"inline": True, "timing": Timings.after(after)}),
        "Cool": (cool, lambda after: {"net_time_deadline": Timings.after(after)}),
        "Glaze": (glaze, lambda after: {"inline": True, "tries": 2, "wait_between_tries": Timings.after(after)}),
        "Look": (lambda token: None, lambda after: {
            "inline": True, "guard": Guards.function(dark),
            "reads_external_state": ExternalState(what="the daylight", recheck_every=after),
        }),
    }
    return NetOperations.build([
        *(Place(f"To {name}", int, [1]) for name in due),
        *([] if inside is None else [SubnetPlace("Shop", inside)]),
        *(Transition(name, declared[name][0], inputs=[Arcs.take("token", f"To {name}")],
                     **declared[name][1](minutes * MINUTE)) for name, minutes in due.items()),
    ], exposed=True, clock=Clock.simulated(NINE))


ALL = {"Bake": 10, "Ring": 20, "Cool": 30, "Glaze": 40, "Look": 50}


async def noted(net: Net, *fired: str) -> list[Any]:
    """``fired``, launched, and every transition of ``net`` asked once."""
    firings = [await NetOperations.fire(net, name) for name in fired]
    TransitionStatuses.of_net(net)
    return firings


def refused(net: Net, **by: Any) -> DueFirstError:
    before = NetOperations.now(net)
    with pytest.raises(DueFirstError) as met:
        NetOperations.advance(net, **by)
    assert NetOperations.now(net) == before
    return met.value


def told(refusal: DueFirstError) -> list[tuple[str, datetime.datetime]]:
    assert all(type(each) is DueFirstError and each.also == () for each in refusal.also)
    return [(each.transition, each.due) for each in (refusal, *refusal.also)]


def in_a_bakery(check: Callable[[Net], Any], **due: int) -> None:
    async def go() -> None:
        cooled = asyncio.Event()
        net = bakery(cooled, **due)
        await noted(net, *(name for name in ("Cool", "Glaze") if name in due))
        check(net)
        cooled.set()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())


def test_it_tells_each_thing_it_would_pass_the_earliest_first():
    def check(net: Net) -> None:
        refusal = refused(net, by=HOUR)
        assert told(refusal) == [(name, NINE + minutes * MINUTE) for name, minutes in ALL.items()]
        for each in refusal.also:
            assert isinstance(each, DueFirstError) and (each.act, each.net) == (refusal.act, refusal.net)

    in_a_bakery(check, **ALL)


def test_the_message_names_three_and_says_how_many_more():
    def check(net: Net) -> None:
        name = f"net '#{net.net_id}'"
        assert str(refused(net, by=HOUR)) == (
            f"advancing the clock is refused: the clock stands still and transition 'Bake' of {name} is due to fire at "
            f"{at(10)}, before that; advance to {at(10)} first, and step or fire the net; also, transition 'Ring' of {name} "
            f"is due to fire at {at(20)}, before the instant asked; a step or a fire of the net does it; also, firing 1 of "
            f"transition 'Cool' of {name} must land by {at(30)}, before the instant asked; a catch-up, a wait, a step or a "
            f"fire of the net ends it, and 2 more"
        )

    in_a_bakery(check, **ALL)


DOES = "a step or a fire of the net does it"
LANDS = "a catch-up, a wait, a step or a fire of the net"
FOLLOWING: dict[str, tuple[str, str, str]] = {
    "Ring": ("transition 'Ring' of {} is due to fire at {}", f"; {DOES}", ", and has not been chosen; step or fire the net first"),
    "Look": ("transition 'Look' of {} is due to be asked again at {}", f"; {DOES}", ", and has not been; step or fire the net first"),
    "Cool": ("firing 1 of transition 'Cool' of {} must land by {}", f"; {LANDS} ends it", f", and has not ended; {LANDS} ends it"),
    "Glaze": ("firing 1 of transition 'Glaze' of {} is due to try again at {}", f"; {LANDS} launches its try",
              f", and has not; {LANDS} launches its try"),
}


@pytest.mark.parametrize("name", FOLLOWING)
def test_one_that_follows_says_what_makes_it_happen_and_never_to_advance_to_it(name: str):
    """An advance there would be refused for the one that leads."""
    def check(net: Net) -> None:
        what, before, reached = FOLLOWING[name]
        what = what.format(f"net '#{net.net_id}'", at(10))
        said = str(refused(net, by=HOUR))
        assert said.endswith(f"; also, {what}, before the instant asked{before}"), said
        NetOperations.advance(net)
        NetOperations.advance(net, to=NINE + 10 * MINUTE)
        said = str(refused(net, by=HOUR))
        assert said.endswith(f"; also, {what}, the clock's reading{reached}"), said

    in_a_bakery(check, Bake=10, **{name: 10})


@pytest.mark.counts_calls
def test_no_function_is_asked_again_to_tell_it():
    asked: list[str] = []

    def rested(start: datetime.datetime) -> datetime.datetime:
        asked.append("timing")
        return start + 10 * MINUTE

    def light(token: int) -> bool:
        asked.append("guard")
        return False

    net = NetOperations.build([
        Place("Dough", int, [1]), Place("Window", int, [1]),
        Transition("Bake", lambda token: None, inputs=[Arcs.take("token", "Dough")], timing=Timings.function(rested)),
        Transition("Look", lambda token: None, inputs=[Arcs.take("token", "Window")], guard=Guards.function(light),
                   reads_external_state=ExternalState(what="the daylight", recheck_every=20 * MINUTE)),
    ], clock=Clock.simulated(NINE))
    TransitionStatuses.of_net(net)
    asked.clear()
    assert len(refused(net, by=HOUR).also) == 1 and asked == []


@pytest.mark.parametrize("minutes, names", [
    (11, ["Bake"]), (20, ["Bake"]), (21, ["Bake", "Ring"]), (30, ["Bake", "Ring"]), (60, ["Bake", "Ring", "Look"]),
])
def test_only_what_it_would_pass_is_told(minutes: int, names: list[str]):
    """An advance to an instant exactly passes nothing due then."""
    def check(net: Net) -> None:
        assert [name for name, _due in told(refused(net, to=NINE + minutes * MINUTE))] == names
        assert [name for name, _due in told(refused(net, by=minutes * MINUTE))] == names

    in_a_bakery(check, Bake=10, Ring=20, Look=30)


def test_what_the_clock_has_reached_leads_and_an_advance_to_the_next_tells_that_alone():
    def check(net: Net) -> None:
        NetOperations.advance(net)
        refusal = refused(net)
        assert told(refusal) == [("Bake", NINE + 10 * MINUTE), ("Ring", NINE + 10 * MINUTE)]
        assert "the clock's reading, and has not been chosen" in str(refusal)
        assert [name for name, _due in told(refused(net, by=HOUR))] == ["Bake", "Ring", "Look"]

    in_a_bakery(check, Bake=10, Ring=10, Look=30)


def test_of_one_instant_a_net_comes_before_the_nets_inside_it_and_in_each_what_is_timed_first():
    async def go() -> None:
        cooled = asyncio.Event()
        inside = bakery(cooled, Glaze=10, Cool=10, Look=10, Bake=10)
        net = bakery(Ring=10, inside=inside, Look=5)
        await noted(inside, "Cool", "Glaze")
        await noted(net)
        refusal = refused(net, by=HOUR)
        assert [name for name, _due in told(refusal)] == ["Look", "Ring", "Bake", "Look", "Cool", "Glaze"]
        labels = [refusal.net, *(each.net for each in refusal.also if isinstance(each, DueFirstError))]
        assert labels == [f"#{net.net_id}"] * 2 + [f"#{inside.net_id}"] * 4
        assert f"; also, transition 'Bake' of net '#{inside.net_id}' is due" in str(refusal)
        cooled.set()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())


# --- on the wire --------------------------------------------------------------------------------


async def on_the_wire(**due: int) -> Harness:
    return await loaded(
        petri_net(name="bakery")(lambda: bakery(**due)), clock={"kind": "simulated", "start": at(0)}, net="bakery",
    )


@pytest.mark.asyncio
async def test_the_wire_tells_the_others_as_a_refused_write_does():
    h = await on_the_wire(Bake=10, Ring=20, Look=30)
    lines = await h.send("advance", {"by": 3600})
    assert code(lines) == "due_first"
    then = f"before the instant asked; {DOES}"
    assert error(lines)["data"] == {"also": [
        {"code": "due_first", "message": f"transition 'Ring' of net 'bakery' is due to fire at {at(20)}, {then}"},
        {"code": "due_first", "message": f"transition 'Look' of net 'bakery' is due to be asked again at {at(30)}, {then}"},
    ]}
    assert error(lines)["message"].endswith(
        f"; also, transition 'Look' of net 'bakery' is due to be asked again at {at(30)}, {then}",
    )


@pytest.mark.asyncio
async def test_one_thing_alone_has_no_data():
    h = await on_the_wire(Bake=10, Look=30)
    lines = await h.send("advance", {"by": 1800})
    assert code(lines) == "due_first" and "data" not in error(lines) and "; also" not in error(lines)["message"]
