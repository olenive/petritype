"""A token is in one place at a time, or held by one firing. Designers and users may rely
on it.

A net a token carries is carried by that token alone. No put, build, load or restore
gives a place a token whose net already rests in a place of any net, that place
included, or that a firing holds, and one call that gives the same net twice is refused.
A program moves a net by taking it out of its place first; whoever wants the same data
in two places puts a copy. A firing moves a net it took on itself: it passes the token
on, or its function returns a new token that carries the net. A call that takes tokens
out of a place may give their nets back to that place in the same call.

Python tells a net apart, and refuses each of these with ``ValueError``, a firing's
landing by failing the firing, nothing changed. It cannot tell
that two tokens that are not nets are one object: put as one object, they are two
tokens, with two ids, that share it. A transition function is handed copies, so only
the program that kept the object can change both.

One case for each way in. A ``Crate`` net goes into ``Store`` nets, whose places hold
nets and are passive, so nothing fires but what a test fires."""

import asyncio
import copy

import pytest

from petritype import (
    Arcs, Extend, Net, NestedNets, NetJson, NetOperations, PassOn, Place, Replace, RunContext, Runner, SetTokens,
    SubnetPlace, Templates, Transition, TransitionFailedError,
)


def crate() -> Net:
    return NetOperations.build([Place("Items", int, [1])], exposed=True, template="One Place Crate")


def store(*racked: Net, waits: bool = False) -> Net:
    """``Racks`` and ``Shelves`` hold nets. ``Move`` takes a crate from ``Racks`` and passes
    it on to ``Shelves``; with ``waits``, it waits for its launch."""
    return NetOperations.build([
        Place("Racks", Net, list(racked), nested=True, stepping="passive"),
        Place("Shelves", Net, nested=True, stepping="passive"),
        Transition("Move", lambda crate: PassOn(crate), inputs=[Arcs.take("crate", "Racks")],
                   outputs=[Arcs.output("shelf", "Shelves", passes_on="crate")], inline=True,
                   waits_for_launch=waits),
    ], exposed=True, template="One Place Store")


def command(net: Net, given) -> None:
    queue: asyncio.Queue = asyncio.Queue()
    queue.put_nowait(given)
    Runner.drain_inbox(RunContext(net=net, inbox=queue, strict=True))


# --- each way in refuses a net that is in a place already -------------------------------------------------


def test_a_put():
    held = crate()
    home, other = store(held), store()
    with pytest.raises(ValueError, match="rests in a place"):
        NestedNets.put(other, "Racks", [held])
    assert home.place("Racks").tokens == [held] and other.place("Racks").tokens == []


def test_a_put_into_the_place_it_is_in():
    held = crate()
    home = store(held)
    with pytest.raises(ValueError, match="rests in a place"):
        NestedNets.put(home, "Racks", [held])
    assert home.place("Racks").tokens == [held]


def test_a_replacement():
    held = crate()
    home, other = store(held), store(crate())
    with pytest.raises(ValueError, match="rests in a place"):
        NestedNets.replace(other, "Racks", other.place("Racks").token_ids[0], held)
    assert home.place("Racks").tokens == [held]


@pytest.mark.parametrize("given", [
    lambda held, other: Extend("Racks", [held]),
    lambda held, other: SetTokens("Racks", [held]),
    lambda held, other: Replace("Racks", other.place("Racks").token_ids[0], held),
], ids=["Extend", "SetTokens", "Replace"])
def test_a_command(given):
    held = crate()
    home, other = store(held), store(crate())
    with pytest.raises(ValueError, match="rests in a place"):
        command(other, given(held, other))
    assert home.place("Racks").tokens == [held]


def test_a_build_with_it_as_a_token():
    held = crate()
    home = store(held)
    with pytest.raises(ValueError, match="rests in a place"):
        store(held)
    assert home.place("Racks").tokens == [held]


def test_a_build_with_it_as_a_subnet():
    held = crate()
    home = store(held)
    with pytest.raises(ValueError, match="a net rests in one place"):
        NetOperations.build([SubnetPlace("Bay", held)])
    assert home.place("Racks").tokens == [held]


def test_a_load_and_a_restore_give_new_nets():
    """A load reads JSON, so the nets it gives are new; a net itself is no JSON."""
    Templates.register("One Place Crate", crate)
    Templates.register("One Place Store", store)
    try:
        held = crate()
        home = store(held)
        restored = NetJson.restore(NetJson.save(home))
        [again] = restored.place("Racks").tokens
        assert again is not held and home.place("Racks").tokens == [held]
        with pytest.raises(ValueError, match="not plain JSON"):
            store().import_marking({"Racks": [held]})
    finally:
        Templates.forget("One Place Crate")
        Templates.forget("One Place Store")


def test_a_firing_that_returns_a_new_token_carrying_it():
    held = crate()
    home = store(held)
    maker = NetOperations.build([
        Place("Seed", int, [1]), Place("Racks", Net, nested=True, stepping="passive"),
        Transition("Make", lambda seed: held, inputs=[Arcs.take("seed", "Seed")],
                   outputs=[Arcs.output("made", "Racks")], inline=True),
    ], exposed=True)
    made = asyncio.run(NetOperations.fire(maker, "Make", wait=True))
    assert made is not None and made.outcome is not None
    assert isinstance(made.outcome.error, TransitionFailedError) and "rests in a place" in str(
        made.outcome.error.__cause__,
    )
    assert maker.place("Racks").tokens == [] and home.place("Racks").tokens == [held]


