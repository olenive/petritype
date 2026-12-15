"""Keyed input arcs: a take with a ``filter`` acts on the oldest token its filter
keeps, leaving every other token where it is, with its id."""

from unittest.mock import ANY
import asyncio
import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.token_view_filtering.wildlife import Species, build_wildlife, wildlife  # noqa: E402
from petritype.core.events import ArcToken, Landed, Launched, LaunchedToken  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Key,
    Arcs,
    NestedNets,
    NetCheck,
    NetOperations,
    Transition,
    Place,
    NetParams,
    TransitionFailedError,
)
from petritype.core.filters import Filters, Parameter  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from firing_helpers import fire_and_land


def run(coroutine):
    return asyncio.run(coroutine)


def names(net, place):
    return [s.name for s in net.place_named(place).tokens]


def timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [dataclasses.replace(e, duration_ms=0.0) if isinstance(e, Landed) else e for e in events]


class TestATakeWithAFilter:

    def test_migrate_takes_the_bird_alone_and_leaves_the_fox_with_its_id(self):
        net = build_wildlife()  # autumn by default
        forest = net.place_named("Forest")
        others = forest.token_ids[1:]
        net.drain_events()
        run(fire_and_land(net, times=1))
        assert net.last_landed == "Migrate Forest Wetland"
        assert timeless(net.drain_events()) == [
            Launched(1, "Migrate Forest Wetland", ANY, (LaunchedToken("species", "Forest", 1, "take"),)),
            Landed(1, "Migrate Forest Wetland", (ArcToken("migrating", "Migrating", 21),), 0.0),
        ]
        assert names(net, "Forest") == ["Fox", "Deer", "Woodpecker"]
        assert forest.token_ids == others, "the fox, the deer and the woodpecker never moved"
        assert names(net, "Migrating") == ["Robin"]

    def test_enabled_only_with_a_matching_token(self):
        net = build_wildlife()
        NetParams.set(net, "season", "Autumn")
        migrate = net.transition_named("Migrate Forest Wetland")
        maps = NetOperations.maps(net)
        assert NetCheck.transition_is_enabled(migrate, net, maps[1], maps[0], maps[2])
        species = NestedNets.take(net, "Forest", len(net.place_named("Forest").tokens))
        NestedNets.put(net, "Forest", [s for s in species if s.class_ != "Bird"])
        assert not NetCheck.transition_is_enabled(migrate, net, maps[1], maps[0], maps[2]), \
            "a fox and a deer: present, but matching nothing"

    def test_the_guard_still_decides(self):
        net = build_wildlife()
        NetParams.set(net, "season", "Summer")
        assert run(fire_and_land(net, times=1)) == 1
        assert net.last_landed == "Spread Savanna Wetland" and names(net, "Migrating") == [], "not autumn"

    def test_the_oldest_matching_token_is_taken_wherever_it_stands(self):
        net = build_wildlife()
        species = NestedNets.take(net, "Forest", len(net.place_named("Forest").tokens))
        NestedNets.put(net, "Forest", [
            Species(name="Boar", class_="Mammal", diet="Omnivore", population=9),
            *species,
            Species(name="Owl", class_="Bird", diet="Carnivore", population=2),
        ])
        run(fire_and_land(net, times=1))
        assert names(net, "Migrating") == ["Robin"]
        assert names(net, "Forest") == ["Boar", "Fox", "Deer", "Woodpecker", "Owl"]
        run(fire_and_land(net, times=1))
        assert names(net, "Migrating") == ["Robin", "Woodpecker"], "the next bird, behind the fox and the deer"
        assert names(net, "Forest") == ["Boar", "Fox", "Deer", "Owl"]

    def test_the_tundra_gives_up_its_owl_from_the_back(self):
        net = build_wildlife()
        NetOperations.switch_off(net, "Migrate Forest Wetland")
        run(fire_and_land(net, times=1))
        assert net.last_landed == "Migrate Tundra Wetland"
        assert names(net, "Migrating") == ["Snowy Owl"] and names(net, "Tundra") == ["Fox", "Arctic Hare", "Lemming"]

    def test_a_filter_on_a_net_parameter(self):
        taken = []

        def take(item: str) -> None:
            taken.append(item)

        net = NetOperations.build([
            Place("Pool", str, ["a", "b", "c"], keys={"letter": Key(lambda s: s, kind=str)}),
            Transition(
                "Take", take,
                inputs=[Arcs.take("item", "Pool", filter=Filters.equal("letter", Parameter("wanted")))],
            ),
        ], params={"wanted": "b"})
        run(fire_and_land(net, times=None))
        assert taken == ["b"] and net.place_named("Pool").tokens == ["a", "c"]

    def test_a_failed_firing_puts_the_token_back_where_it_was(self):
        """Between the tokens that came before and after it."""
        def fail(item: str) -> None:
            raise RuntimeError("no")

        net = NetOperations.build([
            Place("Pool", str, ["a", "b", "c"], keys={"letter": Key(lambda s: s, kind=str)}),
            Transition("Take", fail, inputs=[Arcs.take("item", "Pool", filter=Filters.equal("letter", "b"))]),
        ])
        ids = net.place_named("Pool").token_ids
        with pytest.raises(TransitionFailedError):
            run(fire_and_land(net))
        assert net.place_named("Pool").tokens == ["a", "b", "c"]
        assert net.place_named("Pool").token_ids == ids

    def test_a_key_name_is_not_a_filter(self):
        with pytest.raises(TypeError, match="is a Filter"):
            Arcs.take("item", "Pool", filter="letter")  # type: ignore[arg-type]


