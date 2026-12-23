"""A failed firing always has its tokens: whether it fails as it
launches, in its transition function or as it lands, every token it took is back
in its place with its id, where it was among the others by order of arrival, not
at the front. Landing is all or nothing: every output is checked, its type, its
nets and its keys, a key function that raises included, before any token
lands."""

from unittest.mock import ANY
import asyncio

import pytest

from petritype import KeyFailedError, Results, petri_net
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken, Nested
from petritype.core.filters import Filters
from petritype.core.keys import Key
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    NestedNets,
    Place,
    Transition,
    TransitionFailedError,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import Extend, ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


HOW = ["execute_net", "sequential", "concurrent"]


async def fire(net: Net, how: str) -> None:
    if how == "execute_net":
        await fire_and_land(net, times=None)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))


def is_two(n: int) -> bool:
    return n == 2


def is_three(n: int) -> bool:
    return n == 3


def refuse(n: int) -> int:
    raise RuntimeError(f"{n} refused")


def landed(event: object, transition: str, told: asyncio.Event) -> None:
    """An observer's part: set ``told`` once a firing of ``transition`` has landed,
    which the program sees and a transition function of the net does not read."""
    if isinstance(event, Landed) and event.transition == transition:
        told.set()


def tokens_and_ids(net: Net, place: str) -> list[tuple[int, int]]:
    return list(zip(net.place(place).tokens, net.place(place).token_ids))


# --- where a token goes back -------------------------------------------------------------------


class TestWhereATokenGoesBack:

    @pytest.mark.parametrize("how", HOW)
    def test_a_token_taken_from_the_middle_goes_back_there(self, how):
        net = NetOperations.build([
            Place("P", int, [1, 2, 3]),
            Place("Out", int),
            Transition("Refuse", refuse, inputs=[Arcs.take("n", "P", filter=Filters.function(is_two))],
                       outputs=[Arcs.output("out", "Out")]),
        ], record_events=True)
        before = tokens_and_ids(net, "P")
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how))
        assert failed.value.consumed == {"n": 2}
        assert tokens_and_ids(net, "P") == before, "where it was, not at the front"
        two = before[1][1]
        assert net.drain_events() == [
            Launched(1, "Refuse", ANY, (LaunchedToken("n", "P", two, "take"),)),
            Failed(1, "Refuse", "transition_function", "RuntimeError: 2 refused", (ArcToken("n", "P", two),)),
        ]

    def test_two_firings_that_fail_out_of_order_put_back_their_tokens_in_order_before_one_that_came_meanwhile(self):
        """``Late`` takes 3 and fails first; ``Early`` took 2 and fails after it. Meanwhile
        ``Deliver`` put a 9 into the place, which arrived after both. Each token goes
        back by when it arrived, so the place is as it was, the 9 last."""
        async def late(n: int) -> int:
            await delivered.wait()  # P holds 1, 4 and the 9 Deliver brings
            early_may_fail.set()
            raise RuntimeError("late refused")

        async def early(n: int) -> int:
            await early_may_fail.wait()
            raise RuntimeError("early refused")

        def deliver(n: int) -> int:
            return n

        early_may_fail = asyncio.Event()
        delivered = asyncio.Event()
        net = NetOperations.build([
            Place("P", int, [1, 2, 3, 4]),
            Place("Q", int, [9]),
            Place("Out", int),
            # Late is declared first, so that it lands first if both finish together.
            Transition("Late", late, inputs=[Arcs.take("n", "P", filter=Filters.function(is_three))],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Early", early, inputs=[Arcs.take("n", "P", filter=Filters.function(is_two))],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Deliver", deliver, inputs=[Arcs.take("n", "Q")], outputs=[Arcs.output("p", "P")]),
        ], record_events=True)
        NetOperations.observe(net, lambda event, _path, _net: landed(event, "Deliver", delivered))
        before = tokens_and_ids(net, "P")

        async def go():
            with pytest.raises(TransitionFailedError) as failed:
                await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
            return failed.value

        failure = asyncio.run(go())
        assert failure.transition_name == "Late" and "'Early'" in failure.__notes__[0]
        after = tokens_and_ids(net, "P")
        assert after[:4] == before and after[4][0] == 9 and after[4][1] > before[-1][1]
        assert [event.transition for event in net.drain_events() if isinstance(event, Failed)] == ["Late", "Early"]

    def test_a_reset_arc_puts_every_token_back_before_those_that_came_meanwhile(self):
        """A reset arc empties the place; the 9 ``Deliver`` puts there while the
        firing is out stays behind the tokens put back."""
        async def fail_all(ns: list[int]) -> int:
            await delivered.wait()  # P holds the 9 Deliver brings
            raise RuntimeError("refused")

        def deliver(n: int) -> int:
            return n

        net = NetOperations.build([
            Place("P", int, [1, 2]),
            Place("Q", int, [9]),
            Place("Out", int),
            Transition("All", fail_all, inputs=[Arcs.take("ns", "P", list_of="all", at_least=2)],
                       outputs=[Arcs.output("out", "Out")]),
            Transition("Deliver", deliver, inputs=[Arcs.take("n", "Q")], outputs=[Arcs.output("p", "P")]),
        ])
        delivered = asyncio.Event()
        NetOperations.observe(net, lambda event, _path, _net: landed(event, "Deliver", delivered))
        ids = net.place("P").token_ids
        with pytest.raises(TransitionFailedError):
            asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert net.place("P").tokens == [1, 2, 9] and net.place("P").token_ids[:2] == ids


