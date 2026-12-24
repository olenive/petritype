"""``python -m petritype.runner``: the process layer, end to end over pipes, and its
pure pieces in process.

The process tests spawn the runner with a 100 ms heartbeat and read its stdout
on a thread, line by line, waiting for an expected line with a generous timeout
rather than sleeping. The nets are in ``tests/runner_nets``, which is put
on the child's ``PYTHONPATH``, and the repository root goes there too, for a
conformance net of ``tests/protocol_nets``.
"""

import asyncio
import gc
import io
import itertools
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import tracemalloc
import warnings
from pathlib import Path

import pytest

from petritype import Arcs, Net, NetOperations, Place, Transition, petri_net
from petritype.runner import protocol as wire
from petritype.runner.owner import Beat, Owner
from petritype.runner.process import (
    Arguments,
    CommandLine,
    DEFAULT_HEARTBEAT_S,
    DEFAULT_MAX_LINE_BYTES,
    Frames,
    Gauges,
    Process,
    ProtocolStream,
    Reading,
    TooLong,
    UsageError,
)
from petritype.runner.protocol import Malformed, Request
from petritype.runner.registry import Registry

NETS = Path(__file__).parent / "runner_nets"
ROOT = Path(__file__).resolve().parent.parent  # for the conformance nets, ``tests.protocol_nets``
TIMEOUT = 30.0


# --- the process, over pipes ---------------------------------------------------------------


def child_env(heartbeat_ms: int = 100, **settings: str) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(NETS), str(ROOT), env.get("PYTHONPATH")]))
    env["PETRITYPE_RUNNER_HEARTBEAT_MS"] = str(heartbeat_ms)
    env["PYTHONUNBUFFERED"] = "1"
    env.update(settings)
    return env


class Runner:
    """A runner subprocess. Every stdout line is kept raw (to prove it is JSON)
    and decoded; stderr is collected whole. ``settings`` are more environment
    variables of the child's."""

    def __init__(self, *args: str, heartbeat_ms: int = 100, **settings: str):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "petritype.runner", *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=child_env(heartbeat_ms, **settings),
        )
        self.lines: queue.Queue = queue.Queue()
        self.raw: list[bytes] = []
        self.stderr = bytearray()
        self.next_id = 0
        self._out = threading.Thread(target=self._read_stdout, daemon=True)
        self._err = threading.Thread(target=self._read_stderr, daemon=True)
        self._out.start()
        self._err.start()

    def _read_stdout(self):
        for raw in iter(self.process.stdout.readline, b""):
            self.raw.append(raw)
            try:
                self.lines.put(json.loads(raw))
            except ValueError:
                self.lines.put({"not_json": raw.decode("utf-8", "replace")})
        self.lines.put(None)

    def _read_stderr(self):
        for chunk in iter(lambda: self.process.stderr.read1(65536), b""):
            self.stderr += chunk

    def send_raw(self, data: bytes):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def send(self, method: str, params: dict | None = None) -> str:
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method}
        if params is not None:
            request["params"] = params
        self.send_raw((json.dumps(request) + "\n").encode())
        return str(self.next_id)

    def next_line(self):
        try:
            return self.lines.get(timeout=TIMEOUT)
        except queue.Empty as err:
            raise AssertionError(f"no line within {TIMEOUT}s; stderr:\n{self.stderr.decode()}") from err

    def until(self, predicate) -> list[dict]:
        """Lines up to and including the first that satisfies ``predicate``."""
        seen = []
        while True:
            line = self.next_line()
            assert line is not None, f"stdout closed before the expected line; saw {seen}"
            seen.append(line)
            if predicate(line):
                return seen

    def answer(self, request_id: str) -> list[dict]:
        """Every line up to and including the response to ``request_id``,
        heartbeats left out."""
        lines = self.until(lambda line: line.get("id") == request_id)
        return [line for line in lines if line.get("method") != "heartbeat"]

    def request(self, method: str, params: dict | None = None) -> list[dict]:
        return self.answer(self.send(method, params))

    def finish(self) -> int:
        """Wait for exit; the rest of stdout must be heartbeats at most."""
        code = self.process.wait(timeout=TIMEOUT)
        self._out.join(TIMEOUT)
        self._err.join(TIMEOUT)
        rest = []
        while True:
            line = self.lines.get_nowait()
            if line is None:
                break
            rest.append(line)
        assert all(line.get("method") == "heartbeat" for line in rest), rest
        return code

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()


