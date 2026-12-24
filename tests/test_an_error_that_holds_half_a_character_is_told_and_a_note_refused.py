"""A function's error or note may hold half a character, a surrogate alone, which UTF-8 cannot
write. A failure traces back to its cause, so an error's text is never refused: every line that
tells it is written, with ``\\ud83d`` for what cannot be. A note is the designer's own, and is
refused as it is set. In the library itself an error's text stays as the function raised it."""

import asyncio
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, FiringInfo, Guards, Net, NetOperations, Place, SubnetPlace, Transition, TransitionFailedError,
    petri_net,
)
from petritype.core.characters import Characters
from tests.test_runner_owner import Harness
from tests.test_text_that_holds_half_a_character_goes_nowhere import written

HALF = "caf\ud83d"
SAID = r"caf\ud83d"  # as a line writes it


def raises(x: int) -> int:
    raise ValueError(HALF)


def cafe(function: Callable[..., Any] = raises, **declared: Any) -> Callable[[], Net]:
    @petri_net(name="cafe")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Brew", function, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")],
                       **declared),
        ], exposed=True)

    return factory


async def loaded(factory: Callable[[], Net]) -> Harness:
    runner = Harness(factory)
    await runner.loaded("cafe")
    return runner


def told(lines: list[dict], method: str) -> dict:
    [params] = [line["params"] for line in lines if line.get("method") == method]
    return params


# --- an error ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_firing_is_told_and_answered_and_so_is_every_log_after_it():
    runner = await loaded(cafe())
    lines, said = written(await runner.send("fire", {"wait": True}))
    assert told(lines, "failed")["error"] == f"ValueError: {SAID}"
    [ended] = lines[-1]["result"]["firings"]
    assert ended["error"] == f"ValueError: {SAID}"
    [log], more = written(await runner.send("get_log"))
    [entry] = [each for each in log["result"]["entries"] if each.get("error")]
    assert entry["error"] == f"ValueError: {SAID}" and said == more == ""


@pytest.mark.asyncio
async def test_a_failed_try_is_told():
    runner = await loaded(cafe(tries=2))
    lines, said = written(await runner.send("fire"))
    assert told(lines, "try_failed")["error"] == f"ValueError: {SAID}" and said == ""


@pytest.mark.asyncio
async def test_a_run_s_end_is_told():
    runner = await loaded(cafe())
    lines, said = written(await runner.send("start"))
    stopped = told(lines, "execution_stopped")
    assert stopped["reason"] == "transition_failed" and SAID in stopped["message"] and said == ""


@pytest.mark.asyncio
async def test_a_guard_s_error_is_answered():
    def tastes(x: int) -> bool:
        raise ValueError(HALF)

    runner = await loaded(cafe(guard=Guards.function(tastes)))
    lines, said = written(await runner.send("fire"))
    assert lines[-1]["error"]["code"] == "net_function_failed" and SAID in lines[-1]["error"]["message"] and said == ""


@pytest.mark.asyncio
async def test_a_failure_in_a_net_inside_is_told_to_whoever_watches_from_around():
    @petri_net(name="cafe")
    def street() -> Net:
        return NetOperations.build([SubnetPlace("Cafe", cafe()())], exposed=True)

    runner = await loaded(street)
    lines, said = written(await runner.send("fire"))
    nested = [line["params"]["event"] for line in lines if line.get("method") == "nested"]
    [failed] = [event for event in nested if event["method"] == "failed"]
    assert failed["params"]["error"] == f"ValueError: {SAID}" and said == ""


def test_the_library_keeps_the_text_as_it_was_raised():
    net = cafe()()
    firing = asyncio.run(NetOperations.fire(net))
    assert firing is not None and firing.outcome is not None
    assert isinstance(firing.outcome.error, TransitionFailedError) and str(firing.outcome.error.__cause__) == HALF


@pytest.mark.parametrize("text, shown", [
    (HALF, SAID), ("caf\u00e9 \U0001f600", "caf\u00e9 \U0001f600"), ("\ud83dx\udc00", r"\ud83dx\udc00"), ("", ""),
    ("a\\ud83d", "a\\ud83d"),
])
def test_only_what_cannot_be_written_is_escaped(text: str, shown: str):
    assert Characters.escaped(text) == shown


def test_what_else_holds_half_a_character_still_costs_the_line_and_is_the_one_named():
    line = {"method": "failed", "params": {"error": HALF, "message": 3, "words": HALF}}
    lines, said = written([line, {"id": "1", "error": {"message": HALF, "code": "internal"}}])
    assert lines == [{"id": "1", "error": {"message": SAID, "code": "internal"}}]
    assert "half a character stands at ['params']['words']" in said
    assert line["params"]["error"] == HALF, "the line given is left as it is"


# --- a note --------------------------------------------------------------------------------------


@pytest.mark.parametrize("runs", ["inline", "on a thread", "async"])
def test_a_note_is_refused_as_it_is_set_and_the_firing_fails(runs: str):
    kept: list[Optional[Exception]] = []

    def noting(x: int, firing: FiringInfo) -> int:
        firing.note(HALF)
        return x

    async def noting_async(x: int, firing: FiringInfo) -> int:
        return noting(x, firing)

    async def go() -> None:
        net = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Brew", noting_async if runs == "async" else noting, inline=runs == "inline",
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        ])
        firing = await NetOperations.fire(net, wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.error is not None
        kept.append(firing.outcome.error.__cause__)
        assert list(net.place("In").tokens) == [1] and firing.outcome.note is None

    asyncio.run(go())
    [cause] = kept
    assert type(cause) is ValueError and str(cause) == r"a firing's note is 'caf\ud83d', which holds half a character"


def test_a_function_that_catches_the_refusal_keeps_the_note_it_had():
    def noting(x: int, firing: FiringInfo) -> int:
        firing.note("caf\u00e9 \U0001f600")
        with pytest.raises(ValueError):
            firing.note(HALF)
        return x

    net = cafe(noting)()
    firing = asyncio.run(NetOperations.fire(net))
    assert firing is not None and firing.outcome is not None and firing.outcome.note == "caf\u00e9 \U0001f600"


@pytest.mark.asyncio
async def test_the_wire_tells_the_firing_failed_and_why():
    def noting(x: int, firing: FiringInfo) -> int:
        firing.note(HALF)
        return x

    runner = await loaded(cafe(noting))
    lines, said = written(await runner.send("fire", {"wait": True}))
    assert told(lines, "failed")["error"] == r"ValueError: a firing's note is 'caf\ud83d', which holds half a character"
    [log], more = written(await runner.send("get_log"))
    assert "result" in log and said == more == ""
