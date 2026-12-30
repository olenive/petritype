"""An error of the program's that quotes one of the library's, as a function passes it on
in words of its own, is told on the wire with each net named as a request addresses it
(PROTOCOL.md §3), as the library's error itself is: in the ``error`` of a
``function_returned`` when a function raises it once abandoned, in a ``failed``, in a stop
and in an error answer. No text spells the ``#`` and id the library names a net by."""

import asyncio
import contextlib
import datetime
import json
import re
import threading
from typing import Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ControlSpec, EncapsulatedNetError, Guards, Key, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Templates, Timings, Transition,
    TransitionStatuses, petri_net,
)
from petritype.core import net_components
from petritype.core.net_components import _Refusals
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runner.translate import NetNames

NOW = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
LIBRARY_ID = re.compile(r"#\d")
ENCAPSULATED = (
    "the net is encapsulated, so from outside it only its ports may be written. To make it land, "
    f"{net_components._PUT_IT_RIGHT}."
)


def shut_loft(net: str) -> str:
    """Every reason a put at ``Loft``, no port and not in the arc's reach, is refused for."""
    return (
        f"a put at place 'Loft' of {net} is refused: {ENCAPSULATED.removesuffix('.')}; also, input arc 'shed' of "
        f"transition 'Park', which hands the transition function {net}, does not name place 'Loft' in its reaches, and a "
        f"transition function changes only the places its arc reaches. Name it in the arc's reaches, reaches=('Loft',), "
        f"beside any it names already."
    )


WRITE_LOST = f"its firing ran out of time: {net_components._ABANDONED_WRITE_WHY}"
CANCELLED = f"its firing was cancelled: {net_components._ABANDONED_WRITE_WHY}"

Act = Callable[[Net], object]


# --- How a function passes an error of the library's on -------------------------------------------


def itself(act: Act, shed: Net) -> None:
    act(shed)


def quoted_while_handling(act: Act, shed: Net) -> None:
    try:
        act(shed)
    except Exception as refused:
        raise RuntimeError(f"no bay: {refused} (it left)") from None


def quoted_afterwards(act: Act, shed: Net) -> None:
    said = ""
    try:
        act(shed)
    except Exception as refused:
        said = str(refused)
    raise RuntimeError(f"no bay: {said} (it left)")


def its_repr_afterwards(act: Act, shed: Net) -> None:
    said = ""
    try:
        act(shed)
    except Exception as refused:
        said = repr(refused)
    raise RuntimeError(f"no bay: {said} (it left)")


def as_an_argument_afterwards(act: Act, shed: Net) -> None:
    kept: Optional[Exception] = None
    try:
        act(shed)
    except Exception as refused:
        kept = refused
    raise RuntimeError(kept)


# What each tells of a refusal of the class ``kind`` that says ``words``.
TELLS: dict[Callable[[Act, Net], None], Callable[[str, str], str]] = {
    itself: lambda kind, words: f"{kind}: {words}",
    quoted_while_handling: lambda kind, words: f"RuntimeError: no bay: {words} (it left)",
    quoted_afterwards: lambda kind, words: f"RuntimeError: no bay: {words} (it left)",
    its_repr_afterwards: lambda kind, words: f"RuntimeError: no bay: {kind}({repr(words)}) (it left)",
    as_an_argument_afterwards: lambda kind, words: f"RuntimeError: {words}",
}
each_way = pytest.mark.parametrize("tells", TELLS, ids=lambda tells: tells.__name__)


def put_at(place: str) -> Act:
    return lambda shed: NestedNets.put(shed, place, [1])


