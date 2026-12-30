"""A token's keys are worked out once, as it lands in its place, and kept while it
rests there: every read uses the kept keys. They are worked out again on a
replacement, and as a net the token carries changes, at any depth, for each carrier
on the way outward, the innermost first, once the program's call that made the
change is whole: each carrier once a call, and no read asks. Where that working out
fails, the change stands, the call raises the error, and the token rests without
keys until a later change gives it lawful ones (``rules/nets-and-tokens.md`` 9, 12).
A run works them out as each change it makes is whole, and a key that fails there
ends it as a failed firing does; the protocol runner answers a request whose change a
key failed ``key_failed``, stops a running net with the reason ``key_failed``, and tells
any other by a ``key_failed`` notification."""

import asyncio
import dataclasses
import datetime
import math
import sys
from pathlib import Path
from typing import AbstractSet, Any, Union

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))

from petritype import petri_net  # noqa: E402
from petritype.core.filters import Filters  # noqa: E402
from petritype.core.keys import Key, Keys, Query  # noqa: E402
from petritype.core.net_components import Arcs, NestedNets, Net, NetOperations, Place, Transition  # noqa: E402
from petritype import Clock, ControlSpec, ExecutionMode, KeyFailedError, ManualTime, RunContext, Runner, Timings  # noqa: E402
from petritype.core.serialisation import Templates  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.translate import Paths  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from tests.firing_helpers import HeldStarts  # noqa: E402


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


# Each way the level of a tank holding 1 and ``amount`` cannot be read: the words of the
# ``KeyFailedError`` it gives, and its cause, the function's error or the check of its answer.
UNREADABLE = [
    (-10, "key 'level' of token 1 in 'Tanks' cannot be read: its function raised RuntimeError: a tank below empty",
     RuntimeError, "a tank below empty"),
    (200, "key 'level' of token 1 in 'Tanks' is str; the key is declared a number with a fraction (float)",
     TypeError, "key 'level' of a token in 'Tanks' is str; the key is declared a number with a fraction (float)"),
    (49, "key 'level' of token 1 in 'Tanks' is inf; a key with a fraction is a finite number",
     ValueError, "key 'level' of a token in 'Tanks' is inf; a key with a fraction is a finite number"),
]


def as_a_landing_raises(raised: BaseException, words: str, cause: type, said: str, token_id) -> None:
    """``raised`` is the error a landing raises for the same key: ``KeyFailedError``,
    a ``ValueError``, which names the key, the place and the token, its cause the
    function's error, or for an answer not of its kind or not finite the check's."""
    assert type(raised) is KeyFailedError and isinstance(raised, ValueError) and str(raised) == words
    assert (raised.key, raised.place, raised.token_id) == ("level", "Tanks", token_id)
    assert type(raised.__cause__) is cause and str(raised.__cause__) == said


class TestAKeyThatCannotBeWorkedOutAgain:
    """A key function that raises, or answers a key not of its kind or not finite, as
    a net its token carries changes: the change stands, the call that made it raises
    the error a landing raises for that key, and the token rests without keys, which
    equal nothing and have no order, until a later change gives it lawful ones."""

    @pytest.mark.parametrize(("amount", "words", "cause", "said"), UNREADABLE)
    def test_the_change_stands_the_call_raises_and_the_token_rests_without_keys(self, amount, words, cause, said):
        pytest.importorskip("rustworkx")
        from petritype import TransitionStatuses
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel

        net = tanks()
        place = net.place_named("Tanks")
        tank = place.tokens[0]
        with pytest.raises(KeyFailedError) as raised:
            NestedNets.put(tank, "Level", [amount])
        as_a_landing_raises(raised.value, words, cause, said, 1)
        assert tank.place_named("Level").tokens == [1, amount], "the change stands"
        assert len(place.tokens) == 1
        assert [match.keys for match in Query.matches(net)] == [{}]
        assert Query.matches(net, Filters.equal("kind", "tank")) == [], "no key: it equals nothing"
        assert Query.distinct(net, "level") == [] and Query.distinct(net, "kind") == []
        assert NodeLabel.default_place(place, str, Filters.equal("kind", "tank"), net.params).splitlines()[1:] == [
            "(Net) 0 / 1", "(1 hidden by filter)",
        ]
        status = TransitionStatuses.of_net(net)["Drain"]
        assert not status.enabling.enabled and not status.enabling_failed, "no order: no filter keeps it"
        assert len(place.tokens) == 1

    @pytest.mark.parametrize(("amount", "words", "cause", "said"), UNREADABLE)
    def test_a_landing_raises_the_same_kind_of_error_and_nothing_lands(self, amount, words, cause, said):
        """A token whose key cannot be read as it lands is refused: the same error,
        with no token id, since it never rests in the place."""
        net = tanks()
        tank = NetOperations.build([Place("Level", int, [1, amount])], exposed=True)
        with pytest.raises(KeyFailedError) as raised:
            NestedNets.put(net, "Tanks", [tank])
        said_of_it = f"a put into place 'Tanks' is refused: {words.replace('token 1', 'a token')}"
        as_a_landing_raises(raised.value, said_of_it, cause, said, None)
        assert len(net.place_named("Tanks").tokens) == 1, "nothing lands"

    @pytest.mark.counts_calls
    def test_a_later_lawful_change_gives_the_token_its_keys_again(self):
        asked: list[int] = []

        def level(tank: Net) -> float:
            asked.append(sum(tank.place_named("Level").tokens))
            return level_of(tank)

        net = NetOperations.build([
            Place("Tanks", Net, [NetOperations.build([Place("Level", int, [1])], exposed=True)], nested=True,
                  stepping="passive", keys={"level": Key(level, kind=float)}),
        ], exposed=True)
        tank = net.place_named("Tanks").tokens[0]
        del asked[:]
        with pytest.raises(KeyFailedError, match="a tank below empty"):
            NestedNets.put(tank, "Level", [-10])
        assert asked == [-9]
        assert [match.keys for match in Query.matches(net)] == [{}] and asked == [-9], "a read asks nothing"
        [below] = tank.place_named("Level").token_ids[1:]
        NestedNets.remove(tank, "Level", below)
        assert asked == [-9, 1], "the removal works them out again, once"
        assert [match.keys for match in Query.matches(net)] == [{"level": 1.0}] and asked == [-9, 1]

    @pytest.mark.counts_calls
    def test_where_two_carriers_fail_the_inner_s_error_is_raised_and_the_outer_s_noted(self):
        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, fails=fails)
        fails.update({"Bays", "Yards"})
        del asked[:]
        with pytest.raises(KeyFailedError, match="the Bays key broke") as raised:
            NestedNets.put(bay, "Crates", [2])
        assert asked == ["Bays(2)", "Yards(2)"], "each asked once, the innermost first"
        assert (raised.value.key, raised.value.place, raised.value.token_id) == ("crates", "Bays", 1)
        assert raised.value.__notes__ == [
            "petritype: the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
            "key 'crates' of token 1 in 'Yards' cannot be read: its function raised RuntimeError: the Yards key broke",
        ]
        assert [match.keys for match in Query.matches(outer)] == [{}]
        assert [match.keys for match in Query.matches(inner, places=["Bays"])] == [{}]

    @pytest.mark.counts_calls
    def test_a_firing_whose_carrier_s_key_fails_lands_and_its_call_raises(self):
        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, fails=fails)
        fails.add("Yards")
        del asked[:]
        with pytest.raises(KeyFailedError, match="the Yards key broke") as raised:
            run(NetOperations.fire(bay, "Load", wait=True))
        assert (raised.value.key, raised.value.place, raised.value.token_id) == ("crates", "Yards", 1)
        assert type(raised.value.__cause__) is RuntimeError
        assert bay.place_named("Loaded").tokens == [1] and bay.place_named("Crates").tokens == [], "it landed"
        assert asked == ["Bays(0)", "Yards(0)"]
        assert [match.keys for match in Query.matches(inner, places=["Bays"])] == [{"crates": 0}]
        assert [match.keys for match in Query.matches(outer)] == [{}]

    @pytest.mark.counts_calls
    def test_an_error_the_call_raises_itself_carries_a_note_of_the_key_that_failed(self):
        """A fire lands what has returned before it launches: the landing changes the
        carried net, whose carrier's key fails, and the fire is then refused. The
        refusal goes out of the call, noting the key's error."""
        from petritype import NotEnabledError

        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, fails=fails, on_a_thread=True)
        del asked[:]

        async def go():
            await NetOperations.fire(bay, "Load")
            assert asked == ["Bays(0)", "Yards(0)"], "the launch took the crate"
            fails.add("Bays")
            await NetOperations.until_returned(bay)
            with pytest.raises(NotEnabledError) as refused:
                await NetOperations.fire(bay, "Load")
            return refused.value

        refused = run(go())
        assert bay.place_named("Loaded").tokens == [1], "it landed first"
        assert asked == ["Bays(0)", "Yards(0)"] * 2, "and the landing asked each once"
        assert refused.__notes__[-1] == (
            "petritype: the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
            "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
        )
        assert [match.keys for match in Query.matches(inner, places=["Bays"])] == [{}]

    @pytest.mark.parametrize(("amount", "words", "cause", "said"), UNREADABLE)
    def test_a_net_built_with_a_seed_whose_net_changed_so_its_key_cannot_be_read_is_refused(
        self, amount, words, cause, said,
    ):
        """As before keys were kept: the seed was checked as its place was built, and
        is checked again as its net is, its net having changed in between. The key's
        error is a ``ValueError``, which the build refuses with as pydantic does."""
        tank = NetOperations.build([Place("Level", int, [1])], exposed=True)
        place = Place("Tanks", Net, [tank], nested=True, stepping="passive", keys={"level": level_of})
        NestedNets.put(tank, "Level", [amount])
        with pytest.raises(ValidationError) as refused:
            NetOperations.build([place], exposed=True)
        assert words.replace("token 1", "a token") in str(refused.value)


