"""A token's keys are worked out once, as it lands in its place, and kept while it
rests there: every read uses the kept keys. They are worked out again on a
replacement, and on a change in a net the token carries, at any depth, for each
carrier on the way outward. Where that working out fails, the change stands and
every later read of the token's keys fails as it did before keys were kept."""

import asyncio
import math
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))

from petritype import petri_net  # noqa: E402
from petritype.core.filters import Filters  # noqa: E402
from petritype.core.keys import Key, Query  # noqa: E402
from petritype.core.net_components import Arcs, NestedNets, Net, NetOperations, Place, Transition  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402


def run(coroutine):
    return asyncio.run(coroutine)


# --- a key that cannot be worked out again after a carried net changed -----------------------------


def level_of(tank: Net) -> float:
    """The level of a tank, the sum of its ``Level`` tokens: below empty it raises,
    above 100 it is of the wrong kind, and at exactly 50 it is not finite."""
    total = sum(tank.place_named("Level").tokens)
    if total < 0:
        raise RuntimeError("a tank below empty")
    if total > 100:
        return "overflowing"  # type: ignore[return-value]
    if total == 50:
        return math.inf
    return float(total)


def drain(tank: Net) -> None:
    return None


@petri_net(name="tanks")
def tanks() -> Net:
    """One tank in ``Tanks``, whose ``level`` reads into the net it carries and
    whose ``kind`` does not; ``Drain`` takes a tank its filter on ``level`` keeps."""
    return NetOperations.build([
        Place("Tanks", Net, [NetOperations.build([Place("Level", int, [1])], exposed=True)], nested=True,
              stepping="passive", keys={"level": level_of, "kind": Key(lambda tank: "tank", kind=str)}),
        Transition("Drain", drain, inputs=[Arcs.take("tank", "Tanks", filter=Filters.at_least("level", 0.0))]),
    ], exposed=True)


UNREADABLE = [
    (-10, RuntimeError, "a tank below empty"),
    (200, TypeError, "key 'level' of a token in 'Tanks' is str; the key is declared a number with a fraction (float)"),
    (49, ValueError, "key 'level' of a token in 'Tanks' is inf; a key with a fraction is a finite number"),
]


