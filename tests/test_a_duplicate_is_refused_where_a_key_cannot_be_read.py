"""A duplicate in which a key of a token cannot be read is refused as a restore of the
original's save is (``rules/from-outside.md`` 15): the same kind of error, the same
sentence but for ``a duplicate`` in place of ``a load``, every reason at once, and the
original as it was. A copy, ``NestedNets.duplicate`` and a pickle are all duplicates."""

import asyncio
import copy
import pickle
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, PrivateAttr

from petritype import (
    Arcs, Key, KeyFailedError, Net, NestedNets, NetJson, NetOperations, Place, Query, SubnetPlace, Templates, Transition,
    TypeMismatchError,
)

COPIES = {
    "a deep copy": copy.deepcopy, "a shallow copy": copy.copy, "model_copy": lambda net: net.model_copy(),
    "a duplicate": NestedNets.duplicate, "a pickle": lambda net: pickle.loads(pickle.dumps(net)),
}
asked: list[int] = []


def at_the_door(cabin: Net) -> int:
    waiting = len(cabin.place("Door").tokens)
    asked.append(waiting)
    if waiting > 2:
        raise RuntimeError(f"{waiting} at the door")
    return waiting


def at_the_berths_door(ferry: Net) -> int:
    return at_the_door(ferry.place("Berth").tokens[0])


def seat(person: int) -> int:
    return person


class Van(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    ferry: Net
    spare: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"ferry": self.ferry, "spare": self.spare}


def cabin() -> Net:
    return NetOperations.build([
        Place("Door", int, [1]), Place("Seats", int),
        Transition("Sit", seat, inputs=[Arcs.take("person", "Door")], outputs=[Arcs.output("person", "Seats")],
                   waits_for_launch=True, inline=True),
    ], template="Dup Cabin", exposed=True)


def berth(name: str, count: int = 1) -> Place:
    return Place(name, Net, [Templates.build("Dup Cabin") for _ in range(count)], nested=True, stepping="passive",
                 keys={"waiting": Key(at_the_door, kind=int)})


def ferry() -> Net:
    return NetOperations.build([berth("Berth")], template="Dup Ferry", exposed=True)


def harbour() -> Net:
    """A ferry at sea, one that is a subnet, two cabins on the quay, and a van with two ferries."""
    return NetOperations.build([
        Place("Sea", Net, [Templates.build("Dup Ferry")], nested=True, stepping="passive",
              keys={"waiting": Key(at_the_berths_door, kind=int)}),
        SubnetPlace("Dock", Templates.build("Dup Ferry")),
        berth("Quay", 2),
        Place("Vans", Van, [Van(ferry=Templates.build("Dup Ferry"), spare=Templates.build("Dup Ferry"))], nested=True,
              stepping="passive"),
    ], template="Dup Harbour", exposed=True)


CABINS = {
    "quay": lambda net: net.place("Quay").tokens[0],
    "quay, the second": lambda net: net.place("Quay").tokens[1],
    "dock": lambda net: net.subnet("Dock").place("Berth").tokens[0],
    "sea": lambda net: net.place("Sea").tokens[0].place("Berth").tokens[0],
    "van": lambda net: net.place("Vans").tokens[0].ferry.place("Berth").tokens[0],
    "van, the spare": lambda net: net.place("Vans").tokens[0].spare.place("Berth").tokens[0],
}


@pytest.fixture(autouse=True)
def templates():
    built = {"Dup Cabin": cabin, "Dup Ferry": ferry, "Dup Harbour": harbour}
    for name, factory in built.items():
        Templates.register(name, factory)
    asked.clear()
    yield
    for name in built:
        Templates.forget(name)


def crowded(*cabins: str) -> Net:
    """A harbour with three at the door of each of ``cabins``, whose key can then not be read."""
    net = Templates.build("Dup Harbour")
    for name in cabins:
        with pytest.raises(KeyFailedError):
            NestedNets.put(CABINS[name](net), "Door", [2, 3])
    return net


def refused(duplicate: Any) -> Any:
    with pytest.raises((KeyFailedError, TypeMismatchError)) as raised:
        duplicate()
    return raised.value


def told(refusal: Any) -> list[tuple]:
    return [(type(each), each.place, getattr(each, "key", None), each.act) for each in (refusal, *refusal.also)]


