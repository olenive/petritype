"""An observer that writes down only what it is told knows, whatever happens out of its sight, what
every net of a tree that is on the road holds (rules/from-outside.md 8).

Two taverns come to an observed town's road and leave it. Each has a till, a cellar as its subnet with
jobs and a keg, and a shelf of small nets, each carried by a token. Any of the nets is changed on the road and
off it: by its own firing, by one of the net around it, by one that fails, by a put or a load. The
observer keeps the ids of the tokens and the number of each place, changes them by each event, and
reads a place only where it is told ``Resynced`` of it. The one gap: a net nobody changed since it was
built says nothing as it arrives, so the observer reads it then. A tavern that nothing changed off the
road says nothing as it comes back."""

import asyncio
from typing import Any

import pytest
from hypothesis import given, strategies as st

from petritype import (
    Arcs, Net, NestedNets, NetOperations, PassOn, Place, Port, QuantitativePlace, Reach, SubnetPlace, Transition,
)
from petritype.core.events import Added, AmountAdded, AmountRemoved, Event, Failed, Landed, Launched, Removed, Reserved, Resynced

pytestmark = pytest.mark.property


def nothing(**_: Any) -> None:
    return None


def fails(**_: Any) -> None:
    raise ValueError("the tap is stuck")


def firing(name: str, *takes: Any, function: Any = nothing, waits: bool = False, outputs: Any = ()) -> Transition:
    return Transition(name, function, inputs=list(takes), outputs=list(outputs), inline=True, waits_for_launch=waits)


def crate() -> Net:
    return NetOperations.build([
        Place("Bottles", int, list(range(30))), firing("Drink", Arcs.take("bottle", "Bottles")),
    ], exposed=True)


def cellar() -> Net:
    return NetOperations.build([
        Place("Jobs", int, list(range(90)), port=True), QuantitativePlace("Keg", "whole", 90, port=True),
        firing("Tap", Arcs.take("job", "Jobs"), Arcs.take("beer", "Keg", amount=1)),
        firing("Stick", Arcs.take("job", "Jobs"), Arcs.take("beer", "Keg", amount=1), function=fails),
    ], exposed=True, template="Cellar")


def uncork(crate: Net) -> PassOn:
    NestedNets.take(crate, "Bottles")
    return PassOn(crate)


def tavern() -> Net:
    port = (Arcs.take("job", Port("Cellar", "Jobs")), Arcs.take("beer", Port("Cellar", "Keg"), amount=1))
    return NetOperations.build([
        Place("Till", int, [7]), SubnetPlace("Cellar", cellar()),
        Place("Shelf", Net, [crate(), crate()], nested=True, stepping="passive"),
        firing("Pour", *port), firing("Spill", *port, function=fails), firing("Order", *port, waits=True),
        firing("Uncork", Arcs.take("crate", "Shelf", reaches=[Reach(place="Bottles", removes=1)]), function=uncork,
               outputs=[Arcs.output("same", "Shelf", passes_on="crate")]),
    ], exposed=True)


Told = tuple[tuple[Any, ...], Event, Net]


class Notebook:
    """What the observer wrote down: what each place holds, by its net's id and its name there, the
    nets it was told of, and those it knows, told of or read."""

    def __init__(self) -> None:
        self.holds: dict[tuple[int, str], Any] = {}
        self.told_of: set[int] = set()
        self.knows: set[int] = set()

    def write(self, told: list[Told], town: Net) -> None:
        """What was told: ``told``, by the events of ``town`` and the nets inside it."""
        for path, event, net in told:
            around = [town]
            for step in path:
                around.append(NestedNets.resolve(around[-1], [step]) if around[-1] is not None else None)
            if net is not town:
                self.told_of |= {each.net_id for each in around[1:]}
                self.knows |= {each.net_id for each in around[1:]}
            self.one(event, net)

    def one(self, event: Event, net: Net) -> None:
        def at(key: Any) -> set:
            return self.holds.setdefault(where(key), set())

        def where(key: Any) -> tuple[int, str]:
            return (net.subnet(key.place).net_id, key.port) if isinstance(key, Port) else (net.net_id, key)

        if isinstance(event, Added):
            at(event.place).add(event.token_id)
            place = net.place_named(event.place)
            if place.nested and event.token_id in place.token_ids:
                self.starts_afresh(place.tokens[place.token_ids.index(event.token_id)])
        elif isinstance(event, Removed):
            at(event.place).remove(event.token_id)
        elif isinstance(event, (Reserved, Launched)):
            for token in event.tokens or ():
                at(token.place).remove(token.id)
        elif isinstance(event, Landed):
            for token in event.produced:
                at(token.place).add(token.id)
        elif isinstance(event, Failed):
            for token in event.put_back:
                at(token.place).add(token.id)
        elif isinstance(event, (AmountAdded, AmountRemoved)):
            self.holds[where(event.place)] = event.level.amount
        elif isinstance(event, Resynced):
            self.holds[where(event.place)] = held(net, event.place)
        for amount in getattr(event, "amounts", ()):
            self.holds[where(amount.place)] = amount.level.amount

    def starts_afresh(self, net: Net) -> None:
        """``net`` came: what was read of it and of the nets inside it, never told of, is dropped."""
        for each in (net, *(inner for _path, inner in every_net(net))):
            if each.net_id not in self.told_of:
                self.knows.discard(each.net_id)
                self.holds = {key: value for key, value in self.holds.items() if key[0] != each.net_id}

    def read(self, net: Net) -> None:
        self.knows.add(net.net_id)
        self.holds |= own_places(net)