# --- a failure at landing ----------------------------------------------------------------------


def split(n: int) -> Results:
    return Results(a=n, b="not an int")


def broken_key(n: int) -> int:
    if n == 5:
        raise ZeroDivisionError("no key for 5")
    return n


def another_kind(n: int) -> int:
    return "five" if n == 5 else n  # type: ignore[return-value]


def landing(failure: str) -> Net:
    """``Make`` takes the 2 from between 1 and 3 and fails as it lands, in one of
    the ways ``LANDING`` names, its first output fitting each time."""
    def pair(n: int) -> Results:
        return Results(a=n, b=5)

    def carrier(n: int) -> Results:
        return Results(a=n, b="no net")

    def one(n: int):
        return [n]

    def no_such_arc(n: int) -> Results:
        return Results(a=n, c=5)

    def as_a_dict(result: list[int]) -> dict:
        return {"A": result}

    a = Place("A", int)
    function, b, placement = pair, Place("B", int), None
    if failure == "a wrong type":
        function = split
    elif failure == "a key function that raises":
        b = Place("B", int, keys={"k": Key(broken_key, kind=int)})
    elif failure == "a key of another kind":
        b = Place("B", int, keys={"k": Key(another_kind, kind=int)})
    elif failure == "a token that carries no net":
        function, b = carrier, Place("B", object, nested=True)
    elif failure == "one value that fits two places":
        function, a, b = one, Place("A", list), Place("B", list)
    elif failure == "a name that is no arc":
        function = no_such_arc
    else:  # a placement function that answers with a dict
        function, placement = one, as_a_dict
    return NetOperations.build([
        Place("P", int, [1, 2, 3]),
        a, b,
        Transition(
            "Make", function, inputs=[Arcs.take("n", "P", filter=Filters.function(is_two))],
            outputs=[Arcs.output("a", "A"), Arcs.output("b", "B")], placement_function=placement,
        ),
    ], record_events=True)


# Each way to fail as it lands: the error met, which becomes the cause, and what it says.
LANDING = {
    "a wrong type": (TypeError, "Expected token to be of type"),
    "a key function that raises": (KeyFailedError, "key 'k' of a token in 'B' cannot be read: its function raised "
                                                   "ZeroDivisionError: no key for 5"),
    "a key of another kind": (KeyFailedError, "key 'k' of a token in 'B' is str; the key is declared a whole number"),
    "a token that carries no net": (TypeError, "is nested but its token cannot hold nets"),
    "one value that fits two places": (ValueError, "fits more than one of its output arcs, output arc 'a' to place "
                                                   "'A', output arc 'b' to place 'B'; a result given by type goes "
                                                   "along exactly one. Name the arcs"),
    "a name that is no arc": (ValueError, "the result names 'c', which is not an output arc of its transition; its "
                                          "output arcs are 'a', 'b'"),
    "a dict from a placement function": (TypeError, "the placement function of transition 'Make', 'as_a_dict', "
                                                     "answered with dict; it answers a Placement, an ordered list of "
                                                     "output arc names and tokens: return Placement([(\"arc\", "
                                                     "token), ...])"),
}