# --- the protocol runner answers a request whose change a key failed ---------------------------------


def recorded_tanks(asked: list):
    """The factory of ``tanks``, its ``level`` noting the level it is asked of."""
    def level(tank: Net) -> float:
        asked.append(sum(tank.place_named("Level").tokens))
        return level_of(tank)

    @petri_net(name="tanks")
    def factory() -> Net:
        return NetOperations.build([
            Place("Tanks", Net, [NetOperations.build([Place("Level", int, [1])], exposed=True)], nested=True,
                  stepping="passive", keys={"level": level, "kind": Key(lambda tank: "tank", kind=str)}),
            Transition("Drain", drain, inputs=[Arcs.take("tank", "Tanks", filter=Filters.at_least("level", 0.0))]),
        ], exposed=True)

    return factory


def recorded_port(asked: list, fails: AbstractSet[str], on_a_thread: bool = False):
    """The factory of the port of ``TestAChangeInACarriedNet``, its places stepped
    inner first, with a second crate in its bay."""
    @petri_net(name="port")
    def factory() -> Net:
        outer, _inner, bay = TestAChangeInACarriedNet.port(
            asked, loads=True, fails=fails, on_a_thread=on_a_thread, stepping="inner_first",
        )
        NestedNets.put(bay, "Crates", [2])
        return outer

    return factory


class Wire:
    """An owner, a request at a time, each answer's lines and its launches."""

    def __init__(self, factory, real_time=None) -> None:
        self.owner = Owner(Registry.from_factories([factory]), real_time=real_time)
        self.sent = 0

    async def send(self, method: str, params=None):
        self.sent += 1
        return await self.owner.handle({"id": str(self.sent), "method": method, "params": params or {}})

    async def answer(self, method: str, params=None) -> dict:
        return list((await self.send(method, params)).lines)[-1]

    async def woken(self, out) -> list:
        """The lines of each wake ``out`` handed out, and of those they hand out."""
        lines, queue = [], list(out.launches)
        while queue:
            more = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(more.lines)
            queue.extend(more.launches)
        return lines


def where(owner: Owner, net: Net) -> dict:
    """A net inside the loaded net as an answer names it, by its path and nested id."""
    found = NestedNets.find(owner._loaded.outer.net, net.net_id)
    assert found is not None
    return {"path": [step.wire() for step in Paths.of_steps(found[0])], "nested_id": str(net.net_id)}


