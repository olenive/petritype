"""What a refusal says in words a program reads as fields, under the names the wire uses where it
tells the same (PROTOCOL.md 5.2 and 6.3), and what does not exist or cannot be asked is refused by an
error of the library's own, which is still the plain class it was (rules/in-python.md 26)."""

import datetime
import threading
from typing import Any

import pytest

from petritype import (
    AmountBeingReadError, Arcs, BeforeNowError, BindingFunctions, BuiltOtherwiseError, CarriedPlace, CarrierBusyError, Clock, Filters,
    HeldBack, Key, Net, NetJson, NetOperations, NestedNets, NoTemplateNamedError, NotDueError, NotEnabledError,
    NotReservedError, NotSerializableError, NothingDueError, OutrankedError, Outranker, ParamBreaksLimitsError, Parameter,
    PathStep, PetritypeError, Place, Port, QuantitativePlace, RunContext, Runner, SubnetPlace, Templates, Timings, Transition, TransitionStatuses, UnfitAmountError, UnknownPlaceError, WithinToleranceError,
)
from petritype.core.net_components import NetParams
from petritype.core.outside_writes import OutsideWrites

NINE = datetime.datetime(2026, 12, 29, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)


def nothing(**_tokens: Any) -> None:
    return None


def every(xs: list[Any]) -> Any:
    return None


def work(name: str = "Work", inputs: Any = (), outputs: Any = (), function: Any = nothing, **declared: Any) -> Transition:
    return Transition(name, function, inputs=list(inputs), outputs=list(outputs), **{"inline": True, **declared})


async def refused(net: Net, name: str = "Work", call: Any = NetOperations.fire) -> Any:
    with pytest.raises(PetritypeError) as error:
        await call(net, name)
    return error.value


def reasons(error: NotEnabledError) -> tuple:
    return error.switched_on, error.firing, error.auto_concurrency, error.held_back, error.waiting_for_work_inside


# --- a refused fire ---


@pytest.mark.asyncio
@pytest.mark.parametrize("nodes, held_back", [
    ([Place("In", str, ["a", "b", "c"], minimum=2), work(inputs=[Arcs.take("xs", "In", list_of=2)], function=every)],
     HeldBack(limit="minimum", arc="xs", place="In", asked=2, had=1)),
    ([Place("In", str, ["a"], minimum=3), work(inputs=[Arcs.take("x", "In")])],
     HeldBack(limit="minimum", arc="x", place="In", asked=1, had=0)),
    ([Place("Out", str, ["o"], capacity=3), work(outputs=[Arcs.output("y", "Out", count=3)], function=lambda: [])],
     HeldBack(limit="room", arc="y", place="Out", asked=3, had=2)),
    ([QuantitativePlace("Vat", "whole", 5, minimum=2), work(inputs=[Arcs.take("v", "Vat", amount=4)])],
     HeldBack(limit="minimum", arc="v", place="Vat", asked=4, had=3)),
    ([QuantitativePlace("Vat", "whole", 5, capacity=10), work(outputs=[Arcs.output("v", "Vat", amount=6)])],
     HeldBack(limit="room", arc="v", place="Vat", asked=6, had=5)),
], ids=["a minimum", "below its minimum", "room", "an amount's minimum", "an amount's room"])
async def test_a_limit_that_holds_a_fire_back_is_told_with_its_arc_its_place_and_its_figures(nodes, held_back):
    net = NetOperations.build(nodes)
    error = await refused(net)
    assert reasons(error) == (True, None, None, held_back, None)
    assert TransitionStatuses.of(net, "Work").held_back == held_back, "the status gives the same value"


@pytest.mark.asyncio
async def test_room_in_a_net_a_token_carries_is_told_so():
    unit = NetOperations.build([Place("Orders", str, ["old"], capacity=1)], exposed=True)
    net = NetOperations.build([
        Place("Field", Net, [unit], nested=True), Place("Home", Net, nested=True),
        work(inputs=[Arcs.take("u", "Field", reaches=[Arcs.reach("Orders", count=1)])],
             outputs=[Arcs.output("back", "Home", passes_on="u")], function=lambda u: None),
    ])
    held_back = (await refused(net)).held_back
    assert held_back == HeldBack(
        limit="room", arc="u", place=CarriedPlace((PathStep("Field", 1, ""),), "Orders"), asked=1, had=0,
    ) == TransitionStatuses.of(net, "Work").held_back


