"""Every way a token comes to rest in a place refuses one that carries a net already in a
place, the same place included, or held by a firing, reserved, in flight, of the net
around at a subnet's port or landing, and one call that gives one net twice: the
program's put and replacement, the runtime's ``Extend``, ``SetTokens`` and ``Replace``,
a control's command among them, a net built with it as a token or as the subnet of a
subnet place, and a firing whose new token carries it. The refusal is a ``ValueError``
that names the net, where it rests or which firing took it, and what to do, and it
changes nothing: both nets stay as they were. A net taken out of its place may be put,
and so may a copy. A call that takes tokens out of a place may give their nets back to
it: a ``SetTokens`` those its place held, a replacement the replaced token's own, each
once. A put looks at the nets its tokens carry and at nothing else: a net the program
took out costs it no look at the place it left.

``Crate`` nets go into ``Store`` nets, whose places hold nets and are passive, so
nothing fires but what a test fires. Functions wait at events the test sets."""

import asyncio
import copy
import logging
import threading
from typing import Any, Callable

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, ControlSpec, Extend, HeldByFiringError, Net, NestedNets, NetOperations, PassOn, Place, Port, Remove,
    Replace, RunContext, Runner, SetTokens, SubnetPlace, Transition, TransitionFailedError, apply_control,
)
from petritype.core.events import Failed, Mutated
from petritype.core.net_components import Containment

WHY = "a token is in one place, and a net is carried by one token alone"
COPY = "use a copy, NestedNets.duplicate(token)"


class Pair(BaseModel):
    """A token that carries two nets."""

    left: Net
    right: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"left": self.left, "right": self.right}


class Box(BaseModel):
    """A token that carries a net, with a label of its own."""

    label: str
    net: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"net": self.net}


class Counted:
    """A token that carries a net and counts how often it is asked for it."""

    def __init__(self, net: Net) -> None:
        self.net = net
        self.asked = 0

    def __petritype_nets__(self) -> dict[str, Net]:
        self.asked += 1
        return {"net": self.net}


def crate(*items: int) -> Net:
    return NetOperations.build([Place("Items", int, list(items))], exposed=True, template="Crate")


def store(*racked: Net, shelved: tuple[Net, ...] = (), template: str = "Store", hold: Any = None) -> Net:
    """``Racks`` and ``Shelves`` hold nets and ``Pairs`` pairs of them, every one passive.
    With ``hold``, ``Hold`` takes a crate from ``Racks`` and passes it on to ``Shelves``:
    reserved until launched for ``"reserved"``, else on a thread, running ``hold``."""
    transitions = [] if hold is None else [Transition(
        "Hold", (lambda crate: PassOn(crate)) if hold == "reserved" else hold,
        inputs=[Arcs.take("crate", "Racks")], outputs=[Arcs.output("shelf", "Shelves", passes_on="crate")],
        waits_for_launch=hold == "reserved",
    )]
    return NetOperations.build([
        Place("Racks", Net, list(racked), nested=True, stepping="passive"),
        Place("Shelves", Net, list(shelved), nested=True, stepping="passive"),
        Place("Pairs", Pair, nested=True, stepping="passive"),
        *transitions,
    ], exposed=True, template=template)


def drain(net: Net, command: Any, strict: bool = True) -> int:
    queue: asyncio.Queue = asyncio.Queue()
    queue.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=queue, strict=strict))


# Each way in, given the store written and the token, into ``Racks``; a replacement replaces
# the oldest token there.
WAYS: dict[str, tuple[str, Callable[[Net, Any], Any]]] = {
    "a put": ("a put into place 'Racks'", lambda net, token: NestedNets.put(net, "Racks", [token])),
    "a replacement": ("a replacement at place 'Racks'", lambda net, token: NestedNets.replace(
        net, "Racks", net.place("Racks").token_ids[0], token)),
    "an Extend": ("an Extend at place 'Racks'", lambda net, token: drain(net, Extend("Racks", [token]))),
    "a SetTokens": ("a SetTokens at place 'Racks'", lambda net, token: drain(net, SetTokens("Racks", [token]))),
    "a Replace": ("a Replace at place 'Racks'", lambda net, token: drain(
        net, Replace("Racks", net.place("Racks").token_ids[0], token))),
}