class Yard:
    """The net ``yard``: a shed, a net of its own, stands in ``Sheds``, and ``Park``
    takes it and does what the test gives, held at ``gate`` where that waits there,
    ``begun`` set as it comes to it."""

    def __init__(self, does: Callable[["Yard", Net], None], template: Optional[str] = None):
        self.gate, self.begun = threading.Event(), threading.Event()

        def park(shed: Net) -> PassOn[Net]:
            does(self, shed)
            return PassOn(shed)

        @petri_net(name="yard")
        def yard() -> Net:
            shed = NetOperations.build([Place("Bays", int, port=True), Place("Loft", int)], template=template)
            return NetOperations.build([
                Place("Sheds", Net, [shed], nested=True),
                Transition("Park", park, inputs=[Arcs.take("shed", "Sheds", reaches=("Bays",))],
                           outputs=[Arcs.output("out", "Sheds", passes_on="shed")], real_time_limit=1),
            ])

        self.factory = yard

    def wait(self) -> None:
        self.begun.set()
        assert self.gate.wait(5), "the gate opened"


class Wire:
    """Feeds the owner; every line written, and what an abandoned function's return is
    awaited by."""

    def __init__(self, *factories: Callable[[], Net]):
        self.source = ManualTime(NOW)
        self.owner = Owner(Registry.from_factories(list(factories)), real_time=self.source)
        self.lines: list[dict] = []
        self.returning: list = []
        self.next_id = 0

    async def follow(self, out) -> list[dict]:
        lines = list(out.lines)
        self.returning.extend(out.returning)
        for launch in out.launches:
            lines += await self.follow(await self.owner.completed(await launch.coroutine))
        return lines

    async def send(self, method: str, params: Optional[dict] = None) -> list[dict]:
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method, "params": params or {}}
        lines = await self.follow(await self.owner.handle(request))
        self.lines += lines
        return lines

    async def returned(self) -> list[dict]:
        returned = await asyncio.wait_for(self.returning.pop(0), 5)
        lines = await self.follow(await self.owner.function_returned(returned))
        self.lines += lines
        return lines

    async def shed(self) -> str:
        """The shed's ``nested_id``."""
        [line] = await self.send("get_state")
        return line["result"]["marking"]["places"]["Sheds"]["tokens"][0]["nets"][0]["nested_id"]


def told(lines: list[dict], method: str) -> dict:
    [line] = [line for line in lines if line.get("method") == method]
    return line["params"]


def spells_no_library_id(lines: list[dict]) -> None:
    assert not LIBRARY_ID.search(json.dumps(lines)), [line for line in lines if LIBRARY_ID.search(json.dumps(line))]


async def abandoned(yard: Yard, by: str = "limit") -> tuple[str, str]:
    """Fire ``Park``, abandon its function once it waits at the gate, past its limit or by a
    ``reset``, open the gate, and give the ``error`` its return tells and the shed's
    ``nested_id``."""
    wire = Wire(yard.factory)
    await wire.send("load", {"net": "yard"})
    shed = await wire.shed()
    if by == "limit":
        firing = asyncio.ensure_future(wire.send("fire", {"wait": True}))
        assert await asyncio.to_thread(yard.begun.wait, 5)
        wire.source.move_on(2 * SECOND)
        assert told(await firing, "failed")["abandoned"] is True
    else:
        wire.next_id += 1
        out = await wire.owner.handle({"id": "fire", "method": "fire", "params": {}})
        assert await asyncio.to_thread(yard.begun.wait, 5)
        await wire.send("reset")
        for launch in out.launches:
            await wire.follow(await wire.owner.completed(await launch.coroutine))
    yard.gate.set()
    error = told(await wire.returned(), "function_returned")["error"]
    spells_no_library_id(wire.lines)
    return error, shed


# --- An abandoned function's late error -----------------------------------------------------------


