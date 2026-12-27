"""An arc that takes all tokens declares its limits, ``at_least`` and ``at_most``, each a whole number
or a net parameter: what one firing moves through it, how a net or a parameter that contradicts them is
refused, and how they are drawn (``rules/arcs.md`` 4 and 6)."""

import asyncio
import re
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, InputArc, LeftBehind, Net, NetJson, NetOperations, NestedNets, NotEnabledError, Parameter, PassOn,
    PetritypeError, Place, QuantitativePlace, Results, RunContext, Runner, SetParam, SubnetPlace, Transition,
    TransitionStatuses, petri_net,
)
from petritype.core.net_components import EnablingDegrees, NetCheck, NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry


def load(cases: list[int]) -> Results:
    return Results(vans=[PassOn(case) for case in cases])


def loading(
    *, cases: int = 8, van: Optional[int] = None, minimum: int = 0, params: Optional[dict] = None, limits: Optional[dict] = None,
    others: Any = (), function: Any = load, **declared: Any,
) -> Net:
    """``Load`` takes cases 1 to ``cases`` from ``Shelf`` along one arc of all with ``limits`` and
    passes them on into ``Vans``."""
    return NetOperations.build([
        Place("Shelf", int, list(range(1, cases + 1)), minimum=minimum), Place("Vans", int, capacity=van), Place("Doors", int, [1]),
        Transition(
            "Load", function, inline=True, inputs=[Arcs.take("cases", "Shelf", list_of="all", **(limits or {})), *others],
            outputs=[Arcs.output("vans", "Vans", passes_on="cases")], **declared,
        ),
    ], params=params, record_events=True)


async def fire(net: Net, name: str = "Load") -> tuple[list[int], list[int]]:
    """What stands on the shelf and in the vans once ``name`` has fired."""
    await NetOperations.fire(net, name)
    return standing(net)


def standing(net: Net) -> tuple[list[int], list[int]]:
    return list(net.place("Shelf").tokens), list(net.place("Vans").tokens)


def enabling(net: Net, name: str = "Load") -> tuple[bool, int]:
    found = TransitionStatuses.of(net, name).enabling
    return found.enabled, found.enabling_degree


# --- what may be declared ---


def test_an_arc_that_takes_all_declares_a_least_and_a_most_each_a_number_or_a_net_parameter():
    arc = Arcs.take("cases", "Shelf", list_of="all", at_least=2, at_most=5)
    assert (arc.at_least, arc.at_most) == (2, 5)
    arc = Arcs.take("cases", "Shelf", list_of="all", at_least=Parameter("few"), at_most=Parameter("load"))
    assert (arc.at_least, arc.at_most) == (Parameter("few"), Parameter("load"))


def test_by_default_the_least_is_0_and_there_is_no_most():
    arc = Arcs.take("cases", "Shelf", list_of="all")
    assert (arc.at_least, arc.at_most) == (0, None)
    assert Arcs.take("cases", "Shelf", list_of="all", at_most=5).at_least == 0


