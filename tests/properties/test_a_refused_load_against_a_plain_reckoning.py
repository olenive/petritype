"""A load of a marking or of a saved form, held to a plain reckoning of the reasons it is
refused for (``rules/from-outside.md`` 2, 13, 14).

The net loaded, ``Yard``, has a place of numbers with a key and perhaps a capacity, ``P``, a
subnet ``South`` with such a place of its own, and a place of nets, ``Bins``. It may be the
subnet of a net around it, or rest in a place of one, itself exposed or not. Firings that wait
for their launch go on in the yard, in the subnet and in a net a token carries, and hold the
yard. What is given names what is not there or not, and holds tokens of another type, with a
key that cannot be read or whose net an arc could reserve no room in, parameters of another
kind or that are no data, and counts and switches that are malformed. The reckoning is told
what was drawn, reads no refusal of the library's, and writes down each reason as the rule
words it. The library must tell the same ones, in the same order, change nothing, and ask the
key function of each number that is one once, or, where a name is not there, nothing.

Then each reason's cause is removed, in an order drawn, the load tried again after each: the
reasons left are those of the reckoning at every step, and with the last cause gone it lands."""

import asyncio
import math
from collections import Counter
from collections.abc import Iterator
from typing import Any, Optional

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from petritype import (
    Arcs, EncapsulatedNetError, HeldByFiringError, Key, KeyFailedError, Net, NetJson, NetOperations,
    ParamNotSerializableError, ParamTypeMismatchError, PetritypeError, Place, PlaceFullError, Port, ReachWithoutMostError,
    SubnetHeldError, SubnetPlace, Templates, Transition, TypeMismatchError,
)

pytestmark = pytest.mark.property

# A reason as the reckoning writes it: the refusal's type, and what tells it from another of its kind.
Reason = tuple[Any, ...]
BAD_KEY = -1
SOUTH = " of subnet place 'South'"
GIVEN = {"wrong": "x", "bad_key": BAD_KEY, "fits": 7}
VALUES = {"fits": 2.5, "kind": "fast", "no data": math.inf}