@pytest.fixture
def spawn():
    started = []

    def make(*args, **kwargs):
        runner = Runner(*args, **kwargs)
        started.append(runner)
        return runner

    yield make
    for runner in started:
        runner.kill()


def kinds(lines):
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


def test_a_session_answers_in_order_with_notifications_first(spawn):
    runner = spawn("--module", "runner_process_nets")

    describe = runner.request("describe")
    assert kinds(describe) == ["result"]
    assert [net["name"] for net in describe[0]["result"]["nets"]] == ["greeter", "watcher"]

    load = runner.request("load", {"net": "greeter", "params": {"n": 2}, "threads": 4})
    assert kinds(load) == ["load_progress", "reloaded", "result"]
    assert load[-1]["result"]["status"] == "loaded"

    fire = runner.request("fire", {"wait": True})
    assert kinds(fire)[-1] == "result"
    # The firing at both its moments, each followed by the enabled it changed:
    # Greet with degree 0 while it is in flight, 1 once it lands, and the threads
    # in use. Nothing else comes between them but heartbeats.
    pieces = [line for line in fire[:-1] if line.get("method") != "heartbeat"]
    assert kinds(pieces) == ["launched", "enabled", "landed", "enabled"]
    launched, landed = pieces[0]["params"], pieces[2]["params"]
    assert (pieces[1]["params"]["transitions"], pieces[3]["params"]["transitions"]) == (
        {"Greet": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                   "waiting_for_thread": False}},
        {"Greet": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                   "waiting_for_thread": False}},
    )
    assert (pieces[1]["params"]["threads"], pieces[3]["params"]["threads"]) == (
        {"limit": 4, "in_use": [[1, 1]]}, {"limit": 4, "in_use": []},
    )
    assert launched["transition"] == landed["transition"] == "Greet"
    assert launched["firing"] == landed["firing"] == 1
    assert launched["tokens"] == [{"arc": "x", "place": "In", "id": "1", "does": "take"}]
    assert landed["marking_stamp"] == launched["marking_stamp"] + 1
    [firing] = fire[-1]["result"]["firings"]
    assert (firing["transition"], firing["firing"], firing["status"]) == ("Greet", 1, "landed")
    assert firing["produced"] == landed["produced"]
    assert fire[-1]["result"]["marking_stamp"] == landed["marking_stamp"]

    state = runner.request("get_state")
    assert kinds(state) == ["result"]
    counts = {name: place["count"] for name, place in state[0]["result"]["marking"]["places"].items()}
    assert counts == {"In": 1, "Out": 1}

    # A net is loaded, so heartbeats come; nothing is running between requests.
    beat = runner.until(lambda line: line.get("method") == "heartbeat")[-1]
    assert beat["params"] == {
        "reserved": 0, "between_tries": 0, "in_flight": 0, "abandoned": 0, "marking_stamp": state[0]["result"]["marking_stamp"], "running": False, "running_stamp": 0,
    }

    shutdown = runner.request("shutdown")
    assert shutdown[-1] == {"id": str(runner.next_id), "result": {"status": "ok"}}
    runner.process.stdin.close()
    assert runner.finish() == 0
    assert "hello from a transition function" in runner.stderr.decode()
    for raw in runner.raw:
        assert raw.endswith(b"\n")
        json.loads(raw)


