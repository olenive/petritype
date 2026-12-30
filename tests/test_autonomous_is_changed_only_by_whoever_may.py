"""The program changes whether the nets of a place are autonomous while the net lives
(``rules/nets-inside-nets.md`` 1), by assigning ``autonomous``. The assignment is refused as
a change of a parameter or a switch is: to an observer, a question and a transition
function, and to the program while a firing holds the net."""

import asyncio
import contextlib
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ControlSpec, Guards, HeldByFiringError, NestedNets, Net, NetOperations, PassOn, PetritypeError, Place, Port, ReadOnlyError,
    RunContext, SubnetHeldError, SubnetPlace, Transition,
)
from petritype.core.nested import NetParams
from petritype.runtime import apply_control

CHANGING = "changing whether the nets of place {!r} are autonomous"


def ward(**settings: Any) -> Net:
    return NetOperations.build([Place("Beds", int, port=True)], exposed=True, template="Ward", **settings)


def clinic(*nodes: Any) -> Net:
    """``Wards`` and the subnet place ``Annex`` hold a net each, and ``Desk`` holds none."""
    return NetOperations.build([
        Place("Wards", Net, [ward()], nested=True, autonomous=False), SubnetPlace("Annex", ward(), autonomous=False),
        Place("Desk", int, [1]), Place("Seen", int), *nodes,
    ], exposed=True, template="Clinic")


def assign(net: Net, place: str, autonomous: Any = True) -> None:
    """The places are read as a plain attribute, which nobody is refused."""
    next(each for each in net.places if each.name == place).autonomous = autonomous  # type: ignore[union-attr]


def autonomous(net: Net) -> dict[str, Any]:
    return {place.name: place.autonomous for place in net.places}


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
    assert (refusal.asked, refusal.act) == ("an observer", CHANGING.format(place)) and autonomous(net)[place] is False


@HOLDING
def test_a_guard_is_refused_it_and_its_call_fails(place: str):
    def looks(n: int) -> bool:
        assign(net, place)
        return True

    net = clinic(Transition("See", lambda n: n, guard=Guards.function(looks), inputs=[Arcs.take("n", "Desk")],
                            outputs=[Arcs.output("seen", "Seen")]))
    with pytest.raises(ReadOnlyError, match=f"changing whether the nets of place '{place}' are autonomous on net 'Clinic' is refused"):
        asyncio.run(NetOperations.fire(net))
    assert autonomous(net)[place] is False and net.place("Desk").tokens == [1]


@HOLDING
def test_a_control_s_function_is_refused_it(place: str):
    net = clinic()
    spec = ControlSpec(node="Desk", kind="button", label="Turn", to_command=lambda _value: assign(net, place))
    with pytest.raises(ReadOnlyError):
        apply_control(RunContext(net=net), spec, None)
    assert autonomous(net)[place] is False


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
    assert autonomous(net)[place] is False and net.place("Desk").tokens == [1]