class Tag:
    """The key function of both places of numbers, which keeps what it was asked and
    cannot read ``BAD_KEY``."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def __call__(self, number: int) -> int:
        self.asked.append(number)
        if number == BAD_KEY:
            raise ValueError("no tag")
        return number


def bin_of(template: str, capacity: Optional[int]) -> Net:
    return NetOperations.build([
        Place("In", int, [0] * 2), Place("Slots", int, capacity=capacity),
        Transition("Work", lambda n: None, inputs=[Arcs.take("n", "In")], waits_for_launch=True, auto_concurrency=9),
    ], template=template, exposed=True)


@pytest.fixture(scope="module", autouse=True)
def templates() -> Iterator[None]:
    Templates.register("Plain Bin", lambda: bin_of("Plain Bin", None))
    Templates.register("Tight Bin", lambda: bin_of("Tight Bin", 2))
    yield
    Templates.forget("Plain Bin")
    Templates.forget("Tight Bin")


def side(draw: Any) -> dict[str, Any]:
    """What is given to the yard or to its subnet, and what the net is."""
    return {
        "tokens": draw(st.lists(st.sampled_from(["fits", "fits", "wrong", "bad_key"]), max_size=3)),
        "capacity": draw(st.sampled_from([None, 1, 2])),
        "rate": draw(st.sampled_from([None, "fits", "kind", "no data"])),
        "on": draw(st.booleans()),  # whether the switches given are well formed
        "counts": draw(st.booleans()),  # and the counts
        "absent": draw(st.sampled_from([False, False, False, True])),  # whether a name given is not there
        "firings": draw(st.integers(0, 2)),  # how many wait in the net
    }


@st.composite
def scenes(draw: Any) -> dict[str, Any]:
    return {
        "yard": side(draw),
        "south": side(draw),
        "south_given": draw(st.booleans()),
        "bins": draw(st.lists(st.sampled_from(["Plain Bin", "Tight Bin"]), max_size=2)),
        "carried": draw(st.integers(0, 2)),  # how many firings wait in the net the token in Bins carries
        "whole": draw(st.booleans()),  # a saved form, or a marking alone
        "around": draw(st.sampled_from([None, "carried", "subnet"])),
        "around_exposed": draw(st.booleans()),
        "holders": draw(st.integers(0, 2)),  # how many firings of the net around hold the yard
        "order": draw(st.randoms(use_true_random=False)),
    }


class Scene:
    """What a drawn scene is now: the nets built and what is given, and what the reckoning
    needs of them, kept by the scene itself and changed as each cause is removed."""

    def __init__(self, drawn: dict[str, Any]) -> None:
        self.yard, self.south = dict(drawn["yard"]), dict(drawn["south"])
        for each in (self.yard, self.south):
            each["tokens"] = list(each["tokens"])
        self.whole: bool = drawn["whole"]
        self.south_given: bool = drawn["south_given"]
        self.bins, self.carried = list(drawn["bins"]), drawn["carried"]
        self.around_kind, self.around_exposed = drawn["around"], drawn["around_exposed"]
        self.holders = drawn["holders"] if drawn["around"] else 0
        self.tag = Tag()
        self.build()

    def nodes(self, of: dict[str, Any]) -> list[Any]:
        return [
            Place("P", int, [5], capacity=of["capacity"], keys={"tag": Key(self.tag, kind=int)}),
            Place("Turns", int, [0] * 2), Place("Door", int, [0] * 2, port=True),
            Transition("Wait", lambda n: None, inputs=[Arcs.take("n", "Turns")], waits_for_launch=True, auto_concurrency=9),
        ]

    def build(self) -> None:
        """The nets as the scene is now, afresh, each firing that waits made again."""
        inner = bin_of("Plain Bin", None)
        south = NetOperations.build(self.nodes(self.south), params={"rate": 1.0}, template="South")
        self.net = NetOperations.build([
            *self.nodes(self.yard), SubnetPlace("South", south),
            Place("Bins", Net, [inner], nested=True, stepping="passive"),
            Transition("Tip", lambda bin: None, inputs=[Arcs.take("bin", "Bins", reaches=("Slots",))]),
        ], params={"rate": 1.0}, template="Yard", exposed=True)
        if self.around_kind == "carried":
            self.around: Optional[Net] = NetOperations.build([
                Place("Nets", Net, [self.net], nested=True, stepping="passive"), Place("Days", int, [0] * 2),
                Transition("Hold", lambda net, day: None, inputs=[Arcs.read("net", "Nets"), Arcs.take("day", "Days")],
                           waits_for_launch=True, auto_concurrency=9),
            ], exposed=self.around_exposed)
        elif self.around_kind == "subnet":
            self.around = NetOperations.build([
                SubnetPlace("Net", self.net),
                Transition("Hold", lambda n: None, inputs=[Arcs.take("n", Port("Net", "Door"))], waits_for_launch=True,
                           auto_concurrency=9),
            ], exposed=self.around_exposed)
        else:
            self.around = None
        waiting = [(self.net, "Wait", self.yard["firings"]), (south, "Wait", self.south["firings"]), (inner, "Work", self.carried)]
        if self.around is not None:
            waiting.append((self.around, "Hold", self.holders))
        for net, transition, firings in waiting:
            for _each in range(firings):
                asyncio.run(NetOperations.fire(net, transition))
        self.tag.asked.clear()

    # --- the load ---

    def form(self, of: dict[str, Any], marking: dict[str, Any], whole: bool) -> dict[str, Any]:
        given: dict[str, Any] = {"marking": {**marking, "P": [GIVEN[kind] for kind in of["tokens"]]}}
        if of["absent"]:
            given["marking"]["Attic"] = []
        if whole:
            given["params"] = {} if of["rate"] is None else {"rate": VALUES[of["rate"]]}
            given["switched_on"] = {"Wait": of["on"] or "no"}
            given["counts"] = {"Wait": {"landed": 1, "failed": 0} if of["counts"] else 1}
        return given

    def run(self) -> None:
        marking: dict[str, Any] = {"Bins": [{"template": name, "marking": {}} for name in self.bins]}
        if self.south_given:
            marking["South"] = [self.form(self.south, {}, True)]
        given = self.form(self.yard, marking, self.whole)
        if self.whole:
            NetJson.load_into(self.net, given)
        else:
            self.net.import_marking(given["marking"])

    # --- the reckoning ---

    def sides(self) -> list[tuple[str, dict[str, Any], bool]]:
        """The act of each net's load, what is given to it, and whether parameters, switches
        and counts are among it."""
        yard = [("a load", self.yard, self.whole)]
        return yard + ([("a load" + SOUTH, self.south, True)] if self.south_given else [])

    def absent(self) -> bool:
        return any(of["absent"] for _act, of, _whole in self.sides())

    def reckoned(self) -> list[Reason]:
        """Every reason, by the rule's order, from what the scene says alone."""
        sides = self.sides()
        if self.absent():
            return [(KeyError,)]
        found: list[Reason] = []
        for kind, refusal in (("wrong", TypeMismatchError), ("bad_key", KeyFailedError)):
            found += [(refusal, act) for act, of, _whole in sides for given in of["tokens"] if given == kind]
        found += [(ReachWithoutMostError, "a load") for name in self.bins if name == "Tight Bin"]
        for act, of, whole in sides:
            if whole and of["rate"] in ("kind", "no data"):
                found.append((ParamTypeMismatchError if of["rate"] == "kind" else ParamNotSerializableError, act))
        for act, of, whole in sides:
            found += [(TypeError, act, "switched_on")] if whole and not of["on"] else []
            found += [(TypeError, act, "counts")] if whole and not of["counts"] else []
        found += [(EncapsulatedNetError,)] if self.around is not None and not self.around_exposed else []
        found += [(PlaceFullError, act) for act, of, _whole in sides if len(of["tokens"]) > (of["capacity"] or 9)]
        holds = SubnetHeldError if self.around_kind == "subnet" else HeldByFiringError
        found += [(holds, "Hold", firing) for firing in range(1, self.holders + 1)]
        for where, firings in (("yard", self.yard["firings"]), ("south", self.south["firings"]), ("carried", self.carried)):
            found += [(HeldByFiringError, where, firing) for firing in range(1, firings + 1)]
        return found

    @staticmethod
    def as_reckoned(refusal: Exception) -> Reason:
        """``refusal`` as the reckoning writes a reason."""
        if isinstance(refusal, KeyError) and not isinstance(refusal, PetritypeError):
            return (KeyError,)
        if isinstance(refusal, EncapsulatedNetError):
            return (EncapsulatedNetError,)
        if isinstance(refusal, HeldByFiringError):
            said = BaseException.__str__(refusal)  # its own words, not those of the reasons it leads
            where = "south" if "inside subnet place 'South'" in said else "carried" if "at place 'Bins'" in said else "yard"
            return type(refusal), "Hold" if refusal.holder == "other" else where, refusal.firing
        assert isinstance(refusal, PetritypeError)
        if hasattr(refusal, "what"):
            assert isinstance(refusal, (TypeError, ValueError))
            return TypeError, refusal.act, refusal.what  # type: ignore[attr-defined]
        return type(refusal), refusal.act  # type: ignore[attr-defined]

    # --- removing a cause ---

    def remove(self, reason: Reason) -> None:
        """Do away with what ``reason`` says, and with nothing that another of the reasons
        reckoned says."""
        kind, *which = reason
        of = self.south if which and str(which[0]).endswith(SOUTH) else self.yard
        if kind is KeyError:
            self.yard["absent"] = self.south["absent"] = False
        elif kind in (TypeMismatchError, KeyFailedError):
            of["tokens"][of["tokens"].index("wrong" if kind is TypeMismatchError else "bad_key")] = "fits"
        elif kind is ReachWithoutMostError:
            self.bins[self.bins.index("Tight Bin")] = "Plain Bin"
        elif kind in (ParamTypeMismatchError, ParamNotSerializableError):
            of["rate"] = "fits"
        elif kind is TypeError:
            of["on" if which[1] == "switched_on" else "counts"] = True
        elif kind is EncapsulatedNetError:
            self.around_exposed = True
        elif kind is PlaceFullError:
            of["capacity"] = 9
        elif which[0] == "Hold":
            self.holders -= 1
        elif which[0] == "carried":
            self.carried -= 1
        else:
            (self.yard if which[0] == "yard" else self.south)["firings"] -= 1