class TestAKeyThatCannotBeWorkedOutAgain:
    """Which change should be refused is not decided: the change stands, and every
    later read of the token's keys fails with the error, and the words, it failed
    with before keys were kept, until they can be worked out again."""

    @pytest.mark.parametrize(("amount", "kind", "words"), UNREADABLE)
    def test_the_change_stands_and_every_read_of_the_token_s_keys_fails_as_before(self, amount, kind, words):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel

        net = tanks()
        place = net.place_named("Tanks")
        tank = place.tokens[0]
        assert NestedNets.put(tank, "Level", [amount]) == [2], "the change is accepted"
        assert len(place.tokens) == 1
        reads = [
            lambda: Query.matches(net),
            lambda: Query.matches(net, Filters.equal("kind", "tank")),
            lambda: Query.distinct(net, "level"),
            lambda: NodeLabel.default_place(place, str, Filters.equal("kind", "tank"), net.params),
            lambda: run(NetOperations.fire(net, "Drain", wait=True)),
        ]
        for read in reads:
            with pytest.raises(kind) as raised:
                read()
            assert str(raised.value) == words
            assert raised.value.__cause__ is None
        assert Query.distinct(net, "kind") == ["tank"], "a key read alone, that can be worked out, still is"
        assert len(place.tokens) == 1, "the firing took nothing"

    @pytest.mark.parametrize(("amount", "refusal", "words"), [
        (-10, ValidationError, "key 'level' of a token in 'Tanks' cannot be read: its function raised RuntimeError: "
                               "a tank below empty"),
        (200, TypeError, "key 'level' of a token in 'Tanks' is str; the key is declared a number with a fraction "
                         "(float)"),
        (49, ValidationError, "key 'level' of a token in 'Tanks' is inf; a key with a fraction is a finite number"),
    ])
    def test_a_net_built_with_a_seed_whose_net_changed_so_its_key_cannot_be_read_is_refused(
        self, amount, refusal, words,
    ):
        """As before keys were kept: the seed was checked as its place was built, and
        is checked again as its net is, its net having changed in between."""
        tank = NetOperations.build([Place("Level", int, [1])], exposed=True)
        place = Place("Tanks", Net, [tank], nested=True, stepping="passive", keys={"level": level_of})
        NestedNets.put(tank, "Level", [amount])
        with pytest.raises(refusal) as refused:
            NetOperations.build([place], exposed=True)
        assert words in str(refused.value)

    def test_once_the_keys_can_be_worked_out_again_they_are_read(self):
        net = tanks()
        place = net.place_named("Tanks")
        tank = place.tokens[0]
        [token_id] = NestedNets.put(tank, "Level", [-10])
        with pytest.raises(RuntimeError, match="a tank below empty"):
            Query.matches(net)
        NestedNets.remove(tank, "Level", token_id)
        [match] = Query.matches(net)
        assert match.keys == {"level": 1.0, "kind": "tank"}
        assert Query.distinct(net, "level") == [1.0]

    @pytest.mark.parametrize(("amount", "kind", "words"), UNREADABLE)
    def test_the_wire_sends_no_keys_for_the_token_and_a_read_by_its_keys_fails(self, amount, kind, words):
        owner = Owner(Registry.from_factories([tanks]))
        sent = 0

        async def send(method, params=None):
            nonlocal sent
            sent += 1
            out = await owner.handle({"id": str(sent), "method": method, "params": params or {}})
            return list(out.lines)[-1]

        async def go():
            await send("load", {"net": "tanks"})
            token = (await send("get_state"))["result"]["marking"]["places"]["Tanks"]["tokens"][0]
            assert token["keys"] == {"level": 1.0, "kind": "tank"}
            nested_id = token["nets"][0]["nested_id"]
            assert (await send("inject", {"place": "Level", "nested_id": nested_id, "token": amount}))["result"]
            token = (await send("get_state"))["result"]["marking"]["places"]["Tanks"]["tokens"][0]
            assert token["keys"] == {}
            [match] = (await send("query"))["result"]["matches"]
            assert match["token"]["keys"] == {}
            assert (await send("distinct", {"key": "kind"}))["result"]["values"] == ["tank"]
            for method, params in [
                ("query", {"filter": {"function": "equal", "key": "kind", "value": "tank"}}),
                ("distinct", {"key": "level"}),
            ]:
                failed = (await send(method, params))["error"]
                assert failed == {"message": f"{kind.__name__}: {words}", "code": "internal"}

        run(go())


# --- each key function is asked once per token landed, and by no read ---------------------------


class Asked:
    """Key functions that note each token they are asked of."""

    def __init__(self) -> None:
        self.of: list = []

    def size(self, crate: int) -> int:
        self.of.append(crate)
        return crate

    def crates(self, net: Net) -> int:
        """The crates a net holds, in its ``Crates`` and in the nets in its ``Bays``."""
        self.of.append(net.net_id)
        inside = sum(len(bay.place_named("Crates").tokens) for bay in net.place_named("Bays").tokens) \
            if net.place_named("Bays") is not None else 0
        return len(net.place_named("Crates").tokens) + inside if net.place_named("Crates") is not None else inside


def ship(crate: int) -> int:
    return crate


def broken(crate: int) -> int:
    raise RuntimeError("the crane broke")