def test_a_net_with_subnet_places_is_served_by_the_process(spawn):
    """The conformance net ``levels`` (PROTOCOL.md §11, §12.7): a world whose two
    levels are subnet places, a hero entering level 1 by its lobby port."""
    runner = spawn("--module", "tests.protocol_nets.levels")
    assert kinds(runner.request("load", {"net": "levels"})) == ["load_progress", "reloaded", "result"]
    enter = runner.request("fire", {"wait": True})
    landed = next(line for line in enter if line.get("method") == "landed")["params"]
    assert (landed["produced"][0]["place"], landed["produced"][0]["port"]) == ("Level 1", "Lobby")
    assert set(landed["subnet_marking_stamps"]) == {"Level 1"}
    walk_in = runner.request("fire")  # the turn falls inside: answered once that firing has landed
    assert walk_in[-1]["result"]["firings"][0]["path"] == [{"place": "Level 1"}]
    assert walk_in[-1]["result"]["firings"][0]["status"] == "landed"
    launched = next(line for line in walk_in if line.get("method") == "nested")["params"]
    assert launched["event"]["method"] == "launched" and "outer_marking_stamp" in launched["event"]["params"]
    state = runner.request("get_state")[-1]["result"]
    level = state["marking"]["places"]["Level 1"]
    assert level["subnet"]["path"] == [{"place": "Level 1"}] and level["subnet"]["count"] == 1
    assert level["ports"]["Lobby"]["count"] == 0, "the hero is in the arena, which the world cannot see"
    inside = runner.request("get_state", {"nested_id": level["subnet"]["nested_id"]})[-1]["result"]
    assert inside["marking"]["places"]["Arena"]["count"] == 1
    runner.request("shutdown")
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_a_net_with_groups_is_served_by_the_process(spawn):
    """The conformance net ``groups`` (PROTOCOL.md §5.1, §11): the net's groups and
    the subnet's own, each in its own topology."""
    runner = spawn("--module", "tests.protocol_nets.groups")
    assert kinds(runner.request("load", {"net": "groups"})) == ["load_progress", "reloaded", "result"]
    topology = runner.request("get_state")[-1]["result"]["topology"]
    assert topology["groups"] == ["Sorting", "Packing"]
    assert [place.get("group") for place in topology["places"]] == [None, "Sorting", "Packing"]
    assert [transition["group"] for transition in topology["transitions"]] == ["Sorting", "Packing"]
    inside = runner.request("get_state", {"path": [{"place": "Box"}]})[-1]["result"]["topology"]
    assert inside["groups"] == ["Sealing"]
    runner.request("shutdown")
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_a_continuous_net_runs_idles_and_keeps_beating(spawn):
    runner = spawn("--module", "runner_process_nets")
    runner.request("load", {"net": "watcher"})
    start = runner.request("start")
    assert start[-1]["result"]["status"] == "started"
    runner.until(lambda line: line.get("method") == "idle")
    # Heartbeats keep coming while idle, and report a running net.
    beat = runner.until(lambda line: line.get("method") == "heartbeat")[-1]
    assert beat["params"]["running"] is True
    assert beat["params"]["in_flight"] == 0 and "longest" not in beat["params"]
    runner.request("stop")
    runner.request("shutdown")
    assert runner.finish() == 0


def test_a_started_net_with_nothing_to_fire_waits_for_a_request(spawn, tmp_path):
    """No clock drives a started net: with nothing to fire it waits
    until a request, a landing or an abandoned function's return. Nothing asks its
    guard between requests, however many heartbeats go by, and a request that changes
    nothing asks nothing either: the net keeps its answer."""
    asked = tmp_path / "asked"
    asked.touch()
    runner = spawn("--module", "runner_unpolled_nets", heartbeat_ms=20, PETRITYPE_TEST_ASKED=str(asked))
    runner.request("load", {"net": "unpolled"})
    runner.request("start")
    runner.until(lambda line: line.get("method") == "idle")
    before = asked.read_text().count("asked")
    assert before > 0, "the start looked for a firing"
    for _ in range(10):  # ten heartbeats: 200 ms at the least
        runner.until(lambda line: line.get("method") == "heartbeat")
    assert asked.read_text().count("asked") == before, "nothing asked the guard between requests"
    state = runner.request("get_state")
    assert state[-1]["result"]["running"] is True
    assert asked.read_text().count("asked") == before, "a request that changes nothing asks nothing"
    runner.request("shutdown")
    assert runner.finish() == 0


def test_end_of_file_without_shutdown_exits_cleanly(spawn):
    runner = spawn("--module", "runner_process_nets")
    runner.request("load", {"net": "greeter"})
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_no_heartbeat_before_a_net_is_loaded(spawn):
    runner = spawn("--module", "runner_process_nets", heartbeat_ms=20)
    # The heartbeat thread wakes (period 20 ms) while nothing is loaded; then a
    # response must be the first line written.
    threading.Event().wait(0.3)
    assert kinds(runner.request("describe")) == ["result"]
    assert runner.raw[0].startswith(b'{"id"')
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_heartbeats_name_the_firing_and_shutdown_abandons_it(spawn):
    runner = spawn("--module", "runner_slow_nets")
    runner.request("load", {"net": "sleeper"})
    step_id = runner.send("fire", {"wait": True})  # the transition function sleeps for a minute
    beat = runner.until(
        lambda line: line.get("method") == "heartbeat" and line["params"].get("longest")
    )[-1]
    assert (beat["params"]["in_flight"], beat["params"]["abandoned"]) == (1, 0)
    assert (beat["params"]["longest"]["firing"], beat["params"]["longest"]["transition"]) == (1, "Linger")
    assert beat["params"]["longest"]["launched_at"].endswith("Z")
    shutdown = runner.answer(runner.send("shutdown"))
    assert shutdown[-1]["result"] == {"status": "ok"}
    assert all(line.get("id") != step_id for line in shutdown)
    assert "path" not in beat["params"]["longest"] and "nested_id" not in beat["params"]["longest"], (
        "a firing of the loaded net"
    )
    assert runner.finish() == 0  # well inside the transition function's minute


