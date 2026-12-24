"""Guards.

A guard is made only through ``Guards`` and is handed its inputs, never the net:
a designer's guard names, as its arguments, the input arcs of its transition and
the parameters of the net it asks for; ``same_key`` pairs two arcs by a key of
each; ``all_of`` joins guards. It is asked of each candidate binding, so its
transition is enabled when a choice of tokens passes it, and a launch fires that
choice. What a guard may ask for is checked when the net is built."""

import asyncio
import re
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Counts, Guard, Guards, InputArc, Net, NetOperations, Place, Priorities, Timings, Transition,
    TransitionStatuses, petri_net,
)
from petritype.core.filters import Filters, GuardJson
from petritype.core.net_components import NestedNets, NetParams, ReadOnlyError
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner
from firing_helpers import fire_and_land, land_in_flight


class Parcel(BaseModel):
    name: str
    weight: int
    zone: Optional[int] = None


class Van(BaseModel):
    name: str
    room: int
    zone: int


def load(parcel: Parcel, van: Van) -> str:
    return f"{parcel.name} in {van.name}"


def fits(parcel: Parcel, van: Van) -> bool:
    return parcel.weight <= van.room


def depot(parcels: list[Parcel], vans: list[Van], guard: Guard, **params) -> Net:
    return NetOperations.build([
        Place("Parcels", Parcel, parcels, keys=("zone",)),
        Place("Vans", Van, vans, keys=("zone",)),
        Place("Loaded", str),
        Transition(
            "Load", load, guard=guard,
            inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")],
            outputs=[Arcs.output("loaded", "Loaded")],
        ),
    ], params=params)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


def enabled(net: Net, name: str) -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


def fire_all(net: Net) -> int:
    fired = asyncio.run(fire_and_land(net, times=None))
    return fired


HEAVY = Parcel(name="piano", weight=90, zone=1)
LIGHT = Parcel(name="lamp", weight=5, zone=2)
SMALL = Van(name="small", room=10, zone=2)
BIG = Van(name="big", room=100, zone=1)


class TestMakingAGuard:

    def test_a_designers_guard_goes_by_its_functions_name_and_asks_for_its_arguments(self):
        guard = Guards.function(fits)
        assert guard.function == "fits" and guard.asks == ("parcel", "van")
        assert Guards.function(lambda van: True, name="any_van").function == "any_van"

    @pytest.mark.parametrize("make, error, why", [
        (lambda: Guards.function(lambda van: True), ValueError, "needs a name for a function without one"),
        (lambda: Guards.function(fits, name="same_key"), ValueError, "'same_key' is a standard filter's or guard's"),
        (lambda: Guards.function(fits, name="equal"), ValueError, "'equal' is a standard filter's or guard's"),
        (lambda: Guards.function(lambda: True, name="always"), TypeError, "asks for nothing"),
        (lambda: Guards.function(lambda *tokens: True, name="many"), TypeError, "cannot be given by name"),
        (lambda: Guards.function(lambda van, /: True, name="first"), TypeError, "cannot be given by name"),
        (lambda: Guards.function("fits"), TypeError, "takes a function, not str"),  # type: ignore[arg-type]
        (lambda: Guards.same_key(("parcel", "zone"), ("parcel", "zone")), ValueError, "with itself"),
        (lambda: Guards.same_key(("parcel", "zone"), "van"), TypeError, "two pairs"),  # type: ignore[arg-type]
        (lambda: Guards.same_key(("parcel", ""), ("van", "zone")), ValueError, "one character or more"),
        (lambda: Guards.all_of(), ValueError, "joins no guards"),
    ])
    def test_what_is_refused_as_it_is_made(self, make, error, why):
        with pytest.raises(error, match=re.escape(why)):
            make()

    def test_an_async_guard_is_refused(self):
        async def later(van: Van) -> bool:
            return True

        with pytest.raises(TypeError, match="an async function cannot answer it"):
            Guards.function(later)

    def test_a_bare_function_is_no_guard(self):
        with pytest.raises(TypeError, match=re.escape("a Guard made by Guards, not a bare function: Guards.function(f)")):
            Transition("Load", load, guard=fits, inputs=[Arcs.take("parcel", "P"), Arcs.take("van", "V")])


