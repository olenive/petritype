"""A load of a marking or of a saved form, held to a plain reckoning of the reasons it is
refused for (``rules/from-outside.md`` 2, 13, 14).

The net loaded, ``Yard``, has a place of numbers with a key and perhaps a capacity, ``P``, a
subnet ``South`` with such a place of its own, and a place of nets, ``Bins``. It may be the
subnet of a net around it, or rest in a place of one, itself exposed or not. Firings that wait
for their launch go on in the yard, in the subnet and in a net a token carries, and hold the
yard. What is given names what is not there or not, leaves out what a saved form must give or
not, and holds tokens of another type, with a
key that cannot be read or whose net an arc could reserve no room in, parameters of another
kind or that are no data, and counts, switches and autonomous places that are malformed. The reckoning is told
what was drawn, reads no refusal of the library's, and writes down each reason as the rule
words it. The library must tell the same ones, in the same order, change nothing, and ask the
key function of each number that is one once, or, where a name is not there or left out, nothing.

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
    Arcs, EncapsulatedNetError, HeldByFiringError, IncompleteSaveError, Key, KeyFailedError, MalformedSaveError, Net, NetJson, NetOperations,
    ParamNotSerializableError, ParamTypeMismatchError, PetritypeError, Place, PlaceFullError, Port, ReachWithoutMostError,
    SubnetHeldError, SubnetPlace, Templates, Transition, TypeMismatchError,
)

pytestmark = pytest.mark.property

# A reason as the reckoning writes it: the refusal's type, and what tells it from another of its kind.
Reason = tuple[Any, ...]
BAD_KEY = -1
SOUTH = " of subnet place 'South'"
GIVEN = {"wrong": "x", "bad_key": BAD_KEY, "fits": 7}
KEYS = ("template", "marking", "params", "switched_on", "autonomous")  # what a saved form may leave out whole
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


def side(draw: Any, *left_out: str) -> dict[str, Any]:
    """What is given to the yard or to its subnet, and what the net is. ``left_out`` is what
    a form of it may leave out, beside a parameter, a switch, or all of either or of the
    autonomous places."""
    may = ["params", "rate", "switched_on", "Wait", "autonomous", *left_out]
    return {
        "tokens": draw(st.lists(st.sampled_from(["fits", "fits", "wrong", "bad_key"]), max_size=3)),
        "capacity": draw(st.sampled_from([None, 1, 2])),
        "rate": draw(st.sampled_from(["fits", "fits", "kind", "no data"])),
        "on": draw(st.booleans()),  # whether the switches given are well formed
        "steps": draw(st.booleans()),  # and what is said of the autonomous places, which the yard alone has
        "counts": draw(st.booleans()),  # and the counts
        "absent": draw(st.sampled_from([False, False, False, True])),  # whether a name given is not there
        "left out": draw(st.one_of(st.just([]), st.just([]), st.lists(st.sampled_from(may), unique=True, max_size=3))),
        "firings": draw(st.integers(0, 2)),  # how many wait in the net
    }


@st.composite
def scenes(draw: Any) -> dict[str, Any]:
    return {
        "yard": side(draw, "marking", "Bins"),
        "south": side(draw, "template", "marking"),
        "south_given": draw(st.booleans()),  # left out, it is a reason in a saved form and none in a marking alone
        "bins": draw(st.lists(st.sampled_from(["Plain Bin", "Tight Bin", "Short Bin"]), max_size=2)),  # a short one leaves out a switch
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
            each["tokens"], each["left out"] = list(each["tokens"]), list(each["left out"])
        self.whole: bool = drawn["whole"]
        if not self.whole:  # a marking alone is there
            self.yard["left out"] = [each for each in self.yard["left out"] if each != "marking"]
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
            Place("Bins", Net, [inner], nested=True, autonomous=False),
            Transition("Tip", lambda bin: None, inputs=[Arcs.take("bin", "Bins", reaches=("Slots",))]),
        ], params={"rate": 1.0}, template="Yard", exposed=True)
        if self.around_kind == "carried":
            self.around: Optional[Net] = NetOperations.build([
                Place("Nets", Net, [self.net], nested=True, autonomous=False), Place("Days", int, [0] * 2),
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

    def form(
        self, of: dict[str, Any], template: str, marking: dict[str, Any], switches: dict[str, Any], autonomous: dict[str, Any],
    ) -> dict[str, Any]:
        """A saved form of the yard or its subnet, without what it is drawn to leave out."""
        given: dict[str, Any] = {
            "template": template, "marking": {**marking, "P": [GIVEN[kind] for kind in of["tokens"]]},
            "params": {"rate": VALUES[of["rate"]]}, "switched_on": {"Wait": of["on"] or "no", **switches},
            "autonomous": autonomous,
            "counts": {"Wait": {"landed": 1, "failed": 0} if of["counts"] else 1},
        }
        if of["rate"] == "fits":  # a value set since the build, which a form must tell
            given["built_with"] = {"rate": 1.0}
        if of["absent"]:
            given["marking" if "marking" not in of["left out"] else "counts"]["Attic"] = []
        for each in of["left out"]:
            if each == "rate":
                given.get("params", {}).pop("rate")
            elif each == "Wait":
                given.get("switched_on", {}).pop("Wait")
            elif each == "Bins":
                given["autonomous"].pop("Bins")
        for each in KEYS:
            if each in of["left out"]:
                del given[each]
        return given

    def run(self) -> None:
        marking: dict[str, Any] = {"Bins": [
            {"template": name.replace("Short", "Plain"), "marking": {}, "params": {}, "autonomous": {},
             "switched_on": {} if name == "Short Bin" else {"Work": True}} for name in self.bins
        ]}
        if self.south_given:
            marking["South"] = [self.form(self.south, "South", {}, {}, {})]
        given = self.form(self.yard, "Yard", marking, {"Tip": True}, {
            "South": False if self.yard["steps"] else "up", "Bins": True,
        })
        if self.whole:
            NetJson.load_into(self.net, given)
        else:
            self.net.import_marking(given["marking"])

    # --- the reckoning ---

    def sides(self) -> list[tuple[str, dict[str, Any], bool]]:
        """The act of each net's load, what is given to it, and whether parameters, switches,
        autonomous places and counts are among it."""
        yard = [("a load", self.yard, self.whole)]
        given = self.south_given and not (self.whole and "marking" in self.yard["left out"])
        return yard + ([("a load" + SOUTH, self.south, True)] if given else [])

    def absent(self) -> bool:
        return any(of["absent"] for _act, of, _whole in self.sides())

    def left_out(self) -> dict[tuple[str, ...], dict[str, tuple[str, ...]]]:
        """What each saved form leaves out, by the subnet places its net is inside."""
        found = {}
        for act, of, whole in self.sides():
            south, without = act.endswith(SOUTH), of["left out"] if whole else []
            parts = {
                "keys": tuple(key for key in KEYS if key in without),
                "params": ("rate",) if "params" in without or "rate" in without else (),
                "switched_on": ("Wait",) if south and "switched_on" in without else ("Wait", "Tip")
                if "switched_on" in without else ("Wait",) if "Wait" in without else (),
                "autonomous": () if south else ("South", "Bins") if "autonomous" in without
                else ("Bins",) if "Bins" in without else (),
            }
            if any(parts.values()):
                found[("South",) if south else ()] = {part: names for part, names in parts.items() if names}
        if self.whole and (not self.south_given or "marking" in self.yard["left out"]):
            found.setdefault((), {})["marking"] = ("South",)
        return found

    def told_alone(self) -> bool:
        return self.absent() or bool(self.left_out())

    def reckoned(self) -> list[Reason]:
        """Every reason, by the rule's order, from what the scene says alone."""
        sides = self.sides()
        if self.left_out():
            return [(IncompleteSaveError, self.left_out(), self.absent())]
        if self.absent():
            return [(KeyError,)]
        found: list[Reason] = []
        found += [(TypeMismatchError, act, "P") for act, of, _whole in sides for given in of["tokens"] if given == "wrong"]
        found += [(TypeMismatchError, "a load", "Bins") for name in self.bins if name == "Short Bin"]
        found += [(KeyFailedError, act) for act, of, _whole in sides for given in of["tokens"] if given == "bad_key"]
        found += [(ReachWithoutMostError, "a load") for name in self.bins if name == "Tight Bin"]
        for act, of, whole in sides:
            if whole and of["rate"] in ("kind", "no data"):
                found.append((ParamTypeMismatchError if of["rate"] == "kind" else ParamNotSerializableError, act))
        for act, of, whole in sides:
            found += [(MalformedSaveError, act, "switched_on")] if whole and not of["on"] else []
            found += [(MalformedSaveError, act, "autonomous")] if whole and of is self.yard and not of["steps"] else []
            found += [(MalformedSaveError, act, "counts")] if whole and not of["counts"] else []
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
        if isinstance(refusal, IncompleteSaveError):
            return IncompleteSaveError, refusal.missing, "has no" in str(refusal) and "'Attic'" in str(refusal)
        if isinstance(refusal, KeyError) and not isinstance(refusal, PetritypeError):
            return (KeyError,)
        if isinstance(refusal, EncapsulatedNetError):
            return (EncapsulatedNetError,)
        if isinstance(refusal, HeldByFiringError):
            said = BaseException.__str__(refusal)  # its own words, not those of the reasons it leads
            where = "south" if "inside subnet place 'South'" in said else "carried" if "at place 'Bins'" in said else "yard"
            return type(refusal), "Hold" if refusal.holder == "other" else where, refusal.firing
        assert isinstance(refusal, PetritypeError)
        if isinstance(refusal, MalformedSaveError):
            return MalformedSaveError, refusal.act, refusal.what
        if isinstance(refusal, TypeMismatchError):
            return TypeMismatchError, refusal.act, refusal.place
        return type(refusal), refusal.act  # type: ignore[attr-defined]

    # --- removing a cause ---

    def remove(self, reason: Reason) -> None:
        """Do away with what ``reason`` says, and with nothing that another of the reasons
        reckoned says."""
        kind, *which = reason
        if kind is IncompleteSaveError:  # one thing left out of one form
            short = [of["left out"] for _act, of, whole in self.sides() if whole and of["left out"]]
            if short:
                short[0].pop()
            else:
                self.south_given = True
            return
        if kind is TypeMismatchError and which[1] == "Bins":
            self.bins[self.bins.index("Short Bin")] = "Plain Bin"
            return
        of = self.south if which and str(which[0]).endswith(SOUTH) else self.yard
        if kind is KeyError:
            self.yard["absent"] = self.south["absent"] = False
        elif kind in (TypeMismatchError, KeyFailedError):
            of["tokens"][of["tokens"].index("wrong" if kind is TypeMismatchError else "bad_key")] = "fits"
        elif kind is ReachWithoutMostError:
            self.bins[self.bins.index("Tight Bin")] = "Plain Bin"
        elif kind in (ParamTypeMismatchError, ParamNotSerializableError):
            of["rate"] = "fits"
        elif kind is MalformedSaveError:
            of[{"switched_on": "on", "autonomous": "steps", "counts": "counts"}[which[1]]] = True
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
         [getattr(place, "autonomous", None) for place in each.places],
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
        autonomous = {place.name: place.autonomous for place in scene.net.places if place.name in ("South", "Bins")}
        assert autonomous == ({"South": False, "Bins": True} if scene.whole else {"South": True, "Bins": False})
    else:
        assert repr(standing(scene.net)) == before, "a refused load changes nothing"
        found = [scene.as_reckoned(each) for each in (refusal, *getattr(refusal, "also", ()))]
    assert Counter(scene.tag.asked) == (Counter() if scene.told_alone() else numbers), "each number is asked once, refused or not"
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
        assert len(left) < len(reckoned) or reckoned[0][0] in (KeyError, IncompleteSaveError)
        assert told(scene) == left
        reckoned = left
    assert not reckoned, "every cause was removed"