def test_a_heartbeat_names_the_inner_net_a_transition_function_runs_in(spawn):
    runner = spawn("--module", "runner_slow_nets")
    runner.request("load", {"net": "deep-sleeper"})
    [ship] = runner.request("get_state")[-1]["result"]["marking"]["places"]["Quay"]["tokens"]
    hold_path = [{"place": "Quay", "token": ship["id"], "net": ""}, {"place": "Hold"}]
    hold_id = runner.request("get_state", {"path": hold_path})[-1]["result"]["nested_id"]
    runner.send("fire")  # the turn falls to the hold, whose function sleeps for a minute
    beat = runner.until(
        lambda line: line.get("method") == "heartbeat" and line["params"].get("longest")
    )[-1]
    longest = beat["params"]["longest"]
    assert longest["transition"] == "Linger" and beat["params"]["in_flight"] == 1
    assert (longest["path"], longest["nested_id"]) == (hold_path, hold_id)
    assert runner.request("shutdown")[-1]["result"] == {"status": "ok"}
    assert runner.finish() == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("sig", ["SIGTERM", "SIGINT"])
def test_a_signal_exits_cleanly(spawn, sig):
    runner = spawn("--module", "runner_process_nets")
    runner.request("load", {"net": "greeter"})
    runner.process.send_signal(getattr(signal, sig))
    assert runner.finish() == 0


def test_a_malformed_line_gets_invalid_params_with_an_empty_id(spawn):
    runner = spawn()
    runner.send_raw(b"this is not json\n")
    line = runner.next_line()
    assert line["id"] == ""
    assert line["error"]["code"] == "invalid_params"
    runner.send_raw(b'{"id": "7", "params": {}}\n')
    line = runner.next_line()
    assert line["id"] == "7"
    assert line["error"]["code"] == "invalid_params"
    runner.send_raw(b"\n")  # blank lines are ignored
    assert kinds(runner.request("describe")) == ["result"]
    runner.process.stdin.close()
    assert runner.finish() == 0


@pytest.mark.parametrize("limit", [None, "1000"], ids=["4 MiB by default", "set by the environment"])
def test_a_line_over_the_cap_gets_invalid_params_and_the_runner_keeps_serving(spawn, limit):
    runner = spawn(**({"PETRITYPE_RUNNER_MAX_LINE_BYTES": limit} if limit else {}))
    cap = int(limit) if limit else 4 << 20
    request = b'{"id": "1", "method": "describe", "params": {"pad": "'
    tail = b'"}}'
    runner.send_raw(request + b"y" * (cap + 1 - len(request) - len(tail)) + tail + b"\n")
    line = runner.next_line()
    assert line["id"] == "" and line["error"]["code"] == "invalid_params"
    assert f"at most {cap} bytes" in line["error"]["message"]
    runner.send_raw(request + b"y" * (cap - len(request) - len(tail)) + tail + b"\n")
    answer = runner.next_line()
    assert answer["id"] == "1" and answer["result"]["nets"] == [], "a line at the cap is read"
    assert kinds(runner.request("describe")) == ["result"]
    runner.process.stdin.close()
    assert runner.finish() == 0