def marking(*nets: Net) -> list:
    """Each net's tokens, by identity, with their ids, place by place."""
    return [
        (net.next_token_id, [(place.name, [id(token) for token in place.tokens], list(place.token_ids))
                             for place in net.places if isinstance(place, Place)])
        for net in nets
    ]


def rests_words(act: str, where: str) -> str:
    return (
        f"{act} is refused: a token that carries a net, net: 1, enters with a net that rests in a place, net "
        f"'Crate', {where}: {WHY}. Take it out of its place first, or {COPY}."
    )


def taken_words(act: str, firing: int = 1, net: str = "Home") -> str:
    return (
        f"{act} is refused: a token that carries a net, net: 1, enters with a net that a firing holds, net 'Crate', "
        f"taken with its token by firing {firing} of transition 'Hold' of net {net!r}: {WHY}. Once that firing has "
        f"ended, take it out of whichever place holds it then, or {COPY}."
    )


@pytest.mark.parametrize("way", WAYS)
class TestEveryWayIn:

    def test_a_net_that_rests_in_a_place_of_another_net(self, way):
        act, give = WAYS[way]
        held = crate(1)
        home, target = store(held, template="Home"), store(crate(2))
        before = marking(home, target)
        with pytest.raises(ValueError) as refused:
            give(target, held)
        assert str(refused.value) == rests_words(act, "in place 'Racks' of net 'Home'")
        assert marking(home, target) == before and Containment.outermost(held) is home

    def test_a_net_that_rests_in_another_place_of_the_same_net(self, way):
        act, give = WAYS[way]
        held = crate(1)
        target = store(crate(2), shelved=(held,))
        before = marking(target)
        with pytest.raises(ValueError) as refused:
            give(target, held)
        assert str(refused.value) == rests_words(act, "in place 'Shelves' of net 'Store'")
        assert marking(target) == before and Containment.outermost(held) is target

    def test_a_net_that_rests_in_the_same_place(self, way):
        """A ``SetTokens`` takes every token of the place out, so the net comes back,
        once; a replacement takes out the oldest, which carries another net."""
        act, give = WAYS[way]
        held = crate(1)
        target = store(crate(2), held)
        before = marking(target)
        if way == "a SetTokens":
            give(target, held)
            assert target.place("Racks").tokens == [held] and Containment.outermost(held) is target
            return
        with pytest.raises(ValueError) as refused:
            give(target, held)
        assert str(refused.value) == rests_words(act, "in place 'Racks' of net 'Store'")
        assert marking(target) == before

    def test_a_net_that_is_the_subnet_of_a_subnet_place(self, way):
        act, give = WAYS[way]
        held = crate(1)
        depot = NetOperations.build([SubnetPlace("Bay", held)], exposed=True, template="Depot")
        target = store(crate(2))
        before = marking(target)
        with pytest.raises(ValueError) as refused:
            give(target, held)
        assert str(refused.value) == (
            f"{act} is refused: a token that carries a net, net: 1, enters with a net that rests in a place, net "
            f"'Crate', as the subnet of subnet place 'Bay' of net 'Depot': {WHY}. A subnet stays in its subnet "
            f"place: {COPY}."
        )
        assert marking(target) == before and depot.subnet("Bay") is held

    def test_a_net_a_reserved_firing_took(self, way):
        act, give = WAYS[way]
        held = crate(1)
        home, target = store(held, template="Home", hold="reserved"), store(crate(2))
        reserved = asyncio.run(NetOperations.fire(home, "Hold"))
        assert reserved is not None and home.place("Racks").tokens == []
        before = marking(home, target)
        with pytest.raises(ValueError) as refused:
            give(target, held)
        assert str(refused.value) == taken_words(act, reserved.id)
        assert marking(home, target) == before
        asyncio.run(NetOperations.launch(home, "Hold", wait=True))
        assert home.place("Shelves").tokens == [held], "the firing lands it where it passes it on"

    def test_one_call_that_gives_a_net_twice(self, way):
        act, give = WAYS[way]
        twice = crate(1)
        target = store(crate(2))
        if way in ("a put", "an Extend", "a SetTokens"):
            put = {"a put": lambda: NestedNets.put(target, "Racks", [twice, twice]),
                   "an Extend": lambda: drain(target, Extend("Racks", [twice, twice])),
                   "a SetTokens": lambda: drain(target, SetTokens("Racks", [twice, twice]))}[way]
            said = "a token that carries a net, net: 1"
        else:
            target = store(crate(2))
            NestedNets.put(target, "Pairs", [Pair(left=crate(3), right=crate(4))])
            first = target.place("Pairs").token_ids[0]
            act = act.replace("'Racks'", "'Pairs'")
            put = {"a replacement": lambda: NestedNets.replace(target, "Pairs", first, Pair(left=twice, right=twice)),
                   "a Replace": lambda: drain(target, Replace("Pairs", first, Pair(left=twice, right=twice)))}[way]
            said = "a token that carries a net, Pair() ⊂ left: 1, right: 1"
        before = marking(target)
        with pytest.raises(ValueError) as refused:
            put()
        assert str(refused.value) == (
            f"{act} is refused: {said}, enters with a net given twice, net 'Crate': {WHY}. Use a copy the second "
            f"time, NestedNets.duplicate(token)."
        )
        assert marking(target) == before

    def test_a_net_taken_out_of_its_place_may_be_put_and_so_may_a_copy(self, way):
        _act, give = WAYS[way]
        held, other = crate(1), crate(5)
        home, target = store(held, other, template="Home"), store(crate(2))
        give(target, NestedNets.duplicate(other))
        assert target.place("Racks").tokens[-1] is not other and Containment.outermost(other) is home
        give(target, copy.deepcopy(other))
        [taken] = NestedNets.take(home, "Racks")
        assert taken is held
        give(target, held)
        assert held in target.place("Racks").tokens and Containment.outermost(held) is target


