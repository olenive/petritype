"""Filters as functions (``petritype.core.filters``): the standard ones, a
designer's of one token, one over all the tokens, what the build refuses, and how
each is asked. How the standard ones compare a key is ``tests/test_token_keys.py``;
keys that may be absent are ``tests/test_key_kinds.py``."""

import asyncio
import functools
from typing import Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, AsManyAs, ExecutionMode, Filter, Filters, Guard, Guards, InputArc, Key, NestedNets, Net, NetOperations,
    Parameter, Place, Port, ReadOnlyError, RunContext, Runner, SubnetPlace, Transition, TransitionStatuses,
    petri_net,
)
from petritype.core.filters import FilterJson
from petritype.core.priorities import Priority, Selector
from petritype.core.timings import Timing
from petritype.core.keys import Filtering
from petritype.core.net_components import NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec
from firing_helpers import fire_and_land


class Parcel(BaseModel):
    id: str
    weight: float = 10.0
    zone: int = 1
    courier: Optional[str] = None
    fragile: bool = False


KEYS = ("weight", "zone", "courier", "fragile")


def parcel(id: str, **rest) -> Parcel:
    return Parcel(id=id, **rest)


def through(parcel: Parcel) -> Parcel:
    return parcel


def all_through(parcels: list[Parcel]) -> list[Parcel]:
    return parcels


def dock(
    *arcs: InputArc, function=through, parcels=(), params=None, keys=KEYS, guard: Optional[Guard] = None,
    out_count: Optional[AsManyAs] = None,
) -> Net:
    """``Dock`` holding ``parcels``, and one transition ``Move`` with ``arcs`` and ``guard`` into ``Out``,
    along an output arc of ``out_count`` tokens (one unless given)."""
    return NetOperations.build([
        Place("Dock", Parcel, list(parcels), keys=keys),
        Place("Out", Parcel),
        Transition("Move", function, guard=guard, inputs=list(arcs), outputs=[Arcs.output("out", "Out", count=out_count)]),
    ], params=params if params is not None else {"limit": 20.0, "home": 1}, record_events=True)


def fire_all(net: Net) -> int:
    fired = asyncio.run(fire_and_land(net, times=None))
    return fired


def out(net: Net) -> list[str]:
    return [token.id for token in net.place("Out").tokens]


def even_zone(parcel: Parcel) -> bool:
    return parcel.zone % 2 == 0


def heaviest_two(parcels: list[Parcel]) -> list[Parcel]:
    return sorted(parcels, key=lambda parcel: -parcel.weight)[:2]


# --- making a filter --------------------------------------------------------------------------------


