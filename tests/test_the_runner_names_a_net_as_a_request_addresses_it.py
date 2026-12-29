"""What the runner writes for people names a net as a request addresses it (PROTOCOL.md
§3): the loaded net by the name ``load`` gave it, a net inside it by its template and
nested id, ``net 'Worker' (nested_id 3)``, or by its nested id alone where no template
built it, ``the net with nested_id 3``, and a net that is not loaded as one; never by
the library's label, ``net '#3'``. That holds for what a net waits for (``waiting``'s
``words``), a refusal, and the text of a ``failed``. The library's own sentences, for a
program that holds the net, keep the label. No test sleeps: a transition function waits
at a gate the test opens."""

import asyncio
from typing import Any, Optional

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BelowMinimumError, CarrierBusyError, ControlSpec, Extend, HeldByFiringError, NestedNets, Net, NetOperations, PassOn,
    Place, Port, Remove, SubnetPlace, TokensBeingReadError, Transition, petri_net,
)
from petritype.core.net_components import NotEnabledError, _Refusals
from petritype.runner.translate import NetNames
from tests.test_a_place_has_limits import a_depot, fails
from tests.test_a_reach_states_what_it_removes import SWAP, changing, rank, taxi
from tests.test_a_reach_states_what_it_removes import fire as removal_fire
from tests.test_a_transition_function_s_reach_into_a_carried_net import depot, garage, putting
from tests.test_a_transition_function_s_reach_into_a_carried_net import fire as reach_fire
from tests.test_a_transition_function_s_writes_meet_the_minimum_as_the_firing_lands import depot as minimum_depot
from tests.test_a_transition_function_s_writes_meet_the_minimum_as_the_firing_lands import shift, truck
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import STILL, loaded
from tests.test_the_wire_tells_what_a_net_waits_for import TAKER_WHY, Gate, desk_across, factory

BUSY_WHY = (
    "a token whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens on, "
    "of a transition that has one try and does not wait for its launch. Fire it again once that firing has landed"
)
RESERVED_WHY = (
    "an arc that takes passes over a token whose net, at any depth, has a firing reserved, unless every token the "
    "arc takes is passed on, so that the firing lands in the tree it began in, or the arc declares that it cancels "
    "what is reserved. Fire it again once that firing has landed or has been cancelled."
)
READ_TOKEN_WHY = (
    "a firing holds the token it reads, shared, until it lands, so that what it read is still true when it lands, "
    "and only a firing that has a token alone takes it. Make the change once that firing has landed."
)
TEMPLATES = [pytest.param("Worker", id="a net a template built"), pytest.param(None, id="a net no template built")]


def named(net: Net) -> str:
    """A net inside the loaded net as the runner names it."""
    if net.template is not None:
        return f"net {net.template!r} (nested_id {net.net_id})"
    return f"the net with nested_id {net.net_id}"


def labelled(net: Net) -> str:
    """A net as the library names it."""
    return f"net {net.template!r}" if net.template is not None else f"net '#{net.net_id}'"


def worker(work: Any, template: Optional[str], waits: bool = False) -> Net:
    """``In -(Work)-> Out``, ``Work`` given ``work`` and waiting for its launch with ``waits``."""
    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=waits, inline=waits),
    ], template=template)


def keep(x: int) -> int:
    return x


def dock(carried: Net, depth: int) -> list[Any]:
    """``Dock`` holds a token that carries ``carried``, or, one level deeper, a
    ``Middle`` net whose token carries it; ``Eat`` takes that token and passes
    nothing on."""
    if depth:
        carried = NetOperations.build([Place("Seats", Net, [carried], nested=True, port=True)], template="Middle")
    return [
        Place("Dock", Net, [carried], nested=True, stepping="passive"), Place("Gone", int),
        Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", "Dock")], outputs=[Arcs.output("n", "Gone")]),
    ]


def outer_of(h: Harness) -> Net:
    found = h.owner._loaded
    assert found is not None
    return found.outer.net


def within(net: Net, depth: int, name: Any) -> str:
    """Where the worker is, one level deeper, as ``name`` names the net it is inside."""
    if not depth:
        return ""
    [middle] = net.place("Dock").tokens
    return f", a net inside {name(middle)}"