FAILED = "cannot be read: its function raised RuntimeError: 3 at the door"
QUAY = f"key 'waiting' of a token in 'Quay' {FAILED}"
BERTH = f"key 'waiting' of a token in 'Berth' {FAILED}"
IN_A_TOKEN = f"Value error, not a saved net: a duplicate is refused: {BERTH}"


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.parametrize("cabins, words", [
    (["quay"], f"a duplicate is refused: {QUAY}"),
    (["quay", "quay, the second"], f"a duplicate is refused: {QUAY}; also, {QUAY}"),
    (["dock"], f"a duplicate of subnet place 'Dock' is refused: {BERTH}"),
    (["sea"], f"a duplicate is refused: a token of 'Sea' does not decode as {Net}: {IN_A_TOKEN}"),
    (["van"], f"a duplicate is refused: a token of 'Vans' does not decode as {Van}: {IN_A_TOKEN}"),
    (["van", "van, the spare"], f"a duplicate is refused: a token of 'Vans' does not decode as {Van}: {IN_A_TOKEN}"),
    (list(CABINS), (
        f"a duplicate is refused: a token of 'Sea' does not decode as {Net}: {IN_A_TOKEN}; also, a token of 'Vans' does "
        f"not decode as {Van}: {IN_A_TOKEN}; also, in subnet place 'Dock': {BERTH}; also, {QUAY}; also, {QUAY}"
    )),
], ids=lambda value: ", ".join(value) if isinstance(value, list) else "")
def test_a_duplicate_is_refused_as_a_restore_is(cabins, words, how):
    net = crowded(*cabins)
    duplicate = refused(lambda: COPIES[how](net))
    restore = refused(lambda: NetJson.restore(NetJson.save(net)))
    assert str(duplicate) == words == str(restore).replace("a load", "a duplicate")
    assert told(duplicate) == [
        (kind, place, key, act.replace("a load", "a duplicate")) for kind, place, key, act in told(restore)
    ]


def test_its_cause_is_the_key_s_failure_and_that_of_the_function():
    quay, sea = refused(lambda: copy.deepcopy(crowded("quay"))), refused(lambda: copy.deepcopy(crowded("sea")))
    assert type(quay.__cause__) is RuntimeError and str(quay.__cause__) == "3 at the door"
    assert type(sea.__cause__) is KeyFailedError and type(sea.__cause__.__cause__) is RuntimeError


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.counts_calls
def test_the_original_is_as_it_was(how):
    """A firing reserved in the very cabin, which the duplicate would undo, included."""
    net = Templates.build("Dup Harbour")
    cabin = CABINS["sea"](net)
    asyncio.run(NetOperations.fire(cabin, "Sit"))
    with pytest.raises(KeyFailedError):
        NestedNets.put(cabin, "Door", [2, 3, 4])
    before = (net.export_marking(), Query.matches(net), [place.token_ids for place in net.places if isinstance(place, Place)])
    counts = [each._changes for each in (net, net.place("Sea").tokens[0], cabin)]
    asked.clear()
    refused(lambda: COPIES[how](net))
    assert asked == [4], "asked once, of the duplicate: the token of 'Sea' that carries it is asked for no key"
    assert [each._changes for each in (net, net.place("Sea").tokens[0], cabin)] == counts
    after = (net.export_marking(), Query.matches(net), [place.token_ids for place in net.places if isinstance(place, Place)])
    assert after == before and asked == [4], "a read of the original asks nothing"
    assert [firing.transition for firing in NetOperations.firings_reserved(cabin)] == ["Sit"]
    assert cabin.place("Door").tokens == [2, 3, 4]


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.parametrize("cabin, kind", [("quay", KeyFailedError), ("sea", TypeMismatchError)])
def test_a_key_that_fails_only_with_a_firing_never_made_refuses_too(cabin, kind, how):
    """Two at the door, one reserved: three in the duplicate, and in a restore."""
    net = Templates.build("Dup Harbour")
    asyncio.run(NetOperations.fire(CABINS[cabin](net), "Sit"))
    NestedNets.put(CABINS[cabin](net), "Door", [2, 3])
    restore = refused(lambda: NetJson.restore(NetJson.save(net)))
    duplicate = refused(lambda: COPIES[how](net))
    assert type(duplicate) is kind and str(duplicate) == str(restore).replace("a load", "a duplicate")


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.counts_calls
def test_a_duplicate_asks_the_keys_that_changed_and_a_later_read_asks_none(how):
    net = Templates.build("Dup Harbour")
    asyncio.run(NetOperations.fire(CABINS["sea"](net), "Sit"))
    asked.clear()
    made = COPIES[how](net)
    assert asked == [1, 1], "the cabin's in its ferry, and the ferry's at sea, the innermost first"
    assert sorted(match.keys["waiting"] for match in Query.matches(made, places=["Sea", "Quay"])) == [1, 1, 1]
    assert asked == [1, 1]


@pytest.mark.parametrize("how", COPIES)
def test_a_key_that_can_be_read_again_is_had_by_the_duplicate(how, monkeypatch):
    """A function that failed once, which the rules do not allow, answers as a restore asks it."""
    net = crowded("quay")
    monkeypatch.setitem(net.place("Quay").__dict__, "keys", {"waiting": Key(count_at_the_door, kind=int)})
    made = COPIES[how](net)
    assert sorted(match.keys["waiting"] for match in Query.matches(made, places=["Quay"])) == [1, 3]
    assert sorted(len(match.keys) for match in Query.matches(net, places=["Quay"])) == [0, 1]


def count_at_the_door(cabin: Net) -> int:
    return len(cabin.place("Door").tokens)


