"""A reach entry states what the transition function removes from a place of the
carried net.

An entry of an input arc's reach states what the transition function puts at a place
of the nets its tokens carry, in an output arc's words, and what it removes there, in
an input arc's words: ``removes``, or ``removes_at_least`` and ``removes_at_most``. A
removal the entry does not allow is refused as it is made; one short of its least
fails the firing as it lands. The tokens to remove must be there at the firing's
first moment, and the room it reserves counts them, so a full place can have its
token swapped in one firing. The drawing shows a cell for each place reached, with an
arrow into it for what the transition function puts and one out of it for what it
removes, and the wire tells each removal.

One test for each example of the rules (``rules/nets-inside-nets.md`` 11 to 19), its
row noted, and one for each way a firing of the carried net can hold the token a
transition function removes where the entry's least is 0, so the taxi is taken. The
inner net is a ``Taxi`` with ``Driver`` (capacity 1), ``Log`` and ``Seats`` (capacity
4); the outer net's ``Change shift`` takes a taxi from ``Rank``, passing it on back
there, and a driver from ``Depot``.
"""

import asyncio
from typing import Any, Callable, Optional, Sequence

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs,
    CarrierBusyError,
    HeldByFiringError,
    NestedNets,
    Net,
    NotEnabledError,
    PassOn,
    Place,
    PlaceFullError,
    Remove,
    RunContext,
    Runner,
    SetTokens,
    Transition,
    TransitionStatuses,
    UndeclaredReachError,
)
from petritype.core.net_components import NetOperations
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
from petritype.runner.translate import Topologies


def taxi(
    driver: Sequence[str] = ("Ann",), log: Sequence[str] = (), seats: Sequence[int] = (), *,
    driver_minimum: int = 0, inner: Sequence[Transition] = (),
) -> Net:
    """A taxi: ``Driver`` of capacity 1, ``Log`` with no limit and ``Seats`` of
    capacity 4, holding what is given, declared exposed so a transition function
    reaches any place."""
    return NetOperations.build([
        Place("Driver", str, list(driver), capacity=1, minimum=driver_minimum),
        Place("Log", str, list(log)),
        Place("Seats", int, list(seats), capacity=4),
        *inner,
    ], exposed=True)


def rank(function: Callable[..., Any], entries: Sequence[Any], *taxis: Net, depot: Sequence[str] = ("Bo",)) -> Net:
    """``Change shift`` takes the oldest taxi from ``Rank`` that it may, its arc
    reaching ``entries``, and a driver from ``Depot``; ``function`` is handed both
    and passes the taxi on back to ``Rank``."""
    return NetOperations.build([
        Place("Rank", Net, list(taxis) or [taxi()], nested=True, stepping="passive"),
        Place("Depot", str, list(depot)),
        Transition(
            "Change shift", function, inline=True,
            inputs=[Arcs.take("taxi", "Rank", reaches=list(entries)), Arcs.take("driver", "Depot")],
            outputs=[Arcs.output("taxi", "Rank", passes_on="taxi")],
        ),
    ], exposed=True)


def changing(*acts: str, caught: Optional[list] = None) -> Callable[..., PassOn]:
    """A transition function that does ``acts`` in order to the taxi, then passes
    it on: ``remove Driver`` removes the oldest driver, ``put Driver`` puts the
    driver taken, ``remove Log`` the oldest log entry, ``put Seats`` one seat, 7.
    A refusal is kept in ``caught`` and raised again."""
    def change(taxi: Net, driver: str) -> PassOn:
        for act in acts:
            verb, place = act.split(" ", 1)
            try:
                if verb == "remove":
                    NestedNets.take(taxi, place)
                elif place == "Driver":
                    NestedNets.put(taxi, place, [driver])
                else:
                    NestedNets.put(taxi, place, [7])
            except Exception as error:
                if caught is not None:
                    caught.append((act, error))
                raise
        return PassOn(taxi)
    return change


def fire(net: Net, name: str = "Change shift"):
    """The outcome of a firing of ``name``, fired by name and waited for."""
    async def go():
        firing = await NetOperations.fire(net, name, wait=True)
        assert firing is not None and firing.outcome is not None
        return firing.outcome
    return asyncio.run(go())


def enabled(net: Net, name: str = "Change shift") -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


SWAP = [Arcs.reach("Driver", count=1, removes=1)]