@pytest.mark.asyncio
async def test_every_further_reason_a_take_does_not_fit_is_told():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5, minimum=3),
        work(inputs=[Arcs.take("v", "Vat", amount=3)]),
        work("Look", inputs=[Arcs.read("n", "Vat", amount=4)], waits_for_launch=True),
    ])
    await NetOperations.fire(net, "Look")
    others = HeldBack(limit="read", arc="v", place="Vat", asked=3, had=1)
    assert (await refused(net)).held_back == HeldBack(limit="minimum", arc="v", place="Vat", asked=3, had=2, also=(others,))


@pytest.mark.asyncio
async def test_a_switch_an_auto_concurrency_and_no_binding_are_told_apart():
    net = NetOperations.build([Place("In", str, ["a", "b"]), work(inputs=[Arcs.take("x", "In")], waits_for_launch=True)])
    kept = await NetOperations.fire(net, "Work")
    assert kept is not None
    assert reasons(await refused(net)) == (True, None, 1, None, None)
    NetOperations.switch_off(net, "Work")
    assert reasons(await refused(net)) == (False, None, None, None, None)
    assert reasons(await refused(net, call=NetOperations.launch)) == (False, kept.id, None, None, None)
    empty = NetOperations.build([Place("In", str), work(inputs=[Arcs.take("x", "In")])])
    assert reasons(await refused(empty)) == (True, None, None, None, None)


@pytest.mark.asyncio
async def test_a_carrier_that_is_busy_tells_the_firing_inside():
    inner = NetOperations.build([
        Place("In", int, [1]), work("Load", inputs=[Arcs.take("x", "In")], waits_for_launch=True, inline=False,
                                    function=lambda x: None),
    ], exposed=True)
    net = NetOperations.build([
        Place("Bay", Net, [inner], nested=True, stepping="passive"),
        work("Scrap", inputs=[Arcs.take("u", "Bay")], function=lambda u: None),
    ])
    reserved = await NetOperations.fire(inner, "Load")
    assert reserved is not None
    held = await refused(net, "Scrap")
    assert isinstance(held, CarrierBusyError) and (held.holder, held.firing, held.reserved) == ("Load", reserved.id, True)


@pytest.mark.asyncio
async def test_what_outranks_a_transition_is_told_with_its_priority_and_its_firing_in_flight():
    gate = threading.Event()
    net = NetOperations.build([
        Place("In", str, ["a"]), Place("Other", str, ["b"]), work(inputs=[Arcs.take("x", "In")]),
        work("High", inputs=[Arcs.take("x", "Other")], priority=2, inline=False, function=lambda x: gate.wait(30) and None),
    ])
    try:
        error = await refused(net)
        assert isinstance(error, OutrankedError) and error.outranked_by == Outranker(transition="High", priority=2)
        high = await NetOperations.fire(net, "High")
        assert high is not None
        error = await refused(net)
        assert error.outranked_by == Outranker(transition="High", priority=2, firing=high.id)
        assert error.outranked_by == TransitionStatuses.of(net, "Work").outranked_by
    finally:
        gate.set()
    await NetOperations.wait(net, [high])


@pytest.mark.asyncio
async def test_not_due_tells_the_clock_s_reading():
    net = NetOperations.build([
        Place("In", str, ["a"]), work(inputs=[Arcs.take("x", "In")], timing=Timings.after(5 * SECOND)),
    ], clock=Clock.simulated(NINE))
    NetOperations.advance(net, by=2 * SECOND)
    error = await refused(net)
    assert isinstance(error, NotDueError) and (error.due, error.now) == (NINE + 5 * SECOND, NINE + 2 * SECOND)