@pytest.mark.parametrize("line", [
    b'{"id": "9", "method": "inject", "params": {"place": "In", "token": ' + b"[" * 1_000_000 + b"]" * 1_000_000 + b"}}",
    b"[" * 1_000_000,
    b'{"id": ' * 500_000,
], ids=["a request", "a list left open", "objects left open"])
def test_a_line_nested_too_deep_to_read_gets_invalid_params_and_the_runner_keeps_serving(spawn, line):
    """The error Python raises for it ended the thread that reads, and the runner answered
    nothing more, its heartbeats going on."""
    runner = spawn("--module=runner_process_nets", heartbeat_ms=60_000)  # none to be taken for a sign of an answer
    runner.request("load", {"net": "greeter"})
    runner.send_raw(line + b"\n")
    [answer] = runner.answer("")
    assert answer["error"] == {"code": "invalid_params", "message": "a request line is nested too deep to be read"}
    assert kinds(runner.request("step", {"wait": True}))[-1] == "result"
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_a_request_nested_as_deep_as_can_be_read_is_answered(spawn):
    """How deep that is depends on the Python: one it cannot read is told as above."""
    runner = spawn("--module=runner_process_nets", heartbeat_ms=60_000)
    runner.request("load", {"net": "greeter"})
    for depth in (100, 1_000, 10_000, 100_000):
        token = b"[" * depth + b"]" * depth
        runner.send_raw(b'{"id": "9", "method": "inject", "params": {"place": "In", "token": ' + token + b"}}\n")
        [answer] = [line for line in runner.until(lambda line: line.get("id") in ("", "9")) if "id" in line]
        assert (answer["id"], answer["error"]["code"]) in (("9", "invalid_token"), ("", "invalid_params")), answer
    assert kinds(runner.request("describe")) == ["result"]


@pytest.mark.parametrize("line", [
    rb'{"id": "\ud800", "method": "describe"}', rb'{"id": "\udc00", "method": "describe"}', rb'{"id": "a\ud83d"}',
    rb'{"id": "\ude00\ud83d", "method": "nothing"}',
], ids=["a first half", "a second half", "no method", "the halves the wrong way round"])
def test_an_id_that_holds_half_a_character_gets_invalid_params_and_the_runner_keeps_serving(spawn, line):
    """No line in UTF-8 can carry it, so no answer can echo it: writing one ended the
    process."""
    runner = spawn()
    runner.send_raw(line + b"\n")
    answer = runner.next_line()
    assert answer["id"] == "" and answer["error"]["code"] == "invalid_params"
    assert "half a character" in answer["error"]["message"]
    runner.send_raw(rb'{"id": "\ud83d\ude00", "method": "describe"}' + b"\n")
    assert runner.next_line()["id"] == "\U0001F600", "both halves are one character"
    runner.process.stdin.close()
    assert runner.finish() == 0


def test_prints_at_import_go_to_stderr(spawn):
    runner = spawn("--module", "runner_noisy_import")
    assert [net["name"] for net in runner.request("describe")[0]["result"]["nets"]] == ["greeter", "noisy"]
    runner.process.stdin.close()
    assert runner.finish() == 0
    stderr = runner.stderr.decode()
    assert "print at import" in stderr
    assert "descriptor one at import" in stderr
    assert all(raw.startswith(b"{") for raw in runner.raw)


def test_the_version_0_load_works_without_any_module(spawn):
    runner = spawn()
    describe = runner.request("describe")
    assert describe[0]["result"]["nets"] == []
    load = runner.request("load", {"module": "runner_process_nets", "function": "greeter",
                                   "factory_params": {"n": 3}})
    assert kinds(load) == ["load_progress", "reloaded", "result"]
    state = runner.request("get_state")
    counts = {name: place["count"] for name, place in state[0]["result"]["marking"]["places"].items()}
    assert counts == {"In": 3, "Out": 0}
    runner.request("shutdown")
    assert runner.finish() == 0


def run_once(*args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "petritype.runner", *args],
        stdin=subprocess.DEVNULL, capture_output=True, env=child_env(), timeout=TIMEOUT,
    )


def test_describe_flag_prints_one_line_and_exits(spawn):
    done = run_once("--describe", "--module", "runner_noisy_import")
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 1
    describe = json.loads(lines[0])
    assert describe["protocol_version"] == 4
    assert describe["runtime"] == "python"
    assert [net["name"] for net in describe["nets"]] == ["greeter", "noisy"]
    assert b"print at import" in done.stderr


@pytest.mark.parametrize("args, message", [
    (["--module", "no_such_module_anywhere"], b"no_such_module_anywhere"),
    (["--module", "runner_broken_import"], b"this module refuses to import"),
    (["--describe", "--module", "no_such_module_anywhere"], b"no_such_module_anywhere"),
    (["--describe"], b"--describe needs at least one --module"),
    (["--frobnicate"], b"unknown argument"),
    (["--module"], b"--module needs a module name"),
])
def test_bad_arguments_and_failed_imports_exit_2(args, message):
    done = run_once(*args)
    assert done.returncode == 2
    assert done.stdout == b""
    assert message in done.stderr