class TestASwapAtAFullPlace:

    def test_a_full_place_whose_entry_puts_1_and_removes_1_has_its_token_swapped(self):
        """Row 1. The firing needs no room, so it is enabled; the transition function
        removes Ann and puts Bo, and it lands. Before, a full Driver never let it be
        enabled."""
        the_taxi = taxi()
        net = rank(changing("remove Driver", "put Driver"), SWAP, the_taxi)
        assert enabled(net)
        assert TransitionStatuses.of(net, "Change shift").held_back is None
        assert fire(net).landed
        assert tokens(the_taxi, "Driver") == ["Bo"] and tokens(net, "Depot") == []

    def test_a_put_before_the_removal_is_refused_as_made_over_the_capacity(self):
        """Row 2. The transition function removes first: a put that would take
        Driver over its capacity as it is made fails the firing, and nothing
        lands."""
        caught: list = []
        the_taxi = taxi()
        outcome = fire(rank(changing("put Driver", "remove Driver", caught=caught), SWAP, the_taxi))
        [(act, refusal)] = caught
        assert act == "put Driver" and isinstance(refusal, PlaceFullError)
        assert not outcome.landed and outcome.error.__cause__ is refusal
        assert tokens(the_taxi, "Driver") == ["Ann"]

    def test_a_transition_function_that_removes_nothing_fails_as_it_lands(self):
        """Row 3. Fewer removed than the exact number: the firing fails as it lands,
        the removal judged before the put."""
        the_taxi = taxi()
        outcome = fire(rank(changing(), SWAP, the_taxi))
        assert not outcome.landed and outcome.kind == "result"
        assert str(outcome.error.__cause__) == (
            "transition 'Change shift': input arc 'taxi' reaches place 'Driver' of net '"
            + str(outcome.error.__cause__).split("of net '")[1].split("'")[0]
            + "' removing 1 for each net taken, and the transition function removed 0 there: remove exactly 1 there, or "
              "declare a range on the reach, removes_at_least and removes_at_most (Arcs.reach)"
        )
        assert tokens(the_taxi, "Driver") == ["Ann"]

    def test_an_entry_that_puts_1_with_no_removal_into_a_full_place_is_not_enabled(self):
        """Row 4. As before: no room, told as the place's limit."""
        net = rank(changing("put Driver"), [Arcs.reach("Driver", count=1)], taxi())
        assert not enabled(net)
        held = TransitionStatuses.of(net, "Change shift").held_back
        assert held is not None and held.limit == "room" and held.place.place == "Driver"

    def test_a_driver_swapped_where_the_place_keeps_one_lands(self):
        """Row 11. The minimum is judged as the firing lands, on all the
        transition function's writes there: a removal made good by a put."""
        the_taxi = taxi(driver_minimum=1)
        assert fire(rank(changing("remove Driver", "put Driver"), SWAP, the_taxi)).landed
        assert tokens(the_taxi, "Driver") == ["Bo"]


