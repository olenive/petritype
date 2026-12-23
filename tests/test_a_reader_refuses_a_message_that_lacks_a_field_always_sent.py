"""A reader refuses a message that lacks a field the protocol always sends, naming the
field. A field the protocol marks optional is read as absent, and one it sends as ``null`` is read as
that. ``petritype.runner.protocol`` is where Python reads a topology, a state, an
``enabled`` message and the answer to a ``fire`` into its own types."""

import pytest
from pydantic import ValidationError

from petritype.runner import protocol as wire


def transition() -> dict:
    return {"name": "Sort", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
            "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": False}


def topology() -> dict:
    return {"places": [], "transitions": [transition()], "arcs": [], "tie_break": "first_declared"}


def subnet_place() -> dict:
    return {"name": "Hangar", "type_name": "", "subnet": True, "ports": [], "stepping": "inner_first"}


def counts() -> dict:
    return {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}


def transition_state() -> dict:
    return {"switched_on": True, "enabled": True, "enabling_degree": 1, "waiting_for_free_token": False,
            "firable": True, "waiting_for_thread": False, "reserved": [], "in_flight": [], "between_tries": [],
            "counts": counts(), "priority": 0.0}


def entry() -> dict:
    return {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False}


def thread_limit() -> dict:
    return {"limit": 4, "in_use": [[1, 2], [10, 3]]}


def firing() -> dict:
    return {"firing": 7, "transition": "Sort"}


def launch_result() -> dict:
    return {"firings": [firing()], "marking_stamp": 4, "running": False, "running_stamp": 0}


def progress() -> dict:
    return {"counts": counts(), "last_landed": None, "last_progress_at": None}


def clock() -> dict:
    return {"kind": "simulated", "now": "2026-12-12T09:00:00.000Z", "rate": 0}


def clock_changed() -> dict:
    return {"now": "2026-12-12T09:00:00.000Z", "rate": 60, "marking_stamp": 4, "running": False, "running_stamp": 0}


def state() -> dict:
    return {"protocol_version": 4, "runtime": "rust", "net": "parcels", "generation": 1, "marking_stamp": 4,
            "running": False, "running_stamp": 0, "clock": clock(), "topology": topology(), "transitions": {"Sort": transition_state()},
            "marking": {"places": {}}, "progress": progress(), "abandoned": [], "threads": thread_limit()}


def describe() -> dict:
    return {"protocol_version": 4, "runtime": "rust", "runtime_version": "0.4.0",
            "nets": [{"name": "parcels", "params": []}]}


def enabled() -> dict:
    return {"marking_stamp": 4, "running": False, "running_stamp": 0, "transitions": {"Sort": entry()}}


def abandoned() -> dict:
    return {"firing": 1, "transition": "Sort", "kind": "timed_out", "launched_at": "2026-12-08T10:00:00.000Z"}


def launched() -> dict:
    return {"firing": 1, "transition": "Sort", "launched_at": "2026-12-08T10:00:00.000Z",
            "tokens": [{"arc": "parcel", "place": "In", "id": "1", "does": "take"}], "marking_stamp": 4,
            "running": False, "running_stamp": 0}


def reserved() -> dict:
    return {"firing": 1, "transition": "Sort", "reserved_at": "2026-12-08T10:00:00.000Z",
            "tokens": [{"arc": "parcel", "place": "In", "id": "1", "does": "take"}], "marking_stamp": 4,
            "running": False, "running_stamp": 0}


def in_flight() -> dict:
    return {"firing": 7, "launched_at": "2026-12-08T10:00:00.000Z", "tokens": [firing_token()]}


def firing_reserved() -> dict:
    return {"firing": 7, "reserved_at": "2026-12-08T10:00:00.000Z", "tokens": [firing_token()]}


def firing_token() -> dict:
    return {"arc": "parcel", "place": "Receiving", "does": "take", "id": "4", "label": "4"}


def held_by() -> dict:
    return {"firing": 7, "transition": "Sort"}


def held() -> dict:
    return {"held_by": [held_by()], "places": [{"place": "In", "coming": 1}], "marking_stamp": 4, "running": False, "running_stamp": 0}


