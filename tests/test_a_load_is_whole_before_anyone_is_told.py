"""A load sets everything, in the net and in every net inside it, and only then tells anyone
(``rules/from-outside.md`` 8, 9 and 13): an observer told of it reads the whole loaded net, one
that stops on failure leaves it whole, at every depth, and hands its error to the caller, and
every other observer is told. So for each call that loads: ``NetJson.load_into``, a marking alone,
a restore and a net read as a model. A copy, a duplicate and a pickle tell no observer."""

import asyncio
import copy
import json
import pickle
from datetime import datetime, timedelta
from typing import Any, Callable, Iterator

import pytest
from pydantic import BaseModel, ValidationError

from petritype import (
    Arcs, Clock, Guards, NestedNets, Net, NetJson, NetOperations, Place, SubnetPlace,
    Templates, Timings, Transition, TypeMismatchError, petri_net,
)
from petritype.core.events import Nested, PathStep, Resynced
from petritype.core.net_components import TransitionStatuses

T0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00")


class Cart(BaseModel):
    """A token that carries a net, a ``Shed``."""

    shed: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"shed": self.shed}


def keep(n: int) -> int:
    return n


def parts(n: int) -> list[Any]:
    """What every net here has: a parameter, two places, a switch, counts and a place whose nets are driven or not."""
    return [
        Place("Tray", int, [n]), Place("Rack", int),
        Place("Box", Net, nested=True), Transition("A", keep, inline=True, inputs=[Arcs.take("n", "Tray")], outputs=[Arcs.output("n", "Rack")]),
        Transition("B", keep, inline=True, inputs=[Arcs.take("n", "Rack")], outputs=[Arcs.output("n", "Tray")]),
    ]


# The observers a template attaches to each net it builds from now on, by the template's name.
ATTACHED: dict[str, Callable[[Net], None]] = {}


def attached(net: Net) -> Net:
    assert net.template is not None
    if net.template in ATTACHED:
        ATTACHED[net.template](net)
    return net


def shelf() -> Net:
    return attached(NetOperations.build(parts(1), params={"p": 1}, template="Shelf", exposed=True))


def shed() -> Net:
    return attached(NetOperations.build(
        [SubnetPlace("Shelf", Templates.build("Shelf")), *parts(2)], params={"p": 1}, template="Shed", exposed=True,
    ))


def yard() -> Net:
    """Two sibling sheds, each with a shelf in it, and a cart that carries a third."""
    return attached(NetOperations.build([
        Place("Carts", Cart, [Cart(shed=Templates.build("Shed"))], nested=True),
        SubnetPlace("North", Templates.build("Shed")), SubnetPlace("South", Templates.build("Shed")), *parts(3),
    ], params={"p": 1}, template="Yard", exposed=True))


@pytest.fixture(autouse=True)
def templates() -> Iterator[None]:
    built = {"Shelf": shelf, "Shed": shed, "Yard": yard}
    for name, factory in built.items():
        Templates.register(name, factory)
    yield
    ATTACHED.clear()
    for name in built:
        Templates.forget(name)


def nets(net: Net) -> list[Net]:
    """``net`` and every net inside it."""
    inside = [net]
    for place in net.places:
        if isinstance(place, SubnetPlace):
            inside += nets(place.subnet)
        elif place.nested:
            inside += [each for token in place.tokens for inner in NestedNets.of(token).values() for each in nets(inner)]
    return inside


def alter(net: Net, by: int) -> Net:
    """``net`` with everything a save keeps changed, in it and in every net inside it: another
    marking, parameter, switch, autonomous place and count."""
    for number, each in enumerate(nets(net)):
        asyncio.run(NetOperations.fire(each, "A"))
        NestedNets.put(each, "Tray", [by + number, by + number + 1])
        NestedNets.set_param(each, "p", by + number)
        NetOperations.switch_off(each, "A" if by % 2 else "B")
        next(place for place in each.places if place.name == "Box").autonomous = by % 2 == 0
    return net


