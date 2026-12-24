"""Each refusal of a write is an error of the library's own, still the plain ``KeyError``,
``TypeError`` or ``ValueError`` it was, and keeps the place, the token and the firing it is
about as fields. One that tells other reasons (``PetritypeError.also``) says each after its
own, without the act, the first three of one kind and how many more."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, BeingReadError, BelowMinimumError, EncapsulatedNetError, HeldByFiringError, InFlightError, KeyFailedError, NestedNets,
    Net, NetInTwoPlacesError, NetOperations, NoSuchTokenError, ParamTypeMismatchError, PetritypeError, Place, PlaceFullError,
    Port, ReachWithoutMostError, Results, SubnetHeldError, SubnetPlace, TooFewTokensError, Transition, TypeMismatchError,
)
from petritype.core.net_components import _Refusals


def boiling(**kwargs: Any) -> Net:
    """A kettle whose ``Boil`` waits for its launch, with one firing of it to reserve."""
    return NetOperations.build([
        Place("Water", int, [1, 2]), Place("Steam", int),
        Transition("Boil", lambda w: w, inputs=[Arcs.take("w", "Water")], outputs=[Arcs.output("s", "Steam")],
                   waits_for_launch=True),
    ], exposed=True, template="Kettle", **kwargs)


def looking() -> Net:
    """``Look`` reads the oldest cup and waits for its launch."""
    return NetOperations.build([
        Place("Cups", int, [7, 8]), Place("Turns", int, [1, 2]), Place("Trays", Net, nested=True, stepping="passive"),
        Transition("Look", lambda cup, turn: None, inputs=[Arcs.read("cup", "Cups"), Arcs.take("turn", "Turns")],
                   waits_for_launch=True),
    ], exposed=True, params={"speed": 3}, template="Kitchen")


def refused(act: Callable[[], Any], *kinds: type[Exception]) -> Any:
    with pytest.raises(kinds[0]) as raised:
        act()
    for kind in kinds:
        assert isinstance(raised.value, kind)
    assert raised.value.also == ()
    return raised.value


def test_a_token_the_place_does_not_hold():
    net = looking()
    for act in (lambda: NestedNets.remove(net, "Cups", 99), lambda: NestedNets.replace(net, "Cups", 99, 1)):
        refusal = refused(act, NoSuchTokenError, KeyError, PetritypeError)
        assert (refusal.place, refusal.token) == ("Cups", 99)
        assert str(refusal).endswith("place 'Cups' holds no token 99"), "said as it is, not quoted as a KeyError is"


def test_fewer_tokens_than_asked():
    refusal = refused(lambda: NestedNets.take(looking(), "Cups", 3), TooFewTokensError, ValueError)
    assert (refusal.place, refusal.holds, refusal.count) == ("Cups", 2, 3)
    assert str(refusal).endswith("place 'Cups' holds 2 tokens, not 3")


@pytest.mark.parametrize("token, place, expected", [("x", "Cups", int), (Results(a=1), "Cups", int), (5, "Trays", Net)])
def test_a_token_of_another_type(token: Any, place: str, expected: Any):
    refusal = refused(lambda: NestedNets.put(looking(), place, [token]), TypeMismatchError, TypeError, ValueError)
    assert (refusal.place, refusal.expected, refusal.found) == (place, expected, type(token))


def test_a_parameter_of_another_kind():
    refusal = refused(lambda: NestedNets.set_param(looking(), "speed", "fast"), ParamTypeMismatchError, TypeError, ValueError)
    assert (refusal.parameter, refusal.expected, refusal.found) == ("speed", int, str)


def test_a_net_that_would_be_in_two_places():
    net, other, kettle = looking(), looking(), boiling()
    NestedNets.put(other, "Trays", [kettle])
    refusal = refused(lambda: NestedNets.put(net, "Trays", [kettle]), NetInTwoPlacesError, ValueError)
    assert (refusal.place, refusal.net, refusal.other_place, refusal.firing) == ("Trays", "Kettle", "Trays", None)
    twice = boiling()
    refusal = refused(lambda: NestedNets.put(net, "Trays", [twice, twice]), NetInTwoPlacesError)
    assert (refusal.net, refusal.other_place) == ("Kettle", None)


def test_a_reach_with_no_most():
    inner = NetOperations.build([Place("Bay", int, port=True, capacity=2)], template="Garage")
    net = NetOperations.build([
        Place("Garages", Net, nested=True, stepping="passive"),
        Transition("Park", lambda garage: None, inputs=[Arcs.take("garage", "Garages", reaches=["Bay"])]),
    ], exposed=True)
    refusal = refused(lambda: NestedNets.put(net, "Garages", [inner]), ReachWithoutMostError, ValueError)
    assert (refusal.place, refusal.transition, refusal.arc, refusal.reached, refusal.capacity) == (
        "Garages", "Park", "garage", "Bay", 2)


def test_a_token_being_read():
    net = looking()
    [cup, _other] = net.place("Cups").token_ids
    asyncio.run(NetOperations.fire(net, "Look"))
    for act in (
        lambda: NestedNets.remove(net, "Cups", cup), lambda: NestedNets.take(net, "Cups", 2),
        lambda: NestedNets.replace(net, "Cups", cup, 5),
    ):
        refusal = refused(act, BeingReadError, HeldByFiringError, ValueError)
        assert (refusal.place, refusal.token, refusal.firing, refusal.transition) == ("Cups", cup, 1, "Look")


def test_a_token_whose_net_has_a_firing_that_would_leave_or_enter():
    net, kettle = looking(), boiling()
    NestedNets.put(net, "Trays", [kettle])
    [tray] = net.place("Trays").token_ids
    asyncio.run(NetOperations.fire(kettle, "Boil"))
    refusal = refused(lambda: NestedNets.remove(net, "Trays", tray), InFlightError, HeldByFiringError, ValueError)
    assert (refusal.place, refusal.token, refusal.net) == ("Trays", tray, "Kettle")
    assert (refusal.firing, refusal.transition, refusal.reserved, refusal.between_tries) == (1, "Boil", True, False)
    busy = boiling()
    asyncio.run(NetOperations.fire(busy, "Boil"))
    refusal = refused(lambda: NestedNets.put(net, "Trays", [busy]), InFlightError)
    assert (refusal.place, refusal.token, refusal.firing, refusal.transition) == ("Trays", None, 1, "Boil")


def test_a_net_and_a_subnet_a_firing_holds():
    kettle = NetOperations.build([Place("Lid", int, port=True), Place("Spout", int, port=True)], exposed=True, params={"p": 1})
    subnet = NetOperations.build([Place("Door", int, [1], port=True)], exposed=True)
    net = NetOperations.build([
        Place("Trays", Net, [kettle], nested=True, stepping="passive"), SubnetPlace("Room", subnet),
        Transition("Weigh", lambda kettle: None, inputs=[Arcs.read("kettle", "Trays")], waits_for_launch=True, auto_concurrency=1),
        Transition("Enter", lambda who: None, inputs=[Arcs.take("who", Port("Room", "Door"))], waits_for_launch=True),
    ], exposed=True)
    asyncio.run(NetOperations.fire(net, "Weigh"))
    asyncio.run(NetOperations.fire(net, "Enter"))
    for act in (lambda: NestedNets.put(kettle, "Lid", [1]), lambda: NestedNets.set_param(kettle, "p", 2)):
        refusal = refused(act, HeldByFiringError, ValueError)
        assert type(refusal) is HeldByFiringError and (refusal.firing, refusal.transition) == (1, "Weigh")
    refusal = refused(lambda: NestedNets.put(net, Port("Room", "Door"), [1]), SubnetHeldError, HeldByFiringError)
    assert (refusal.place, refusal.firing, refusal.transition, refusal.transition_name) == ("Room", 2, "Enter", "Enter")


# --- a refusal that tells other reasons -----------------------------------------------------------


def told(lead: PetritypeError, *also: Exception) -> PetritypeError:
    lead.also = also
    return lead


def test_each_reason_follows_without_its_act_and_each_but_the_last_without_its_full_stop():
    lead = told(
        TypeMismatchError("Cup", int, str, "token 'x' is no number.", "a put into place 'Cup'"),
        PlaceFullError("a put into place 'Cup'", "Cup", 1, 1, 1, 1), NoSuchTokenError("Cup", 9, "a removal"),
    )
    assert str(lead) == (
        "a put into place 'Cup' is refused: token 'x' is no number; also, place 'Cup' has a capacity of 1 and holds 1, "
        "so it has room for 0 and not for 1; also, place 'Cup' holds no token 9"
    )
    assert str(lead.also[0]).startswith("a put into place 'Cup' is refused: "), "each is an error of its own"


@pytest.mark.parametrize("many, more", [(3, ""), (4, ", and 1 more"), (1000, ", and 997 more")])
def test_the_words_name_three_of_one_kind_and_how_many_more(many: int, more: str):
    lead, *also = [NoSuchTokenError("Cup", each) for each in range(many)]
    last = BelowMinimumError("a removal", "Cup", 1, 1, 0)
    refusal = told(lead, *also, last)
    assert str(refusal) == (
        "place 'Cup' holds no token 0; also, place 'Cup' holds no token 1; also, place 'Cup' holds no token 2"
        f"{more}; also, place 'Cup' keeps 1, and it would be left with 0 of the 1 present"
    )
    assert len(refusal.also) == many


def test_each_reason_names_its_net_as_the_caller_names_it():
    """The lead names none, and each that follows does: so does the twin an event keeps."""
    post, town = NetOperations.build([Place("Ledger", str)], template="Post"), boiling()
    lead = told(
        PlaceFullError("a put", "Ledger", 1, 1, 1, 1),
        _Refusals.encapsulated_net(post, "Ledger", "a put"), _Refusals.encapsulated_net(post, "Ledger", "a put", around=town),
    )
    first = "place 'Ledger' has a capacity of 1 and holds 1, so it has room for 0 and not for 1"
    for said, act, names in (
        (str(lead), "a put", ("net 'Post'", "net 'Kettle'", "'Kettle'")),
        (str(_Refusals.twin(lead)), "a put", ("net 'Post'", "net 'Kettle'", "'Kettle'")),
        (_Refusals.words(_Refusals.twin(lead), lambda net, _around: (f"<{net.template}>", f"[{net.template}]"), "an inject"),
         "an inject", ("<Post>", "<Kettle>", "[Kettle]")),
    ):
        net, around, again = names
        assert said == (
            f"{act} is refused: {first}; also, {net} is encapsulated and place 'Ledger' is not one of its ports, so "
            f"from outside it is not written. To make it land, start the net with the token in its definition, mark the "
            f"place as a port, or declare the net exposed; also, {net} is inside {around}, which is encapsulated, so "
            f"from outside {again} nothing inside it is written. Put the token at a port of {again} and let one of its "
            f"transitions carry it in, or declare {again} exposed."
        )


def test_the_program_s_error_that_quotes_a_refusal_with_others_names_each_net_so_too():
    post = NetOperations.build([Place("Ledger", str)], template="Post")
    lead = told(PlaceFullError("a put", "Ledger", 1, 1, 1, 1), _Refusals.encapsulated_net(post, "Ledger", "a put"))
    try:
        raise RuntimeError(f"no luck: {lead}") from lead
    except RuntimeError as error:
        said = _Refusals.words(error, lambda net, _around: ("<post>", "<post>"))
        twin = _Refusals.twin(error)
    assert said is not None and said.startswith("no luck: a put is refused: ") and "<post> is encapsulated" in said
    assert _Refusals.words(twin, lambda net, _around: ("<post>", "<post>")) == said


def test_a_reason_that_quotes_a_refusal_names_the_net_it_quotes_so_too():
    """A key whose function met a refusal, leading and following."""
    post, town = NetOperations.build([Place("Ledger", str)], template="Post"), boiling()
    met = _Refusals.encapsulated_net(post, "Ledger", "a put")
    keys = [KeyFailedError("k", "Cup", None, met, act="a put into place 'Cup'") for _each in range(2)]
    for key in keys:
        key.__cause__ = met
    refusal = told(*keys, _Refusals.encapsulated_net(town, "Water", "a put"))
    said = _Refusals.words(refusal, lambda net, _around: (f"<{net.template}>", f"<{net.template}>"), "an inject")
    assert said is not None and said.startswith("an inject is refused: key 'k' of a token in 'Cup' cannot be read: ")
    assert said.count("a put at place 'Ledger' of <Post> is refused") == 2 and "also, <Kettle> is encapsulated" in said
    assert "net '" not in said, said


def test_a_twin_keeps_no_traceback_of_any_reason():
    try:
        raise NoSuchTokenError("Cup", 1)
    except NoSuchTokenError as error:
        met = error
    post = NetOperations.build([Place("Ledger", str)], template="Post")
    twin = _Refusals.twin(told(_Refusals.encapsulated_net(post, "Ledger", "a put"), met))
    assert isinstance(twin, EncapsulatedNetError) and twin.also[0] is not met
    assert isinstance(twin.also[0], NoSuchTokenError) and twin.also[0].__traceback__ is None and twin.also[0].token == 1