class TestMakingOne:

    def test_a_designers_filter_goes_by_its_functions_own_name_or_the_name_given(self):
        assert Filters.function(even_zone).function == "even_zone"
        assert Filters.over_all(heaviest_two) == Filter(function="heaviest_two", over="all", call=heaviest_two)
        assert Filters.function(lambda parcel: True, name="any_parcel").function == "any_parcel"
        assert Filters.function(even_zone, name="even").function == "even"

    @pytest.mark.parametrize("call", [
        lambda parcel: True, functools.partial(even_zone), type("Callable", (), {"__call__": lambda self, p: True})(),
    ], ids=["a lambda", "a partial", "a callable object"])
    @pytest.mark.parametrize("make", [Filters.function, Filters.over_all], ids=["of one token", "over all"])
    def test_a_function_without_a_name_of_its_own_is_refused_without_one(self, call, make):
        with pytest.raises(ValueError, match='needs a name .* give it name="..."'):
            make(call)
        assert make(call, name="named").function == "named"

    def test_a_standard_filters_name_an_async_function_and_no_function_are_refused(self):
        with pytest.raises(ValueError, match="'equal' is a standard filter's or guard's name"):
            Filters.function(even_zone, name="equal")
        with pytest.raises(ValueError, match="'same_key' is a standard filter's or guard's name"):
            Filters.function(even_zone, name="same_key")

        async def later(parcel: Parcel) -> bool:
            return True

        with pytest.raises(TypeError, match="an async function cannot answer it"):
            Filters.function(later)
        with pytest.raises(TypeError, match="takes a function, not str"):
            Filters.function("even_zone")  # type: ignore[arg-type]

    @pytest.mark.parametrize("make, name, what", [
        (lambda name: Filter(function=name, call=even_zone), "same_key", "filter"),
        (lambda name: Guard(function=name, call=even_zone), "equal", "guard"),
        (lambda name: Priority(function=name, call=even_zone), "at_least", "priority"),
        (lambda name: Selector(function=name, call=lambda names: names[0]), "all_of", "selector"),
        (lambda name: Timing(function=name, call=lambda start: start), "one_of", "timing"),
        (lambda name: Timing(function=name, call=lambda start: start), "every", "timing"),
    ], ids=["filter", "guard", "priority", "selector", "timing", "timing by a timing's name"])
    def test_a_designers_function_built_without_its_maker_is_refused_a_standard_name(self, make, name, what):
        """The wire names a standard function by its name alone, so no designer's
        function takes one, however its object is built."""
        standard = "a standard timing's name" if name == "every" else "a standard filter's or guard's name"
        with pytest.raises(ValueError, match=f"'{name}' is {standard}; a designer's {what} is named otherwise"):
            make(name)
        assert make("own").function == "own"

    @pytest.mark.parametrize("make, why", [
        (lambda: Filters.one_of("zone", []), "has no values"),
        (lambda: Filters.one_of("zone", "79"), "takes a list of values, in the order to show them, not str"),
        (lambda: Filters.all_of(), "joins no filters"),
        (lambda: Filters.all_of(Filters.over_all(heaviest_two)), "a filter over all goes alone on its arc"),
        (lambda: Filters.equal("weight", float("inf")), "a finite number"),
        (lambda: Filters.equal("", 3), "is a name"),
        (lambda: Filters.equal("zone", None), "a value or a parameter, exactly one"),  # type: ignore[arg-type]
        (lambda: Filters.greater_than("weight", Parameter("")), "is a name"),
        (lambda: Filters.one_of("zone", [7, [9]]), "are strings, whole numbers"),
    ])
    def test_members_that_do_not_fit_the_function_are_refused(self, make, why):
        with pytest.raises((ValueError, TypeError), match=why):
            make()

    def test_a_filter_made_directly_is_held_to_the_same(self):
        with pytest.raises(ValueError, match="exactly one of them"):
            Filter(function="equal", key="zone", value=1, parameter="home")
        with pytest.raises(ValueError, match="'nearest' is no standard filter"):
            Filter(function="nearest")

    def test_two_filters_are_equal_by_their_values_and_kinds(self):
        assert Filters.equal("zone", 1) == Filters.equal("zone", 1)
        assert len({Filters.equal("zone", 1), Filters.equal("zone", True), Filters.equal("zone", 1.0)}) == 3
        assert Filters.one_of("zone", [1, 2]) != Filters.one_of("zone", [True, 2])
        assert Filters.equal("zone", Parameter("home")) != Filters.equal("zone", "home")

    def test_a_filter_is_standard_only_when_every_filter_it_joins_is(self):
        standard = Filters.all_of(Filters.present("courier"), Filters.at_most("weight", 5))
        assert Filters.equal("zone", 1).is_standard
        assert standard.is_standard
        assert Filters.all_of(standard, Filters.absent("hold")).is_standard
        assert not Filters.function(even_zone).is_standard
        assert not Filters.over_all(heaviest_two).is_standard
        assert not Filters.all_of(Filters.present("courier"), Filters.function(even_zone)).is_standard
        assert not Filters.all_of(Filters.all_of(Filters.function(even_zone)), Filters.absent("hold")).is_standard


class TestAnArcsFilter:

    def test_is_a_filter_and_never_a_bare_function(self):
        with pytest.raises(TypeError, match="the filter of input arc 'parcel' on 'Dock' is a Filter made by Filters, "
                                            "not a bare function: Filters.function"):
            Arcs.take("parcel", "Dock", filter=even_zone)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="is a Filter made by Filters, not dict"):
            Arcs.take("parcel", "Dock", filter={"function": "even_zone"})  # type: ignore[arg-type]

    @pytest.mark.parametrize("arc", [
        lambda f: Arcs.take("parcel", "Dock", filter=f),
        lambda f: Arcs.take("parcels", "Dock", list_of=2, filter=f),
        lambda f: Arcs.read("parcel", "Dock", filter=f),
        lambda f: Arcs.inhibit("rush", "Dock", filter=f),
    ], ids=["take one", "take two", "read one", "inhibit"])
    def test_a_filter_over_all_goes_only_on_an_arc_that_takes_or_reads_all(self, arc):
        with pytest.raises(ValueError, match="the filter over all 'heaviest_two'"):
            arc(Filters.over_all(heaviest_two))
        assert Arcs.take("parcels", "Dock", list_of="all", filter=Filters.over_all(heaviest_two)).filter is not None
        assert Arcs.read("parcels", "Dock", list_of="all", filter=Filters.over_all(heaviest_two)).filter is not None