@pytest.mark.parametrize("make, words", [
    (lambda: Arcs.take("x", "In", at_most=5), "input arc 'x' on 'In' has at_most=5, which goes with "
     "list_of=\"all\": an arc that moves a fixed number of tokens always moves that many"),
    (lambda: Arcs.take("x", "In", list_of=3, at_most=3), "has at_most=3, which goes with list_of=\"all\": an arc that moves "
     "a fixed number of tokens always moves that many"),
    (lambda: Arcs.take("x", "In", list_of=3, at_least=Parameter("few")), "has at_least=Parameter('few'), which goes with "
     "list_of=\"all\""),
    (lambda: InputArc(name="x", place="In", does="read", list_of="all", at_most=3), "survey arc 'x' on 'In' has "
     "at_most=3; a survey arc reads every token its filter accepts that is left, so it declares no most"),
    (lambda: InputArc(name="x", place="In", does="read", list_of=2, at_most=3), "has at_most=3, which goes with "
     "list_of=\"all\""),
    (lambda: Arcs.read("x", "In", list_of="all", at_least=Parameter("few")),  # type: ignore[arg-type]
     "survey arc 'x' on 'In' has at_least=Parameter('few'); a survey arc's least is a whole number, and only an arc "
     "that takes all reads a limit from a net parameter"),
    (lambda: InputArc(name="x", place="In", does="inhibit", at_most=3), "inhibitor input arc 'x' on 'In' has "
     "at_most=3; an inhibitor arc moves nothing, so it has no most"),
    (lambda: InputArc(name="x", place="In", does="inhibit", at_least=Parameter("few")), "has at_least=Parameter('few'); an "
     "inhibitor arc has no least"),
    (lambda: Arcs.take("x", "In", list_of="all", at_most=0), "has at_most=0; a most is a number of tokens, 1 or more"),
    (lambda: Arcs.take("x", "In", list_of="all", at_most=-2), "has at_most=-2; a most is a number of tokens, 1 or more"),
    (lambda: Arcs.take("x", "In", list_of="all", at_least=6, at_most=5), "input arc 'x' on 'In' has at_least=6 "
     "above at_most=5, so nothing could ever move"),
    (lambda: Arcs.take("x", "In", list_of="all", at_most=True), "valid integer"),
    (lambda: Arcs.take("x", "In", list_of="all", at_most=2.0), "valid integer"),  # type: ignore[arg-type]
    (lambda: Arcs.take("x", "In", list_of="all", at_most="any"), "valid integer"),  # type: ignore[arg-type]
    (lambda: Arcs.take("x", "In", list_of="all", at_most=Parameter("")), "has at_most=Parameter(''); a net parameter's name "
     "is a string of one character or more"),
])
def test_what_an_arc_may_not_declare_is_refused_as_it_is_made(make, words):
    with pytest.raises(ValueError, match=re.escape(words)):
        make()


def test_an_arc_of_an_amount_still_declares_no_limits():
    def pour(**_: Any) -> None:
        return None

    with pytest.raises(ValueError, match=re.escape(
        "it declares at_least, at_most, and limits on an arc's amount are not built yet"
    )):
        NetOperations.build([
            QuantitativePlace("Vat", "real", 1.0),
            Transition("Pour", pour, inputs=[Arcs.take("syrup", "Vat", amount=0.5, at_least=1, at_most=2)]),
        ])
    with pytest.raises(ValueError, match=re.escape("it declares at_most, which goes with an arc that takes all tokens")):
        NetOperations.build([
            QuantitativePlace("Vat", "real", 1.0),
            Transition("Pour", pour, inputs=[InputArc(name="syrup", place="Vat", does="read", amount=0.5, at_most=2)]),
        ])


# --- what one firing moves ---


@pytest.mark.asyncio
async def test_at_most_is_the_most_one_firing_moves_and_what_is_beyond_it_stays_in_the_place():
    net = loading(limits={"at_most": 5})
    assert await fire(net) == ([6, 7, 8], [1, 2, 3, 4, 5]), "the oldest first"
    assert await fire(net) == ([], [1, 2, 3, 4, 5, 6, 7, 8]), "a most is no requirement"


@pytest.mark.asyncio
async def test_with_a_filter_the_oldest_it_accepts_are_taken():
    def even(case: int) -> bool:
        return case % 2 == 0

    net = loading(limits={"at_most": 2, "filter": Filters.function(even)})
    assert await fire(net) == ([1, 3, 5, 6, 7, 8], [2, 4])


@pytest.mark.asyncio
async def test_of_what_a_filter_over_all_returns_the_oldest_are_taken():
    def newest_four(cases: list[int]) -> list[int]:
        return cases[-4:]

    net = loading(limits={"at_most": 2, "filter": Filters.over_all(newest_four)})
    assert await fire(net) == ([1, 2, 3, 4, 7, 8], [5, 6])


