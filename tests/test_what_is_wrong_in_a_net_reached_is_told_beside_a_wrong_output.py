"""A firing that fails as it lands tells, after what is wrong along its output arcs, what its
transition function did wrongly in the nets it reached (``rules/arcs.md`` 23): each token it moved
there that the firing may not pass on, and the first of each place reached."""

from typing import Any

import pytest

from petritype import (
    Arcs, NestedNets, Net, NetOperations, PassOn, Place, Placement, Placements, Results, Transition,
)


def bus() -> Net:
    return NetOperations.build([
        Place("Seats", str, port=True), Place("Notes", str, port=True), Place("Fuel", str, ["a can"], port=True, minimum=1),
    ])


async def failed(board: Any, *reaches: Any, tickets: int = 1, **settings: Any) -> list[str]:
    """What the one firing of ``Board``, whose transition function is ``board``, fails with, its tokens
    back: it takes a rider, a driver and the bus, which it passes on, and gives ``tickets``."""
    net = NetOperations.build([
        Place("Queue", str, ["Ada"]), Place("Crew", str, ["Bo"]), Place("Stop", Net, [bus()], nested=True), Place("Tickets", str),
        Transition(
            "Board", board, inline=True, inputs=[
                Arcs.take("rider", "Queue"), Arcs.take("driver", "Crew"), Arcs.take("bus", "Stop", reaches=list(reaches)),
            ],
            outputs=[Arcs.output("bus", "Stop", passes_on="bus"), Arcs.output("ticket", "Tickets", count=tickets)], **settings,
        ),
    ], exposed=True)
    firing = await NetOperations.fire(net, "Board", wait=True)
    assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
    assert [len(net.place(name).tokens) for name in ("Queue", "Crew", "Stop", "Tickets")] == [1, 1, 1, 0]
    [stopped] = net.place("Stop").tokens
    assert [list(stopped.place(name).tokens) for name in ("Seats", "Notes", "Fuel")] == [[], [], ["a can"]]
    assert firing.outcome.error is not None
    return str(firing.outcome.error.__cause__).split("; also, ")


SEATS, NOTES = Arcs.reach("Seats", count=2), Arcs.reach("Notes", count=1, passes_on="driver")
TICKETS = "transition 'Board': output arc 'ticket' to 'Tickets' declares 2 for each firing"
NOTE = "transition 'Board': input arc 'bus' reaches place 'Notes' of"
SEAT = "transition 'Board': input arc 'bus' reaches place 'Seats' of"


def begins(faults: list[str], *expected: str) -> None:
    assert [fault[:len(begin)] for fault, begin in zip(faults, expected)] == list(expected), faults
    assert len(faults) == len(expected), faults


@pytest.mark.asyncio
async def test_after_the_output_arcs_and_in_the_order_of_the_writes():
    """The rider is moved into the bus's ``Seats``, whose reach passes nothing on and takes two, so that
    one place has two faults and tells the first; and a new note put into ``Notes``, whose reach passes
    on what ``driver`` took."""
    def boards(given: int) -> Any:
        def board(rider: str, driver: str, bus: Net) -> Any:
            NestedNets.put(bus, "Notes", ["a note"])
            NestedNets.put(bus, "Seats", [PassOn(rider)])
            return Results(bus=PassOn(bus), ticket=["a ticket"] * given)
        return board

    faults = await failed(boards(1), SEATS, NOTES, tickets=2)
    begins(faults, TICKETS, NOTE, SEAT)
    assert "put a new token there" in faults[1] and "without passing on" in faults[2]
    begins(await failed(boards(2), SEATS, NOTES, tickets=2), NOTE, SEAT)


@pytest.mark.asyncio
async def test_a_token_that_may_not_be_passed_on_comes_before_the_places():
    """And nothing else is told of the place it was put into, here its number."""
    def board(rider: str, driver: str, bus: Net) -> Any:
        NestedNets.put(bus, "Notes", ["a note"])
        NestedNets.put(bus, "Seats", [PassOn("nobody"), PassOn(rider)])
        return Results(bus=PassOn(bus), ticket=["one", 2])

    begins(
        await failed(board, SEATS, NOTES, tickets=2),
        "Expected token item to be of type <class 'str'> in Tickets", "PassOn of 'nobody', which this firing did not take", NOTE,
    )


@pytest.mark.asyncio
async def test_the_numbers_of_the_other_places_reached_come_last():
    def board(rider: str, driver: str, bus: Net) -> Any:
        NestedNets.put(bus, "Notes", ["a note"])
        return Results(bus=PassOn(bus))

    faults = await failed(board, SEATS, NOTES)
    begins(faults, "transition 'Board': output arc 'ticket' to 'Tickets' declares 1 for each firing", NOTE, SEAT)
    assert "put 0 there: put exactly 2 there" in faults[2]


@pytest.mark.asyncio
async def test_a_minimum_of_a_place_reached_is_judged_only_where_all_else_is_right():
    """It is a limit of the place, and the function's writes there are not what they would be."""
    def boards(given: int) -> Any:
        def board(rider: str, driver: str, bus: Net) -> Any:
            NestedNets.remove(bus, "Fuel", 1)
            return Results(bus=PassOn(bus), ticket=["a ticket"] * given)
        return board

    fuel = Arcs.reach("Fuel", removes=1)
    begins(await failed(boards(0), fuel, tickets=2), TICKETS)
    [below] = await failed(boards(2), fuel, tickets=2)
    assert "minimum" in below


@pytest.mark.asyncio
async def test_after_a_placement_that_is_wrong():
    def board(rider: str, driver: str, bus: Net) -> Any:
        NestedNets.put(bus, "Notes", ["a note"])
        return PassOn(bus)

    def places(result: Any) -> list[Any]:
        return Placement([("bus", result), ("lost", "a ticket")])

    begins(
        await failed(board, NOTES, placement_function=Placements.function(places)),
        "transition 'Board': pair 1 of its placement names 'lost'",
        "transition 'Board': output arc 'ticket' to 'Tickets' declares 1 for each firing", NOTE,
    )
