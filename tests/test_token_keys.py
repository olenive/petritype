"""Token keys, filters and queries. The wildlife example is the acceptance net,
and the results it gives are pinned here."""

from unittest.mock import ANY
import asyncio
import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.token_view_filtering.wildlife import KEYS, QUESTIONS, Species, answer, build_wildlife, wildlife  # noqa: E402
from petritype.core.events import ArcToken, Landed, Launched, LaunchedToken  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    NestedNets,
    NetOperations,
    NotEnabledError,
    Place,
    NetParams,
)
from petritype.core.filters import Filters, Parameter  # noqa: E402
from petritype.core.keys import Filtering, Key, Keys, Match, Query  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from firing_helpers import fire_and_land, landed  # noqa: E402


def run(coroutine):
    return asyncio.run(coroutine)


def timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [dataclasses.replace(e, duration_ms=0.0) if isinstance(e, Landed) else e for e in events]


async def fire(net, name):
    """Fire the transition ``name`` alone, by name, and land it; a refusal is raised,
    and so is the error of a firing that fails."""
    firing = await NetOperations.fire(net, name, wait=True)
    assert firing is not None
    landed(firing)


def names(net, place):
    return [s.name for s in net.place_named(place).tokens]


# --- keys -----------------------------------------------------------------------------------------


class TestKeys:

    def test_every_habitat_token_reports_its_four_keys(self):
        net = build_wildlife()
        for place in net.places:
            assert tuple(place.keys) == ("species", "class", "diet", "population")
            for token in place.tokens:
                assert Keys.of(place, token) == {
                    "species": token.name, "class": token.class_, "diet": token.diet, "population": token.population,
                }

    def test_a_decline_changes_the_population_alone_while_a_rename_changes_species(self):
        net = build_wildlife()
        forest = net.place_named("Forest")
        before = Keys.of(forest, forest.tokens[2])
        run(fire(net, "Decline Forest"))
        deer = forest.tokens[-1]
        assert names(net, "Forest") == ["Robin", "Fox", "Woodpecker", "Deer"], "the deer goes back as the newest"
        assert deer.population == 150 and Keys.of(forest, deer) == {**before, "population": 150}
        deer.name = "Roe Deer"
        assert Keys.of(forest, deer)["species"] == "Roe Deer"

    def test_keys_by_attribute_name(self):
        place = Place("P", Species, [Species(name="Gecko", **{"class": "Reptile"}, diet="Insectivore", population=1)],
                              keys=("name", "diet"))
        assert tuple(place.keys) == ("name", "diet")
        assert Keys.of(place, place.tokens[0]) == {"name": "Gecko", "diet": "Insectivore"}
        assert not Place("Q", int).keys, "a place declares no keys by default"

    def test_a_key_must_be_of_its_kind(self):
        """A key is of its declared kind, a whole number here: a value with a
        fraction is refused as its token is read, as a string is, and so is
        ``None`` from a key that always has a value."""
        place = Place("P", object, keys={"value": Key(lambda x: x, kind=int)})
        with pytest.raises(TypeError, match="key 'value'.*is float; the key is declared a whole number"):
            Keys.of(place, 1.5)
        with pytest.raises(TypeError, match="key 'value'.*is str"):
            Keys.of(place, "1")
        with pytest.raises(TypeError, match="key 'value'.*is NoneType"):
            Keys.of(place, None)
        with pytest.raises(TypeError, match="sequence of field names"):
            Place("P", int, keys="name")

    def test_one_key_is_extracted_without_the_others(self):
        calls = {"a": 0, "b": 0}

        def extract_a(tok):
            calls["a"] += 1
            return tok["a"]

        def extract_b(tok):
            calls["b"] += 1
            return tok["b"]

        place = Place("P", dict, [{"a": "hello", "b": 42}], keys={"a": Key(extract_a, str), "b": Key(extract_b, int)})
        assert calls == {"a": 1, "b": 1}, "a token's keys are checked as it lands, the place's seed included"
        calls.update(a=0, b=0)
        assert Keys.one(place, place.tokens[0], "a") == "hello"
        assert calls == {"a": 1, "b": 0}

    def test_one_key_is_type_checked_and_a_missing_one_is_a_key_error(self):
        place = Place("P", object, [True], keys={"bad": Key(lambda x: x, bool)})
        with pytest.raises(TypeError, match="key 'bad' of a token in 'P' is float"):
            Keys.one(place, 1.5, "bad")
        with pytest.raises(KeyError):
            Keys.one(place, 1.5, "missing")
        plain = Place("Q", int, [1])
        with pytest.raises(KeyError):
            Keys.one(plain, 1, "any")