# --- what a net waits for -----------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["the carried net", "a net inside it"])
@pytest.mark.parametrize("template", TEMPLATES)
async def test_what_a_net_waits_for_names_a_carried_net_by_its_template_and_nested_id(template, depth):
    gate = Gate()
    work = worker(gate.function, template)
    h = await loaded(factory("dock", lambda: dock(work, depth)), clock=STILL, net="dock")
    flying = await NetOperations.fire(work, "Work")
    assert flying is not None
    net = outer_of(h)
    found = result(await h.send("get_state"))["waiting"]
    assert (found["kind"], found["holder"]["nested_id"]) == ("free_token", str(work.net_id))
    said = (
        "transition 'Eat' waits for a free token: a firing of transition 'Work' is in flight in {}{}, which a token "
        "it would take at place 'Dock' carries, until it lands, and " + BUSY_WHY
    )
    assert found["words"] == said.format(named(work), within(net, depth, named))
    library = NetOperations.waiting(net)
    assert library is not None and library.words == said.format(labelled(work), within(net, depth, labelled)), (
        "the library's own sentence keeps its label"
    )
    gate.open.set()
    await NetOperations.wait(work, [flying])


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["the net around", "the subnet"])
async def test_what_a_net_waits_for_names_the_net_across_a_port_that_holds_its_token(reader):
    gate = Gate()
    h = await loaded(factory("across", lambda: desk_across(gate, reader)), clock=STILL, net="across")
    net = outer_of(h)
    desk = net.subnet("Desk")
    assert desk is not None
    holder, asked = (net, desk) if reader == "the net around" else (desk, net)
    peeking = await NetOperations.fire(holder, "Peek")
    assert peeking is not None
    address = {"path": [{"place": "Desk"}]} if asked is desk else None
    found = result(await h.send("get_state", address))["waiting"]
    runner = "net 'across'" if holder is net else named(desk)
    said = "the net has something enabled and is held by firing 1 of transition 'Peek' of {}, until it lands" \
        if asked is desk else (
            "transition 'Grab' waits for a free token: firing 1 of transition 'Peek' of {} reads a token it would take, "
            "until it lands, and " + TAKER_WHY
        )
    assert found["words"] == said.format(runner), "the loaded net by its name, a subnet by its nested id"
    library = NetOperations.waiting(asked)
    assert library is not None and library.words == said.format(labelled(holder))
    gate.open.set()
    await NetOperations.wait(holder, [peeking])


# --- refusals -----------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["the carried net", "a net inside it"])
@pytest.mark.parametrize("template", TEMPLATES)
async def test_a_fire_refused_carrier_busy_names_the_carried_net_by_its_template_and_nested_id(template, depth):
    work = worker(keep, template, waits=True)
    h = Harness(factory("dock", lambda: dock(work, depth)))
    await h.loaded("dock")
    assert await NetOperations.fire(work, "Work") is not None, "reserved"
    net = outer_of(h)
    said = (
        "{} is refused: transition 'Eat' waits for a free token: a firing of transition 'Work' is reserved in {}{}, "
        "which a token it would take at place 'Dock' carries, until it lands or is cancelled, and " + RESERVED_WHY
    )
    refused = (await h.send("fire", {"transition": "Eat"}))[-1]
    assert refused["error"] == {
        "code": "carrier_busy", "message": said.format("firing 'Eat' by name", named(work), within(net, depth, named)),
    }
    with pytest.raises(CarrierBusyError) as library:
        await NetOperations.fire(net, "Eat")
    assert str(library.value) == said.format("firing 'Eat' by name", labelled(work), within(net, depth, labelled))


@pytest.mark.asyncio
async def test_a_fire_refused_tokens_being_read_names_the_subnet_that_reads_the_token():
    gate = Gate()
    h = Harness(factory("across", lambda: desk_across(gate, "the subnet")))
    await h.loaded("across")
    net = outer_of(h)
    desk = net.subnet("Desk")
    assert desk is not None
    peeking = await NetOperations.fire(desk, "Peek")
    assert peeking is not None
    said = (
        "firing 'Grab' by name is refused: transition 'Grab' waits for a free token: firing 1 of transition 'Peek' "
        "of {} reads a token it would take, until it lands, and " + TAKER_WHY + "."
    )
    refused = (await h.send("fire", {"transition": "Grab"}, land=False))[-1]
    assert refused["error"] == {"code": "tokens_being_read", "message": said.format(named(desk))}
    with pytest.raises(TokensBeingReadError) as library:
        await NetOperations.fire(net, "Grab")
    assert str(library.value) == said.format(labelled(desk))
    gate.open.set()
    await h.land()