class TestARemovalTheEntryDoesNotAllow:

    @pytest.mark.parametrize("act", ["remove Log", "remove Driver"])
    def test_a_removal_where_no_entry_names_the_place_or_none_is_stated_is_refused_as_made(self, act):
        """Row 5. ``Driver`` puts 1 with no removal and is empty, ``Log`` holds a
        trip and is not named: a removal at either is refused as it is made, before
        what the place holds is asked, and fails the firing."""
        caught: list = []
        the_taxi = taxi(driver=(), log=("trip",))
        outcome = fire(rank(changing(act, caught=caught), [Arcs.reach("Driver", count=1)], the_taxi))
        [(_act, refusal)] = caught
        assert not outcome.landed and outcome.error.__cause__ is refusal
        if act == "remove Log":
            assert isinstance(refusal, UndeclaredReachError) and refusal.place == "Log"
            assert "reaches=(Arcs.reach('Log', removes_at_most=\"any\"),)" in str(refusal)
        else:
            assert str(refusal) == (
                "a take from place 'Driver' is refused: input arc 'taxi' reaches place 'Driver' of net "
                f"{str(refusal).split('of net ')[1].split(' with')[0]} with no removal, so the transition function "
                "removes nothing there. Remove nothing there, or declare what it removes on the reach, "
                "Arcs.reach('Driver', ..., removes=n), or removes_at_least and removes_at_most"
            )
        assert tokens(the_taxi, "Log") == ["trip"]

    def test_a_removal_beyond_the_most_is_refused_as_made(self):
        """Row 6. ``Log`` removes at most 2: the third removal is refused."""
        removed: list[int] = []
        caught: list = []

        def change(taxi: Net, driver: str) -> PassOn:
            for token_id in taxi.place("Log").token_ids:
                try:
                    NestedNets.remove(taxi, "Log", token_id)
                except ValueError as error:
                    caught.append(error)
                    raise
                removed.append(token_id)
            return PassOn(taxi)

        the_taxi = taxi(log=("a", "b", "c"))
        outcome = fire(rank(change, [Arcs.reach("Log", removes_at_most=2)], the_taxi))
        assert len(removed) == 2 and len(caught) == 1
        assert not outcome.landed and outcome.error.__cause__ is caught[0]
        assert "reaches place 'Log' of net" in str(caught[0])
        assert str(caught[0]).startswith("a removal from place 'Log' is refused")
        assert str(caught[0]).endswith(
            "removing 0..2, and the transition function would remove 3 there. Remove no more, or declare a higher "
            "removes_at_most on the reach (Arcs.reach)"
        )
        assert tokens(the_taxi, "Log") == ["a", "b", "c"]

    def test_an_entry_that_removes_and_puts_nothing_lands_and_refuses_a_put(self):
        """Row 9. A driver sent home: ``Driver`` removes 1 and states no put, so it
        puts none; the firing lands with Driver empty, and a transition function
        that also puts is refused as it is made."""
        sent_home = taxi()
        assert fire(rank(changing("remove Driver"), [Arcs.reach("Driver", removes=1)], sent_home)).landed
        assert tokens(sent_home, "Driver") == []
        caught: list = []
        also_puts = taxi()
        outcome = fire(rank(
            changing("remove Driver", "put Driver", caught=caught), [Arcs.reach("Driver", removes=1)], also_puts,
        ))
        [(act, refusal)] = caught
        assert act == "put Driver" and not outcome.landed
        assert "with what the transition function removes and no put, so the function puts nothing there" in str(refusal)
        assert tokens(also_puts, "Driver") == ["Ann"]