# --- what the build refuses ----------------------------------------------------------------------------


class TestTheBuild:

    @pytest.mark.parametrize("filter, why", [
        (Filters.equal("colour", "red"), "filter 'equal' names key 'colour', which 'Dock' does not declare"),
        (Filters.absent("colour"), "filter 'absent' names key 'colour'"),
        (Filters.all_of(Filters.present("courier"), Filters.not_equal("colour", 1)), "names key 'colour'"),
        (Filters.less_than("fragile", True), "filter 'less_than' asks for an order of key 'fragile' of 'Dock', but "
                                             "it is true or false, which has none"),
        (Filters.equal("zone", "7"), "compares key 'zone' of 'Dock', a whole number, with \"7\", a string"),
        (Filters.equal("zone", True), "with true, true or false"),
        (Filters.at_least("zone", 2.5), "with 2.5, a number with a fraction"),
        (Filters.greater_than("weight", True), "key 'weight' of 'Dock', a number with a fraction, with true"),
        (Filters.one_of("zone", [7, "9"]), "with \"9\", a string"),
        (Filters.equal("zone", Parameter("depth")), "names parameter 'depth', which the net does not have"),
        (Filters.equal("zone", Parameter("limit")), "with parameter 'limit', which is 20.0, a number with a fraction"),
        (Filters.equal("fragile", Parameter("home")), "with parameter 'home', which is 1, a whole number"),
    ])
    def test_a_standard_filter_that_cannot_be_asked_of_its_place(self, filter, why):
        with pytest.raises(ValueError, match=why):
            dock(Arcs.take("parcel", "Dock", filter=filter))

    def test_one_that_can_and_a_designers_filter_that_needs_no_key(self):
        assert dock(Arcs.take("parcel", "Dock", filter=Filters.greater_than("weight", 20))) is not None
        assert dock(Arcs.take("parcel", "Dock", filter=Filters.at_most("weight", Parameter("home")))) is not None
        assert dock(Arcs.take("parcel", "Dock", filter=Filters.less_than("courier", "M"))) is not None
        assert dock(Arcs.take("parcel", "Dock", filter=Filters.function(even_zone)), keys=None) is not None
        assert dock(Arcs.take("parcels", "Dock", list_of="all", filter=Filters.over_all(heaviest_two)),
                    function=all_through, keys=None, out_count=Arcs.as_many_as("parcels")) is not None

    def test_it_is_checked_on_a_port_by_its_pair(self):
        def level() -> Net:
            return NetOperations.build([Place("Lobby", Parcel, keys=("zone",), port=True)])

        with pytest.raises(ValueError, match="names key 'weight', which port 'Lobby' of 'Level' does not declare"):
            NetOperations.build([
                SubnetPlace("Level", level()),
                Place("Out", Parcel),
                Transition("Move", through, inputs=[Arcs.take("parcel", Port("Level", "Lobby"),
                                                              filter=Filters.at_most("weight", 3))],
                           outputs=[Arcs.output("out", "Out")]),
            ])


# --- how a filter is asked ------------------------------------------------------------------------------


class TestADesignersFilter:

    def test_takes_the_oldest_tokens_it_accepts_and_an_inhibitor_arc_counts_them(self):
        parcels = [parcel("a", zone=1), parcel("b", zone=2), parcel("c", zone=3), parcel("d", zone=4)]
        net = dock(Arcs.take("parcel", "Dock", filter=Filters.function(even_zone)), parcels=parcels)
        assert fire_all(net) == 2 and out(net) == ["b", "d"]
        net = dock(Arcs.take("parcels", "Dock", list_of=2, filter=Filters.function(even_zone)), function=all_through,
                   parcels=parcels, out_count=Arcs.as_many_as("parcels"))
        assert fire_all(net) == 1 and out(net) == ["b", "d"]
        def held(*parcels: Parcel) -> int:
            net = dock(Arcs.take("parcel", "Dock"),
                       Arcs.inhibit("even", "Dock", count=2, filter=Filters.function(even_zone)), parcels=parcels)
            return fire_all(net)

        assert held(parcel("a", zone=1), parcel("b", zone=2)) == 2, "one even zone is fewer than two"
        assert held(parcel("a", zone=1), parcel("b", zone=2), parcel("d", zone=4)) == 0, "two hold it back"

    def test_its_answer_is_taken_as_true_or_false_as_a_guards_is(self):
        net = dock(Arcs.take("parcel", "Dock", filter=Filters.function(lambda p: p.zone - 1, name="zone_above_one")),
                   parcels=[parcel("a", zone=1), parcel("b", zone=2)])
        assert fire_all(net) == 1 and out(net) == ["b"]

    @pytest.mark.parametrize("mode", ["execute_net", "sequential", "concurrent"])
    def test_one_that_raises_fails_whatever_asked_as_a_guard_does(self, mode):
        def cracked(parcel: Parcel) -> bool:
            raise RuntimeError("cracked scale")

        net = dock(Arcs.take("parcel", "Dock", filter=Filters.function(cracked)), parcels=[parcel("a")])

        async def go():
            if mode == "execute_net":
                await fire_and_land(net)
            else:
                await Runner.run(RunContext(net=net, mode=ExecutionMode(mode)))

        with pytest.raises(RuntimeError, match="cracked scale"):
            asyncio.run(go())
        assert [token.id for token in net.place("Dock").tokens] == ["a"] and out(net) == []

    def test_it_is_asked_as_a_question_and_changes_no_net(self):
        other = NetOperations.build([Place("Log", str, port=True)])

        def writes(parcel: Parcel) -> bool:
            NestedNets.put(other, "Log", ["written"])
            return True

        net = dock(Arcs.take("parcel", "Dock", filter=Filters.function(writes)), parcels=[parcel("a")])
        with pytest.raises(ReadOnlyError) as raised:
            fire_all(net)
        assert raised.value.asked == "the filter 'writes'"
        assert other.place("Log").tokens == []