@each_way
@pytest.mark.parametrize("template", [None, "Shed"], ids=["no template", "a template"])
@pytest.mark.asyncio
async def test_a_write_refused_once_abandoned_is_told_with_the_net_as_a_request_addresses_it(tells, template):
    def does(yard: Yard, shed: Net) -> None:
        yard.wait()
        tells(put_at("Bays"), shed)

    error, shed = await abandoned(Yard(does, template))
    named = f"the net with nested_id {shed}" if template is None else f"net 'Shed' (nested_id {shed})"
    assert error == TELLS[tells]("ReadOnlyError", (
        f"a put at place 'Bays' on {named} is refused: the abandoned transition function of firing 1 of "
        f"transition 'Park' asked for it, and {WRITE_LOST}"
    ))


@each_way
@pytest.mark.asyncio
async def test_a_write_refused_before_it_was_abandoned_is_told_so_too(tells):
    def does(yard: Yard, shed: Net) -> None:
        kept: list[Exception] = []
        try:
            NestedNets.put(shed, "Loft", [1])
        except Exception as refused:
            kept.append(refused)
        yard.wait()

        def again(_shed: Net) -> None:
            raise kept[0]

        tells(again, shed)

    error, shed = await abandoned(Yard(does))
    assert error == TELLS[tells]("EncapsulatedNetError", shut_loft(f"the net with nested_id {shed}"))


@each_way
@pytest.mark.asyncio
async def test_the_net_of_a_generation_a_reset_replaced_is_one_that_is_not_loaded(tells):
    def does(yard: Yard, shed: Net) -> None:
        yard.wait()
        tells(put_at("Bays"), shed)

    error, _shed = await abandoned(Yard(does), by="reset")
    assert error == TELLS[tells]("ReadOnlyError", (
        "a put at place 'Bays' on a net that is not loaded is refused: the abandoned transition function of "
        f"firing 1 of transition 'Park' asked for it, and {CANCELLED}"
    ))


@pytest.mark.asyncio
async def test_an_error_that_quotes_two_refusals_names_the_net_of_each():
    def does(yard: Yard, shed: Net) -> None:
        yard.wait()
        said = []
        for place in ("Loft", "Bays"):
            try:
                NestedNets.put(shed, place, [1])
            except Exception as refused:
                said.append(str(refused))
        raise RuntimeError(f"{said[1]}; and {said[0]}")

    error, shed = await abandoned(Yard(does))
    refused = [
        f"a put at place '{place}' on the net with nested_id {shed} is refused: the abandoned transition function of "
        f"firing 1 of transition 'Park' asked for it, and {WRITE_LOST}" for place in ("Bays", "Loft")
    ]
    assert error == f"RuntimeError: {refused[0]}; and {refused[1]}"


# --- A failure, a stop and an answer --------------------------------------------------------------


@each_way
@pytest.mark.parametrize("method", ["fire", "start"])
@pytest.mark.asyncio
async def test_a_failure_that_quotes_a_refusal_names_its_net_too(tells, method):
    """The firing fails with the refusal its function met, then with the function's own
    error where that does not pass the refusal on."""
    yard = Yard(lambda _yard, shed: tells(put_at("Loft"), shed))
    wire = Wire(yard.factory)
    await wire.send("load", {"net": "yard"})
    shed = await wire.shed()
    refused = shut_loft(f"the net with nested_id {shed}")
    lines = await wire.send(method, {"wait": True} if method == "fire" else {})
    passes_it_on = tells in (itself, quoted_while_handling)
    alone = f"EncapsulatedNetError: {refused}"
    error = alone if tells is itself else told(lines, "failed")["error"]
    if not passes_it_on:
        own = TELLS[tells]("EncapsulatedNetError", refused)
        assert error == f"{alone.removesuffix('.')}; then its transition function failed: {own}"
    assert told(lines, "failed")["error"] == error and error.startswith(alone.removesuffix("."))
    await wire.send("get_log")
    spells_no_library_id(wire.lines)


def of_a_net_of_its_own(act: Act) -> Act:
    """``act`` on a net the function builds: one place ``A``, one transition ``T``."""
    def on_its_own(_shed: Net) -> object:
        return act(NetOperations.build([
            Place("A", int, [1]), Transition("T", lambda a: a, inputs=[Arcs.take("a", "A")], timing=Timings.after(SECOND)),
        ], clock=Clock.simulated(NOW)))

    return on_its_own