# --- pure pieces ---------------------------------------------------------------------------


def test_arguments_parse():
    assert CommandLine.parse([]) == Arguments()
    assert CommandLine.parse(["--module", "a", "--module=b"]) == Arguments(modules=("a", "b"))
    assert CommandLine.parse(["--describe", "--module", "a"]) == Arguments(modules=("a",), describe=True)
    assert CommandLine.parse(["--module", "a", "--describe"]) == Arguments(modules=("a",), describe=True)
    assert CommandLine.parse(["--help"]).help
    for bad in (["--describe"], ["--module"], ["--module="], ["--module", "--describe"], ["-x"], ["pkg"]):
        with pytest.raises(UsageError):
            CommandLine.parse(bad)


def test_heartbeat_period_from_the_environment():
    assert CommandLine.heartbeat_period({}) == DEFAULT_HEARTBEAT_S == 30.0
    assert CommandLine.heartbeat_period({"PETRITYPE_RUNNER_HEARTBEAT_MS": "100"}) == 0.1
    for bad in ("0", "-5", "soon", ""):
        assert CommandLine.heartbeat_period({"PETRITYPE_RUNNER_HEARTBEAT_MS": bad}) == 30.0


def chunks(data: bytes, size: int):
    view = io.BytesIO(data)
    return lambda _wanted: view.read(size)


def test_reading_splits_lines_across_chunks():
    data = b'{"a": 1}\n\n' + b"x" * 1000 + b"\nlast"
    for size in (1, 3, 7, 4096):
        assert list(Reading.lines(chunks(data, size))) == [b'{"a": 1}', b"", b"x" * 1000, b"last"]
    assert list(Reading.lines(chunks(b"", 5))) == []


def test_reading_a_long_line():
    """Under a cap raised past it: by default a line is 4 MiB at most."""
    line = b'{"id": "1", "method": "describe", "params": {"pad": "' + b"y" * (17 << 20) + b'"}}'
    (read,) = Reading.lines(chunks(line + b"\n", 1 << 16), max_line_bytes=32 << 20)
    assert read == line
    assert isinstance(Reading.parse(read), Request)


@pytest.mark.parametrize("size", [1, 3, 7, 4096, 1 << 16])
def test_a_line_over_the_cap_is_too_long_and_the_lines_around_it_are_read(size):
    """At the cap a line is read; one byte over, or a last line
    over it with no newline, it is a ``TooLong``."""
    data = b"a" * 10 + b"\n" + b"b" * 11 + b"\n" + b"c" * 25 + b"\n" + b"d" * 3 + b"\n" + b"e" * 12
    assert list(Reading.lines(chunks(data, size), max_line_bytes=10)) == [
        b"a" * 10, TooLong(10), TooLong(10), b"d" * 3, TooLong(10),
    ]
    assert list(Reading.lines(chunks(b"x" * 11, size), max_line_bytes=10)) == [TooLong(10)]


def test_a_line_over_the_cap_is_never_held():
    """What the reader holds stays near the cap, the cap and one chunk and what a
    growing buffer keeps in hand, however long the line: read here from chunks made
    as they are read, 64 MiB of them."""
    def long_line_then_a_short_one():
        """64 MiB of one line in chunks made as they are read, then ``{}``."""
        chunks = itertools.chain((b"z" * (1 << 16) for _ in range(1 << 10)), [b"\n{}\n"])
        return lambda _wanted: next(chunks, b"")

    tracemalloc.start()
    try:
        lines = list(Reading.lines(long_line_then_a_short_one()))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert lines == [TooLong(DEFAULT_MAX_LINE_BYTES), b"{}"]
    assert peak < 2 * (4 << 20), f"held {peak} bytes, where reading the line whole held over 64 MiB"
    assert Reading.parse(TooLong(DEFAULT_MAX_LINE_BYTES)) == Malformed(
        "", "a request line is at most 4194304 bytes long; a longer one was discarded unread",
    )


