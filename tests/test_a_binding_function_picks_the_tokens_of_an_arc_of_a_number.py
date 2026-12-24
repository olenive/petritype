"""A binding function may pick the tokens of an arc that takes a number: asked for
as ``Candidates``, it is handed every free token the arc's filter accepts that no arc
the engine picks chose, oldest first, and answers exactly the arc's number of them
(``binding_function_rules`` 6, 8, 9, 16). With fewer candidates than the number it
is not asked and there is no binding, whether or not tokens in use would make up the
number: unlike an arc of a number the engine picks, it waits for none.

Worked example 2 of the rules is here: ``Load`` takes the two heaviest parcels of
``Shelf``, which its binding function picks, and a pallet, which the engine picks,
while its guard ``fits`` asks that the parcels are within the pallet's limit."""

from typing import Any, Optional

import pytest
from pydantic import BaseModel, ConfigDict

from firing_helpers import landed
from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, Level, NestedNets, Net, NetOperations, Place, Priorities,
    Transition, TransitionStatuses,
)
from petritype.core.net_components import KeptAnswers
from tests.protocol_nets import depot as depot_net
from tests.protocol_nets.depot import Pallet as DepotPallet, Parcel as DepotParcel

pytestmark = pytest.mark.asyncio


class Parcel(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    weight: int


class Pallet(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    limit: int


WEIGHTS = (3, 9, 4, 9, 1, 7, 2, 8, 5, 6)


def shelf(count: int = 10) -> list[Parcel]:
    return [Parcel(name=f"p{number}", weight=weight) for number, weight in enumerate(WEIGHTS[:count], 1)]


def names(tokens: Any) -> list[str]:
    return [token.name for token in tokens]


def fits(parcels: list[Parcel], pallet: Pallet) -> bool:
    return sum(parcel.weight for parcel in parcels) <= pallet.limit


def fourth(parcel: Parcel) -> bool:
    return parcel.name == "p4"


def second(parcel: Parcel) -> bool:
    return parcel.name == "p2"


def weigh(parcel: Parcel) -> str:
    return parcel.name


def loading(
    binding: Any, parcels: Optional[list[Parcel]] = None, loaded: Optional[list[tuple[list[str], str]]] = None,
    reader: Optional[Any] = None,
) -> Net:
    """``Shelf`` holds ``parcels`` (p1 to p10 unless given); ``Pallets`` holds
    ``small`` (up to 15 kg), then ``large`` (up to 20); ``Load`` takes two parcels
    and a pallet, its guard ``fits``, its binding function ``binding``; ``Weigh``,
    reserved and not launched, reads the parcel its filter ``reader`` accepts."""

    def load(parcels: list[Parcel], pallet: Pallet) -> str:
        if loaded is not None:
            loaded.append((names(parcels), pallet.name))
        return pallet.name

    return NetOperations.build([
        Place("Shelf", Parcel, shelf() if parcels is None else parcels),
        Place("Pallets", Pallet, [Pallet(name="small", limit=15), Pallet(name="large", limit=20)]),
        Place("Vans", str), Place("Weighed", str),
        Transition(
            "Load", load, inline=True, guard=Guards.function(fits),
            binding_function=None if binding is None else BindingFunctions.function(binding, name="heaviest_two"),
            inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("pallet", "Pallets")],
            outputs=[Arcs.output("van", "Vans")],
        ),
        Transition(
            "Weigh", weigh, inline=True, waits_for_launch=True,
            inputs=[Arcs.read("parcel", "Shelf", filter=Filters.function(reader or fourth))],
            outputs=[Arcs.output("weighed", "Weighed")],
        ),
    ], exposed=True)


def heaviest(asked: Optional[list[list[str]]] = None) -> Any:
    def heaviest_two(parcels: Candidates[Parcel]) -> Optional[dict[str, list[Parcel]]]:
        if asked is not None:
            asked.append(names(parcels))
        return {"parcels": sorted(parcels, key=lambda parcel: -parcel.weight)[:2]}  # stable: the older first
    return heaviest_two


def status(net: Net, name: str = "Load"):
    return TransitionStatuses.of_net(net)[name]


class TestLoad:
    @pytest.mark.counts_calls
    async def test_the_guard_sends_the_search_back_to_large_and_the_kept_answer_serves(self):
        asked: list[list[str]] = []
        loaded: list[tuple[list[str], str]] = []
        net = loading(heaviest(asked), loaded=loaded)
        await NetOperations.fire(net, "Load")
        assert asked == [names(shelf())], "asked once: the engine's next choice hands it the same"
        assert loaded == [(["p2", "p4"], "large")], "the transition function is handed them oldest first"
        assert names(net.place("Shelf").tokens) == ["p1", "p3", "p5", "p6", "p7", "p8", "p9", "p10"]
        assert names(net.place("Pallets").tokens) == ["small"]

    async def test_with_no_binding_function_the_engine_picks_p1_and_p2_with_small(self):
        loaded: list[tuple[list[str], str]] = []
        net = loading(None, loaded=loaded)
        await NetOperations.fire(net, "Load")
        assert loaded == [(["p1", "p2"], "small")]

    async def test_a_token_being_read_is_no_candidate(self):
        asked: list[list[str]] = []
        loaded: list[tuple[list[str], str]] = []
        net = loading(heaviest(asked), loaded=loaded)
        assert await NetOperations.fire(net, "Weigh") is not None, "reserved: it reads p4 until it lands"
        await NetOperations.fire(net, "Load")
        assert asked[-1] == ["p1", "p2", "p3", "p5", "p6", "p7", "p8", "p9", "p10"]
        assert loaded == [(["p2", "p8"], "large")]

    @pytest.mark.parametrize("answer, words", [
        (lambda parcels: list(parcels)[:3], "the binding function 'heaviest_two' of transition 'Load' answered 3 "
                                            "tokens for input arc 'parcels', which takes 2; it answers exactly the "
                                            "arc's number of the tokens it was handed"),
        (lambda parcels: [parcels[1], parcels[1]], "the binding function 'heaviest_two' of transition 'Load' answered "
                                                   "for input arc 'parcels' a token it was not handed for that arc, or "
                                                   "one token twice"),
        (lambda parcels: list(parcels)[:1], "answered 1 token for input arc 'parcels', which takes 2"),
    ])
    async def test_an_answer_of_another_number_or_a_token_twice_is_a_failure(self, answer, words):
        def heaviest_two(parcels: Candidates[Parcel]) -> dict[str, list[Parcel]]:
            return {"parcels": answer(parcels)}

        net = loading(heaviest_two)
        told = status(net)
        assert (told.binding_failed, told.enabling.enabled) == (True, False)
        with pytest.raises(ValueError, match=words):
            await NetOperations.fire(net, "Load")
        assert len(net.place("Shelf").tokens) == 10, "nothing taken"

    async def test_with_one_parcel_on_the_shelf_it_is_not_asked(self):
        asked: list[list[str]] = []
        net = loading(heaviest(asked), parcels=shelf(1))
        told = status(net)
        assert (told.enabling.enabled, told.enabling.waiting_for_free_token, told.binding_failed) == (False, False, False)
        assert asked == []

    @pytest.mark.counts_calls
    async def test_where_a_token_in_use_would_make_up_its_number_it_is_not_enabled_until_the_token_is_free(self):
        asked: list[list[str]] = []
        loaded: list[tuple[list[str], str]] = []
        net = loading(heaviest(asked), parcels=shelf(2), loaded=loaded, reader=second)
        weighing = await NetOperations.fire(net, "Weigh")
        assert weighing is not None
        asked.clear()
        told = status(net)
        assert (told.enabling.enabled, told.enabling.waiting_for_free_token, told.held_back) == (False, False, None)
        assert asked == [], "handed fewer candidates than its number, it is not asked"
        await NetOperations.launch(net, firing=weighing.id)
        await NetOperations.fire(net, "Load")
        assert asked == [["p1", "p2"]] and loaded == [(["p1", "p2"], "small")]

    async def test_an_arc_of_one_token_hands_the_function_its_candidates_and_the_transition_function_the_token(self):
        handed: list[Any] = []

        def lightest(parcel: Candidates[Parcel]) -> dict[str, list[Parcel]]:
            return {"parcel": [min(parcel, key=lambda each: each.weight)]}

        def ship(parcel: Parcel) -> str:
            handed.append(parcel)
            return parcel.name

        net = NetOperations.build([
            Place("Shelf", Parcel, shelf(5)), Place("Out", str),
            Transition("Ship", ship, inline=True, binding_function=BindingFunctions.function(lightest),
                       inputs=[Arcs.take("parcel", "Shelf")], outputs=[Arcs.output("out", "Out")]),
        ])
        await NetOperations.fire(net)
        assert handed == [Parcel(name="p5", weight=1)]


def small_pallet(pallet: Pallet) -> bool:
    return pallet.name == "small"


class TestShortOfFreeTokens:
    """``Load``, of priority 1, takes two parcels, which ``heaviest_two`` picks, and the
    one pallet, which the engine picks; ``Idle``, of priority 0, has a job to do.
    ``Weigh`` and ``Inspect``, of priority 2, reserved, read p2 and the pallet, ``Inspect``
    only where a test declares it. An arc the
    function decides that has fewer free candidates than its number has no binding,
    whether or not a token in use would make up the number; an arc the engine picks
    waits for a token in use, as it does without a binding function."""

    @staticmethod
    def net(asked: list[str], parcels: int, inspect: bool = False) -> Net:
        def heaviest_two(parcels: Candidates[Parcel], pallet: Pallet) -> dict[str, list[Parcel]]:
            asked.append(f"heaviest_two({names(parcels)}, {pallet.name})")
            return {"parcels": sorted(parcels, key=lambda parcel: -parcel.weight)[:2]}

        def light_enough(parcels: list[Parcel], pallet: Pallet) -> bool:
            asked.append(f"light_enough({names(parcels)}, {pallet.name})")
            return True

        def urgency(parcels: list[Parcel], pallet: Pallet) -> float:
            asked.append(f"urgency({names(parcels)}, {pallet.name})")
            return 1.0

        def load(parcels: list[Parcel], pallet: Pallet) -> str:
            return pallet.name

        def look(pallet: Pallet) -> str:
            return pallet.name

        def idle(job: int) -> int:
            return job

        return NetOperations.build([
            Place("Shelf", Parcel, shelf(parcels)), Place("Pallets", Pallet, [Pallet(name="small", limit=15)]),
            Place("Vans", str), Place("Weighed", str), Place("Seen", str), Place("Jobs", int, [1]), Place("Done", int),
            Transition(
                "Load", load, inline=True, guard=Guards.function(light_enough), priority=Priorities.function(urgency),
                binding_function=BindingFunctions.function(heaviest_two),
                inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("pallet", "Pallets")],
                outputs=[Arcs.output("van", "Vans")],
            ),
            Transition("Weigh", weigh, inline=True, waits_for_launch=True, priority=2.0,
                       inputs=[Arcs.read("parcel", "Shelf", filter=Filters.function(second))],
                       outputs=[Arcs.output("weighed", "Weighed")]),
            *[Transition("Inspect", look, inline=True, waits_for_launch=True, priority=2.0,
                         inputs=[Arcs.read("pallet", "Pallets", filter=Filters.function(small_pallet))],
                         outputs=[Arcs.output("seen", "Seen")])] * inspect,
            Transition("Idle", idle, inline=True, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")]),
        ], exposed=True)

    @pytest.mark.counts_calls
    async def test_its_arc_short_holds_nothing_back_and_no_function_is_asked_of_tokens_in_use(self):
        asked: list[str] = []
        net = self.net(asked, 2)
        weighing = await NetOperations.fire(net, "Weigh")
        assert weighing is not None
        asked.clear()
        listing = TransitionStatuses.of_net(net)
        load, idle = listing["Load"], listing["Idle"]
        assert (load.enabling.enabled, load.enabling.waiting_for_free_token, load.firable, load.priority) == (
            False, False, False, None,
        )
        assert (idle.firable, idle.outranked_by) == (True, None), "Load has no binding, so it holds Idle back by none"
        assert asked == [], "no guard, priority or binding function is asked about p2, which is in use"
        await NetOperations.launch(net, firing=weighing.id)
        assert TransitionStatuses.of_net(net)["Load"].enabling.enabled, "p2 is free"
        assert asked == ["heaviest_two(['p1', 'p2'], small)", "light_enough(['p1', 'p2'], small)",
                         "urgency(['p1', 'p2'], small)"]

    @pytest.mark.counts_calls
    async def test_the_engine_s_arc_short_beside_its_arc_with_enough_waits_for_a_free_token(self):
        asked: list[str] = []
        net = self.net(asked, 3, inspect=True)
        assert await NetOperations.fire(net, "Weigh") is not None
        assert await NetOperations.fire(net, "Inspect") is not None
        asked.clear()
        listing = TransitionStatuses.of_net(net)
        load, idle = listing["Load"], listing["Idle"]
        assert (load.enabling.enabled, load.enabling.enabling_degree, load.enabling.waiting_for_free_token) == (
            True, 0, True,
        ), "the pallet, which the engine picks, is in use: it waits, as without a binding function"
        assert idle.outranked_by is not None and idle.outranked_by.transition == "Load"
        assert asked == ["heaviest_two(['p1', 'p3'], small)", "light_enough(['p1', 'p3'], small)",
                         "urgency(['p1', 'p3'], small)"], "asked of the pallet in use, its own arc's candidates free"

    @pytest.mark.counts_calls
    async def test_both_arcs_short_it_is_not_enabled(self):
        asked: list[str] = []
        net = self.net(asked, 2, inspect=True)
        assert await NetOperations.fire(net, "Weigh") is not None
        assert await NetOperations.fire(net, "Inspect") is not None
        asked.clear()
        listing = TransitionStatuses.of_net(net)
        assert (listing["Load"].enabling.enabled, listing["Load"].enabling.waiting_for_free_token) == (False, False)
        assert listing["Idle"].firable and listing["Idle"].outranked_by is None
        assert asked == []


def split(first: list[int], second: list[int]) -> int:
    return len(first) + len(second)


def halve(low: list[int], high: list[int]) -> int:
    return len(low) - len(high)


def halve_beside(low: list[int], high: list[int], other: int) -> int:
    return other


def look_twice(low: list[int], a: list[int], b: list[int]) -> int:
    return len(low)


def survey_first(first: list[int], seen: list[int]) -> int:
    return len(seen)


def count(xs: list[int]) -> int:
    return len(xs)


def hold(x: int) -> int:
    return x


class TestTwoArcsItDecidesOnOnePlace:
    async def test_are_handed_the_same_candidates(self):
        handed: list[tuple[list[int], list[int]]] = []

        def apart(first: Candidates[int], second: Candidates[int]) -> dict[str, list[int]]:
            handed.append((list(first), list(second)))
            return {"first": [first[2]], "second": [second[0], second[1]]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Out", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.function(apart),
                       inputs=[Arcs.take("first", "Stock", list_of=1), Arcs.take("second", "Stock", list_of=2)],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        await NetOperations.fire(net)
        assert handed == [([1, 2, 3, 4], [1, 2, 3, 4])]
        assert list(net.place("Stock").tokens) == [4]

    async def test_one_token_answered_for_both_is_a_failure(self):
        def both(first: Candidates[int], second: Candidates[int]) -> dict[str, list[int]]:
            return {"first": [first[0]], "second": [second[0], second[1]]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Out", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.function(both),
                       inputs=[Arcs.take("first", "Stock", list_of=1), Arcs.take("second", "Stock", list_of=2)],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        assert status(net, "Split").binding_failed
        with pytest.raises(ValueError, match="the binding function 'both' of transition 'Split' answered one token for "
                                             "two arcs on place 'Stock'; a token is taken along one arc"):
            await NetOperations.fire(net)

    async def test_two_reset_arcs_it_decides_share_a_place(self):
        def halves(low: Candidates[int], high: Candidates[int]) -> dict[str, list[int]]:
            return {"low": [token for token in low if token < 3], "high": [token for token in high if token >= 3]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Out", int),
            Transition("Halve", halve, inline=True,
                       binding_function=BindingFunctions.function(halves),
                       inputs=[Arcs.take("low", "Stock", list_of="all"), Arcs.take("high", "Stock", list_of="all")],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        await NetOperations.fire(net)
        assert list(net.place("Stock").tokens) == [] and list(net.place("Out").tokens) == [0]

    @pytest.mark.parametrize("decided", [(), ("low",), ("high",)])
    async def test_two_reset_arcs_on_a_place_are_refused_unless_it_decides_both(self, decided):
        namespace: dict[str, Any] = {"Candidates": Candidates}
        hints = ", ".join(f"{name}: Candidates[int]" for name in decided) or "other: int"
        exec(f"def partly({hints}) -> None:\n    return None", namespace)
        with pytest.raises(ValueError, match="transition 'Halve' has reset arc 'low' and reset arc 'high' on 'Stock'; "
                                             "of one transition on one place at most one arc takes all"):
            NetOperations.build([
                Place("Stock", int, [1, 2]), Place("Other", int, [5]), Place("Out", int),
                Transition("Halve", halve_beside, inline=True,
                           binding_function=BindingFunctions.function(namespace["partly"]),
                           inputs=[Arcs.take("low", "Stock", list_of="all"), Arcs.take("high", "Stock", list_of="all"),
                                   Arcs.take("other", "Other")],
                           outputs=[Arcs.output("out", "Out")]),
            ])

    async def test_two_survey_arcs_on_a_place_are_refused_still(self):
        def both(low: Candidates[int]) -> None:
            return None

        with pytest.raises(ValueError, match="transition 'Look' has survey arc 'a' and survey arc 'b' on 'Stock'"):
            NetOperations.build([
                Place("Stock", int, [1, 2]), Place("Out", int),
                Transition("Look", look_twice, inline=True, binding_function=BindingFunctions.function(both),
                           inputs=[Arcs.take("low", "Stock", list_of="all"), Arcs.read("a", "Stock", list_of="all"),
                                   Arcs.read("b", "Stock", list_of="all")],
                           outputs=[Arcs.output("out", "Out")]),
            ])


class Box(BaseModel):
    model_config = ConfigDict(frozen=True)

    zone: int


def pair(first: Box, second: Box) -> int:
    return first.zone


class TestRefusedWhenBuilt:
    async def test_same_key_on_an_arc_it_picks(self):
        def pick(first: Candidates[Box]) -> None:
            return None

        with pytest.raises(ValueError, match=(
            "the binding function 'pick' of transition 'Pair' decides input arc 'first', which the guard's same_key "
            "pairs by its key 'zone' with input arc 'second'; an arc whose tokens the binding function picks is paired "
            "by no same_key: pair the tokens in the binding function, or leave the arc to the engine"
        )):
            NetOperations.build([
                Place("A", Box, [Box(zone=1)], keys=("zone",)), Place("B", Box, [Box(zone=1)], keys=("zone",)),
                Place("Out", int),
                Transition("Pair", pair, inline=True, binding_function=BindingFunctions.function(pick),
                           guard=Guards.same_key(("first", "zone"), ("second", "zone")),
                           inputs=[Arcs.take("first", "A"), Arcs.take("second", "B")],
                           outputs=[Arcs.output("out", "Out")]),
            ])

    async def test_a_survey_it_reads_on_a_place_where_an_arc_it_picks_takes(self):
        def pick(first: Candidates[int], seen: list[int]) -> None:
            return None

        with pytest.raises(ValueError, match=(
            "the binding function 'pick' of transition 'T' asks for 'seen', a survey arc on place 'A', where input arc "
            "'first' takes the tokens it picks: the survey reads what the firing's takes leave, and so what the "
            "function's own answer leaves, which it cannot be handed before it answers"
        )):
            NetOperations.build([
                Place("A", int, [1, 2]), Place("Out", int),
                Transition("T", survey_first, inline=True, binding_function=BindingFunctions.function(pick),
                           inputs=[Arcs.take("first", "A", list_of=1), Arcs.read("seen", "A", list_of="all")],
                           outputs=[Arcs.output("out", "Out")]),
            ])


class TestRecorded:
    async def test_which_arcs_the_function_picks_is_recorded_for_each_transition(self):
        def mixed(parcels: Candidates[Parcel], pallet: Pallet) -> None:
            return None

        net = loading(mixed)
        load = net.transitions[0]
        assert BindingFunctions.arcs_of(load) == ("parcels",)
        assert BindingFunctions.arcs_of(net.transitions[1]) == ()

    async def test_the_place_of_an_arc_it_picks_is_a_level_it_reads(self):
        net = loading(heaviest())
        shelf_place = net.place("Shelf")
        assert KeptAnswers.index(net).by_level[id(shelf_place)] == ("Load",)

    async def test_its_answer_is_asked_again_once_a_firing_that_took_from_its_place_lands(self):
        asked: list[int] = []

        def while_none_out(xs: Candidates[int]) -> Optional[dict[str, list[int]]]:
            asked.append(xs.level.out)
            return {"xs": list(xs)[:1]} if xs.level.out == 0 else None

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int), Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Stock")],
                       outputs=[Arcs.output("x", "Held")]),
            Transition("Take", count, inline=True, binding_function=BindingFunctions.function(while_none_out),
                       inputs=[Arcs.take("xs", "Stock", list_of=1)], outputs=[Arcs.output("count", "Out")]),
        ])
        held = await NetOperations.fire(net, "Hold")
        assert held is not None
        assert not status(net, "Take").enabling.enabled and asked[-1] == 1
        await NetOperations.launch(net, firing=held.id)
        assert status(net, "Take").enabling.enabled and asked[-1] == 0


async def test_a_level_is_handed_with_the_candidates_of_an_arc_of_a_number():
    handed: list[Level] = []

    def look(xs: Candidates[int]) -> dict[str, list[int]]:
        handed.append(xs.level)
        return {"xs": list(xs)[:2]}

    net = NetOperations.build([
        Place("Stock", int, [1, 2, 3], minimum=1), Place("Out", int),
        Transition("Take", count, inline=True, binding_function=BindingFunctions.function(look),
                   inputs=[Arcs.take("xs", "Stock", list_of=2)], outputs=[Arcs.output("count", "Out")]),
    ])
    assert TransitionStatuses.of_net(net)["Take"].enabling.enabled
    assert handed == [Level(amount=3, out=0, coming=0, minimum=1, capacity=None, available=2, room=None)]


class Unit:
    """A token that carries a net whose ``Box`` holds ``full`` tokens of 2 at most."""

    def __init__(self, name: str, full: int) -> None:
        self.name = name
        self.net = NetOperations.build([Place("Box", int, list(range(full)), capacity=2)], exposed=True)

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"net": self.net}