@pytest.mark.asyncio
async def test_a_press_refused_for_a_token_read_across_a_port_names_the_net_that_reads_it():
    gate = Gate()

    @petri_net(name="across", controls={
        "remove": ControlSpec("", "button", "Remove", lambda _clicked, net: Remove(
            Port("Desk", "Inbox"), net.place(Port("Desk", "Inbox")).token_ids[0],
        )),
    })
    def across() -> Net:
        return NetOperations.build(desk_across(gate, "the subnet"), exposed=True)

    h = Harness(across)
    await h.loaded("across")
    desk = outer_of(h).subnet("Desk")
    assert desk is not None
    peeking = await NetOperations.fire(desk, "Peek")
    assert peeking is not None
    [refused] = await h.send("press", {"control": "remove"})
    assert refused["error"] == {"code": "tokens_being_read", "message": (
        f"a press of 'remove' at port 'Inbox' of subnet place 'Desk' on net 'across' is refused: firing 1 of "
        f"transition 'Peek' of {named(desk)} reads a token there, until it lands, and {READ_TOKEN_WHY}"
    )}
    gate.open.set()
    await NetOperations.wait(desk, [peeking])


@pytest.mark.asyncio
@pytest.mark.parametrize("template", ["Full", None], ids=["a net a template built", "a net no template built"])
async def test_a_fire_refused_for_a_carried_place_s_limit_names_its_net(template):
    full = garage(1, capacity=1, template=template) if template else garage(1, capacity=1)
    if template is None:
        full = NetOperations.build([Place("Bays", int, [1], port=True, capacity=1), Place("Log", str, port=True)],
                                   exposed=True)

    @petri_net(name="depot")
    def build() -> Net:
        return depot(putting(5, 6), [Arcs.reach("Bays", count=2)], full)

    h = Harness(build)
    await h.loaded("depot")
    said = (
        "firing 'Park' by name is refused: transition 'Park' is not enabled: no room in place 'Bays' of {}, which "
        "token 1 of place 'Garages' carries: it has room for 0 and the firing needs 2"
    )
    [refused] = await h.send("fire", {"transition": "Park"})
    assert refused["error"] == {"code": "not_enabled", "message": said.format(named(full))}
    with pytest.raises(NotEnabledError) as library:
        await NetOperations.fire(outer_of(h), "Park")
    assert str(library.value) == said.format(labelled(full))


# --- a firing's failure ---------------------------------------------------------------------------------


def failed(lines: list[dict]) -> dict:
    [found] = [line["params"] for line in lines if line.get("method") == "failed"]
    return found


@pytest.mark.asyncio
async def test_a_failure_for_a_write_its_reach_refuses_names_the_carried_net():
    """``Park`` puts twice into a garage whose reach allows one: its firing fails, the
    refusal naming the garage as the runner names it."""
    the_garage = garage()

    def park(garage: Net) -> Any:
        NestedNets.put(garage, "Bays", [1])
        NestedNets.put(garage, "Bays", [2])

    @petri_net(name="depot")
    def build() -> Net:
        return depot(park, [Arcs.reach("Bays", count=1)], the_garage)

    h = Harness(build)
    await h.loaded("depot")
    lines = await h.send("fire", {"transition": "Park", "wait": True})
    assert failed(lines)["error"] == (
        f"BeyondReachError: a put into place 'Bays' is refused: input arc 'garage' reaches place 'Bays' of "
        f"{named(the_garage)} with 1, and the transition function would put 2 there. Put no more, or declare a "
        f"higher most on the reach (Arcs.reach)"
    )


@pytest.mark.asyncio
async def test_a_failure_as_a_firing_lands_names_the_carried_net():
    """``Park`` puts one where its reach asks for two: the firing fails as it lands."""
    the_garage = garage(9)

    @petri_net(name="depot")
    def build() -> Net:
        return depot(putting(1), [Arcs.reach("Bays", count=2)], the_garage)

    h = Harness(build)
    await h.loaded("depot")
    lines = await h.send("fire", {"transition": "Park", "wait": True})
    assert failed(lines)["error"].startswith(
        f"ValueError: transition 'Park': input arc 'garage' reaches place 'Bays' of {named(the_garage)} with 2 for "
        f"each net taken, and the transition function put 1 there"
    )