def test_the_cap_from_the_environment():
    assert CommandLine.max_line_bytes({}) == DEFAULT_MAX_LINE_BYTES == 4 << 20
    assert CommandLine.max_line_bytes({"PETRITYPE_RUNNER_MAX_LINE_BYTES": "1000"}) == 1000
    for bad in ("0", "-5", "big", ""):
        assert CommandLine.max_line_bytes({"PETRITYPE_RUNNER_MAX_LINE_BYTES": bad}) == DEFAULT_MAX_LINE_BYTES


def test_a_line_parses_as_a_request_a_malformed_or_nothing():
    assert Reading.parse(b'{"id": "1", "method": "describe"}\r') == Request("1", "describe", {})
    assert Reading.parse(b"   ") is None
    assert Reading.parse(b"") is None
    not_json = Reading.parse(b"{oops")
    assert isinstance(not_json, Malformed) and not_json.id == ""
    not_utf8 = Reading.parse(b"\xff\xfe")
    assert isinstance(not_utf8, Malformed) and not_utf8.id == ""
    no_method = Reading.parse(b'{"id": "9"}')
    assert no_method == Malformed("9", 'a request needs a string "method"')
    assert Reading.parse(b"[1, 2]") == Malformed("", "a request must be a JSON object")


@pytest.mark.asyncio
async def test_the_owner_answers_a_malformed_line_with_invalid_params():
    out = await Owner(Registry()).handle(Reading.parse(b"{oops"))
    assert len(out.lines) == 1
    assert out.lines[0]["id"] == ""
    assert out.lines[0]["error"]["code"] == "invalid_params"


