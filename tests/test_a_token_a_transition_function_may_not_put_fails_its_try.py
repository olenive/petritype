"""A transition function puts into a net it took a token that may not land there: one not of
the place's type, or one whose key cannot be read. The put is refused as it is made, and the
firing's try fails whatever the function makes of the refusal, as for every other refused
write (rules/nets-inside-nets.md 15): it is tried again where tries are left, and lands
nothing."""

import asyncio
import datetime
import math
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Clock, Extend, Guards, Key, KeyFailedError, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Placement, Remove, RunContext,
    ReadOnlyError, Runner, SetTokens, SubnetPlace, Timings, Transition, TryFailed,
)

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)


def weighed(weight: float) -> float:
    if weight < 0:
        raise ValueError("no weight is below 0")
    return weight


def stamped(weight: float) -> str:
    return "a\ud83d" if weight == 13 else "stamped"  # half a character


def put(shed: Net, tokens: Any, place: str = "Scales") -> None:
    NestedNets.put(shed, place, tokens)


def command(kind: Callable[[str, Any], Any], strict: bool) -> Callable[..., None]:
    def applied(shed: Net, given: Any, place: str = "Scales") -> None:
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(kind(place, given))
        Runner.drain_inbox(RunContext(net=shed, inbox=inbox, strict=strict))
    return applied


WRITES: dict[str, Callable[..., None]] = {
    "a put": put,
    "an Extend": command(Extend, True), "an Extend dropped": command(Extend, False),
    "a SetTokens": command(SetTokens, True), "a SetTokens dropped": command(SetTokens, False),
}
TOKENS: dict[str, tuple[list[Any], str]] = {
    "not of its type": (["heavy"], "heavy"),
    "a key not finite": ([math.nan], "weight"),
    "a key that raises": ([-1.0], "no weight is below 0"),
    "a key with half a character": ([13.0], "which holds half a character"),
    "one of two": ([1.0, "heavy"], "heavy"),
    "not of its type, and past the most": (["heavy"] * 3, "heavy"),
    "a key not finite, and past the most": ([math.nan] * 3, "weight"),
}