def outranked_by() -> dict:
    return {"transition": "Dismiss", "priority": 1.0}


def heartbeat() -> dict:
    return {"marking_stamp": 4, "running": True, "running_stamp": 1, "reserved": 0, "in_flight": 0, "between_tries": 0, "abandoned": 0}


def thread_unavailable() -> dict:
    return {"error_type": "ThreadUnavailableError", "message": "no thread could be had", "firing": 7,
            "transition": "Sort", "marking_stamp": 4, "running": False, "running_stamp": 2}


def longest() -> dict:
    return {"firing": 7, "transition": "Sort", "launched_at": "2026-12-08T10:00:00.000Z"}


# What an answer about a net's marking carries beside its own fields.
ANSWERED = {"marking_stamp": 4, "running": False, "running_stamp": 2}

# Each message a reader reads, and the fields the protocol always sends in it.
ALWAYS_SENT = {
    "a topology's transition": (
        wire.TopologyTransition, transition, ["name", "runs", "waits_for_launch", "real_time_limit",
                                              "auto_concurrency", "per_thread", "priority", "tries",
                                              "switched_off_when_failed"],
    ),
    "a topology": (wire.Topology, topology, ["places", "transitions", "arcs", "tie_break"]),
    "a subnet place": (wire.TopologySubnetPlace, subnet_place, ["name", "type_name", "subnet", "ports", "stepping"]),
    "a state's transition": (
        wire.TransitionState, transition_state, ["switched_on", "enabled", "enabling_degree",
                                                 "waiting_for_free_token", "firable", "waiting_for_thread",
                                                 "reserved", "in_flight", "between_tries", "counts"],
    ),
    "an enabled entry": (wire.EnablingEntry, entry, ["enabling_degree", "waiting_for_free_token", "firable",
                                                     "waiting_for_thread"]),
    "a thread limit": (wire.ThreadLimit, thread_limit, ["limit", "in_use"]),
    "a firing in an answer": (wire.FiringEntry, firing, ["firing", "transition"]),
    "a fire's answer": (wire.LaunchResult, launch_result, ["firings", "marking_stamp", "running", "running_stamp"]),
    "a press's answer": (
        wire.PressResult, lambda: {"status": "pressed", **ANSWERED}, ["status", "marking_stamp", "running", "running_stamp"],
    ),
    "a page of a place": (
        wire.PlaceTokens,
        lambda: {"place": "In", "count": 0, "offset": 0, "limit": 200, "tokens": [], "has_more": False, **ANSWERED},
        ["place", "marking_stamp", "running", "running_stamp", "count", "offset", "limit", "tokens", "has_more"],
    ),
    "a token's value": (
        wire.TokenValue,
        lambda: {"id": "1", "place": "In", "type_name": "int", "kind": "json", "value": 7, **ANSWERED},
        ["id", "place", "type_name", "kind", "marking_stamp", "running", "running_stamp"],
    ),
    "a query's answer": (
        wire.QueryResult, lambda: {"count": 0, "matches": [], **ANSWERED},
        ["marking_stamp", "running", "running_stamp", "count", "matches"],
    ),
    "a distinct's answer": (
        wire.DistinctResult, lambda: {"key": "zone", "values": [], **ANSWERED},
        ["marking_stamp", "running", "running_stamp", "key", "values"],
    ),
    "a net a token carries": (
        wire.NestedNet, lambda: {"name": "cabin", "nested_id": "3", "path": [], "marking_stamp": 4, "count": 0},
        ["name", "nested_id", "path", "marking_stamp", "count"],
    ),
    "a subnet place's subnet": (
        wire.SubnetEntry, lambda: {"nested_id": "5", "path": [{"place": "Cellar"}], "marking_stamp": 4, "count": 0},
        ["nested_id", "path", "marking_stamp", "count"],
    ),
    "an enabled message": (wire.Enabled, enabled, ["marking_stamp", "running", "running_stamp", "transitions"]),
    "a progress": (wire.Progress, progress, ["counts", "last_landed", "last_progress_at"]),
    "a state": (
        wire.State, state, ["protocol_version", "runtime", "net", "generation", "marking_stamp", "running", "running_stamp",
                            "clock", "topology", "transitions", "marking", "progress", "abandoned", "threads"],
    ),
    "a state's clock": (wire.ClockReading, clock, ["kind", "now"]),
    "a clock message": (wire.ClockChanged, clock_changed, ["now", "rate", "marking_stamp", "running", "running_stamp"]),
    "a describe": (wire.Describe, describe, ["protocol_version", "runtime", "runtime_version", "nets"]),
    "an abandoned function": (wire.AbandonedFiring, abandoned, ["firing", "transition", "kind", "launched_at"]),
    "a firing in flight": (wire.FiringInFlight, in_flight, ["firing", "launched_at", "tokens"]),
    "a firing reserved": (wire.FiringReserved, firing_reserved, ["firing", "reserved_at", "tokens"]),
    "a reserved message": (
        wire.Reserved, reserved, ["firing", "transition", "reserved_at", "tokens", "marking_stamp", "running", "running_stamp"],
    ),
    "a launched message": (
        wire.Launched, launched, ["firing", "transition", "launched_at", "marking_stamp", "running", "running_stamp"],
    ),
    "a token a firing holds": (wire.FiringToken, firing_token, ["arc", "place", "does", "id", "label"]),
    "a firing that holds a token or a net": (wire.HeldBy, held_by, ["firing", "transition"]),
    "a held message": (wire.Held, held, ["held_by", "marking_stamp", "running", "running_stamp"]),
    "a place of a held message": (wire.HeldPlace, lambda: {"place": "In", "coming": 1}, ["place", "coming"]),
    "what outranks": (wire.OutrankedBy, outranked_by, ["transition", "priority"]),
    "a heartbeat": (
        wire.Heartbeat, heartbeat, ["marking_stamp", "running", "running_stamp", "reserved", "in_flight", "between_tries", "abandoned"],
    ),
    "a due try that got no thread": (
        wire.ThreadUnavailable, thread_unavailable, ["error_type", "message", "firing", "transition",
                                                     "marking_stamp", "running", "running_stamp"],
    ),
    "the firing a heartbeat names": (wire.Longest, longest, ["firing", "transition", "launched_at"]),
}