@pytest.mark.counts_calls
class TestTheProtocolRunner:
    """A request whose change a key fails is answered ``key_failed``, though the
    change stood: its notifications are sent as usual, the error's ``data`` names the
    key, its place and the token, and the state shows the change and the token
    without keys. So is an answer that waits for a firing whose end fails a key. A
    net the runner runs stops with the reason ``key_failed``, and a key that neither
    an answer nor a stop tells is told by a ``key_failed`` notification."""

    @pytest.mark.parametrize(("amount", "words", "cause", "said"), UNREADABLE)
    def test_an_inject_into_a_carried_net_is_answered_key_failed(self, amount, words, cause, said):
        asked: list = []
        wire = Wire(recorded_tanks(asked))

        async def go():
            await wire.send("load", {"net": "tanks"})
            token = (await wire.answer("get_state"))["result"]["marking"]["places"]["Tanks"]["tokens"][0]
            assert token["keys"] == {"level": 1.0, "kind": "tank"} and asked == [1]
            nested_id = token["nets"][0]["nested_id"]
            out = await wire.send("inject", {"place": "Level", "nested_id": nested_id, "token": amount})
            *told, answer = out.lines
            assert [line["method"] for line in told] == ["nested", "enabled"], "the change is told"
            assert told[0]["params"]["event"]["method"] == "added"
            assert told[1]["params"]["transitions"]["Drain"]["enabling_degree"] == 0
            assert answer == {"id": "3", "error": {
                "message": f"KeyFailedError: {words}", "code": "key_failed",
                "data": {"key": "level", "place": "Tanks", "token": "1"},
            }}
            assert asked == [1, 1 + amount], "asked once, as the change was whole"
            del asked[:]
            inner = (await wire.answer("get_state", {"nested_id": nested_id}))["result"]["marking"]
            assert [token["label"] for token in inner["places"]["Level"]["tokens"]] == ["1", str(amount)]
            token = (await wire.answer("get_state"))["result"]["marking"]["places"]["Tanks"]["tokens"][0]
            assert token["keys"] == {}, "it rests without keys"
            tank = {"function": "equal", "key": "kind", "value": "tank"}
            assert (await wire.answer("query", {"filter": tank}))["result"]["count"] == 0
            assert (await wire.answer("distinct", {"key": "level"}))["result"]["values"] == []
            assert (await wire.answer("distinct", {"key": "kind"}))["result"]["values"] == []
            assert asked == [], "no read asks"

        run(go())

    @pytest.mark.parametrize("failing", [("Bays",), ("Bays", "Yards")])
    def test_a_fire_whose_firing_lands_in_a_carried_net_is_answered_key_failed(self, failing):
        """The loaded net's choice is the bay's ``Load``, inline, which launches and
        lands within the request; the innermost key that fails is answered, the others
        noted in the message."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails))

        async def go():
            await wire.send("load", {"net": "port"})
            fails.update(failing)
            del asked[:]
            out = await wire.send("fire")
            *told, answer = out.lines
            assert [line["event"]["method"] for line in (each["params"] for each in told)
                    if "event" in line][:2] == ["launched", "landed"]
            assert asked == ["Bays(1)", "Yards(1)"]
            yard = wire.owner._loaded.outer.net.place_named("Yards").tokens[0]
            bay = yard.place_named("Bays").tokens[0]
            assert bay.place_named("Loaded").tokens == [1] and bay.place_named("Crates").tokens == [2]
            words = "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
            if "Yards" in failing:
                words += (
                    "; the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
                    "key 'crates' of token 1 in 'Yards' cannot be read: its function raised RuntimeError: the "
                    "Yards key broke"
                )
            assert answer == {"id": "2", "error": {
                "message": f"KeyFailedError: {words}", "code": "key_failed",
                "data": {"key": "crates", "place": "Bays", "token": "1", **where(wire.owner, yard)},
            }}

        run(go())

    @pytest.mark.parametrize("failing", ["Yards", "Bays"])
    @pytest.mark.parametrize("on_a_thread", [False, True])
    def test_a_running_net_stops_saying_the_key_failed(self, on_a_thread, failing):
        """Inline, the key fails in the run's turn; on a thread, at the wake that
        lands the firing. Either way the run stops and launches nothing more:
        ``execution_stopped``, reason ``key_failed``, with the key's error and the
        ``data`` a ``key_failed`` answer carries, the net inside named where the key
        is of a place there, its members in the order the protocol writes them."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails, on_a_thread=on_a_thread))

        async def go():
            await wire.send("load", {"net": "port"})
            del asked[:]
            if not on_a_thread:
                fails.add(failing)
            out = await wire.send("start")
            lines = list(out.lines)
            if on_a_thread:
                assert asked == ["Bays(1)", "Yards(1)"], "the launch took the crate"
                fails.add(failing)
            lines += await wire.woken(out)
            [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
            yard = wire.owner._loaded.outer.net.place_named("Yards").tokens[0]
            assert stopped == {
                "reason": "key_failed", "error_type": "KeyFailedError",
                "message": f"key 'crates' of token 1 in '{failing}' cannot be read: its function raised RuntimeError: "
                           f"the {failing} key broke",
                "data": {"key": "crates", "place": failing, "token": "1",
                         **(where(wire.owner, yard) if failing == "Bays" else {})},
                "marking_stamp": stopped["marking_stamp"], "running": False, "running_stamp": 2,
            }
            assert list(stopped) == ["reason", "error_type", "message", "data", "marking_stamp", "running", "running_stamp"]
            assert list(stopped["data"]) == ["key", "place", "token", *(["path", "nested_id"] * (failing == "Bays"))]
            assert not [line for line in lines if line.get("method") == "key_failed"], "one telling"
            assert asked == ["Bays(1)", "Yards(1)"] * (2 if on_a_thread else 1)
            bay = yard.place_named("Bays").tokens[0]
            assert bay.place_named("Loaded").tokens == [1] and bay.place_named("Crates").tokens == [2]
            state = (await wire.answer("get_state"))["result"]["marking"]
            inner = (await wire.answer("get_state", {"nested_id": str(yard.net_id)}))["result"]["marking"]
            assert [state["places"]["Yards"]["tokens"][0]["keys"], inner["places"]["Bays"]["tokens"][0]["keys"]] == (
                [{}, {"crates": 1}] if failing == "Yards" else [{"crates": 1}, {}]
            ), "it rests without keys"

        run(go())

    @pytest.mark.parametrize("wait", [False, True])
    def test_an_answer_that_waits_for_a_landing_that_fails_a_key_is_key_failed(self, wait, caplog):
        """The firing of a ``fire`` is in a net inside, and its landing at the wake fails the
        bay's key: the change stands, and the firing landed and is told. With ``wait`` the
        answer waits for the end and is ``key_failed``, after the landing's lines, the one
        telling of it: no ``key_failed`` notification. Without, the ``fire`` was answered at
        launch, and the notification tells the key. The runner logs it, as it does every key
        that fails at a wake."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails, on_a_thread=True))

        async def go():
            await wire.send("load", {"net": "port"})
            del asked[:]
            out = await wire.send("fire", {"wait": True} if wait else {})
            assert any(line.get("id") == "2" for line in out.lines) is not wait, "with wait it waits for its firing"
            assert asked == ["Bays(1)", "Yards(1)"]
            fails.add("Bays")
            with caplog.at_level("WARNING", logger="petritype.runner.owner"):
                lines = await wire.woken(out)
            yard = wire.owner._loaded.outer.net.place_named("Yards").tokens[0]
            words = "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
            data = {"key": "crates", "place": "Bays", "token": "1", **where(wire.owner, yard)}
            [answer] = [line for line in lines if line.get("id") == "2" or line.get("method") == "key_failed"]
            if wait:
                assert answer == {"id": "2", "error": {
                    "message": f"KeyFailedError: {words}", "code": "key_failed", "data": data,
                }}
            else:
                told = answer["params"]
                assert (told["data"], told["error_type"], told["message"]) == (data, "KeyFailedError", words)
            landed = [index for index, line in enumerate(lines)
                      if line.get("method") == "nested" and line["params"]["event"]["method"] == "landed"]
            assert landed and landed[-1] < lines.index(answer), "the landing is told first"
            assert asked == ["Bays(1)", "Yards(1)"] * 2
            [record] = [each for each in caplog.records if "could not be worked out" in each.getMessage()]
            assert "key 'crates' of token 1 in 'Bays' cannot be read" in record.getMessage()
            bay = yard.place_named("Bays").tokens[0]
            assert bay.place_named("Loaded").tokens == [1], "it landed"
            state = (await wire.answer("get_state", {"nested_id": str(yard.net_id)}))["result"]["marking"]
            assert state["places"]["Bays"]["tokens"][0]["keys"] == {}, "it rests without keys"

        run(go())

    def test_a_running_net_answers_the_waiting_answer_and_stops(self, monkeypatch):
        """The host's ``fire`` with ``wait`` launches the bay's ``Load`` before the net
        is started; the run's turn finds nothing more to fire. The landing at the
        wake fails the bay's key: the answer that waits is ``key_failed``, then the
        run stops, ``key_failed``, with the same ``data``, as the answer of a firing that
        fails comes before the stop it gives. No ``key_failed`` notification."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails, on_a_thread=True))

        async def go():
            await wire.send("load", {"net": "port"})
            del asked[:]
            starts = HeldStarts(monkeypatch)
            fired = await wire.send("fire", {"wait": True})
            started = await wire.send("start")
            assert started.lines[-1]["result"]["status"] == "started" and started.launches == []
            assert asked == ["Bays(1)", "Yards(1)"], "one launch, the host's"
            fails.add("Bays")
            starts.open.set()
            lines = await wire.woken(fired)
            yard = wire.owner._loaded.outer.net.place_named("Yards").tokens[0]
            data = {"key": "crates", "place": "Bays", "token": "1", **where(wire.owner, yard)}
            words = "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
            [answer] = [line for line in lines if line.get("id") == "2"]
            [stopped] = [line for line in lines if line.get("method") == "execution_stopped"]
            assert answer == {"id": "2", "error": {"message": f"KeyFailedError: {words}", "code": "key_failed",
                                                   "data": data}}
            assert stopped["params"] == {
                "reason": "key_failed", "error_type": "KeyFailedError", "message": words, "data": data,
                "marking_stamp": stopped["params"]["marking_stamp"], "running": False, "running_stamp": 2,
            }
            assert lines.index(answer) < lines.index(stopped)
            assert not [line for line in lines if line.get("method") == "key_failed"]
            assert asked == ["Bays(1)", "Yards(1)"] * 2

        run(go())

    @pytest.mark.parametrize("failing", [("Bays",), ("Bays", "Yards")])
    def test_a_landing_no_request_waits_for_tells_its_key_by_a_notification(self, failing, caplog, monkeypatch):
        """The run's own firing, on a thread, is in flight as ``stop`` ends the run, and
        no request waits for it. Its landing at the wake fails a key: the change
        stands and is told, then a ``key_failed`` notification tells the key, its
        ``data`` as a ``key_failed`` answer's, the innermost key that failed, its
        ``error_type`` and ``message`` as a stop's, each other key named; the runner
        logs it too."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails, on_a_thread=True))

        async def go():
            await wire.send("load", {"net": "port"})
            del asked[:]
            starts = HeldStarts(monkeypatch)
            started = await wire.send("start")
            assert asked == ["Bays(1)", "Yards(1)"], "the run's turn launched the bay's Load"
            assert (await wire.answer("stop"))["result"]["status"] == "stopped"
            fails.update(failing)
            starts.open.set()
            with caplog.at_level("WARNING", logger="petritype.runner.owner"):
                lines = await wire.woken(started)
            yard = wire.owner._loaded.outer.net.place_named("Yards").tokens[0]
            words = "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
            if "Yards" in failing:
                words += (
                    "; the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
                    "key 'crates' of token 1 in 'Yards' cannot be read: its function raised RuntimeError: the "
                    "Yards key broke"
                )
            *changed, told = lines
            assert told == {"method": "key_failed", "params": {
                "data": {"key": "crates", "place": "Bays", "token": "1", **where(wire.owner, yard)},
                "error_type": "KeyFailedError", "message": words,
                "marking_stamp": wire.owner.marking_stamp, "running": False, "running_stamp": 2,
            }}
            assert list(told["params"]) == ["data", "error_type", "message", "marking_stamp", "running", "running_stamp"]
            assert [line["params"]["event"]["method"] for line in changed if line.get("method") == "nested"][0] == (
                "landed"
            ), "after the landing's lines"
            assert not [line for line in changed if "id" in line or line.get("method") == "execution_stopped"]
            assert asked == ["Bays(1)", "Yards(1)"] * 2
            [record] = [each for each in caplog.records if "could not be worked out" in each.getMessage()]
            assert "key 'crates' of token 1 in 'Bays' cannot be read" in record.getMessage()
            state = (await wire.answer("get_state", {"nested_id": str(yard.net_id)}))["result"]["marking"]
            assert state["places"]["Bays"]["tokens"][0]["keys"] == {}, "it rests without keys"

        run(go())

    @pytest.mark.parametrize("waited_for", [True, False], ids=["an answer waits", "none waits"])
    def test_a_request_answered_with_an_error_of_its_own_leaves_its_key_to_be_told(self, waited_for, caplog):
        """The bay's ``Load`` has returned, which the runner lands before it serves the
        ``fire``: that fails the bay's key, and the fire is then
        refused ``unknown_transition``. The earlier ``fire``, whose firing landed there,
        is answered ``key_failed``. Where the program launched it, no answer waits, and a
        ``key_failed`` notification tells the key, after the landing's lines. Either comes
        before the refusal, and the runner logs the key."""
        asked: list = []
        fails: set[str] = set()
        wire = Wire(recorded_port(asked, fails, on_a_thread=True))

        async def go():
            await wire.send("load", {"net": "port"})
            del asked[:]
            net = wire.owner._loaded.outer.net
            yard = net.place_named("Yards").tokens[0]
            if waited_for:
                [wake] = (await wire.send("fire", {"wait": True})).launches
                await wake.coroutine  # the bay's Load has returned, and nothing has landed it
            else:
                await wire.send("get_state")
                await NetOperations.fire(yard.place_named("Bays").tokens[0], "Load")
                await NetOperations.until_returned(net)
            fails.add("Bays")
            with caplog.at_level("WARNING", logger="petritype.runner.owner"):
                lines = list((await wire.send("fire", {"transition": "Nope"})).lines)
            words = "key 'crates' of token 1 in 'Bays' cannot be read: its function raised RuntimeError: the Bays key broke"
            data = {"key": "crates", "place": "Bays", "token": "1", **where(wire.owner, yard)}
            [refusal] = [line for line in lines if line.get("id") == "3"]
            assert refusal["error"]["code"] == "unknown_transition"
            landed = [index for index, line in enumerate(lines)
                      if line.get("method") == "nested" and line["params"]["event"]["method"] == "landed"]
            told = [line for line in lines if line.get("method") == "key_failed"]
            earlier = [line for line in lines if line.get("id") == "2"]
            if waited_for:
                assert not told, "one telling"
                assert landed[-1] < lines.index(earlier[0]) < lines.index(refusal)
                assert earlier == [{"id": "2", "error": {
                    "message": f"KeyFailedError: {words}", "code": "key_failed", "data": data,
                }}]
            else:
                assert not earlier
                assert landed[-1] < lines.index(told[0]) < lines.index(refusal)
                assert told == [{"method": "key_failed", "params": {
                    "data": data, "error_type": "KeyFailedError", "message": words,
                    "marking_stamp": wire.owner.marking_stamp, "running": False, "running_stamp": 0,
                }}]
            assert asked == ["Bays(1)", "Yards(1)"] * 2
            [record] = [each for each in caplog.records if "could not be worked out" in each.getMessage()]
            assert "key 'crates' of token 1 in 'Bays' cannot be read" in record.getMessage()

        run(go())

    @pytest.mark.parametrize("method, params, gives", [
        ("fire", {"transition": "Ring"}, "landed"), ("step", {}, "landed"), ("fire", {"wait": True}, "landed"),
        ("press", {"control": "ring"}, "landed"), ("launch", {"transition": "Wrap"}, "landed"),
        ("cancel", {"transition": "Wrap"}, "failed"), ("fire", {"transition": "Wrap", "wait": True}, None),
    ], ids=["a named fire", "a step", "a fire that waits", "a press", "a launch", "a cancel", "a reservation"])
    def test_a_key_of_a_firing_a_request_only_landed_is_told_by_the_answer_that_waits_for_it(self, method, params, gives):
        """The next try of the bay's ``Retry`` is due as the request comes, whose own call
        launches and lands it, which fails the bay's key. The answer that waits for ``Retry`` is
        ``key_failed``, as where a wake lands it, and the request, ``Ring`` or ``Wrap`` changing no
        net a token carries, has its own result. No notification doubles it."""
        async def go():
            bays = await Bays.waited_for()
            bays.fails.add(1)
            lines = await bays.send(method, params)
            told, [result, waited] = Bays.answers(lines)
            assert (waited, told) == (("2", Bays.key_failed(1)), [])
            assert result[0] == "3"
            [firing] = result[1]["firings"] or result[1]["reserved"]
            assert "nested landed" in [
                f"nested {line['params']['event']['method']}" for line in lines if line.get("method") == "nested"
            ]
            assert firing["transition"] in ("Ring", "Wrap")
            assert firing.get("status") == gives, firing

        run(go())

    def test_where_a_request_changed_the_net_too_both_answers_tell_the_key(self):
        """It lands ``Retry``, which answer 2 waits for, then launches ``Pack`` in the same
        bay: the key, asked once, failed after both changes, and each answer tells its own."""
        async def go():
            bays = await Bays.waited_for()
            bays.fails.add(1)
            told, answers = Bays.answers(await bays.send("launch", {"transition": "Pack", **bays.at(1)}))
            assert (told, answers) == ([], [("3", Bays.key_failed(1)), ("2", Bays.key_failed(1))])

        run(go())

    def test_each_answer_tells_the_key_its_own_change_failed(self):
        """The request lands ``Retry`` in the first bay and launches ``Pack`` in the second."""
        async def go():
            bays = await Bays.waited_for()
            bays.fails.update({1, 2})
            told, answers = Bays.answers(await bays.send("launch", {"transition": "Pack", **bays.at(2)}))
            assert (told, answers) == ([], [("3", Bays.key_failed(2)), ("2", Bays.key_failed(1))])

        run(go())

    def test_a_request_that_ends_itself_the_firing_an_answer_waits_for_tells_the_key_too(self):
        """A ``cancel`` of ``Retry`` between tries, which answer 3 waits for: the change is
        the request's, and the end is what that answer waits for."""
        async def go():
            bays = await Bays.loaded()
            assert Bays.answers(await bays.send("launch", {"transition": "Retry", "wait": True, **bays.at(1)})) == ([], [])
            bays.fails.add(1)
            [firing] = [each.handle.id for each in bays.nets[0]._live.values() if each.handle.between_tries]
            told, answers = Bays.answers(await bays.send("cancel", {"firing": firing, **bays.at(1)}))
            assert (told, answers) == ([], [("3", Bays.key_failed(1)), ("2", Bays.key_failed(1))])

        run(go())

    def test_a_key_of_a_token_that_carries_two_nets_is_the_landing_s_where_one_alone_changed(self):
        """The second bay's token carries a second net, which nothing changed: the request
        only landed what failed the key."""
        async def go():
            bays = await Bays.waited_for(bay=2)
            bays.fails.add(2)
            told, answers = Bays.answers(await bays.send("fire", {"transition": "Ring"}))
            assert told == [] and answers[1] == ("2", Bays.key_failed(2)) and "firings" in answers[0][1]

        run(go())

    def test_a_key_an_observer_read_as_the_firing_landed_is_told_by_the_answer_that_waits_for_it(self):
        """It is asked then, before the request changes anything itself, and not again."""
        async def go():
            bays = await Bays.waited_for()
            net = bays.wire.owner._loaded.outer.net
            place, read = net.place_named("Bays"), []

            def seen(event, _path, _net) -> None:
                if type(event).__name__ == "Landed" and event.transition == "Retry":
                    read.append(Keys.kept_at(place, 0, place.tokens[0]))

            NetOperations.observe(net, seen, inside=True)
            bays.fails.add(1)
            told, answers = Bays.answers(await bays.send("fire", {"transition": "Ring"}))
            assert read == [{}], "the key failed as it was read"
            assert told == [] and answers[1] == ("2", Bays.key_failed(1)) and "firings" in answers[0][1]

        run(go())

    @pytest.mark.parametrize("wakes_first", [False, True], ids=["the request lands it", "a wake does"])
    @pytest.mark.parametrize("method, params, gives", [
        ("launch", {"transition": "Wrap"}, "landed"), ("cancel", {"transition": "Wrap"}, "failed"),
        ("fire", {"transition": "Nope"}, None),
    ], ids=["a launch", "a cancel", "a refusal"])
    @pytest.mark.parametrize("waited_for", [True, False], ids=["an answer waits", "none waits"])
    def test_a_run_stops_on_the_key_of_a_firing_a_request_landed_as_where_a_wake_does(
        self, waited_for, method, params, gives, wakes_first,
    ):
        """``Retry``'s next try is due, which lands in the request's own call. The stop comes
        after the request's own result or refusal and the answer that waits
        for ``Retry``, and tells the key alone where none does: no notification. It is the same
        as where the runner's wake lands ``Retry`` before the request comes."""
        async def go():
            bays = await Bays.running(waited_for)
            bays.fails.add(1)
            woken = await bays.wakes() if wakes_first else []
            lines = await bays.send(method, params)
            told, answers = Bays.answers([*woken, *lines])
            assert told == []
            own, waited = dict(answers)["4"], [answer for answer in answers if answer[0] != "4"]
            assert waited == ([("2", Bays.key_failed(1))] if waited_for else [])
            if gives is None:
                assert own["code"] == "unknown_transition"
            else:
                assert [firing["status"] for firing in own["firings"]] == [gives]
                assert (own["running"], own["running_stamp"]) == ((False, 2) if wakes_first else (True, 1))
            [stopped] = [line["params"] for line in [*woken, *lines] if line.get("method") == "execution_stopped"]
            assert stopped == {
                "reason": "key_failed", "error_type": "KeyFailedError",
                "message": Bays.key_failed(1)["message"].removeprefix("KeyFailedError: "), "data": Bays.key_failed(1)["data"],
                "marking_stamp": stopped["marking_stamp"], "running": False, "running_stamp": 2,
            }
            told_so = [f"answer {id}" for id, _answer in waited] + ["execution_stopped"]
            order = TestAKeyThatFailsWhereAnotherFailureStopsTheRun.order
            if wakes_first:
                assert order(woken)[:2] == ["nested try_launched", "nested landed"] and order(woken)[-len(told_so):] == told_so
                assert order(lines)[-1] == "answer 4"
            else:
                assert order(lines)[:2] == ["nested try_launched", "nested landed"]
                assert order(lines)[-len(told_so) - 1:] == ["answer 4", *told_so]
            assert (bays.wire.owner.running, bays.wire.owner.running_stamp) == (False, 2)

        run(go())

    @pytest.mark.parametrize("method, params", [
        ("launch", {"transition": "Pack"}), ("cancel", {"transition": "Pack"}), ("inject", {"place": "Crates", "token": 9}),
    ], ids=["a launch", "a cancel", "an inject"])
    def test_a_run_goes_on_where_a_request_s_own_change_failed_a_key(self, method, params):
        """It landed nothing: only what the run or a landing does stops a run."""
        async def go():
            bays = await Bays.running(due=False)
            bays.fails.add(2)
            lines = await bays.send(method, {**params, **bays.at(2)})
            assert Bays.answers(lines) == ([], [("4", Bays.key_failed(2))])
            assert bays.wire.owner.running and bays.wire.owner.running_stamp == 1

        run(go())

    @pytest.mark.parametrize("bay, answered", [(1, 1), (2, 2)], ids=["in the same bay", "in another"])
    def test_a_run_stops_on_the_landed_key_though_the_request_failed_one_too(self, bay, answered):
        """The request launches ``Pack`` after it landed the first bay's ``Retry``: it answers
        its own change's key, and the stop names the landing's."""
        async def go():
            bays = await Bays.running(waited_for=False)
            bays.fails.update({1, 2})
            lines = await bays.send("launch", {"transition": "Pack", **bays.at(bay)})
            assert Bays.answers(lines) == ([], [("4", Bays.key_failed(answered))])
            assert TestAKeyThatFailsWhereAnotherFailureStopsTheRun.order(lines)[-2:] == ["answer 4", "execution_stopped"]
            assert lines[-1]["params"]["data"] == Bays.key_failed(1)["data"]
            assert "token 2" not in lines[-1]["params"]["message"]

        run(go())

    def test_a_run_stops_on_a_landed_key_though_an_observer_ended_the_request_there(self):
        """An observer raises as the request lands ``Retry``, before it launches anything itself."""
        async def go():
            bays = await Bays.running(waited_for=False)

            def seen(event, _path, _net) -> None:
                if type(event).__name__ == "Landed":
                    raise LookupError("the observer broke")

            NetOperations.observe(bays.wire.owner._loaded.outer.net, seen, inside=True, stop_on_failure=True)
            bays.fails.add(1)
            lines = await bays.send("launch", {"transition": "Wrap"})
            assert Bays.answers(lines) == ([], [("4", {
                "message": "launching 'Wrap' met an error after 1 launch: LookupError: the observer broke",
                "code": "net_function_failed",
            })])
            assert lines[-1]["method"] == "execution_stopped" and lines[-1]["params"]["reason"] == "key_failed"

        run(go())

    @pytest.mark.parametrize("waited_for", [True, False], ids=["an answer waits", "none waits"])
    def test_a_firing_a_request_landed_that_failed_stops_the_run_and_its_key_is_told_before(self, waited_for):
        """``Retry`` fails, its crate back in the bay, whose key fails: one stop, the failed
        firing's; the waiting answer tells the key, else a notification before the
        request's answer."""
        async def go():
            bays = await Bays.running(waited_for, breaks=True)
            bays.fails.add(1)
            lines = await bays.send("launch", {"transition": "Wrap"})
            order = TestAKeyThatFailsWhereAnotherFailureStopsTheRun.order(lines)
            assert order[:2] == ["nested try_launched", "nested failed"]
            if waited_for:
                assert order[-3:] == ["answer 4", "answer 2", "execution_stopped"] and "key_failed" not in order
                assert dict(Bays.answers(lines)[1])["2"] == Bays.key_failed(1)
            else:
                assert order[-3:] == ["key_failed", "answer 4", "execution_stopped"] and order.count("key_failed") == 1
            assert "firings" in dict(Bays.answers(lines)[1])["4"]
            assert (lines[-1]["params"]["reason"], lines[-1]["params"]["message"]) == ("transition_failed", "the crane broke")

        run(go())

    @pytest.mark.parametrize("method, params, gives", [
        ("fire", {"transition": "Ring"}, "landed"), ("step", {}, "landed"), ("press", {"control": "ring"}, "landed"),
        ("launch", {"transition": "Wrap"}, "landed"), ("cancel", {"transition": "Wrap"}, "failed"),
        ("fire", {"transition": "Wrap"}, None), ("fire", {"transition": "Nope"}, None),
    ], ids=["a named fire", "a step", "a press", "a launch", "a cancel", "a reservation", "a refusal"])
    def test_a_key_of_a_landed_firing_no_answer_waits_for_is_told_by_a_notification(self, method, params, gives, caplog):
        """The program launched ``Retry``, whose next try is due. The request has its own result
        or refusal, right after the notification, and the runner logs the key as where a wake lands the firing."""
        async def go():
            bays = await Bays.loaded()
            await NetOperations.launch(bays.nets[0], "Retry")
            bays.comes_due()
            bays.fails.add(1)
            with caplog.at_level("WARNING", logger="petritype.runner.owner"):
                lines = await bays.send(method, params)
            [told], [(asked, own)] = Bays.answers(lines)
            assert told["params"] == {
                "data": Bays.key_failed(1)["data"], "error_type": "KeyFailedError",
                "message": Bays.key_failed(1)["message"].removeprefix("KeyFailedError: "),
                "marking_stamp": bays.wire.owner.marking_stamp, "running": False, "running_stamp": 0,
            }
            assert lines[-2] is told and asked == "2"
            if params.get("transition") == "Nope":
                assert own["code"] == "unknown_transition"
            else:
                [firing] = own["firings"] or own["reserved"]
                assert firing["transition"] in ("Ring", "Wrap") and firing.get("status") == gives
            assert ["could not be worked out" in each.getMessage() for each in caplog.records] == [True]

        run(go())

    def test_a_request_that_waits_has_its_own_result_after_the_notification_of_a_landed_key(self):
        """It lands the first bay's ``Retry``, which the program launched, and its own answer
        waits for the second's ``Load``."""
        async def go():
            bays = await Bays.loaded()
            await NetOperations.launch(bays.nets[0], "Retry")
            bays.comes_due()
            bays.fails.add(1)
            out = await bays.wire.send("launch", {"transition": "Load", "wait": True, **bays.at(2)})
            [told], answers = Bays.answers(list(out.lines))
            assert told["params"]["data"] == Bays.key_failed(1)["data"] and answers == []
            told, [(asked, own)] = Bays.answers(await bays.wire.woken(out))
            assert told == [] and asked == "2" and own["firings"][0]["status"] == "landed"

        run(go())

    def test_a_key_the_request_s_own_change_fails_too_is_the_request_s(self):
        """No answer waits for the ``Retry`` it landed, and it launches ``Pack`` in the same
        bay: its answer tells the key, and no notification doubles it."""
        async def go():
            bays = await Bays.loaded()
            await NetOperations.launch(bays.nets[0], "Retry")
            bays.comes_due()
            bays.fails.add(1)
            told, answers = Bays.answers(await bays.send("launch", {"transition": "Pack", **bays.at(1)}))
            assert (told, answers) == ([], [("2", Bays.key_failed(1))])

        run(go())

    def test_an_answer_and_a_notification_each_name_the_innermost_of_the_keys_they_tell(self):
        """A wake lands ``Load`` of a dock, which answer 2 waits for, and ``Load`` of the bay
        inside it, which none does, and the keys of both fail. The notification tells the
        bay's key, and the answer the dock's, an outer one, since the bay's end is not what
        it waits for."""
        fails: set[str] = set()

        async def load(crate: int) -> int:
            return crate

        def holds(*inside) -> Net:
            return NetOperations.build([
                Place("Crates", int, [1]), Place("Loaded", int), *inside,
                Transition("Load", load, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")],
                           waits_for_launch=True),
            ])

        def keyed(name: str, net: Net) -> Place:
            def crates(inner: Net) -> int:
                if name in fails:
                    raise RuntimeError(f"the {name} key broke")
                return len(inner.place_named("Crates").tokens)

            return Place(name, Net, [net], nested=True, stepping="passive", keys={"crates": Key(crates, kind=int)})

        @petri_net(name="docks")
        def docks() -> Net:
            return NetOperations.build([keyed("Docks", holds(keyed("Bays", holds())))])

        def words(place: str, token: int) -> str:
            return f"key 'crates' of token {token} in '{place}' cannot be read: its function raised RuntimeError: " \
                   f"the {place} key broke"

        async def go():
            wire = Wire(docks)
            await wire.send("load", {"net": "docks"})
            [dock] = wire.owner._loaded.outer.net.place_named("Docks").tokens
            [bay] = dock.place_named("Bays").tokens
            for net in (dock, bay):
                await NetOperations.fire(net, "Load")
            waiting = await wire.send("launch", {"transition": "Load", "nested_id": str(dock.net_id), "wait": True})
            await NetOperations.launch(bay, "Load")
            await Bays.returned()
            fails.update({"Docks", "Bays"})
            told, answers = Bays.answers(await wire.woken(waiting))
            [notification] = told
            assert notification["params"]["data"] == {
                "key": "crates", "place": "Bays", "token": "2", **where(wire.owner, dock),
            }
            assert notification["params"]["message"] == words("Bays", 2)
            assert answers == [("2", {
                "message": f"KeyFailedError: {words('Docks', 1)}", "code": "key_failed",
                "data": {"key": "crates", "place": "Docks", "token": "1"},
            })]

        run(go())


@dataclasses.dataclass
class Two:
    """A bay and a net beside it, in one token."""

    bay: Net
    beside: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"bay": self.bay, "beside": self.beside}