class Recording(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.writes = 0
        self.flushes = 0

    def write(self, data):
        self.writes += 1
        return super().write(data)

    def flush(self):
        self.flushes += 1


def test_a_batch_is_one_write_and_one_flush():
    sink = Recording()
    stream = ProtocolStream(sink)
    lines = [{"method": "landed", "params": {"text": "a\nb", "name": "café"}}, {"id": "1", "result": {}}]
    assert stream.write(lines)
    assert (sink.writes, sink.flushes) == (1, 1)
    written = sink.getvalue()
    assert written.count(b"\n") == 2
    assert "café".encode() in written  # not escaped
    assert [json.loads(raw) for raw in written.splitlines()] == lines


def test_heartbeats_follow_the_gauges_written_with_the_last_batch():
    sink = Recording()
    stream = ProtocolStream(sink)
    stream.heartbeat()
    assert sink.getvalue() == b""  # nothing loaded: no heartbeat
    started = "2026-10-03T09:15:02.413Z"
    greet = wire.Longest(firing=1, transition="Greet", launched_at=started)
    stream.write([], Gauges(loaded=True, marking_stamp=4, running=True, running_stamp=1, beat=Beat(2, 1, greet, reserved=3)))
    stream.heartbeat()
    stream.write([], Gauges(loaded=True, marking_stamp=5, running=False, running_stamp=0))
    stream.heartbeat()
    path = [wire.PathStep(place="Quay", token="1", net=""), wire.PathStep(place="Hold")]
    settle = wire.Longest(firing=4, transition="Settle", launched_at=started, path=path, nested_id="3")
    stream.write([], Gauges(loaded=True, marking_stamp=5, running=True, running_stamp=1, beat=Beat(1, 0, settle)))
    stream.heartbeat()
    first, second, third = (json.loads(raw) for raw in sink.getvalue().splitlines())
    assert first == {"method": "heartbeat", "params": {
        "reserved": 3, "between_tries": 0, "in_flight": 2, "abandoned": 1, "longest": {"firing": 1, "transition": "Greet", "launched_at": started},
        "marking_stamp": 4, "running": True, "running_stamp": 1,
    }}
    assert list(first["params"])[:2] == ["reserved", "in_flight"], "reserved directly before in_flight"
    assert second == {"method": "heartbeat", "params": {
        "reserved": 0, "between_tries": 0, "in_flight": 0, "abandoned": 0, "marking_stamp": 5, "running": False, "running_stamp": 0,
    }}, "nothing in flight: no longest"
    # A firing in an inner net: its path and nested id, as a ``fire`` result names them.
    assert third == {"method": "heartbeat", "params": {
        "reserved": 0, "between_tries": 0, "in_flight": 1, "abandoned": 0, "longest": {
            "firing": 4, "transition": "Settle", "launched_at": started,
            "path": [{"place": "Quay", "token": "1", "net": ""}, {"place": "Hold"}], "nested_id": "3",
        },
        "marking_stamp": 5, "running": True, "running_stamp": 1,
    }}


def test_a_broken_stream_reports_false():
    class Closed(io.BytesIO):
        def write(self, data):
            raise BrokenPipeError

    stream = ProtocolStream(Closed())
    assert not stream.write([{"id": "1", "result": {}}])
    assert not stream.write([{"id": "2", "result": {}}])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_an_answer_that_is_not_json_becomes_an_internal_error_and_the_rest_is_written(bad, capsys):
    sink = Recording()
    stream = ProtocolStream(sink)
    before = {"method": "added", "params": {"place": "In", "id": "1", "label": "1"}}
    after = {"id": "8", "result": {"status": "ok"}}
    assert stream.write([before, {"id": "7", "result": {"value": bad}}, after])
    assert (sink.writes, sink.flushes) == (1, 1)
    first, answer, last = (json.loads(raw) for raw in sink.getvalue().splitlines())
    assert (first, last) == (before, after)
    assert answer["id"] == "7" and answer["error"]["code"] == "internal"
    assert "'7'" in capsys.readouterr().err


def test_a_notification_that_is_not_json_is_left_out_and_the_rest_is_written(capsys):
    sink = Recording()
    stream = ProtocolStream(sink)
    answer = {"id": "3", "result": {"firings": []}}
    assert stream.write([{"method": "param_changed", "params": {"value": float("nan")}}, answer])
    assert [json.loads(raw) for raw in sink.getvalue().splitlines()] == [answer]
    assert "param_changed" in capsys.readouterr().err
    # The stream is not broken by it: the next batch is written as any is.
    assert stream.write([{"id": "4", "result": {}}])
    assert json.loads(sink.getvalue().splitlines()[-1]) == {"id": "4", "result": {}}


def test_an_answer_nested_too_deep_to_write_becomes_an_internal_error_and_the_rest_is_written(capsys):
    deep: list = []
    for _ in range(1_000_000):
        deep = [deep]
    raw = Recording()
    assert ProtocolStream(raw).write([
        {"id": "1", "result": deep}, {"method": "added", "params": {"label": deep}}, {"id": "2", "result": {}},
    ])
    first, second = [json.loads(line) for line in raw.getvalue().splitlines()]
    assert first["id"] == "1" and first["error"]["code"] == "internal"
    assert second == {"id": "2", "result": {}}
    assert "request '1' is not JSON" in capsys.readouterr().err
    while deep:  # let go of a level at a time
        deep = deep[0]


class GoneAt(io.BytesIO):
    """A stream whose reader has gone by the write that holds ``mark``."""

    def __init__(self, mark: bytes) -> None:
        super().__init__()
        self.mark = mark

    def write(self, data) -> int:
        if self.mark in bytes(data):
            raise BrokenPipeError
        return super().write(data)


def test_a_runner_whose_host_has_gone_leaves_no_wait_never_awaited():
    """What the call that could not be written handed out, the wake at a function's return,
    is closed: it was left to warn that it was never awaited."""
    async def forever(x: int) -> int:
        await asyncio.Event().wait()
        return x

    @petri_net(name="long")
    def make() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Wait", forever, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        ])

    reading, writing = os.pipe()
    try:
        os.write(writing, b'{"id": "1", "method": "load", "params": {"net": "long"}}\n{"id": "2", "method": "step"}\n')
        stream = ProtocolStream(GoneAt(b'"launched"'))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            asyncio.run(Process.serve(Registry.from_factories([make]), stream, reading, 60.0))
            gc.collect()
    finally:
        os.close(writing)  # the end of file lets the reader go
        for thread in threading.enumerate():
            if thread.name == "petritype-runner-reader":
                thread.join(TIMEOUT)
        os.close(reading)
    assert stream.broken and [str(each.message) for each in caught] == []


def test_frames_encode_one_object_per_line():
    assert Frames.encode([{"a": "x\ny"}, {"b": 1}]) == b'{"a": "x\\ny"}\n{"b": 1}\n'


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_frames_encode_rejects_non_finite_floats(bad):
    with pytest.raises(ValueError):
        Frames.encode([{"id": "1", "result": {"priority": bad}}])


def test_frames_encode_accepts_finite_floats():
    encoded = Frames.encode([{"id": "1", "result": {"priority": 2.5}}])
    assert encoded == b'{"id": "1", "result": {"priority": 2.5}}\n'