def every_net(net: Net) -> list[tuple[Any, Net]]:
    found: list[tuple[Any, Net]] = []
    for step, inner in NestedNets.walk(net):
        found += [(step, inner), *every_net(inner)]
    return found


def held(net: Net, name: str) -> Any:
    place = net.place_named(name)
    return NestedNets.level(net, name).amount if isinstance(place, QuantitativePlace) else set(place.token_ids)


def own_places(net: Net) -> dict[tuple[int, str], Any]:
    """What each place of ``net`` holds, those of the nets inside it left out."""
    return {(net.net_id, place.name): held(net, place.name) for place in net.places if not isinstance(place, SubnetPlace)}


ACTS = ["come or go", "Tap", "Stick", "Pour", "Spill", "Order", "Uncork", "Drink", "pay", "deliver", "load", "a crate moves"]


@given(
    story=st.lists(st.tuples(st.sampled_from(ACTS), st.integers(0, 1)), min_size=1, max_size=20),
    by_firing=st.booleans(),
)
def test_what_it_wrote_down_is_what_every_net_on_the_road_holds(story, by_firing):
    asyncio.run(lived(story, by_firing))


async def lived(story: list[tuple[str, int]], by_firing: bool) -> None:
    town = NetOperations.build([
        Place("Road", Net, nested=True, stepping="passive"), Place("Gone", int),
        firing("Leave", Arcs.take("tavern", "Road"), function=lambda tavern: 1, outputs=[Arcs.output("one", "Gone")]),
    ], exposed=True)
    told: list[Told] = []
    NetOperations.observe(town, lambda event, path, net: told.append((path, event, net)))
    taverns = [tavern(), tavern()]
    notes = Notebook()
    changed: set[int] = set()  # the nets something was changed in, those around it included
    on_the_road: list[int] = []
    out_of_sight = {0: False, 1: False}  # whether each tavern changed since it was last on the road
    for act, which in story:
        net = taverns[which]
        inside, crates = net.subnet("Cellar"), list(net.place("Shelf").tokens)
        touched = {net.net_id}
        told.clear()
        if act == "come or go":
            touched = set()
            if which not in on_the_road:
                NestedNets.put(town, "Road", [net])
                on_the_road.append(which)
                assert out_of_sight[which] or len(told) == 1, "only that it came"
                out_of_sight[which] = False
            elif by_firing:
                assert (await NetOperations.fire(town, "Leave")) is not None  # the oldest there
                on_the_road.pop(0)
            else:
                road = town.place("Road")
                [token] = [token_id for token_id, each in zip(road.token_ids, road.tokens) if each is net]
                NestedNets.remove(town, "Road", token)
                on_the_road.remove(which)
        elif act in ("Tap", "Stick"):
            assert (await NetOperations.fire(inside, act)) is not None
            touched.add(inside.net_id)
        elif act == "Order":
            assert (await NetOperations.fire(net, act)) is not None
            assert (await NetOperations.launch(net, act)) is not None
        elif act in ("Pour", "Spill"):
            assert (await NetOperations.fire(net, act)) is not None
        elif act == "pay":
            NestedNets.put(net, "Till", [1])
        elif act == "deliver":
            NestedNets.put(net, Port("Cellar", "Jobs"), [1])
        elif act == "load":
            inside.import_marking(inside.export_marking())
            touched.add(inside.net_id)
        elif not crates:
            continue
        elif act == "Uncork":
            assert (await NetOperations.fire(net, act)) is not None
            touched.add(crates[0].net_id)
        elif act == "Drink":
            assert (await NetOperations.fire(crates[0], act)) is not None
            touched.add(crates[0].net_id)
        else:
            [moved] = NestedNets.take(net, "Shelf")
            NestedNets.put(taverns[1 - which], "Shelf", [moved])
            touched.add(taverns[1 - which].net_id)
            out_of_sight[1 - which] |= 1 - which not in on_the_road
        out_of_sight[which] |= bool(touched) and which not in on_the_road
        notes.write(told, town)
        for each in on_the_road:
            for there in (taverns[each], *(inner for _path, inner in every_net(taverns[each]))):
                if there.net_id not in notes.knows and there.net_id not in changed | touched:
                    notes.read(there)
                assert there.net_id in notes.knows
                holds = own_places(there)
                assert {key: notes.holds.get(key, set()) for key in holds} == holds
        changed |= touched