def fire_too_early(net: Net) -> object:
    return asyncio.run(NetOperations.fire(net, "T"))


def advance_past_it(net: Net) -> object:
    return NetOperations.advance(net, by=9 * SECOND)


def launch_what_waits_for_none(net: Net) -> object:
    return asyncio.run(NetOperations.launch(net, "T"))


def build_from_its_place(net: Net) -> object:
    return NetOperations.build([net.place("A")])


def build_from_the_place_of_a_net_that_is_gone(_net: Net) -> object:
    place = Place("B", int)
    NetOperations.build([place])
    return NetOperations.build([place])


def give_a_net_inside_a_clock(net: Net) -> object:
    around = NetOperations.build([Place("Nets", Net, [net], nested=True)])
    return NetOperations.set_clock(around.place("Nets").tokens[0], Clock.real())


def answer_otherwise(_net: Net) -> object:
    open_now = [True]
    net = NetOperations.build([
        Place("A", int, [1]),
        Transition("T", lambda a: a, guard=Guards.function(lambda a: open_now[0], name="open"),
                   inputs=[Arcs.take("a", "A")]),
    ])
    NetOperations.check_kept_answers(net)
    TransitionStatuses.of(net, "T")
    open_now[0] = False
    return TransitionStatuses.of(net, "T")


@each_way
@pytest.mark.parametrize("act", [
    fire_too_early, advance_past_it, launch_what_waits_for_none, build_from_its_place,
    build_from_the_place_of_a_net_that_is_gone, give_a_net_inside_a_clock, answer_otherwise,
], ids=lambda act: act.__name__)
@pytest.mark.asyncio
async def test_an_error_about_a_net_a_function_built_names_it_as_one_that_is_not_loaded(act, tells):
    does = of_a_net_of_its_own(act)
    for abandon in (False, True):
        def park(yard: Yard, shed: Net, abandon: bool = abandon) -> None:
            if abandon:
                yard.wait()
            tells(does, shed)

        yard = Yard(park)
        if abandon:
            error, _shed = await abandoned(yard)
        else:
            wire = Wire(yard.factory)
            await wire.send("load", {"net": "yard"})
            error = told(await wire.send("start"), "failed")["error"]
            spells_no_library_id(wire.lines)
        assert "a net that is not loaded" in error, error


def advance_too_far(_value: object) -> str:
    quoted_while_handling(of_a_net_of_its_own(advance_past_it), Net(places=[], transitions=[]))
    raise AssertionError("it raised")


@petri_net(name="unbuilt")
def unbuilt() -> Net:
    advance_too_far(None)
    raise AssertionError("it raised")


@petri_net(name="pressed", controls={"ask": ControlSpec.inject("Inbox", advance_too_far, "Ask")})
def pressed() -> Net:
    return NetOperations.build([Place("Inbox", str, port=True)])


@pytest.mark.asyncio
async def test_a_factory_and_a_control_that_quote_an_error_name_its_net():
    wire = Wire(unbuilt, pressed)
    refused = (await wire.send("load", {"net": "unbuilt"}))[-1]
    assert refused["error"]["code"] == "load_failed"
    await wire.send("load", {"net": "pressed"})
    pressing = (await wire.send("press", {"control": "ask"}))[-1]
    assert pressing["error"]["code"] == "internal"
    for answer in (refused, pressing):
        assert "RuntimeError: no bay: " in answer["error"]["message"]
        assert "a net that is not loaded" in answer["error"]["message"]
    spells_no_library_id(wire.lines)