@pytest.mark.asyncio
@pytest.mark.parametrize("cases, enabled", [(1, False), (2, True), (3, True)])
async def test_at_least_holds_the_transition_until_that_many_may_be_taken_beside_a_most(cases, enabled):
    net = loading(cases=cases, limits={"at_least": 2, "at_most": 2})
    assert enabling(net) == (enabled, int(enabled))
    if enabled:
        assert (await fire(net))[1] == [1, 2]


@pytest.mark.asyncio
async def test_a_limit_that_is_a_net_parameter_is_read_as_it_stands():
    net = loading(limits={"at_least": Parameter("few"), "at_most": Parameter("load")}, params={"few": 1, "load": 3})
    assert await fire(net) == ([4, 5, 6, 7, 8], [1, 2, 3])
    NetParams.set(net, "load", 1)
    assert (await fire(net))[0] == [5, 6, 7, 8]
    NetParams.set(net, "load", 9)
    NetParams.set(net, "few", 5)
    assert enabling(net) == (False, 0)
    NetParams.set(net, "few", 4)
    assert enabling(net) == (True, 1), "what the net keeps of the transition is worked out again"


@pytest.mark.asyncio
async def test_the_smallest_of_the_most_the_minimum_and_the_room_is_taken():
    assert await fire(loading(limits={"at_most": 5}, van=3)) == ([4, 5, 6, 7, 8], [1, 2, 3])
    assert await fire(loading(limits={"at_most": 5}, minimum=6)) == ([3, 4, 5, 6, 7, 8], [1, 2])
    assert await fire(loading(limits={"at_most": 2}, van=3, minimum=1)) == ([3, 4, 5, 6, 7, 8], [1, 2])


@pytest.mark.asyncio
async def test_what_a_place_s_limit_left_behind_is_told_and_what_the_arc_s_own_most_left_is_not():
    net = loading(limits={"at_most": 5})
    await fire(net)
    [launched] = [event for event in net.drain_events() if type(event).__name__ == "Launched"]
    assert launched.left_behind == ()
    net = loading(limits={"at_most": 5}, van=3)
    await fire(net)
    [launched] = [event for event in net.drain_events() if type(event).__name__ == "Launched"]
    assert launched.left_behind == (LeftBehind("cases", 2, "Vans", "room"),), "5 would have gone, and 3 did"


@pytest.mark.asyncio
async def test_a_survey_reads_what_is_beyond_the_most():
    seen = []

    def look(cases: list[int], rest: list[int]) -> Results:
        seen.append((cases, rest))
        return Results(vans=[PassOn(case) for case in cases])

    net = loading(cases=4, limits={"at_most": 3}, others=[Arcs.read("rest", "Shelf", list_of="all", at_least=1)], function=look)
    await fire(net)
    assert seen == [([1, 2, 3], [4])]
    assert enabling(net) == (False, 0), "the last case goes along the arc of all, and the survey needs one"


@pytest.mark.asyncio
async def test_a_survey_that_lacks_what_the_most_took_sends_the_search_back_to_an_arc_of_a_number():
    """The survey wants case 2. With 1 along ``one`` the arc of all takes 2; with 3 it takes 1."""
    def second(case: int) -> bool:
        return case == 2

    def look(cases: list[int], one: int, rest: list[int]) -> Results:
        assert (cases, one, rest) == ([1], 3, [2])
        return load(cases)

    net = loading(cases=3, limits={"at_most": 1}, others=[
        Arcs.take("one", "Shelf"), Arcs.read("rest", "Shelf", list_of="all", at_least=1, filter=Filters.function(second)),
    ], function=look)
    assert await fire(net) == ([2], [1])


@pytest.mark.asyncio
async def test_an_arc_of_a_number_beside_it_chooses_first():
    def with_one(cases: list[int], one: int) -> Results:
        return load(cases)

    net = loading(cases=5, limits={"at_most": 3}, others=[Arcs.take("one", "Shelf")], function=with_one)
    assert await fire(net) == ([5], [2, 3, 4])