MINUTE = datetime.timedelta(seconds=60)


class Bays:
    """The runner on a net of two bays, each keyed by its crates, the key of a bay whose
    number, from 1, is in ``fails`` raising; the second's token carries a net beside it. In a
    bay ``Load``, async, ``Pack``, inline, and ``Retry``, inline, whose first try fails and whose
    next, a minute on, does not unless it ``breaks``, are reserved each: one that comes due is
    what a request's own call finds to land, since the runner lands what has returned before it
    serves a request. ``Ring`` and ``Wrap`` of the net around, ``Wrap`` reserved, change no bay."""

    def __init__(self) -> None:
        self.fails: set[int] = set()
        self.nets: list[Net] = []
        self.gate = asyncio.Event()  # what Load waits for, open unless a test shuts it
        self.gate.set()
        self.breaks = False
        self.wake: Any = None
        self.time = ManualTime(datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc))

        def crates(token) -> int:
            bay = token.bay if isinstance(token, Two) else token
            if self.nets and self.nets.index(bay) + 1 in self.fails:
                raise RuntimeError("the Bays key broke")
            return len(bay.place_named("Crates").tokens)

        async def load(crate: int) -> int:
            await self.gate.wait()
            return crate

        def retrying():
            tries: list[int] = []

            def retry(crate: int) -> int:
                tries.append(crate)
                if len(tries) == 1 or self.breaks:
                    raise ValueError("dropped" if len(tries) == 1 else "the crane broke")
                return crate

            return retry

        def moves(name: str, function, **more) -> Transition:
            return Transition(name, function, inputs=[Arcs.take("crate", "Crates")],
                              outputs=[Arcs.output("out", "Loaded")], waits_for_launch=True, **more)

        def bay() -> Net:
            return NetOperations.build([
                Place("Crates", int, [1, 2, 3]), Place("Loaded", int), moves("Load", load),
                moves("Pack", lambda crate: crate, inline=True),
                moves("Retry", retrying(), inline=True, tries=2, wait_between_tries=Timings.after(MINUTE)),
            ], exposed=True)

        def bell(name: str, **more) -> Transition:
            return Transition(name, lambda bell: None, inputs=[Arcs.take("bell", "Bells")], inline=True, **more)

        @petri_net(name="bays", controls={"ring": ControlSpec.fire("Ring", "Ring")})
        def bays() -> Net:
            return NetOperations.build([
                Place("Bays", Union[Net, Two], [bay(), Two(bay(), NetOperations.build([Place("Shelf", int)]))],
                      nested=True, stepping="passive", keys={"crates": Key(crates, kind=int)}),
                Place("Bells", int, [1, 2, 3]), bell("Ring"), bell("Wrap", waits_for_launch=True, auto_concurrency=2),
            ], exposed=True)

        self.wire = Wire(bays, real_time=self.time)

    @staticmethod
    async def loaded() -> "Bays":
        """The runner with the net loaded, request 1, ``Wrap`` and each bay's transitions reserved."""
        bays = Bays()
        await bays.wire.send("load", {"net": "bays"})
        net = bays.wire.owner._loaded.outer.net
        first, second = net.place_named("Bays").tokens
        bays.nets = [first, second.bay]
        await NetOperations.fire(net, "Wrap")
        for bay in bays.nets:
            for name in ("Load", "Pack", "Retry"):
                await NetOperations.fire(bay, name)
        return bays

    @staticmethod
    async def returned() -> None:
        for _ in range(3):
            await asyncio.sleep(0)  # Load, a task, begins and returns

    @staticmethod
    async def waited_for(bay: int = 1) -> "Bays":
        """``loaded``, then request 2, a ``launch`` of the ``Retry`` of a bay, whose next try is
        due, no call having looked, its answer waiting."""
        bays = await Bays.loaded()
        assert Bays.answers(await bays.send("launch", {"transition": "Retry", "wait": True, **bays.at(bay)})) == ([], [])
        bays.comes_due()
        return bays

    def comes_due(self) -> None:
        """The next try of each ``Retry`` launched comes due."""
        self.time.move_on(MINUTE)

    @staticmethod
    async def running(waited_for: bool = True, *, breaks: bool = False, due: bool = True) -> "Bays":
        """``loaded`` and started, the run waiting for the second bay's ``Load``, which stays in
        flight. The next try of the first bay's ``Retry`` is ``due``, which fails where it
        ``breaks``, no call having looked: launched by request 2, whose answer waits, or by the
        program. Every ``Wrap`` it may reserve is, and ``Ring`` is
        off, so that nothing else happens."""
        bays = await Bays.loaded()
        net = bays.wire.owner._loaded.outer.net
        bays.gate.clear()
        bays.breaks = breaks
        await NetOperations.fire(net, "Wrap")
        NetOperations.switch_off(net, "Ring")
        await NetOperations.launch(bays.nets[1], "Load")
        if waited_for:
            launched = await bays.wire.send("launch", {"transition": "Retry", "wait": True, **bays.at(1)})
        else:
            await NetOperations.launch(bays.nets[0], "Retry")
            launched = await bays.wire.send("get_state")
        started = await bays.wire.send("start")
        assert bays.wire.owner.running
        [bays.wake] = [*launched.launches, *started.launches]
        if due:
            bays.comes_due()
        return bays

    async def wakes(self) -> list:
        """The lines of the wake handed out."""
        out = await self.wire.owner.completed(await self.wake.coroutine)
        for launch in out.launches:
            launch.coroutine.close()
        return list(out.lines)

    def at(self, bay: int) -> dict:
        return {"nested_id": str(self.nets[bay - 1].net_id)}

    async def send(self, method: str, params: dict) -> list:
        if self.wake is not None:
            self.wake.coroutine.close()
        out = await self.wire.send(method, params)
        for launch in out.launches:
            launch.coroutine.close()  # no wake lands anything here
        return list(out.lines)

    @staticmethod
    def answers(lines: list) -> tuple[list, list]:
        """The ``key_failed`` notifications of ``lines``, and each answer's id with its
        result or its error."""
        return (
            [line for line in lines if line.get("method") == "key_failed"],
            [(line["id"], line.get("result", line.get("error"))) for line in lines if "id" in line],
        )

    @staticmethod
    def key_failed(bay: int) -> dict:
        return {
            "message": f"KeyFailedError: key 'crates' of token {bay} in 'Bays' cannot be read: its function raised "
                       f"RuntimeError: the Bays key broke",
            "code": "key_failed", "data": {"key": "crates", "place": "Bays", "token": str(bay)},
        }