SPOTS = ["the road", "an inn that hears", "an inn that records", "an inn no one hears", "another town", "nowhere"]


@given(story=st.lists(
    st.tuples(st.sampled_from(["the road", *SPOTS]), st.sampled_from(["Drink", "Drink inside", "refill", "empty"])),
    min_size=1, max_size=10,
))
def test_what_it_wrote_down_holds_of_a_net_others_heard_of_too(story):
    asyncio.run(moved_about(story, by_firing=False))


@given(story=st.lists(
    st.tuples(st.sampled_from(["the road", *SPOTS]), st.sampled_from(["Drink", "Drink inside", "refill", "empty"])),
    min_size=1, max_size=10,
))
def test_what_it_wrote_down_holds_of_a_net_a_firing_moved_and_wrote_into(story):
    asyncio.run(moved_about(story, by_firing=True))


def bring(source: str, target: str) -> Transition:
    """It takes the cart from ``source``, puts a bottle into it and passes it on to ``target``."""
    def function(cart: Net) -> PassOn:
        NestedNets.put(cart, "Bottles", [9])
        return PassOn(cart)

    return firing(
        f"{source} to {target}", Arcs.take("cart", Port(source, "Road"), reaches=[Reach(place="Bottles", count=1)]),
        function=function, waits=True, outputs=[Arcs.output("same", Port(target, "Road"), passes_on="cart")],
    )


async def moved_about(story: list[tuple[str, str]], by_firing: bool) -> None:
    """A cart with a crate in its hold moves between the road of the observed town, inns that stand on no
    road and a town with an observer of its own, and changes at each stop. It is moved by hand, or
    ``by_firing``, by one of a world around them all that no one observes, which writes into it too."""
    def spot() -> Net:
        return NetOperations.build([Place("Road", Net, nested=True, stepping="passive", port=True)], exposed=True)

    spots = {name: spot() for name in SPOTS}
    world = NetOperations.build([
        *(SubnetPlace(name, each) for name, each in spots.items()),
        *(bring(source, target) for source in SPOTS for target in SPOTS if source != target),
    ], exposed=True) if by_firing else None
    told: list[Told] = []
    NetOperations.observe(spots["the road"], lambda event, path, net: told.append((path, event, net)))
    NetOperations.observe(spots["an inn that hears"], lambda *_told: None)
    NetOperations.observe(spots["another town"], lambda *_told: None)
    spots["an inn that records"].record_events = True
    inside = crate()
    cart = NetOperations.build([
        Place("Bottles", int, [1, 2]), SubnetPlace("Hold", inside), firing("Drink", Arcs.take("bottle", "Bottles")),
    ], exposed=True)
    notes, at = Notebook(), "nowhere"
    NestedNets.put(spots[at], "Road", [cart])
    for act in [act for stop in story for act in stop]:
        told.clear()
        if act == at:
            continue
        if act in SPOTS and world is not None:
            assert (await NetOperations.fire(world, f"{at} to {act}")) is not None
            assert (await NetOperations.launch(world, f"{at} to {act}")) is not None
            at = act
        elif act in SPOTS:
            [cart] = NestedNets.take(spots[at], "Road")
            NestedNets.put(spots[act], "Road", [cart])
            at = act
        elif act in ("Drink", "Drink inside"):
            drinks = cart if act == "Drink" else inside
            if drinks.place("Bottles").tokens:
                assert (await NetOperations.fire(drinks, "Drink")) is not None
        elif act == "refill":
            NestedNets.put(cart, "Bottles", [3])
        else:
            NestedNets.take(inside, "Bottles", len(inside.place("Bottles").tokens))
        notes.write(told, spots["the road"])
        if at != "the road":
            continue
        for there in (cart, inside):
            if there.net_id not in notes.knows:
                # Unchanged since it was built, or since another heard of it: only that it came is told. One
                # that is empty as it first comes has nothing to tell.
                # One that a firing wrote into did change, so all of it is told.
                assert act == "the road" and (len(told) == 1 and not by_firing or not any(own_places(there).values()))
                notes.read(there)
            holds = own_places(there)
            assert {key: notes.holds.get(key, set()) for key in holds} == holds