class TestAFilterOverAll:

    def test_is_handed_the_tokens_oldest_first_and_the_transition_function_its_choice_oldest_first(self):
        """Its arc, alone on its place, is handed every token there."""
        handed: list[list[str]] = []

        def heaviest_two_lightest_first(parcels: list[Parcel]) -> list[Parcel]:
            handed.append([parcel.id for parcel in parcels])
            return sorted(parcels, key=lambda parcel: parcel.weight)[-2:]

        got: list[list[str]] = []

        def function(rest: list[Parcel]) -> list[Parcel]:
            got.append([parcel.id for parcel in rest])
            return rest

        parcels = [parcel("a", weight=1.0), parcel("b", weight=9.0), parcel("c", weight=5.0), parcel("d", weight=7.0)]
        net = dock(
            Arcs.take("rest", "Dock", list_of="all", at_least=1, filter=Filters.over_all(heaviest_two_lightest_first)),
            function=function, parcels=parcels, out_count=Arcs.as_many_as("rest"),
        )
        asyncio.run(fire_and_land(net, times=1))
        assert handed[0] == ["a", "b", "c", "d"], "every token, oldest first"
        assert got == [["b", "d"]], "returned d then b, handed over oldest first"
        assert [token.id for token in net.place("Dock").tokens] == ["a", "c"]

    def test_its_least_counts_what_it_returns(self):
        def first_only(parcels: list[Parcel]) -> list[Parcel]:
            return parcels[:1]

        net = dock(Arcs.take("parcels", "Dock", list_of="all", at_least=2, filter=Filters.over_all(first_only)),
                   function=all_through, parcels=[parcel("a"), parcel("b"), parcel("c")],
                   out_count=Arcs.as_many_as("parcels"))
        assert fire_all(net) == 0, "it returns one, and the arc needs two"
        def first(parcels: list[Parcel]) -> Parcel:
            return parcels[0]

        net = dock(Arcs.read("parcels", "Dock", list_of="all", at_least=1, filter=Filters.over_all(first_only)),
                   function=first, parcels=[parcel("a"), parcel("b")])
        asyncio.run(fire_and_land(net, times=1))
        assert out(net) == ["a"] and [token.id for token in net.place("Dock").tokens] == ["a", "b"]

    def test_two_equal_tokens_stay_two(self):
        def total(numbers: list[int]) -> int:
            return sum(numbers)

        net = NetOperations.build([
            Place("Dock", int, [3, 3, 4]), Place("Out", int),
            Transition("Move", total, inputs=[
                Arcs.take("numbers", "Dock", list_of="all", at_least=1,
                          filter=Filters.over_all(lambda numbers: [n for n in numbers if n == 3], name="threes")),
            ], outputs=[Arcs.output("out", "Out")]),
        ])
        asyncio.run(fire_and_land(net, times=1))
        assert net.place("Out").tokens == [6] and net.place("Dock").tokens == [4]

    @pytest.mark.parametrize("returns, error, said", [
        (lambda parcels: [*parcels, parcel("x")], ValueError, "returned a token it was not handed, or one token twice"),
        (lambda parcels: [parcels[0], parcels[0]], ValueError, "returned a token it was not handed, or one token twice"),
        (lambda parcels: [parcel(parcels[0].id)], ValueError, "returned a token it was not handed"),
        (lambda parcels: len(parcels), TypeError, "returned int; it returns the tokens to use"),
    ], ids=["a stranger", "one twice", "an equal copy", "no collection"])
    @pytest.mark.parametrize("mode", ["execute_net", "concurrent"])
    def test_a_return_it_cannot_have_meant_fails_whatever_asked(self, returns, error, said, mode):
        net = dock(Arcs.take("parcels", "Dock", list_of="all", filter=Filters.over_all(returns, name="sloppy")),
                   function=all_through, parcels=[parcel("a"), parcel("b")], out_count=Arcs.as_many_as("parcels"))

        async def go():
            if mode == "execute_net":
                await fire_and_land(net)
            else:
                await Runner.run(RunContext(net=net, mode=ExecutionMode(mode)))

        with pytest.raises(error, match=f"the filter over all 'sloppy' of input arc 'parcels' of transition 'Move' {said}"):
            asyncio.run(go())
        assert [token.id for token in net.place("Dock").tokens] == ["a", "b"] and out(net) == []