async def test_a_token_whose_net_lacks_the_room_its_reach_needs_is_no_candidate():
    handed: list[list[str]] = []

    def roomy(units: Candidates[Unit]) -> dict[str, list[Unit]]:
        handed.append([unit.name for unit in units])
        return {"units": list(units)[:1]}

    def fill(units: list[Unit]) -> int:
        return len(units)

    net = NetOperations.build([
        Place("Units", Unit, [Unit("full", 2), Unit("half", 1), Unit("empty", 0)], nested=True), Place("Out", int),
        Transition("Fill", fill, inline=True, binding_function=BindingFunctions.function(roomy),
                   inputs=[Arcs.take("units", "Units", list_of=1, reaches=[Arcs.reach("Box", count=1)])],
                   outputs=[Arcs.output("out", "Out")]),
    ])
    assert TransitionStatuses.of_net(net)["Fill"].enabling.enabled
    assert handed == [["half", "empty"]]


def parcels(*given: tuple[str, float, int]) -> list[DepotParcel]:
    """Parcels of the depot, each by its id, weight and zone."""
    return [DepotParcel(id=name, weight=weight, zone=zone) for name, weight, zone in given]


def ids(net: Net, place: str) -> list[str]:
    return [token.id for token in net.place(place).tokens]


def asking(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str], str]]:
    """Each call the depot built from now on makes of ``pick``'s binding function
    and of its guard, by name, with the ids of the parcels and of the pallet each is
    handed."""
    asked: list[tuple[str, list[str], str]] = []
    chooses, weighs = depot_net.heaviest_pair, depot_net.light_enough

    def heaviest_pair(
        parcels: Candidates[DepotParcel], pallet: DepotPallet,
    ) -> Optional[dict[str, list[DepotParcel]]]:
        asked.append(("heaviest_pair", [parcel.id for parcel in parcels], pallet.id))
        return chooses(parcels, pallet)

    def light_enough(parcels: list[DepotParcel], pallet: DepotPallet) -> bool:
        asked.append(("light_enough", [parcel.id for parcel in parcels], pallet.id))
        return weighs(parcels, pallet)

    monkeypatch.setattr(depot_net, "heaviest_pair", heaviest_pair)
    monkeypatch.setattr(depot_net, "light_enough", light_enough)
    return asked