def failed_as_it_landed(raised: pytest.ExceptionInfo, failure: str) -> None:
    """The firing's error is ``TransitionFailedError``, carrying the 2 it took, the
    error it met its cause and named in its message."""
    error, said = LANDING[failure]
    failure_ = raised.value
    assert isinstance(failure_, TransitionFailedError) and failure_.transition_name == "Make"
    assert failure_.consumed == {"n": 2}
    assert type(failure_.__cause__) is error and said in str(failure_.__cause__)
    assert f"failed as it landed ({error.__name__}: " in str(failure_)
    if failure == "a key function that raises":
        assert isinstance(failure_.__cause__.__cause__, ZeroDivisionError)
    if failure == "a key of another kind":
        check = failure_.__cause__.__cause__
        assert type(check) is TypeError and str(check) == (
            "key 'k' of a token in 'B' is str; the key is declared a whole number (int)"
        )
    if failure in ("a key function that raises", "a key of another kind"):
        key = failure_.__cause__
        assert isinstance(key, KeyFailedError) and (key.key, key.place, key.token_id) == ("k", "B", None)


@petri_net(name="landing", description="A firing that fails as it lands, in the way the load parameter names")
def landing_factory(failure: str = "a wrong type") -> Net:
    return landing(failure)


class TestAFailureAtLanding:

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("failure", LANDING)
    def test_nothing_lands_and_the_tokens_are_back_where_they_were(self, how, failure):
        net = landing(failure)
        before = tokens_and_ids(net, "P")
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(fire(net, how))
        failed_as_it_landed(raised, failure)
        assert net.place("A").tokens == [] and net.place("B").tokens == [], "nothing deposited, the fitting one neither"
        assert tokens_and_ids(net, "P") == before
        events = net.drain_events()
        assert [type(event) for event in events] == [Launched, Failed], "no Added for a deposit that was never made"
        launched, event = events
        assert launched == Launched(1, "Make", ANY, (LaunchedToken("n", "P", before[1][1], "take"),))
        assert isinstance(event, Failed) and (event.firing, event.transition, event.kind) == (1, "Make", "result")
        assert event.put_back == (ArcToken("n", "P", before[1][1]),)
        assert event.error.startswith(f"{LANDING[failure][0].__name__}: "), "the event names the error met"

    @pytest.mark.parametrize("failure", LANDING)
    def test_in_a_net_inside_the_net_run(self, failure):
        """A firing of the net's choice that meets the failure inside a token's net:
        the inner firing fails as any does, and its ``Launched`` and ``Failed`` reach
        the outer log as it launches and as it fails."""
        inner = landing(failure)
        before = tokens_and_ids(inner, "P")
        outer = NetOperations.build([Place("Makers", Net, [inner], nested=True)], record_events=True)
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(fire_and_land(outer))
        failed_as_it_landed(raised, failure)
        assert tokens_and_ids(inner, "P") == before and inner.place("A").tokens == []
        nested = [event.event for event in outer.drain_events() if isinstance(event, Nested)]
        assert [type(event) for event in nested] == [Launched, Failed]
        launched, failed = nested
        assert launched == Launched(1, "Make", ANY, (LaunchedToken("n", "P", before[1][1], "take"),))
        assert isinstance(failed, Failed) and (failed.firing, failed.transition, failed.kind) == (1, "Make", "result")
        assert failed.put_back == (ArcToken("n", "P", before[1][1]),)

    @pytest.mark.parametrize("failure", LANDING)
    def test_the_runner_tells_it_as_before(self, failure):
        """Over the wire it is told as any failed firing: ``launched``, ``enabled``
        without ``Make`` while it is out, ``failed`` naming the error met and putting
        the 2 back, ``enabled`` with ``Make`` again, the firing failed in the answer of
        a ``fire`` that waits, the tokens back, and a run that meets it stops naming
        the error met. The firing behind it raised ``TransitionFailedError``."""
        async def go():
            owner = Owner(Registry.from_factories([landing_factory]))
            for request_id, method in (("1", "load"), ("3", "reset")):
                params = {"net": "landing", "params": {"failure": failure}, "threads": 4} if method == "load" else {}
                await owner.handle({"id": request_id, "method": method, "params": params})
                if method == "load":
                    out = await owner.handle({"id": "2", "method": "fire", "params": {"wait": True}})
                    lines = list(out.lines)
                    [launch] = out.launches
                    loaded = owner._loaded
                    assert loaded is not None
                    [flying] = loaded.flying.values()
                    assert flying.net is not None
                    handle = flying.net._live[flying.firing].handle
                    landed = await launch.coroutine
                    out = await owner.completed(landed)
                    assert out.launches == []
                    lines.extend(out.lines)
                    with pytest.raises(TransitionFailedError) as raised:
                        raise handle.outcome.error
                    failed_as_it_landed(raised, failure)
                    assert [line.get("method") for line in lines if "method" in line] == [
                        "launched", "enabled", "failed", "enabled",
                    ]
                    assert lines[0]["params"]["tokens"] == [{"arc": "n", "place": "P", "id": "2", "does": "take"}]
                    assert lines[1]["params"]["transitions"] == {
                        "Make": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                                 "waiting_for_thread": False},
                    }
                    assert lines[1]["params"]["threads"] == {"limit": 4, "in_use": [[1, 1]]}
                    assert lines[3]["params"]["transitions"] == {
                        "Make": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                                 "waiting_for_thread": False},
                    }
                    assert lines[3]["params"]["threads"] == {"limit": 4, "in_use": []}
                    failed = lines[2]["params"]
                    assert failed["firing"] == lines[0]["params"]["firing"] == 1 and failed["kind"] == "result"
                    assert failed["put_back"] == [{"arc": "n", "place": "P", "id": "2"}]
                    assert failed["error"].startswith(f"{LANDING[failure][0].__name__}: ")
                    assert lines[-1] == {"id": "2", "result": {"firings": [{
                        "firing": 1, "transition": "Make", "status": "failed", "kind": "result",
                        "error": failed["error"],
                    }], "marking_stamp": 2, "running": False, "running_stamp": 0}}
                    state = (await owner.handle({"id": "2b", "method": "get_state", "params": {}})).lines[-1]
                    places = state["result"]["marking"]["places"]
                    assert [token["label"] for token in places["P"]["tokens"]] == ["1", "2", "3"]
                    assert places["A"]["count"] == 0 and places["B"]["count"] == 0
            out = await owner.handle({"id": "4", "method": "start", "params": {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
            assert stopped["reason"] == "transition_failed"
            assert stopped["error_type"] == LANDING[failure][0].__name__
        asyncio.run(go())


# --- a raising key function refuses an inject ---------------------------------------------------


KEYED = {"k": Key(broken_key, kind=int)}


def keyed_port() -> Net:
    return NetOperations.build([Place("In", int, [1], keys=KEYED, port=True)])


@petri_net(name="keyed-port", description="A port whose key function raises for a 5")
def keyed_port_factory() -> Net:
    return keyed_port()


class TestARaisingKeyFunctionRefusesAnInject:

    def test_a_put(self):
        net = keyed_port()
        with pytest.raises(ValueError, match="key 'k' of a token in 'In' cannot be read") as refused:
            NestedNets.put(net, "In", [4, 5])
        assert isinstance(refused.value.__cause__, ZeroDivisionError)
        assert net.place("In").tokens == [1]

    @pytest.mark.parametrize("strict", [False, True])
    def test_a_command(self, strict):
        net = keyed_port()
        ctx = RunContext(net=net, strict=strict, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("In", [5]))
        if strict:
            with pytest.raises(ValueError, match="cannot be read"):
                Runner.drain_inbox(ctx)
        else:
            Runner.drain_inbox(ctx)
        assert net.place("In").tokens == [1]

    def test_the_runners_inject(self):
        async def go():
            owner = Owner(Registry.from_factories([keyed_port_factory]))
            await owner.handle({"id": "1", "method": "load", "params": {"net": "keyed-port"}})
            out = await owner.handle({"id": "2", "method": "inject", "params": {"place": "In", "token": 5}})
            [answer] = out.lines
            assert answer["error"]["code"] == "invalid_token" and "cannot be read" in answer["error"]["message"]
            out = await owner.handle({"id": "3", "method": "get_state", "params": {}})
            assert [token["label"] for token in out.lines[-1]["result"]["marking"]["places"]["In"]["tokens"]] == ["1"]
        asyncio.run(go())