def saved() -> dict:
    return json.loads(json.dumps(NetJson.save(alter(yard(), 101))))


# Each call that loads into a net that lives, with what the net then saves as: a marking alone
# leaves the net's own parameters, switches, autonomous places and counts.
def whole(_before: dict, form: dict) -> dict:
    return form


def marking_alone(before: dict, form: dict) -> dict:
    return {**before, "marking": form["marking"]}


LOADS: dict[str, tuple[Callable[[Net, dict], Any], Callable[[dict, dict], dict]]] = {
    "load_into": (NetJson.load_into, whole),
    "NetJson.import_marking": (lambda net, form: NetJson.import_marking(net, form["marking"]), marking_alone),
    "Net.import_marking": (lambda net, form: net.import_marking(form["marking"]), marking_alone),
}
LOAD = pytest.mark.parametrize("load, gives", LOADS.values(), ids=LOADS)

SUBNET = {"North": (PathStep("North"),), "South": (PathStep("South"),)}
SHELF = PathStep("Shelf")
OWN = ["Tray", "Rack", "Box"]
# What a load of a yard tells, in order: each place, a subnet's in its subnet place's turn.
TOLD = [
    ((), "Carts"),
    *[(path + down, place) for path in SUBNET.values() for down in ((SHELF,), ()) for place in OWN],
    *[((), place) for place in OWN],
]


@LOAD
def test_an_observer_reads_the_whole_loaded_net_each_time_it_is_told(load: Callable, gives: Callable):
    net, form = alter(yard(), 10), saved()
    expected = gives(NetJson.save(net), form)
    told: list[tuple[Any, str]] = []

    def look(event: Any, path: tuple, inner: Net) -> None:
        assert isinstance(event, Resynced)
        told.append((path, event.place))
        assert NetJson.save(net) == expected
        assert NetJson.save(inner) == (NetJson.save(net) if not path else NetJson.save(inside(net, path)))

    NetOperations.observe(net, look, stop_on_failure=True)
    load(net, form)
    assert told == TOLD
    assert NetJson.save(net) == expected


def inside(net: Net, path: tuple[PathStep, ...]) -> Net:
    for step in path:
        found = net.subnet(step.place)
        assert found is not None
        net = found
    return net


@LOAD
def test_an_observer_of_a_net_inside_reads_the_whole_loaded_net(load: Callable, gives: Callable):
    net, form = alter(yard(), 10), saved()
    expected = gives(NetJson.save(net), form)
    seen: list[dict] = []
    for each in (inside(net, SUBNET["North"]), inside(net, (*SUBNET["North"], SHELF)), inside(net, SUBNET["South"])):
        NetOperations.observe(each, lambda _event, _path, _inner: seen.append(NetJson.save(net)), inside=False)
    load(net, form)
    assert seen == [expected] * 9


def test_an_observer_reads_no_last_landing_and_a_round_robin_that_starts_afresh():
    """What a load clears is cleared before it is told, too."""
    net, form = alter(yard(), 10), saved()
    assert net.last_landed == "A"
    net._last_pick, net._last_turn = 1, 1
    seen: list[Any] = []
    NetOperations.observe(net, lambda *_told: seen.append((net.last_landed, net._last_pick, net._last_turn)))
    NetJson.load_into(net, form)
    assert set(seen) == {(None, None, None)}


class Refused(Exception):
    pass