class TestTheTokensToRemoveAreThere:

    def test_a_taxi_whose_place_holds_fewer_than_the_least_is_passed_over(self):
        """Row 7. ``Log`` removes at least 1: a taxi with an empty log is passed over
        as its filter would refuse it, and the next taxi, whose log holds one, is
        taken."""
        empty, kept = taxi(), taxi(log=("trip",))
        alone = rank(changing("remove Log"), [Arcs.reach("Log", removes_at_least=1)], taxi())
        assert not enabled(alone)
        net = rank(changing("remove Log"), [Arcs.reach("Log", removes_at_least=1)], empty, kept)
        assert enabled(net)
        assert fire(net).landed
        assert tokens(kept, "Log") == [] and tokens(empty, "Log") == []
        assert tokens(net, "Rank")[0] is empty and tokens(net, "Rank")[1] is kept

    def test_a_swap_where_the_place_is_empty_is_passed_over_and_no_limit_is_named(self):
        """Row 8. Nothing to remove: not enabled, and no place's limit holds it back."""
        net = rank(changing("remove Driver", "put Driver"), SWAP, taxi(driver=()))
        assert not enabled(net)
        assert TransitionStatuses.of(net, "Change shift").held_back is None
        with pytest.raises(NotEnabledError) as refused:
            fire(net)
        assert refused.value.why == "no binding", "as a filter refuses a token, not a place's limit"

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_driver_an_inner_firing_has_reserved_passes_the_taxi_over(self, does):
        """Row 12. A firing of the taxi, waiting for its launch, has taken Ann or
        reads her: she may not be removed, so the taxi is passed over and the take
        is what is refused. Before, a full Driver held the swap back for room; on a
        Driver with no capacity the taxi was taken, its transition function's
        removal failing for a token taken and landing for a token read."""
        clock_off = Transition(
            "Clock Off", lambda d: d, waits_for_launch=True,
            inputs=[Arcs.take("d", "Driver") if does == "take" else Arcs.read("d", "Driver")],
            outputs=[Arcs.output("d", "Log")],
        )
        the_taxi = taxi(inner=[clock_off])
        net = rank(changing("remove Driver", "put Driver"), SWAP, the_taxi)
        assert enabled(net), "Ann may be removed while no firing of the taxi holds her"

        async def go() -> None:
            reservation = await NetOperations.fire(the_taxi, "Clock Off")
            assert reservation is not None and reservation.reserved
            assert not enabled(net)
            assert TransitionStatuses.of(net, "Change shift").held_back is None
            with pytest.raises(NotEnabledError):
                await NetOperations.fire(net, "Change shift", wait=True)

        asyncio.run(go())
        assert tokens(the_taxi, "Driver") == ([] if does == "take" else ["Ann"])

    @pytest.mark.parametrize("log, count", [(("trip",), 2), ((), 1)])
    def test_a_take_of_more_than_the_place_holds_fails_the_firing_though_caught(self, log, count):
        """``Log`` removes any number, so the taxi is taken whatever its log holds. A
        take of more than the log holds is refused as it is made, nothing taken, and
        fails the firing though the transition function caught it, as a removal of a
        token the place does not hold does. Before, the firing landed."""
        caught: list = []

        def change(taxi: Net, driver: str) -> PassOn:
            try:
                NestedNets.take(taxi, "Log", count)
            except ValueError as error:
                caught.append(error)
            return PassOn(taxi)

        the_taxi = taxi(log=log)
        net = rank(change, [Arcs.reach("Log", removes_at_most="any")], the_taxi)
        outcome = fire(net)
        [refusal] = caught
        assert str(refusal) == f"place 'Log' holds {len(log)} token{'' if len(log) == 1 else 's'}, not {count}"
        assert not outcome.landed and outcome.error.__cause__ is refusal
        assert tokens(the_taxi, "Log") == list(log) and tokens(net, "Depot") == ["Bo"]

    @pytest.mark.parametrize("act", ["put", "take", "remove", "replace"])
    def test_a_write_that_names_a_place_the_net_lacks_fails_the_firing_though_caught(self, act):
        """The reach names ``Boot``, which this taxi does not have. A transition
        function's write there is refused as it is made and fails the firing
        though the transition function caught it, as its other refused writes do.
        Before, the firing landed."""
        caught: list = []

        def change(taxi: Net, driver: str) -> PassOn:
            try:
                if act == "put":
                    NestedNets.put(taxi, "Boot", ["bag"])
                elif act == "take":
                    NestedNets.take(taxi, "Boot")
                elif act == "remove":
                    NestedNets.remove(taxi, "Boot", 0)
                else:
                    NestedNets.replace(taxi, "Boot", 0, "bag")
            except KeyError as error:
                caught.append(error)
            return PassOn(taxi)

        net = rank(change, [Arcs.reach("Boot", at_most="any", removes_at_most="any")])
        outcome = fire(net)
        [refusal] = caught
        assert not outcome.landed and outcome.error.__cause__ is refusal
        assert tokens(net, "Depot") == ["Bo"]

    def test_a_take_of_more_than_a_net_of_another_tree_holds_is_the_transition_function_s_to_handle(self):
        """A net no place holds is of another tree: the transition function's take
        there is made at once, as the program's is, and a transition function that
        catches its refusal lands."""
        caught: list = []
        spare = taxi()

        def change(taxi: Net, driver: str) -> PassOn:
            try:
                NestedNets.take(spare, "Log")
            except ValueError as error:
                caught.append(error)
            return PassOn(taxi)

        net = rank(change, [Arcs.reach("Log", removes_at_most="any")])
        assert fire(net).landed
        assert [str(refusal) for refusal in caught] == [
            "a take from place 'Log' is refused: place 'Log' holds 0 tokens, not 1",
        ]
        assert tokens(net, "Depot") == []


def clocking_off(does: str, function: Callable[[str], Any] = lambda d: d, **kwargs: Any) -> Transition:
    """The taxi's ``Clock Off``, which takes or reads the driver, by ``does``, and
    logs her."""
    return Transition(
        "Clock Off", function, **kwargs,
        inputs=[Arcs.take("d", "Driver") if does == "take" else Arcs.read("d", "Driver")],
        outputs=[Arcs.output("d", "Log")],
    )


def removing(act: str, token_id: int, caught: list) -> Callable[..., PassOn]:
    """A transition function that removes the driver ``token_id`` from the taxi by
    ``act``: ``take`` the oldest, ``remove`` her by her id, the runtime's ``Remove``
    of her, or a ``SetTokens`` that leaves ``Driver`` empty. It keeps a refusal in
    ``caught`` and passes the taxi on all the same."""
    def change(taxi: Net, driver: str) -> PassOn:
        try:
            if act == "take":
                NestedNets.take(taxi, "Driver")
            elif act == "remove":
                NestedNets.remove(taxi, "Driver", token_id)
            else:
                ctx = RunContext(net=taxi, inbox=asyncio.Queue(), strict=True)
                ctx.inbox.put_nowait(Remove("Driver", token_id) if act == "Remove" else SetTokens("Driver", []))
                Runner.drain_inbox(ctx)
        except Exception as error:
            caught.append(error)
        return PassOn(taxi)
    return change