class TestAParameter:

    def test_set_later_to_a_value_of_another_kind_is_refused_and_the_filter_compares_as_before(self):
        parcels = [parcel("a", zone=1), parcel("b", zone=2)]
        nets = {
            name: dock(Arcs.take("parcel", "Dock", filter=filter), parcels=parcels)
            for name, filter in {
                "equal": Filters.equal("zone", Parameter("home")),
                "not_equal": Filters.not_equal("zone", Parameter("home")),
                "at_most": Filters.at_most("zone", Parameter("home")),
            }.items()
        }
        for net in nets.values():
            with pytest.raises(TypeError, match="parameter 'home' is a whole number, and was given a string"):
                NetParams.set(net, "home", "the first")
            assert net.params["home"] == 1
            fire_all(net)
        assert {name: out(net) for name, net in nets.items()} == {"equal": ["a"], "not_equal": ["b"], "at_most": ["a"]}


class TestAPairingByAKeyThatMayBeAbsent:

    def test_a_token_whose_key_is_missing_is_never_paired(self):
        def pair(order: Parcel, parcel: Parcel) -> Parcel:
            return parcel

        def courier(parcel: Parcel) -> Optional[str]:
            return parcel.courier

        net = NetOperations.build([
            Place("Orders", Parcel, [parcel("o1"), parcel("o2", courier="Ada")], keys={"courier": courier}),
            Place("Dock", Parcel, [parcel("p1"), parcel("p2", courier="Ada")], keys={"courier": courier}),
            Place("Out", Parcel),
            Transition("Pair", pair, guard=Guards.same_key(("order", "courier"), ("parcel", "courier")), inputs=[
                Arcs.take("order", "Orders"), Arcs.take("parcel", "Dock"),
            ], outputs=[Arcs.output("out", "Out")]),
        ])
        assert fire_all(net) == 1 and out(net) == ["p2"], "Ada paired with Ada; nobody with nobody"
        assert [token.id for token in net.place("Orders").tokens] == ["o1"]


# --- the JSON form ---------------------------------------------------------------------------------------


class TestTheJsonForm:

    @pytest.mark.parametrize("filter, written", [
        (Filters.greater_than("weight", 20.0), {"function": "greater_than", "key": "weight", "value": 20.0}),
        (Filters.greater_than("weight", Parameter("limit")),
         {"function": "greater_than", "key": "weight", "parameter": "limit"}),
        (Filters.one_of("zone", [7, 9]), {"function": "one_of", "key": "zone", "values": [7, 9]}),
        (Filters.all_of(Filters.present("courier"), Filters.at_most("weight", Parameter("limit"))),
         {"function": "all_of", "filters": [{"function": "present", "key": "courier"},
                                            {"function": "at_most", "key": "weight", "parameter": "limit"}]}),
        (Filters.absent("courier"), {"function": "absent", "key": "courier"}),
        (Filters.over_all(heaviest_two), {"function": "heaviest_two", "over": "all"}),
        (Filters.function(even_zone), {"function": "even_zone"}),
    ])
    def test_is_the_function_first_and_its_members(self, filter, written):
        assert FilterJson.write(filter) == written
        assert list(FilterJson.write(filter))[0] == "function"
        read = FilterJson.read(written, by_name=True)
        assert FilterJson.write(read) == written
        if filter.is_standard:
            assert read == filter

    def test_a_designers_filter_is_known_by_name_alone_and_refused_where_names_are_not_taken(self):
        read = FilterJson.read({"function": "even_zone"}, by_name=True)
        with pytest.raises(LookupError):
            Filtering.accepts(read, parcel("a"), {}, {})
        with pytest.raises(LookupError, match="no standard filter is named 'even_zone'"):
            FilterJson.read({"function": "even_zone"}, by_name=False)


