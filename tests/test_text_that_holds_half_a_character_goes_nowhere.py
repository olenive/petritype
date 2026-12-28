"""A Python string may hold half a character, a surrogate alone, which UTF-8 cannot write.
Text of a net's definition that holds one is refused as it is given, and text that a request
or a saved form brings in as a token where that is decoded. A key that holds one is refused
wherever its token would enter a place. No landing judges the token itself, so one that a
transition function makes rests like any other, and what writes it out fails and names it: a
save, a drawing and the protocol runner's answers and notifications."""

import contextlib
import dataclasses
import io
import json
import re
from typing import Any, Callable, Optional

import pytest
from pydantic import BaseModel, ConfigDict

from petritype import (
    Arcs, ExternalState, Filters, Key, KeyFailedError, NestedNets, Net, NetJson, NetOperations, Place, Templates, Transition, petri_net,
)
from petritype.core.characters import Characters, HalfCharacterError
from petritype.core.keys import Query
from petritype.runner.process import ProtocolStream
from petritype.runner.registry import NetEntries
from petritype.runner.translate import Labels
from petritype.runtime import ControlSpec
from tests.test_runner_owner import Harness

HALF = "a\ud83d"  # the first half of a character that UTF-16 writes in two
WHOLE = "a\U0001f600"


class Note(BaseModel):
    text: str
    marks: dict[str, int] = {}


class Anything(BaseModel):
    held: Any = None


@dataclasses.dataclass
class Marked:
    marks: dict[tuple[str, str], int]


class Holder(BaseModel):
    marked: Marked


