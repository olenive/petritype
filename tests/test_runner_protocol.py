"""``petritype.runner``'s wire shapes, registry and translation, without an owner."""

import types
from typing import Annotated, Optional, get_args

import pytest
from pydantic import BaseModel, ValidationError

from petritype import petri_net
from petritype.core import events as core_events
from petritype.core.firings import FailureKind
from petritype.core.serialisation import JsonForm
from petritype.runner import protocol as wire
from petritype.runner.protocol import ErrorCode, Lines, Malformed, ProtocolError, Request, Requests
from petritype.runner.registry import NetEntries, ParamSpec, Registry
from petritype.runner.translate import Fills, Labels, Serializable


# --- wire shapes ---------------------------------------------------------------------------


def test_optional_fields_are_omitted_never_null():
    assert wire.Token(id="1", label="x").wire() == {"id": "1", "label": "x"}
    assert wire.Token(id="1", label="x", fill=None).wire() == {"id": "1", "label": "x"}
    assert wire.Arc(name="p", place="P", transition="T", direction="out", port=None, count=1).wire() == {
        "name": "p", "place": "P", "transition": "T", "direction": "out", "count": 1,
    }


def test_an_output_arc_declares_no_slot_and_one_read_from_an_older_writer_is_kept_as_it_came():
    assert "slot" not in wire.Arc.model_fields
    read = wire.Arc.model_validate(
        {"name": "p", "place": "P", "transition": "T", "direction": "out", "count": 1, "slot": 1},
    )
    assert read.wire()["slot"] == 1


def test_fields_the_protocol_sends_as_null_are_kept_when_given():
    progress = wire.Progress(counts=wire.Counts(reserved=0, launched=0, landed=0, failed=0), last_landed=None, last_progress_at=None)
    assert progress.wire() == {
        "counts": {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}, "last_landed": None, "last_progress_at": None,
    }


def test_a_param_default_of_none_is_json_null_and_no_default_is_absent():
    with_none = wire.ParamDescription(name="p", type_name="int | None", required=False, default=None)
    assert with_none.wire() == {"name": "p", "type_name": "int | None", "required": False, "default": None}
    without = wire.ParamDescription(name="p", type_name="int", required=True)
    assert without.wire() == {"name": "p", "type_name": "int", "required": True}


def test_notification_lines_carry_running_and_the_stamps_last():
    line = wire.Switched(transition="T", switched_on=False, marking_stamp=4, running=True, running_stamp=1).line()
    assert line == {"method": "switched", "params": {
        "transition": "T", "switched_on": False, "marking_stamp": 4, "running": True, "running_stamp": 1,
    }}
    assert list(line["params"])[-3:] == ["marking_stamp", "running", "running_stamp"]
    assert wire.Switched.moves_stamp and not wire.Enabled.moves_stamp


def test_a_notification_carries_its_nets_marking_stamp_and_one_that_says_marking_version_is_refused():
    """A net's count of its changes is its ``marking_stamp`` (§4), and a reader of
    version 4 refuses a line that gives it the name version 3 did."""
    line = wire.Switched(transition="T", switched_on=False, marking_stamp=4, running=True, running_stamp=1).line()
    assert list(line["params"]) == ["transition", "switched_on", "marking_stamp", "running", "running_stamp"]
    assert wire.Switched.model_validate(line["params"]).line() == line
    of_version_3 = {**line["params"], "marking_version": 4}
    del of_version_3["marking_stamp"]
    with pytest.raises(ValidationError, match="Switched lacks 'marking_stamp', which version 4"):
        wire.Switched.model_validate(of_version_3)


def test_envelopes():
    assert Lines.result("7", {"a": 1}) == {"id": "7", "result": {"a": 1}}
    assert Lines.error("7", ErrorCode.UNKNOWN_PLACE, "no") == {
        "id": "7", "error": {"message": "no", "code": "unknown_place"},
    }
    assert Lines.error("7", ErrorCode.KEY_FAILED, "no", {"key": "k"}) == {
        "id": "7", "error": {"message": "no", "code": "key_failed", "data": {"key": "k"}},
    }