class Yard:
    """``Weigh`` takes the shed, puts a lawful weight on its scales, does ``write`` on its tries
    up to the ``bad``th, catching what it raises where it ``catches``, and passes the shed on."""

    def __init__(self, write: Callable[[Net], Any], *, catches: bool = True, tries: int = 1, bad: int = 1, more: Any = ()) -> None:
        self.shed = NetOperations.build([
            Place("Scales", float, port=True, keys={"weight": Key(weighed, kind=float), "stamp": stamped}), *more,
        ])
        self.caught: list[Exception] = []
        self.told: list[TryFailed] = []

        def weigh(shed: Net) -> PassOn[Net]:
            NestedNets.put(shed, "Scales", [0.5])
            if len(self.caught) < bad:
                try:
                    write(shed)
                except Exception as error:
                    self.caught.append(error)
                    if not catches:
                        raise
                else:
                    self.caught.append(AssertionError("dropped"))
            return PassOn(shed)

        self.net = NetOperations.build([
            Place("Sheds", Net, [self.shed], nested=True, stepping="passive"),
            Transition("Weigh", weigh, inline=True,
                       inputs=[Arcs.take("shed", "Sheds", reaches=[Arcs.reach("Scales", at_most=2, removes_at_most="any")])],
                       outputs=[Arcs.output("out", "Sheds", passes_on="shed")],
                       **({"tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0))} if tries > 1 else {})),
        ])
        NetOperations.observe(self.net, lambda event, *_where: self.told.append(event) if isinstance(event, TryFailed) else None)

    def fire(self) -> Any:
        firing = asyncio.run(NetOperations.fire(self.net, "Weigh"))
        assert firing is not None and firing.outcome is not None
        return firing.outcome

    def scales(self) -> list[float]:
        return list(self.shed.place("Scales").tokens)


@pytest.mark.parametrize("catches", [True, False], ids=["caught", "let go on"])
@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("write", WRITES)
def test_the_firing_fails_and_lands_nothing(write: str, token: str, catches: bool):
    tokens, said = TOKENS[token]
    yard = Yard(lambda shed: WRITES[write](shed, tokens), catches=catches)
    outcome = yard.fire()
    assert not outcome.landed and outcome.kind == "transition_function"
    assert said in str(outcome.error.__cause__)
    assert yard.scales() == [] and yard.net.place("Sheds").tokens == [yard.shed]
    if "dropped" not in write:
        assert outcome.error.__cause__ is yard.caught[0], "what the function met"


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("write", WRITES)
def test_it_is_tried_again_where_tries_are_left(write: str, token: str):
    """The first try is refused, and the second puts the lawful weight alone."""
    tokens, said = TOKENS[token]
    yard = Yard(lambda shed: WRITES[write](shed, tokens), tries=2)
    assert yard.fire().landed and yard.scales() == [0.5]
    [failed] = yard.told
    assert (failed.kind, failed.try_number) == ("transition_function", 1) and said in failed.error


def test_its_last_try_fails_the_firing():
    yard = Yard(lambda shed: put(shed, ["heavy"]), tries=2, bad=2)
    assert not yard.fire().landed and yard.scales() == [] and len(yard.told) == 1


def test_a_put_says_which_key_failed():
    yard = Yard(lambda shed: put(shed, [math.nan]))
    cause = yard.fire().error.__cause__
    assert isinstance(cause, KeyFailedError) and (cause.key, cause.place) == ("weight", "Scales")


@pytest.mark.parametrize("strict", [True, False], ids=["raised", "dropped"])
@pytest.mark.parametrize("kind, given", [(Extend, [1.0]), (SetTokens, [1.0]), (Remove, 1)])
def test_a_command_at_a_place_the_net_lacks_fails_it_as_a_put_there_does(kind: Any, given: Any, strict: bool):
    yard = Yard(lambda shed: command(kind, strict)(shed, given, "Shelf"))
    outcome = yard.fire()
    assert not outcome.landed and "unknown place 'Shelf'" in str(outcome.error.__cause__)
    assert yard.scales() == []


@pytest.mark.parametrize("write", WRITES)
def test_a_function_that_only_read_the_token_fails_too(write: str):
    """Whatever token it would put, a write by it is refused, and fails its firing."""
    shed = NetOperations.build([Place("Scales", float, port=True)])

    def look(shed: Net) -> None:
        try:
            WRITES[write](shed, ["heavy"])
        except Exception:
            pass

    net = NetOperations.build([
        Place("Sheds", Net, [shed], nested=True, stepping="passive"), Place("Turns", int, [1]),
        Transition("Look", lambda shed, turn: look(shed), inputs=[Arcs.read("shed", "Sheds"), Arcs.take("turn", "Turns")],
                   inline=True),
    ])
    firing = asyncio.run(NetOperations.fire(net, "Look"))
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed


@pytest.mark.parametrize("write", WRITES)
def test_a_refused_write_to_a_net_the_function_built_is_its_own_to_handle(write: str):
    spare = NetOperations.build([Place("Scales", float, port=True)])
    yard = Yard(lambda _shed: WRITES[write](spare, ["heavy"]))
    assert yard.fire().landed and yard.scales() == [0.5] and len(yard.caught) == 1


COMMANDS = [each for each in WRITES if each != "a put"]


def caught(write: str, net: Net) -> None:
    try:
        WRITES[write](net, ["heavy"])
    except Exception:
        pass


@pytest.mark.parametrize("asks", ["the transition function", "the placement function", "a guard"])
@pytest.mark.parametrize("write", COMMANDS)
def test_a_command_to_a_net_of_its_tree_it_does_not_hold_fails_what_asked(write: str, asks: str):
    """Whatever token it gives, none of the three writes there, and that is told alone."""
    made: list[Net] = []

    def turns(turn: int) -> int:
        if asks == "the transition function":
            caught(write, made[0])
        return turn

    def places(turned: int) -> Placement:
        if asks == "the placement function":
            caught(write, made[0])
        return Placement([("out", turned)])

    def allows(turn: int) -> bool:
        if asks == "a guard":
            caught(write, made[0])
        return True

    net = NetOperations.build([
        Place("Turns", int, [1]), Place("Turned", int), Place("Scales", float),
        Transition("Turn", turns, inputs=[Arcs.take("turn", "Turns")], outputs=[Arcs.output("out", "Turned")], inline=True,
                   guard=Guards.function(allows), placement_function=places),
    ], exposed=True)
    made.append(net)
    if asks == "a guard":
        with pytest.raises(ReadOnlyError, match="the guard of transition 'Turn' asked for it") as refused:
            asyncio.run(NetOperations.fire(net, "Turn"))
        assert refused.value.also == ()
        return
    firing = asyncio.run(NetOperations.fire(net, "Turn"))
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    cause = firing.outcome.error.__cause__
    assert firing.outcome.kind == asks.removeprefix("the ").replace(" ", "_")
    assert isinstance(cause, ReadOnlyError) and cause.also == () and f"{asks} of transition 'Turn' asked for it" in str(cause)


@pytest.mark.parametrize("write", WRITES)
def test_one_past_its_deadline_is_told_by_that_alone(write: str):
    """The function carries on past its firing's deadline, which no call has noticed."""
    source = ManualTime(NINE)
    shed = NetOperations.build([Place("Scales", float, port=True)])

    def weigh(shed: Net) -> None:
        source.move_on(datetime.timedelta(minutes=2))
        caught(write, shed)

    net = NetOperations.build([
        Place("Sheds", Net, [shed], nested=True, stepping="passive"),
        Transition("Weigh", weigh, inputs=[Arcs.take("shed", "Sheds", reaches=["Scales"])], inline=True,
                   net_time_deadline=Timings.after(datetime.timedelta(minutes=1))),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    firing = asyncio.run(NetOperations.fire(net, "Weigh"))
    assert firing is not None and firing.outcome is not None and firing.outcome.kind == "deadline_passed"
    assert firing.outcome.error.later is None


@pytest.mark.parametrize("strict", [True, False], ids=["raised", "dropped"])
@pytest.mark.parametrize("malformed, said", [
    (Extend("Scales", (1.0,)), "must be a list"), (Remove("Scales", "1"), "a whole number"),
    (Extend("Rack", [1.0]), "is a subnet place"),
])
def test_a_malformed_command_fails_it(malformed: Any, said: str, strict: bool):
    def write(shed: Net) -> None:
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(malformed)
        Runner.drain_inbox(RunContext(net=shed, inbox=inbox, strict=strict))

    outcome = Yard(write, more=[SubnetPlace("Rack", NetOperations.build([Place("Bay", int, port=True)]))]).fire()
    assert not outcome.landed and said in str(outcome.error.__cause__)


def test_a_command_s_refusal_traces_back_to_the_key():
    cause = Yard(lambda shed: WRITES["an Extend"](shed, [-1.0])).fire().error.__cause__
    assert isinstance(cause, KeyFailedError) and str(cause.__cause__) == "no weight is below 0"


@pytest.mark.parametrize("tokens", [["heavy"], [math.nan]])
def test_the_program_s_put_is_refused_as_before(tokens: list[Any]):
    yard = Yard(lambda _shed: None)
    with pytest.raises((TypeError, ValueError)):
        NestedNets.put(yard.shed, "Scales", tokens)
    assert yard.scales() == [] and yard.fire().landed