# An entry whose least of 0 lets a taxi be taken whatever its ``Driver`` holds.
ANY_DRIVERS = [Arcs.reach("Driver", removes_at_most="any")]


class TestATokenAFiringOfTheTaxiHolds:

    @pytest.mark.parametrize("act", ["take", "remove", "Remove", "SetTokens"])
    def test_a_driver_a_reserved_firing_reads_is_refused_as_made_and_fails_the_firing(self, act):
        """A firing of the taxi, waiting for its launch, reads Ann. The transition
        function's removal of her, however it is made, is refused as it is made with
        ``HeldByFiringError`` naming that firing, as anyone's is, and fails the firing
        though the transition function caught it; Ann stays, and the firing that reads
        her lands. Before, the removal landed, and the firing that read her lost
        her."""
        the_taxi = taxi(inner=[clocking_off("read", waits_for_launch=True)])
        caught: list = []
        net = rank(removing(act, the_taxi.place("Driver").token_ids[0], caught), ANY_DRIVERS, the_taxi)

        async def go() -> None:
            reservation = await NetOperations.fire(the_taxi, "Clock Off")
            assert reservation is not None and reservation.reserved
            firing = await NetOperations.fire(net, "Change shift", wait=True)
            assert firing is not None and firing.outcome is not None
            [refusal] = caught
            assert isinstance(refusal, HeldByFiringError)
            assert f"firing {reservation.id} of transition 'Clock Off' reads a token there, until it lands" in str(
                refusal,
            )
            assert not firing.outcome.landed and firing.outcome.error.__cause__ is refusal
            assert tokens(the_taxi, "Driver") == ["Ann"]
            launched = await NetOperations.launch(the_taxi, "Clock Off", wait=True)
            assert launched.outcome is not None and launched.outcome.landed

        asyncio.run(go())
        assert tokens(the_taxi, "Driver") == ["Ann"] and tokens(the_taxi, "Log") == ["Ann"]

    @pytest.mark.parametrize("act", ["remove", "Remove"])
    def test_a_driver_a_reserved_firing_took_is_not_there_to_remove(self, act):
        """A firing of the taxi, waiting for its launch, took Ann: she left ``Driver``
        as it was reserved, so the transition function's removal of her by her id is
        refused as it is made, a token the place does not hold, and fails the firing
        though the transition function caught it. So it was before."""
        the_taxi = taxi(inner=[clocking_off("take", waits_for_launch=True)])
        ann = the_taxi.place("Driver").token_ids[0]
        caught: list = []
        net = rank(removing(act, ann, caught), ANY_DRIVERS, the_taxi)

        async def go() -> None:
            reservation = await NetOperations.fire(the_taxi, "Clock Off")
            assert reservation is not None and reservation.reserved
            assert tokens(the_taxi, "Driver") == []
            firing = await NetOperations.fire(net, "Change shift", wait=True)
            assert firing is not None and firing.outcome is not None
            [refusal] = caught
            assert isinstance(refusal, KeyError) and refusal.args == (f"place 'Driver' holds no token {ann}",)
            assert not firing.outcome.landed and firing.outcome.error.__cause__ is refusal
            launched = await NetOperations.launch(the_taxi, "Clock Off", wait=True)
            assert launched.outcome is not None and launched.outcome.landed

        asyncio.run(go())
        assert tokens(the_taxi, "Driver") == [] and tokens(the_taxi, "Log") == ["Ann"]

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_taxi_whose_firing_is_in_flight_is_not_taken(self, does):
        """A firing of the taxi in flight took Ann or reads her: the taxi is a busy
        carrier, so ``Change shift`` waits for a free token and, fired by name, is
        refused; its transition function never meets Ann. So it was before."""
        caught: list = []

        async def go() -> Net:
            gate = asyncio.Event()

            async def clock_off(d: str) -> str:
                await gate.wait()
                return d

            the_taxi = taxi(inner=[clocking_off(does, clock_off)])
            net = rank(removing("remove", the_taxi.place("Driver").token_ids[0], caught), ANY_DRIVERS, the_taxi)
            inner = asyncio.ensure_future(NetOperations.fire(the_taxi, "Clock Off", wait=True))
            while "Clock Off" not in the_taxi.in_flight:
                await asyncio.sleep(0)
            state = TransitionStatuses.of(net, "Change shift").enabling
            assert state.enabled and state.enabling_degree == 0 and state.waiting_for_free_token
            with pytest.raises(CarrierBusyError):
                await NetOperations.fire(net, "Change shift", wait=True)
            gate.set()
            landed = await inner
            assert landed is not None and landed.outcome is not None and landed.outcome.landed
            return the_taxi

        the_taxi = asyncio.run(go())
        assert caught == [] and tokens(the_taxi, "Log") == ["Ann"]
        assert tokens(the_taxi, "Driver") == ([] if does == "take" else ["Ann"])