class TestWhatAGuardIsHanded:

    def test_the_tokens_of_the_arcs_it_names_and_the_first_choice_it_passes_fires(self):
        """The oldest parcel fits no van; the search tries the next parcel."""
        net = depot([HEAVY, LIGHT], [SMALL], Guards.function(fits))
        assert enabled(net, "Load")
        assert fire_all(net) == 1
        assert tokens(net, "Loaded") == ["lamp in small"] and tokens(net, "Parcels") == [HEAVY]

    def test_no_choice_passes_and_nothing_fires(self):
        net = depot([HEAVY], [SMALL], Guards.function(fits))
        assert not enabled(net, "Load") and fire_all(net) == 0 and tokens(net, "Parcels") == [HEAVY]

    def test_a_weight_and_all_hand_lists_oldest_first(self):
        handed = []

        def light_enough(parcels: list[Parcel], vans: list[Van]) -> bool:
            handed.append((tuple(parcel.name for parcel in parcels), tuple(van.name for van in vans)))
            return sum(parcel.weight for parcel in parcels) <= sum(van.room for van in vans)

        def load_all(parcels: list[Parcel], vans: list[Van]) -> str:
            return "loaded"

        net = NetOperations.build([
            Place("Parcels", Parcel, [HEAVY, LIGHT, Parcel(name="book", weight=1)]),
            Place("Vans", Van, [SMALL]),
            Place("Loaded", str),
            Transition(
                "Load", load_all, guard=Guards.function(light_enough),
                inputs=[Arcs.take("parcels", "Parcels", list_of=2), Arcs.read("vans", "Vans", list_of="all")],
                outputs=[Arcs.output("loaded", "Loaded")],
            ),
        ])
        assert fire_all(net) == 1
        assert tokens(net, "Parcels") == [HEAVY], "the sets of two in order of age: the third passes"
        assert set(handed) >= {(("piano", "lamp"), ("small",)), (("lamp", "book"), ("small",))}

    def test_a_parameter_as_it_stands(self):
        def light(parcel: Parcel, limit: int) -> bool:
            return parcel.weight <= limit

        net = NetOperations.build([
            Place("Parcels", Parcel, [HEAVY]), Place("Loaded", str),
            Transition("Load", lambda parcel: parcel.name, guard=Guards.function(light),
                       inputs=[Arcs.take("parcel", "Parcels")], outputs=[Arcs.output("loaded", "Loaded")]),
        ], params={"limit": 10})
        assert not enabled(net, "Load")
        NetParams.set(net, "limit", 100)
        assert enabled(net, "Load") and fire_all(net) == 1

    def test_a_parameter_alone_on_a_transition_with_no_inputs(self):
        def open_(shift: str) -> bool:
            return shift == "day"

        net = NetOperations.build([
            Place("Ticks", str),
            Transition("Tick", lambda: "tick", guard=Guards.function(open_, name="open"),
                       outputs=[Arcs.output("tick", "Ticks")]),
        ], params={"shift": "night"})
        assert not enabled(net, "Tick")
        NetParams.set(net, "shift", "day")
        assert enabled(net, "Tick")
        asyncio.run(fire_and_land(net, times=2))
        assert tokens(net, "Ticks") == ["tick", "tick"]

    def test_an_argument_may_have_any_name(self):
        """A guard is called by keyword, so an arc or a parameter may be named as the
        library's own words are, ``kind`` or ``function``."""

        def kind_matches(function: Parcel, kind: str) -> bool:
            return function.name == kind

        net = NetOperations.build([
            Place("Parcels", Parcel, [HEAVY, LIGHT]), Place("Loaded", str),
            Transition("Load", lambda function: function.name, guard=Guards.function(kind_matches),
                       inputs=[Arcs.take("function", "Parcels")], outputs=[Arcs.output("loaded", "Loaded")]),
        ], params={"kind": "lamp"})
        assert fire_all(net) == 1 and tokens(net, "Loaded") == ["lamp"]

    def test_a_guard_on_a_token_that_carries_a_net_changes_no_net(self):
        def inner() -> Net:
            return NetOperations.build([Place("Seats", str, port=True)])

        def board_while_asked(cabin: Net) -> bool:
            NestedNets.put(cabin, "Seats", ["stowaway"])
            return True

        net = NetOperations.build([
            Place("Cabins", Net, [inner()], nested=True), Place("Out", str),
            Transition("Go", lambda cabin: "gone", guard=Guards.function(board_while_asked),
                       inputs=[Arcs.read("cabin", "Cabins")], outputs=[Arcs.output("out", "Out")]),
        ])
        with pytest.raises(ReadOnlyError):
            fire_all(net)
        assert tokens(net.place("Cabins").tokens[0], "Seats") == []

    def test_a_guard_that_raises_fails_what_asked(self):
        def broken(parcel: Parcel) -> bool:
            raise RuntimeError("no scales")

        net = depot([LIGHT], [SMALL], Guards.function(broken))
        with pytest.raises(RuntimeError, match="no scales"):
            fire_all(net)
        assert tokens(net, "Parcels") == [LIGHT]