def test_a_key_that_failed_is_told_with_the_data_of_its_answer_in_the_order_written():
    """``key_failed`` (§7.2, §13.1) and a stop for a key carry the ``data`` the error
    ``key_failed`` carries, their members in the order the protocol writes them; the
    notification moves no stamp, and a reader reads both back."""
    data = {"key": "crates", "place": "Bays", "token": "1", "path": [{"place": "Yards", "token": "1"}],
            "nested_id": "4"}
    told = wire.KeyFailed(data=data, error_type="KeyFailedError", message="no", marking_stamp=3, running=False, running_stamp=0).line()
    assert told == {"method": "key_failed", "params": {
        "data": data, "error_type": "KeyFailedError", "message": "no", "marking_stamp": 3, "running": False, "running_stamp": 0,
    }}
    assert list(told["params"]) == ["data", "error_type", "message", "marking_stamp", "running", "running_stamp"]
    assert not wire.KeyFailed.moves_stamp
    assert wire.KeyFailed.model_validate(told["params"]).line() == told
    stopped = wire.ExecutionStopped(
        reason="key_failed", error_type="KeyFailedError", message="no", data=data, marking_stamp=3, running=False, running_stamp=0,
    ).line()
    assert list(stopped["params"]) == ["reason", "error_type", "message", "data", "marking_stamp", "running", "running_stamp"]
    assert wire.ExecutionStopped.model_validate(stopped["params"]).line() == stopped
    with pytest.raises(ValueError, match="'data'"):
        wire.KeyFailed.model_validate({"error_type": "KeyFailedError", "message": "no", "marking_stamp": 3,
                                       "running": False, "running_stamp": 0})


def test_the_error_codes_are_the_closed_set():
    assert {str(code) for code in ErrorCode} == {
        "unknown_method", "invalid_params", "not_loaded", "unknown_net", "load_failed",
        "unknown_place", "unknown_transition", "unknown_token", "unknown_control", "not_serializable",
        "invalid_token", "quantitative_place", "encapsulated_net", "held_by_firing", "place_full", "below_minimum",
        "within_tolerance", "amount_being_read", "function_still_running", "net_held", "not_enabled", "outranked",
        "tokens_being_read", "carrier_busy", "waiting_for_thread", "thread_unavailable", "no_spawner",
        "wait_would_block", "not_reserved",
        "clock_not_simulated", "due_first", "not_due", "net_function_failed", "key_failed", "unsupported",
        "internal", "overtaken",
    }


FAILURE_KINDS = (
    "transition_function", "placement_function", "net_function", "token_copy", "parameter_copy", "result",
    "timed_out", "deadline_passed", "cancelled",
)


@pytest.mark.parametrize("copied", ["token_copy", "parameter_copy"])
def test_the_failure_kinds_are_the_closed_set_the_two_libraries_tell(copied: str):
    """A ``failed`` and a firing's end in an answer read the kinds a firing of either
    library fails with (§7.1), ``token_copy`` and ``parameter_copy`` among them, the
    second told by a Rust net alone, and no other; the library's own kinds are the same."""
    for kinds in (
        get_args(FailureKind), get_args(core_events.Failed.__annotations__["kind"]),
        get_args(wire.Failed.model_fields["kind"].annotation),
        get_args(get_args(wire.FiringEntry.model_fields["kind"].annotation)[0]),
    ):
        assert kinds == FAILURE_KINDS
    failed = {"firing": 1, "transition": "Charge", "error": "RuntimeError: no copy", "put_back": [],
              "marking_stamp": 4, "running": False, "running_stamp": 0}
    read = wire.Failed.model_validate({**failed, "kind": copied})
    assert read.kind == copied and Lines.notification(read)["params"]["kind"] == copied, "read and written back"
    entry = {"firing": 1, "transition": "Charge", "status": "failed", "error": "RuntimeError: no copy"}
    assert wire.FiringEntry.model_validate({**entry, "kind": copied}).kind == copied
    with pytest.raises(ValidationError):
        wire.Failed.model_validate({**failed, "kind": "copy"})


def test_request_parsing():
    assert Requests.parse({"id": "1", "method": "step"}) == Request("1", "step", {})
    assert Requests.parse({"id": "1", "method": "step", "params": None}) == Request("1", "step", {})
    assert Requests.parse({"id": "1", "method": "step", "params": 3}) == Request("1", "step", 3)
    assert Requests.parse([1]) == Malformed("", "a request must be a JSON object")
    assert Requests.parse({"id": 1, "method": "step"}).id == ""
    assert Requests.parse({"id": "9"}) == Malformed("9", 'a request needs a string "method"')