class TestRoomCountsTheRemoval:

    def test_room_needed_is_the_most_put_less_the_least_removed(self):
        """Row 10. ``Seats`` puts at most 2 and removes at least 1: full, it needs
        room for 1 and has none; holding 3 it fits, and a transition function that
        removes 1 and puts 2 lands, while one that puts first is refused at its
        second put."""
        entry = [Arcs.reach("Seats", at_most=2, removes_at_least=1)]
        full = rank(changing("remove Seats", "put Seats", "put Seats"), entry, taxi(seats=(1, 2, 3, 4)))
        assert not enabled(full)
        held = TransitionStatuses.of(full, "Change shift").held_back
        assert held is not None and held.limit == "room" and held.place.place == "Seats"
        with pytest.raises(NotEnabledError) as refused:
            fire(full)
        assert refused.value.why.endswith("it has room for 0 and the firing needs 1")

        swapped = taxi(seats=(1, 2, 3))
        assert fire(rank(changing("remove Seats", "put Seats", "put Seats"), entry, swapped)).landed
        assert tokens(swapped, "Seats") == [2, 3, 7, 7]

        made: list[str] = []

        def puts_first(taxi: Net, driver: str) -> PassOn:
            for seat in (7, 8):
                NestedNets.put(taxi, "Seats", [seat])
                made.append(f"put {seat}")
            NestedNets.take(taxi, "Seats")
            return PassOn(taxi)

        unchanged = taxi(seats=(1, 2, 3))
        outcome = fire(rank(puts_first, entry, unchanged))
        assert made == ["put 7"], "the first put fits, the second does not"
        assert isinstance(outcome.error.__cause__, PlaceFullError) and not outcome.landed
        assert tokens(unchanged, "Seats") == [1, 2, 3]

    def test_an_arc_of_all_that_the_put_follows_takes_the_room_plus_the_least_removed(self):
        """Row 14. ``Seats`` holds 3 of 4 and its entry passes on the riders and
        removes at least 1: the arc of all takes 2, room 1 plus 1 removed."""
        handed: list[int] = []

        def board(taxi: Net, riders: list[int]) -> PassOn:
            handed.append(len(riders))
            NestedNets.take(taxi, "Seats")
            NestedNets.put(taxi, "Seats", [PassOn(rider) for rider in riders])
            return PassOn(taxi)

        the_taxi = taxi(seats=(1, 2, 3))
        net = NetOperations.build([
            Place("Rank", Net, [the_taxi], nested=True, stepping="passive"),
            Place("Queue", int, [10, 11, 12, 13, 14]),
            Transition(
                "Board", board, inline=True,
                inputs=[
                    Arcs.take("taxi", "Rank", reaches=[Arcs.reach("Seats", passes_on="riders", removes_at_least=1)]),
                    Arcs.take("riders", "Queue", list_of="all"),
                ],
                outputs=[Arcs.output("taxi", "Rank", passes_on="taxi")],
            ),
        ], exposed=True)
        assert fire(net, "Board").landed
        assert handed == [2]
        assert tokens(the_taxi, "Seats") == [2, 3, 10, 11] and tokens(net, "Queue") == [12, 13, 14]