class TestWhatIsRefusedWhenTheNetIsBuilt:

    def test_an_argument_that_names_neither_an_arc_nor_a_parameter(self):
        def heavy(parcel: Parcel, scale: int) -> bool:
            return True

        with pytest.raises(ValueError, match=re.escape(
            "the guard of transition 'Load', 'heavy', asks for 'scale', which is neither an input arc of the "
            "transition nor a parameter of the net"
        )):
            depot([], [], Guards.function(heavy))
        assert depot([], [], Guards.function(heavy), scale=3) is not None

    def test_a_fixed_keyword_of_the_transition_function_is_not_offered(self):
        def heavy(parcel: Parcel, scale: int) -> bool:
            return True

        with pytest.raises(ValueError, match="a keyword the transition fixes for its transition function is not handed to a guard"):
            NetOperations.build([
                Place("Parcels", Parcel), Place("Loaded", str),
                Transition("Load", lambda parcel, scale: "x", kwargs={"scale": 3}, guard=Guards.function(heavy),
                           inputs=[Arcs.take("parcel", "Parcels")], outputs=[Arcs.output("loaded", "Loaded")]),
            ])

    def test_an_argument_that_names_an_inhibitor_arc(self):
        def quiet(parcel: Parcel, rush: Parcel) -> bool:
            return True

        with pytest.raises(ValueError, match="asks for 'rush', an inhibitor arc, which hands nothing"):
            NetOperations.build([
                Place("Parcels", Parcel), Place("Rush", Parcel), Place("Loaded", str),
                Transition("Load", lambda parcel: "x", guard=Guards.function(quiet),
                           inputs=[Arcs.take("parcel", "Parcels"), Arcs.inhibit("rush", "Rush")],
                           outputs=[Arcs.output("loaded", "Loaded")]),
            ])

    def test_one_name_stands_for_one_function_among_filters_and_guards(self):
        def heavy_parcel(parcel: Parcel) -> bool:
            return parcel.weight > 50

        def heavy_guard(parcel: Parcel) -> bool:
            return parcel.weight > 50

        with pytest.raises(ValueError, match=(
            "a name names one function in a net, among its filters, guards, priorities, selector, timings, deadlines, "
            "waits between tries, placement functions and binding functions"
        )):
            NetOperations.build([
                Place("Parcels", Parcel), Place("Loaded", str),
                Transition("Load", lambda parcel: "x", guard=Guards.function(heavy_guard, name="heavy"),
                           inputs=[Arcs.take("parcel", "Parcels", filter=Filters.function(heavy_parcel, name="heavy"))],
                           outputs=[Arcs.output("loaded", "Loaded")]),
            ])

    def test_one_function_given_as_functions_of_two_kinds_is_two_functions(self):
        """Each kind is handed something else and answers something else, so one name
        would stand for two (``rules/nets-and-tokens.md`` 15)."""
        def heavy(parcel: Any) -> Any:
            return True

        def one(parcel: Any) -> str:
            return "x"

        def every(parcel: list[Parcel]) -> str:
            return "x"

        def in_a_filter(made: Any) -> InputArc:
            return Arcs.take("parcel", "Parcels", list_of="all" if made.over == "all" else None, filter=made)

        plain = Arcs.take("parcel", "Parcels")
        guard, filter, over_all = Guards.function(heavy), Filters.function(heavy), Filters.over_all(heavy)
        priority, timing = Priorities.function(heavy), Timings.function(heavy)

        def built(first: InputArc = plain, second: InputArc = plain, *, on_first: Any = None, on_second: Any = None):
            sent = every if second.list_of == "all" else one
            return NetOperations.build([
                Place("Parcels", Parcel), Place("Loaded", str),
                Transition("Load", lambda parcel: "x", inputs=[first], outputs=[Arcs.output("loaded", "Loaded")],
                           **on_first or {}),
                Transition("Ship", sent, inputs=[second], outputs=[Arcs.output("loaded", "Loaded")],
                           **on_second or {}),
            ])

        filtered = "input arc 'parcel' of transition 'Ship' has a filter named 'heavy'"
        load, ship = "of transition 'Load'", "of transition 'Ship'"
        for arrange, said in [
            (lambda: built(in_a_filter(filter), on_first={"guard": guard}),
             f"input arc 'parcel' {load} has a filter named 'heavy', as a function of the guard {load} is, but it is a "
             "filter where that is a guard, and so another function; a name names one function in a net, among its "
             "filters, guards, priorities, selector, timings, deadlines, waits between tries, placement functions and "
             "binding functions: name the two apart"),
            (lambda: built(in_a_filter(filter), on_second={"guard": guard}),
             f"the guard {ship} is named 'heavy', as a function of input arc 'parcel' {load} is, but it is a guard "
             "where that is a filter, and so another function"),
            (lambda: built(in_a_filter(filter), in_a_filter(over_all)),
             f"{filtered}, as a function of input arc 'parcel' {load} is, but it is a filter over all where that is a "
             "filter, and so another function"),
            (lambda: built(on_first={"priority": priority}, on_second={"guard": guard}),
             f"the guard {ship} is named 'heavy', as a function of the priority {load} is, but it is a guard where "
             "that is a priority, and so another function"),
            (lambda: built(on_first={"priority": priority}, on_second={"timing": timing}),
             f"the timing {ship} is named 'heavy', as a function of the priority {load} is, but it is a timing where "
             "that is a priority, and so another function"),
        ]:
            with pytest.raises(ValueError, match=re.escape(said)):
                arrange()

        assert built(in_a_filter(filter), in_a_filter(filter)) is not None, "one filter on two arcs"
        assert built(on_first={"guard": guard}, on_second={"guard": Guards.function(heavy)}) is not None
        assert built(on_first={"timing": timing}, on_second={"net_time_deadline": timing}) is not None, (
            "a deadline is a timing function, as a timing is"
        )