def standing(net: Net) -> list[Any]:
    """What a refused load leaves as it was, in the yard and its subnet."""
    return [
        ([(place.name, place.tokens, place.token_ids) for place in each.places if isinstance(place, Place)],
         dict(each.params), set(each.switched_off), each._counts, each._next_firing_id, each.next_token_id)
        for each in (net, net.subnet("South"))
    ]


def told(scene: Scene) -> list[Reason]:
    """The reasons the library tells for the scene's load, empty where it lands; with that a
    refused load changes nothing, and what it asks the key function."""
    before = repr(standing(scene.net))
    numbers = Counter(GIVEN[kind] for _act, of, _whole in scene.sides() for kind in of["tokens"] if kind != "wrong")
    refusal: Optional[Exception] = None
    try:
        scene.run()
    except (PetritypeError, KeyError) as error:
        refusal = error
    if refusal is None:
        found = []
        landed = [place.tokens for place in scene.net.places if place.name == "P" and isinstance(place, Place)]
        assert landed == [[7] * len(scene.yard["tokens"])]
    else:
        assert repr(standing(scene.net)) == before, "a refused load changes nothing"
        found = [scene.as_reckoned(each) for each in (refusal, *getattr(refusal, "also", ()))]
    assert Counter(scene.tag.asked) == (Counter() if scene.absent() else numbers), "each number is asked once, refused or not"
    return found


@settings(max_examples=max(200, settings().max_examples))  # quick, and each kind of reason is met many times
@given(drawn=scenes())
def test_the_reasons_told_are_those_reckoned_and_without_their_causes_the_load_lands(drawn: dict[str, Any]) -> None:
    scene = Scene(drawn)
    reckoned = scene.reckoned()
    assert told(scene) == reckoned
    for _each in range(60):
        if not reckoned:
            break
        scene.remove(drawn["order"].choice(reckoned))
        scene.build()
        left = scene.reckoned()
        assert len(left) < len(reckoned) or reckoned == [(KeyError,)]
        assert told(scene) == left
        reckoned = left
    assert not reckoned, "every cause was removed"