CASES = [(what, field) for what, (_model, _make, fields) in ALWAYS_SENT.items() for field in fields]


def lacking(message: dict, field: str) -> dict:
    return {name: value for name, value in message.items() if name != field}


@pytest.mark.parametrize("what", ALWAYS_SENT)
def test_a_message_with_every_field_is_read(what):
    model, make, _fields = ALWAYS_SENT[what]
    assert model.model_validate(make()).wire() == make()


@pytest.mark.parametrize("what, field", CASES, ids=[f"{what}: {field}" for what, field in CASES])
def test_a_message_without_a_field_always_sent_is_refused_naming_it(what, field):
    model, make, _fields = ALWAYS_SENT[what]
    with pytest.raises(ValidationError) as refused:
        model.model_validate(lacking(make(), field))
    assert f"{model.__name__} lacks '{field}', which version 4 of the protocol always sends" in str(refused.value)


def test_each_field_missing_is_named():
    with pytest.raises(ValidationError, match="TopologyTransition lacks 'runs', 'priority', which version 4"):
        wire.TopologyTransition.model_validate(lacking(lacking(transition(), "runs"), "priority"))


@pytest.mark.parametrize("field", ["priority", "per_thread", "runs"])
def test_a_topology_whose_transition_lacks_one_is_refused_where_it_lies(field):
    message = topology()
    message["transitions"] = [lacking(transition(), field)]
    with pytest.raises(ValidationError) as refused:
        wire.Topology.model_validate(message)
    said = str(refused.value)
    assert "transitions.0" in said and f"TopologyTransition lacks '{field}'" in said


def test_a_subnet_place_without_subnet_is_refused_in_a_topology():
    message = {**topology(), "places": [lacking(subnet_place(), "subnet")]}
    with pytest.raises(ValidationError, match="TopologySubnetPlace lacks 'subnet'"):
        wire.Topology.model_validate(message)