@LOAD
@pytest.mark.parametrize("path", [(), SUBNET["North"], (*SUBNET["North"], SHELF), SUBNET["South"], (*SUBNET["South"], SHELF)], ids=str)
def test_an_observer_that_stops_on_failure_leaves_the_load_whole_at_every_depth(load: Callable, gives: Callable, path: tuple):
    net, form = alter(yard(), 10), saved()
    expected = gives(NetJson.save(net), form)
    before: list[tuple[Any, str]] = []
    after: list[tuple[Any, str]] = []
    failing: list[str] = []

    def fail(event: Any, _path: tuple, _inner: Net) -> None:
        failing.append(event.place)
        raise Refused(event.place)

    NetOperations.observe(net, lambda event, path, _inner: before.append((path, event.place)))
    NetOperations.observe(inside(net, path), fail, inside=False, stop_on_failure=True)
    NetOperations.observe(net, lambda event, path, _inner: after.append((path, event.place)))
    with pytest.raises(Refused) as raised:
        load(net, form)
    places = [place for at, place in TOLD if at == path]
    assert failing == places, "called once for each place, though it failed for the first"
    assert before == after == TOLD, "every other observer is told of all of it, once"
    assert str(raised.value) == places[0], "the first error goes to the caller"
    assert raised.value.__notes__ == [
        f"petritype: another observer raised too: Refused: {place}" for place in places[1:]
    ]
    assert NetJson.save(net) == expected
    assert inside(net, path).observer_failures == len(places)


def test_an_observer_that_fails_by_default_leaves_the_load_whole_and_raises_nothing():
    net, form = alter(yard(), 10), saved()

    def fail(*_told: Any) -> None:
        raise Refused()

    NetOperations.observe(net, fail)
    NetJson.load_into(net, form)
    assert NetJson.save(net) == form and net.observer_failures == len(TOLD)


@pytest.mark.parametrize("load, gives", LOADS.values(), ids=LOADS)
def test_a_load_into_a_net_a_token_carries_is_whole_too(load: Callable, gives: Callable):
    net = alter(yard(), 10)
    carried = net.place("Carts").tokens[0].shed
    form = saved()["marking"]["Carts"][0]["shed"]
    expected = gives(NetJson.save(carried), form)
    told: list[tuple[int, str]] = []

    def fail(event: Any, path: tuple, _inner: Net) -> None:
        assert NetJson.save(carried) == expected
        told.append((len(path), event.place))
        raise Refused()

    NetOperations.observe(net, fail, stop_on_failure=True)
    with pytest.raises(Refused):
        load(carried, form)
    assert told == [*[(2, place) for place in OWN], *[(1, place) for place in OWN]]
    assert NetJson.save(carried) == expected


def test_a_net_loaded_where_it_rests_is_not_told_again_as_its_token_moves():
    """Every change of the load was told, so its token's next move announces nothing of it."""
    net = NetOperations.build([
        Place("Here", Cart, [Cart(shed=Templates.build("Shed"))], nested=True), Place("There", Cart, nested=True),
        Transition("Roll", lambda cart: cart, inline=True, inputs=[Arcs.take("cart", "Here")], outputs=[Arcs.output("cart", "There")]),
    ], exposed=True)
    told: list[Any] = []
    NetOperations.observe(net, lambda event, path, _inner: told.append((type(event).__name__, len(path))))
    NetJson.load_into(net.place("Here").tokens[0].shed, NetJson.save(alter(Templates.build("Shed"), 7)))
    assert told and all(each == ("Resynced", 2) or each == ("Resynced", 1) for each in told)
    told.clear()
    asyncio.run(NetOperations.fire(net, "Roll"))
    assert told == [("Launched", 0), ("Landed", 0)]


def test_the_record_holds_a_load_as_it_was_told():
    net = yard()
    net.record_events = True
    NetJson.load_into(net, saved())
    told: list[Any] = net.drain_events()
    assert all(isinstance(each.event if isinstance(each, Nested) else each, Resynced) for each in told)
    held = [(each.path, each.event.place) if isinstance(each, Nested) else ((), each.place) for each in told]
    assert len(held) == len(TOLD)
    for path in {path for path, _place in TOLD}:
        assert [each for each in held if each[0] == path] == [each for each in TOLD if each[0] == path]