# --- registry ------------------------------------------------------------------------------


def test_from_modules_collects_decorated_factories_once():
    @petri_net(name="alpha", mode="cron", schedule="0 9 * * *")
    def alpha(when: object = object()):
        """First line.

        Rest."""

    @petri_net(name="beta", description="The beta net")
    def beta(limit: int | None = None, **extra):
        pass

    def plain():
        pass

    first = types.ModuleType("first")
    first.alpha, first.plain = alpha, plain
    second = types.ModuleType("second")
    second.beta, second.alpha_again = beta, alpha  # re-exported: counted once
    registry = Registry.from_modules([first, second])
    assert list(registry.entries) == ["alpha", "beta"]
    described = registry.describe().wire()
    assert described["protocol_version"] == 4 and described["runtime"] == "python"
    assert described["nets"] == [
        {"name": "alpha", "description": "First line.", "mode": "cron", "schedule": "0 9 * * *",
         # A default with no JSON form is not sent.
         "params": [{"name": "when", "type_name": "object", "required": False}]},
        {"name": "beta", "description": "The beta net", "mode": "manual",
         "params": [{"name": "limit", "type_name": "int | None", "required": False, "default": None}]},
    ]
    # **extra lets names through that the signature does not declare.
    assert NetEntries.bind(registry.get("beta"), {"limit": 3, "other": "x"}) == {"limit": 3, "other": "x"}


def test_two_factories_with_one_name_are_an_error():
    @petri_net(name="same")
    def one():
        pass

    @petri_net(name="same")
    def two():
        pass

    module = types.ModuleType("m")
    module.one, module.two = one, two
    with pytest.raises(ValueError, match="same"):
        Registry.from_modules([module])


def test_bind_validates_against_annotations():
    class Config(BaseModel):
        size: int

    def factory(config: Config, scale: float = 1.0):
        pass

    entry = NetEntries.from_factory(factory)
    bound = NetEntries.bind(entry, {"config": {"size": 2}, "scale": 3})
    assert bound == {"config": Config(size=2), "scale": 3.0}
    with pytest.raises(ProtocolError) as raised:
        NetEntries.bind(entry, {"config": {"size": "big"}})
    assert raised.value.code is ErrorCode.INVALID_PARAMS
    with pytest.raises(ProtocolError):
        NetEntries.bind(entry, {})


def test_adapter_handles_unhashable_annotation():
    unhashable = Annotated[int, {"meta": "unhashable"}]
    spec = ParamSpec(name="x", type_name="int", required=True, annotation=unhashable)
    adapter = NetEntries.adapter(spec)
    assert adapter is not None
    assert adapter.validate_python(5) == 5


# --- translation ---------------------------------------------------------------------------


def test_label_cut_boundaries():
    assert Labels.cut("a" * 1000) == "a" * 1000
    cut = Labels.cut("a" * 1001)
    assert len(cut) == 1000 and cut == "a" * 997 + "..."


def test_fills():
    class Tok:
        def __init__(self, fill):
            self.fill = fill

    assert Fills.of(Tok("RED")) == "#ef4444"
    assert Fills.of(Tok("#abcdef")) == "#abcdef"
    assert Fills.of(Tok("mauve")) is None
    assert Fills.of(Tok(None)) is None
    assert Fills.of(3) is None


def test_serializable_and_decode():
    class Model(BaseModel):
        a: int

    class Arbitrary(BaseModel):
        model_config = {"arbitrary_types_allowed": True}
        thing: types.SimpleNamespace

    assert Serializable.place_type(Model) and Serializable.place_type(str)
    assert not Serializable.place_type(Arbitrary)
    assert not Serializable.place_type(list[int])
    assert Serializable.decode(Model, {"a": 1}) == Model(a=1)
    assert Serializable.decode(float, 2) == 2.0
    assert Serializable.decode(bool, False) is False
    for place_type, payload in [(bool, "false"), (int, True), (int, 1.5), (str, None), (int, "x")]:
        with pytest.raises(ValueError):
            Serializable.decode(place_type, payload)