# --- a load ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_load_refused_for_a_net_built_twice_names_the_nets_as_not_loaded():
    office = NetOperations.build([Place("In", int, port=True)], template="Office")
    first = NetOperations.build([SubnetPlace("Desk", office)])

    @petri_net(name="twice")
    def build() -> Net:
        assert first.subnet("Desk") is office
        return NetOperations.build([SubnetPlace("Desk", office)])

    h = Harness(build)
    refused = (await h.send("load", {"net": "twice", "params": {}, "threads": 4}))[-1]
    assert refused["error"]["code"] == "load_failed"
    message = refused["error"]["message"]
    assert "the subnet of subnet place 'Desk', net 'Office' (not loaded), is inside a net that is not loaded " \
           "already" in message, message


# --- every sentence that names a net keeps its words ---------------------------------------------------


def caller(net: Net, around: bool) -> tuple[str, str]:
    """A caller's naming, as the runner's ``_wire_name`` is one."""
    return f"<net {net.net_id}>", f"<net {net.net_id}>"


def says(error: BaseException, *nets: Net) -> None:
    """``error`` names ``nets`` as the library does, and, said as a caller names nets
    (``NetNames.said``), names each so, the rest of the sentence the same; so does the
    twin a failure keeps (``_Refusals.twin``)."""
    library = str(error)
    expected = library
    for net in nets:
        assert labelled(net) in library, (labelled(net), library)
        expected = expected.replace(labelled(net), f"<net {net.net_id}>")
    assert NetNames.said(error, caller) == expected
    twin = _Refusals.twin(error)
    assert twin is not None and type(twin) is type(error) and NetNames.said(twin, caller) == expected


def cause(outcome: Any) -> BaseException:
    assert not outcome.landed and outcome.error is not None and outcome.error.__cause__ is not None, outcome
    return outcome.error.__cause__


def test_a_landing_put_count_its_reach_refuses_keeps_the_words_of_its_net():
    the_garage = garage(9)
    says(cause(reach_fire(depot(putting(1), [Arcs.reach("Bays", count=2)], the_garage))), the_garage)


def test_a_landing_removal_count_its_reach_refuses_keeps_the_words_of_its_net():
    the_taxi = taxi()
    says(cause(removal_fire(rank(changing(), SWAP, the_taxi))), the_taxi)


@pytest.mark.parametrize("entry, passed", [
    (Arcs.reach("Bays", passes_on="bus"), False), (Arcs.reach("Bays", count=1), True),
], ids=["new where it passes on", "passed on where it puts new"])
def test_a_token_not_passed_on_as_the_reach_says_keeps_the_words_of_its_net(entry, passed):
    def park(garage: Net, bus: int) -> PassOn:
        NestedNets.put(garage, "Bays", [PassOn(bus) if passed else bus])
        return PassOn(garage)

    the_garage = garage()
    net = depot(park, [entry], the_garage, buses=(7,), bus=Arcs.take("bus", "Buses"))
    says(cause(reach_fire(net)), the_garage)


@pytest.mark.parametrize("acts, entry", [
    (("put Driver",), [Arcs.reach("Driver", removes=1)]), (("remove Driver",), [Arcs.reach("Driver", count=1)]),
], ids=["a put where it states only a removal", "a removal it does not state"])
def test_a_write_its_reach_refuses_as_made_keeps_the_words_of_its_net(acts, entry):
    caught: list = []
    the_taxi = taxi(driver=() if acts == ("remove Driver",) else ("Ann",))
    outcome = removal_fire(rank(changing(*acts, caught=caught), entry, the_taxi))
    [(_act, refusal)] = caught
    assert cause(outcome) is refusal
    says(refusal, the_taxi)


def test_a_put_its_reach_reserved_no_room_for_keeps_the_words_of_its_net():
    """A port given a capacity behind the library's back, as no program can, after
    the garage arrived where the reach declares no most."""
    caught: list = []

    def work(garage_net: Net) -> PassOn:
        try:
            NestedNets.put(garage_net, "Bays", [1])
        except ValueError as error:
            caught.append(error)
        return PassOn(garage_net)

    net, the_garage = a_depot(work, tokens=(0,))
    object.__setattr__(the_garage.place("Bays"), "capacity", 2)
    assert fails(net).__cause__ is caught[0]
    says(caught[0], the_garage)