@pytest.mark.parametrize("field", ["enabling_degree", "waiting_for_free_token", "firable", "waiting_for_thread"])
def test_a_state_and_an_enabled_message_whose_transition_lacks_one_are_refused(field):
    message = state()
    message["transitions"]["Sort"] = lacking(transition_state(), field)
    with pytest.raises(ValidationError, match=f"TransitionState lacks '{field}'"):
        wire.State.model_validate(message)
    told = enabled()
    told["transitions"]["Sort"] = lacking(entry(), field)
    with pytest.raises(ValidationError, match=f"EnablingEntry lacks '{field}'"):
        wire.Enabled.model_validate(told)


def test_a_net_description_without_its_params_is_refused():
    message = describe()
    message["nets"] = [{"name": "parcels"}]
    with pytest.raises(ValidationError, match="NetDescription lacks 'params'"):
        wire.Describe.model_validate(message)


# Fields the protocol marks optional: a message without them is read, and they are absent.
OPTIONAL = [
    (wire.TransitionState, transition_state, "priority"),
    (wire.Topology, topology, "selector"),
    (wire.Topology, topology, "groups"),
    (wire.Topology, topology, "exposed"),
    (wire.TopologyTransition, transition, "group"),
    (wire.TopologyTransition, transition, "guard"),
    (wire.TopologyTransition, transition, "detail"),
    (wire.TopologyTransition, lambda: {**transition(), "tries": 2,
                                       "wait_between_tries": {"function": "doubling", "length": 1.0}},
     "wait_between_tries"),
    (wire.FiringInFlight, lambda: {**in_flight(), "try_number": 2}, "try_number"),
    (wire.HeldBy, lambda: {**held_by(), "between_tries": True}, "between_tries"),
    (wire.Heartbeat, lambda: {**heartbeat(), "longest": longest()}, "longest"),
    (wire.ThreadUnavailable, lambda: {**thread_unavailable(), "path": [{"place": "Hold"}], "nested_id": "3"}, "path"),
    (wire.ThreadUnavailable, lambda: {**thread_unavailable(), "path": [{"place": "Hold"}], "nested_id": "3"},
     "nested_id"),
    (wire.Longest, lambda: {**longest(), "path": [{"place": "Hold"}], "nested_id": "3"}, "path"),
    (wire.Longest, lambda: {**longest(), "path": [{"place": "Hold"}], "nested_id": "3"}, "nested_id"),
    (wire.Enabled, enabled, "threads"),
    (wire.ClockReading, lambda: {"kind": "real", "now": "2026-12-12T09:00:00.000Z"}, "rate"),
    (wire.FiringEntry, lambda: {**firing(), "status": "failed", "kind": "transition_function", "error": "boom"}, "status"),
    (wire.FiringEntry, lambda: {**firing(), "status": "landed", "produced": []}, "produced"),
    (wire.FiringEntry, lambda: {**firing(), "path": [], "nested_id": "3"}, "nested_id"),
    (wire.AbandonedFiring, lambda: {**abandoned(), "generation": 1}, "generation"),
    (wire.TransitionState, lambda: {**transition_state(), "outranked_by": outranked_by()}, "outranked_by"),
    (wire.TransitionState, lambda: {**transition_state(), "enabling_failed": True}, "enabling_failed"),
    (wire.TransitionState, lambda: {**transition_state(), "priority_failed": True}, "priority_failed"),
    (wire.EnablingEntry, lambda: {**entry(), "outranked_by": outranked_by()}, "outranked_by"),
    (wire.EnablingEntry, lambda: {**entry(), "enabling_failed": True}, "enabling_failed"),
    (wire.EnablingEntry, lambda: {**entry(), "priority_failed": True}, "priority_failed"),
    (wire.OutrankedBy, lambda: {**outranked_by(), "firing": 7}, "firing"),
    (wire.Token, lambda: {"id": "4", "label": "4", "held_by": [held_by(), {**held_by(), "nested_id": "3"}]},
     "held_by"),
    (wire.FiringToken, lambda: {**firing_token(), "held_by": [held_by()]}, "held_by"),
    (wire.HeldBy, lambda: {**held_by(), "nested_id": "3"}, "nested_id"),
    (wire.State, lambda: {**state(), "held_by": [held_by()]}, "held_by"),
    (wire.Failed, lambda: {"firing": 1, "transition": "Sort", "kind": "timed_out", "error": "late", "put_back": [],
                           "abandoned": True, "marking_stamp": 4, "running": False, "running_stamp": 0}, "abandoned"),
    (wire.Added, lambda: {"place": "Hold", "id": "2", "label": "8", "firing": 1, "marking_stamp": 4,
                          "running": False, "running_stamp": 0}, "firing"),
    (wire.Removed, lambda: {"place": "Hold", "id": "1", "firing": 1, "marking_stamp": 4, "running": False, "running_stamp": 0},
     "firing"),
    (wire.FunctionReturned, lambda: {"firing": 1, "transition": "Sort", "generation": 1, "marking_stamp": 4,
                                     "running": False, "running_stamp": 0}, "generation"),
    (wire.FunctionReturned, lambda: {"firing": 1, "transition": "Sort", "subnet_marking_stamps": {"Cellar": 3},
                                     "marking_stamp": 4, "running": False, "running_stamp": 0}, "subnet_marking_stamps"),
    (wire.FunctionReturned, lambda: {"firing": 1, "transition": "Sort", "error": "ValueError: cracked",
                                     "marking_stamp": 4, "running": False, "running_stamp": 0}, "error"),
    (wire.Held, held, "places"),
    (wire.PressResult, lambda: {"status": "pressed", "firings": [firing()], "marking_stamp": 4, "running": False, "running_stamp": 0}, "firings"),
    (wire.PressResult, lambda: {"status": "pressed", "firings": [], "reserved": [firing()], "marking_stamp": 4,
                                "running": False, "running_stamp": 0}, "reserved"),
    (wire.LaunchResult, lambda: {**launch_result(), "reserved": [firing()]}, "reserved"),
    (wire.Launched, launched, "tokens"),
    (wire.Launched, lambda: {**launched(), "launch_value": 3}, "launch_value"),
]