def yard(asked: Asked, waits: bool = False, function=ship) -> Net:
    """``Crates`` and ``Shipped``, both keyed by size; ``Ship`` takes the oldest crate
    of size 2 or more into ``Shipped``."""
    size = Key(asked.size, kind=int)
    return NetOperations.build([
        Place("Crates", int, [1, 2, 3], keys={"size": size}),
        Place("Shipped", int, keys={"size": size}),
        Transition("Ship", function, inputs=[Arcs.take("crate", "Crates", filter=Filters.at_least("size", 2))],
                   outputs=[Arcs.output("out", "Shipped")], waits_for_launch=waits),
    ], exposed=True)


def commanded(net: Net, command) -> int:
    """``command`` applied to ``net`` by the runtime, as a program drains its input."""
    from petritype import RunContext, Runner

    ctx = RunContext(net=net, inbox=asyncio.Queue())
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(command)
    return Runner.drain_inbox(ctx)


@pytest.mark.counts_calls
class TestEachKeyFunctionIsAskedOncePerTokenLanded:

    def test_a_seed_a_put_a_firing_a_load_and_a_command_ask_once_per_token_landed(self):
        from petritype import Extend, NetJson

        asked = Asked()
        net = yard(asked)
        assert asked.of == [1, 2, 3], "a seed, as its place is built, and not again as the net is"
        NestedNets.put(net, "Crates", [4, 5])
        assert asked.of[3:] == [4, 5]
        run(NetOperations.fire(net, "Ship", wait=True))
        assert asked.of[5:] == [2], "the crate the firing lands in Shipped, and nothing for its arc's filter"
        commanded(net, Extend("Crates", [6]))
        assert asked.of[6:] == [6]
        del asked.of[:]
        saved = NetJson.save(net)
        assert asked.of == [], "a save asks nothing"
        NetJson.load_into(net, saved)
        assert sorted(asked.of) == [1, 2, 3, 4, 5, 6], "a load lands each token once"

    def test_a_replacement_asks_again_for_the_token_it_puts(self):
        asked = Asked()
        net = yard(asked)
        del asked.of[:]
        NestedNets.replace(net, "Crates", net.place_named("Crates").token_ids[0], 7)
        assert asked.of == [7]
        [match, *_rest] = Query.matches(net, places=["Crates"])
        assert match.keys == {"size": 7}

    def test_queries_a_binding_search_and_a_drawing_ask_nothing(self):
        from petritype import TransitionStatuses

        asked = Asked()
        net = yard(asked)
        del asked.of[:]
        assert [match.keys for match in Query.matches(net)] == [{"size": 1}, {"size": 2}, {"size": 3}]
        assert [match.token for match in Query.matches(net, Filters.equal("size", 2))] == [2]
        assert Query.distinct(net, "size") == [1, 2, 3]
        assert TransitionStatuses.of_net(net)["Ship"].enabling.enabled
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz

        crates = net.place_named("Crates")
        assert NodeLabel.default_place(crates, str, Filters.at_least("size", 2), net.params).splitlines()[1:] == [
            "(int) 2 / 3", "2", "3", "(1 hidden by filter)",
        ]
        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net, str, Filters.at_least("size", 2))
        node_attrs(crates)
        assert asked.of == []

    def test_the_wire_asks_nothing(self):
        asked = Asked()

        @petri_net(name="counted-yard")
        def counted_yard() -> Net:
            return yard(asked)

        owner = Owner(Registry.from_factories([counted_yard]))
        sent = 0

        async def send(method, params=None):
            nonlocal sent
            sent += 1
            out = await owner.handle({"id": str(sent), "method": method, "params": params or {}})
            return list(out.lines)[-1]

        async def go():
            await send("load", {"net": "counted-yard"})
            del asked.of[:]
            state = (await send("get_state"))["result"]
            assert [token["keys"] for token in state["marking"]["places"]["Crates"]["tokens"]] == [
                {"size": 1}, {"size": 2}, {"size": 3},
            ]
            big = {"function": "at_least", "key": "size", "value": 2}
            assert (await send("query", {"filter": big}))["result"]["count"] == 2
            assert (await send("distinct", {"key": "size"}))["result"]["values"] == [1, 2, 3]
            assert "result" in await send("set_filter", {"filter": big})
            assert (await send("get_place_tokens", {"place": "Crates"}))["result"]["matching"] == 2
            assert asked.of == []
            assert (await send("inject", {"place": "Crates", "token": 9}))["result"]
            assert asked.of == [9], "an inject lands the token, once"

        run(go())

    def test_a_reservation_a_save_a_drawing_and_a_put_back_ask_nothing(self):
        from petritype import NetJson

        asked = Asked()
        net = yard(asked, waits=True)
        del asked.of[:]
        handle = run(NetOperations.fire(net, "Ship"))
        assert handle.reserved and net.place_named("Crates").tokens == [1, 3]
        assert NetJson.save(net)["marking"]["Crates"] == [1, 2, 3]
        [reservation] = NetOperations.firings_reserved(net)
        assert reservation.keys == ({"size": 2},), "the keys the token was taken with"
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net, str, Filters.at_least("size", 2))
        assert "2 / 3" in node_attrs(net.place_named("Crates"))["label"]
        run(NetOperations.cancel_in_flight(net))
        assert net.place_named("Crates").tokens == [1, 2, 3]
        assert asked.of == []
        assert [match.keys for match in Query.matches(net, places=["Crates"])] == [{"size": 1}, {"size": 2}, {"size": 3}]

    def test_a_failed_firing_puts_back_what_it_took_with_its_keys(self):
        asked = Asked()
        net = yard(asked, function=broken)
        del asked.of[:]
        firing = run(NetOperations.fire(net, "Ship", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "transition_function"
        assert net.place_named("Crates").tokens == [1, 2, 3]
        assert Query.distinct(net, "size") == [1, 2, 3]
        assert asked.of == []

    def test_a_copy_a_pickle_and_a_duplicate_keep_the_keys_and_ask_nothing(self):
        import copy
        import pickle

        net = NetOperations.build([
            Place("Crates", int, [1, 2, 3], keys={"size": counted_size}),
            Place("Tanks", Net, [NetOperations.build([Place("Level", int, [4])], exposed=True)], nested=True,
                  stepping="passive", keys={"level": counted_level}),
        ], exposed=True)
        COUNTED.clear()
        for other in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
            assert [match.keys for match in Query.matches(other)] == [
                {"size": 1}, {"size": 2}, {"size": 3}, {"level": 4},
            ]
        tank = net.place_named("Tanks").tokens[0]
        NestedNets.replace(net, "Tanks", net.place_named("Tanks").token_ids[0], NestedNets.duplicate(tank))
        assert COUNTED == ["level"], "the replacement lands the duplicate"
        COUNTED.clear()
        for other in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
            [kept] = Query.matches(other, places=["Tanks"])
            NestedNets.put(kept.token, "Level", [5])
            assert Query.matches(other, places=["Tanks"])[0].keys == {"level": 9}, "a change in the copy reaches it"
        assert Query.matches(net, places=["Tanks"])[0].keys == {"level": 4}, "and not the original"
        assert COUNTED == ["level", "level"]


COUNTED: list[str] = []  # what the key functions below were asked, for the test of copies


def counted_size(crate: int) -> int:
    COUNTED.append("size")
    return crate


def counted_level(tank: Net) -> int:
    COUNTED.append("level")
    return sum(tank.place_named("Level").tokens)


# --- a change in a net a token carries, at any depth ----------------------------------------------


def crates_in(net: Net) -> int:
    """The crates in ``net``'s ``Crates`` and in the nets in its ``Bays``, at any depth."""
    own = net.place_named("Crates")
    bays = net.place_named("Bays")
    return (len(own.tokens) if own is not None else 0) + sum(crates_in(bay) for bay in (bays.tokens if bays else ()))


@pytest.mark.counts_calls
class TestAChangeInACarriedNet:

    @staticmethod
    def port(asked: list, loads: bool = False) -> tuple[Net, Net, Net]:
        """A port whose ``Yards`` holds a yard whose ``Bays`` holds a bay, each place
        that holds nets keyed by the crates inside, at any depth; with ``loads``, the
        bay's ``Load`` moves a crate out of its ``Crates``."""
        def counted(where: str):
            def crates(net: Net) -> int:
                asked.append(where)
                return crates_in(net)
            return crates

        bay = NetOperations.build([
            Place("Crates", int, [1]),
            *([Place("Loaded", int),
               Transition("Load", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")])]
              if loads else []),
        ], exposed=True)
        inner = NetOperations.build([
            Place("Bays", Net, [bay], nested=True, stepping="passive", keys={"crates": counted("Bays")}),
            Place("Crates", int),
        ], exposed=True)
        outer = NetOperations.build([
            Place("Yards", Net, [inner], nested=True, stepping="passive", keys={"crates": counted("Yards")}),
        ], exposed=True)
        return outer, inner, bay

    def test_after_any_number_of_changes_a_carrier_is_asked_once_at_its_next_read(self):
        asked: list = []
        outer, inner, bay = self.port(asked)
        assert asked == ["Bays", "Yards"], "each seed, once"
        del asked[:]
        NestedNets.put(bay, "Crates", [2])
        NestedNets.put(bay, "Crates", [3])
        NestedNets.remove(bay, "Crates", bay.place_named("Crates").token_ids[0])
        assert asked == [], "a change marks the keys of the tokens that carry the net stale, asking nothing"
        assert Query.matches(outer)[0].keys == {"crates": 2}
        assert asked == ["Yards"], "the read asks the token it reads, once"
        assert Query.matches(outer)[0].keys == {"crates": 2}
        assert Query.distinct(outer, "crates") == [2]
        assert asked == ["Yards"], "and not again until the next change"
        assert Query.matches(inner, places=["Bays"])[0].keys == {"crates": 2}
        assert asked == ["Yards", "Bays"]
        del asked[:]
        NestedNets.put(inner, "Crates", [4])
        Query.matches(inner, places=["Bays"])
        assert asked == [], "a change in the yard leaves the bay's carrier current"
        assert Query.matches(outer)[0].keys == {"crates": 3}
        assert asked == ["Yards"]

    def test_a_net_built_with_a_seed_asks_it_again_only_where_its_net_changed_meanwhile(self):
        asked: list = []

        def level(tank: Net) -> int:
            asked.append(tank.net_id)
            return sum(tank.place_named("Level").tokens)

        still, changed = (NetOperations.build([Place("Level", int, [1])], exposed=True) for _ in range(2))
        place = Place("Tanks", Net, [still, changed], nested=True, stepping="passive", keys={"level": level})
        assert asked == [still.net_id, changed.net_id]
        del asked[:]
        NestedNets.put(changed, "Level", [2])
        net = NetOperations.build([place], exposed=True)
        assert asked == [changed.net_id], "the build reads the kept keys, asking only the seed whose net changed"
        assert [match.keys for match in Query.matches(net)] == [{"level": 1}, {"level": 3}]
        assert asked == [changed.net_id]

    def test_a_firing_inside_a_carried_net_asks_nothing_and_its_carriers_are_asked_at_the_next_read(self):
        asked: list = []
        outer, inner, bay = self.port(asked, loads=True)
        del asked[:]
        run(NetOperations.fire(bay, "Load", wait=True))
        assert asked == []
        assert Query.matches(outer)[0].keys == {"crates": 0}
        assert Query.matches(inner, places=["Bays"])[0].keys == {"crates": 0}
        assert asked == ["Yards", "Bays"]
        Query.matches(outer)
        Query.matches(inner)
        assert asked == ["Yards", "Bays"]


# --- a key that reads outside its token -----------------------------------------------------------


@pytest.mark.reads_outside_its_token
def test_a_key_that_reads_outside_its_token_is_seen_by_every_view_as_it_landed():
    """Every view agrees with the binding: what a key read outside its token when
    the token landed is what every reader sees until the token lands again."""
    from petritype import TransitionStatuses

    outside = {"rate": 1}

    def priced(crate: int) -> int:
        return crate * outside["rate"]

    net = NetOperations.build([
        Place("Crates", int, [2], keys={"price": priced}),
        Place("Shipped", int),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates", filter=Filters.at_least("price", 2))],
                   outputs=[Arcs.output("out", "Shipped")]),
    ], exposed=True)
    assert TransitionStatuses.of_net(net)["Ship"].enabling.enabled
    outside["rate"] = 0
    assert TransitionStatuses.of_net(net)["Ship"].enabling.enabled, "the binding kept"
    assert Query.matches(net, Filters.at_least("price", 2))[0].keys == {"price": 2}
    assert Query.distinct(net, "price") == [2]
    NestedNets.put(net, "Crates", [5])
    assert Query.distinct(net, "price") == [2, 0], "a token landing now is priced now"


# --- a net without keys pays nothing --------------------------------------------------------------


def test_a_place_without_keys_keeps_none_and_a_change_inside_its_tokens_works_none_out(monkeypatch):
    """Nothing is kept, no net's count of changes is noted, and no key is worked
    out again, for a net whose places declare no key."""
    from petritype.core import keys as keys_module
    from petritype.core import net_components

    worked: list = []
    monkeypatch.setattr(
        net_components._KeptKeys, "carried", staticmethod(lambda place, token: worked.append(place.name) or ()),
    )
    monkeypatch.setattr(
        keys_module.Keys, "again", staticmethod(lambda place, token: worked.append(place.name)),
    )
    bay = NetOperations.build([Place("Crates", int, [1])], exposed=True)
    net = NetOperations.build([
        Place("Bays", Net, [bay], nested=True, stepping="passive"),
        Place("Crates", int, [1, 2]),
        Place("Shipped", int),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")]),
    ], exposed=True)
    NestedNets.put(bay, "Crates", [2])
    NestedNets.put(net, "Crates", [3])
    NestedNets.put(net, "Bays", [NetOperations.build([Place("Crates", int)], exposed=True)])
    run(NetOperations.fire(net, "Ship", wait=True))
    NestedNets.replace(net, "Crates", net.place_named("Crates").token_ids[0], 4)
    Query.matches(net)
    assert worked == []
    for each in (net, bay):
        assert all(place._keys == [] for place in each.places if isinstance(place, Place))


# --- a reader never pairs a token with another's keys ---------------------------------------------


def test_a_kept_key_out_of_step_with_its_token_is_not_used():
    """What a reader on another thread may meet between a writer's two steps: a
    token whose kept keys are not yet beside it is read as it is, afresh."""
    from petritype.core.keys import Keys

    net = NetOperations.build([Place("Crates", int, [1, 2], keys={"size": counted_size})], exposed=True)
    crates = net.place_named("Crates")
    crates._tokens.insert(0, 7)  # as if the token arrived and its keys had not yet
    COUNTED.clear()
    assert Keys.kept_at(crates, 0, 7) is None
    assert Keys.kept_at(crates, 1, 1) is None, "the entry at 1 is the first token's, not this one's"
    assert [Keys.of(crates, token, Keys.kept_at(crates, index, token)) for index, token in enumerate(crates.tokens)] \
        == [{"size": 7}, {"size": 1}, {"size": 2}]
    assert COUNTED == ["size", "size", "size"]
    del crates._tokens[0]


# --- a random check: every kept key equals a fresh one, after every operation ---------------------


def size_of(crate: int) -> int:
    return crate


def is_even(crate: int) -> bool:
    return crate % 2 == 0


def crates_in_bay(bay: Net) -> int:
    return sum(bay.place_named("Crates").tokens)


def bay_is_full(bay: Net) -> bool:
    return len(bay.place_named("Crates").tokens) >= 3


def crates_in_yard(yard: Net) -> int:
    """Reads two depths down: the bays' crates, and the yard's spares."""
    return sum(crates_in_bay(bay) for bay in yard.place_named("Bays").tokens) + len(yard.place_named("Spare").tokens)


def bays_in_yard(yard: Net) -> int:
    return len(yard.place_named("Bays").tokens)


def grow(crate: int) -> int:
    return crate + 1


def restock(crate: int) -> int:
    return crate - 1


def rotate(yard: Net):
    from petritype import PassOn, Results

    NestedNets.put(yard, "Spare", [1])
    return Results(back=PassOn(yard))


def spoil(yard: Net):
    NestedNets.put(yard, "Spare", [1])
    raise RuntimeError("spoilt")


def break_crate(crate: int) -> int:
    raise RuntimeError("broken")


def random_bay() -> Net:
    return NetOperations.build([
        Place("Crates", int, [1, 2], keys={"size": size_of}),
        Transition("Grow", grow, inputs=[Arcs.take("crate", "Crates", filter=Filters.less_than("size", 5))],
                   outputs=[Arcs.output("out", "Crates")]),
    ], exposed=True)


def random_yard() -> Net:
    from petritype.core.serialisation import Templates

    bay = Templates.build("keys-bay")
    return NetOperations.build([
        Place("Bays", Net, [bay, Templates.build("keys-bay")], nested=True, stepping="passive",
              keys={"crates": crates_in_bay, "full": bay_is_full}),
        Place("Spare", int, [3], keys={"size": size_of}),
        Transition("Restock", restock, inputs=[Arcs.take("crate", "Spare", filter=Filters.at_least("size", 2))],
                   outputs=[Arcs.output("out", "Spare")]),
    ], exposed=True)


def random_port() -> Net:
    from petritype.core.serialisation import Templates

    reach = ("Spare",)
    return NetOperations.build([
        Place("Yards", Net, [Templates.build("keys-yard"), Templates.build("keys-yard")], nested=True,
              stepping="passive", keys={"crates": crates_in_yard, "bays": bays_in_yard}),
        Place("Queue", int, [1, 2, 3], keys={"size": size_of, "even": is_even}),
        Place("Shipped", int, keys={"size": size_of}),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Queue", filter=Filters.at_least("size", 2))],
                   outputs=[Arcs.output("out", "Shipped")]),
        Transition("Break", break_crate, inputs=[Arcs.take("crate", "Queue", filter=Filters.equal("even", True))],
                   outputs=[Arcs.output("out", "Shipped")]),
        Transition("Hold", ship, inputs=[Arcs.take("crate", "Queue", filter=Filters.equal("even", False))],
                   outputs=[Arcs.output("out", "Shipped")], waits_for_launch=True),
        Transition("Rotate", rotate,
                   inputs=[Arcs.take("yard", "Yards", filter=Filters.at_least("crates", 1), reaches=reach)],
                   outputs=[Arcs.output("back", "Yards", passes_on="yard")]),
        Transition("Spoil", spoil,
                   inputs=[Arcs.take("yard", "Yards", filter=Filters.at_least("bays", 1), reaches=reach)],
                   outputs=[Arcs.output("back", "Yards", passes_on="yard")]),
    ], exposed=True)


def every_net(net: Net) -> list[Net]:
    found, at = [net], 0
    while at < len(found):
        for place in found[at].places:
            if isinstance(place, Place) and place.nested:
                found.extend(token for token in place.tokens if isinstance(token, Net))
        at += 1
    return found


def ensure_kept_keys_are_fresh(net: Net) -> None:
    """Each token rests beside its kept keys. Where no net it carries has changed
    since they were worked out, they equal, kind for kind, a fresh working out; and
    a read of them gives that, a stale entry worked out again."""
    from petritype.core.keys import Keys

    def typed(keys):
        return {name: (type(value), value) for name, value in keys.items()}

    for each in every_net(net):
        for place in each.places:
            if not isinstance(place, Place) or not place.keys:
                continue
            assert len(place._keys) == len(place.tokens), place.name
            for index, ((resting, kept, carried), token) in enumerate(zip(place._keys, place.tokens)):
                assert resting is token, place.name
                fresh = typed(Keys.of(place, token))
                if kept is not None and all(inner._gen == count for inner, count in carried):
                    assert typed(kept) == fresh, (place.name, kept, fresh)
                assert typed(Keys.kept_at(place, index, token) or {}) == fresh, place.name


class TestARandomRun:

    @pytest.fixture(autouse=True)
    def _templates(self):
        from petritype.core.serialisation import Templates

        Templates.register("keys-bay", random_bay)
        Templates.register("keys-yard", random_yard)
        yield
        Templates.forget("keys-bay")
        Templates.forget("keys-yard")

    @pytest.mark.parametrize("seed", range(12))
    def test_every_kept_key_equals_a_fresh_one_after_every_operation(self, seed):
        import copy
        import pickle
        import random

        from petritype import NetJson
        from petritype.core.serialisation import Templates

        chance = random.Random(seed)
        net = random_port()
        ensure_kept_keys_are_fresh(net)

        def some(target: Net, place: str):
            ids = target.place_named(place).token_ids
            return chance.choice(ids) if ids else None

        def a_yard() -> Net:
            return chance.choice(list(net.place_named("Yards").tokens))

        def a_bay() -> Net:
            return chance.choice(list(a_yard().place_named("Bays").tokens))

        def fire(target: Net, name: str) -> None:
            try:
                run(NetOperations.fire(target, name, wait=True))
            except Exception:
                pass  # not enabled now

        def hold_and_cancel() -> None:
            try:
                run(NetOperations.fire(net, "Hold"))
            except Exception:
                return
            ensure_kept_keys_are_fresh(net)
            run(NetOperations.cancel_in_flight(net))

        def load() -> None:
            NetJson.load_into(net, NetJson.save(net))

        operations = [
            lambda: NestedNets.put(a_bay(), "Crates", [chance.randint(0, 6)]),
            lambda: NestedNets.put(a_yard(), "Spare", [chance.randint(0, 4)]),
            lambda: NestedNets.put(net, "Queue", [chance.randint(0, 6)]),
            lambda: (lambda bay: (token := some(bay, "Crates")) is not None and NestedNets.remove(bay, "Crates", token))(
                a_bay()),
            lambda: (lambda bay: (token := some(bay, "Crates")) is not None and NestedNets.replace(
                bay, "Crates", token, chance.randint(0, 6)))(a_bay()),
            lambda: (token := some(net, "Queue")) is not None and NestedNets.replace(
                net, "Queue", token, chance.randint(0, 6)),
            lambda: (lambda yard: (token := some(yard, "Bays")) is not None and NestedNets.replace(
                yard, "Bays", token, Templates.build("keys-bay")))(a_yard()),
            lambda: (token := some(net, "Yards")) is not None and NestedNets.replace(
                net, "Yards", token, NestedNets.duplicate(a_yard())),
            lambda: fire(net, "Ship"),
            lambda: fire(net, "Break"),
            lambda: fire(net, "Rotate"),
            lambda: fire(net, "Spoil"),
            lambda: fire(a_bay(), "Grow"),
            lambda: fire(a_yard(), "Restock"),
            hold_and_cancel,
            load,
            lambda: NetJson.save(net),
        ]
        for _turn in range(60):
            chance.choice(operations)()
            ensure_kept_keys_are_fresh(net)
            if chance.random() < 0.1:
                net = copy.deepcopy(net) if chance.random() < 0.5 else pickle.loads(pickle.dumps(net))
                ensure_kept_keys_are_fresh(net)