@pytest.mark.asyncio
async def test_only_a_token_it_would_take_in_use_makes_it_wait():
    def nothing(case: int) -> None:
        return None

    def of(number: int) -> Any:
        def is_the_one(case: int) -> bool:
            return case == number
        return Filters.function(is_the_one)

    for number, free in ((3, True), (2, False)):
        net = NetOperations.build([
            Place("Shelf", int, [1, 2, 3]), Place("Vans", int),
            Transition("Look", nothing, inline=True, waits_for_launch=True, inputs=[Arcs.read("case", "Shelf", filter=of(number))]),
            Transition("Load", load, inline=True, inputs=[Arcs.take("cases", "Shelf", list_of="all", at_most=2)],
                       outputs=[Arcs.output("vans", "Vans", passes_on="cases")]),
        ])
        await NetOperations.fire(net, "Look")
        assert enabling(net) == (True, int(free)), f"case {number} is being read"


@pytest.mark.asyncio
async def test_an_arc_before_it_that_can_leave_it_an_older_token_in_place_of_one_in_use_is_tried_again():
    """Case 3 is being read. With case 1 along ``one`` the arc of all would take 2 and 3; with case
    3 passed over nothing older is left to it, so the search goes back: 4 along ``one`` leaves 1 and 2."""
    def nothing(case: int) -> None:
        return None

    def third(case: int) -> bool:
        return case == 3

    def with_one(cases: list[int], one: int) -> Results:
        return load(cases)

    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3, 4]), Place("Vans", int),
        Transition("Look", nothing, inline=True, waits_for_launch=True,
                   inputs=[Arcs.read("case", "Shelf", filter=Filters.function(third))]),
        Transition("Load", with_one, inline=True, inputs=[
            Arcs.take("one", "Shelf"), Arcs.take("cases", "Shelf", list_of="all", at_least=2, at_most=2),
        ], outputs=[Arcs.output("vans", "Vans", passes_on="cases")]),
    ])
    await NetOperations.fire(net, "Look")
    assert enabling(net) == (True, 1)
    assert await fire(net) == ([3], [1, 2])


@pytest.mark.asyncio
async def test_a_guard_is_asked_of_what_the_most_leaves():
    def four(cases: list[int]) -> bool:
        return len(cases) == 4

    assert enabling(loading(limits={"at_most": 4}, guard=Guards.function(four))) == (True, 1)
    assert enabling(loading(limits={"at_most": 5}, guard=Guards.function(four))) == (False, 0)


@pytest.mark.asyncio
async def test_the_enabling_degree_counts_firings_of_no_more_than_the_most():
    net = loading(limits={"at_least": 1, "at_most": 3}, auto_concurrency=9)
    assert enabling(net) == (True, 3), "3, 3 and 2"
    assert enabling(loading(limits={"at_least": 3, "at_most": 3}, auto_concurrency=9)) == (True, 2)


@pytest.mark.asyncio
async def test_a_run_moves_all_there_is_no_more_than_the_most_at_a_time():
    net = loading(limits={"at_least": 1, "at_most": 3})
    await Runner.run(RunContext(net=net))
    assert [len(event.tokens) for event in net.drain_events() if type(event).__name__ == "Launched"] == [3, 3, 2]


@pytest.mark.asyncio
async def test_the_arc_costs_no_more_library_calls_for_a_most_than_the_search_of_one_node():
    counts = []
    for limits in ({}, {"at_most": 5}):
        net = loading(limits=limits)
        await fire(net)
        with library_calls() as count:
            enabling(net)
        counts.append(count.calls)
    assert counts[1] <= counts[0] + 8


# --- a net and a parameter that contradict the limits ---


TWO = {"at_least": Parameter("few"), "at_most": Parameter("load")}