def yard_of_bays(
    fails: AbstractSet[str], *, breaks: bool = False, on_a_thread: bool = True, observed: bool = False,
    retried: bool = False,
):
    """The factory of a net whose ``Yards``, stepped inner first, holds a bay keyed by
    its crates, a key in ``fails`` raising. The bay's ``Load`` moves its one crate
    out, on a thread or inline; with ``breaks`` its function raises, so the crate is
    put back. ``observed``: an observer that stops on failure raises as a landing is
    told. ``retried``: its first try fails, and its next is due a minute on."""
    tries: list[int] = []

    def crates(bay: Net) -> int:
        if "Yards" in fails:
            raise RuntimeError("the Yards key broke")
        return len(bay.place_named("Crates").tokens)

    def load(crate: int) -> int:
        tries.append(crate)
        if breaks or retried and len(tries) == 1:
            raise ValueError("the crane broke")
        return crate

    def at_a_landing(event, _path, _net) -> None:
        if type(event).__name__ == "Landed":
            raise LookupError("the observer broke")

    @petri_net(name="yard-of-bays")
    def factory() -> Net:
        bay = NetOperations.build([
            Place("Crates", int, [1]), Place("Loaded", int),
            Transition("Load", load, inline=not on_a_thread, inputs=[Arcs.take("crate", "Crates")],
                       outputs=[Arcs.output("out", "Loaded")],
                       **({"tries": 2, "wait_between_tries": Timings.after(MINUTE)} if retried else {})),
        ], exposed=True)
        net = NetOperations.build([
            Place("Yards", Net, [bay], nested=True, stepping="inner_first", keys={"crates": Key(crates, kind=int)}),
        ], exposed=True)
        if observed:
            NetOperations.observe(net, at_a_landing, inside=True, stop_on_failure=True)
        return net

    return factory