# --- a call that takes tokens out of a place may give their nets back to it ------------------------------


def by_a_control(net: Net, command: Any) -> int:
    """``command`` as a control of ``net`` gives it, pressed and applied under ``strict``."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    assert apply_control(ctx, ControlSpec("", "button", "Give", lambda _clicked: command), None) is not None
    return Runner.drain_inbox(ctx)


# Each replacement, given the net, the place, the id of the token replaced and the new token.
REPLACEMENTS: dict[str, Callable[[Net, str, int, Any], Any]] = {
    "a replacement": lambda net, place, token_id, token: NestedNets.replace(net, place, token_id, token),
    "a Replace": lambda net, place, token_id, token: drain(net, Replace(place, token_id, token)),
    "a control's Replace": lambda net, place, token_id, token: by_a_control(net, Replace(place, token_id, token)),
}


def boxes(*held: Net, hold: str = "") -> Net:
    """``Boxes`` holds a box labelled ``"old"`` around each net, and the net keeps its
    record of events. With ``hold``, ``"take"`` or ``"read"``, ``Hold`` takes or reads
    the oldest box, reserved until launched."""
    arc = {"take": Arcs.take, "read": Arcs.read}.get(hold)
    transitions = [] if arc is None else [Transition(
        "Hold", lambda box: None, inputs=[arc("box", "Boxes")], waits_for_launch=True, inline=True,
    )]
    return NetOperations.build([
        Place("Boxes", Box, [Box(label="old", net=net) for net in held], nested=True, stepping="passive"),
        *transitions,
    ], exposed=True, template="Boxes", record_events=True)


@pytest.mark.parametrize("way", REPLACEMENTS)
def test_a_replacement_gives_back_the_net_of_the_token_it_replaces(way):
    """The box around ``held`` is replaced by a new box around it: the net is the same
    net, in the same place, its token at its old position under its old id, and one
    ``Mutated`` is told, as for any replacement."""
    held = crate(2)
    target = boxes(crate(1), held, crate(3))
    first, old, last = target.place("Boxes").tokens
    ids, minted = list(target.place("Boxes").token_ids), target.next_token_id
    target.drain_events()
    new = Box(label="new", net=held)
    REPLACEMENTS[way](target, "Boxes", ids[1], new)
    now = target.place("Boxes").tokens
    assert [id(token) for token in now] == [id(first), id(new), id(last)] and now[1].label == "new"
    assert now[1].net is held and old.net is held and held.place("Items").tokens == [2]
    assert list(target.place("Boxes").token_ids) == ids and target.next_token_id == minted
    assert target.drain_events() == [Mutated("Boxes", ids[1])]
    placed = Containment.placed(held)
    assert placed is not None and (placed.outer, placed.place, placed.how) == (target, "Boxes", "rests")
    with pytest.raises(ValueError) as refused:
        NestedNets.put(store(), "Racks", [held])
    assert str(refused.value) == rests_words("a put into place 'Racks'", "in place 'Boxes' of net 'Boxes'")


@pytest.mark.parametrize("way", ["a replacement", "a Replace"])
def test_a_token_that_is_a_net_may_be_replaced_by_itself(way):
    _act, give = WAYS[way]
    held = crate(1)
    target = store(held)
    before = marking(target)
    give(target, held)
    assert marking(target) == before and Containment.outermost(held) is target


@pytest.mark.parametrize("way", REPLACEMENTS)
def test_a_replacement_gives_back_each_net_of_the_token_it_replaces(way):
    left, right = crate(1), crate(2)
    target = store()
    [pair] = NestedNets.put(target, "Pairs", [Pair(left=left, right=right)])
    swapped = Pair(left=right, right=left)
    REPLACEMENTS[way](target, "Pairs", pair, swapped)
    [now] = target.place("Pairs").tokens
    assert now is swapped and now.left is right and now.right is left
    assert list(target.place("Pairs").token_ids) == [pair]


@pytest.mark.parametrize("way", REPLACEMENTS)
@pytest.mark.parametrize("other", ["of another token of that place", "of another place"])
def test_a_replacement_gives_back_no_net_but_those_of_the_token_it_replaces(way, other):
    """The new pair carries a net the replaced pair does not, and one it does."""
    left, right, elsewhere, beside = crate(1), crate(2), crate(3), crate(4)
    target = store(elsewhere)
    pair, _other = NestedNets.put(
        target, "Pairs", [Pair(left=left, right=right), Pair(left=beside, right=crate(5))],
    )
    before = marking(target)
    foreign, where = {
        "of another token of that place": (beside, "in place 'Pairs' of net 'Store'"),
        "of another place": (elsewhere, "in place 'Racks' of net 'Store'"),
    }[other]
    with pytest.raises(ValueError) as refused:
        REPLACEMENTS[way](target, "Pairs", pair, Pair(left=foreign, right=right))
    act = "a replacement" if way == "a replacement" else "a Replace"
    assert str(refused.value) == rests_words(f"{act} at place 'Pairs'", where).replace(
        "net: 1", "Pair() ⊂ left: 1, right: 1",
    )
    assert marking(target) == before


@pytest.mark.parametrize("way", REPLACEMENTS)
def test_a_replacement_gives_back_the_net_of_the_token_it_replaces_once(way):
    left = crate(1)
    target = store()
    [pair] = NestedNets.put(target, "Pairs", [Pair(left=left, right=crate(2))])
    before = marking(target)
    with pytest.raises(ValueError, match="enters with a net given twice, net 'Crate'"):
        REPLACEMENTS[way](target, "Pairs", pair, Pair(left=left, right=left))
    assert marking(target) == before


@pytest.mark.parametrize("way", REPLACEMENTS)
def test_a_replacement_of_a_token_a_firing_took_does_not_give_its_net_back(way):
    """``Hold`` has taken the box: its place does not hold it, so nothing is replaced."""
    held = crate(1)
    target = boxes(held, hold="take")
    [box] = target.place("Boxes").token_ids
    reserved = asyncio.run(NetOperations.fire(target, "Hold"))
    assert reserved is not None and target.place("Boxes").tokens == []
    act = "a replacement" if way == "a replacement" else "a Replace"
    with pytest.raises(ValueError) as refused:
        REPLACEMENTS[way](target, "Boxes", box, Box(label="new", net=held))
    assert str(refused.value) == taken_words(f"{act} at place 'Boxes'", reserved.id, "Boxes").replace(
        "net: 1", "Box(label='new') ⊂ net: 1",
    ).removesuffix(".") + f"; also, place 'Boxes' holds no token {box}"
    assert target.place("Boxes").tokens == [] and Containment.outermost(held) is target


@pytest.mark.parametrize("way", REPLACEMENTS)
def test_a_replacement_of_a_token_a_firing_reads_is_refused_as_any_replacement_of_it(way):
    held = crate(1)
    target = boxes(held, hold="read")
    [box] = target.place("Boxes").token_ids
    [old] = target.place("Boxes").tokens
    assert asyncio.run(NetOperations.fire(target, "Hold")) is not None
    for new in (Box(label="new", net=held), Box(label="new", net=crate(2))):
        with pytest.raises(HeldByFiringError, match="reads a token there"):
            REPLACEMENTS[way](target, "Boxes", box, new)
        assert target.place("Boxes").tokens[0] is old and old.net is held


def test_a_settokens_gives_back_a_net_of_its_place_once():
    kept, dropped = crate(1), crate(2)
    target = store(dropped, kept)
    before = marking(target)
    with pytest.raises(ValueError) as refused:
        drain(target, SetTokens("Racks", [kept, kept]))
    assert str(refused.value) == (
        "a SetTokens at place 'Racks' is refused: a token that carries a net, net: 1, enters with a net given "
        f"twice, net 'Crate': {WHY}. Use a copy the second time, NestedNets.duplicate(token)."
    )
    assert marking(target) == before
    drain(target, SetTokens("Racks", [kept]))
    assert target.place("Racks").tokens == [kept] and Containment.outermost(kept) is target


def test_a_firing_puts_a_net_in_one_place_when_one_puts_it_in_another_while_it_runs():
    """``Hold`` runs on a thread while the program puts the crate it took elsewhere."""
    began, gate = threading.Event(), threading.Event()

    def hold(crate: Net) -> PassOn[Net]:
        began.set()
        assert gate.wait(5), "the test never opened the gate"
        return PassOn(crate)

    held = crate(1)
    home, target = store(held, template="Home", hold=hold), store()

    async def go() -> None:
        firing = await NetOperations.fire(home, "Hold")
        assert firing is not None and await asyncio.to_thread(began.wait, 5)
        try:
            with pytest.raises(ValueError) as refused:
                NestedNets.put(target, "Racks", [held])
            assert str(refused.value) == taken_words("a put into place 'Racks'", firing.id)
        finally:
            gate.set()
        await NetOperations.wait(home, [firing])

    asyncio.run(go())
    assert home.place("Shelves").tokens == [held] and target.place("Racks").tokens == []


def test_a_net_the_net_around_took_at_a_port_names_that_firing():
    """``Unload``, of the yard, takes the crate at the port ``Dock`` of its subnet."""
    held = crate(1)
    dock = NetOperations.build(
        [Place("Dock", Net, [held], nested=True, port=True, stepping="passive")], exposed=True, template="Dock",
    )
    yard = NetOperations.build([
        SubnetPlace("Bay", dock), Place("Shelves", Net, nested=True, stepping="passive"),
        Transition("Unload", lambda crate: PassOn(crate), inputs=[Arcs.take("crate", Port("Bay", "Dock"))],
                   outputs=[Arcs.output("shelf", "Shelves", passes_on="crate")], waits_for_launch=True),
    ], exposed=True, template="Yard")
    reserved = asyncio.run(NetOperations.fire(yard, "Unload"))
    assert reserved is not None and dock.place("Dock").tokens == []
    with pytest.raises(ValueError) as refused:
        NestedNets.put(store(), "Racks", [held])
    assert str(refused.value) == taken_words("a put into place 'Racks'", reserved.id).replace(
        "transition 'Hold' of net 'Home'", "transition 'Unload' of net 'Yard'",
    )


def test_an_observer_told_as_a_firing_lands_cannot_put_the_net_it_moves():
    """``Move`` takes the crate, cancelling what is reserved in it, ``Wait``'s firing, and
    passes it on. An observer told of that cancel, as ``Move`` lands, puts the crate
    elsewhere: refused, so the crate lands in ``Shelves`` alone."""
    held = NetOperations.build([
        Place("Items", int, [1]), Place("Out", int),
        Transition("Wait", lambda item: item, inputs=[Arcs.take("item", "Items")], outputs=[Arcs.output("o", "Out")],
                   waits_for_launch=True, inline=True),
    ], exposed=True, template="Crate")
    home = NetOperations.build([
        Place("Racks", Net, [held], nested=True, stepping="passive"),
        Place("Shelves", Net, nested=True, stepping="passive"),
        Transition("Move", lambda crate: PassOn(crate), inputs=[Arcs.take("crate", "Racks", cancels_reserved=True)],
                   outputs=[Arcs.output("shelf", "Shelves", passes_on="crate")], inline=True),
    ], exposed=True, template="Home")
    other = store()
    assert asyncio.run(NetOperations.fire(held, "Wait")) is not None
    refused: list[BaseException] = []

    def watch(event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, Failed):
            try:
                NestedNets.put(other, "Racks", [held])
            except ValueError as error:
                refused.append(error)

    NetOperations.observe(home, watch, inside=True)
    assert asyncio.run(NetOperations.fire(home, "Move", wait=True)) is not None
    assert [str(error) for error in refused] == [
        "a put into place 'Racks' is refused: a token that carries a net, net: 1, enters with a net that a firing "
        f"holds, net 'Crate', taken with its token by a firing of net 'Home': {WHY}. Once that firing has ended, "
        f"take it out of whichever place holds it then, or {COPY}."
    ]
    assert home.place("Shelves").tokens == [held] and other.place("Racks").tokens == []


def test_a_net_a_firing_consumed_may_be_put():
    """``Scrap`` takes the crate and gives nothing back: the program, which kept it, may
    put it, though the store it left looks no different."""
    held = crate(1)
    home = NetOperations.build([
        Place("Racks", Net, [held], nested=True, stepping="passive"),
        Transition("Scrap", lambda crate: None, inputs=[Arcs.take("crate", "Racks")], inline=True),
    ], exposed=True, template="Home")
    assert asyncio.run(NetOperations.fire(home, "Scrap", wait=True)) is not None
    target = store()
    NestedNets.put(target, "Racks", [held])
    assert target.place("Racks").tokens == [held] and Containment.outermost(held) is target


def test_a_refused_command_is_dropped_and_said_where_not_strict(caplog):
    held = crate(1)
    home, target = store(held, template="Home"), store()
    with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
        assert drain(target, Extend("Racks", [held]), strict=False) == 0
    assert target.place("Racks").tokens == [] and Containment.outermost(held) is home
    assert caplog.messages == [
        f"dropping refused command: {rests_words('an Extend at place ' + repr('Racks'), 'in place ' + repr('Racks') + ' of net ' + repr('Home'))}"
    ]


def test_a_control_that_gives_a_net_that_rests_in_a_place_is_refused_as_its_command_is_applied():
    held = crate(1)
    target = store(shelved=(held,))
    again = ControlSpec.inject("Racks", lambda _value, net: net.place("Shelves").tokens[0], label="Again")
    ctx = RunContext(net=target, inbox=asyncio.Queue(), strict=True)
    assert apply_control(ctx, again, None) is not None
    with pytest.raises(ValueError) as refused:
        Runner.drain_inbox(ctx)
    assert str(refused.value) == rests_words("an Extend at place 'Racks'", "in place 'Shelves' of net 'Store'")
    assert target.place("Racks").tokens == [] and target.place("Shelves").tokens == [held]


class TestABuild:

    def test_a_token_whose_net_rests_in_a_place(self):
        held = crate(1)
        home = store(held, template="Home")
        with pytest.raises(ValueError) as refused:
            store(held, template="Other")
        assert (
            "a token of place 'Racks' that carries a net, net: 1, enters with a net that rests in a place, net "
            f"'Crate', in place 'Racks' of net 'Home': {WHY}. Take it out of its place first, or {COPY}."
        ) in str(refused.value)
        assert home.place("Racks").tokens == [held] and Containment.outermost(held) is home

    def test_a_token_whose_net_a_reserved_firing_took(self):
        held = crate(1)
        home = store(held, template="Home", hold="reserved")
        reserved = asyncio.run(NetOperations.fire(home, "Hold"))
        assert reserved is not None
        with pytest.raises(ValueError) as refused:
            store(shelved=(held,), template="Other")
        assert (
            "a token of place 'Shelves' that carries a net, net: 1, enters with a net that a firing holds, net "
            f"'Crate', taken with its token by firing {reserved.id} of transition 'Hold' of net 'Home': {WHY}."
        ) in str(refused.value)

    @pytest.mark.parametrize("where", ["one place", "two places", "a place and a subnet place"])
    def test_a_net_given_twice(self, where):
        twice = crate(1)
        places: list[Any] = {
            "one place": [Place("Racks", Net, [twice, twice], nested=True)],
            "two places": [Place("Racks", Net, [twice], nested=True), Place("Shelves", Net, [twice], nested=True)],
            "a place and a subnet place": [Place("Racks", Net, [twice], nested=True), SubnetPlace("Bay", twice)],
        }[where]
        with pytest.raises(ValueError) as refused:
            NetOperations.build(places, exposed=True)
        if where == "a place and a subnet place":
            assert (
                "the subnet of subnet place 'Bay', net 'Crate', is given to the net built twice: a net rests in one "
                "place. Give the subnet place a net of its own"
            ) in str(refused.value)
        else:
            second = "Racks" if where == "one place" else "Shelves"
            assert (
                f"a token of place {second!r} that carries a net, net: 1, enters with a net given twice, net 'Crate': "
                f"{WHY}. Use a copy the second time, NestedNets.duplicate(token)."
            ) in str(refused.value)
        assert Containment.outermost(twice) is twice

    def test_a_token_whose_net_is_the_subnet_of_a_subnet_place(self):
        held = crate(1)
        depot = NetOperations.build([SubnetPlace("Bay", held)], exposed=True, template="Depot")
        with pytest.raises(ValueError, match="as the subnet of subnet place 'Bay' of net 'Depot'"):
            store(held, template="Other")
        assert depot.subnet("Bay") is held


class TestALanding:

    @staticmethod
    def maker(held: Net) -> Net:
        """``Make`` takes a seed and gives a new token, ``held``."""
        return NetOperations.build([
            Place("Seed", int, [1]), Place("Racks", Net, nested=True, stepping="passive"),
            Transition("Make", lambda seed: held, inputs=[Arcs.take("seed", "Seed")],
                       outputs=[Arcs.output("made", "Racks")], inline=True),
        ], exposed=True, template="Maker")

    def test_a_new_token_that_carries_a_net_a_firing_holds_fails_the_firing(self):
        held = crate(1)
        home = store(held, template="Home", hold="reserved")
        reserved = asyncio.run(NetOperations.fire(home, "Hold"))
        assert reserved is not None
        maker = self.maker(held)
        made = asyncio.run(NetOperations.fire(maker, "Make", wait=True))
        assert made is not None and made.outcome is not None and not made.outcome.landed
        error = made.outcome.error
        assert isinstance(error, TransitionFailedError) and str(error.__cause__) == (
            "a token that carries a net, net: 1, lands with a net that a firing holds, net 'Crate', taken with its "
            f"token by firing {reserved.id} of transition 'Hold' of net 'Home': a new token carries a net the "
            "transition function built, or the net of a token its firing took"
        )
        assert maker.place("Seed").tokens == [1] and maker.place("Racks").tokens == []
        asyncio.run(NetOperations.launch(home, "Hold", wait=True))
        assert home.place("Shelves").tokens == [held]

    def test_a_new_token_that_carries_a_net_that_rests_in_a_place_says_where(self):
        held = crate(1)
        home = store(held, template="Home")
        made = asyncio.run(NetOperations.fire(self.maker(held), "Make", wait=True))
        assert made is not None and made.outcome is not None and made.outcome.error is not None
        assert str(made.outcome.error.__cause__) == (
            "a token that carries a net, net: 1, lands with a net that rests in a place, net 'Crate', in place "
            "'Racks' of net 'Home': a new token carries a net the transition function built, or the net of a token "
            "its firing took"
        )
        assert home.place("Racks").tokens == [held]


class TestAPutLooksAtNothingButItsTokens:

    @staticmethod
    def shelf(*tokens: Counted, observed: bool = False) -> Net:
        """``Racks`` holds the tokens; ``observed``, the net keeps its record of events."""
        return NetOperations.build(
            [Place("Racks", Counted, list(tokens), nested=True, stepping="passive")], exposed=True, template="Shelf",
            record_events=observed,
        )

    def test_a_put_asks_no_other_token_of_either_place_for_its_nets(self):
        home = [Counted(crate(n)) for n in range(3)]
        there = [Counted(crate(n)) for n in range(3)]
        left, right = self.shelf(*home), self.shelf(*there)
        fresh = Counted(crate(9))
        asked = [token.asked for token in home + there]
        NestedNets.put(right, "Racks", [fresh])
        assert [token.asked for token in home + there] == asked
        assert left.place("Racks").tokens == home and right.place("Racks").tokens == [*there, fresh]

    @pytest.mark.parametrize("observed", [False, True], ids=["unobserved", "observed"])
    @pytest.mark.parametrize("out", ["a take", "a removal", "a replacement", "a Replace", "a SetTokens", "a Remove"])
    def test_a_net_taken_out_costs_its_put_no_look_at_the_place_it_left(self, out, observed):
        """The program takes the oldest of three out, by ``out``, of a net that keeps its
        record of events or not: the tokens the place holds then are not asked for their
        nets as it is put again."""
        home = [Counted(crate(n)) for n in range(3)]
        left, right = self.shelf(*home, observed=observed), self.shelf()
        oldest = left.place("Racks").token_ids[0]
        if out == "a take":
            NestedNets.take(left, "Racks")
        elif out == "a removal":
            NestedNets.remove(left, "Racks", oldest)
        elif out == "a replacement":
            NestedNets.replace(left, "Racks", oldest, Counted(crate(7)))
        elif out == "a Replace":
            drain(left, Replace("Racks", oldest, Counted(crate(7))))
        elif out == "a Remove":
            drain(left, Remove("Racks", oldest))
        else:
            drain(left, SetTokens("Racks", [Counted(crate(5)), Counted(crate(6))]))
        held = list(left.place("Racks").tokens)
        asked = [token.asked for token in held]
        NestedNets.put(right, "Racks", [home[0]])
        assert [token.asked for token in held] == asked and home[0] not in held
        assert right.place("Racks").tokens == [home[0]]

    @pytest.mark.parametrize("way", REPLACEMENTS)
    def test_a_replacement_that_gives_its_net_back_asks_no_other_token_of_the_place_for_its_nets(self, way):
        home = [Counted(crate(n)) for n in range(3)]
        shelf = self.shelf(*home)
        asked = [token.asked for token in home]
        new = Counted(home[1].net)
        REPLACEMENTS[way](shelf, "Racks", shelf.place("Racks").token_ids[1], new)
        assert [home[0].asked, home[2].asked] == [asked[0], asked[2]]
        assert shelf.place("Racks").tokens == [home[0], new, home[2]]