class TestATakeWithAFilterThatPutsANewTokenBack:

    def test_takes_the_oldest_matching_token_and_puts_a_new_one_back_as_the_newest(self):
        def shout(item: list) -> list:
            return [item[0].upper()]

        def quiet(item: list) -> bool:
            """Not shouted yet: the shouted token keeps its letter, so this alone ends the run."""
            return item[0].islower()

        net = NetOperations.build([
            Place("Pool", list, [["a"], ["b"], ["c"]], keys={"letter": Key(lambda s: s[0].lower(), kind=str)}),
            Transition(
                "Shout", shout,
                inputs=[Arcs.take("item", "Pool", filter=Filters.all_of(
                    Filters.equal("letter", "b"), Filters.function(quiet),
                ))],
                outputs=[Arcs.output("item", "Pool")],
            ),
        ], record_events=True)
        ids = net.place_named("Pool").token_ids
        net.drain_events()
        fired = run(fire_and_land(net, times=None))
        assert fired == 1 and net.place_named("Pool").tokens == [["a"], ["c"], ["B"]]
        new = net.place_named("Pool").token_ids[2]
        assert net.place_named("Pool").token_ids[:2] == (ids[0], ids[2]) and new not in ids
        assert timeless(net.drain_events()) == [
            Launched(1, "Shout", ANY, (LaunchedToken("item", "Pool", ids[1], "take"),)),
            Landed(1, "Shout", (ArcToken("item", "Pool", new),), 0.0),
        ]

    def test_not_enabled_without_a_match(self):
        net = NetOperations.build([
            Place("Pool", str, ["a"], keys={"letter": Key(lambda s: s, kind=str)}),
            Transition(
                "Shout", lambda item: item,
                inputs=[Arcs.take("item", "Pool", filter=Filters.equal("letter", "z"))],
                outputs=[Arcs.output("item", "Pool")],
            ),
        ])
        fired = run(fire_and_land(net, times=None))
        assert fired == 0


class TestOverTheWire:

    @pytest.mark.asyncio
    async def test_topology_launched_and_the_fox_untouched(self):
        owner = Owner(Registry.from_factories([wildlife]))

        async def send(n, method, params=None):
            out = await owner.handle({"id": str(n), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        await send(1, "load", {"net": "wildlife"})
        state = (await send(2, "get_state"))[-1]["result"]
        arc = next(e for e in state["topology"]["arcs"] if e["transition"] == "Migrate Forest Wetland" and e["direction"] == "in")
        assert arc == {"name": "species", "place": "Forest", "transition": "Migrate Forest Wetland", "direction": "in",
                        "does": "take", "filter": {"function": "equal", "key": "class", "value": "Bird"}}
        decline = next(e for e in state["topology"]["arcs"] if e["transition"] == "Decline Forest" and e["direction"] == "in")
        assert decline == {"name": "species", "place": "Forest", "transition": "Decline Forest", "direction": "in",
                           "does": "take",
                           "filter": {"function": "all_of", "filters": [
                               {"function": "equal", "key": "diet", "value": "Herbivore"},
                               {"function": "greater_than", "key": "population", "value": 10},
                           ]}}
        robin, fox, deer, woodpecker = state["marking"]["places"]["Forest"]["tokens"]
        lines = await send(3, "fire", {"wait": True})  # autumn by default
        assert lines[0]["method"] == "launched"
        launched = lines[0]["params"]
        assert launched["firing"] == 1 and launched["transition"] == "Migrate Forest Wetland"
        assert launched["tokens"] == [{"arc": "species", "place": "Forest", "id": robin["id"], "does": "take"}]
        after = (await send(4, "get_state"))[-1]["result"]
        assert [t["id"] for t in after["marking"]["places"]["Forest"]["tokens"]] == [fox["id"], deer["id"], woodpecker["id"]]