def town(visit: Callable[[Net], Any], **settings: Any) -> tuple[Net, Net]:
    """``Visit`` takes the clinic, or reads it, and does ``visit``."""
    held = clinic()
    return NetOperations.build([
        Place("Clinics", Net, [held], nested=True, autonomous=False),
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
    assert autonomous(held)[place] is False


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
        assert autonomous(held)[place] is False
        gate.set()
        await NetOperations.wait(outer, [firing])
        assert firing.outcome is not None and firing.outcome.landed
        assign(held, place)
        assert autonomous(held)[place] is True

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
            assign(inside, "Wards", False)
        assert autonomous(inside)["Wards"] is True
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())


@HOLDING
@pytest.mark.parametrize("given", ["passive", None, 1, 0, [True]])
def test_what_is_neither_true_nor_false_is_refused(place: str, given: Any):
    net = clinic()
    with pytest.raises(ValueError) as refused:
        assign(net, place, given)
    assert str(refused.value) == (
        f"changing whether the nets of place {place!r} are autonomous is refused: {given!r} is neither True nor False"
    )
    assert autonomous(net)[place] is False


def test_a_place_that_holds_no_nets_is_given_none():
    net = clinic()
    with pytest.raises(ValueError, match="^Place 'Desk' holds no nets, so it cannot say whether they are autonomous"):
        assign(net, "Desk")
    assign(net, "Desk", None)
    assert autonomous(net)["Desk"] is None


@HOLDING
def test_it_is_not_deleted(place: str):
    net = clinic()
    with pytest.raises(AttributeError, match=f"autonomous cannot be deleted from place '{place}'; assign True or False"):
        del next(each for each in net.places if each.name == place).autonomous
    assert autonomous(net)[place] is False


def test_a_place_of_no_net_yet_takes_true_and_false_and_no_other_value():
    place = Place("Wards", Net, nested=True)
    place.autonomous = False
    assert place.autonomous is False
    with pytest.raises(ValueError, match="'sideways' is neither True nor False"):
        place.autonomous = "sideways"  # type: ignore[assignment]


WHO = ("an observer", "a guard", "a control", "a transition function", "the program, of a net that a firing holds")


@pytest.mark.parametrize("who", WHO)
def test_a_change_of_autonomous_is_refused_where_a_parameter_is(who: str):
    """Each is refused both with one kind of error, whose words differ in what was asked alone."""
    met: list[Exception] = []
    net = NetOperations.build([
        Place("Wards", Net, [ward()], nested=True), Place("Desk", int, [1]),
    ], params={"beds": 1}, exposed=True, template="Clinic")

    def tries(*_told: Any) -> None:
        for change in (lambda: assign(net, "Wards", False), lambda: NetParams.set(net, "beds", 2)):
            with pytest.raises(PetritypeError) as refused:
                change()
            met.append(refused.value)

    def visit(held: Net) -> PassOn:
        return PassOn(held)

    async def go() -> None:
        if who == "an observer":
            NetOperations.observe(net, tries, stop_on_failure=True)
            NestedNets.put(net, "Desk", [2])
        elif who == "a control":
            with pytest.raises(PetritypeError):
                apply_control(RunContext(net=net), ControlSpec(node="Desk", kind="button", label="Turn", to_command=tries), None)
        elif who == "the program, of a net that a firing holds":
            town = NetOperations.build([
                Place("Clinics", Net, [net], nested=True, autonomous=False),
                Transition("Visit", visit, waits_for_launch=True, inputs=[Arcs.take("held", "Clinics")],
                           outputs=[Arcs.output("held", "Clinics", passes_on="held")]),
            ], exposed=True)
            await NetOperations.fire(town, "Visit")
            tries()
        else:
            guard = Guards.function(lambda held: tries() is None, name="tries") if who == "a guard" else None
            town = NetOperations.build([
                Place("Clinics", Net, [net], nested=True, autonomous=False),
                Transition("Visit", lambda held: tries() or PassOn(held), inline=True, guard=guard,
                           inputs=[Arcs.take("held", "Clinics")], outputs=[Arcs.output("held", "Clinics", passes_on="held")]),
            ], exposed=True)
            with contextlib.suppress(PetritypeError):
                await NetOperations.fire(town, "Visit")

    asyncio.run(go())
    assert len(met) >= 2
    ours, theirs = met[:2]
    assert type(ours) is type(theirs)
    assert ours.act == CHANGING.format("Wards")  # type: ignore[attr-defined]
    assert str(ours).replace(ours.act, "...") == str(theirs).replace(theirs.act, "...")  # type: ignore[attr-defined]
    assert autonomous(net)["Wards"] is True and net.params == {"beds": 1}


def test_a_change_two_nets_down_is_seen_by_the_next_step_from_the_outermost():
    """The nets between were found to have nothing to fire, and are asked again."""
    floor = NetOperations.build([
        Place("Beds", int, [1]), Place("Made", int),
        Transition("Make", lambda bed: bed, inline=True, inputs=[Arcs.take("bed", "Beds")], outputs=[Arcs.output("made", "Made")]),
    ])
    house = NetOperations.build([SubnetPlace("Floor", floor, autonomous=False)])
    street = NetOperations.build([SubnetPlace("House", house)])
    assert asyncio.run(NetOperations.fire(street)) is None
    assign(house, "Floor", True)
    fired = asyncio.run(NetOperations.fire(street))
    assert fired is not None and fired.transition == "Make" and floor.place("Made").tokens == [1]