@pytest.mark.parametrize("limits, params, words", [
    (TWO, {"few": 1}, "input arc 'cases' of transition 'Load' reads its at_most from parameter 'load', which is no "
     "parameter of the net"),
    (TWO, {}, "input arc 'cases' of transition 'Load' reads its at_least from parameter 'few', which is no parameter of the "
     "net; also, input arc 'cases' of transition 'Load' reads its at_most from parameter 'load', which is no parameter of "
     "the net"),
    (TWO, {"few": -1, "load": 0}, "input arc 'cases' of transition 'Load' reads its at_least from parameter 'few', which "
     "holds -1; an at_least is a whole number, 0 or more; also, input arc 'cases' of transition 'Load' reads its at_most from "
     "parameter 'load', which holds 0; an at_most is a whole number, 1 or more"),
    (TWO, {"few": 1, "load": True}, "which holds true; an at_most is a whole number, 1 or more"),
    (TWO, {"few": 1, "load": 2.5}, "which holds 2.5; an at_most is a whole number, 1 or more"),
    (TWO, {"few": 3, "load": 2}, "input arc 'cases' of transition 'Load' has an at_least of 3 above its at_most of 2, so "
     "nothing could ever move"),
    ({"at_least": 3, "at_most": Parameter("load")}, {"load": 2}, "has an at_least of 3 above its at_most of 2"),
])
def test_a_net_whose_limits_cannot_be_is_refused_when_it_is_built(limits, params, words):
    with pytest.raises(ValueError, match=re.escape(words)):
        loading(limits=limits, params=params)


def test_setting_a_parameter_that_would_put_a_least_above_a_most_is_refused_and_changes_nothing():
    net = loading(limits=TWO, params={"few": 2, "load": 5})
    with pytest.raises(PetritypeError) as refused:
        NetParams.set(net, "load", 1)
    assert isinstance(refused.value, ValueError)
    assert str(refused.value) == (
        "setting parameter 'load' is refused: input arc 'cases' of transition 'Load' has an at_least of 2 above its at_most "
        "of 1, so nothing could ever move"
    )
    assert net.params["load"] == 5 and refused.value.parameter == "load"
    NetParams.set(net, "load", 2)
    assert net.params["load"] == 2


def test_every_reason_a_parameter_is_refused_for_is_told():
    def both(a: list[int], b: list[int], c: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("A", int), Place("B", int), Place("C", int),
        Transition("T", both, inputs=[
            Arcs.take("a", "A", list_of="all", at_least=3, at_most=Parameter("n")),
            Arcs.take("b", "B", list_of="all", at_least=2, at_most=Parameter("n")),
            Arcs.take("c", "C", list_of="all", at_most=9),
        ]),
    ], params={"n": 5})
    with pytest.raises(PetritypeError) as refused:
        NetParams.set(net, "n", 1)
    assert "input arc 'a' of transition 'T' has an at_least of 3 above its at_most of 1" in str(refused.value)
    assert "input arc 'b' of transition 'T' has an at_least of 2 above its at_most of 1" in str(refused.value)
    assert len(refused.value.also) == 1 and net.params["n"] == 5
    with pytest.raises(PetritypeError, match=re.escape("which holds 0; an at_most is a whole number, 1 or more")):
        NetParams.set(net, "n", 0)


@pytest.mark.asyncio
async def test_a_command_and_a_net_inside_are_refused_alike():
    net = loading(limits=TWO, params={"few": 2, "load": 5})
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(SetParam("load", 1))
    with pytest.raises(PetritypeError, match="above its at_most of 1"):
        await Runner.run(ctx)
    assert net.params["load"] == 5
    inner = loading(limits=TWO, params={"few": 2, "load": 5})
    outer = NetOperations.build([SubnetPlace("Depot", inner)])
    with pytest.raises(PetritypeError, match="above its at_most of 1"):
        NestedNets.set_param(outer.subnet("Depot"), "load", 1)


def test_a_load_is_judged_by_all_its_parameters_together():
    limits = {"at_least": Parameter("few"), "at_most": Parameter("load")}
    net, other = (loading(limits=limits, params={"few": 2, "load": 3}) for _ in range(2))
    NetParams.set(other, "load", 9)
    NetParams.set(other, "few", 7)
    saved = NetJson.save(other)
    NetJson.load_into(net, saved)
    assert dict(net.params) == {"few": 7, "load": 9}
    saved["params"]["load"] = 6
    with pytest.raises(PetritypeError, match="has an at_least of 7 above its at_most of 6"):
        NetJson.load_into(net, saved)
    assert dict(net.params) == {"few": 7, "load": 9}
    saved["params"].update(few="seven", load=6)
    with pytest.raises(PetritypeError) as refused:
        NetJson.load_into(net, saved)
    assert "few" in str(refused.value) and refused.value.also == (), "its kind alone is told"


