"""A transition function's reach into a net its token carries (stage 4, step 3).

An input arc that takes names in its reach (``reaches``) every place of the nets its
tokens carry that its transition function changes, exposed net or encapsulated, and
may say there, in an output arc's words (``Arcs.reach``), how many tokens the
transition function puts and whether it passes tokens on, and in an input arc's
words what it removes; an entry that removes and states no put puts none. What a
reach declares is checked when the net is built, as the transition function writes
and as the firing lands, and a change at a place the reach does not name is refused
with ``UndeclaredReachError``. Into a place with a capacity a reach declares a most,
for which a firing reserves room as it takes the token, and a token whose net has no
room is passed over; a net arriving where an arc reaches it with a capacity and no
most is refused, by every path it may arrive. Each entry is drawn as an arrow into a
cell on the place for what the transition function puts and one out of it for what
it removes, and the wire tells each entry with what it declares. What a removal adds
is in ``tests/test_a_reach_states_what_it_removes.py``.
"""

import asyncio
import re
from typing import Any, Optional

import pytest
from pydantic import BaseModel, ValidationError

from petritype import (
    Arcs,
    CarriedPlace,
    EncapsulatedNetError,
    Extend,
    Failed,
    Filters,
    LeftBehind,
    NestedNets,
    Net,
    NetJson,
    NotEnabledError,
    PassOn,
    PathStep,
    Place,
    PlaceLimits,
    Port,
    Reach,
    Reserved,
    Results,
    RunContext,
    Runner,
    SetTokens,
    SubnetPlace,
    Templates,
    TokensBeingReadError,
    Transition,
    TransitionStatuses,
    UndeclaredReachError,
)
from petritype.core.net_components import NetOperations, _Refusals
from petritype.plotting.rustworkx_to_graphviz import ArcMarks
from petritype.runner.translate import Topologies


def garage(
    *present: int, capacity: Optional[int] = None, exposed: bool = True, template: str = "Garage",
) -> Net:
    """A garage: ``Bays`` of buses, with the capacity given, and a ``Log`` of its own;
    both ports, declared exposed unless ``exposed`` is false."""
    return NetOperations.build([
        Place("Bays", int, list(present), port=True, capacity=capacity),
        Place("Log", str, port=True),
    ], template=template, exposed=exposed)