@pytest.mark.counts_calls
class TestAKeyThatFailsWhereAnotherFailureStopsTheRun:
    """A run stops once, for one reason, and a key that failed beside it, in the same
    call, is told all the same: by the answer that waits for the firing whose end it
    was, or else by a ``key_failed`` notification after the change's own lines and
    before the ``execution_stopped`` (PROTOCOL.md §13.1)."""

    WORDS = "key 'crates' of token 1 in 'Yards' cannot be read: its function raised RuntimeError: the Yards key broke"
    DATA = {"key": "crates", "place": "Yards", "token": "1"}

    @classmethod
    def told(cls, stamp: int) -> dict:
        return {"method": "key_failed", "params": {
            "data": cls.DATA, "error_type": "KeyFailedError", "message": cls.WORDS, "marking_stamp": stamp,
            "running": True, "running_stamp": 1,
        }}

    @staticmethod
    def stopped(stamp: int, error_type: str, message: str) -> dict:
        return {"method": "execution_stopped", "params": {
            "reason": "transition_failed", "error_type": error_type, "message": message, "marking_stamp": stamp,
            "running": False, "running_stamp": 2,
        }}

    @staticmethod
    def order(lines: list) -> list[str]:
        """Each line in a word: a notification's method, a nested one's own after
        ``nested``, an answer's id."""
        return [
            f"nested {line['params']['event']['method']}" if line.get("method") == "nested"
            else line.get("method") or f"answer {line['id']}" for line in lines
        ]

    @pytest.mark.parametrize("on_a_thread", [False, True], ids=["in its turn", "at a wake"])
    def test_with_a_failed_firing_that_stops_it(self, on_a_thread, caplog):
        """``Load`` fails, which puts the crate back in the bay, whose key fails: the
        failed firing stops the run, and the key is told first."""
        fails: set[str] = set()
        wire = Wire(yard_of_bays(fails, breaks=True, on_a_thread=on_a_thread))

        async def go():
            await wire.send("load", {"net": "yard-of-bays"})
            if not on_a_thread:
                fails.add("Yards")
            started = await wire.send("start")
            fails.add("Yards")
            with caplog.at_level("WARNING", logger="petritype.runner.owner"):
                lines = await wire.woken(started) if on_a_thread else list(started.lines)
            stamp = wire.owner.marking_stamp
            assert lines[-2:] == [self.told(stamp), self.stopped(stamp, "ValueError", "the crane broke")]
            assert "nested failed" in self.order(lines[:-2]), "after the change's own lines"
            assert self.order(lines).count("key_failed") == 1, "one telling"
            return caplog.records

        records = run(go())
        if on_a_thread:
            assert ["could not be worked out" in each.getMessage() for each in records] == [True], "logged as well"

    def test_with_a_failed_firing_an_answer_waits_for_the_answer_tells_it(self, monkeypatch):
        """The host's ``fire`` waits for the firing: its answer is ``key_failed``, the one
        telling of the key, and then the failed firing stops the run."""
        fails: set[str] = set()
        wire = Wire(yard_of_bays(fails, breaks=True))

        async def go():
            await wire.send("load", {"net": "yard-of-bays"})
            starts = HeldStarts(monkeypatch)
            fired = await wire.send("fire", {"wait": True})
            await wire.send("start")
            fails.add("Yards")
            starts.open.set()
            lines = await wire.woken(fired)
            assert lines[-2:] == [
                {"id": "2", "error": {"message": f"KeyFailedError: {self.WORDS}", "code": "key_failed", "data": self.DATA}},
                self.stopped(wire.owner.marking_stamp, "ValueError", "the crane broke"),
            ]
            assert "key_failed" not in self.order(lines)

        run(go())

    def test_with_a_choice_that_fails(self):
        """The turn's choice fires the bay's inline ``Load``, whose landing an observer
        meets with an error: the choice fails, and the key the landing failed is told
        before the stop."""
        fails: set[str] = set()
        wire = Wire(yard_of_bays(fails, on_a_thread=False, observed=True))

        async def go():
            await wire.send("load", {"net": "yard-of-bays"})
            fails.add("Yards")
            lines = list((await wire.send("start")).lines)
            stamp = wire.owner.marking_stamp
            assert lines[-2:] == [self.told(stamp), self.stopped(stamp, "LookupError", "the observer broke")]
            assert "nested landed" in self.order(lines[:-2])
            assert self.order(lines).count("key_failed") == 1, "one telling"

        run(go())

    def test_with_a_turn_that_fails_as_it_lands_a_try_that_was_due(self):
        """The next try of the host's firing is due as the run's first turn begins: the turn
        launches and lands
        it, which fails the key, and an observer raises at the landing, so the run stops
        before it chooses. The answer that waits for the firing tells the key."""
        fails: set[str] = set()
        time = ManualTime(datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc))
        wire = Wire(yard_of_bays(fails, on_a_thread=False, observed=True, retried=True), time)

        async def go():
            await wire.send("load", {"net": "yard-of-bays"})
            [wake] = (await wire.send("fire", {"wait": True})).launches
            wake.coroutine.close()
            time.move_on(MINUTE)
            fails.add("Yards")
            lines = list((await wire.send("start")).lines)
            assert self.stopped(wire.owner.marking_stamp, "LookupError", "the observer broke") in lines
            [answer] = [line for line in lines if line.get("id") == "2"]
            assert answer["error"] == {
                "message": f"KeyFailedError: {self.WORDS}", "code": "key_failed", "data": self.DATA,
            }
            assert "nested landed" in self.order(lines) and "key_failed" not in self.order(lines), "one telling"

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
    """Each key function records its call as its place and the crates it counted,
    ``Bays(2)``, in order: the moment and the argument of each ask."""

    @staticmethod
    def port(
        asked: list, loads: bool = False, fails: AbstractSet[str] = frozenset(), on_a_thread: bool = False,
        stepping: str = "passive",
    ) -> tuple[Net, Net, Net]:
        """A port whose ``Yards`` holds a yard whose ``Bays`` holds a bay, each place
        that holds nets keyed by the crates inside, at any depth, a place in ``fails``
        raising; with ``loads``, the bay's ``Load`` moves a crate out of its
        ``Crates``, inline unless ``on_a_thread``. The bay has a parameter ``p`` and
        is built from the template ``keys-port-bay``."""
        def counted(where: str):
            def crates(net: Net) -> int:
                found = crates_in(net)
                asked.append(f"{where}({found})")
                if where in fails:
                    raise RuntimeError(f"the {where} key broke")
                return found
            return crates

        bay = Templates.build("keys-port-bay-thread" if on_a_thread else "keys-port-bay-loads" if loads else "keys-port-bay")
        inner = NetOperations.build([
            Place("Bays", Net, [bay], nested=True, stepping=stepping, keys={"crates": counted("Bays")}),
            Place("Crates", int),
        ], exposed=True)
        outer = NetOperations.build([
            Place("Yards", Net, [inner], nested=True, stepping=stepping, keys={"crates": counted("Yards")}),
        ], exposed=True)
        return outer, inner, bay

    @staticmethod
    def read(outer: Net, inner: Net) -> list:
        return [Query.matches(outer)[0].keys, Query.matches(inner, places=["Bays"])[0].keys]

    def test_each_write_asks_each_carrier_once_as_it_is_made_the_innermost_first_and_no_read_asks(self):
        asked: list = []
        outer, inner, bay = self.port(asked)
        assert asked == ["Bays(1)", "Yards(1)"], "each seed, once"
        del asked[:]
        NestedNets.put(bay, "Crates", [2, 3])
        assert asked == ["Bays(3)", "Yards(3)"], "one put of two tokens is one change"
        NestedNets.take(bay, "Crates")
        NestedNets.remove(bay, "Crates", bay.place_named("Crates").token_ids[0])
        NestedNets.replace(bay, "Crates", bay.place_named("Crates").token_ids[0], 9)
        assert asked[2:] == ["Bays(2)", "Yards(2)", "Bays(1)", "Yards(1)", "Bays(1)", "Yards(1)"]
        del asked[:]
        assert self.read(outer, inner) == [{"crates": 1}, {"crates": 1}]
        assert Query.distinct(outer, "crates") == [1]
        assert asked == [], "a read asks nothing"
        NestedNets.put(inner, "Crates", [4])
        assert asked == ["Yards(2)"], "a change in the yard leaves the bay's carrier current"

    def test_a_parameter_a_switch_and_a_load_into_the_carried_net_each_ask_once(self):
        from petritype import NetJson
        from petritype.core.net_components import NetParams

        asked: list = []
        outer, inner, bay = self.port(asked, loads=True)
        saved = NetJson.save(bay)
        del asked[:]
        NetParams.set(bay, "p", 2)
        NetOperations.switch_off(bay, "Load")
        NestedNets.put(bay, "Crates", [5])
        NetJson.load_into(bay, saved)
        assert asked == ["Bays(1)", "Yards(1)"] * 2 + ["Bays(2)", "Yards(2)", "Bays(1)", "Yards(1)"]
        del asked[:]
        assert self.read(outer, inner) == [{"crates": 1}, {"crates": 1}] and asked == []

    @pytest.mark.parametrize("depth", [1, 2])
    def test_a_firing_landing_in_a_carried_net_asks_each_carrier_once_as_its_call_ends(self, depth):
        asked: list = []
        outer, inner, bay = self.port(asked, loads=True)
        NestedNets.put(bay, "Crates", [2])
        del asked[:]
        if depth == 2:
            run(NetOperations.step(bay, wait=True))
            assert asked == ["Bays(1)", "Yards(1)"], "a launch and a landing in one call, one change"
        else:
            yard = NetOperations.build([
                Place("Bays", Net, [Templates.build("keys-port-bay-loads")], nested=True, stepping="passive",
                      keys={"crates": Key(lambda net: asked.append(f"Bays({crates_in(net)})") or crates_in(net),
                                          kind=int)}),
            ], exposed=True)
            [lone] = yard.place_named("Bays").tokens
            del asked[:]
            run(NetOperations.fire(lone, "Load", wait=True))
            assert asked == ["Bays(0)"]
        del asked[:]
        Query.matches(outer)
        Query.matches(inner)
        assert asked == []

    def test_a_deep_step_of_the_net_around_asks_once_as_it_ends(self):
        asked: list = []
        outer, inner, bay = self.port(asked, loads=True, stepping="inner_first")
        NestedNets.put(bay, "Crates", [2])
        del asked[:]
        run(NetOperations.fire(outer))
        assert asked == ["Bays(1)", "Yards(1)"]

    def test_a_firing_on_a_thread_asks_at_its_launch_and_again_at_its_landing(self):
        asked: list = []
        outer, inner, bay = self.port(asked, loads=True, on_a_thread=True)
        del asked[:]

        async def go():
            firing = await NetOperations.fire(bay, "Load")
            assert asked == ["Bays(0)", "Yards(0)"], "the launch took the crate"
            del asked[:]
            await NetOperations.wait(bay, [firing])
            assert asked == ["Bays(0)", "Yards(0)"], "the landing put it in Loaded"

        run(go())

    @pytest.mark.parametrize("fails", [False, True])
    def test_a_read_in_the_middle_of_the_call_works_the_keys_out_for_it_once(self, fails):
        """A fire lands what has returned before it chooses: the landing fills the
        bay, and the choice reads the bay's keys, worked out for the fire there, once,
        so ``Ship`` takes it; the fire asks nothing more as it ends. Where the key
        fails there, the bay rests without keys, ``Ship`` is refused, and the refusal
        notes the key's error."""
        from petritype import NotEnabledError

        asked: list = []

        def crates(bay: Net) -> int:
            found = len(bay.place_named("Crates").tokens)
            asked.append(f"Bays({found})")
            if fails and found:
                raise RuntimeError("the Bays key broke")
            return found

        bay = NetOperations.build([
            Place("Pallets", int, [1]), Place("Crates", int),
            Transition("Fill", ship, inputs=[Arcs.take("crate", "Pallets")], outputs=[Arcs.output("out", "Crates")]),
        ], exposed=True)
        yard = NetOperations.build([
            Place("Bays", Net, [bay], nested=True, stepping="passive", keys={"crates": crates}),
            Place("Shipped", Net, nested=True, stepping="passive"),
            Transition("Ship", ship_bay, inputs=[Arcs.take("bay", "Bays", filter=Filters.at_least("crates", 1))],
                       outputs=[Arcs.output("out", "Shipped", passes_on="bay")]),
        ], exposed=True)
        del asked[:]

        async def go():
            await NetOperations.fire(bay, "Fill")
            assert asked == ["Bays(0)"], "the launch took the pallet"
            await NetOperations.until_returned(bay)
            if not fails:
                shipped = await NetOperations.fire(yard, "Ship", wait=True)
                assert shipped is not None and shipped.outcome is not None and shipped.outcome.landed
                return
            with pytest.raises(NotEnabledError) as refused:
                await NetOperations.fire(yard, "Ship", wait=True)
            assert refused.value.__notes__[-1].endswith("RuntimeError: the Bays key broke")

        run(go())
        assert asked == ["Bays(0)", "Bays(1)"]
        assert bay.place_named("Crates").tokens == [1]
        assert yard.place_named("Shipped").tokens == ([] if fails else [bay])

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
        assert asked == [], "a place that belongs to no net is not worked out as it changes"
        net = NetOperations.build([place], exposed=True)
        assert asked == [changed.net_id], "the build reads the kept keys, asking only the seed whose net changed"
        assert [match.keys for match in Query.matches(net)] == [{"level": 1}, {"level": 3}]
        assert asked == [changed.net_id]