class Bus(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


class Coloured(str):
    @property
    def fill(self) -> str:
        return f"#{self}"


# --- a net's definition ---------------------------------------------------------------------------


def eat(x: str) -> None:
    return None


def says_so(value: str) -> str:
    return f"{value!r}, which holds half a character"


def nothing(_value: Any) -> None:
    return None


DEFINED: dict[str, tuple[Callable[[str], Any], str]] = {
    "a filter's value": (lambda text: Filters.equal("k", text), "the value of filter 'equal' is "),
    "one of a filter's values": (lambda text: Filters.one_of("k", ["b", text]), "a value of filter 'one_of' is "),
    "a transition's constant": (
        lambda text: Transition("T", eat, inputs=[Arcs.take("x", "P")], kwargs={"c": text}), "the constant 'c' of transition 'T' is ",
    ),
    "inside one": (
        lambda text: Transition("T", eat, inputs=[Arcs.take("x", "P")], kwargs={"c": [{"d": text}]}),
        "the constant 'c' of transition 'T' is ",
    ),
    "a key of one": (
        lambda text: Transition("T", eat, inputs=[Arcs.take("x", "P")], kwargs={"c": {text: 1}}),
        "the constant 'c' of transition 'T' is a dict with the key ",
    ),
    "what a transition reads outside": (lambda text: ExternalState(what=text), "what a transition reads of external state is "),
    "a control's label": (lambda text: ControlSpec("T", "button", text, nothing), "a control's label is "),
    "a select's option": (
        lambda text: ControlSpec("T", "select", "Pick", nothing, config={"options": ["b", text]}),
        "control 'Pick': its config holds ",
    ),
    "a text's placeholder": (
        lambda text: ControlSpec("T", "text", "Say", nothing, config={"placeholder": text}), "control 'Say': its config holds ",
    ),
    "a net's description": (lambda text: petri_net(name="n", description=text), "the description of net 'n' is "),
}


@pytest.mark.parametrize("what", DEFINED)
def test_text_of_a_definition_that_holds_half_a_character_is_refused_as_it_is_given(what):
    make, words = DEFINED[what]
    with pytest.raises(ValueError, match=re.escape(words + says_so(HALF))):
        make(HALF)
    make(WHOLE)
    make("")


def test_so_is_a_description_that_a_net_s_docstring_gives():
    def factory() -> Net:
        raise AssertionError("never built")

    factory.__doc__ = f"{HALF}\n\nMore."
    with pytest.raises(ValueError, match=re.escape("the description of net 'factory' is " + says_so(HALF))):
        NetEntries.from_factory(factory)


def test_a_long_text_is_cut_in_the_refusal():
    with pytest.raises(ValueError) as refused:
        Filters.equal("k", "b" * 500 + HALF)
    assert len(str(refused.value)) < 400 and "..., which holds half a character" in str(refused.value)


# --- where in a value ----------------------------------------------------------------------------


@pytest.mark.parametrize("value, at", [
    (HALF, ()), (["b", {"c": [WHOLE, HALF]}, HALF], (1, "c", 1)), ({"b": 1, HALF: [HALF]}, (HALF,)),
    ({"b": [HALF], "c": HALF}, ("b", 0)), ([1, None, True, 2.5, WHOLE, {}], None), ({1: "b"}, None), ({1: "b", 2: HALF}, (2,)),
])
def test_the_first_text_with_half_a_character_is_found_by_its_path(value, at):
    found = Characters.half_at(value)
    assert (None if found is None else found[0]) == at


def test_it_is_found_however_deep():
    value: Any = HALF
    for _ in range(50_000):
        value = [value]
    found = Characters.half_at(value)
    assert found is not None and len(found[0]) == 50_000


# --- a token a request or a saved form brings in ------------------------------------------------------


@Templates.template("half-cabin")
def cabin() -> Net:
    return NetOperations.build([
        Place("Seats", str, port=True), Place("Notes", Note, port=True),
        Transition("Leave", eat, inputs=[Arcs.take("x", "Seats")]),
    ])


@petri_net(name="house")
def house() -> Net:
    return NetOperations.build([
        Place("In", str, port=True), Place("Notes", Note, port=True), Place("Coloured", Coloured, port=True),
        Place("Buses", Bus, port=True, nested=True, stepping="passive"),
    ])


BROUGHT: dict[str, tuple[Any, str]] = {
    "In": (HALF, "it holds half a character"),
    "Coloured": (HALF, "it holds half a character"),
    "Notes": ({"text": "b", "marks": {HALF: 1}}, r"it holds half a character at ['marks']['a\ud83d']"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", BROUGHT)
async def test_an_inject_refuses_it(name):
    token, why = BROUGHT[name]
    runner = Harness(house)
    await runner.loaded("house")
    [line] = await runner.send("inject", {"place": name, "token": token})
    assert line["error"]["code"] == "invalid_token"
    assert line["error"]["message"] == f"an inject at place {name!r} is refused: not a {'str' if name == 'In' else name.removesuffix('s')}: {why}"
    [state] = await runner.send("get_state")
    assert state["result"]["marking"]["places"][name]["count"] == 0
    lines = await runner.send("inject", {"place": "In", "token": WHOLE})
    assert "added" in [line.get("method") for line in lines]


def saved(**marking: list) -> dict:
    form = NetJson.save(cabin())
    form["marking"].update(marking)
    return form


@pytest.mark.parametrize("load", [
    lambda form: NetJson.load_into(cabin(), form), NetJson.restore, lambda form: NetJson.import_marking(cabin(), form["marking"]),
], ids=["load_into", "restore", "import_marking"])
@pytest.mark.parametrize("marking, said", [
    ({"Seats": ["b", HALF]}, "a token of 'Seats' does not decode as <class 'str'>: it holds half a character"),
    ({"Notes": [{"text": HALF}]}, "a token of 'Notes' does not decode as "),
])
def test_a_load_refuses_it(load, marking, said):
    with pytest.raises(TypeError, match=re.escape(said)) as refused:
        load(saved(**marking))
    assert "it holds half a character" in str(refused.value)
    load(saved(Seats=[WHOLE]))


@pytest.mark.asyncio
async def test_a_net_a_token_carries_is_refused_with_it():
    runner = Harness(house)
    await runner.loaded("house")
    [line] = await runner.send("inject", {"place": "Buses", "token": {"cabin": saved(Seats=[HALF])}})
    assert line["error"]["code"] == "invalid_token"
    assert line["error"]["message"].endswith("it holds half a character at ['cabin']['marking']['Seats'][0]")


@pytest.mark.asyncio
async def test_so_are_the_text_of_a_press_and_of_a_launch():
    @petri_net(name="pressed", controls={"Say": ControlSpec.inject("In", str, "Say", kind="text")})
    def pressed() -> Net:
        return NetOperations.build([
            Place("In", str, ["b"], port=True), Transition("Eat", eat, inputs=[Arcs.take("x", "In")], waits_for_launch=True),
        ])

    runner = Harness(pressed)
    await runner.loaded("pressed")
    [line] = await runner.send("press", {"control": "Say", "value": HALF})
    assert line["error"] == {"code": "invalid_params", "message": "a text's value is " + says_so(HALF)}
    await runner.send("fire", {"transition": "Eat"})
    lines = await runner.send("launch", {"transition": "Eat", "value": HALF})
    assert lines[-1]["error"]["code"] == "invalid_params"
    assert r"a launch hands its firing 'a\ud83d', which holds half a character" in lines[-1]["error"]["message"]


# --- a key --------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("key", [HALF, "\udc00", "\ud83d"])
async def test_a_distinct_of_such_a_key_is_refused_as_it_is_asked(key):
    """Its answer would tell the key, which no line can carry."""
    harness = Harness(petri_net(name="shelf")(lambda: NetOperations.build([Place("In", str)])))
    await harness.send("load", {"net": "shelf"})
    [refused] = await harness.send("distinct", {"key": key, "places": ["Nowhere"], "nested_id": "no net"})
    assert refused["error"] == {"code": "invalid_params", "message": 'the text at "/params/key" holds half a character'}
    [told] = await harness.send("distinct", {"key": "\U0001f600"})
    assert told["result"]["key"] == "\U0001f600"


def shouted(text: str) -> str:
    """The key of a whole token that is half a character."""
    return HALF if text == "half" else text


def shelf(*tokens: str) -> Net:
    return NetOperations.build([
        Place("In", str, ["half"]), Place("Shelf", str, list(tokens), keys={"k": shouted}),
        Transition("Shelve", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Shelf")], inline=True),
    ], exposed=True, template="shelf")


def key_words(token: str = "a token") -> str:
    return f"key 'k' of {token} in 'Shelf' is {says_so(HALF)}"


def test_no_place_is_built_with_a_token_of_such_a_key():
    with pytest.raises(ValueError, match=re.escape(key_words())):
        shelf("half")


ENTERING: dict[str, Callable[[Net], Any]] = {
    "a put": lambda net: NestedNets.put(net, "Shelf", ["b", "half"]),
    "a replacement": lambda net: NestedNets.replace(net, "Shelf", net.place("Shelf").token_ids[0], "half"),
    "a marking": lambda net: NetJson.import_marking(net, {**net.export_marking(), "Shelf": ["half"]}),
}


@pytest.mark.parametrize("way", ENTERING)
def test_a_write_of_a_token_of_such_a_key_is_refused_and_changes_nothing(way):
    net = shelf("a")
    with pytest.raises(KeyFailedError) as refused:
        ENTERING[way](net)
    assert key_words() in str(refused.value) and refused.value.key == "k"
    assert type(refused.value.__cause__) is ValueError and str(refused.value.__cause__) == key_words()
    assert net.place("Shelf").tokens == ["a"]


@pytest.mark.asyncio
async def test_a_firing_that_would_land_one_fails_and_its_line_and_every_state_are_written():
    runner = Harness(petri_net(name="shelf")(shelf))
    await runner.loaded("shelf")
    lines, said = written(await runner.send("fire", {"wait": True}))
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    assert failed["kind"] == "result" and failed["error"] == f"KeyFailedError: {key_words()}"
    [state], more = written(await runner.send("get_state"))
    assert "error" not in state and said == more == ""


@pytest.mark.asyncio
async def test_an_inject_of_one_is_an_invalid_token():
    runner = Harness(petri_net(name="shelf")(shelf))
    await runner.loaded("shelf")
    [answer], _said = written(await runner.send("inject", {"place": "Shelf", "token": "half"}))
    assert answer["error"]["code"] == "invalid_token" and key_words() in answer["error"]["message"]


def test_one_that_a_change_in_a_carried_net_gives_leaves_its_token_without_keys():
    """As a number that is not finite does: the change stands and whoever made it meets the error."""
    bus = Bus(cabin=cabin())
    net = NetOperations.build([
        Place("Buses", Bus, [bus], nested=True, keys={"riders": Key(lambda bus: shouted("".join(bus.cabin.place("Seats").tokens)), kind=str)}),
    ], exposed=True)
    with pytest.raises(KeyFailedError, match=re.escape(f"key 'riders' of token 1 in 'Buses' is {says_so(HALF)}")):
        NestedNets.put(bus.cabin, "Seats", ["half"])
    assert bus.cabin.place("Seats").tokens == ["half"] and Query.distinct(net, "riders") == []
    NestedNets.put(bus.cabin, "Seats", ["way"])
    assert Query.distinct(net, "riders") == ["halfway"]


# --- a token a transition function makes ------------------------------------------------------------


def made(kind: str) -> Callable[[], Net]:
    """The net ``kind``: ``Make`` puts a token that holds half a character into ``Out``."""
    token = TOKENS[kind][0] if kind in TOKENS else Coloured(HALF) if kind == "coloured" else HALF

    def function(x: int) -> Any:
        return token

    function.__annotations__["return"] = type(token)

    @petri_net(name=kind)
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", type(token)),
            Transition("Make", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")], inline=True),
        ])

    return factory


# What a token of each kind holds, and where half a character stands in it. Pydantic writes
# ``\\ufffd`` for half a character in the key of a dict of texts, and raises in one of anything.
TOKENS: dict[str, tuple[Any, str]] = {
    "text": (HALF, ""),
    "note": (Note(text=HALF), " at ['text']"),
    "marks": (Note(text="b", marks={"\ufffd": 2, HALF: 1}), r" at ['marks']['a\ud83d']"),
    "anything": (Anything(held=({HALF: 1},)), r" at ['held'][0]['a\ud83d']"),
    "dataclass": (Holder(marked=Marked({(HALF, "b"): 1})), r" at ['marked']['marks'][('a\ud83d', 'b')]"),
}


def causes(error: Optional[BaseException]) -> list[type]:
    found = []
    while error is not None:
        found.append(type(error))
        error = error.__cause__
    return found


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, at", [(kind, at) for kind, (_token, at) in TOKENS.items()], ids=list(TOKENS))
async def test_a_save_fails_and_names_the_token(kind, at):
    net = made(kind)()
    await NetOperations.fire(net, wait=True)
    [token_id] = net.place_named("Out").token_ids
    with pytest.raises(ValueError) as failed:
        NetJson.save(net)
    assert str(failed.value) == f"token {token_id} of 'Out' will not encode as JSON: it holds half a character{at}"
    assert causes(failed.value) == [ValueError, HalfCharacterError, UnicodeEncodeError]


@pytest.mark.asyncio
async def test_so_does_one_while_a_firing_holds_the_token():
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", str),
        Transition("Make", lambda x: HALF, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")], inline=True),
        Transition("Eat", eat, inputs=[Arcs.take("x", "Out")], waits_for_launch=True),
    ])
    await NetOperations.fire(net, "Make", wait=True)
    [token_id] = net.place_named("Out").token_ids
    await NetOperations.fire(net, "Eat")
    assert not net.place_named("Out").tokens
    with pytest.raises(ValueError, match=f"^token {token_id} of 'Out' will not encode as JSON: it holds half a character$"):
        NetJson.save(net)


def test_a_save_of_a_token_whose_net_holds_one_names_both():
    bus = Bus(cabin=cabin())
    [inside] = NestedNets.put(bus.cabin, "Seats", [HALF])
    net = NetOperations.build([Place("Buses", Bus, [bus], nested=True, stepping="passive")])
    [token_id] = net.place_named("Buses").token_ids
    with pytest.raises(ValueError) as failed:
        NetJson.save(net)
    assert str(failed.value).startswith(f"token {token_id} of 'Buses' will not encode as JSON: ")
    assert f"token {inside} of 'Seats' will not encode as JSON: it holds half a character" in str(failed.value)


def written(lines: list[dict]) -> tuple[list[dict], str]:
    """``lines`` as the process writes them, read back, and what it says on stderr."""
    sink, said = io.BytesIO(), io.StringIO()
    with contextlib.redirect_stderr(said):
        assert ProtocolStream(sink).write(lines)
    return [json.loads(line) for line in sink.getvalue().decode().splitlines()], said.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, at", [(kind, at) for kind, (_token, at) in TOKENS.items()], ids=list(TOKENS))
@pytest.mark.parametrize("method, params", [("get_token", {"id": "2"}), ("query", {})])
async def test_an_answer_that_would_give_the_token_as_json_is_internal_and_names_it(kind, at, method, params):
    runner = Harness(made(kind))
    await runner.loaded(kind)
    await runner.send("fire", {"wait": True})
    [answer], _said = written(await runner.send(method, params))
    assert answer["error"] == {
        "code": "internal", "message": f"token '2' of place 'Out' will not encode as JSON: it holds half a character{at}",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("method, params", [("get_token", {"id": "1"}), ("query", {})])
async def test_so_is_one_that_would_give_the_net_of_a_token_that_holds_one(method, params):
    @petri_net(name="buses")
    def buses() -> Net:
        bus = Bus(cabin=cabin())
        NestedNets.put(bus.cabin, "Seats", [HALF])
        return NetOperations.build([Place("Buses", Bus, [bus], nested=True, stepping="passive")])

    runner = Harness(buses)
    await runner.loaded("buses")
    [answer], _said = written(await runner.send(method, params))
    assert answer["error"]["code"] == "internal"
    assert answer["error"]["message"].startswith("token '1' of place 'Buses' will not encode as JSON: ")
    assert "of 'Seats' will not encode as JSON: it holds half a character" in answer["error"]["message"]


@pytest.mark.asyncio
async def test_a_line_that_would_tell_its_colour_is_not_written_and_says_which_token_it_is():
    """``landed`` is left out, and told on stderr; each answer is ``internal``. The original error stands in both."""
    runner = Harness(made("coloured"))
    await runner.loaded("coloured")
    told = "surrogates not allowed; token '2' of place 'Out' holds half a character at ['fill']"
    lines, said = written(await runner.send("fire", {"wait": True}))
    assert "landed" not in [line.get("method") for line in lines]
    assert "a 'landed' notification is not JSON ('utf-8' codec can't encode" in said and said.count(told) == 2
    assert lines[-1]["error"]["code"] == "internal" and lines[-1]["error"]["message"].endswith(told)
    for method, params in (("get_state", None), ("get_place_tokens", {"place": "Out"})):
        [answer], said = written(await runner.send(method, params))
        assert answer["error"]["code"] == "internal" and answer["error"]["message"].endswith(told) and told in said


@pytest.mark.parametrize("line, told", [
    ({"id": "1", "result": {"marking": {"places": {"Level 1": {"ports": {"Lobby": {"tokens": [{"id": "7", "keys": {"k": HALF}}]}}}}}}},
     "token '7' of port 'Lobby' of subnet place 'Level 1' holds half a character at ['keys']['k']"),
    ({"method": "nested", "params": {"nested_id": "5", "event": {"method": "added", "params": {
        "place": "Hall", "port": "Door", "id": "3", "label": HALF}}}},
     "token '3' of port 'Door' of subnet place 'Hall', in the net with nested_id 5, holds half a character at ['label']"),
    ({"method": "failed", "params": {"firing": 3, "kind": HALF}}, "half a character stands at ['params']['kind']"),
    ({"id": "1", "result": {"place": "Out", "words": HALF}}, "half a character stands at ['result']['words']"),
    ({"id": "1", "result": {"values": ["b", HALF]}}, "half a character stands at ['result']['values'][1]"),
])
def test_a_line_that_will_not_encode_says_where(line, told):
    _lines, said = written([line])
    assert f"surrogates not allowed; {told}" in said


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", list(TOKENS))
async def test_its_label_shows_half_a_character_for_what_it_is(kind):
    """A label is then the token's ``repr``, which writes it out as ``\\ud83d``: the net goes on being told."""
    runner = Harness(made(kind))
    await runner.loaded(kind)
    lines, said = written(await runner.send("fire", {"wait": True}))
    [state], _said = written(await runner.send("get_state"))
    assert not said
    label = state["result"]["marking"]["places"]["Out"]["tokens"][0]["label"]
    assert label == repr(TOKENS[kind][0]) and r"a\ud83d" in label
    assert label == next(line for line in lines if line.get("method") == "landed")["params"]["produced"][0]["label"]


def test_a_token_that_holds_the_character_put_in_its_place_is_written():
    token = Note(text="b", marks={"\ufffd": 1})
    net = NetOperations.build([Place("Notes", Note, [token])])
    assert NetJson.save(net)["marking"]["Notes"] == [{"text": "b", "marks": {"\ufffd": 1}}]
    assert Labels.of(token) == '{"text":"b","marks":{"\ufffd":1}}'


@pytest.mark.parametrize("drawing", ["coloured", "simple"])
def test_a_drawing_fails_and_names_the_token(drawing):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = cabin()
    [token_id] = NestedNets.put(net, "Seats", [HALF])
    graph = RustworkxGraph.from_net(net)
    with pytest.raises(ValueError) as failed:
        if drawing == "simple":
            SimpleGraphvizVisualization.graph(graph)
        else:
            RustworkxToGraphviz.dot_source(graph, *RustworkxToGraphviz.activation_coloured_attr_functions(net))
    assert str(failed.value) == f"token {token_id} of place 'Seats' cannot be drawn: its text holds half a character"
    assert isinstance(failed.value.__cause__, UnicodeEncodeError)


@pytest.mark.asyncio
async def test_so_does_one_while_a_firing_holds_the_token_to_draw():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = NetOperations.build([
        Place("In", str, port=True), Transition("Eat", eat, inputs=[Arcs.take("x", "In")], waits_for_launch=True),
    ])
    NestedNets.put(net, "In", [HALF])
    await NetOperations.fire(net, "Eat")
    with pytest.raises(ValueError, match="^the token firing 1 took from place 'In' cannot be drawn: its text holds half a character$"):
        RustworkxToGraphviz.dot_source(
            RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
        )