def depot(
    function: Any, reaches: Any = ("Bays",), *garages: Net, buses: tuple[int, ...] = (), bus: Any = None,
    waits: bool = False,
) -> Net:
    """``Park`` takes the oldest garage from ``Garages`` through an arc that reaches
    ``reaches`` and, with ``bus`` (an input arc), buses from ``Buses``; ``function``
    is handed them and its result goes back: the garage passed on, the buses
    nowhere. The depot is declared exposed, so the program writes the garages it
    holds."""
    inputs = [Arcs.take("garage", "Garages", reaches=reaches)]
    if bus is not None:
        inputs.append(bus)
    return NetOperations.build([
        Place("Garages", Net, list(garages) or [garage()], nested=True, stepping="passive"),
        Place("Buses", int, list(buses)),
        Transition("Park", function, inline=True, waits_for_launch=waits, inputs=inputs,
                   outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
    ], exposed=True)


def putting(*values: Any, place: str = "Bays"):
    """A transition function that puts ``values`` into ``place`` of the garage and passes it on."""
    def park(garage: Net, **_given: Any) -> PassOn:
        NestedNets.put(garage, place, list(values))
        return PassOn(garage)
    return park


def fire(net: Net):
    """The outcome of the net's next firing, fired by name and waited for."""
    async def go():
        firing = await NetOperations.fire(net, "Park", wait=True)
        assert firing is not None and firing.outcome is not None
        return firing.outcome
    return asyncio.run(go())


def tokens(net: Net, place: Any) -> list:
    return list(net.place(place).tokens)


# --- A. what a reach declares -------------------------------------------------------------------------------


class TestWhatAReachDeclares:

    def test_an_entry_is_a_place_alone_or_with_an_output_arcs_numbers(self):
        entry = Arcs.reach("Bays", at_least=1, at_most=Arcs.as_many_as("buses"), passes_on="buses")
        assert isinstance(entry, Reach)
        assert (entry.place, entry.count, entry.at_least, entry.at_most, entry.passes_on) == (
            "Bays", None, 1, Arcs.as_many_as("buses"), "buses",
        )
        with pytest.raises(ValidationError):
            entry.place = "Log"  # type: ignore[misc]

    def test_names_and_entries_mixed_are_kept_as_a_tuple_of_entries_in_order(self):
        arc = Arcs.take("garage", "Garages", reaches=["Log", Arcs.reach("Bays", count=2)])
        assert arc.reaches == (Arcs.reach("Log"), Arcs.reach("Bays", count=2))
        assert all(isinstance(entry, Reach) for entry in arc.reaches)

    @pytest.mark.parametrize("entry, took, allows, words", [
        (Arcs.reach("Bays"), None, (0, None), "0..any"),
        (Arcs.reach("Bays", count=2), None, (2, 2), "2"),
        (Arcs.reach("Bays", at_least=1), None, (1, None), "1..any"),
        (Arcs.reach("Bays", at_most="any"), None, (0, None), "0..any"),
        (Arcs.reach("Bays", at_least=1, at_most=3), None, (1, 3), "1..3"),
        (Arcs.reach("Bays", passes_on="buses"), 3, (3, 3), "as many as buses"),
        (Arcs.reach("Bays", passes_on="buses", at_least=0), 3, (0, 3), "0..as many as buses"),
        (Arcs.reach("Bays", count=Arcs.as_many_as("buses")), 2, (2, 2), "as many as buses"),
        (Arcs.reach("Bays", at_most=Arcs.as_many_as("buses")), 2, (0, 2), "0..as many as buses"),
        (Arcs.reach("Bays", removes_at_most="any"), None, (0, 0), "0"),
    ], ids=["bare", "count", "least alone", "any", "range", "passes on", "passes on a least", "as many as",
            "most as many as", "puts none"])
    def test_an_entry_is_read_with_an_output_arcs_reader(self, entry, took, allows, words):
        """A bare name allows any number, none included; a least alone has any for
        its most; passing on alone puts exactly as many as that arc took."""
        assert Arcs.allows(entry, took) == allows
        assert Arcs.count_words(entry) == words
        assert entry.declares_a_most() == (allows[1] is not None)

    def test_a_number_that_follows_an_arc_needs_what_it_took(self):
        with pytest.raises(ValueError, match="the reach of 'Bays' carries as many tokens as input arc 'buses'"):
            Arcs.allows(Arcs.reach("Bays", passes_on="buses"))


# --- B. refused when the net is built -----------------------------------------------------------------------


class TestRefusedWhenTheNetIsBuilt:

    @pytest.mark.parametrize("make, words", [
        (lambda: Arcs.reach("Bays", count=0), "an exact count is 1 or more"),
        (lambda: Arcs.reach("Bays", at_most=-1), "has at_most=-1; a most is 1 or more"),
        (lambda: Arcs.reach("Bays", at_least=-1), "a least is a number of tokens, 0 or more"),
        (lambda: Arcs.reach("Bays", at_least=3, at_most=2), "at_least=3 above at_most=2"),
        (lambda: Arcs.reach("Bays", count=1, at_most=2), "both a count and a range"),
        (lambda: Arcs.reach(""), "named by the empty string"),
        (lambda: Arcs.reach("Bays", passes_on=""), "named by the empty string"),
        (lambda: Arcs.take("garage", "Garages", reaches=[""]), "named by the empty string"),
    ], ids=["count 0", "most below 0", "least below 0", "least above most", "count and range", "empty place",
            "empty arc", "empty name"])
    def test_what_an_output_arc_may_not_declare_an_entry_may_not(self, make, words):
        with pytest.raises(ValueError, match=words):
            make()

    def test_a_least_with_no_most_is_allowed_on_an_entry(self):
        """The one difference from an output arc: the most is then any."""
        assert Arcs.allows(Arcs.reach("Bays", at_least=2)) == (2, None)
        with pytest.raises(ValueError, match="no most"):
            NetOperations.build([Place("Out", int), Transition("Make", list, outputs=[Arcs.output("out", "Out", at_least=2)])])

    def test_a_most_of_0_is_refused_as_on_an_output_arc_and_an_entry_that_only_removes_puts_none(self):
        """A transition function that puts nothing there states what it removes and
        no put; a most of 0, the old way to say so, is refused with what to write
        instead, with a least, with passing on or alone, as an exact count of 0
        is."""
        assert Arcs.allows(Arcs.reach("Bays", removes=1)) == (0, 0)
        assert Arcs.reach("Bays", removes_at_most="any").declares_a_most()
        with pytest.raises(ValueError, match="has count 0; an exact count is 1 or more. For a transition function that "
                                             "puts nothing there, declare what it removes and no put, removes=n"):
            Arcs.reach("Bays", count=0)
        for declared in ({"at_most": 0}, {"at_least": 0, "at_most": 0}, {"at_least": 1, "at_most": 0},
                         {"at_most": 0, "passes_on": "bus"}):
            with pytest.raises(ValueError, match="has at_most=0; a most for what the transition function puts is 1 or more"):
                Arcs.reach("Bays", **declared)
        with pytest.raises(ValueError, match="output arc 'out' to 'Out' has at_most=0; a most is 1 or more"):
            NetOperations.build([Place("Out", int), Transition("Make", list, outputs=[Arcs.output("out", "Out", at_most=0)])])
        with pytest.raises(ValueError, match="an exact count is 1 or more"):
            Arcs.output("out", "Out", count=0)

    @pytest.mark.parametrize("entry, extra, words", [
        (Arcs.reach("Bays", passes_on="nobody"), None, "passes on the tokens of input arc 'nobody', which is not an "
                                                       "input arc of the transition"),
        (Arcs.reach("Bays", count=Arcs.as_many_as("spare")), Arcs.read("spare", "Buses"),
         "but read arc 'spare' does not take: a reach names only an input arc that takes"),
        (Arcs.reach("Bays", passes_on="bus", count=Arcs.as_many_as("garage")), Arcs.take("bus", "Buses"),
         "a passed-on entry's number can follow only the arc it passes on"),
        (Arcs.reach("Bays", passes_on="bus", count=2), Arcs.take("bus", "Buses"),
         "which takes 1, but declares count=2: it cannot pass on more than that arc took"),
        (Arcs.reach("Bays", passes_on="bus", at_least=2), Arcs.take("bus", "Buses"),
         "which takes 1, but declares at_least=2: it cannot pass on more than that arc took"),
        (Arcs.reach("Bays", passes_on="bus", at_least=2, at_most="any"), Arcs.take("bus", "Buses"),
         "which takes 1, but declares at_least=2: it cannot pass on more than that arc took"),
        (Arcs.reach("Bays", at_least=2, at_most=Arcs.as_many_as("bus")), Arcs.take("bus", "Buses"),
         "the reach of 'Bays' on input arc 'garage' of transition 'Park' declares 2..as many as bus, a least above its "
         "most: no firing can keep to it"),
    ], ids=[
        "no such arc", "a read arc", "another arc's number", "more than taken", "a least above what is taken",
        "a least above it with a most of any", "a least above the most",
    ])
    def test_what_an_entry_names_of_its_transition_is_checked_as_an_output_arcs_is(self, entry, extra, words):
        inputs = [Arcs.take("garage", "Garages", reaches=[entry])] + ([extra] if extra is not None else [])
        with pytest.raises(ValueError, match=words):
            Transition("Park", lambda **_: None, inputs=inputs)

    @pytest.mark.parametrize("count, takes", [(2, "2 tokens"), ("all", "every token its filter accepts")])
    @pytest.mark.parametrize("entry, declares", [
        (Arcs.reach("Bays", passes_on="bus"), "passes on bus"),
        (Arcs.reach("Bays", passes_on="bus", count=1), "passes on bus"),
        (Arcs.reach("Bays", passes_on="bus", at_least=0, at_most=1), "passes on bus"),
        (Arcs.reach("Bays", passes_on="bus", at_most="any"), "passes on bus"),
        (Arcs.reach("Bays", count=Arcs.as_many_as("bus")), "declares as many as bus"),
        (Arcs.reach("Bays", at_most=Arcs.as_many_as("bus")), "declares 0..as many as bus"),
    ], ids=["passes on", "passes on a count", "passes on a range", "passes on any", "as many as", "most as many as"])
    def test_an_entry_that_follows_an_arc_or_passes_on_stands_on_an_arc_that_takes_one_token(
        self, entry, declares, count, takes,
    ):
        """A number of its own changes nothing for an entry that passes on
        (``rules/nets-inside-nets.md`` 14)."""
        bus = Arcs.take("bus", "Buses")
        with pytest.raises(ValueError, match=re.escape(
            f"the reach of 'Bays' on input arc 'garages' of transition 'Park' {declares}: a reach's number follows an "
            f"input arc, or passes on, only where its own arc takes exactly one token, and 'garages' takes {takes}"
        )):
            Transition("Park", lambda **_: None, inputs=[
                Arcs.take("garages", "Garages", list_of=count, reaches=[entry]), bus,
            ])
        Transition("Park", lambda **_: None, inputs=[Arcs.take("garages", "Garages", reaches=[entry]), bus])
        Transition("Park", lambda **_: None, inputs=[
            Arcs.take("garages", "Garages", list_of=1, reaches=[entry]), bus,
        ]), "a list of one token is one token taken, whose net the entry follows"
        Transition("Park", lambda **_: None, inputs=[
            Arcs.take("garages", "Garages", list_of=count, reaches=[Arcs.reach("Bays", count=2)]), bus,
        ])

    @pytest.mark.parametrize("reaches", [("Bays", "Bays"), ("Bays", Arcs.reach("Bays", count=1))],
                             ids=["names", "a name and an entry"])
    def test_a_place_named_twice_is_refused(self, reaches):
        with pytest.raises(ValueError, match="reaches 'Bays' twice"):
            Arcs.take("garage", "Garages", reaches=reaches)


# --- C. a transition function's changes are checked ---------------------------------------------------------


def in_the_function(act: str):
    """A transition function that changes ``Log`` of the garage by ``act``, then passes it on."""
    def park(garage: Net) -> PassOn:
        if act == "put":
            NestedNets.put(garage, "Log", ["parked"])
        elif act == "take":
            NestedNets.take(garage, "Log")
        elif act == "remove":
            NestedNets.remove(garage, "Log", garage.place("Log").token_ids[0])
        else:
            ctx = RunContext(net=garage, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(Extend("Log", ["parked"]) if act == "Extend" else SetTokens("Log", []))
            Runner.drain_inbox(ctx)
        return PassOn(garage)
    return park


# What each change in ``in_the_function`` is called in a refusal.
CHANGES = {"put": "a put", "take": "a take", "remove": "a removal", "Extend": "an Extend", "SetTokens": "a SetTokens"}
# The entry a refusal of each change says to name: the place alone for a put, with a
# removal for a change that removes.
SUGGESTED = {
    "put": "'Log'", "Extend": "'Log'", "take": "Arcs.reach('Log', removes_at_most=\"any\")",
    "remove": "Arcs.reach('Log', removes_at_most=\"any\")",
    "SetTokens": "Arcs.reach('Log', at_most=\"any\", removes_at_most=\"any\")",
}
# An entry that lets the transition function put and remove any number.
EVERY_CHANGE = Arcs.reach("Log", at_most="any", removes_at_most="any")


class TestTheChangesATransitionFunctionMakes:

    @pytest.mark.parametrize("exposed", [True, False], ids=["exposed", "encapsulated"])
    @pytest.mark.parametrize("act", ["put", "take", "remove", "Extend", "SetTokens"])
    def test_a_change_at_a_place_the_reach_does_not_name_is_refused_and_fails_the_firing(self, act, exposed):
        """With an error of its own, exposed net or encapsulated, naming the
        transition, the arc, the net and the place, and saying what to name."""
        the_garage = garage(exposed=exposed)
        NestedNets.put(the_garage, "Log", ["opened"])
        outcome = fire(depot(in_the_function(act), ("Bays",), the_garage))
        refusal = outcome.error.__cause__
        assert not outcome.landed and outcome.kind == "transition_function"
        assert isinstance(refusal, UndeclaredReachError) and not isinstance(refusal, EncapsulatedNetError)
        assert (refusal.transition, refusal.arc, refusal.net, refusal.place, refusal.act) == (
            "Park", "garage", "Garage", "Log", CHANGES[act],
        )
        assert str(refusal) == (
            f"{CHANGES[act]} at place 'Log' of net 'Garage' is refused: input arc 'garage' of transition 'Park', which "
            "hands the transition function this net, does not name the place in its reaches, and a transition function "
            f"changes only the places its arc reaches. Name it in the arc's reaches, reaches=({SUGGESTED[act]},), "
            "beside any it names already."
        )
        assert tokens(the_garage, "Log") == ["opened"], "nothing lands"

    def test_the_failed_keeps_the_refusal_so_the_runner_names_the_net_its_own_way(self):
        """A twin made anew, as for the other refusals that name a net."""
        net = depot(putting("opened", place="Log"), ("Bays",), garage())
        told: list[Any] = []
        NetOperations.observe(net, lambda event, _path, _net: told.append(event), inside=False)
        assert not fire(net).landed
        [failed] = [event for event in told if isinstance(event, Failed)]
        kept = _Refusals.kept_on(failed)
        assert isinstance(kept, UndeclaredReachError) and kept.__traceback__ is None
        assert failed.error == f"UndeclaredReachError: {kept}"
        assert _Refusals.words(kept, lambda net, around: ("the garage", "it")) == (
            "a put at place 'Log' of the garage is refused: input arc 'garage' of transition 'Park', which hands the "
            "transition function this net, does not name the place in its reaches, and a transition function changes "
            "only the places its arc reaches. Name it in the arc's reaches, reaches=('Log',), beside any it names "
            "already."
        )

    @pytest.mark.parametrize("act, after", [("put", ["opened", "parked"]), ("take", []), ("remove", []),
                                            ("Extend", ["opened", "parked"]), ("SetTokens", [])])
    def test_a_change_at_a_place_the_reach_names_lands_exposed_net_or_encapsulated(self, act, after):
        for exposed in (True, False):
            the_garage = garage(exposed=exposed)
            NestedNets.put(the_garage, "Log", ["opened"])
            assert fire(depot(in_the_function(act), (EVERY_CHANGE,), the_garage)).landed
            assert tokens(the_garage, "Log") == after

    def test_a_place_of_an_exposed_net_that_is_no_port_is_reached_by_naming_it(self):
        the_garage = NetOperations.build([Place("Bays", int)], template="Shed", exposed=True)
        first = depot(putting(7), ("Log",), the_garage)
        refused = fire(first)
        assert isinstance(refused.error.__cause__, UndeclaredReachError) and tokens(the_garage, "Bays") == []
        assert NestedNets.take(first, "Garages") == [the_garage], "a token is in one place: out of the first depot"
        assert fire(depot(putting(7), ("Bays",), the_garage)).landed and tokens(the_garage, "Bays") == [7]

    def test_a_put_beyond_the_most_is_refused_as_it_is_made_counting_earlier_puts(self):
        caught: list[Exception] = []

        def park(garage: Net) -> PassOn:
            NestedNets.put(garage, "Bays", [1])
            try:
                NestedNets.put(garage, "Bays", [2])
            except ValueError as error:
                caught.append(error)
            return PassOn(garage)

        the_garage = garage()
        outcome = fire(depot(park, [Arcs.reach("Bays", count=1)], the_garage))
        assert str(caught[0]) == (
            "a put into place 'Bays' is refused: input arc 'garage' reaches place 'Bays' of net 'Garage' with 1, and "
            "the transition function would put 2 there. Put no more, or declare a higher most on the reach (Arcs.reach)"
        )
        assert outcome.error.__cause__ is caught[0], "caught by the transition function, it fails the firing"
        assert tokens(the_garage, "Bays") == []

    @pytest.mark.parametrize("entry, put, words", [
        (Arcs.reach("Bays", count=2), (1,), "with 2 for each net taken, and the transition function put 1 there: put "
                                            "exactly 2 there, or declare a range on the reach, at_least and at_most "
                                            "(Arcs.reach)"),
        (Arcs.reach("Bays", at_least=1, at_most=3), (), "with 1..3 for each net taken, and the transition function put "
                                                        "0 there: put at least 1 there, or declare a lower at_least on "
                                                        "the reach"),
        (Arcs.reach("Bays", at_least=2), (5,), "with 2..any for each net taken, and the transition function put 1 "
                                               "there: put at least 2 there"),
    ], ids=["exact", "range", "least alone"])
    def test_a_number_the_entry_does_not_allow_fails_the_firing_as_it_lands(self, entry, put, words):
        the_garage = garage(9)
        outcome = fire(depot(putting(*put), [entry], the_garage))
        assert not outcome.landed and outcome.kind == "result"
        assert f"transition 'Park': input arc 'garage' reaches place 'Bays' of net 'Garage' {words}" in str(
            outcome.error.__cause__
        )
        assert tokens(the_garage, "Bays") == [9] and len(tokens(the_garage, "Log")) == 0, "nothing written"

    def test_a_number_the_entry_allows_lands_and_none_is_allowed_by_a_bare_name(self):
        the_garage = garage(9)
        assert fire(depot(putting(1, 2), [Arcs.reach("Bays", at_least=1, at_most=3)], the_garage)).landed
        assert fire(depot(putting(), ["Bays"], the_garage)).landed
        assert tokens(the_garage, "Bays") == [9, 1, 2]

    def test_a_removal_counts_against_what_the_entry_removes_and_not_what_it_puts(self):
        """Before, the numbers said nothing of removals; now a removal is counted
        against the entry's removal, and the put against its put."""
        def park(garage: Net) -> PassOn:
            NestedNets.take(garage, "Bays", 2)
            NestedNets.put(garage, "Bays", [3])
            return PassOn(garage)

        the_garage = garage(1, 2)
        assert fire(depot(park, [Arcs.reach("Bays", count=1, removes=2)], the_garage)).landed
        assert tokens(the_garage, "Bays") == [3]
        refused = garage(1, 2)
        outcome = fire(depot(park, [Arcs.reach("Bays", count=1)], refused))
        assert not outcome.landed and "with no removal, so the transition function removes nothing there" in str(
            outcome.error.__cause__
        )
        assert tokens(refused, "Bays") == [1, 2]

    @pytest.mark.parametrize("put, landed, made", [((1, 2), True, True), ((1,), False, True), ((1, 2, 3), False, False)])
    def test_as_many_as_an_arc_took_is_read_with_what_it_took(self, put, landed, made):
        def park(garage: Net, bus: list[int]) -> PassOn:
            return putting(*put)(garage)

        the_garage = garage()
        outcome = fire(depot(
            park, [Arcs.reach("Bays", count=Arcs.as_many_as("bus"))], the_garage, buses=(7, 8),
            bus=Arcs.take("bus", "Buses", list_of=2),
        ))
        assert outcome.landed == landed
        if not landed:
            assert outcome.kind == ("result" if made else "transition_function")
            assert "with as many as bus, 2 here" in str(outcome.error.__cause__)

    def test_an_entry_holds_for_each_net_the_token_carries_that_has_the_place(self):
        class Pair(BaseModel):
            north: Net
            south: Net
            east: Net

            def __petritype_nets__(self) -> dict[str, Net]:
                return {"north": self.north, "south": self.south, "east": self.east}

        def into(*names: str):
            def park(pair: Pair) -> PassOn:
                for name in names:
                    NestedNets.put(getattr(pair, name), "Bays", [1])
                return PassOn(pair)
            return park

        def a_pair_net(function) -> tuple[Net, Pair]:
            pair = Pair(north=garage(template="North"), south=garage(template="South"),
                        east=NetOperations.build([Place("Log", str, port=True)], template="East"))
            net = NetOperations.build([
                Place("Pairs", Pair, [pair], nested=True, stepping="passive"),
                Transition("Park", function, inline=True,
                           inputs=[Arcs.take("pair", "Pairs", reaches=[Arcs.reach("Bays", count=1)])],
                           outputs=[Arcs.output("pair", "Pairs", passes_on="pair")]),
            ])
            return net, pair

        net, pair = a_pair_net(into("north"))
        outcome = fire(net)
        assert outcome.kind == "result" and "of net 'South' with 1 for each net taken, and the transition function put 0" in str(
            outcome.error.__cause__
        )
        net, pair = a_pair_net(into("north", "south"))
        assert fire(net).landed, "the net without the place asks nothing"
        assert tokens(pair.north, "Bays") == [1] and tokens(pair.south, "Bays") == [1]


class TestPassingOnIntoACarriedNet:

    def net(self, entry: Any, function) -> tuple[Net, Net]:
        the_garage = garage()
        return depot(function, [entry], the_garage, buses=(7, 8), bus=Arcs.take("bus", "Buses")), the_garage

    def test_a_taken_token_moved_in_where_the_entry_passes_on_its_arc_lands(self):
        def park(garage: Net, bus: int) -> PassOn:
            NestedNets.put(garage, "Bays", [PassOn(bus)])
            return PassOn(garage)

        net, the_garage = self.net(Arcs.reach("Bays", passes_on="bus"), park)
        assert fire(net).landed and tokens(the_garage, "Bays") == [7] and tokens(net, "Buses") == [8]

    @pytest.mark.parametrize("entry, passed, words", [
        (Arcs.reach("Bays", passes_on="bus"), False, "passing on the tokens of input arc 'bus', but the transition "
                                                     "function put a new token there"),
        (Arcs.reach("Bays", count=1), True, "without passing on, but the transition function passed on there a token "
                                            "input arc 'bus' took"),
    ], ids=["a new token where it passes on", "a passed-on token where it does not"])
    def test_a_token_not_as_the_entry_declares_fails_the_firing_as_it_lands(self, entry, passed, words):
        def park(garage: Net, bus: int) -> PassOn:
            NestedNets.put(garage, "Bays", [PassOn(bus) if passed else bus])
            return PassOn(garage)

        net, the_garage = self.net(entry, park)
        outcome = fire(net)
        assert not outcome.landed and outcome.kind == "result" and words in str(outcome.error.__cause__)
        assert tokens(the_garage, "Bays") == [] and tokens(net, "Buses") == [7, 8]

    def test_a_token_of_another_arc_than_the_one_the_entry_passes_on_fails(self):
        def park(garage: Net, bus: int, car: int) -> PassOn:
            NestedNets.put(garage, "Bays", [PassOn(bus)])
            return PassOn(garage)

        the_garage = garage()
        net = NetOperations.build([
            Place("Garages", Net, [the_garage], nested=True, stepping="passive"),
            Place("Buses", int, [7]), Place("Cars", int, [8]),
            Transition("Park", park, inline=True, inputs=[
                Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bays", passes_on="car", at_least=0)]),
                Arcs.take("bus", "Buses"), Arcs.take("car", "Cars"),
            ], outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
        ])
        outcome = fire(net)
        assert "passing on the tokens of input arc 'car', but the transition function passed on there a token input arc 'bus' took" in (
            str(outcome.error.__cause__)
        )


# --- D. room in a carried net -------------------------------------------------------------------------------


def park_buses(garage: Net, buses: list[int]) -> PassOn:
    """A transition function that puts the buses its firing took into the garage's ``Bays``."""
    return putting(*buses)(garage)


class TestRoomInACarriedNet:

    def test_a_firing_holds_room_for_the_entrys_most_until_it_lands_the_unused_part_given_back(self):
        the_garage = garage(1, capacity=4)
        net = depot(putting(5), [Arcs.reach("Bays", at_most=2)], the_garage, waits=True)
        [garage_id] = net.place("Garages").token_ids

        async def go() -> None:
            reservation = await NetOperations.fire(net, "Park")
            assert reservation is not None and reservation.reserved
            assert PlaceLimits.holding(the_garage, "Bays").model_dump() == {
                "present": 1, "out": 0, "coming": 2, "held": 3, "room": 1,
            }
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.room_reserved == ((CarriedPlace((PathStep("Garages", garage_id, ""),), "Bays"), 2),)
            await NetOperations.launch(net, firing=reservation.id, wait=True)

        asyncio.run(go())
        assert tokens(the_garage, "Bays") == [1, 5]
        assert PlaceLimits.holding(the_garage, "Bays").coming == 0, "the unused part is free again"

    def test_a_cancelled_firing_gives_its_room_back(self):
        the_garage = garage(capacity=1)
        net = depot(putting(5), [Arcs.reach("Bays", count=1)], the_garage, waits=True)

        async def go() -> None:
            await NetOperations.fire(net, "Park")
            assert PlaceLimits.holding(the_garage, "Bays").room == 0
            await NetOperations.cancel_in_flight(net)
            assert PlaceLimits.holding(the_garage, "Bays").coming == 0

        asyncio.run(go())
        assert tokens(the_garage, "Bays") == []

    def test_a_token_whose_net_has_no_room_is_passed_over_and_the_next_oldest_taken(self):
        full, roomy = garage(1, 2, capacity=2, template="Full"), garage(1, capacity=2, template="Roomy")
        net = depot(putting(5), [Arcs.reach("Bays", count=1)], full, roomy)
        assert fire(net).landed
        assert tokens(full, "Bays") == [1, 2] and tokens(roomy, "Bays") == [1, 5]

    def test_where_no_token_fits_the_transition_is_not_enabled_and_is_told_why(self):
        full, also_full = garage(1, capacity=1, template="Full"), garage(1, 2, capacity=3, template="Nearly")
        net = depot(putting(5, 6), [Arcs.reach("Bays", count=2)], full, also_full)
        assert not TransitionStatuses.of(net, "Park").enabling.enabled
        with pytest.raises(NotEnabledError) as refused:
            fire(net)
        assert refused.value.why == (
            "no room in place 'Bays' of net 'Full', which token 1 of place 'Garages' carries: it has room for 0 and "
            "the firing needs 2"
        )

    def test_a_place_with_no_capacity_and_a_net_without_the_place_ask_nothing(self):
        net = depot(putting(5), [Arcs.reach("Bays", count=1)], garage())
        assert fire(net).landed

    def test_an_arc_that_takes_all_takes_no_more_than_the_room_in_the_taken_tokens_net(self):
        the_garage = garage(1, capacity=3)
        net = depot(
            park_buses, [Arcs.reach("Bays", count=Arcs.as_many_as("buses"))],
            the_garage, buses=(7, 8, 9, 10), bus=Arcs.take("buses", "Buses", list_of="all"), waits=True,
        )
        [garage_id] = net.place("Garages").token_ids
        bays = CarriedPlace((PathStep("Garages", garage_id, ""),), "Bays")

        async def go() -> None:
            reservation = await NetOperations.fire(net, "Park")
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.left_behind == (LeftBehind("buses", 2, bays, "room"),)
            assert reserved.room_reserved == ((bays, 2),)
            await NetOperations.launch(net, firing=reservation.id, wait=True)

        asyncio.run(go())
        assert tokens(the_garage, "Bays") == [1, 7, 8] and tokens(net, "Buses") == [9, 10]

    @pytest.mark.parametrize("capacity", [None, 5], ids=["no capacity", "a capacity"])
    def test_an_arc_that_takes_all_that_an_entry_follows_waits_while_a_token_it_would_take_is_read(self, capacity):
        """A reserved firing of ``Hold`` reads bus 2. ``Park``'s arc that takes all the
        buses, which the entry's most follows, waits for it, whether ``Bays`` has a
        capacity, which bounds the arc, or none, and takes every bus once the reader is
        cancelled."""
        def look(bus: int) -> None:
            return None

        the_garage = garage(capacity=capacity)
        net = NetOperations.build([
            Place("Garages", Net, [the_garage], nested=True, stepping="passive"),
            Place("Buses", int, [1, 2, 3]),
            Transition("Hold", look, waits_for_launch=True,
                       inputs=[Arcs.read("bus", "Buses", filter=Filters.function(lambda n: n == 2, name="two"))]),
            Transition("Park", park_buses, inline=True, inputs=[
                Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bays", at_most=Arcs.as_many_as("buses"))]),
                Arcs.take("buses", "Buses", list_of="all"),
            ], outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
        ], exposed=True)
        held = asyncio.run(NetOperations.fire(net, "Hold"))
        assert held is not None and held.reserved
        found = TransitionStatuses.of(net, "Park").enabling
        assert found.enabled and found.waiting_for_free_token and found.enabling_degree == 0
        with pytest.raises(TokensBeingReadError, match="firing 1 of transition 'Hold' reads a token it would take"):
            fire(net)
        assert tokens(net, "Buses") == [1, 2, 3]
        asyncio.run(NetOperations.cancel(net, "Hold"))
        assert fire(net).landed
        assert tokens(the_garage, "Bays") == [1, 2, 3] and tokens(net, "Buses") == []

    def test_the_reaching_arc_takes_the_oldest_token_whose_net_has_room_for_the_least(self):
        full, roomy = garage(1, capacity=1, template="Full"), garage(capacity=2, template="Roomy")
        net = depot(
            park_buses, [Arcs.reach("Bays", count=Arcs.as_many_as("buses"))],
            full, roomy, buses=(7, 8, 9), bus=Arcs.take("buses", "Buses", list_of="all", at_least=1),
        )
        assert fire(net).landed
        assert tokens(full, "Bays") == [1] and tokens(roomy, "Bays") == [7, 8] and tokens(net, "Buses") == [9]

    def test_with_no_least_the_oldest_token_is_taken_and_the_arc_that_takes_all_takes_none(self):
        full, roomy = garage(1, capacity=1, template="Full"), garage(capacity=2, template="Roomy")
        net = depot(
            park_buses, [Arcs.reach("Bays", count=Arcs.as_many_as("buses"))],
            full, roomy, buses=(7, 8, 9), bus=Arcs.take("buses", "Buses", list_of="all"),
        )
        assert fire(net).landed
        assert tokens(full, "Bays") == [1] and tokens(roomy, "Bays") == [] and tokens(net, "Buses") == [7, 8, 9]

    def test_the_room_is_listed_by_arc_then_token_oldest_first_then_entry_then_net(self):
        """After the net's own places, the room in carried nets goes by the input arcs
        as declared, each arc's tokens oldest first, each token's reach entries as
        declared, and each entry's nets in their order in the token (PROTOCOL.md
        §5.2), in the firing's listing and in its ``Reserved``."""
        class Pair(BaseModel):
            front: Net
            back: Net

            def __petritype_nets__(self) -> dict[str, Net]:
                return {"front": self.front, "back": self.back}

        def a_pair() -> Pair:
            def side(template: str, seats: int) -> Net:
                return NetOperations.build([
                    Place("Seats", str, port=True, capacity=seats), Place("Notes", str, port=True, capacity=3),
                ], template=template, exposed=True)
            return Pair(front=side("Front", 4), back=side("Back", 5))

        def visit(pairs: list[Pair], spare: Pair) -> Results:
            return Results(log=None, pairs=[PassOn(pair) for pair in pairs], spare=PassOn(spare))

        reach = [Arcs.reach("Seats", at_most=1), Arcs.reach("Notes", at_most=2)]
        net = NetOperations.build([
            Place("Pairs", Pair, [a_pair(), a_pair()], nested=True, stepping="passive"),
            Place("Spares", Pair, [a_pair()], nested=True, stepping="passive"),
            Place("Log", int, capacity=1),
            Transition(
                "Visit", visit, inline=True, waits_for_launch=True,
                inputs=[Arcs.take("pairs", "Pairs", list_of=2, reaches=reach), Arcs.take("spare", "Spares", reaches=reach)],
                outputs=[
                    Arcs.output("log", "Log", at_least=0, at_most=1),
                    Arcs.output("pairs", "Pairs", passes_on="pairs"),
                    Arcs.output("spare", "Spares", passes_on="spare"),
                ],
            ),
        ], exposed=True, record_events=True)
        older, newer = net.place("Pairs").token_ids
        [spare] = net.place("Spares").token_ids

        def room(place: str, token: int, entry: str, side: str, amount: int) -> tuple[CarriedPlace, int]:
            return CarriedPlace((PathStep(place, token, side),), entry), amount

        expected = (
            ("Log", 1),
            *(
                room(place, token, entry, side, amount)
                for place, token in (("Pairs", older), ("Pairs", newer), ("Spares", spare))
                for entry, amount in (("Seats", 1), ("Notes", 2))
                for side in ("front", "back")
            ),
        )

        async def go() -> None:
            reservation = await NetOperations.fire(net, "Visit")
            assert reservation is not None and reservation.reserved
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.room_reserved == expected
            [told] = [event for event in net.drain_events() if isinstance(event, Reserved)]
            assert told.room_reserved == expected
            await NetOperations.launch(net, firing=reservation.id, wait=True)

        asyncio.run(go())
        assert len(tokens(net, "Pairs")) == 2 and len(tokens(net, "Spares")) == 1


def take_a_bay(garage: Net, **_given: Any) -> PassOn:
    """A transition function that takes the oldest token from the garage's ``Bays`` and passes it on."""
    NestedNets.take(garage, "Bays")
    return PassOn(garage)


PUTS_NONE = [Arcs.reach("Bays", removes_at_most="any")]
PUTS_NONE_WORDS = (
    "is refused: input arc 'garage' reaches place 'Bays' of net 'Garage' with what the transition function removes and "
    "no put, so the function puts nothing there. Put nothing there, or declare what it puts on the reach as well, "
    "Arcs.reach('Bays', count=n, ...)"
)


class TestAnEntryThatPutsNone:
    """A reach entry that states what the transition function removes and no
    put: the transition function only removes from the place. A put there is
    refused as it is made, no room is reserved, so a full place holds nothing
    back, and it is a most for a net arriving."""

    def test_the_transition_function_removes_from_a_full_place_no_room_reserved_and_the_oldest_token_taken(self):
        full, roomy = garage(1, 2, capacity=2, template="Full"), garage(capacity=2, template="Roomy")
        net = depot(take_a_bay, PUTS_NONE, full, roomy, waits=True)
        assert TransitionStatuses.of(net, "Park").enabling.enabled, "a full place does not hold the transition back"
        full_id = net.place("Garages").token_ids[0]

        async def go() -> None:
            reservation = await NetOperations.fire(net, "Park")
            assert reservation is not None and reservation.reserved
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.tokens[0].id == full_id, "the oldest garage, full as it is, is taken"
            assert reserved.room_reserved == () and reserved.left_behind == ()
            assert PlaceLimits.holding(full, "Bays").model_dump() == {
                "present": 2, "out": 0, "coming": 0, "held": 2, "room": 0,
            }
            await NetOperations.launch(net, firing=reservation.id, wait=True)

        asyncio.run(go())
        assert tokens(full, "Bays") == [2] and tokens(roomy, "Bays") == []

    def test_a_set_tokens_that_only_empties_the_place_lands(self):
        def park(garage: Net) -> PassOn:
            ctx = RunContext(net=garage, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(SetTokens("Bays", []))
            Runner.drain_inbox(ctx)
            return PassOn(garage)

        the_garage = garage(1, 2, capacity=2)
        assert fire(depot(park, PUTS_NONE, the_garage)).landed and tokens(the_garage, "Bays") == []

    @pytest.mark.parametrize("act, said", [
        ("put", "a put into place 'Bays'"), ("pass on", "a put into place 'Bays'"),
        ("Extend", "an Extend at place 'Bays'"), ("SetTokens", "a SetTokens at place 'Bays'"),
    ])
    def test_a_put_there_is_refused_as_it_is_made_and_fails_the_firing(self, act, said):
        caught: list[Exception] = []

        def park(garage: Net, bus: int) -> PassOn:
            try:
                if act == "put":
                    NestedNets.put(garage, "Bays", [5])
                elif act == "pass on":
                    NestedNets.put(garage, "Bays", [PassOn(bus)])
                else:
                    ctx = RunContext(net=garage, inbox=asyncio.Queue(), strict=True)
                    ctx.inbox.put_nowait(Extend("Bays", [5]) if act == "Extend" else SetTokens("Bays", [5]))
                    Runner.drain_inbox(ctx)
            except ValueError as error:
                caught.append(error)
            return PassOn(garage)

        the_garage = garage(1, capacity=2)
        net = depot(park, PUTS_NONE, the_garage, buses=(7,), bus=Arcs.take("bus", "Buses"))
        outcome = fire(net)
        assert str(caught[0]) == f"{said} {PUTS_NONE_WORDS}"
        assert not outcome.landed and outcome.kind == "transition_function" and outcome.error.__cause__ is caught[0]
        assert tokens(the_garage, "Bays") == [1] and tokens(net, "Buses") == [7], "nothing lands"

    def test_a_most_of_a_number_above_0_still_reserves_its_room(self):
        """The control: the same full garage with a most of 1 holds the transition back."""
        net = depot(take_a_bay, [Arcs.reach("Bays", at_most=1)], garage(1, 2, capacity=2, template="Full"))
        assert not TransitionStatuses.of(net, "Park").enabling.enabled


ARRIVAL_WORDS = (
    "a token that carries net 'Garage' arriving in place 'Garages' is refused: input arc 'garage' of transition "
    "'Park' takes from there and reaches place 'Bays' of that net, which has a capacity of 2, and declares no most "
    "for it, so a firing could reserve no room there as it takes the token. Declare a most on the reach, "
    "Arcs.reach('Bays', at_most=n)"
)


# Why a write that brings such a net in is refused.
ENTERS = "is refused: a token given carries net 'Garage', and input arc 'garage' of transition 'Park' takes from place 'Garages'"


class TestANetArriving:
    """A net arriving where an arc that takes reaches one of its places with a
    capacity and declares no most is refused, by every path, naming the arc and
    the place."""

    def test_in_the_initial_marking_the_net_is_refused_as_it_is_built(self):
        with pytest.raises(ValueError, match=ARRIVAL_WORDS.replace("(", r"\(").replace(")", r"\)")):
            depot(putting(), ["Bays"], garage(capacity=2))
        with pytest.raises(ValueError, match="declares no most"):
            depot(putting(), [Arcs.reach("Bays", at_least=1)], garage(capacity=2))
        with pytest.raises(ValueError, match="declares no most"):
            depot(putting(), [Arcs.reach("Bays", at_most="any")], garage(capacity=2))

    @pytest.mark.parametrize("reaches", [
        [Arcs.reach("Bays", at_most=2)], [Arcs.reach("Bays", passes_on="bus")], PUTS_NONE, ["Log"], ["Bays", "Log"],
    ], ids=["a most", "passing on", "puts none", "another place", "no capacity"])
    def test_a_numeric_most_a_place_no_reach_names_and_a_place_with_no_capacity_ask_nothing(self, reaches):
        capacity = None if reaches == ["Bays", "Log"] else 2
        net = depot(putting(), reaches, garage(capacity=capacity), bus=Arcs.take("bus", "Buses"))
        NestedNets.put(net, "Garages", [garage(capacity=capacity)])

    def bare(self) -> Net:
        return depot(putting(), ["Bays"], garage())

    def test_a_put_by_the_program_and_a_replacement_are_refused(self):
        net = self.bare()
        with pytest.raises(ValueError, match=ENTERS):
            NestedNets.put(net, "Garages", [garage(capacity=2)])
        [garage_id] = net.place("Garages").token_ids
        with pytest.raises(ValueError, match=ENTERS):
            NestedNets.replace(net, "Garages", garage_id, garage(capacity=2))
        assert len(tokens(net, "Garages")) == 1 and tokens(net, "Garages")[0].place("Bays").capacity is None

    @pytest.mark.parametrize("command", [
        lambda: Extend("Garages", [garage(capacity=2)]), lambda: SetTokens("Garages", [garage(capacity=2)]),
    ], ids=["Extend", "SetTokens"])
    def test_a_command_is_refused(self, command, caplog):
        net = self.bare()
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(command())
        with pytest.raises(ValueError, match=ENTERS):
            Runner.drain_inbox(ctx)
        loose = RunContext(net=net, inbox=asyncio.Queue())
        loose.inbox.put_nowait(command())
        Runner.drain_inbox(loose)
        assert ENTERS in caplog.text
        assert len(tokens(net, "Garages")) == 1 and tokens(net, "Garages")[0].place("Bays").capacity is None

    def test_an_output_arc_fails_its_firing_as_it_lands(self):
        def build_one() -> Net:
            return garage(capacity=2)

        net = NetOperations.build([
            Place("Garages", Net, [], nested=True, stepping="passive"),
            Place("Plans", int, [1]),
            Transition("Build", lambda plan: build_one(), inline=True, inputs=[Arcs.take("plan", "Plans")],
                       outputs=[Arcs.output("built", "Garages")]),
            Transition("Park", putting(), inputs=[Arcs.take("garage", "Garages", reaches=["Bays"])],
                       outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
        ])

        async def go():
            return await NetOperations.fire(net, "Build", wait=True)

        outcome = asyncio.run(go()).outcome
        assert not outcome.landed and outcome.kind == "result"
        assert "arriving in place 'Garages' is refused: input arc 'garage' of transition 'Park'" in str(
            outcome.error.__cause__
        )
        assert tokens(net, "Garages") == [] and tokens(net, "Plans") == [1]

    def test_a_load_is_refused_whole(self):
        Templates.register("Reach Garage", lambda: garage(capacity=2, template="Reach Garage"))
        try:
            def build(reach: Any) -> Net:
                return depot(putting(), [reach], garage(capacity=2, template="Reach Garage"))

            marking = NetJson.export_marking(build(Arcs.reach("Bays", at_most=1)))
            net = depot(putting(), ["Bays"], garage(template="Reach Garage"))
            with pytest.raises(ValueError, match="a load is refused: a token given carries net 'Reach Garage', and "):
                NetJson.import_marking(net, marking)
            assert tokens(net, "Garages")[0].place("Bays").capacity is None, "nothing changed"
        finally:
            Templates.forget("Reach Garage")

    def test_a_port_of_a_subnet_is_judged_by_the_arcs_of_the_net_around_too(self):
        def yard() -> Net:
            return NetOperations.build([Place("Lot", Net, [], nested=True, port=True, stepping="passive")],
                                       template="Yard", exposed=True)

        def world(reaches: Any, *, with_one: bool = False) -> Net:
            the_yard = yard()
            if with_one:
                NestedNets.put(the_yard, "Lot", [garage(capacity=2)])
            return NetOperations.build([
                SubnetPlace("Yard", the_yard),
                Transition("Park", putting(), inputs=[Arcs.take("garage", Port("Yard", "Lot"), reaches=reaches)],
                           outputs=[Arcs.output("garage", Port("Yard", "Lot"), passes_on="garage")]),
            ], exposed=True)

        with pytest.raises(ValueError, match="arriving in place 'Lot' is refused: input arc 'garage' of transition "
                                             "'Park'"):
            world(["Bays"], with_one=True)
        net = world(["Bays"])
        with pytest.raises(ValueError, match=ENTERS.replace("place 'Garages'", "port 'Lot' of subnet place 'Yard'")):
            NestedNets.put(net, Port("Yard", "Lot"), [garage(capacity=2)])
        with NestedNets.subnet_scope(net, "Yard") as the_yard:
            with pytest.raises(ValueError, match=ENTERS.replace("Garages", "Lot")):
                NestedNets.put(the_yard, "Lot", [garage(capacity=2)])
        NestedNets.put(world([Arcs.reach("Bays", count=1)]), Port("Yard", "Lot"), [garage(capacity=2)])


# --- E. the drawing and the wire ----------------------------------------------------------------------------


class TestTheDrawingAndTheWire:

    def test_each_entry_draws_its_arrows_in_the_order_declared(self):
        """An arrow into the entry's cell for what the transition function puts,
        its number as an output arc writes it, and one out of it for what it
        removes; the arc itself writes nothing of its reach."""
        from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxReachArcData

        entries = [
            "Orders In", Arcs.reach("Seats", at_least=0, at_most=4), Arcs.reach("Bays", passes_on="bus"),
            Arcs.reach("Hall", passes_on="bus", at_least=0, at_most=1), Arcs.reach("Log", at_least=1, removes=2),
            Arcs.reach("Pit", removes_at_most="any"),
        ]
        net = depot(putting(), entries, bus=Arcs.take("bus", "Buses"))
        drawn = [
            (data.entry.place, "put" if data.puts else "remove", ArcMarks.of_edge(data))
            for _source, _target, data in RustworkxGraph.from_net(net).weighted_edge_list()
            if isinstance(data, RustworkxReachArcData)
        ]
        assert [(place, kind, marks.get("headlabel", marks.get("taillabel"))) for place, kind, marks in drawn] == [
            ("Orders In", "put", '"0..any"'), ("Seats", "put", '"0..4"'), ("Bays", "put", '"passes on bus"'),
            ("Hall", "put", '"passes on bus\\n0..1"'), ("Log", "put", '"1..any"'), ("Log", "remove", '"2"'),
            ("Pit", "remove", '"0..any"'),
        ]
        [arc] = [arc for arc in net.transitions[0].inputs if arc.name == "garage"]
        assert "label" not in ArcMarks.of(arc) and "tooltip" not in ArcMarks.of(arc)

    @pytest.mark.parametrize("bus, declared, words", [
        (Arcs.take("bus", "Buses"), {}, "passes on bus"),
        (Arcs.take("bus", "Buses"), {"count": 1}, "passes on bus"),
        (Arcs.take("bus", "Buses"), {"count": Arcs.as_many_as("bus")}, "passes on bus"),
        (Arcs.take("bus", "Buses", list_of=2), {"count": Arcs.as_many_as("bus")}, "passes on bus"),
        (Arcs.take("bus", "Buses", list_of=2), {"count": 1}, "passes on bus\n1"),
        (Arcs.take("bus", "Buses", list_of=2), {"count": 2}, "passes on bus\n2"),
        (Arcs.take("bus", "Buses", list_of="all"), {"at_least": 1}, "passes on bus\n1..as many as bus"),
        (Arcs.take("bus", "Buses"), {"at_least": 0, "at_most": 1}, "passes on bus\n0..1"),
    ])
    def test_a_count_that_is_the_default_is_left_out(self, bus, declared, words):
        """As many as the arc it passes on took, or 1 where that arc takes a fixed
        1, as an output arc that passes on leaves it out, on the arrow into the cell."""
        from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxReachArcData

        def park(garage: Net, bus: list[int]) -> PassOn:
            return PassOn(garage)

        function = putting() if bus.list_of is None else park
        net = depot(function, [Arcs.reach("Bays", passes_on="bus", **declared)], bus=bus)
        [edge] = [
            data for _source, _target, data in RustworkxGraph.from_net(net).weighted_edge_list()
            if isinstance(data, RustworkxReachArcData)
        ]
        assert edge.passes_on_arc == bus and edge.puts
        assert ArcMarks.of_edge(edge)["headlabel"] == '"' + words.replace("\n", "\\n") + '"'

    def test_a_count_of_1_that_passes_on_is_drawn_knowing_the_arc_it_passes_on(self):
        entry = Arcs.reach("Bays", passes_on="bus", count=1)
        with pytest.raises(ValueError, match="the reach of 'Bays' passes on the tokens of input arc 'bus' with a count "
                                             "of 1, which is drawn only where that arc does not take a fixed 1: give "
                                             "passes_on_arc"):
            ArcMarks.output_label(entry)
        with pytest.raises(ValueError, match="passes on the tokens of input arc 'bus', not of 'car': give that arc"):
            ArcMarks.output_label(entry, Arcs.take("car", "Cars"))
        assert ArcMarks.output_label(entry, Arcs.take("bus", "Buses", list_of=2)) == "passes on bus\n1"

    def test_the_topology_tells_each_entry_with_what_it_declares(self):
        net = depot(putting(), [Arcs.reach("Bays", at_most=2), "Log", Arcs.reach("Pit", removes=1)], garage(capacity=2))
        [arc] = [arc for arc in Topologies.of(net).arcs if arc.direction == "in"]
        assert arc.wire()["reaches"] == [
            {"place": "Bays", "at_least": 0, "at_most": 2}, {"place": "Log"}, {"place": "Pit", "removes": 1},
        ]


class TestAReachWithNoMostPaysNothing:

    @pytest.mark.parametrize("reaches, function, after", [
        (["Bays", "Log"], putting(5), [1, 5]), ([*PUTS_NONE, "Log"], take_a_bay, []),
    ], ids=["no most", "a removal alone"])
    def test_a_reach_that_declares_no_most_never_asks_the_room_of_a_carried_net(self, monkeypatch, reaches, function, after):
        """Its transition has no plan of limits: the search, the launch and the
        landing look at no carried net's room. Nor does an entry that removes no
        least and puts none, which needs no room and no tokens there."""
        def asked(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("a reach with no most asked the limits")

        for name in ("_short", "_carried_holds", "_follow_bounds", "_bounds", "_held_back", "_reserve", "_room"):
            monkeypatch.setattr(PlaceLimits, name, staticmethod(asked))
        the_garage = garage(1)
        net = depot(function, reaches, the_garage)
        assert fire(net).landed and tokens(the_garage, "Bays") == after