# --- over the wire -----------------------------------------------------------------------------------------


@petri_net(name="weighbridge", description="Parcels over the limit go to Out")
def weighbridge() -> Net:
    return dock(Arcs.take("parcel", "Dock", filter=Filters.greater_than("weight", Parameter("limit"))),
                parcels=[parcel("a", weight=25.0), parcel("b", weight=5.0, courier="Ada")])


def cracked_scale(parcel: Parcel) -> bool:
    raise RuntimeError("cracked scale")


def broken_guard(parcel: Parcel) -> bool:
    raise RuntimeError("broken guard")


def stranger(parcels: list[Parcel]) -> list[Parcel]:
    return [parcel("x")]


def raising_net(which: str) -> Net:
    """A filter that raises, a filter over all that returns a stranger, or a guard that raises."""
    if which == "over_all":
        return dock(Arcs.take("parcels", "Dock", list_of="all", filter=Filters.over_all(stranger)), function=all_through,
                    parcels=[parcel("a")], out_count=Arcs.as_many_as("parcels"))
    return dock(Arcs.take("parcel", "Dock", filter=Filters.function(cracked_scale) if which == "filter" else None),
                parcels=[parcel("a")], guard=Guards.function(broken_guard) if which == "guard" else None)


RAISED = {
    "filter": "RuntimeError: cracked scale",
    "over_all": "ValueError: the filter over all 'stranger' of input arc 'parcels' of transition 'Move' returned a "
                "token it was not handed, or one token twice; it returns some of the tokens it was handed, each once",
    "guard": "RuntimeError: broken guard",
}


@petri_net(name="raising", controls={"move": ControlSpec.fire("Move", "Move")})
def raising(which: str = "filter") -> Net:
    """``raising_net`` with a control that fires ``Move``."""
    return raising_net(which)


@petri_net(name="raising-inside")
def raising_inside(where: str) -> Net:
    """``raising_net`` with the guard that raises, held in a token's net or in a subnet."""
    net = raising_net("guard")
    if where == "a token":
        return NetOperations.build([Place("Halls", Net, [net], nested=True)])
    return NetOperations.build([SubnetPlace("Hall", net)])