@pytest.mark.asyncio
async def test_an_amount_being_read_tells_the_arc_that_waits_and_the_words():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), work(inputs=[Arcs.take("v", "Vat", amount=2)]),
        work("Look", inputs=[Arcs.read("n", "Vat", amount=4)], waits_for_launch=True),
    ], exposed=True)
    await NetOperations.fire(net, "Look")
    error = await refused(net)
    assert isinstance(error, AmountBeingReadError) and error.arc == "v" and str(error).endswith(error.why)
    with pytest.raises(AmountBeingReadError) as write:
        NestedNets.remove_amount(net, "Vat", 2)
    assert write.value.arc is None and str(write.value).endswith(write.value.why)


@pytest.mark.asyncio
async def test_a_launch_of_a_firing_between_tries_tells_when_its_next_is_due():
    def fails(x: str) -> None:
        raise ValueError("no")

    net = NetOperations.build([
        Place("In", str, ["a"]),
        work(inputs=[Arcs.take("x", "In")], function=fails, tries=2, wait_between_tries=Timings.after(5 * SECOND)),
    ], clock=Clock.simulated(NINE))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None and firing.between_tries
    with pytest.raises(NotReservedError) as error:
        await NetOperations.launch(net, firing=firing.id)
    assert error.value.next_try_at == NINE + 5 * SECOND


def test_an_unfit_amount_and_one_within_the_tolerance_tell_why():
    net = NetOperations.build([QuantitativePlace("Vat", "real", 5.0, absolute_tolerance=0.1)], exposed=True)
    for amount, kind in ((-1.0, UnfitAmountError), (0.05, WithinToleranceError)):
        with pytest.raises(kind) as error:
            NestedNets.add_amount(net, "Vat", amount)
        assert str(error.value) == f"adding an amount at place 'Vat' is refused: {error.value.why}"


# --- an error of the library's own ---


class Odd:
    pass


def shed(load: int = 4) -> Net:
    return NetOperations.build([Place("Slots", int)], params={"load": 4}, template="Shed of 4")


def raised(act: Any) -> PetritypeError:
    with pytest.raises(PetritypeError) as error:
        act()
    return error.value


@pytest.mark.parametrize("place", ["Attic", Port("In", "hatch")])
def test_a_place_the_net_lacks(place):
    net = NetOperations.build([Place("In", int, [1]), QuantitativePlace("Vat", "whole")])
    for act in (
        lambda: net.place(place), lambda: NestedNets.put(net, place, [1]), lambda: NestedNets.take(net, place),
        lambda: NestedNets.add_amount(net, place, 1),
    ):
        error = raised(act)
        assert isinstance(error, UnknownPlaceError) and isinstance(error, KeyError) and error.place == place
        assert str(error) == error.args[0] == f"the net has no place {place!r}"
    assert net.place("In").tokens == [1]


def test_an_instant_before_the_clock_s_reading():
    net = NetOperations.build([Place("In", int)], clock=Clock.simulated(NINE))
    before = NINE - SECOND
    error = raised(lambda: NetOperations.advance(net, to=before))
    assert isinstance(error, BeforeNowError) and isinstance(error, ValueError)
    assert (error.to, error.until, error.now) == (before, None, NINE)
    assert str(error) == (
        "advancing the clock to 2026-12-29T08:59:59.000Z is refused: the clock reads 2026-12-29T09:00:00.000Z, and a clock "
        "never goes back"
    )


@pytest.mark.asyncio
async def test_a_run_until_an_instant_before_the_clock_s_reading():
    net = NetOperations.build([Place("In", int)], clock=Clock.simulated(NINE))
    with pytest.raises(BeforeNowError) as error:
        await Runner.run(RunContext(net=net), until=NINE - SECOND)
    assert (error.value.to, error.value.until, error.value.now) == (None, NINE - SECOND, NINE)
    assert str(error.value) == (
        "a run until 2026-12-29T08:59:59.000Z is refused: the net's clock reads 2026-12-29T09:00:00.000Z, and a clock never "
        "goes back"
    )


def test_an_advance_with_nothing_due():
    net = NetOperations.build([Place("In", int)], clock=Clock.simulated(NINE))
    error = raised(lambda: NetOperations.advance(net))
    assert isinstance(error, NothingDueError) and isinstance(error, ValueError)
    assert str(error) == "advancing the clock to the next time anything is due is refused: nothing is due"