# --- a run works keys out as each change is whole --------------------------------------------------


NINE = datetime.datetime(2026, 12, 22, 9, 0, tzinfo=datetime.timezone.utc)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


def on_a_clock(net: Net, clock: str) -> Net:
    """``net`` on a simulated clock that stands still, or on one that moves, whose
    source only the test would move."""
    rate = 0 if clock == "still" else 1
    NetOperations.set_clock(net, Clock.simulated(NINE, rate=rate, source=ManualTime(NINE)))
    return net


async def run_it(context: RunContext, how: str, bay: Net) -> None:
    """``Runner.run``, or ``run_indefinitely``, stopped should the bay's second firing
    land, so that a run that went on past what should have ended it ends."""
    from petritype import Landed

    if how == "run":
        await Runner.run(context)
        return
    landed: list = []
    stop = asyncio.Event()

    def count(event, path, net) -> None:
        if isinstance(event, Landed):
            landed.append(event)
            if len(landed) == 2:
                stop.set()

    NetOperations.observe(bay, count)
    context.stop = stop
    await Runner.run_indefinitely(context)


@pytest.mark.counts_calls
class TestARun:
    """A run works the keys out as each change it makes is whole, a landing, a
    launch, its input, as a program's call does, and a key that fails there ends it
    as a failed firing ends it: it launches nothing more, lands what is in flight and
    raises the key's error, the change standing and the token resting without keys.
    The port of ``TestAChangeInACarriedNet``, its places stepped inner first."""

    @pytest.mark.parametrize("mode", MODES)
    def test_each_change_asks_each_carrier_once_and_no_read_asks(self, mode):
        """A sequential run's deep step launches and lands an inline firing in one
        change; a concurrent run launches it in its launch phase and lands it in its
        land phase, two changes."""
        asked: list = []
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, stepping="inner_first")
        NestedNets.put(bay, "Crates", [2])
        del asked[:]
        run(Runner.run(RunContext(net=outer, mode=mode)))
        assert bay.place_named("Loaded").tokens == [1, 2]
        if mode is ExecutionMode.SEQUENTIAL:
            assert asked == ["Bays(1)", "Yards(1)", "Bays(0)", "Yards(0)"]
        else:
            assert asked == ["Bays(1)", "Yards(1)"] * 2 + ["Bays(0)", "Yards(0)"] * 2
        del asked[:]
        assert TestAChangeInACarriedNet.read(outer, inner) == [{"crates": 0}, {"crates": 0}]
        assert asked == [], "a read asks nothing"

    @pytest.mark.parametrize("how", ["run", "run_indefinitely"])
    @pytest.mark.parametrize("depth", [1, 2])
    @pytest.mark.parametrize("clock", ["still", "moving"])
    @pytest.mark.parametrize("mode", MODES)
    def test_a_key_that_fails_ends_the_run_as_a_failed_firing_ends_it(self, mode, clock, depth, how):
        """The first ``Load`` takes a crate, and the key of the bay's carrier, one
        net out, or of the yard's, two out, fails: the second ``Load`` never
        launches. A sequential run lands the first within its deep step; a concurrent
        run's key fails at the launch, and the run lands the firing as it ends, which
        asks the keys again, noted on the error."""
        asked: list = []
        fails: set[str] = set()
        failing = "Bays" if depth == 1 else "Yards"
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, stepping="inner_first", fails=fails)
        on_a_clock(outer, clock)
        NestedNets.put(bay, "Crates", [2])
        fails.add(failing)
        del asked[:]
        with pytest.raises(KeyFailedError) as raised:
            run(run_it(RunContext(net=outer, mode=mode), how, bay))
        error = raised.value
        assert (error.key, error.place, error.token_id) == ("crates", failing, 1)
        assert str(error.__cause__) == f"the {failing} key broke"
        assert bay.place_named("Crates").tokens == [2] and bay.place_named("Loaded").tokens == [1], (
            "the change stands, what was in flight landed, and nothing more launched"
        )
        once = ["Bays(1)", "Yards(1)"]
        if mode is ExecutionMode.SEQUENTIAL:
            assert asked == once and not getattr(error, "__notes__", [])
        else:
            assert asked == once * 2
            assert error.__notes__ == [
                "petritype: the keys of a token whose net changed could not be worked out again either: "
                f"KeyFailedError: key 'crates' of token 1 in '{failing}' cannot be read: its function raised "
                f"RuntimeError: the {failing} key broke",
            ]
        del asked[:]
        keys = TestAChangeInACarriedNet.read(outer, inner)
        assert keys == ([{"crates": 1}, {}] if depth == 1 else [{}, {"crates": 1}]), "it rests without keys"
        assert asked == [], "a read asks nothing"

    def test_where_two_carriers_fail_the_inner_s_error_ends_the_run_and_the_outer_s_is_noted(self):
        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, stepping="inner_first", fails=fails)
        fails.update({"Bays", "Yards"})
        del asked[:]
        with pytest.raises(KeyFailedError) as raised:
            run(Runner.run(RunContext(net=outer)))
        assert raised.value.place == "Bays" and asked == ["Bays(0)", "Yards(0)"]
        assert raised.value.__notes__ == [
            "petritype: the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
            "key 'crates' of token 1 in 'Yards' cannot be read: its function raised RuntimeError: the Yards key broke",
        ]

    @pytest.mark.parametrize(("poured", "cause", "said"), [
        (199, TypeError, "key 'level' of a token in 'Tanks' is str; the key is declared a number with a fraction "
                         "(float)"),
        (49, ValueError, "key 'level' of a token in 'Tanks' is inf; a key with a fraction is a finite number"),
    ], ids=["another kind", "not finite"])
    @pytest.mark.parametrize("mode", MODES)
    def test_a_key_that_answers_what_it_cannot_be_ends_the_run_as_one_that_raises(self, mode, poured, cause, said):
        """The tank's ``Pour``, inline, lands what its tap held in its ``Level``: the
        tank's level, asked once its landing is whole, is then of another kind or not
        finite. The run ends with ``KeyFailedError``, the check of the answer its
        cause, as for a key function that raises. A concurrent run asks once more, as
        the launch takes from the tap."""
        asked: list = []

        def level(tank: Net) -> float:
            asked.append(sum(tank.place_named("Level").tokens))
            return level_of(tank)

        tank = NetOperations.build([
            Place("Level", int, [1]), Place("Tap", int, [poured]),
            Transition("Pour", ship, inputs=[Arcs.take("crate", "Tap")], outputs=[Arcs.output("out", "Level")],
                       inline=True),
        ], exposed=True)
        net = NetOperations.build([
            Place("Tanks", Net, [tank], nested=True, stepping="inner_first", keys={"level": Key(level, kind=float)}),
        ], exposed=True)
        del asked[:]
        with pytest.raises(KeyFailedError) as raised:
            run(Runner.run(RunContext(net=net, mode=mode)))
        error = raised.value
        assert (error.key, error.place, error.token_id) == ("level", "Tanks", 1)
        assert type(error.__cause__) is cause and str(error.__cause__) == said
        assert tank.place_named("Level").tokens == [1, poured] and tank.place_named("Tap").tokens == []
        assert asked == ([1 + poured] if mode is ExecutionMode.SEQUENTIAL else [1, 1 + poured])
        assert [match.keys for match in Query.matches(net)] == [{}], "it rests without keys"

    @pytest.mark.parametrize("mode", MODES)
    def test_a_run_of_a_carried_net_whose_input_fails_a_carrier_s_key_launches_nothing(self, mode):
        """The run's input is a change of its own: worked out before the run chooses,
        it ends the run before ``Load`` launches."""
        from petritype import Extend

        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, fails=fails)
        fails.add("Yards")
        del asked[:]
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Extend("Crates", [5]))
        with pytest.raises(KeyFailedError) as raised:
            run(Runner.run(RunContext(net=bay, mode=mode, inbox=inbox)))
        assert raised.value.place == "Yards"
        assert bay.place_named("Crates").tokens == [1, 5] and bay.place_named("Loaded").tokens == [], (
            "the input stands, and nothing launched"
        )
        assert asked == ["Bays(2)", "Yards(2)"]

    @pytest.mark.parametrize("mode", MODES)
    def test_a_key_that_fails_as_a_stopped_run_lands_what_is_in_flight_is_raised(self, mode):
        """The program's firing on a thread is in flight as a run that is stopped
        already starts: the run lands it as it ends, the carrier's key fails there,
        and the run raises it."""
        asked: list = []
        fails: set[str] = set()
        outer, inner, bay = TestAChangeInACarriedNet.port(asked, loads=True, fails=fails, on_a_thread=True)
        del asked[:]

        async def go():
            await NetOperations.fire(bay, "Load")
            assert asked == ["Bays(0)", "Yards(0)"], "the launch took the crate"
            fails.add("Bays")
            stop = asyncio.Event()
            stop.set()
            with pytest.raises(KeyFailedError) as raised:
                await Runner.run_indefinitely(RunContext(net=outer, mode=mode, stop=stop))
            return raised.value

        error = run(go())
        assert error.place == "Bays" and bay.place_named("Loaded").tokens == [1]
        assert asked == ["Bays(0)", "Yards(0)"] * 2
        assert [match.keys for match in Query.matches(inner, places=["Bays"])] == [{}]



@pytest.fixture(autouse=True)
def _port_bays():
    Templates.register("keys-port-bay", port_bay)
    Templates.register("keys-port-bay-loads", lambda: port_bay(loads=True))
    Templates.register("keys-port-bay-thread", lambda: port_bay(loads=True, on_a_thread=True))
    yield
    for name in ("keys-port-bay", "keys-port-bay-loads", "keys-port-bay-thread"):
        Templates.forget(name)


def ship_bay(bay: Net):
    from petritype import PassOn, Results

    return Results(out=PassOn(bay))


def port_bay(loads: bool = False, on_a_thread: bool = False) -> Net:
    """A bay with crates and a parameter ``p``; with ``loads``, ``Load`` moves a crate
    out of its ``Crates``, inline unless ``on_a_thread``."""
    return NetOperations.build([
        Place("Crates", int, [1]),
        *([Place("Loaded", int),
           Transition("Load", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")],
                      inline=not on_a_thread)]
          if loads else []),
    ], exposed=True, params={"p": 1})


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