class TestRefusedWhenTheNetIsBuilt:

    def test_a_most_of_0_for_what_is_put_is_refused_with_what_to_write(self):
        """Row 13, rule 3. The old way to say "only removes" goes."""
        with pytest.raises(ValidationError) as refused:
            Arcs.reach("Driver", at_most=0)
        assert (
            "the reach of 'Driver' has at_most=0; a most for what the transition function puts is 1 or more. For a "
            "function that puts nothing there and only removes, declare what it removes and no put: "
            "Arcs.reach('Driver', removes=n), or removes_at_least and removes_at_most"
        ) in str(refused.value)

    @pytest.mark.parametrize("make, words", [
        (lambda: Arcs.reach("Log", removes=1, removes_at_most=2), "declares both removes and a range of removals"),
        (lambda: Arcs.reach("Log", removes=1, removes_at_least=0), "declares both removes and a range of removals"),
        (lambda: Arcs.reach("Log", removes=0), "has removes=0; an exact removal is 1 or more"),
        (lambda: Arcs.reach("Log", removes_at_most=0), "has removes_at_most=0; a most is 1 or more"),
        (lambda: Arcs.reach("Log", removes_at_least=-1), "has removes_at_least=-1; a least is a number of tokens"),
        (lambda: Arcs.reach("Log", removes_at_least=3, removes_at_most=2),
         "has removes_at_least=3 above removes_at_most=2"),
        (lambda: Arcs.reach("Log", removes=Arcs.as_many_as("driver")),  # type: ignore[arg-type]
         "has removes=Arcs.as_many_as('driver'); a removal is a number or any, never as many as an arc took"),
        (lambda: Arcs.reach("Log", removes_at_most=Arcs.as_many_as("driver")),  # type: ignore[arg-type]
         "has removes_at_most=Arcs.as_many_as('driver'); a removal is a number or any"),
    ], ids=["exact and most", "exact and least", "exact 0", "most 0", "least below 0", "least above most",
            "exact follows an arc", "most follows an arc"])
    def test_a_removal_in_no_form_of_an_input_arc_is_refused(self, make, words):
        """Row 13, rule 4."""
        with pytest.raises(ValidationError, match=words.replace("(", r"\(").replace(")", r"\)")):
            make()


def drawn_net() -> Net:
    """The net of row 15: ``Driver`` puts 1 and removes 1, ``Log`` removes at most 2."""
    return rank(
        changing("remove Driver", "put Driver"),
        [Arcs.reach("Driver", count=1, removes=1), Arcs.reach("Log", removes_at_most=2)],
        taxi(),
    )


class TestTheDrawingAndTheWire:

    def test_cells_on_the_place_and_an_arrow_for_each_put_and_removal(self):
        """Row 15. ``Rank`` shows cells ``Driver`` and ``Log``; Driver's entry draws
        an arrow into its cell and one out of it, with no number; Log's one arrow
        out of its cell, with its number; no ``reaches`` words and no diamond."""
        net = drawn_net()
        node_attrs, edge_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, edge_attrs)
        rank_line = next(line for line in source.splitlines() if line.startswith("0 ["))
        assert 'label="{Rank\\n(Net)\\nnet: 1|{<reach0> Driver|<reach1> Log}}"' in rank_line
        assert "shape=Mrecord" in rank_line
        edges = [line for line in source.splitlines() if "->" in line]
        assert edges == [
            "0 -> 2 [color=black, penwidth=1];",
            "2 -> 0 [color=black, headport=reach0, penwidth=1];",
            "0 -> 2 [color=black, penwidth=1, tailport=reach0];",
            '0 -> 2 [color=black, penwidth=1, taillabel="0..2", tailport=reach1];',
            "1 -> 2 [color=black, penwidth=1];",
            '2 -> 0 [color=black, headlabel="passes on taxi", penwidth=1];',
        ]
        assert "reaches" not in source and "diamond" not in source

    def test_the_topology_tells_each_removal_and_an_entry_with_none_tells_none(self):
        """Row 16. Under the names of rule 2: an exact removal as ``removes``, a range
        as ``removes_at_least`` and ``removes_at_most``; an entry with no removal
        carries none of the three."""
        arcs = Topologies.of(drawn_net()).model_dump(exclude_none=True)["arcs"]
        assert arcs[0]["reaches"] == [
            {"place": "Driver", "count": 1, "removes": 1},
            {"place": "Log", "removes_at_least": 0, "removes_at_most": 2},
        ]
        assert Topologies.numbers(Arcs.reach("Seats", at_most=2)) == {"at_least": 0, "at_most": 2}
        assert Topologies.numbers(Arcs.reach("Log", removes_at_least=1)) == {
            "removes_at_least": 1, "removes_at_most": "any",
        }