class TestOverTheWire:
    """A filter or a guard that raises is an error, never a no (PROTOCOL.md §5.2), as
    in the Rust runner: the state shows its transition not enabled, and whatever asks
    the net to choose meets the error, with nothing fired."""


    async def loaded(self, which: str, where: Optional[str] = None) -> Owner:
        owner = Owner(Registry.from_factories([raising, raising_inside]))
        params = (
            {"net": "raising", "params": {"which": which}} if where is None
            else {"net": "raising-inside", "params": {"where": where}}
        )
        assert "result" in (await owner.handle({"id": "1", "method": "load", "params": params})).lines[-1]
        return owner

    async def ask(self, owner: Owner, method: str, params: Optional[dict] = None) -> list[dict]:
        return list((await owner.handle({"id": "9", "method": method, "params": params or {}})).lines)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("which", ["filter", "over_all", "guard"])
    @pytest.mark.parametrize("method, params, act", [
        ("fire", {}, "a firing"),
        ("fire", {"transition": "Move"}, "firing 'Move' by name"),
        ("step", {}, "a step"),
    ])
    async def test_fire_and_step_are_refused_as_net_function_failed_and_nothing_fires(self, which, method, params, act):
        owner = await self.loaded(which)
        before = (await self.ask(owner, "get_state"))[-1]["result"]
        assert before["transitions"]["Move"]["enabled"] is False, "shown not enabled"
        lines = await self.ask(owner, method, params)
        assert lines == [{"id": "9", "error": {
            "code": "net_function_failed", "message": f"{act} met an error before any launch: {RAISED[which]}",
        }}], "nothing launched or told"
        after = (await self.ask(owner, "get_state"))[-1]["result"]
        assert after["marking_stamp"] == before["marking_stamp"]
        assert after["marking"]["places"]["Dock"]["count"] == 1
        assert after["progress"]["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("which", ["filter", "over_all", "guard"])
    async def test_a_run_stops_as_on_a_failed_firing(self, which):
        owner = await self.loaded(which)
        lines = await self.ask(owner, "start")
        [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
        assert stopped["reason"] == "transition_failed" and RAISED[which].split(": ")[-1] in stopped["message"]
        assert not [line for line in lines if line.get("method") == "launched"]
        assert (await self.ask(owner, "get_state"))[-1]["result"]["running"] is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("which", ["filter", "over_all", "guard"])
    async def test_a_control_that_fires_the_transition_is_refused_as_net_function_failed(self, which):
        owner = await self.loaded(which)
        lines = await self.ask(owner, "press", {"control": "move"})
        assert lines == [{"id": "9", "error": {
            "code": "net_function_failed",
            "message": f"a press of 'move' met an error before any launch: {RAISED[which]}",
        }}]
        after = (await self.ask(owner, "get_state"))[-1]["result"]
        assert after["marking_stamp"] == 0 and after["marking"]["places"]["Dock"]["count"] == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("where", ["a token", "a subnet"])
    async def test_in_a_net_inside_the_loaded_one_too(self, where):
        """A ``fire`` chooses in the nets inside too and meets the error; a ``step`` takes only
        the loaded net's own transitions, and it has none."""
        owner = await self.loaded("guard", where)
        assert await self.ask(owner, "fire") == [{"id": "9", "error": {
            "code": "net_function_failed", "message": f"a firing met an error before any launch: {RAISED['guard']}",
        }}]
        assert await self.ask(owner, "step") == [
            {"id": "9", "result": {"firings": [], "marking_stamp": 0, "running": False, "running_stamp": 0}},
        ]
        [stopped] = [line["params"] for line in await self.ask(owner, "start") if line.get("method") == "execution_stopped"]
        assert stopped["reason"] == "transition_failed"

    @pytest.mark.asyncio
    async def test_a_filter_over_all_and_a_designers_filter_are_refused_in_a_query(self):
        owner = Owner(Registry.from_factories([weighbridge]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "weighbridge"}})
        for index, raw in enumerate(({"function": "heaviest_two", "over": "all"}, {"function": "even_zone"})):
            line = (await owner.handle({"id": str(index + 2), "method": "query", "params": {"filter": raw}})).lines[-1]
            assert line["error"]["code"] == "invalid_params"
            assert "take the standard filters only" in line["error"]["message"]

    @pytest.mark.asyncio
    async def test_the_topology_shows_each_filter_as_declared(self):
        @petri_net(name="every-filter")
        def every_filter() -> Net:
            return NetOperations.build([
                Place("Dock", Parcel, keys=KEYS), Place("Out", Parcel),
                Transition("Lift", all_through, inputs=[
                    Arcs.take("parcels", "Dock", list_of="all", filter=Filters.over_all(heaviest_two)),
                ], outputs=[Arcs.output("out", "Out", count=Arcs.as_many_as("parcels"))]),
                Transition("Claim", through, inputs=[
                    Arcs.take("parcel", "Dock", filter=Filters.function(even_zone)),
                    Arcs.inhibit("rush", "Dock", filter=Filters.one_of("zone", [7, 9])),
                ], outputs=[Arcs.output("out", "Out")]),
            ], params={"limit": 20.0})

        owner = Owner(Registry.from_factories([every_filter]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "every-filter"}})
        state = (await owner.handle({"id": "2", "method": "get_state"})).lines[-1]["result"]
        filters = {(arc["transition"], arc["name"]): arc.get("filter") for arc in state["topology"]["arcs"]}
        assert filters[("Lift", "parcels")] == {"function": "heaviest_two", "over": "all"}
        assert filters[("Claim", "parcel")] == {"function": "even_zone"}
        assert filters[("Claim", "rush")] == {"function": "one_of", "key": "zone", "values": [7, 9]}
        assert state["topology"]["places"][0]["keys"][2] == {"name": "courier", "kind": "string", "optional": True}


def test_a_key_declared_outright_may_be_absent():
    place = Place("Dock", Parcel, [parcel("a")], keys={"courier": Key(lambda p: p.courier, str, optional=True)})
    assert place.keys is not None and place.keys["courier"].optional
    assert Filtering.keeps(Filters.absent("courier"), place, place.tokens[0], {})