class TestTheConformanceDepot:
    """The binding functions of the shared net ``depot`` (PROTOCOL.md §11), run in
    the library as ``tests/protocol/32_a_binding_function.json`` runs them over the
    wire."""

    @pytest.mark.counts_calls
    async def test_pick_asks_for_each_pallet_the_search_tries_and_hands_over_free_parcels(self, monkeypatch):
        asked = asking(monkeypatch)
        net = depot_net.depot()
        NestedNets.put(net, "Shelf", parcels(("p1", 3, 1), ("p2", 9, 1), ("p3", 4, 1), ("p4", 8, 1)))
        NestedNets.put(net, "Pallets", [DepotPallet(id="A", zone=1, carries=30)])
        landed(await NetOperations.fire(net, "pick", wait=True))
        assert asked == [("heaviest_pair", ["p1", "p2", "p3", "p4"], "A"), ("light_enough", ["p2", "p4"], "A")]
        assert ids(net, "Picked") == ["p2", "p4"], "the heaviest two, not the oldest two"

        NestedNets.put(net, "Shelf", parcels(("p5", 2, 1)))
        NestedNets.put(net, "Pallets", [DepotPallet(id="B", zone=1, carries=30)])
        scanning = await NetOperations.fire(net, "scan")
        assert scanning is not None and scanning.reserved, "reserved, it reads p1 until it is launched"
        asked.clear()
        landed(await NetOperations.fire(net, "pick", wait=True))
        assert asked == [("heaviest_pair", ["p3", "p5"], "B"), ("light_enough", ["p3", "p5"], "B")], (
            "p1, being read, is no candidate, and pick does not wait for it"
        )
        landed(await NetOperations.launch(net, firing=scanning.id, wait=True))

        NestedNets.put(net, "Shelf", parcels(("p6", 12, 2), ("p7", 15, 3), ("p8", 10, 2), ("p9", 20, 3)))
        NestedNets.put(net, "Pallets", [DepotPallet(id="C", zone=2, carries=20), DepotPallet(id="D", zone=3, carries=40)])
        asked.clear()
        landed(await NetOperations.fire(net, "pick", wait=True))
        shelf = ["p1", "p6", "p7", "p8", "p9"]
        assert asked == [
            ("heaviest_pair", shelf, "C"), ("light_enough", ["p6", "p8"], "C"),
            ("heaviest_pair", shelf, "D"), ("light_enough", ["p7", "p9"], "D"),
        ], "the guard turns C down, and the function is asked again for D"
        assert ids(net, "Picked") == ["p2", "p4", "p3", "p5", "p7", "p9"] and ids(net, "Pallets") == ["C"]

    async def test_consolidate_shares_the_trailer_evenly_between_the_bays(self):
        net = depot_net.depot()
        NestedNets.put(net, "North Bay", parcels(("n1", 5, 4), ("n2", 6, 4), ("n3", 7, 4)))
        NestedNets.put(net, "South Bay", parcels(("s1", 5, 5), ("s2", 6, 5)))
        NestedNets.put(net, "Bookings", ["evening"])
        landed(await NetOperations.fire(net, "consolidate", wait=True))
        assert ids(net, "Trailer") == ["n1", "n2", "s1", "s2"], "two from each bay fill the trailer's four"
        assert ids(net, "North Bay") == ["n3"] and ids(net, "Bookings") == []

    async def test_a_label_never_read_fails_heaviest_pair_and_labelled(self):
        picking, returning = depot_net.depot(), depot_net.depot()
        NestedNets.put(picking, "Shelf", parcels(("p1", 3, 1), ("p10", 6, 0)))
        NestedNets.put(picking, "Pallets", [DepotPallet(id="C", zone=2, carries=20)])
        NestedNets.put(returning, "Returns", parcels(("r1", 7, 0)))
        pick = TransitionStatuses.of_net(picking)["pick"]
        send_back = TransitionStatuses.of_net(returning)["send_back"]
        assert (pick.enabling.enabled, pick.binding_failed, pick.enabling_failed) == (False, True, False)
        assert (send_back.enabling.enabled, send_back.enabling_failed, send_back.binding_failed) == (False, True, False)
        with pytest.raises(ValueError, match="the label of parcel p10 was never read"):
            await NetOperations.fire(picking, "pick")
        with pytest.raises(ValueError, match="the label of parcel r1 was never read"):
            await NetOperations.fire(returning, "send_back")
        assert ids(picking, "Shelf") == ["p1", "p10"] and ids(returning, "Returns") == ["r1"], "nothing taken"