# --- filters --------------------------------------------------------------------------------------


class TestFilters:

    def test_the_standard_filters_compare_a_key_and_all_of_joins_them(self):
        net = build_wildlife()
        forest = net.place_named("Forest")
        robin, fox, _deer, _woodpecker = forest.tokens

        def keeps(filter, token, place=forest):
            return Filtering.keeps(filter, place, token, net.params)

        assert keeps(Filters.equal("class", "Bird"), robin)
        assert not keeps(Filters.equal("class", "Bird"), fox)
        assert keeps(Filters.not_equal("class", "Bird"), fox) and not keeps(Filters.not_equal("class", "Bird"), robin)
        both = Filters.all_of(Filters.one_of("class", ["Bird", "Mammal"]), Filters.equal("diet", "Omnivore"))
        assert keeps(both, fox) and not keeps(both, robin)
        assert not keeps(Filters.equal("colour", "red"), robin), "a key the place does not declare keeps nothing"
        assert not keeps(Filters.not_equal("colour", "red"), robin), "whichever standard filter names it"
        plain = Place("Plain", int, [1])
        assert not keeps(Filters.equal("class", "Bird"), 1, plain), "a place without keys keeps nothing by a key"
        assert keeps(Filters.function(lambda n: n == 1, name="one"), 1, plain), "a designer's filter needs no key"

    def test_a_parameter_is_read_as_it_stands(self):
        """A parameter is declared when the net is built: a net holding the robin
        declares ``wanted``, and the wildlife net, which does not, is the net without it."""
        net = build_wildlife()
        forest = net.place_named("Forest")
        robin = forest.tokens[0]
        seasonal = Filters.equal("class", Parameter("wanted"))
        wanting = NetOperations.build([Place("Forest", Species, [robin], keys=KEYS)], params={"wanted": "Mammal"})
        assert not Filtering.keeps(seasonal, wanting.place_named("Forest"), robin, wanting.params)
        NetParams.set(wanting, "wanted", "Bird")
        assert Filtering.keeps(seasonal, wanting.place_named("Forest"), robin, wanting.params)
        assert "wanted" not in net.params
        assert not Filtering.keeps(seasonal, forest, robin, net.params), "a missing parameter is equal to nothing"
        assert Filtering.keeps(Filters.not_equal("class", Parameter("wanted")), forest, robin, net.params)

    def test_one_is_not_true_and_a_whole_number_stands_for_one_with_a_fraction(self):
        def accepts(filter, keys):
            return Filtering.accepts(filter, None, keys, {})

        assert accepts(Filters.equal("k", 1), {"k": 1})
        assert not accepts(Filters.equal("k", True), {"k": 1}) and not accepts(Filters.equal("k", "1"), {"k": 1})
        assert not accepts(Filters.equal("k", 1), {"k": True})
        assert accepts(Filters.not_equal("k", True), {"k": 1}), "values of two kinds are not equal"
        assert accepts(Filters.one_of("k", [0, "1", True]), {"k": True})
        assert not accepts(Filters.one_of("k", [0, "1", True]), {"k": 1})
        assert accepts(Filters.greater_than("w", 20), {"w": 20.5}), "a whole number stands for one with a fraction"
        assert not accepts(Filters.greater_than("w", 20), {"w": 20.0}) and accepts(Filters.at_most("w", 20), {"w": 20.0})
        assert not accepts(Filters.less_than("k", "b"), {"k": 1}), "values of two kinds have no order"
        assert not accepts(Filters.greater_than("k", 1.5), {"k": 2}), "a number with a fraction stands for no whole one"
        assert accepts(Filters.less_than("name", "b"), {"name": "B"}), "strings compare by code point"
        assert not accepts(Filters.less_than("name", "B"), {"name": "a"})

    def test_a_missing_key_is_equal_to_nothing_and_has_no_order(self):
        filters = {
            "equal": Filters.equal("k", 3), "not_equal": Filters.not_equal("k", 3),
            "less_than": Filters.less_than("k", 3), "at_most": Filters.at_most("k", 3),
            "greater_than": Filters.greater_than("k", 3), "at_least": Filters.at_least("k", 3),
            "one_of": Filters.one_of("k", [3]), "absent": Filters.absent("k"), "present": Filters.present("k"),
        }
        missing = {name: Filtering.accepts(filter, None, {}, {}) for name, filter in filters.items()}
        assert missing == {
            "equal": False, "not_equal": True, "less_than": False, "at_most": False, "greater_than": False,
            "at_least": False, "one_of": False, "absent": True, "present": False,
        }
        there = {name: Filtering.accepts(filter, None, {"k": 3}, {}) for name, filter in filters.items()}
        assert there == {
            "equal": True, "not_equal": False, "less_than": False, "at_most": True, "greater_than": False,
            "at_least": True, "one_of": True, "absent": False, "present": True,
        }