def test_a_save_of_a_place_whose_tokens_have_no_json_form():
    net = NetOperations.build([Place("Odd", Odd, [Odd()]), Place("Odder", Odd)], template="Yard")
    error = raised(lambda: NetJson.save(net))
    assert isinstance(error, NotSerializableError) and isinstance(error, TypeError)
    assert (error.place, error.type) == ("Odd", Odd)
    assert str(error) == "; also, ".join(
        f"place {name!r} ({Odd}) has no JSON form, so the marking cannot be saved" for name in ("Odd", "Odder")
    )


@pytest.mark.parametrize("form", [5, {"marking": {}}])
def test_a_saved_form_that_names_no_template(form):
    error = raised(lambda: NetJson.restore(form))
    assert isinstance(error, NoTemplateNamedError) and isinstance(error, LookupError)
    assert str(error) == (
        "a saved net names the template that rebuilds it, and this one names none: build the net and load the saved form into it"
    )


def test_a_form_of_a_net_built_otherwise():
    Templates.register("Shed of 4", shed)
    try:
        form = NetJson.save(shed())
        form["built_with"] = {"load": 3}
        error = raised(lambda: NetJson.restore(form))
        assert isinstance(error, BuiltOtherwiseError) and isinstance(error, ValueError)
        assert str(error) == "the saved net was built with another value of parameter 'load' than this net"
        with pytest.raises(ValueError) as other:
            NetJson.load_into(shed(), {**form, "template": "Barn"})
        assert type(other.value) is ValueError, "saved from another template: no name is agreed for that"
    finally:
        Templates.forget("Shed of 4")


def test_of_two_subnets_the_first_told_says_what_the_refusal_is():
    def yard() -> Net:
        return NetOperations.build([SubnetPlace("One", shed()), SubnetPlace("Two", shed())], template="Yard")

    Templates.register("Shed of 4", shed)
    try:
        otherwise = {**NetJson.save(shed()), "built_with": {"load": 3}}
        elsewhere = {**NetJson.save(shed()), "template": "Barn"}
        for first, second, kind in ((otherwise, elsewhere, BuiltOtherwiseError), (elsewhere, otherwise, ValueError)):
            form = NetJson.save(yard())
            form["marking"] = {"One": [first], "Two": [second]}
            with pytest.raises(ValueError) as refused:
                NetJson.load_into(yard(), form)
            assert type(refused.value) is kind and "'load'" in str(refused.value) and "'Barn'" in str(refused.value)
    finally:
        Templates.forget("Shed of 4")


# --- a parameter that contradicts an arc's limits ---


def hauling(**params: int) -> Net:
    few, load = Parameter("few"), Parameter("load")
    return NetOperations.build([
        Place("Slots", int, [1]),
        work("Haul", inputs=[Arcs.take("xs", "Slots", list_of="all", at_least=few, at_most=load)], function=every),
    ], params={"few": 1, "load": 4, **params})


@pytest.mark.parametrize("name, value, limit, at_least, at_most", [
    ("load", 0, "at_most", 1, 0), ("few", 9, "at_least", 9, 4), ("few", -1, "at_least", -1, 4),
])
def test_a_parameter_that_contradicts_an_arc_s_limits_tells_the_arc_the_limit_and_the_figures(name, value, limit, at_least, at_most):
    net = hauling()
    error = raised(lambda: NetParams.set(net, name, value))
    assert isinstance(error, ParamBreaksLimitsError) and isinstance(error, ValueError)
    assert (error.parameter, error.transition, error.arc, error.limit) == (name, "Haul", "xs", limit)
    assert (error.at_least, error.at_most) == (at_least, at_most)
    assert str(error) == f"setting parameter {name!r} is refused: {error.why}"
    assert dict(net.params) == {"few": 1, "load": 4}


def test_one_parameter_read_as_both_limits_tells_the_one_at_fault():
    both = Parameter("n")
    net = NetOperations.build([
        Place("Slots", int), work(
            inputs=[Arcs.take("xs", "Slots", list_of="all", at_least=both, at_most=both)], function=every,
        ),
    ], params={"n": 2})
    error = raised(lambda: NetParams.set(net, "n", 0))
    assert isinstance(error, ParamBreaksLimitsError) and (error.limit, error.at_least, error.at_most) == ("at_most", 0, 0)


