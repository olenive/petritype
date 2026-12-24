"""A command the runtime rejects for an error it met keeps that error as its cause.

In strict mode a rejected command raises ``ValueError("invalid command: …")``. Where
the reason is an error another function raised (a parameter of another kind, a launch
value no firing takes, a token that is a result form, a nested place's token that
holds no net), the rejection's ``__cause__`` is that error, so a failure traces back
to where it began. A rejection that is the runtime's own finding has no cause.
"""

import asyncio

import pytest
from pydantic import BaseModel

from petritype import Arcs, KeyFailedError, NetOperations, ParamTypeMismatchError, Place, Results, Transition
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


def rejected(command) -> ValueError:
    ctx = RunContext(net=net(), inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(command(ctx.net) if callable(command) else command)
    with pytest.raises(ValueError, match="invalid command: ") as raised:
        Runner.drain_inbox(ctx)
    return raised.value


@pytest.mark.parametrize("command, kind, words", [
    (SetParam("speed", "fast"), ParamTypeMismatchError, "parameter 'speed' is a whole number, and was given a string"),
    (Launch(transition="Move", value=[1]), ValueError, "a launch hands its firing None, True or False"),
    (Extend("Shelf", [Results(out=1)]), TypeError, "a Results gives a transition function's result"),
    (Extend("Nets", [5]), TypeError, "Place 'Nets' is nested but its token cannot hold nets"),
    (Extend("Dock", [Parcel(weight=float("nan"))]), KeyFailedError, "key 'weight'"),
    (lambda net: Replace("Dock", net.place("Dock")._token_ids[0], Parcel(weight=float("nan"))), KeyFailedError,
     "key 'weight'"),
])
def test_a_rejection_for_an_error_it_met_has_that_error_as_its_cause(command, kind, words):
    refusal = rejected(command)
    cause = refusal.__cause__
    assert type(cause) is kind, (type(cause), cause)
    assert words in str(cause)
    assert str(refusal) == f"invalid command: {cause}"


@pytest.mark.parametrize("command", [
    Extend("Nowhere", [1]),
    SetParam("unknown", 1),
    Extend("Shelf", ["five"]),
    Launch(),
])
def test_a_rejection_that_is_the_runtime_s_own_finding_has_no_cause(command):
    refusal = rejected(command)
    assert refusal.__cause__ is None and refusal.__context__ is None