# --- the visualiser: a place label that honours a filter ------------------------------------------


class TestFilteredLabel:

    def test_the_label_lists_kept_tokens_and_counts_the_hidden(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
        net = build_wildlife()
        forest = net.place_named("Forest")
        def summarise(s):
            return s.name
        assert NodeLabel.default_place(forest, summarise).splitlines() == [
            "Forest", "(Species)", "Robin", "Fox", "Deer", "Woodpecker",
        ]
        assert NodeLabel.default_place(forest, summarise, Filters.equal("class", "Bird"), net.params).splitlines() == [
            "Forest", "(Species) 2 / 4", "Robin", "Woodpecker", "(2 hidden by filter)",
        ]
        assert NodeLabel.default_place(
            forest, summarise, Filters.present("species"), net.params,
        ).splitlines() == ["Forest", "(Species) 4 / 4", "Robin", "Fox", "Deer", "Woodpecker"]
        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(
            net, summarise, filter=Filters.equal("class", "Bird"),
        )
        assert node_attrs(net.place_named("Savanna"))["label"].splitlines()[-2:] == ["Egret", "(3 hidden by filter)"]


# --- queries --------------------------------------------------------------------------------------


EXPECTED_ON_THE_SEED = {
    "species is Robin": [("Forest", "Robin"), ("Wetland", "Robin")],
    "class is Bird": [
        ("Forest", "Robin"), ("Forest", "Woodpecker"), ("Wetland", "Robin"), ("Wetland", "Heron"),
        ("Savanna", "Egret"), ("Tundra", "Snowy Owl"),
    ],
    "class is one of Bird, Mammal": [
        ("Forest", "Robin"), ("Forest", "Fox"), ("Forest", "Deer"), ("Forest", "Woodpecker"),
        ("Wetland", "Robin"), ("Wetland", "Heron"), ("Wetland", "Otter"),
        ("Savanna", "Zebra"), ("Savanna", "Lion"), ("Savanna", "Egret"),
        ("Tundra", "Fox"), ("Tundra", "Arctic Hare"), ("Tundra", "Lemming"), ("Tundra", "Snowy Owl"),
    ],
    "class is Bird and diet is Insectivore": [
        ("Forest", "Robin"), ("Forest", "Woodpecker"), ("Wetland", "Robin"), ("Savanna", "Egret"),
    ],
    "class is Mammal, in Forest and Tundra": [
        ("Forest", "Fox"), ("Forest", "Deer"), ("Tundra", "Fox"), ("Tundra", "Arctic Hare"), ("Tundra", "Lemming"),
    ],
}

# A plain run to quiet (the default selector, autumn): three migrations and three settlings,
# three spreads of the egret, five declines of the deer and five of the lemmings.
PLAIN_RUN = [
    "Migrate Forest Wetland", "Migrate Forest Wetland", "Migrate Tundra Wetland",
    "Settle", "Settle", "Settle",
    *["Spread Savanna Wetland"] * 3, *["Decline Forest"] * 5, *["Decline Tundra"] * 5,
]


def populations(net, place):
    return [(s.name, s.population) for s in net.place_named(place).tokens]


class TestQueries:

    def test_the_five_questions_on_the_seed(self):
        net = build_wildlife()
        for question, (filter, places) in QUESTIONS.items():
            assert answer(net, filter, places) == EXPECTED_ON_THE_SEED[question], question

    def test_a_query_is_limited_to_places_and_a_prefix_beside_its_filter(self):
        net = build_wildlife()
        birds = Filters.equal("class", "Bird")
        assert [match.place for match in Query.matches(net, birds, places=["Tundra"])] == ["Tundra"]
        assert {match.place for match in Query.matches(net, birds, prefix="For")} == {"Forest"}
        assert len(Query.matches(net)) == sum(len(place.tokens) for place in net.places), "no filter keeps all"
        assert len(Query.matches(net, places=["Reef"])) == 4

    def test_a_query_refuses_a_filter_over_all_and_one_a_place_cannot_ask(self):
        net = build_wildlife()
        with pytest.raises(ValueError, match="has no meaning in a query"):
            Query.matches(net, Filters.over_all(lambda tokens: tokens, name="every"))
        with pytest.raises(ValueError, match="asks for an order of key 'flies'"):
            Query.matches(NetOperations.build([
                Place("P", object, [1], keys={"flies": Key(lambda x: True, bool)}),
            ]), Filters.less_than("flies", True))

    def test_a_match_carries_place_id_keys_and_token(self):
        net = build_wildlife()
        (match,) = Query.matches(net, Filters.equal("species", "Heron"))
        assert match == Match("Wetland", 6, {}, None)
        assert match.keys == {"species": "Heron", "class": "Bird", "diet": "Carnivore", "population": 40}
        assert match.token.population == 40

    def test_after_one_migration_and_settling(self):
        net = build_wildlife()
        assert net.params == {"season": "Autumn", "spread_threshold": 200}
        net.drain_events()
        run(fire(net, "Migrate Forest Wetland"))
        run(fire(net, "Settle"))
        assert names(net, "Forest") == ["Fox", "Deer", "Woodpecker"]
        assert names(net, "Wetland") == ["Robin", "Heron", "Pike", "Otter", "Robin"]
        assert answer(net, Filters.equal("class", "Bird")) == [
            ("Forest", "Woodpecker"), ("Wetland", "Robin"), ("Wetland", "Heron"), ("Wetland", "Robin"),
            ("Savanna", "Egret"), ("Tundra", "Snowy Owl"),
        ]
        assert net.place_named("Wetland").tokens[4].destination is None
        # The keyed arc moves the robin alone: one token taken and one produced per firing,
        # the others untouched (section 6: one Removed, one Added, one Removed, one Added).
        assert timeless(net.drain_events()) == [
            Launched(1, "Migrate Forest Wetland", ANY, (LaunchedToken("species", "Forest", 1, "take"),)),
            Landed(1, "Migrate Forest Wetland", (ArcToken("migrating", "Migrating", 21),), 0.0),
            Launched(2, "Settle", ANY, (LaunchedToken("species", "Migrating", 21, "take"),)),
            Landed(2, "Settle", (ArcToken("wetland", "Wetland", 22),), 0.0),
        ]
        assert net.place_named("Forest").token_ids == (2, 3, 4), "the fox, the deer and the woodpecker kept their ids"

    def test_the_whole_run_to_quiet(self):
        net = build_wildlife()
        net.drain_events()
        fired = run(fire_and_land(net, times=None))
        events = net.drain_events()
        assert [type(e) for e in events] == [Launched, Landed] * len(PLAIN_RUN), \
            "each firing lands before the next launches"
        assert [(e.firing, e.transition) for e in events[0::2]] == list(enumerate(PLAIN_RUN, start=1))
        assert [(e.firing, e.transition) for e in events[1::2]] == list(enumerate(PLAIN_RUN, start=1))
        assert fired == 19
        assert populations(net, "Forest") == [("Fox", 60), ("Deer", 9)]
        assert populations(net, "Wetland") == [
            ("Robin", 80), ("Heron", 40), ("Pike", 150), ("Otter", 25),
            ("Robin", 120), ("Woodpecker", 45), ("Snowy Owl", 15),
            ("Egret", 750), ("Egret", 375), ("Egret", 188),
        ]
        assert populations(net, "Savanna") == [("Zebra", 5000), ("Gecko", 200), ("Lion", 40), ("Egret", 187)]
        assert populations(net, "Reef") == [("Clownfish", 300), ("Parrotfish", 400), ("Reef Shark", 20), ("Sea Turtle", 80)]
        assert populations(net, "Tundra") == [("Fox", 30), ("Arctic Hare", 90), ("Lemming", 62)]
        assert names(net, "Migrating") == []
        assert all(s.population > 0 for place in net.places for s in place.tokens), "no population reaches zero"
        assert all(s.destination is None for place in net.places for s in place.tokens)

    def test_in_summer_nothing_migrates(self):
        net = build_wildlife()
        NetParams.set(net, "season", "Summer")
        fired = run(fire_and_land(net, times=None))
        assert fired == 13, "three spreads and ten declines"
        assert names(net, "Forest") == ["Robin", "Fox", "Woodpecker", "Deer"] and names(net, "Migrating") == []
        assert names(net, "Tundra") == ["Fox", "Arctic Hare", "Snowy Owl", "Lemming"], "the owl stays"

    def test_after_a_spread(self):
        net = build_wildlife()
        savanna, wetland = (net.place_named(p) for p in ("Savanna", "Wetland"))
        ids = savanna.token_ids
        run(fire(net, "Spread Savanna Wetland"))
        assert answer(net, Filters.equal("species", "Egret")) == [("Wetland", "Egret"), ("Savanna", "Egret")]
        assert savanna.tokens[3].population == 750 and wetland.tokens[4].population == 750
        assert savanna.token_ids[:3] == ids[:3], "the keyed arc leaves the zebra, the gecko and the lion alone"
        assert savanna.token_ids[3] not in ids, "the egret goes back as a new token, the newest"
        assert populations(net, "Savanna")[0] == ("Zebra", 5000)
        for _ in range(2):
            run(fire(net, "Spread Savanna Wetland"))
        assert populations(net, "Savanna")[3] == ("Egret", 187)
        assert [s.population for s in wetland.tokens[4:]] == [750, 375, 188]
        # The egret is below the threshold now; the zebra in front of it does not count.
        with pytest.raises(NotEnabledError, match="not enabled: no binding"):
            run(fire(net, "Spread Savanna Wetland"))

    def test_the_declines_stop_at_their_floors(self):
        net = build_wildlife()
        for _ in range(5):
            run(fire(net, "Decline Forest"))
        assert populations(net, "Forest") == [("Robin", 120), ("Fox", 60), ("Woodpecker", 45), ("Deer", 9)]
        with pytest.raises(NotEnabledError, match="not enabled: no binding"):
            run(fire(net, "Decline Forest"))
        for _ in range(5):
            run(fire(net, "Decline Tundra"))
        assert populations(net, "Tundra") == [("Fox", 30), ("Arctic Hare", 90), ("Snowy Owl", 15), ("Lemming", 62)]
        with pytest.raises(NotEnabledError, match="not enabled: no binding"):
            run(fire(net, "Decline Tundra"))

    def test_any_token_the_filter_accepts_serves(self):
        net = build_wildlife()
        forest = net.place_named("Forest")
        species = NestedNets.take(net, "Forest", len(forest.tokens))
        NestedNets.put(net, "Forest", [Species(name="Hare", **{"class": "Mammal"}, diet="Herbivore", population=8), *species])
        # The oldest herbivore is the hare, at its floor, which the filter does not accept;
        # the deer behind it is the oldest herbivore above ten, and declines.
        run(fire(net, "Decline Forest"))
        assert populations(net, "Forest") == [
            ("Hare", 8), ("Robin", 120), ("Fox", 60), ("Woodpecker", 45), ("Deer", 150),
        ]
        hare = forest.tokens[0]
        NestedNets.replace(net, "Forest", forest.token_ids[0], hare.model_copy(update={"population": 40}))
        run(fire(net, "Decline Forest"))
        assert populations(net, "Forest") == [
            ("Robin", 120), ("Fox", 60), ("Woodpecker", 45), ("Deer", 150), ("Hare", 20),
        ], "the hare, above ten now, is the oldest the filter accepts"

    def test_distinct_values_in_order_of_first_appearance(self):
        net = build_wildlife()
        assert Query.distinct(net, "class") == ["Bird", "Mammal", "Fish", "Reptile"]
        assert Query.distinct(net, "diet", places=["Tundra"]) == ["Omnivore", "Herbivore", "Carnivore"]
        assert Query.distinct(net, "colour") == []

    @pytest.mark.counts_calls
    def test_distinct_values_tell_one_from_true_and_extract_only_their_key(self):
        other_calls = 0

        def unused_extractor(_tok):
            nonlocal other_calls
            other_calls += 1
            return "never"

        # A key has one kind, so the whole numbers, the flags and the text are three
        # places' keys of one name.
        net = NetOperations.build([
            Place("P", object, [1, 0, 1, 2], keys={"v": Key(lambda x: x, int), "other": Key(unused_extractor, str)}),
            Place("Q", object, [True, False, True], keys={"v": Key(lambda x: x, bool)}),
            Place("R", object, ["1", "1"], keys={"v": Key(lambda x: x, str)}),
        ])
        other_calls = 0  # each key was asked once as its token landed
        distinct = Query.distinct(net, "v")
        assert [(type(v), v) for v in distinct] == [
            (int, 1),
            (int, 0),
            (int, 2),
            (bool, True),
            (bool, False),
            (str, "1"),
        ]
        assert other_calls == 0

    def test_the_matches_of_one_place_in_token_order(self):
        net = build_wildlife()

        def found(filter):
            return [match.token.name for match in Query.matches(net, filter, places=["Forest"])]

        assert found(Filters.equal("class", "Bird")) == ["Robin", "Woodpecker"]
        assert found(Filters.equal("class", "Mammal")) == ["Fox", "Deer"]
        assert found(Filters.equal("diet", "Herbivore")) == ["Deer"]
        assert found(Filters.equal("class", "Fish")) == []

    def test_the_species_json_form_spells_class(self):
        robin = build_wildlife().place_named("Forest").tokens[0]
        assert robin.model_dump(mode="json", by_alias=True) == {
            "name": "Robin", "class": "Bird", "diet": "Insectivore", "population": 120, "destination": None,
        }
        assert Species.model_validate_json('{"name": "Owl", "class": "Bird", "diet": "Carnivore", "population": 3}').class_ == "Bird"

    @pytest.mark.parametrize("spelled, answered", [("class", None), ("class_", "invalid_token")])
    def test_a_token_from_outside_spells_the_field_class_and_never_class_(self, spelled, answered):
        """``class_`` is the field's name in Python alone, so a token that spells it so lacks its ``class``."""
        async def injected() -> dict:
            owner = Owner(Registry.from_factories([wildlife]))
            await owner.handle({"id": "1", "method": "load", "params": {"net": "wildlife"}})
            owl = {"name": "Owl", spelled: "Bird", "diet": "Carnivore", "population": 3}
            out = await owner.handle({"id": "2", "method": "inject", "params": {"place": "Forest", "token": owl}})
            [answer] = [line for line in out.lines if line.get("id") == "2"]
            return answer

        assert run(injected()).get("error", {}).get("code") == answered