@pytest.mark.asyncio
async def test_a_guard_that_quotes_an_error_names_its_net():
    @petri_net(name="guarded")
    def guarded() -> Net:
        def guard(a: int) -> bool:
            quoted_while_handling(put_at("Loft"), NetOperations.build([Place("Loft", int)]))
            return True

        return NetOperations.build([
            Place("A", int, [1]), Transition("T", lambda a: a, guard=Guards.function(guard), inputs=[Arcs.take("a", "A")]),
        ])

    wire = Wire(guarded)
    await wire.send("load", {"net": "guarded"})
    refused = (await wire.send("fire"))[-1]
    assert refused["error"]["code"] == "net_function_failed"
    assert "RuntimeError: no bay: a put at place 'Loft' on a net that is not loaded" in refused["error"]["message"]
    spells_no_library_id(wire.lines)


# --- Words alone, with nothing that links them to the library's error --------------------------------


@pytest.mark.parametrize("tells", [quoted_afterwards, its_repr_afterwards], ids=lambda tells: tells.__name__)
@pytest.mark.parametrize("of", ["the loaded net", "a net inside it", "a net that is not loaded"])
@pytest.mark.asyncio
async def test_words_that_name_a_net_by_its_id_name_it_as_a_request_addresses_it(of, tells):
    """In an error answer and as a run stops, of a guard; in an answer to a press, of a
    control's function. No firing's function met the refusal there."""
    nets: dict[str, Net] = {}

    def broken(a: object) -> bool:
        tells(put_at("Loft"), nets[of])
        raise AssertionError("it raised")

    @petri_net(name="yard", controls={"ask": ControlSpec.inject("Door", broken, "Ask")})
    def yard() -> Net:
        shed = nets["a net inside it"] = NetOperations.build([Place("Loft", int)])
        nets["a net that is not loaded"] = NetOperations.build([Place("Loft", int)])
        nets["the loaded net"] = NetOperations.build([
            Place("Sheds", Net, [shed], nested=True), Place("Loft", int), Place("Door", int, port=True), Place("In", int, [1]),
            Transition("T", lambda a: None, guard=Guards.function(broken), inputs=[Arcs.take("a", "In")]),
        ])
        return nets["the loaded net"]

    wire = Wire(yard)
    await wire.send("load", {"net": "yard"})
    name = {
        "the loaded net": "net 'yard'", "a net inside it": f"the net with nested_id {await wire.shed()}",
    }.get(of, of)
    messages = [
        (await wire.send("fire"))[-1]["error"]["message"], (await wire.send("press", {"control": "ask"}))[-1]["error"]["message"],
        told(await wire.send("start"), "execution_stopped")["message"],
    ]
    for message in messages:
        assert f"a put at place 'Loft' o{'n' if ' on ' in message else 'f'} {name} is refused: " in message.replace("\\'", "'")
    spells_no_library_id(wire.lines)


@pytest.mark.asyncio
async def test_a_failure_told_after_a_refusal_names_the_net_its_words_name():
    """The function meets a refusal, and then keeps the words of one of a net it built."""
    def does(_yard: Yard, shed: Net) -> None:
        with contextlib.suppress(EncapsulatedNetError):
            NestedNets.put(shed, "Loft", [1])
        quoted_afterwards(of_a_net_of_its_own(advance_past_it), shed)

    wire = Wire(Yard(does).factory)
    await wire.send("load", {"net": "yard"})
    error = told(await wire.send("fire", {"wait": True}), "failed")["error"]
    _first, then = error.split("; then its transition function failed: RuntimeError: no bay: ")
    assert "transition 'T' of a net that is not loaded is due to fire" in then
    spells_no_library_id(wire.lines)


