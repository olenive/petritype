"""A write a transition function makes into a net its firing took, refused for several reasons
at once, tells them all in the order a write from outside a firing tells them
(``rules/from-outside.md`` 2, ``rules/nets-inside-nets.md`` 15): the first is raised into the
function and carries the others as ``also``, and whatever the function makes of it the
refusal, with all its reasons, is one failure of its firing's try. Whoever may change nothing
there, a guard, a placement function or a function on another net of its tree, is told that
alone."""

import asyncio
import datetime
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, BeingReadError, BeyondReachError, EncapsulatedNetError, Extend, Guards, HeldByFiringError, InFlightError, Key,
    KeyFailedError, NestedNets, Net, NetOperations, NoSuchTokenError, PassOn, PetritypeError, Place, Placement,
    PlaceFullError, Port, ReadOnlyError, RemovalBeyondReachError, Remove, RemovedAlreadyError, Replace, RunContext, Runner,
    SetParam, SetTokens, SubnetPlace, SwitchOff, Timings, TooFewTokensError, Transition, TryFailed, TypeMismatchError, UndeclaredReachError,
    petri_net,
)
from petritype.core.net_components import NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import by_control


def drain(net: Net, command: Any, strict: bool = True) -> int:
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=strict))


class Label:
    """A key function that keeps what it is asked, and cannot read a negative jar."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def __call__(self, jar: int) -> int:
        self.asked.append(jar)
        if jar < 0:
            raise ValueError(f"no label for {jar}")
        return jar


def bus() -> Net:
    """A net that ``Bays`` holds in a token: ``Drive`` waits for its launch."""
    return NetOperations.build([
        Place("Seats", int, [1], port=True), Place("Out", int),
        Transition("Drive", lambda seat: seat, inputs=[Arcs.take("seat", "Seats")],
                   outputs=[Arcs.output("out", "Out")], waits_for_launch=True),
    ], template="Bus")


def busy(net: Net, transition: str = "Drive") -> Net:
    """``net``, a firing of ``transition`` reserved in it."""
    assert asyncio.run(NetOperations.fire(net, transition)) is not None
    return net


def shed(label: Any = None, exposed: bool = False) -> Net:
    """``Shelf``, a port, holds 7, 8 and 9 of 5 at most, with a key; ``Weigh`` reads its
    oldest jar, waiting for its launch. ``Loft`` is no port and holds 1 at most. ``Bays``
    holds nets."""
    return NetOperations.build([
        Place("Shelf", int, [7, 8, 9], capacity=5, port=True, keys={"label": Key(label or Label(), kind=int)}),
        Place("Loft", int, [4], capacity=1),
        Place("Bays", Net, [bus(), bus()], port=True, nested=True, stepping="passive"),
        Place("Turns", int, [1]), SubnetPlace("Rack", NetOperations.build([Place("Bay", int, port=True)])),
        Transition("Weigh", lambda jar, turn: None, inputs=[Arcs.read("jar", "Shelf"), Arcs.take("turn", "Turns")],
                   waits_for_launch=True),
    ], exposed=exposed, params={"speed": 3}, template="Shed")


REACH = (Arcs.reach("Shelf", at_most=2, removes_at_most=2), Arcs.reach("Bays", at_most="any", removes_at_most="any"))


class Yard:
    """``Sort`` takes the shed, whose oldest jar is being weighed and whose oldest bus has a
    firing reserved where ``weighing``, does
    ``writes`` to it, catching each refusal, and passes the shed on."""

    def __init__(self, *writes: Callable[[Net], Any], the_shed: Any = None, reaches: Any = REACH, weighing: bool = False,
                 tries: int = 1, bad: int = 9) -> None:
        self.shed = the_shed if the_shed is not None else shed()
        self.caught: list[Exception] = []
        self.calls = 0
        self.told: list[TryFailed] = []

        def sort(shed: Net) -> PassOn[Net]:
            self.calls += 1
            for write in writes if self.calls <= bad else ():
                try:
                    write(shed)
                except Exception as error:
                    self.caught.append(error)
            return PassOn(shed)

        self.net = NetOperations.build([
            Place("Sheds", Net, [self.shed], nested=True, stepping="passive"),
            Transition("Sort", sort, inline=True, inputs=[Arcs.take("shed", "Sheds", reaches=reaches)],
                       outputs=[Arcs.output("out", "Sheds", passes_on="shed")],
                       **({"tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0))} if tries > 1 else {})),
        ])
        NetOperations.observe(self.net, lambda event, *_where: self.told.append(event) if isinstance(event, TryFailed) else None)
        if weighing:
            busy(self.shed, "Weigh")
            busy(self.shed.place("Bays").tokens[0])

    def fire(self) -> Any:
        firing = asyncio.run(NetOperations.fire(self.net, "Sort"))
        assert firing is not None and firing.outcome is not None
        return firing.outcome


def ids(net: Net, place: str) -> list[int]:
    return list(net.place(place).token_ids)


def kinds(refusal: Exception) -> list[type]:
    assert isinstance(refusal, PetritypeError)
    return [type(refusal), *(type(each) for each in refusal.also)]


def marking(net: Net) -> list:
    return [(place.name, list(place.tokens), list(place.token_ids)) for place in net.places if isinstance(place, Place)]


SHUT = [EncapsulatedNetError, UndeclaredReachError]
CASES: dict[str, tuple[Callable[[Net, Net], Any], list[type]]] = {
    "a put": (lambda net, _guest: NestedNets.put(net, "Shelf", ["x", -1, 1]),
              [TypeMismatchError, KeyFailedError, BeyondReachError, PlaceFullError]),
    "an Extend": (lambda net, _guest: drain(net, Extend("Shelf", ["x", -1, 1])),
                  [TypeMismatchError, KeyFailedError, BeyondReachError, PlaceFullError]),
    "a put at no port": (lambda net, _guest: NestedNets.put(net, "Loft", ["x"]), [TypeMismatchError, *SHUT, PlaceFullError]),
    "a take at no port": (lambda net, _guest: NestedNets.take(net, "Loft", 2), [*SHUT, TooFewTokensError]),
    "a Remove at no port": (lambda net, _guest: drain(net, Remove("Loft", 99)), [*SHUT, NoSuchTokenError]),
    "a SetTokens": (lambda net, _guest: drain(net, SetTokens("Shelf", ["x", -1, 1, 2, 3, 4])),
                    [TypeMismatchError, KeyFailedError, BeyondReachError, RemovalBeyondReachError, PlaceFullError, BeingReadError]),
    "a take": (lambda net, _guest: NestedNets.take(net, "Shelf", 3), [RemovalBeyondReachError, BeingReadError]),
    "a take of too many": (lambda net, _guest: NestedNets.take(net, "Shelf", 5),
                           [RemovalBeyondReachError, TooFewTokensError, BeingReadError]),
    "a take of busy nets": (lambda net, _guest: NestedNets.take(net, "Bays", 3), [TooFewTokensError, InFlightError]),
    "a put of a busy net": (lambda net, guest: NestedNets.put(net, "Bays", [5, guest]), [TypeMismatchError, InFlightError]),
    "a SetTokens of busy nets": (lambda net, guest: drain(net, SetTokens("Bays", [guest])), [InFlightError, InFlightError]),
}


@pytest.mark.parametrize("name", CASES)
def test_every_reason_is_told_in_its_order_and_fails_the_try_once(name: str):
    write, expected = CASES[name]
    guest = busy(bus())
    yard = Yard(lambda net: write(net, guest), weighing=True)
    before = marking(yard.shed)
    outcome = yard.fire()
    [refusal] = yard.caught
    assert kinds(refusal) == expected
    assert all(each.also == () for each in refusal.also)
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error.__cause__ is refusal and outcome.error.later is None
    assert marking(yard.shed) == before
    said = str(refusal)
    assert said.count("; also, ") == len(expected) - 1 and said.count("is refused") == 1, "one act, and each reason once"


@pytest.mark.parametrize("strict", [True, False], ids=["raised", "dropped"])
def test_a_command_fails_the_try_with_every_reason_raised_or_dropped(strict: bool):
    yard = Yard(lambda net: drain(net, Extend("Shelf", ["x", 1, 2]), strict))
    outcome = yard.fire()
    assert len(yard.caught) == strict and kinds(outcome.error.__cause__) == [TypeMismatchError, BeyondReachError, PlaceFullError]


@pytest.mark.parametrize("write, reason", [
    (lambda net: drain(net, Extend("Turns", ["x"]), False), EncapsulatedNetError),
    (lambda net: drain(net, Extend("Bays", [5]), False), UndeclaredReachError),
    (lambda net: (NestedNets.take(net, "Shelf"), drain(net, Remove("Shelf", ids(net, "Shelf")[0]), False)), RemovedAlreadyError),
], ids=["no port", "not in the reach", "removed already"])
def test_a_command_is_raised_though_dropped_ones_are_logged(write: Callable[[Net], Any], reason: type):
    """As before every reason was told, whichever of them leads."""
    yard = Yard(write, reaches=(Arcs.reach("Shelf", at_most=2, removes_at_most=2),))
    assert not yard.fire().landed
    [refusal] = yard.caught
    assert reason in kinds(refusal) or type(refusal).__name__ == reason.__name__


@pytest.mark.asyncio
async def test_what_holds_the_net_around_does_not_refuse_a_write_that_lands_with_its_firing():
    """``Sort`` in a subnet is in flight as a firing around comes to hold that subnet at its
    port: what ``Sort`` writes into the net it took lands all the same."""
    began, go_on = threading.Event(), threading.Event()

    def sort(crate: Net) -> PassOn[Net]:
        began.set()
        assert go_on.wait(5), "the test never let it go on"
        NestedNets.put(crate, "Seats", [2])
        return PassOn(crate)

    crate = bus()
    level = NetOperations.build([
        Place("Crates", Net, [crate], nested=True, stepping="passive"), Place("Door", int, [1], port=True),
        Transition("Sort", sort, inputs=[Arcs.take("crate", "Crates", reaches=("Seats",))],
                   outputs=[Arcs.output("out", "Crates", passes_on="crate")]),
    ])
    world = NetOperations.build([
        SubnetPlace("Level", level), Place("Days", int, [1]),
        Transition("Look", lambda door, day: None, inputs=[Arcs.read("door", Port("Level", "Door")), Arcs.take("day", "Days")],
                   waits_for_launch=True),
    ])
    firing = await NetOperations.fire(level, "Sort")
    assert firing is not None and await asyncio.to_thread(began.wait, 5)
    assert await NetOperations.fire(world, "Look") is not None
    go_on.set()
    [outcome] = await NetOperations.wait(level, [firing])
    assert outcome is not None and outcome.landed, outcome
    assert list(crate.place("Seats").tokens) == [1, 2]


def test_it_is_tried_again_and_the_failed_try_tells_every_reason():
    yard = Yard(lambda net: NestedNets.put(net, "Shelf", [1, 2, 3]), tries=2, bad=1)
    assert yard.fire().landed
    [failed] = yard.told
    assert failed.kind == "transition_function" and failed.error == (
        "BeyondReachError: a put into place 'Shelf' is refused: input arc 'shed' reaches place 'Shelf' of net 'Shed' with "
        "0..2, and the transition function would put 3 there. Put no more, or declare a higher most on the reach "
        "(Arcs.reach); also, place 'Shelf' has a capacity of 5 and holds 3, so it has room for 2 and not for 3"
    )


def test_a_reach_error_keeps_what_it_refused_as_fields():
    def write(net: Net) -> None:
        NestedNets.take(net, "Shelf")
        NestedNets.put(net, "Shelf", [1])

    yard = Yard(write, lambda net: NestedNets.put(net, "Shelf", [2, 3]), lambda net: NestedNets.take(net, "Shelf", 2))
    yard.fire()
    put, take = yard.caught
    assert isinstance(put, BeyondReachError) and isinstance(put, ValueError)
    assert (put.net, put.place, put.act, put.transition, put.arc) == ("Shed", "Shelf", "a put into place 'Shelf'", "Sort", "shed")
    assert (put.most, put.put, put.adding) == (2, 1, 2)
    assert isinstance(take, RemovalBeyondReachError) and isinstance(take, ValueError)
    assert (take.net, take.place, take.act, take.transition, take.arc) == (
        "Shed", "Shelf", "a take from place 'Shelf'", "Sort", "shed",
    )
    assert (take.most, take.removed, take.removing) == (2, 1, 2)


def test_an_entry_that_states_no_put_or_no_removal_has_a_most_of_none():
    reaches = (Arcs.reach("Shelf", removes_at_most=2), Arcs.reach("Bays"))
    yard = Yard(lambda net: NestedNets.put(net, "Shelf", [1, 2, 3]), lambda net: NestedNets.take(net, "Bays"), reaches=reaches,
                weighing=True)
    yard.fire()
    put, take = yard.caught
    assert isinstance(put, BeyondReachError) and (put.most, put.put, put.adding) == (0, 0, 3)
    assert kinds(put) == [BeyondReachError, PlaceFullError]
    assert isinstance(take, RemovalBeyondReachError) and (take.most, take.removed, take.removing) == (0, 0, 1)
    assert kinds(take) == [RemovalBeyondReachError, InFlightError]


class Van:
    """A token of no place of the shed, which carries a net."""

    def __init__(self, load: Net) -> None:
        self.load = load

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"load": self.load}


@pytest.mark.parametrize("write", [
    lambda net, van: NestedNets.put(net, "Bays", [van]), lambda net, van: drain(net, Extend("Bays", [van])),
], ids=["put", "Extend"])
def test_a_token_of_another_type_is_told_for_its_type_alone_whatever_it_carries(write: Callable[[Net, Van], Any]):
    van = Van(busy(bus()))
    yard = Yard(lambda net: write(net, van))
    assert not yard.fire().landed
    [refusal] = yard.caught
    assert kinds(refusal) == [TypeMismatchError]


# --- a token removed already -------------------------------------------------------------------------


def test_a_token_removed_already_stands_with_the_place_as_the_function_s_writes_leave_it():
    """Beyond the reach first, then each token removed already, then a token that is read."""
    def twice(net: Net) -> None:
        seven, eight, nine = ids(net, "Shelf")
        NestedNets.remove(net, "Shelf", eight)
        NestedNets.remove(net, "Shelf", nine)
        NestedNets.take(net, "Shelf", 3)

    yard = Yard(twice, weighing=True)
    outcome = yard.fire()
    [refusal] = yard.caught
    beyond, again, once_more, read = [refusal, *refusal.also]  # pyright: ignore[reportAttributeAccessIssue]
    assert isinstance(beyond, RemovalBeyondReachError) and isinstance(read, BeingReadError)
    assert [str(each).split(" already")[0] for each in (again, once_more)] == [
        f"a take from place 'Shelf' is refused: this transition function removed token {token} of place 'Shelf'"
        for token in ids(yard.shed, "Shelf")[1:]
    ]
    assert isinstance(again, RemovedAlreadyError) and isinstance(again, ValueError)
    eight = ids(yard.shed, "Shelf")[1]
    assert (again.place, again.token, again.act) == ("Shelf", eight, "a take from place 'Shelf'")
    assert outcome.error.__cause__ is refusal


def test_a_token_removed_already_may_lead_and_its_type_is_told():
    def twice(net: Net) -> None:
        NestedNets.remove(net, "Shelf", ids(net, "Shelf")[1])
        NestedNets.take(net, "Shelf", 2)

    reaches = (Arcs.reach("Shelf", removes_at_most="any"),)
    yard = Yard(twice, weighing=True, reaches=reaches, tries=2, bad=1)
    assert yard.fire().landed
    [failed] = yard.told
    assert failed.error.startswith("RemovedAlreadyError: a take from place 'Shelf' is refused: this transition function removed token ")
    assert "; also, firing 1 of transition 'Weigh' reads token " in failed.error


def test_a_set_after_a_removal_counts_the_removed_token_as_gone_once():
    """One jar of three removed, six given for the two left where five fit."""
    def twice(net: Net) -> None:
        NestedNets.remove(net, "Shelf", ids(net, "Shelf")[0])
        drain(net, SetTokens("Shelf", [1, 2, 3, 4, 5, 6]))

    yard = Yard(twice, reaches=(Arcs.reach("Shelf", at_most=5, removes_at_least=3),))
    yard.fire()
    [refusal] = yard.caught
    beyond, again, full = [refusal, *refusal.also]  # pyright: ignore[reportAttributeAccessIssue]
    assert isinstance(beyond, BeyondReachError) and "already" in str(again)
    assert isinstance(full, PlaceFullError) and (full.held, full.adding) == (2, 4)


# --- what a refused write asks ------------------------------------------------------------------------


@pytest.mark.parametrize("write", [
    lambda net, jars: NestedNets.put(net, "Shelf", jars), lambda net, jars: drain(net, Extend("Shelf", jars)),
    lambda net, jars: drain(net, SetTokens("Shelf", jars)),
], ids=["a put", "an Extend", "a SetTokens"])
def test_a_refused_write_asks_each_key_once_and_nothing_an_accepted_one_does_not(write: Callable[[Net, list], Any]):
    def asked(jars: list, reaches: Any) -> tuple[list[int], bool]:
        label = Label()
        the_shed = shed(label)
        if reaches is not None:
            NestedNets.take(the_shed, "Shelf", 3)
        label.asked.clear()
        yard = Yard(lambda net: write(net, jars), the_shed=the_shed, reaches=reaches or REACH)
        yard.fire()
        return label.asked, not yard.caught

    assert asked([1, 2], (Arcs.reach("Shelf", at_most=2, removes_at_most="any"),)) == ([1, 2], True)
    assert asked([1, -2, -3], None) == ([1, -2, -3], False), "each once, for all the reasons"
    assert asked(["x", 5], None) == ([5], False), "none of a token of another type"


def test_a_key_that_asks_for_a_change_is_told_among_the_reasons_and_not_apart():
    """The key's own refusal is one of the write's reasons, so the write is one failure,
    told by the reason that leads."""
    made: list[Net] = []

    def meddles(jar: int) -> int:
        if jar < 0:
            NestedNets.put(made[0], "Loft", [1])
        return jar

    made.append(shed(meddles))
    yard = Yard(lambda net: NestedNets.put(net, "Shelf", ["x", -1, -2]), the_shed=made[0])
    outcome = yard.fire()
    [refusal] = yard.caught
    assert kinds(refusal) == [TypeMismatchError, ReadOnlyError, ReadOnlyError, BeyondReachError, PlaceFullError]
    assert outcome.error.__cause__ is refusal


def test_the_first_refused_write_is_what_the_firing_keeps():
    yard = Yard(lambda net: NestedNets.put(net, "Shelf", ["x"]), lambda net: NestedNets.take(net, "Loft", 5))
    outcome = yard.fire()
    first, second = yard.caught
    assert outcome.error.__cause__ is first and outcome.error.later is None
    assert kinds(second) == [*SHUT, TooFewTokensError], "the second is told to the function alone"


# --- told alone --------------------------------------------------------------------------------------


@pytest.mark.parametrize("place", ["Shelf", "Loft", "Attic"])
@pytest.mark.parametrize("write", [
    lambda net, place: NestedNets.replace(net, place, 99, "x"), lambda net, place: drain(net, Replace(place, 99, "x")),
], ids=["a replacement", "a Replace"])
def test_a_function_replaces_no_token_whatever_place_it_names(write: Callable[[Net, str], Any], place: str):
    yard = Yard(lambda net: write(net, place))
    outcome = yard.fire()
    [refusal] = yard.caught
    assert type(refusal) is ValueError and "a transition function changes a token of a net it took by taking it" in str(refusal)
    assert outcome.error.__cause__ is refusal


DEEPER = {
    "a put": lambda net: NestedNets.put(net, "Bay", ["x"]), "an Extend": lambda net: drain(net, Extend("Bay", ["x"])),
    "a take": lambda net: NestedNets.take(net, "Bay", 5), "a Remove": lambda net: drain(net, Remove("Bay", 99)),
    "a replacement": lambda net: NestedNets.replace(net, "Attic", 9, "x"),
}


@pytest.mark.parametrize("name", DEEPER)
def test_a_net_inside_the_one_it_took_is_told_alone(name: str):
    yard = Yard(lambda net: DEEPER[name](net.place_named("Rack").subnet))
    outcome = yard.fire()
    [refusal] = yard.caught
    assert isinstance(refusal, EncapsulatedNetError) and refusal.deeper and refusal.also == ()
    assert outcome.error.__cause__ is refusal


def test_a_port_of_a_subnet_inside_is_deeper_too():
    yard = Yard(lambda net: NestedNets.put(net, Port("Rack", "Bay"), ["x"]))
    yard.fire()
    [refusal] = yard.caught
    assert isinstance(refusal, EncapsulatedNetError) and refusal.deeper and refusal.also == ()


WRONG: dict[str, Callable[[Net], Any]] = {
    "a put": lambda net: NestedNets.put(net, "Shelf", ["x"]),
    "a put at no place": lambda net: NestedNets.put(net, "Attic", ["x"]),
    "a take": lambda net: NestedNets.take(net, "Shelf", 9),
    "a take of no number": lambda net: NestedNets.take(net, "Shelf", -1),
    "a removal": lambda net: NestedNets.remove(net, "Shelf", 99),
    "a replacement": lambda net: NestedNets.replace(net, "Shelf", 99, "x"),
    "an Extend": lambda net: drain(net, Extend("Shelf", ["x"])),
    "an Extend at no place": lambda net: drain(net, Extend("Attic", ["x"])),
    "an Extend of no list": lambda net: drain(net, Extend("Shelf", (1,))),  # pyright: ignore[reportArgumentType]
    "a SetTokens": lambda net: drain(net, SetTokens("Shelf", ["x"])),
    "a Remove": lambda net: drain(net, Remove("Shelf", "9")),  # pyright: ignore[reportArgumentType]
    "a Replace": lambda net: drain(net, Replace("Shelf", 99, "x")),
    "an Extend dropped": lambda net: drain(net, Extend("Shelf", ["x"]), strict=False),
    "a parameter": lambda net: NestedNets.set_param(net, "speed", "fast"),
    "a parameter it lacks": lambda net: NetParams.set(net, "height", 1),
    "a SetParam": lambda net: drain(net, SetParam("speed", "fast")),
    "a SetParam it lacks": lambda net: drain(net, SetParam("height", 1)),
    "a switch it lacks": lambda net: NetOperations.switch_off(net, "Sing"),
    "a SwitchOff it lacks": lambda net: drain(net, SwitchOff("Sing")),
}


@pytest.mark.parametrize("asks", ["the transition function", "the placement function", "the guard"])
@pytest.mark.parametrize("name", WRONG)
def test_who_may_change_nothing_there_is_told_that_alone(name: str, asks: str):
    """Whatever else is wrong with the write, and though what asked goes on from it."""
    made: list[Net] = []
    caught: list[Exception] = []

    def does(who: str) -> None:
        if who == asks:
            try:
                WRONG[name](made[0])
            except Exception as error:
                caught.append(error)

    def turns(turn: int) -> int:
        does("the transition function")
        return turn

    def places(turned: int) -> Placement:
        does("the placement function")
        return Placement([("out", turned)])

    def allows(turn: int) -> bool:
        does("the guard")
        return True

    label = Label()
    net = NetOperations.build([
        Place("Turns", int, [1]), Place("Turned", int), Place("Shelf", int, [7], keys={"label": Key(label, kind=int)}),
        Transition("Turn", turns, inputs=[Arcs.take("turn", "Turns")], outputs=[Arcs.output("out", "Turned")], inline=True,
                   guard=Guards.function(allows), placement_function=places),
    ], exposed=True, params={"speed": 3})
    made.append(net)
    label.asked.clear()
    if asks == "the guard":
        with pytest.raises(ReadOnlyError):
            asyncio.run(NetOperations.fire(net, "Turn"))
    else:
        firing = asyncio.run(NetOperations.fire(net, "Turn"))
        assert firing is not None and firing.outcome is not None
        assert firing.outcome.error is not None and firing.outcome.error.__cause__ is caught[0]
    refusal = caught[0]
    assert isinstance(refusal, ReadOnlyError) and refusal.also == () and refusal.asked == f"{asks} of transition 'Turn'"
    assert label.asked == []


@pytest.mark.parametrize("name", WRONG)
def test_a_function_that_only_read_the_net_is_told_that_alone(name: str):
    the_shed, caught = shed(), []

    def look(shed: Net, turn: int) -> None:
        try:
            WRONG[name](shed)
        except Exception as error:
            caught.append(error)

    net = NetOperations.build([
        Place("Sheds", Net, [the_shed], nested=True, stepping="passive"), Place("Turns", int, [1]),
        Transition("Look", look, inputs=[Arcs.read("shed", "Sheds"), Arcs.take("turn", "Turns")], inline=True),
    ])
    firing = asyncio.run(NetOperations.fire(net, "Look"))
    assert firing is not None and firing.outcome is not None and firing.outcome.error is not None
    cause = firing.outcome.error.__cause__
    assert type(cause) is HeldByFiringError and cause.also == () and cause.holder == "caller"
    assert caught == ([] if "dropped" in name else [cause])


@pytest.mark.parametrize("command", [Extend("Shelf", ["x"]), Remove("Attic", 1), SetParam("height", 1), SwitchOff("Sing")],
                         ids=lambda command: type(command).__name__)
def test_a_control_s_command_a_function_applies_to_the_net_it_took_is_told_alone(command: Any):
    yard = Yard(lambda net: drain(net, by_control(command)))
    outcome = yard.fire()
    [refusal] = yard.caught
    assert type(refusal) is HeldByFiringError and refusal.also == () and "by a control" in str(refusal)
    assert outcome.error.__cause__ is refusal


# --- on the wire --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_failed_and_the_log_tell_the_full_sentence_with_the_nets_as_requests_name_them():
    @petri_net(name="yard")
    def build() -> Net:
        return Yard(lambda net: NestedNets.put(net, "Loft", ["x"])).net

    owner = Owner(Registry.from_factories([build]))
    lines: list[dict] = []

    async def send(method: str, **params: Any) -> list[dict]:
        out = await owner.handle({"id": "1", "method": method, "params": params})
        answered, launches = list(out.lines), list(out.launches)
        while launches:
            out = await owner.completed(await launches.pop(0).coroutine)
            answered += out.lines
            launches += out.launches
        lines.extend(answered)
        return answered

    await send("load", net="yard")
    await send("fire", transition="Sort", wait=True)
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    [log] = (await send("get_log"))[-1]["result"]["entries"]
    named = failed["error"].split("; also, ")[1].split(" is encapsulated")[0]
    assert named.startswith("net 'Shed' (nested_id ")
    assert failed["kind"] == "transition_function" and log["error"] == failed["error"] == (
        f"TypeMismatchError: a put into place 'Loft' is refused: token 'x' does not match place 'Loft' type <class 'int'>; "
        f"also, {named} is encapsulated and place 'Loft' is not one of its ports, so from outside it is not written. To "
        f"make it land, start the net with the token in its definition, mark the place as a port, or declare the net exposed; "
        f"also, input arc 'shed' of transition 'Sort', which hands the transition function {named}, does not name place "
        f"'Loft' in its reaches, and a transition function changes only the places its arc reaches. Name it in the arc's "
        f"reaches, reaches=('Loft',), beside any it names already; also, place 'Loft' has a capacity of 1 and holds 1, so it "
        f"has room for 0 and not for 1"
    )