# --- what a load asks of the designer's functions, and when ---


@pytest.mark.counts_calls
def test_what_a_load_asks_of_a_designer_is_asked_before_it_changes_anything_or_once_it_is_whole():
    """A token's keys before anything changes; a guard and a timing once the net is whole, before
    any observer; the keys of the token that carries the net loaded once the load is told."""
    asked: list[tuple[str, Any]] = []
    top: list[Net] = []

    def note(what: str) -> None:
        if top:
            asked.append((what, NetJson.save(top[0])))

    def key(n: int) -> int:
        note("key")
        return n

    def guard(n: int) -> bool:
        note("guard")
        return True

    def due(since: datetime, p: int) -> datetime:
        note("timing")
        return since + timedelta(minutes=p)

    def carrier_key(cart: Cart) -> int:
        note("carrier's key")
        return cart.shed.params["p"]

    @petri_net("Clocked")
    def clocked() -> Net:
        return NetOperations.build([
            Place("In", int, [1], keys={"n": key}), Place("Out", int),
            Transition("Go", keep, inputs=[Arcs.take("n", "In")], outputs=[Arcs.output("n", "Out")],
                       guard=Guards.function(guard), timing=Timings.function(due)),
        ], params={"p": 1}, exposed=True, clock=Clock.simulated(T0, rate=0))

    try:
        source = clocked()
        NestedNets.set_param(source, "p", 5)
        NestedNets.put(source, "In", [8])
        form = NetJson.save(source)
        outer = NetOperations.build(
            [Place("Carts", Cart, [Cart(shed=clocked())], nested=True, keys={"p": carrier_key})],
            exposed=True, clock=Clock.simulated(T0, rate=0),
        )
        net = outer.place("Carts").tokens[0].shed
        before = NetJson.save(net)
        dues: list[Any] = []

        def look(_event: Any, _path: tuple, _inner: Net) -> None:
            note("observer")
            dues.append(TransitionStatuses.of(net, "Go").due)

        NetOperations.observe(outer, look)
        top.append(net)
        NetJson.load_into(net, form)
        top.clear()
        assert [what for what, _form in asked] == [
            "key", "key", "guard", "timing", "observer", "observer", "carrier's key",
        ]
        assert [each == before for _what, each in asked[:2]] == [True, True]
        assert [each == form for _what, each in asked[2:]] == [True] * 5
        assert dues == [T0 + timedelta(minutes=5)] * 2, "the due instant of the loaded net"
    finally:
        Templates.forget("Clocked")


def test_a_token_replaced_is_let_go_of_once_the_load_is_whole():
    """A finalizer is the designer's code too."""
    seen: list[Any] = []

    class Slip(BaseModel):
        n: int

        def __del__(self) -> None:
            if top:
                seen.append(NetJson.save(top[0]))

    top: list[Net] = []
    net = NetOperations.build([Place("Slips", Slip, [Slip(n=1)]), Place("Tray", int, [1])], params={"p": 1})
    form = {"marking": {"Tray": [5]}, "params": {"p": 5}, "switched_on": {}, "autonomous": {}, "counts": {}, "highest_firing": 0}
    top.append(net)
    NetJson.load_into(net, form)
    top.clear()
    assert seen == [{**form, "marking": {"Slips": [], "Tray": [5]}}]


# --- a new net ---


def observing(name: str, look: Callable, stop: bool = False) -> None:
    ATTACHED[name] = lambda net: void(NetOperations.observe(net, look, stop_on_failure=stop))


def void(_value: Any) -> None:
    return None


MAKES: dict[str, Callable[[dict], Net]] = {
    "restore": NetJson.restore, "a net read as a model": Net.model_validate,
    "JSON text read as a model": lambda form: Net.model_validate_json(json.dumps(form)),
}
MAKE = pytest.mark.parametrize("make", MAKES.values(), ids=MAKES)