@pytest.mark.parametrize("model, make, field", OPTIONAL, ids=[f"{model.__name__}: {field}" for model, _make, field in OPTIONAL])
def test_a_field_the_protocol_marks_optional_is_read_as_absent(model, make, field):
    read = model.model_validate(lacking(make(), field))
    assert getattr(read, field) is None and field not in read.wire()


def test_a_field_sent_as_null_is_read_as_null_and_written_back():
    read = wire.Progress.model_validate(progress())
    assert (read.last_landed, read.last_progress_at) == (None, None)
    assert read.wire() == progress()


def test_any_other_error_is_worded_as_before():
    with pytest.raises(ValidationError) as refused:
        wire.EnablingEntry.model_validate({**entry(), "firable": "perhaps"})
    assert "always sends" not in str(refused.value) and "firable" in str(refused.value)


def test_what_else_is_wrong_is_said_beside_a_field_missing():
    with pytest.raises(ValidationError) as refused:
        wire.EnablingEntry.model_validate({"enabling_degree": "many", "firable": True})
    said = str(refused.value)
    assert ("EnablingEntry lacks 'waiting_for_free_token', 'waiting_for_thread', which version 4 of the protocol "
            "always sends") in said
    assert "; and enabling_degree: Input should be a valid integer" in said


def test_a_transition_of_version_3_with_inline_and_no_runs_is_refused_naming_runs():
    version_3 = {**lacking(transition(), "runs"), "inline": False}
    with pytest.raises(ValidationError, match="TopologyTransition lacks 'runs', which version 4 of the protocol"):
        wire.TopologyTransition.model_validate(version_3)


@pytest.mark.parametrize("runs", ["thread", "inline", "async"])
def test_runs_is_one_of_three_words(runs):
    assert wire.TopologyTransition.model_validate({**transition(), "runs": runs}).runs == runs
    with pytest.raises(ValidationError, match="runs"):
        wire.TopologyTransition.model_validate({**transition(), "runs": runs.upper()})