class TestTheConformanceDepot:
    """The shared net ``depot`` (PROTOCOL.md §11), run in the library as transcript
    23 runs it over the wire."""

    def test_every_parcel_goes_where_its_keys_send_it(self):
        from tests.protocol_nets.depot import Parcel as DepotParcel, depot, two_heaviest

        net = depot()
        arrivals = [
            DepotParcel(id="p1", weight=12.5, zone=2), DepotParcel(id="p2", weight=20.0, zone=1, courier="Ada"),
            DepotParcel(id="p3", weight=20.5, zone=3, courier="Ben"), DepotParcel(id="p4", weight=35.0, zone=4),
            DepotParcel(id="p5", weight=45.0, zone=5, courier="Cy"), DepotParcel(id="p6", weight=35.0, zone=6),
            DepotParcel(id="p7", weight=8.0, zone=3, courier="Di"), DepotParcel(id="p8", weight=15.0, zone=7),
            DepotParcel(id="p9", weight=5.0, zone=1, courier="Eve"),
        ]
        NestedNets.put(net, "Dock", arrivals)
        fire_all(net)
        where = {place.name: [token.id for token in place.tokens] for place in net.places}
        # The station declared last goes first, so each heavy parcel
        # is lifted as soon as it is weighed, alone, in the order of arrival.
        assert where == {
            "Dock": [], "Heavy": [], "Light": [], "Held": ["p8"], "Crane": ["p3", "p4", "p5", "p6"],
            "Van": ["p2", "p9"], "Truck": ["p7"], "Claimed": ["p1"],
            "Shelf": [], "Pallets": [], "Picked": [], "North Bay": [], "South Bay": [], "Bookings": [],
            "Trailer": [], "Returns": [],
        }
        older, heavier, newer = (DepotParcel(id=name, weight=weight, zone=1) for name, weight in
                                 (("a", 35.0), ("b", 45.0), ("c", 35.0)))
        assert two_heaviest([older, heavier, newer]) == [heavier, older], "a tie goes to the older parcel"

    def test_the_inhibitor_holds_the_truck_back_while_a_rush_parcel_waits(self):
        from tests.protocol_nets.depot import Parcel as DepotParcel, depot

        net = depot()
        NestedNets.put(net, "Dock", [DepotParcel(id="p7", weight=8.0, zone=3, courier="Di")])
        asyncio.run(fire_and_land(net, times=1))
        NestedNets.put(net, "Dock", [DepotParcel(id="rush", weight=25.0, zone=9)])
        def enabled() -> list[str]:
            return [name for name, status in TransitionStatuses.of_net(net).items() if status.enabling.enabled]

        assert enabled() == ["weigh_heavy"], "the rush parcel at the dock holds load_truck back"
        asyncio.run(fire_and_land(net, times=1))
        assert enabled() == ["lift", "load_truck"], "and lets it go once weighed"


class TestOneNameOneFunction:

    def test_two_functions_by_one_name_in_a_net_are_refused(self):
        def in_zone(zone: int) -> Filter:
            return Filters.function(lambda parcel: parcel.zone == zone, name="in_zone")

        with pytest.raises(ValueError, match="input arc 'b' of transition 'Move' has a filter named 'in_zone', as "
                                             "a function of input arc 'a' of transition 'Move' is, but is another "
                                             "function"):
            dock(Arcs.take("a", "Dock", filter=in_zone(1)), Arcs.take("b", "Dock", filter=in_zone(2)),
                 function=lambda a, b: a)
        shared = Filters.function(even_zone)
        assert dock(Arcs.take("a", "Dock", filter=shared), Arcs.take("b", "Dock", filter=Filters.function(even_zone)),
                    function=lambda a, b: a) is not None, "one function under its name, given twice"

    def test_one_of_takes_its_values_in_an_order(self):
        with pytest.raises(TypeError, match="in the order to show them, not set"):
            Filters.one_of("zone", {7, 9})
        assert Filters.one_of("zone", (9, 7)).values == (9, 7)

    def test_the_tooltip_writes_text_as_it_is(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel

        assert NodeLabel.filter_label(Filters.equal("courier", "Zoë")) == 'courier = "Zoë"'

    def test_the_label_of_each_filter(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel

        assert NodeLabel.filter_label(Filters.all_of(
            Filters.one_of("class", ["Bird", "Mammal"]), Filters.equal("flying", True), Filters.at_least("legs", 2),
        )) == 'class in {"Bird", "Mammal"} and flying = true and legs >= 2'
        assert NodeLabel.filter_label(Filters.equal("class", Parameter("season"))) == "class = $season"
        assert NodeLabel.filter_label(Filters.greater_than("weight", 20.5)) == "weight > 20.5"
        assert NodeLabel.filter_label(Filters.absent("courier")) == "courier absent"
        assert NodeLabel.filter_label(Filters.function(lambda unit: True, name="ready")) == "ready"
        assert NodeLabel.filter_label(Filters.over_all(lambda units: units, name="two_best")) == "two_best over all"