@pytest.mark.asyncio
async def test_a_limit_that_is_a_parameter_is_not_judged_against_a_capacity_when_the_net_is_built():
    """A capacity below a fixed least could never be met; a parameter may be set to one that can."""
    with pytest.raises(ValueError, match="could never be enabled"):
        loading(limits={"at_least": 4}, van=3)
    net = loading(limits={"at_least": Parameter("few")}, params={"few": 4}, van=3)
    assert enabling(net) == (False, 0)
    with pytest.raises(NotEnabledError, match="no room in place 'Vans': it has room for 3 and the firing needs 4"):
        await NetOperations.fire(net, "Load")
    NetParams.set(net, "few", 3)
    assert enabling(net) == (True, 1)


def test_the_room_beside_another_arc_follows_the_parameter_that_is_its_least():
    """``Vans`` has room for 4. The arc of all ``spares`` counts there at its least, a parameter."""
    def both(cases: list[int], spares: list[int]) -> Results:
        return Results(vans=[PassOn(case) for case in cases], more=[PassOn(spare) for spare in spares])

    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3, 4, 5]), Place("Spares", int, [6, 7, 8]), Place("Vans", int, capacity=4),
        Transition("Load", both, inline=True, binding_function=BindingFunctions.as_much_as_fits("cases"), inputs=[
            Arcs.take("cases", "Shelf", list_of="all"), Arcs.take("spares", "Spares", list_of="all", at_least=Parameter("few")),
        ], outputs=[Arcs.output("vans", "Vans", passes_on="cases"), Arcs.output("more", "Vans", passes_on="spares")]),
    ], params={"few": 1})
    def taken() -> list[int]:
        binding, _launchable = EnablingDegrees.oldest(net, net.transition_named("Load"))
        assert binding is not None
        return [len(item.indices) for item in binding.incoming]

    assert taken() == [3, 1]
    NetParams.set(net, "few", 3)
    assert taken() == [1, 3]


# --- its name, the checks that read it, its drawing ---


def test_reset_arc_names_only_an_arc_that_takes_all_and_declares_no_most():
    assert NetCheck.arc_words(Arcs.take("cases", "Shelf", list_of="all", at_least=2)) == "reset arc 'cases'"
    assert NetCheck.arc_words(Arcs.take("cases", "Shelf", list_of="all", at_most=2)) == "input arc 'cases'"


def test_two_arcs_that_take_all_on_one_place_are_still_refused_where_one_has_a_most():
    def two(cases: list[int], others: list[int]) -> Results:
        return load(cases)

    with pytest.raises(ValueError, match=re.escape(
        "transition 'Load' has input arc 'cases' and reset arc 'others' on 'Shelf'; of one transition on one place at most "
        "one arc takes all and one reads all, since each is given all its filter accepts that the arcs before it left, up to its "
        "at_most. Join"
    )):
        loading(limits={"at_most": 2}, others=[Arcs.take("others", "Shelf", list_of="all")], function=two)


def test_two_arcs_left_to_the_default_that_share_a_room_are_named_for_what_they_are():
    def both(cases: list[int], spares: list[int]) -> Results:
        return Results(vans=[PassOn(case) for case in cases], more=[PassOn(spare) for spare in spares])

    with pytest.raises(ValueError, match=re.escape(
        "transition 'Load' leaves input arc 'cases' and reset arc 'spares' to the default, and output arcs into"
    )):
        NetOperations.build([
            Place("Shelf", int), Place("Spares", int), Place("Vans", int, capacity=4),
            Transition("Load", both, inputs=[
                Arcs.take("cases", "Shelf", list_of="all", at_most=2), Arcs.take("spares", "Spares", list_of="all"),
            ], outputs=[Arcs.output("vans", "Vans", passes_on="cases"), Arcs.output("more", "Vans", passes_on="spares")]),
        ])