@MAKE
def test_an_observer_a_template_attaches_reads_the_whole_restored_net(make: Callable[[dict], Net]):
    form = saved()
    made: list[Net] = []
    seen: list[dict] = []

    def look(event: Any, _path: tuple, _inner: Net) -> None:
        if isinstance(event, Resynced):
            seen.append(NetJson.save(made[0]))

    def attach(net: Net) -> None:
        made.append(net)
        NetOperations.observe(net, look)

    ATTACHED["Yard"] = attach
    net = make(form)
    assert net is made[0] and seen == [form] * len(TOLD)


@MAKE
def test_a_restore_an_observer_stops_was_whole_as_the_observer_was_told(make: Callable[[dict], Net]):
    """The caller gets the error, as the cause of a model's, and no net; what the template kept hold of is the whole net,
    which numbers its firings on from its counts, though its template fired it."""
    form = saved()
    made: list[Net] = []

    def fail(_event: Any, _path: tuple, _inner: Net) -> None:
        raise Refused()

    def attach(net: Net) -> None:
        made.append(net)
        for transition in ("A", "B", "A", "B"):
            asyncio.run(NetOperations.fire(net, transition))
        NetOperations.observe(net, fail, stop_on_failure=True)

    ATTACHED["Yard"] = attach
    with pytest.raises((Refused, ValidationError)) as raised:
        make(form)
    if isinstance(raised.value, ValidationError):
        assert isinstance(raised.value.errors()[0]["ctx"]["error"].__cause__, Refused)
    del ATTACHED["Yard"]
    assert NetJson.save(made[0]) == form
    [observation] = made[0]._observers
    NetOperations.unobserve(made[0], observation)
    NetOperations.switch_on(made[0], "A")
    firing = asyncio.run(NetOperations.fire(made[0], "A"))
    assert firing is not None and firing.id == 2


def test_a_net_a_token_brings_is_whole_as_its_template_s_observer_is_told_and_a_failure_changes_nothing():
    """The net a token carries is made as the form is read, before the load changes anything."""
    net, form = alter(yard(), 10), saved()
    before, carried = NetJson.save(net), form["marking"]["Carts"][0]["shed"]
    seen: list[dict] = []
    made: list[Net] = []

    def look(_event: Any, _path: tuple, _inner: Net) -> None:
        seen.append(NetJson.save(made[-1]))
        assert NetJson.save(net) == before

    def attach(each: Net) -> None:
        made.append(each)
        NetOperations.observe(each, look, stop_on_failure=True)

    ATTACHED["Shed"] = attach
    NetJson.load_into(net, form)
    assert seen == [carried] * 6

    def fail(*_told: Any) -> None:
        raise Refused()

    ATTACHED.clear()
    net = alter(yard(), 10)
    before = NetJson.save(net)
    observing("Shed", fail, stop=True)
    with pytest.raises(TypeMismatchError, match="Refused"):
        NetJson.load_into(net, form)
    assert NetJson.save(net) == before


@pytest.mark.parametrize("make", [
    copy.deepcopy, copy.copy, NestedNets.duplicate, lambda net: net.model_copy(), lambda net: pickle.loads(pickle.dumps(net)),
], ids=["deepcopy", "copy", "duplicate", "model_copy", "pickle"])
def test_a_copy_and_a_pickle_tell_no_observer(make: Callable[[Net], Net]):
    """The copy has none, in it or in a net inside it, so none can see it half made; the
    original's are told nothing."""
    net = alter(yard(), 10)
    told: list[Any] = []
    for each in nets(net):
        NetOperations.observe(each, lambda *event: told.append(event))
    for name in ("Yard", "Shed", "Shelf"):
        observing(name, lambda *event: told.append(event))
    made = make(net)
    assert told == [] and NetJson.save(made) == NetJson.save(net)
    assert [each._observers for each in nets(made)] == [[]] * len(nets(net))