def test_a_net_a_firing_holds():
    held = crate()
    home = store(held, waits=True)
    assert asyncio.run(NetOperations.fire(home, "Move")) is not None
    other = store()
    with pytest.raises(ValueError, match="that a firing holds"):
        NestedNets.put(other, "Racks", [held])
    assert other.place("Racks").tokens == []


def test_one_call_that_gives_a_net_twice():
    twice = crate()
    other = store()
    with pytest.raises(ValueError, match="given twice"):
        NestedNets.put(other, "Racks", [twice, twice])
    assert other.place("Racks").tokens == []


# --- a call that takes a token out may give its net back --------------------------------------------------


def test_a_settokens_may_give_back_a_net_its_place_held():
    kept, dropped = crate(), crate()
    home = store(dropped, kept)
    command(home, SetTokens("Racks", [kept]))
    assert home.place("Racks").tokens == [kept]


class Box:
    """A token that carries a net, with a label of its own."""

    def __init__(self, label: str, crate: Net) -> None:
        self.label, self.crate = label, crate

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"crate": self.crate}


@pytest.mark.parametrize("replace", [
    NestedNets.replace, lambda net, place, token, new: command(net, Replace(place, token, new)),
], ids=["NestedNets.replace", "Replace"])
def test_a_replacement_may_give_back_the_net_of_the_token_it_replaces(replace):
    held = crate()
    home = NetOperations.build([
        Place("Boxes", Box, [Box("first", crate()), Box("old", held)], nested=True, stepping="passive"),
    ], exposed=True)
    first, box = home.place("Boxes").token_ids
    replace(home, "Boxes", box, Box("new", held))
    assert [(each.label, each.crate is held) for each in home.place("Boxes").tokens] == [("first", False), ("new", True)]
    assert list(home.place("Boxes").token_ids) == [first, box], "the token keeps its id and its position"
    with pytest.raises(ValueError, match="rests in a place"):
        replace(home, "Boxes", first, Box("another", held))


# --- how a net moves, and how the same data is in two places ----------------------------------------------


def test_taken_out_first_it_may_be_put():
    held = crate()
    home, other = store(held), store()
    assert NestedNets.take(home, "Racks") == [held]
    NestedNets.put(other, "Racks", [held])
    assert other.place("Racks").tokens == [held] and home.place("Racks").tokens == []


def test_a_copy_may_be_put():
    held = crate()
    home, other = store(held), store()
    NestedNets.put(other, "Racks", [NestedNets.duplicate(held), copy.deepcopy(held)])
    first, second = other.place("Racks").tokens
    assert first is not held and second is not held and home.place("Racks").tokens == [held]
    assert first.place("Items").tokens == [1]


def test_a_firing_moves_a_net_it_took_by_passing_it_on_or_in_a_new_token():
    held = crate()
    home = store(held)
    assert asyncio.run(NetOperations.fire(home, "Move", wait=True)) is not None
    assert home.place("Shelves").tokens == [held]
    boxed = crate()
    boxes = NetOperations.build([
        Place("Racks", Net, [boxed], nested=True, stepping="passive"),
        Place("Boxes", Net, nested=True, stepping="passive"),
        Transition("Box", lambda crate: crate, inputs=[Arcs.take("crate", "Racks")],
                   outputs=[Arcs.output("box", "Boxes")], inline=True),
    ], exposed=True)
    assert asyncio.run(NetOperations.fire(boxes, "Box", wait=True)) is not None
    assert boxes.place("Boxes").tokens == [boxed], "a new token, its id new, that carries the net it took"


# --- tokens that are not nets ---------------------------------------------------------------------------


class Label:
    """A token that is not a net, and not frozen."""

    def __init__(self, text: str) -> None:
        self.text = text


def test_two_tokens_that_are_not_nets_may_share_one_object_and_a_transition_function_is_handed_copies():
    label = Label("fragile")
    seen: list[Label] = []

    def stamp(label: Label) -> Label:
        seen.append(label)
        label.text = "stamped"
        return label

    net = NetOperations.build([
        Place("Labels", Label), Place("Stamped", Label),
        Transition("Stamp", stamp, inputs=[Arcs.take("label", "Labels")], outputs=[Arcs.output("out", "Stamped")],
                   inline=True),
    ], exposed=True)
    first, second = NestedNets.put(net, "Labels", [label, label])
    one, two = net.place("Labels").tokens
    assert first != second and one is two is label, "two tokens, with two ids, that share one object"
    label.text = "kept"
    assert [each.text for each in net.place("Labels").tokens] == ["kept", "kept"], (
        "the program that kept it changes both"
    )
    assert asyncio.run(NetOperations.fire(net, "Stamp", wait=True)) is not None
    [stamped] = net.place("Stamped").tokens
    assert stamped is seen[0] and stamped is not label and stamped.text == "stamped", "the function changed a copy"
    assert net.place("Labels").tokens == [label] and list(net.place("Labels").token_ids) == [second]
    assert label.text == "kept", "the token left is the object the program kept"