@pytest.mark.parametrize("few, a_source", [(0, True), (1, False)])
def test_a_least_that_is_a_parameter_counts_as_it_stands_where_the_net_is_asked_whether_it_ends(few, a_source):
    net = loading(limits={"at_least": Parameter("few")}, params={"few": few})
    [arc] = net.transitions[0].inputs
    assert NetCheck.requires_presence(arc, net.params) is not a_source
    assert not NetCheck.requires_presence(arc), "it may be 0"
    if a_source:
        with pytest.raises(ValueError, match="Source transitions"):
            NetCheck.assert_no_source_transitions(net)
    else:
        NetCheck.assert_no_source_transitions(net)


def test_an_argument_that_is_no_list_is_told_how_many_the_arc_hands():
    def one(cases: int) -> Results:
        return Results(vans=[])

    with pytest.raises(TypeError, match=re.escape("every token of the place, up to 5, possibly none")):
        loading(limits={"at_most": 5}, function=one)


@pytest.mark.parametrize("limits, square, written", [
    ({}, "obox", None), ({"at_least": 1}, "box", None), ({"at_least": 2}, "box", "2"),
    ({"at_most": 5}, "obox", "0..5"), ({"at_least": 1, "at_most": 5}, "box", "1..5"),
    ({"at_least": 2, "at_most": 5}, "box", "2..5"),
    ({"at_most": Parameter("load")}, "obox", '"0..<load>"'), ({"at_least": Parameter("few")}, "box", '"<few>"'),
    ({"at_least": Parameter("few"), "at_most": 5}, "box", '"<few>..5"'),
])
def test_the_limits_are_drawn_on_the_arc(limits, square, written):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks

    arc = Arcs.take("cases", "Shelf", list_of="all", **limits)
    drawn = ArcMarks.of(arc)
    assert (drawn["dir"], drawn["arrowtail"], drawn.get("taillabel")) == ("both", square, written)
    above = ArcMarks.of(arc, chosen=True)["taillabel"].strip('"')
    assert above == ("chosen" if written is None else "chosen\\n" + written.strip('"'))


# --- on the wire ---


async def answered(owner: Owner, method: str, params: dict) -> list[dict]:
    return (await owner.handle({"id": "1", "method": method, "params": params})).lines


@pytest.mark.asyncio
async def test_the_wire_carries_the_limits_and_what_holds_a_transition_back_and_refuses_a_parameter_that_breaks_them():
    def every(cases: Candidates[int]) -> dict[str, list[int]]:
        return {"cases": list(cases)}

    @petri_net(name="loading")
    def factory(few: int = 2, load: int = 5) -> Net:
        return loading(limits=TWO, params={"few": few, "load": load}, binding_function=BindingFunctions.function(every))

    owner = Owner(Registry.from_factories([factory]))
    await answered(owner, "load", {"net": "loading", "threads": 1})
    [state] = [line["result"] for line in await answered(owner, "get_state", {}) if "result" in line]
    [arc] = [each for each in state["topology"]["arcs"] if each["name"] == "cases"]
    assert (arc["at_least"], arc["at_most"]) == ({"parameter": "few"}, {"parameter": "load"})
    assert state["transitions"]["Load"]["held_back"] == {"limit": "at_most", "arc": "cases", "place": "Shelf"}
    [fired] = [line["error"] for line in await answered(owner, "fire", {"transition": "Load"}) if "error" in line]
    assert (fired["code"], "input arc 'cases' takes at most 5: the firing would take 8" in fired["message"]) == ("not_enabled", True)
    [refused] = [line["error"] for line in await answered(owner, "set_param", {"param": "load", "value": 1}) if "error" in line]
    assert refused["code"] == "invalid_params"
    assert "has an at_least of 2 above its at_most of 1, so nothing could ever move" in refused["message"]
    lines = await answered(owner, "set_param", {"param": "load", "value": 8})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Load"]["enabling_degree"] == 1