def test_a_subclass_of_a_scalar_has_its_scalars_json_form():
    """``class Colour(str)``: serializable, decoded by its own constructor from its
    scalar's JSON type only, encoded as the plain scalar (the traffic light's light)."""
    from petritype.core.serialisation import JsonForm

    class Colour(str):
        def __new__(cls, value):
            if value not in ("red", "green"):
                raise ValueError(f"no colour {value!r}")
            return super().__new__(cls, value)

    class Count(int):
        pass

    assert Serializable.place_type(Colour) and Serializable.place_type(Count)
    red = Serializable.decode(Colour, "red")
    assert type(red) is Colour and red == "red"
    assert JsonForm.encode(red) == "red" and type(JsonForm.encode(red)) is str
    assert type(Serializable.decode(Count, 3)) is Count
    for place_type, payload in [(Colour, 7), (Colour, "purple"), (Colour, None), (Count, "3"), (Count, True)]:
        with pytest.raises(ValueError):
            Serializable.decode(place_type, payload)


def test_json_form_encode_of_scalars_and_their_subclasses():
    """Each JSON scalar encodes as itself, a non-finite float is refused, and a
    subclass of ``int`` encodes as a plain ``int`` (a subclass of ``str``: see
    ``test_a_subclass_of_a_scalar_has_its_scalars_json_form``)."""
    class Score(int):
        pass

    assert JsonForm.encode(True) is True
    assert JsonForm.encode(False) is False
    assert type(JsonForm.encode(42)) is int and JsonForm.encode(42) == 42
    assert type(JsonForm.encode("abc")) is str and JsonForm.encode("abc") == "abc"
    assert type(JsonForm.encode(3.25)) is float and JsonForm.encode(3.25) == 3.25

    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            JsonForm.encode(bad)

    encoded_score = JsonForm.encode(Score(7))
    assert type(encoded_score) is int and encoded_score == 7


class Reading(BaseModel):
    sensor: str
    value: float
    note: Optional[str] = None


class Batch(BaseModel):
    readings: list[Reading]
    limits: dict[str, float] = {}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_a_model_that_holds_a_float_json_cannot_write_has_no_json_form(bad):
    """Written out, the field would be spelt ``null``, which says something else and
    does not load back; a bare float that is one is refused the same way."""
    with pytest.raises(ValueError, match="value"):
        JsonForm.encode(Reading(sensor="b", value=bad))
    with pytest.raises(ValueError, match=r"readings\[1\]\.value"):
        JsonForm.encode(Batch(readings=[Reading(sensor="a", value=1.0), Reading(sensor="b", value=bad)]))
    with pytest.raises(ValueError, match="limits.high"):
        JsonForm.encode(Batch(readings=[], limits={"low": 0.0, "high": bad}))


def test_a_model_with_an_empty_optional_field_keeps_its_json_form():
    assert JsonForm.encode(Reading(sensor="a", value=1.5)) == {"sensor": "a", "value": 1.5, "note": None}
    assert JsonForm.encode(Batch(readings=[Reading(sensor="a", value=1.5)])) == {
        "readings": [{"sensor": "a", "value": 1.5, "note": None}], "limits": {},
    }


@pytest.mark.parametrize("bad, spelt", [(float("nan"), "nan"), (float("inf"), "inf"), (float("-inf"), "-inf")])
def test_the_label_of_a_model_that_holds_such_a_float_is_its_repr(bad, spelt):
    """The JSON dump writes the field as ``null``, which reads as a value that is
    missing, so the label is the ``repr``, which writes the float."""
    reading = Reading(sensor="b", value=bad)
    assert Labels.of(reading) == repr(reading) == f"Reading(sensor='b', value={spelt}, note=None)"
    batch = Batch(readings=[Reading(sensor="a", value=1.0), reading])
    assert Labels.of(batch) == repr(batch) and f"value={spelt}" in Labels.of(batch)


def test_the_label_of_any_other_model_is_its_json_dump_an_empty_field_included():
    assert Labels.of(Reading(sensor="a", value=1.5)) == '{"sensor":"a","value":1.5,"note":null}'
    assert Labels.of(Reading(sensor="a", value=1.5, note="ok")) == '{"sensor":"a","value":1.5,"note":"ok"}'