def test_a_removal_beyond_its_reach_s_most_keeps_the_words_of_its_net():
    caught: list = []

    def change(taxi: Net, driver: str) -> PassOn:
        for token_id in taxi.place("Log").token_ids:
            try:
                NestedNets.remove(taxi, "Log", token_id)
            except ValueError as error:
                caught.append(error)
                raise
        return PassOn(taxi)

    the_taxi = taxi(log=("a", "b", "c"))
    removal_fire(rank(change, [Arcs.reach("Log", removes_at_most=2)], the_taxi))
    says(caught[0], the_taxi)


def test_landing_writes_below_a_minimum_keeps_the_words_of_its_net():
    the_truck = truck()
    outcome = shift(minimum_depot(the_truck, lambda net: NestedNets.take(net, "Driver")))
    assert isinstance(cause(outcome), BelowMinimumError)
    says(cause(outcome), the_truck)


def test_a_new_token_that_carries_a_net_resting_in_a_place_keeps_the_words_of_that_net():
    resting = NetOperations.build([Place("In", int)], template="Shelf")
    net = NetOperations.build([
        Place("Go", int, [1]), Place("Shelf", Net, [resting], nested=True), Place("Made", Net, nested=True),
        Transition("Make", lambda go: resting, inputs=[Arcs.take("go", "Go")], outputs=[Arcs.output("n", "Made")],
                   inline=True),
    ], exposed=True)
    says(cause(removal_fire(net, "Make")), resting, net)


def test_a_carrier_arriving_where_a_reach_declares_no_most_keeps_the_words_of_its_net():
    the_garage = garage(capacity=2)
    with pytest.raises(ValidationError) as refused:
        depot(putting(), ["Bays"], the_garage)
    says(refused.value, the_garage)


def test_a_place_of_another_net_keeps_the_words_of_that_net():
    owner = NetOperations.build([Place("In", int)], template="Owner")
    with pytest.raises(ValidationError) as refused:
        NetOperations.build([owner.place("In")])
    says(refused.value, owner)


@pytest.mark.parametrize("how", ["a subnet", "a net a token carries"])
def test_a_net_built_around_one_with_a_firing_inside_keeps_the_words_of_the_net_inside(how):
    work = worker(keep, "Worker", waits=True)
    middle = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")
    asyncio.run(NetOperations.fire(work, "Work"))
    with pytest.raises(ValidationError) as refused:
        if how == "a subnet":
            NetOperations.build([SubnetPlace("Desk", middle)])
        else:
            NetOperations.build([Place("Dock", Net, [middle], nested=True)])
    says(refused.value, work, middle)


def test_a_load_under_a_firing_in_a_carried_net_keeps_the_words_of_the_nets():
    work = worker(keep, "Worker", waits=True)
    middle = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")
    net = NetOperations.build([Place("Dock", Net, [middle], nested=True)], exposed=True)
    asyncio.run(NetOperations.fire(work, "Work"))
    with pytest.raises(HeldByFiringError) as refused:
        net.import_marking({"Dock": []})
    says(refused.value, net, work, middle)


def test_a_refusal_said_for_another_act_names_its_net_too():
    work = worker(keep, None, waits=True)
    net = NetOperations.build(dock(work, 0))
    asyncio.run(NetOperations.fire(work, "Work"))
    with pytest.raises(CarrierBusyError) as refused:
        asyncio.run(NetOperations.fire(net, "Eat"))
    said = NetNames.said(refused.value, caller, "a press of 'eat'")
    assert said.startswith(
        f"a press of 'eat' is refused: transition 'Eat' waits for a free token: a firing of transition 'Work' is "
        f"reserved in <net {work.net_id}>, "
    ), said


@pytest.mark.asyncio
async def test_a_press_whose_command_brings_a_net_its_arc_cannot_reserve_room_in_names_it_as_not_loaded():
    @petri_net(name="depot", controls={
        "park": ControlSpec("", "button", "Park", lambda _clicked, net: Extend("Garages", [garage(capacity=2)])),
    })
    def build() -> Net:
        return depot(putting(), ["Bays"], garage())

    h = Harness(build)
    await h.loaded("depot")
    [refused] = await h.send("press", {"control": "park"})
    assert refused["error"]["code"] == "invalid_token"
    assert refused["error"]["message"].startswith(
        "a press of 'park' is refused: a token given carries net 'Garage' (not loaded), and input arc 'garage' of "
        "transition 'Park' takes from place 'Garages' and reaches place 'Bays' of that net"
    ), refused