def test_a_most_below_what_an_output_arc_that_follows_asks_for_is_of_the_arc_that_reads_it():
    net = NetOperations.build([
        Place("In", int), Place("Out", int),
        work(inputs=[Arcs.take("xs", "In", list_of="all", at_most=Parameter("load"))],
             outputs=[Arcs.output("ys", "Out", passes_on="xs", at_least=3, at_most="any")], function=every),
    ], params={"load": 4})
    error = raised(lambda: NetParams.set(net, "load", 2))
    assert isinstance(error, ParamBreaksLimitsError)
    assert (error.arc, error.limit, error.at_most) == ("xs", "at_most", 2) and "output arc 'ys'" in error.why


def test_an_arc_of_an_amount_and_two_arcs_that_share_one():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole"),
        work(inputs=[Arcs.take("v", "Vat", amount="pour", at_least=Parameter("few"))],
             outputs=[Arcs.output("t", "Tank", amount="pour", at_most=Parameter("load"))],
             binding_function=BindingFunctions.as_much_as_fits("pour")),
    ], params={"few": 1, "load": 4})
    alone = raised(lambda: NetParams.set(net, "few", -1))
    assert isinstance(alone, ParamBreaksLimitsError)
    assert (alone.arc, alone.limit, alone.at_least, alone.at_most) == ("v", "at_least", -1, None)
    shared = raised(lambda: NetParams.set(net, "load", 0))
    assert isinstance(shared, ParamBreaksLimitsError) and (shared.arc, shared.limit, shared.at_most) == ("t", "at_most", 0)
    crossed = raised(lambda: NetParams.set(net, "few", 9))
    assert isinstance(crossed, ParamBreaksLimitsError)
    assert (crossed.arc, crossed.limit, crossed.at_least, crossed.at_most) == ("v", "at_least", 9, None)
    assert "'t'" in crossed.why and "'v'" in crossed.why


def test_of_several_parameters_set_together_the_one_at_fault_is_told():
    few, load, top = Parameter("few"), Parameter("load"), Parameter("top")
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole"),
        work(inputs=[Arcs.take("v", "Vat", amount="pour", at_least=few, at_most=load)],
             outputs=[Arcs.output("t", "Tank", amount="pour", at_most=top)],
             binding_function=BindingFunctions.as_much_as_fits("pour")),
    ], params={"few": 1, "load": 4, "top": 4})
    [alone] = NetParams.unfit_for_arcs(net, {"few": 1, "load": -1, "top": 4}, "a load")
    assert isinstance(alone, ParamBreaksLimitsError)
    assert (alone.parameter, alone.arc, alone.limit, alone.at_most) == ("load", "v", "at_most", -1)
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole"),
        work(inputs=[Arcs.take("v", "Vat", amount="pour", at_least=3, at_most=load)],
             outputs=[Arcs.output("t", "Tank", amount="pour", at_most=top)],
             binding_function=BindingFunctions.as_much_as_fits("pour")),
    ], params={"load": 4, "top": 4})
    [shared] = NetParams.unfit_for_arcs(net, {"load": 4, "top": 2}, "a load")
    assert isinstance(shared, ParamBreaksLimitsError)
    assert (shared.parameter, shared.arc, shared.limit, shared.at_most) == ("top", "t", "at_most", 2)


def test_what_a_parameter_contradicts_of_an_arc_is_one_kind_of_which_three_are_told():
    net = NetOperations.build([
        Place("Slots", float, keys={"size": Key(float, kind=float)}),
        *(work(name, inputs=[Arcs.take("xs", "Slots", list_of="all", at_most=Parameter("load"))], function=every)
          for name in ("A", "B")),
        *(work(name, inputs=[Arcs.take("x", "Slots", filter=Filters.greater_than("size", Parameter("size")))])
          for name in ("C", "D")),
    ], params={"load": 4, "size": 1})
    found = NetParams.unfit_for_arcs(net, {"load": 0, "size": 10**400}, "a load")
    assert [type(each) is ParamBreaksLimitsError for each in found] == [True, True, False, False]
    said = str(OutsideWrites.refusal(net, found))
    assert said.count("; also, ") == 2 and said.endswith(", and 1 more")
