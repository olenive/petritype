"""A command the runtime refuses for an error it met keeps that error as its cause.

In strict mode a malformed command raises ``ValueError("invalid command: …")``. Where
the reason is an error another function raised (a launch value no firing takes), its
``__cause__`` is that error. A write refused for what it gives raises the library's own
refusal of it, still a ``ValueError``, whose cause is the error met, if any (a token that
is a result form, a nested place's token that holds no net, a key not finite). So a
failure traces back to where it began. A finding of the runtime's own has no cause.
"""

import asyncio

import pytest
from pydantic import BaseModel

from petritype import Arcs, KeyFailedError, NetOperations, ParamTypeMismatchError, Place, Results, Transition, TypeMismatchError
from petritype.core.net_components import Net
from petritype.runtime import Extend, Launch, Replace, RunContext, Runner, SetParam


class Parcel(BaseModel):
    weight: float


def net() -> Net:
    return NetOperations.build([
        Place("Shelf", int, [1]), Place("Nets", object, nested=True), Place("Out", int),
        Place("Dock", Parcel, [Parcel(weight=1.0)], keys=("weight",)),
        Transition("Move", lambda item: item, inputs=[Arcs.take("item", "Shelf")],
                   outputs=[Arcs.output("out", "Out")], waits_for_launch=True),
    ], params={"speed": 3}, exposed=True)


def rejected(command, words: str = "invalid command: ") -> ValueError:
    ctx = RunContext(net=net(), inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(command(ctx.net) if callable(command) else command)
    with pytest.raises(ValueError, match=words) as raised:
        Runner.drain_inbox(ctx)
    return raised.value


@pytest.mark.parametrize("command, kind, words", [
    (Launch(transition="Move", value=[1]), ValueError, "a launch hands its firing nothing, true or false"),
])
def test_a_rejection_for_an_error_it_met_has_that_error_as_its_cause(command, kind, words):
    refusal = rejected(command)
    cause = refusal.__cause__
    assert type(cause) is kind, (type(cause), cause)
    assert words in str(cause)
    assert str(refusal) == f"invalid command: {cause}"


NAN = Parcel(weight=float("nan"))


@pytest.mark.parametrize("command, kind, cause, said", [
    (Extend("Shelf", [Results(out=1)]), TypeMismatchError, TypeError, "an Extend at place 'Shelf' is refused: Results(out=1)"),
    (Extend("Nets", [5]), TypeMismatchError, TypeError, "an Extend at place 'Nets' is refused: Place 'Nets' is nested but its"),
    (Extend("Dock", [NAN]), KeyFailedError, ValueError, "an Extend at place 'Dock' is refused: key 'weight' of a token"),
    (lambda net: Replace("Dock", net.place("Dock")._token_ids[0], NAN), KeyFailedError, ValueError,
     "a Replace at place 'Dock' is refused: key 'weight' of a token"),
    (Extend("Shelf", ["five"]), TypeMismatchError, None, "an Extend at place 'Shelf' is refused: token 'five' does not match"),
    (SetParam("speed", "fast"), ParamTypeMismatchError, None,
     "setting parameter 'speed' is refused: parameter 'speed' is a whole number, and was given a string"),
])
def test_a_write_refused_for_what_it_gives_is_of_its_own_kind_and_keeps_the_error_met(command, kind, cause, said):
    refusal = rejected(command, "is refused")
    assert type(refusal) is kind and str(refusal).startswith(said), refusal
    assert refusal.__cause__ is None if cause is None else type(refusal.__cause__) is cause


@pytest.mark.parametrize("command", [
    Extend("Nowhere", [1]),
    SetParam("unknown", 1),
    Launch(),
])
def test_a_rejection_that_is_the_runtime_s_own_finding_has_no_cause(command):
    refusal = rejected(command)
    assert refusal.__cause__ is None and refusal.__context__ is None
