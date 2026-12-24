"""The program changes the stepping rule of a place that holds nets while the net lives
(``rules/nets-inside-nets.md`` 23), by assigning ``stepping``. The assignment is refused as
a change of a parameter or a switch is: to an observer, a question and a transition
function, and to the program while a firing holds the net."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ControlSpec, Guards, HeldByFiringError, NestedNets, Net, NetOperations, PassOn, Place, Port, ReadOnlyError,
    RunContext, SubnetHeldError, SubnetPlace, Transition,
)
from petritype.runtime import apply_control

CHANGING = "changing the stepping rule of place {!r}"


def ward(**settings: Any) -> Net:
    return NetOperations.build([Place("Beds", int, port=True)], exposed=True, template="Ward", **settings)


def clinic(*nodes: Any) -> Net:
    """``Wards`` and the subnet place ``Annex`` hold a net each, and ``Desk`` holds none."""
    return NetOperations.build([
        Place("Wards", Net, [ward()], nested=True, stepping="passive"), SubnetPlace("Annex", ward(), stepping="passive"),
        Place("Desk", int, [1]), Place("Seen", int), *nodes,
    ], exposed=True, template="Clinic")


def assign(net: Net, place: str, rule: Any = "take_turns") -> None:
    """The places are read as a plain attribute, which nobody is refused."""
    next(each for each in net.places if each.name == place).stepping = rule  # type: ignore[union-attr]


def rules(net: Net) -> dict[str, Any]:
    return {place.name: place.stepping for place in net.places}


HOLDING = pytest.mark.parametrize("place", ["Wards", "Annex"])


@HOLDING
def test_an_observer_is_refused_it(place: str):
    net, met = clinic(), []

    def acts(_event: Any, _path: Any, _net: Net) -> None:
        with pytest.raises(ReadOnlyError) as refused:
            assign(net, place)
        met.append(refused.value)

    NetOperations.observe(net, acts, stop_on_failure=True)
    NestedNets.put(net, "Desk", [2])
    [refusal] = met
    assert (refusal.asked, refusal.act) == ("an observer", CHANGING.format(place)) and rules(net)[place] == "passive"


@HOLDING
def test_a_guard_is_refused_it_and_its_call_fails(place: str):
    def looks(n: int) -> bool:
        assign(net, place)
        return True

    net = clinic(Transition("See", lambda n: n, guard=Guards.function(looks), inputs=[Arcs.take("n", "Desk")],
                            outputs=[Arcs.output("seen", "Seen")]))
    with pytest.raises(ReadOnlyError, match=f"changing the stepping rule of place '{place}' on net 'Clinic' is refused"):
        asyncio.run(NetOperations.fire(net))
    assert rules(net)[place] == "passive" and net.place("Desk").tokens == [1]


@HOLDING
def test_a_control_s_function_is_refused_it(place: str):
    net = clinic()
    spec = ControlSpec(node="Desk", kind="button", label="Turn", to_command=lambda _value: assign(net, place))
    with pytest.raises(ReadOnlyError):
        apply_control(RunContext(net=net), spec, None)
    assert rules(net)[place] == "passive"


@pytest.mark.parametrize("caught", [True, False])
@HOLDING
def test_a_transition_function_is_refused_it_on_a_net_of_its_tree_and_its_firing_fails(place: str, caught: bool):
    def see(n: int) -> int:
        try:
            assign(net, place)
        except ReadOnlyError:
            if not caught:
                raise
        return n

    net = clinic(Transition("See", see, inputs=[Arcs.take("n", "Desk")], outputs=[Arcs.output("seen", "Seen")]))
    firing = asyncio.run(NetOperations.fire(net, "See", wait=True))
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    cause = firing.outcome.error.__cause__  # type: ignore[union-attr]
    assert isinstance(cause, ReadOnlyError) and cause.act == CHANGING.format(place)
    assert rules(net)[place] == "passive" and net.place("Desk").tokens == [1]


def town(visit: Callable[[Net], Any], **settings: Any) -> tuple[Net, Net]:
    """``Visit`` takes the clinic, or reads it, and does ``visit``."""
    held = clinic()
    return NetOperations.build([
        Place("Clinics", Net, [held], nested=True, stepping="passive"),
        Transition("Visit", visit, inputs=[Arcs.take("net", "Clinics")],
                   outputs=[Arcs.output("net", "Clinics", passes_on="net")], **settings),
    ], exposed=True, template="Town"), held


@HOLDING
def test_a_transition_function_is_refused_it_at_once_on_a_net_it_took(place: str):
    met: list[HeldByFiringError] = []

    def visit(net: Net) -> PassOn:
        with pytest.raises(HeldByFiringError) as refused:
            assign(net, place)
        met.append(refused.value)
        return PassOn(net)

    outer, held = town(visit, inline=True)
    firing = asyncio.run(NetOperations.fire(outer, "Visit"))
    [refusal] = met
    assert (refusal.act, refusal.holder) == (CHANGING.format(place), "caller")
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    assert firing.outcome.error.__cause__ is refusal, "though it caught it"  # type: ignore[union-attr]
    assert rules(held)[place] == "passive"


@HOLDING
def test_the_program_is_refused_it_while_a_firing_holds_the_net_and_the_firing_lands(place: str):
    async def go() -> None:
        gate = asyncio.Event()

        async def visit(net: Net) -> PassOn:
            await gate.wait()
            return PassOn(net)

        outer, held = town(visit)
        firing = await NetOperations.fire(outer, "Visit")
        assert firing is not None
        with pytest.raises(HeldByFiringError) as refused:
            assign(held, place)
        assert (refused.value.holder, refused.value.firing) == ("other", firing.id)
        assert rules(held)[place] == "passive"
        gate.set()
        await NetOperations.wait(outer, [firing])
        assert firing.outcome is not None and firing.outcome.landed
        assign(held, place)
        assert rules(held)[place] == "take_turns"

    asyncio.run(go())


def test_the_program_is_refused_it_in_a_subnet_a_firing_holds_at_a_port():
    async def go() -> None:
        gate = asyncio.Event()

        async def visit(n: int) -> None:
            await gate.wait()

        inside = NetOperations.build([Place("Door", int, [1], port=True), Place("Wards", Net, [ward()], nested=True)])
        net = NetOperations.build([
            SubnetPlace("Clinic", inside), Transition("Visit", visit, inputs=[Arcs.take("n", Port("Clinic", "Door"))]),
        ])
        firing = await NetOperations.fire(net, "Visit")
        assert firing is not None
        with pytest.raises(SubnetHeldError):
            assign(inside, "Wards")
        assert rules(inside)["Wards"] == "inner_first"
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())


@HOLDING
@pytest.mark.parametrize("rule", ["sideways", None, 1, ["passive"]])
def test_what_is_no_rule_is_refused(place: str, rule: Any):
    net = clinic()
    with pytest.raises(ValueError) as refused:
        assign(net, place, rule)
    assert str(refused.value) == (
        f"changing the stepping rule of place {place!r} is refused: {rule!r} is no stepping rule; it is one of "
        f"'inner_first', 'take_turns', 'outer_first' and 'passive'"
    )
    assert rules(net)[place] == "passive"


def test_a_place_that_holds_no_nets_is_given_none():
    net = clinic()
    with pytest.raises(ValueError, match="^Place 'Desk' holds no nets, so it has no stepping rule"):
        assign(net, "Desk")
    assign(net, "Desk", None)
    assert rules(net)["Desk"] is None


@HOLDING
def test_it_is_not_deleted(place: str):
    net = clinic()
    with pytest.raises(AttributeError, match=f"the stepping rule of place '{place}' cannot be deleted from it; assign"):
        del next(each for each in net.places if each.name == place).stepping
    assert rules(net)[place] == "passive"


def test_a_place_of_no_net_yet_takes_a_rule_and_no_other_value():
    place = Place("Wards", Net, nested=True)
    place.stepping = "outer_first"
    assert place.stepping == "outer_first"
    with pytest.raises(ValueError, match="'sideways' is no stepping rule"):
        place.stepping = "sideways"  # type: ignore[assignment]


def test_a_change_two_nets_down_is_seen_by_the_next_step_from_the_outermost():
    """The nets between were found to have nothing to fire, and are asked again."""
    floor = NetOperations.build([
        Place("Beds", int, [1]), Place("Made", int),
        Transition("Make", lambda bed: bed, inline=True, inputs=[Arcs.take("bed", "Beds")], outputs=[Arcs.output("made", "Made")]),
    ])
    house = NetOperations.build([SubnetPlace("Floor", floor, stepping="passive")])
    street = NetOperations.build([SubnetPlace("House", house)])
    assert asyncio.run(NetOperations.fire(street)) is None
    assign(house, "Floor", "inner_first")
    fired = asyncio.run(NetOperations.fire(street))
    assert fired is not None and fired.transition == "Make" and floor.place("Made").tokens == [1]