class Trailer(BaseModel):
    """A token that does not say it carries a net, as ``Van`` does; a save writes the net with it."""
    model_config = ConfigDict(arbitrary_types_allowed=True)
    ferries: dict[str, list[Net]]


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.parametrize("place_type, token", [
    (Net, lambda ferry: ferry), (Trailer, lambda ferry: Trailer(ferries={"front": [Templates.build("Dup Ferry"), ferry]})),
])
def test_a_net_in_a_token_of_a_place_not_declared_to_hold_nets_refuses_too(place_type, token, how):
    def yard() -> Net:
        return NetOperations.build([Place("Yard", place_type)], template="Dup Yard", exposed=True)

    Templates.register("Dup Yard", yard)
    try:
        net, ferry = yard(), Templates.build("Dup Ferry")
        NestedNets.put(net, "Yard", [token(ferry)])
        with pytest.raises(KeyFailedError):
            NestedNets.put(ferry.place("Berth").tokens[0], "Door", [2, 3])
        restore = refused(lambda: NetJson.restore(NetJson.save(net)))
    finally:
        Templates.forget("Dup Yard")
    duplicate = refused(lambda: COPIES[how](net))
    assert str(duplicate) == str(restore).replace("a load", "a duplicate")
    assert str(duplicate) == f"a duplicate is refused: a token of 'Yard' does not decode as {place_type}: {IN_A_TOKEN}"


def test_a_token_that_holds_itself_is_duplicated():
    around: list = [1]
    around.append(around)
    [made] = copy.deepcopy(NetOperations.build([Place("Rings", list, [around])])).place("Rings").tokens
    assert made[1] is made and made is not around


class Crate:
    """A token that is no model, and says that it carries a net."""

    def __init__(self, ferry: Net):
        self.ferry = ferry

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"ferry": self.ferry}


class Sealed(BaseModel):
    """A model that carries a net in no field of its own."""
    _ferry: Net = PrivateAttr()

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"ferry": self._ferry}


def sealed(ferry: Net) -> Sealed:
    token = Sealed()
    token._ferry = ferry
    return token


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.parametrize("kind, token", [(Crate, Crate), (Sealed, sealed)])
def test_a_net_that_a_token_of_any_class_carries_refuses_too(kind, token, how):
    """A net no save writes, since its place has no JSON form, or its template none."""
    ferry = NetOperations.build([berth("Berth")], exposed=True)
    net = NetOperations.build([Place("Crates", kind, [token(ferry)], nested=True)], exposed=True)
    with pytest.raises(KeyFailedError):
        NestedNets.put(ferry.place("Berth").tokens[0], "Door", [2, 3])
    assert str(refused(lambda: COPIES[how](net))) == (
        f"a duplicate is refused: a token of 'Crates' does not decode as {kind}: {IN_A_TOKEN}"
    )


def test_a_reason_met_in_a_subnet_names_its_subnet_places():
    coast = NetOperations.build([
        Place("Far", Net, [Templates.build("Dup Ferry")], nested=True, stepping="passive"),
        SubnetPlace("Harbour", Templates.build("Dup Harbour")),
    ], template="Dup Coast", exposed=True)
    Templates.register("Dup Coast", lambda: NetOperations.build([
        Place("Far", Net, nested=True, stepping="passive"), SubnetPlace("Harbour", Templates.build("Dup Harbour")),
    ], template="Dup Coast", exposed=True))
    harbour = coast.subnet("Harbour")
    for cabin in (coast.place("Far").tokens[0].place("Berth").tokens[0], CABINS["sea"](harbour), CABINS["dock"](harbour)):
        with pytest.raises(KeyFailedError):
            NestedNets.put(cabin, "Door", [2, 3])
    try:
        restore = refused(lambda: NetJson.restore(NetJson.save(coast)))
    finally:
        Templates.forget("Dup Coast")
    duplicate = refused(lambda: copy.deepcopy(coast))
    assert str(duplicate) == str(restore).replace("a load", "a duplicate") == (
        f"a duplicate is refused: a token of 'Far' does not decode as {Net}: {IN_A_TOKEN}; also, in subnet place "
        f"'Harbour': a token of 'Sea' does not decode as {Net}: {IN_A_TOKEN}; also, in subnet place 'Harbour': in "
        f"subnet place 'Dock': {BERTH}"
    )
    assert [each.act for each in (duplicate, *duplicate.also)] == [
        "a duplicate", "a duplicate of subnet place 'Harbour'", "a duplicate of subnet place 'Dock' of subnet place 'Harbour'",
    ]


@pytest.mark.parametrize("cabin", ["van", "van, the spare"])
def test_a_token_duplicated_alone_is_refused_for_the_net_it_carries(cabin):
    [van] = crowded(cabin).place("Vans").tokens
    assert str(refused(lambda: NestedNets.duplicate(van))) == f"a duplicate is refused: {BERTH}"


def test_a_net_beside_the_one_that_fails_is_duplicated():
    net = crowded("quay")
    assert NestedNets.duplicate(CABINS["quay"](net)).place("Door").tokens == [1, 2, 3], "no key of its own fails"
    assert NestedNets.duplicate(net.subnet("Dock")).export_marking() == net.subnet("Dock").export_marking()