# --- same_key and all_of -----------------------------------------------------------------------------


SAME_ZONE = Guards.same_key(("parcel", "zone"), ("van", "zone"))


class TestSameKey:

    def test_it_pairs_by_the_key_of_each_arc(self):
        net = depot([HEAVY, LIGHT], [SMALL, BIG], SAME_ZONE)
        assert fire_all(net) == 2
        assert tokens(net, "Loaded") == ["piano in big", "lamp in small"]

    def test_the_oldest_token_with_a_match_and_its_oldest_match(self):
        other = Van(name="other", room=5, zone=2)
        net = depot([Parcel(name="stray", weight=1, zone=9), LIGHT], [other, SMALL], SAME_ZONE)
        asyncio.run(fire_and_land(net, times=1))
        assert tokens(net, "Loaded") == ["lamp in other"]

    def test_a_missing_key_never_pairs(self):
        net = depot([Parcel(name="unknown", weight=1)], [SMALL], SAME_ZONE)
        assert not enabled(net, "Load")

    def test_with_a_designers_guard_it_is_asked_only_of_the_pairs_looked_up(self):
        def fits_in_zone(parcel: Parcel, van: Van) -> bool:
            assert parcel.zone == van.zone, "asked of a pair the lookup did not give"
            return parcel.weight <= van.room

        net = depot([HEAVY, LIGHT], [SMALL, Van(name="tiny", room=1, zone=1), BIG],
                    Guards.all_of(SAME_ZONE, Guards.function(fits_in_zone)))
        assert fire_all(net) == 2
        assert tokens(net, "Loaded") == ["piano in big", "lamp in small"]

    def test_two_keys_pair_one_couple_through_all_of(self):
        class Box(BaseModel):
            zone: int
            day: str

        net = NetOperations.build([
            Place("Parcels", Box, [Box(zone=1, day="mon"), Box(zone=1, day="tue")], keys=("zone", "day")),
            Place("Vans", Box, [Box(zone=1, day="tue")], keys=("zone", "day")),
            Place("Loaded", str),
            Transition(
                "Load", lambda parcel, van: parcel.day,
                guard=Guards.all_of(Guards.same_key(("parcel", "zone"), ("van", "zone")),
                                    Guards.same_key(("van", "day"), ("parcel", "day"))),
                inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")],
                outputs=[Arcs.output("loaded", "Loaded")],
            ),
        ])
        assert fire_all(net) == 1 and tokens(net, "Loaded") == ["tue"]

    def test_several_arcs_paired_with_one(self):
        net = NetOperations.build([
            Place("Parcels", Parcel, [LIGHT], keys=("zone",)),
            Place("Vans", Van, [BIG, SMALL], keys=("zone",)),
            Place("Drivers", Van, [Van(name="ada", room=0, zone=1), Van(name="bram", room=0, zone=2)], keys=("zone",)),
            Place("Loaded", str),
            Transition(
                "Load", lambda parcel, van, driver: f"{van.name} by {driver.name}",
                guard=Guards.all_of(SAME_ZONE, Guards.same_key(("parcel", "zone"), ("driver", "zone"))),
                inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), Arcs.read("driver", "Drivers")],
                outputs=[Arcs.output("loaded", "Loaded")],
            ),
        ])
        assert fire_all(net) == 1 and tokens(net, "Loaded") == ["small by bram"]

    def test_each_arcs_own_filter_stays_on_it(self):
        net = NetOperations.build([
            Place("Parcels", Parcel, [LIGHT], keys=("zone",)),
            Place("Vans", Van, [SMALL, Van(name="spare", room=99, zone=2)], keys=("zone", "room")),
            Place("Loaded", str),
            Transition("Load", load, guard=SAME_ZONE,
                       inputs=[Arcs.take("parcel", "Parcels"),
                               Arcs.take("van", "Vans", filter=Filters.greater_than("room", 50))],
                       outputs=[Arcs.output("loaded", "Loaded")]),
        ])
        assert fire_all(net) == 1 and tokens(net, "Loaded") == ["lamp in spare"]