@pytest.mark.asyncio
async def test_each_key_that_fails_names_the_net_its_words_name():
    """The key of the shed's token and that of the token that carries the net around it."""
    full: list[str] = []

    def keyed(name: str, net: Net) -> Place:
        def count(_net: Net) -> int:
            if full:
                raise RuntimeError(f"no bay for {name}: {full[0]}")
            return 1

        return Place(name, Net, [net], nested=True, keys={"count": Key(count, kind=int)})

    @petri_net(name="town")
    def town() -> Net:
        shed = NetOperations.build([Place("Bays", int, port=True)], exposed=True)
        return NetOperations.build([keyed("Yards", NetOperations.build([keyed("Sheds", shed)], exposed=True))], exposed=True)

    wire = Wire(town)
    await wire.send("load", {"net": "town"})
    [state] = await wire.send("get_state")
    yard = state["result"]["marking"]["places"]["Yards"]["tokens"][0]["nets"][0]["nested_id"]
    [state] = await wire.send("get_state", {"nested_id": yard})
    shed = state["result"]["marking"]["places"]["Sheds"]["tokens"][0]["nets"][0]["nested_id"]
    full.append(f"net '#{shed}' is full")
    refused = (await wire.send("inject", {"nested_id": shed, "place": "Bays", "token": 1}))[-1]["error"]
    assert refused["code"] == "key_failed"
    for name in ("Sheds", "Yards"):
        assert f"no bay for {name}: the net with nested_id {shed} is full" in refused["message"]
    spells_no_library_id(wire.lines)


