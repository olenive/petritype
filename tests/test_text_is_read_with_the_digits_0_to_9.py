"""Wherever the library reads a number, a time of day or an instant from text, its digits
are 0 to 9: a digit of another script, which Python's ``int`` reads too, is refused as any
other character is."""

import datetime
from typing import Any, Callable

import pytest

from petritype import NetOperations, Parameter, Place, Timings
from petritype.core.net_components import NetParams
from petritype.core.serialisation import NetJson, WrittenTimes
from petritype.core.timings import Timing
from petritype.runner.owner import _token_id
from petritype.runner.process import (
    DEFAULT_HEARTBEAT_S, DEFAULT_MAX_LINE_BYTES, HEARTBEAT_ENV, MAX_LINE_ENV, CommandLine,
)
from petritype.runner.translate import NetNames, WireTimes

ARABIC = str.maketrans("0123456789", "".join(chr(0x660 + digit) for digit in range(10)))
FULL_WIDTH = str.maketrans("0123456789", "".join(chr(0xFF10 + digit) for digit in range(10)))
START = 1_797_066_000_000


def due(time: str, offset: str) -> int:
    """When a daily timing is due whose time and offset are read from parameters."""
    timing = Timings.daily_at(Parameter("time"), Parameter("offset"))
    return Timings.standard_due(timing, START, {"time": time, "offset": offset}, "Report")


REFUSED: dict[str, tuple[Callable[[str], Any], str]] = {
    "the time of a daily timing": (lambda text: Timings.daily_at(text, "+00:00"), "08:00"),
    "its time with seconds": (lambda text: Timings.daily_at(text, "+00:00"), "08:00:30"),
    "its offset": (lambda text: Timings.daily_at("08:00", text), "+01:30"),
    "a timing built by hand": (lambda text: Timing(function="daily_at", time=text, utc_offset="+00:00"), "08:00"),
    "a time read from a parameter": (lambda text: due(text, "+00:00"), "08:00"),
    "an offset read from a parameter": (lambda text: due("08:00", text), "-05:00"),
    "an instant of a save": (WrittenTimes.instant, "2026-12-12T09:00:00.000Z"),
    "an instant of a save without milliseconds": (WrittenTimes.instant, "2026-12-12T09:00:00Z"),
}


@pytest.mark.parametrize("script", [ARABIC, FULL_WIDTH], ids=["Arabic", "full width"])
@pytest.mark.parametrize("read, text", REFUSED.values(), ids=REFUSED)
def test_a_digit_of_another_script_is_refused(read, text, script):
    read(text)
    with pytest.raises(ValueError, match="is the text|must be an instant"):
        read(text.translate(script))
    last = max(at for at, character in enumerate(text) if character.isdigit())
    with pytest.raises(ValueError, match="is the text|must be an instant"):
        read(text[:last] + text[last].translate(script) + text[last + 1:])


def test_an_instant_of_a_request_is_refused_as_one_of_a_save_is():
    text = "2026-12-12T09:00:00.000Z"
    assert WireTimes.instant(text, "'to'") == datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
    with pytest.raises(Exception, match="'to' must be an instant"):
        WireTimes.instant(text.translate(ARABIC), "'to'")


def test_a_saved_instant_in_another_script_does_not_load():
    noon = datetime.datetime(2026, 12, 12, 12, tzinfo=datetime.timezone.utc)
    net = NetOperations.build([Place("P", int)], params={"since": noon})
    saved = NetJson.save(net)
    saved["params"]["since"] = saved["params"]["since"].translate(ARABIC)
    with pytest.raises(TypeError, match="since"):
        NetJson.load_into(net, saved)
    assert net.params["since"] == noon
    NetParams.set(net, "since", noon)


def test_a_setting_of_the_runner_in_another_script_is_no_number():
    assert CommandLine.heartbeat_period({HEARTBEAT_ENV: "250"}) == 0.25
    assert CommandLine.heartbeat_period({HEARTBEAT_ENV: "250".translate(ARABIC)}) == DEFAULT_HEARTBEAT_S
    assert CommandLine.max_line_bytes({MAX_LINE_ENV: "250"}) == 250
    assert CommandLine.max_line_bytes({MAX_LINE_ENV: "250".translate(ARABIC)}) == DEFAULT_MAX_LINE_BYTES


def test_an_id_in_another_script_names_no_token_and_no_net():
    assert _token_id("12") == 12 and _token_id("12".translate(ARABIC)) is None
    text = f"net '#7' and net '#{'7'.translate(ARABIC)}'"
    assert NetNames.read_out(text, lambda net_id: (f"net {net_id}", "it")) == text.replace("net '#7'", "net 7")