def into_many(parcel: Parcel, van: list[Van]) -> str:
    return "x"


def pair_net(guard: Guard, *inputs, parcel_keys=("zone",), van_type=Van, function=lambda **arcs: "x") -> Net:
    return NetOperations.build([
        Place("Parcels", Parcel, keys=parcel_keys),
        Place("Vans", van_type, keys=("zone",)),
        Place("Drivers", Van, keys=("zone",)),
        Place("Loaded", str),
        Transition("Load", function, guard=guard, inputs=list(inputs), outputs=[Arcs.output("loaded", "Loaded")]),
    ])


class TestSameKeyRefusals:

    @pytest.mark.parametrize("inputs, why", [
        ([Arcs.take("parcel", "Parcels")], "the transition has no input arc 'van'"),
        ([Arcs.take("parcel", "Parcels"), Arcs.inhibit("van", "Vans")], "an inhibitor arc hands none"),
    ])
    def test_the_arcs_it_pairs(self, inputs, why):
        with pytest.raises(ValueError, match=re.escape(why)):
            pair_net(SAME_ZONE, *inputs)

    def test_an_arc_it_pairs_may_share_its_place(self):
        """The spare van is the oldest the paired van left."""
        net = NetOperations.build([
            Place("Parcels", Parcel, [HEAVY], keys=("zone",)),
            Place("Vans", Van, [SMALL, BIG, Van(name="spare", room=1, zone=2)], keys=("zone",)),
            Place("Loaded", str),
            Transition(
                "Load", lambda parcel, van, spare: f"{van.name} and {spare.name}", guard=SAME_ZONE,
                inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), Arcs.take("spare", "Vans")],
                outputs=[Arcs.output("loaded", "Loaded")],
            ),
        ])
        assert fire_all(net) == 1 and tokens(net, "Loaded") == ["big and small"]

    @pytest.mark.parametrize("van, why", [
        (Arcs.take("van", "Vans", list_of=2), "which declares list_of=2"),
        (Arcs.read("van", "Vans", list_of="all"), "which declares list_of='all'"),
        (Arcs.take("van", "Vans", list_of=1), "which declares list_of=1; same_key pairs one token with one token"),
    ])
    def test_both_arcs_give_one_token(self, van, why):
        with pytest.raises(ValueError, match=re.escape(why)):
            pair_net(SAME_ZONE, Arcs.take("parcel", "Parcels"), van, function=into_many)

    def test_a_key_the_place_does_not_declare(self):
        with pytest.raises(ValueError, match="pairs arc 'parcel' by key 'zone', which 'Parcels' does not declare"):
            pair_net(SAME_ZONE, Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), parcel_keys=("weight",))

    def test_keys_of_two_kinds_and_a_key_with_a_fraction(self):
        class Lorry(BaseModel):
            zone: str

        with pytest.raises(ValueError, match="keys of two kinds are never equal"):
            pair_net(SAME_ZONE, Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), van_type=Lorry)

        class Barge(BaseModel):
            zone: float

        with pytest.raises(ValueError, match="a number with a fraction on 'Vans', which is compared by order only"):
            pair_net(SAME_ZONE, Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), van_type=Barge)

    def test_a_chain_and_an_arc_paired_on_two(self):
        arcs = (Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"), Arcs.read("driver", "Drivers"))
        with pytest.raises(ValueError, match="pairs arc 'van' on arc 'parcel' and pairs another arc on it, a chain"):
            pair_net(Guards.all_of(SAME_ZONE, Guards.same_key(("van", "zone"), ("driver", "zone"))), *arcs)
        with pytest.raises(ValueError, match="pairs arc 'driver' on two arcs, 'parcel' and 'van'"):
            pair_net(Guards.all_of(Guards.same_key(("parcel", "zone"), ("driver", "zone")),
                                   Guards.same_key(("driver", "zone"), ("van", "zone"))), *arcs)

    def test_an_inhibitor_arc_may_share_a_place_with_a_paired_arc(self):
        assert pair_net(SAME_ZONE, Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans"),
                        Arcs.inhibit("busy", "Vans", count=3)) is not None


# --- the wire ------------------------------------------------------------------------------------------


class TestGuardJson:

    def test_a_guard_reads_back_as_it_was_written(self):
        guard = Guards.all_of(SAME_ZONE, Guards.function(fits))
        written = GuardJson.write(guard)
        assert written == {"function": "all_of", "guards": [
            {"function": "same_key", "arcs": [{"arc": "parcel", "key": "zone"}, {"arc": "van", "key": "zone"}]},
            {"function": "fits"},
        ]}
        read = GuardJson.read(written, by_name=True)
        assert GuardJson.write(read) == written

    @pytest.mark.parametrize("raw, why", [
        ({}, 'a guard has no "function"'),
        ({"function": "fits", "arcs": []}, "a designer's guard 'fits' is its name alone, with no arcs"),
        ({"function": "same_key", "arcs": [{"arc": "parcel", "key": "zone"}]}, "pairs two arcs"),
        ({"function": "same_key", "arcs": [{"arc": "parcel"}, {"arc": "van", "key": "zone"}]},
         'a list of two {"arc", "key"} objects'),
        ({"function": "all_of", "guards": []}, "joins no guards"),
        ({"function": "all_of", "guards": [{"function": "fits"}], "arcs": []}, "and nothing else"),
    ])
    def test_members_that_do_not_fit_are_refused(self, raw, why):
        with pytest.raises(ValueError, match=re.escape(why)):
            GuardJson.read(raw, by_name=True)

    def test_without_by_name_a_designers_guard_is_unknown(self):
        with pytest.raises(LookupError, match="no standard guard is named 'fits'"):
            GuardJson.read({"function": "fits"}, by_name=False)


# --- every execution mode ------------------------------------------------------------------------------


@petri_net(name="fitting-depot", description="A parcel goes in a van it fits")
def fitting_depot() -> Net:
    return depot([HEAVY, LIGHT], [SMALL], Guards.all_of(Guards.function(fits)))


class TestEveryMode:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_the_runner_fires_what_the_guard_passes(self, mode):
        net = fitting_depot()
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.transition_counts == {"Load": Counts(reserved=1, launched=1, landed=1)}
        assert tokens(net, "Loaded") == ["lamp in small"]

    def test_a_fire_command(self):
        net = fitting_depot()
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Load"))
        assert Runner.drain_inbox(ctx) == 1
        asyncio.run(land_in_flight(net))
        assert tokens(net, "Loaded") == ["lamp in small"]

    @pytest.mark.asyncio
    async def test_the_protocol_runner(self):
        owner = Owner(Registry.from_factories([fitting_depot]))
        sent = []

        async def send(method: str, params=None) -> list[dict]:
            sent.append(method)
            out = await owner.handle({"id": str(len(sent)), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        await send("load", {"net": "fitting-depot"})
        state = (await send("get_state"))[-1]["result"]
        assert state["transitions"]["Load"]["enabled"] is True
        lines = await send("fire", {"wait": True})
        launched = next(line["params"] for line in lines if line.get("method") == "launched")
        piano, lamp, small = "1", "2", "3"
        assert launched["tokens"] == [
            {"arc": "parcel", "place": "Parcels", "id": lamp, "does": "take"},
            {"arc": "van", "place": "Vans", "id": small, "does": "take"},
        ] and piano
        state = (await send("get_state"))[-1]["result"]
        assert state["transitions"]["Load"]["enabled"] is False


class TestTheTopologyAndTheDrawing:

    def test_a_guarded_transition_carries_its_guard_and_another_none(self):
        from petritype.runner.translate import Topologies

        net = NetOperations.build([
            Place("Parcels", Parcel, keys=("zone",)), Place("Vans", Van, keys=("zone",)), Place("Loaded", str),
            Transition("Load", load, guard=Guards.all_of(SAME_ZONE, Guards.function(fits)),
                       inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")],
                       outputs=[Arcs.output("loaded", "Loaded")]),
            Transition("Unload", lambda loaded: None, inputs=[Arcs.take("loaded", "Loaded")]),
        ])
        written = {
            transition["name"]: transition
            for transition in Topologies.of(net).model_dump(mode="json", exclude_none=True)["transitions"]
        }
        assert written["Load"]["guard"] == {"function": "all_of", "guards": [
            {"function": "same_key", "arcs": [{"arc": "parcel", "key": "zone"}, {"arc": "van", "key": "zone"}]},
            {"function": "fits"},
        ]}
        assert "guard" not in written["Unload"]

    def test_a_topology_read_keeps_a_guard_by_name_and_refuses_one_that_does_not_fit(self):
        from pydantic import ValidationError

        from petritype.runner import protocol as wire

        load = {"name": "Load", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
                "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": False}
        read = wire.TopologyTransition.model_validate({**load, "guard": {"function": "fits"}})
        assert read.guard == {"function": "fits"}
        with pytest.raises(ValidationError, match="is its name alone"):
            wire.TopologyTransition.model_validate({**load, "guard": {"function": "fits", "key": "zone"}})
        with pytest.raises(ValidationError, match='a guard has no "function"'):
            wire.TopologyTransition.model_validate({**load, "guard": {"arcs": []}})

    def test_the_drawing_writes_the_guard_in_brackets_under_the_name(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        assert NodeLabel.guard_label(Guards.all_of(SAME_ZONE, Guards.function(fits))) == "parcel.zone = van.zone and fits"
        nested = Guards.all_of(Guards.function(fits), Guards.all_of(SAME_ZONE, Guards.function(load_ok, name="ok")))
        assert NodeLabel.guard_label(nested) == "fits and (parcel.zone = van.zone and ok)"
        transition = Transition("Load", load, guard=Guards.all_of(SAME_ZONE, Guards.function(fits)),
                                inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")])
        assert NodeLabel.default_transition(transition) == "Load\n[parcel.zone = van.zone and fits]\n(load)"
        assert SimpleGraphvizVisualization.transition_node_label(transition) == NodeLabel.default_transition(transition)
        plain = Transition("Unload", load, inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")])
        assert NodeLabel.default_transition(plain) == "Unload\n(load)"

    def test_an_arc_paired_by_same_key_is_drawn_plain(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        net = depot([], [], SAME_ZONE)
        for arc in net.transition_named("Load").inputs:
            assert "style" not in ArcMarks.of(arc) and "tooltip" not in ArcMarks.of(arc)


def load_ok(parcel: Parcel) -> bool:
    return True
