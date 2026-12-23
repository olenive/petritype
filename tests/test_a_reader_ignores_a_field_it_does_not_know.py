"""A reader of the protocol reads a field it does not know as if it were absent
(PROTOCOL.md §2; every Python wire type does), and still refuses one that lacks a field the
protocol always sends. A topology's models keep such a field as it came (§5.1), and
read every field they know as without it. A request needs no ``params``: none, or
``null``, is ``{}`` (§3)."""

import pytest

from petritype import ManualTime
from petritype.runner import protocol as wire
from tests.test_a_reader_refuses_a_message_that_lacks_a_field_always_sent import (
    clock, clock_changed, counts, describe, enabled, launched, state, topology, transition_state,
)
from tests.test_runner_owner import NOW, Harness, chain, result


def with_extra(message: dict) -> dict:
    return {**message, "colour": "red"}


def launch_result() -> dict:
    return {"firings": [{"firing": 1, "transition": "Sort", "status": "landed", "produced": []}],
            "marking_stamp": 4, "running": False, "running_stamp": 0}


# Each message a Python reader reads, by kind: a state, a notification and an answer.
MESSAGES = {
    "a state": (wire.State, state),
    "a state's transition": (wire.TransitionState, transition_state),
    "a state's clock": (wire.ClockReading, clock),
    "a clock message": (wire.ClockChanged, clock_changed),
    "the counts": (wire.Counts, counts),
    "an enabled message": (wire.Enabled, enabled),
    "a launched message": (wire.Launched, launched),
    "a fire's answer": (wire.LaunchResult, launch_result),
    "a describe's answer": (wire.Describe, describe),
}


@pytest.mark.parametrize("kind", list(MESSAGES))
def test_a_message_with_a_field_it_does_not_know_is_read_as_without_it(kind):
    model, make = MESSAGES[kind]
    read = model.model_validate(with_extra(make()))
    assert read == model.model_validate(make())
    assert read.wire() == model.model_validate(make()).wire()


def test_a_field_it_does_not_know_deep_inside_a_state_is_read_as_absent():
    plain = state()
    deep = state()
    deep["transitions"]["Sort"] = with_extra(deep["transitions"]["Sort"])
    deep["progress"]["counts"] = with_extra(deep["progress"]["counts"])
    deep["marking"] = {"places": {"In": with_extra({"count": 1, "tokens": [with_extra({"id": "1", "label": "x"})]})}}
    plain["marking"] = {"places": {"In": {"count": 1, "tokens": [{"id": "1", "label": "x"}]}}}
    assert wire.State.model_validate(deep) == wire.State.model_validate(plain)


@pytest.mark.parametrize("kind", list(MESSAGES))
def test_a_message_that_lacks_a_field_always_sent_is_still_refused(kind):
    model, make = MESSAGES[kind]
    message = with_extra(make())
    message.pop("marking_stamp" if "marking_stamp" in message else next(iter(make())))
    with pytest.raises(ValueError, match="always sends"):
        model.model_validate(message)


def test_a_topology_reads_every_field_it_knows_as_without_one_it_does_not_know():
    known = wire.Topology.model_validate(topology())
    read = wire.Topology.model_validate(with_extra(topology()))
    assert read.model_dump(include=set(wire.Topology.model_fields)) == known.model_dump(
        include=set(wire.Topology.model_fields),
    )


def test_a_path_step_reads_a_field_it_does_not_know_as_absent():
    assert wire.PathStep.model_validate({"place": "Depot", "token": "3", "net": "", "colour": "red"}) == (
        wire.PathStep(place="Depot", token="3", net="")
    )


@pytest.mark.parametrize("raw, params", [
    ({"id": "1", "method": "describe"}, {}),
    ({"id": "1", "method": "describe", "params": None}, {}),
    ({"id": "1", "method": "describe", "params": {}, "colour": "red"}, {}),
])
def test_a_request_needs_no_params_and_a_field_it_does_not_know_is_read_as_absent(raw, params):
    assert wire.Requests.parse(raw) == wire.Request("1", "describe", params)


@pytest.mark.asyncio
async def test_the_runner_answers_a_request_with_a_field_it_does_not_know_as_without_it():
    plain, extra = Harness(chain, real_time=ManualTime(NOW)), Harness(chain, real_time=ManualTime(NOW))
    await plain.loaded("chain")
    await extra.loaded("chain")
    asked = await plain.send("get_state", {"token_limit": 1})
    told = await extra.send("get_state", raw={"id": "2", "method": "get_state", "params": {"token_limit": 1, "colour": "red"},
                                              "colour": "red"})
    assert result(told) == result(asked)