@pytest.mark.asyncio
async def test_a_module_that_fails_on_import_names_the_net_its_words_name(tmp_path, monkeypatch):
    (tmp_path / "a_shed_that_is_full.py").write_text("raise RuntimeError(\"net '#7' is full\")\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    wire = Wire()
    refused = (await wire.send("load", {"module": "a_shed_that_is_full", "function": "yard"}))[-1]["error"]
    assert refused["message"] == "importing a_shed_that_is_full: RuntimeError: a net that is not loaded is full"


@pytest.mark.parametrize("text, said", [
    ("a put on net '#7' is refused", "a put on <7> is refused"),
    ("the net '#7' is inside net '#8'; '#7' is held", "<7> is inside <8>; <7 again> is held"),
    ("RuntimeError('of net \\'#7\\'')", "RuntimeError('of <7>')"),
    ("order '#7' of net 'Shed', net '#x', net #7 and '#8'", "order '#7' of net 'Shed', net '#x', net #7 and '#8'"),
    ("net '#7' has order '#8'", "<7> has order '#8'"),
    ("net '#7", "net '#7"),
    ("", ""),
])
def test_only_what_the_library_says_of_a_net_is_read_as_one(text, said):
    assert NetNames.read_out(text, lambda net_id: (f"<{net_id}>", f"<{net_id} again>")) == said


def test_a_name_is_spelt_with_the_quote_marks_of_the_words_it_stands_in():
    assert NetNames.read_out(repr("it's \"of\" net '#7'"), lambda net_id: NetNames.loaded("yard")) == \
        repr("it's \"of\" net 'yard'")


@pytest.mark.asyncio
async def test_an_injected_net_whose_template_is_refused_a_write_names_the_net():
    """The template's factory writes a net it built past its port, which refuses the
    token; the answer says why without the library's id."""
    @Templates.template("Refused Shed")
    def refused_shed() -> Net:
        shed = NetOperations.build([Place("Loft", int)])
        NestedNets.put(shed, "Loft", [1])
        return shed

    @petri_net(name="yard")
    def yard() -> Net:
        return NetOperations.build([Place("Sheds", Net, nested=True, port=True)])

    try:
        wire = Wire(yard)
        await wire.send("load", {"net": "yard"})
        saved = {"template": "Refused Shed", "marking": {}, "params": {}, "switched_on": {}, "autonomous": {}}
        refused = (await wire.send("inject", {"place": "Sheds", "token": saved}))[-1]["error"]
        assert refused["code"] == "invalid_token"
        assert f"a put at place 'Loft' of a net that is not loaded is refused: {ENCAPSULATED}" in refused["message"]
        spells_no_library_id(wire.lines)
    finally:
        Templates.forget("Refused Shed")


@pytest.mark.parametrize("seat", ["a thread", "a task", "inline"])
@pytest.mark.asyncio
async def test_a_refusal_met_at_an_earlier_try_is_named_where_a_later_try_quotes_it(seat: str):
    """Told in the ``failed`` of the last try, whichever way the function runs; the try
    that met the refusal is told as a ``try_failed``."""
    said: list[str] = []

    def park_now(shed: Net) -> PassOn[Net]:
        if said:
            raise RuntimeError(f"still no bay: {said[0]}")
        try:
            NestedNets.put(shed, "Loft", [1])
        except Exception as refused:
            said.append(str(refused))
        return PassOn(shed)

    async def park_async(shed: Net) -> PassOn[Net]:
        return park_now(shed)

    @petri_net(name="yard")
    def yard() -> Net:
        return NetOperations.build([
            Place("Sheds", Net, [NetOperations.build([Place("Loft", int)])], nested=True),
            Transition("Park", park_async if seat == "a task" else park_now, inputs=[Arcs.take("shed", "Sheds")],
                       outputs=[Arcs.output("out", "Sheds", passes_on="shed")], inline=seat == "inline",
                       tries=2, wait_between_tries=Timings.after(datetime.timedelta(0))),
        ])

    wire = Wire(yard)
    await wire.send("load", {"net": "yard"})
    shed = await wire.shed()
    await wire.send("fire", {"wait": True})
    refused = shut_loft(f"the net with nested_id {shed}")
    assert told(wire.lines, "try_failed")["error"] == f"EncapsulatedNetError: {refused}"
    assert told(wire.lines, "failed")["error"] == f"RuntimeError: still no bay: {refused}"
    spells_no_library_id(wire.lines)


# --- What is kept ---------------------------------------------------------------------------------


def test_what_an_event_keeps_of_a_quoting_error_holds_no_traceback():
    net = NetOperations.build([Place("Loft", int)])
    with pytest.raises(RuntimeError) as raised:
        quoted_while_handling(put_at("Loft"), net)
    twin = _Refusals.twin(raised.value)
    assert twin is not None and twin.__traceback__ is None and twin.__context__ is None
    [refusal] = twin.quotes.values()
    assert refusal.__traceback__ is None and refusal._nets == (net, None)
    assert _Refusals.twin(RuntimeError("no net is named")) is None


def named(net: Net, around: bool) -> tuple[str, str]:
    return f"<net {net.net_id}>", "<that net>"


def test_a_quote_spelt_by_repr_with_both_kinds_of_quote_mark_in_it_is_found():
    net = NetOperations.build([Place("Clerk's \"in\"", int)])
    with pytest.raises(EncapsulatedNetError) as raised:
        NestedNets.put(net, "Clerk's \"in\"", [1])
    quoting = RuntimeError(f"no bay: {raised.value!r}")
    assert _Refusals.words(quoting, named) is None, "nothing links the two"
    quoting.__cause__ = raised.value
    renamed = _Refusals.words(raised.value, named)
    assert renamed is not None and f"of <net {net.net_id}> is refused" in renamed
    assert _Refusals.words(quoting, named) == f"no bay: EncapsulatedNetError({renamed!r})"


def test_an_error_whose_words_hold_another_s_is_named_whole():
    inner, outer = NetOperations.build([]), NetOperations.build([])

    def one(name: Callable[[Net], str]) -> str:
        return f"{name(inner)} is full"

    def both(name: Callable[[Net], str]) -> str:
        return f"{name(inner)} is full, inside {name(outer)}"

    errors = [_Refusals.naming(ValueError(words(_Refusals.library_name)), words) for words in (one, both)]
    quoting = RuntimeError(f"{errors[1]}; {errors[0]}")
    quoting.__cause__, quoting.__context__ = errors
    assert _Refusals.words(quoting, named) == (
        f"<net {inner.net_id}> is full, inside <net {outer.net_id}>; <net {inner.net_id}> is full"
    )
