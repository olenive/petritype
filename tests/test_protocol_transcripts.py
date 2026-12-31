"""The shared protocol transcripts in ``tests/protocol/*.json`` (PROTOCOL.md §11), or
in the folder ``PETRITYPE_PROTOCOL_TRANSCRIPTS`` names, as the Rust harness reads it,
replayed through ``Owner`` with no process, and those in ``OVER_PIPES`` over pipes
against ``python -m petritype.runner`` too.

The transcript format and the matching rules are the Rust harness's
(``petritype-rs/petritype-runner/tests/transcripts.rs``), so a transcript means
the same to both:

- ``{"net", "params", "exchanges": [{"send", "expect"}]}``. ``send`` is a
  request without its ``id``: the harness numbers them ``"1"``, ``"2"``, ... in
  order, and a missing ``params`` is ``{}``. ``expect`` is every line the request
  causes, in order: its notifications, then its response, and, for a ``start``,
  the firings that follow it. A launched transition function is awaited at once and
  its landing fed back, so the lines of a whole firing belong to the exchange that
  caused it. The one exception is a firing that the lines expected so far leave in
  flight, whose function a later request lets go (``38``): it is awaited only while the
  exchange still lacks lines it expects, and its landing belongs to the exchange that
  expects it. A function the engine abandoned (``function_returned``, PROTOCOL.md
  §6.3) is awaited only by an exchange that expects more lines than its request
  caused, as a reader over pipes waits for the lines it expects; its return is fed
  back and what it causes belongs to that exchange.
- Masks in any value position: ``"<label>"``, ``"<time>"`` and ``"<id>"`` match
  any string; ``"<ms>"`` and ``"<stamp>"`` any number (a boolean is not a
  number). Numbers compare by value (``0`` matches ``0.0``); objects must have
  exactly the expected keys; arrays must have the expected length and match
  element by element; anything else compares equal.
- A firing is told in two pieces, ``launched`` and then ``landed`` or
  ``failed``, each compared as it stands. A firing's id, ``firing``, is a
  number both runtimes count alike, so it stands in a transcript as it is, and so
  do ``running_stamp``, which counts the changes of ``running``, and
  ``last_applied``, the number of a request the transcript sent.

Two more masks, each needed for a transcript that holds against both runtimes:

- ``"<any>"`` matches any value, objects and arrays included: ``detail`` of a
  transition is runtime-specific introspection (§5.1).
- ``"<id:NAME>"`` matches any string and binds it to ``NAME`` for the rest of the
  transcript; a later ``"<id:NAME>"`` in an ``expect`` must be the same string,
  and one in a ``send`` is replaced by it, whole. Token ids are the runtime's
  (§2), so a request about a token (``get_token``) must name the id the runner
  handed out, and a path names the token in each of its steps by a capture
  (``{"place": "Depot", "token": "<id:bus>", "net": "cabin"}``, §12.1).

With nested nets (§12) a path is spelt out as the list of steps it is, with
each step's token id masked or bound like any other. ``"<path>"`` is no mask, and a
capture inside a longer string is no capture: a ``send`` sends it as written.

A transcript is replayed against a registry reduced to the net it names
(§11), so each may pin ``describe`` in full.

A mismatch is reported with the file, the exchange index and method, the line
index, and both lines pretty-printed; a line count mismatch lists every actual
line.
"""

import asyncio
import importlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path

import pytest

from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

ROOT = Path(__file__).resolve().parent.parent
# The folder to read the transcripts from in place of ``tests/protocol``, for a set recorded elsewhere.
TRANSCRIPTS_ENV = "PETRITYPE_PROTOCOL_TRANSCRIPTS"


def transcripts_folder(environ: Mapping[str, str]) -> Path:
    """Where the transcripts are: the folder ``PETRITYPE_PROTOCOL_TRANSCRIPTS`` names in
    ``environ``, or ``tests/protocol``."""
    named = environ.get(TRANSCRIPTS_ENV)
    return Path(named) if named else ROOT / "tests" / "protocol"


TRANSCRIPTS_FOLDER = transcripts_folder(os.environ)
TRANSCRIPTS = sorted(TRANSCRIPTS_FOLDER.glob("*.json"))
# The module carrying each conformance net; a transcript replays against its own net alone.
NET_MODULES = {
    "parcel-distribution": "tests.protocol_nets.parcel_distribution",
    "transit": "tests.protocol_nets.transit",
    "wildlife": "tests.protocol_nets.wildlife",
    "shop": "tests.protocol_nets.shop",
    "traffic-light": "tests.protocol_nets.traffic_light",
    "turns": "tests.protocol_nets.turns",
    "levels": "tests.protocol_nets.levels",
    "groups": "tests.protocol_nets.groups",
    "workshop": "tests.protocol_nets.workshop",
    "cellar": "tests.protocol_nets.cellar",
    "harbour": "tests.protocol_nets.harbour",
    "odd-names": "tests.protocol_nets.odd_names",
    "couriers": "tests.protocol_nets.couriers",
    "roll-call": "tests.protocol_nets.roll_call",
    "trays": "tests.protocol_nets.trays",
    "post-office": "tests.protocol_nets.post_office",
    "ballroom": "tests.protocol_nets.ballroom",
    "kitchen": "tests.protocol_nets.kitchen",
    "depot": "tests.protocol_nets.depot",
    "crew": "tests.protocol_nets.crew",
    "bakery": "tests.protocol_nets.bakery",
    "kiln": "tests.protocol_nets.kiln",
    "scrapyard": "tests.protocol_nets.scrapyard",
}
# The process-mode transcripts: a running net, whose lines arrive after the response;
# the nested-net one, whose example module and templates must import in the process; the
# two over the arcs that accept an empty place, whose example modules must too; the
# turns, whose net runs and whose templates must import; the subnet places; and
# the groups, whose topology the process serves as the owner does; and the failed
# firings, the ports seen from outside, the subnet inside a token's net and the names
# with any character, whose nets hold a subnet place each; the keyed arcs that choose
# by another input, whose filter the process writes and refuses as the owner does; the
# read arcs, whose squads' template must import in the process; the ports on a
# token's net, whose units' template must import there too; the encapsulated nets, whose
# posts' templates must import there as well; the order of the arcs, as a real
# process writes them, stepped and running; the inhibitor arcs, weights and leasts; and
# the filters as functions and the search for a binding, whose designer's functions the
# process must have; the bakery's timed transitions, whose designer's timing and runs
# the process must have; and the kiln's limits and batch firing, whose crates' template
# and control must import there too; the arcs of one transition sharing a place; a
# placement function, whose order the process must keep; the depot's binding
# functions, which the process must have; a refused write's reasons, told in
# their order by a real process; a token of one of two classes, whose name its
# JSON gives; why each run ended; and a function that runs on inside a token's net
# while requests are answered, whose car's template must import there too.
OVER_PIPES = (
    "04_start_run.json", "05_nested_nets.json", "07_shop.json", "08_traffic_light.json",
    "09_subnet_places.json", "10_turns.json", "11_groups.json", "12_failures.json",
    "13_ports_from_outside.json", "14_subnet_in_a_token.json", "15_odd_names.json", "16_same_key_guard.json",
    "17_read_arcs.json", "18_ports_on_a_token.json", "19_encapsulated_nets.json", "20_arc_order.json",
    "21_arc_order_running.json", "22_inhibitor_arcs_and_weights.json", "23_filters_and_optional_keys.json",
    "24_the_search_for_a_binding.json", "25_timed_transitions.json", "26_a_deadline_on_the_net_clock.json",
    "27_runs_by_the_clock.json", "28_a_place_s_limits.json", "29_batch_firing.json",
    "30_arcs_sharing_a_place.json", "31_a_placement_function.json", "32_a_binding_function.json",
    "33_a_refused_write_tells_every_reason.json", "34_what_a_net_was_built_with.json",
    "35_a_recheck_and_a_switch.json", "36_a_place_of_two_classes.json",
    "37_why_a_run_ended.json", "38_a_firing_inside_in_flight.json",
)

PROCESS_TIMEOUT = 60.0

STRING_MASKS = frozenset({"<label>", "<time>", "<id>"})
NUMBER_MASKS = frozenset({"<ms>", "<stamp>"})
ANY = "<any>"
CAPTURE_PREFIX, CAPTURE_SUFFIX = "<id:", ">"


# --- matching ------------------------------------------------------------------------------


def _capture_name(value) -> str | None:
    if isinstance(value, str) and value.startswith(CAPTURE_PREFIX) and value.endswith(CAPTURE_SUFFIX):
        name = value[len(CAPTURE_PREFIX):-len(CAPTURE_SUFFIX)]
        return name or None
    return None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def matches(expected, actual, bindings: dict) -> bool:
    """Whether ``actual`` matches ``expected`` with its masks; binds captures into
    ``bindings`` (left as they were when the match fails)."""
    trial = dict(bindings)
    if _match(expected, actual, trial):
        bindings.update(trial)
        return True
    return False


def _match(expected, actual, bindings: dict) -> bool:
    if isinstance(expected, str):
        if expected == ANY:
            return True
        if expected in STRING_MASKS:
            return isinstance(actual, str)
        if expected in NUMBER_MASKS:
            return _is_number(actual)
        name = _capture_name(expected)
        if name is not None:
            if not isinstance(actual, str):
                return False
            bound = bindings.setdefault(name, actual)
            return bound == actual
        return expected == actual
    if isinstance(expected, bool) or expected is None:
        return actual is expected
    if _is_number(expected):
        return _is_number(actual) and float(expected) == float(actual)
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(_match(e, a, bindings) for e, a in zip(expected, actual))
        )
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and expected.keys() == actual.keys()
            and all(_match(expected[key], actual[key], bindings) for key in expected)
        )
    return expected == actual


def substitute(value, bindings: dict, where: str):
    """``value`` with every ``"<id:NAME>"`` replaced by its binding. A capture
    stands for a whole value, so one inside a longer string is sent as written."""
    name = _capture_name(value)
    if name is not None:
        assert name in bindings, f"{where}: {value} is sent before any line bound it"
        return bindings[name]
    if isinstance(value, list):
        return [substitute(item, bindings, where) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, bindings, where) for key, item in value.items()}
    return value


def _event(line: dict) -> dict:
    return line.get("params", {}).get("event", {}) if line.get("method") == "nested" else {}


def in_flight(lines: list[dict], before: frozenset = frozenset()) -> frozenset:
    """The firings in flight after ``lines``, those of ``before`` in flight ahead of them, each
    as its net's nested id, ``None`` for the loaded net, and its number: a try launched waits for
    its end, and a try that failed waits between tries, its next piece told when that try comes
    due. A ``load`` or a ``reset`` ends them all."""
    flying = set(before)
    for line in lines:
        event, net = (_event(line), line["params"].get("nested_id")) if line.get("method") == "nested" else (line, None)
        if event.get("method") in ("launched", "try_launched"):
            flying.add((net, event["params"]["firing"]))
        elif event.get("method") in ("landed", "failed", "try_failed"):
            flying.discard((net, event["params"]["firing"]))
        elif event.get("method") == "reloaded":
            flying.clear()
    return frozenset(flying)


def _pretty(line) -> str:
    return json.dumps(line, indent=2, sort_keys=False)


def check_exchange(name: str, index: int, method: str, expected: list, actual: list, bindings: dict) -> None:
    where = f"{name}, exchange {index} ({method})"
    for line, (e, a) in enumerate(zip(expected, actual)):
        if not matches(e, a, bindings):
            pytest.fail(f"{where}, line {line}:\nexpected:\n{_pretty(e)}\nactual:\n{_pretty(a)}", pytrace=False)
    shown = "\n".join(json.dumps(line) for line in actual)
    if len(expected) > len(actual):
        pytest.fail(
            f"{where}, line {len(actual)} never came:\nexpected:\n{_pretty(expected[len(actual)])}\n"
            f"the {len(actual)} lines that came, of {len(expected)}:\n{shown}", pytrace=False,
        )
    if len(expected) != len(actual):
        pytest.fail(f"{where}: expected {len(expected)} lines, got {len(actual)}:\n{shown}", pytrace=False)


# --- the transcripts -----------------------------------------------------------------------


def load_transcript(path: Path) -> dict:
    try:
        transcript = json.loads(path.read_text())
    except ValueError as error:
        raise AssertionError(f"{path.name}: not a transcript: {error}") from error
    net = transcript["net"]
    assert any(
        exchange["send"]["method"] == "load" and exchange["send"].get("params", {}).get("net") == net
        for exchange in transcript["exchanges"]
    ), f"{path.name}: never loads its own net {net!r}"
    return transcript


def request(exchange: dict, index: int, bindings: dict, where: str) -> dict:
    send = exchange["send"]
    return {
        "id": str(index + 1),
        "method": send["method"],
        "params": substitute(send.get("params", {}), bindings, where),
    }


def registry(net: str) -> Registry:
    """A registry carrying the transcript's net alone."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    assert net in NET_MODULES, f"no conformance module carries {net!r}"
    return Registry.from_modules([importlib.import_module(NET_MODULES[net])])


async def run(
    owner: Owner, line: dict, wakes: list, returning: list, expected: int, leaves: bool, patience: float,
) -> list[dict]:
    """Every line one request causes. The waits that the owner hands out join ``wakes``, and
    are awaited in that order, each landing fed back, until none is out; but where the
    transcript ``leaves`` a firing in flight, only while fewer than ``expected`` lines have
    come, and one still out waits for a later exchange. The functions the owner hands over to
    await as they are abandoned join ``returning``; while fewer than ``expected`` lines have come,
    the oldest is awaited and its return fed back. A wait that does not end within ``patience``
    seconds ends the exchange, short of the lines it lacks."""
    lines: list[dict] = []
    out = await owner.handle(line)
    while True:
        lines.extend(out.lines)
        wakes.extend(launch.coroutine for launch in out.launches)
        returning.extend(out.returning)
        lacking = len(lines) < expected
        waits = wakes if wakes and (lacking or not leaves) else returning if lacking else []
        if not waits:
            return lines
        try:
            ended = await asyncio.wait_for(waits.pop(0), patience)
        except TimeoutError:
            assert lacking, f"every line of {line['method']} came, and a function still runs that no line tells of"
            return lines
        out = await (owner.completed(ended) if waits is wakes else owner.function_returned(ended))


async def replay(owner: Owner, transcript: dict, name: str, patience: float) -> None:
    """``transcript``, called ``name``, through ``owner``, exchange by exchange."""
    bindings: dict = {}
    wakes: list = []
    returning: list = []
    flying: frozenset = frozenset()
    try:
        for index, exchange in enumerate(transcript["exchanges"]):
            line = request(exchange, index, bindings, f"{name}, exchange {index}")
            expected = exchange["expect"]
            flying = in_flight(expected, flying)
            actual = await run(owner, line, wakes, returning, len(expected), bool(flying), patience)
            check_exchange(name, index, line["method"], expected, actual, bindings)
        assert not flying, f"{name} ends with a firing in flight: {sorted(flying, key=str)}"
    finally:
        for waiting in (*wakes, *returning):
            waiting.close()


def test_the_transcripts_are_there():
    assert len(TRANSCRIPTS) >= 4, f"the transcripts are missing from {TRANSCRIPTS_FOLDER}"


def test_the_transcripts_are_read_from_the_folder_the_environment_names():
    """A set recorded elsewhere, before it replaces the shared one, is replayed from the
    folder ``PETRITYPE_PROTOCOL_TRANSCRIPTS`` names."""
    assert transcripts_folder({TRANSCRIPTS_ENV: "/recorded/elsewhere"}) == Path("/recorded/elsewhere")
    assert transcripts_folder({}) == transcripts_folder({TRANSCRIPTS_ENV: ""}) == ROOT / "tests" / "protocol"
    assert TRANSCRIPTS_FOLDER == transcripts_folder(os.environ)
    assert {path.parent for path in TRANSCRIPTS} == {TRANSCRIPTS_FOLDER}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", TRANSCRIPTS, ids=[path.stem for path in TRANSCRIPTS])
async def test_transcript_holds(path: Path):
    transcript = load_transcript(path)
    await replay(Owner(registry(transcript["net"])), transcript, path.name, PROCESS_TIMEOUT)


@pytest.mark.asyncio
async def test_the_failures_transcript_holds_however_late_a_transition_function_begins(monkeypatch):
    """``12_failures`` shows ``Dry`` run out of time while its transition function
    runs, abandoned: the workshop reads real time from a source only that transition
    function moves, so a transition function that begins long after its launch, as
    on a loaded machine, changes nothing. Each transition function here begins four
    of ``Dry``'s limits late."""
    from petritype.core.net_components import ThreadLimits
    from tests.protocol_nets.workshop import DRY_LIMIT

    hand = ThreadLimits.hand

    def late(thread, run) -> None:
        def after_a_while() -> None:
            threading.Event().wait(4 * DRY_LIMIT)
            run()

        hand(thread, after_a_while)

    monkeypatch.setattr(ThreadLimits, "hand", staticmethod(late))
    await test_transcript_holds(TRANSCRIPTS_FOLDER / "12_failures.json")


SCRAPYARD = "38_a_firing_inside_in_flight.json"


async def open_the_gate(owner: Owner) -> None:
    """Let the function of ``Remove radio`` return, so that its thread ends with the test."""
    for method, params in (("inject", {"place": "Keys", "token": "key"}), ("fire", {"transition": "Open the gate"})):
        await owner.handle({"id": "9", "method": method, "params": params})


def test_which_firings_a_transcripts_lines_leave_in_flight():
    """Each net counts its firings from 1, a firing between tries is not in flight, and a load or a
    reset ends every one."""
    def told(method: str, firing: int) -> dict:
        return {"method": method, "params": {"firing": firing, "transition": "T"}}

    def inside(line: dict) -> dict:
        return {"method": "nested", "params": {"nested_id": "<id:car>", "event": line}}

    one = in_flight([told("launched", 1), inside(told("launched", 1)), told("landed", 1), {"id": "2", "result": {}}])
    assert one == {("<id:car>", 1)}
    assert in_flight([told("launched", 2)], one) == {("<id:car>", 1), (None, 2)}
    assert in_flight([inside(told("failed", 1))], one) == frozenset()
    assert in_flight([inside(told("try_failed", 1))], one) == frozenset()
    assert in_flight([inside(told("try_launched", 1))]) == one
    assert in_flight([told("reserved", 3)]) == frozenset()
    assert in_flight([{"method": "reloaded", "params": {"generation": 2}}], one) == frozenset()


@pytest.mark.asyncio
async def test_a_replay_that_expects_a_line_that_never_comes_fails_and_says_which():
    """The transcript stops while ``Remove radio`` waits at the gate, and expects it to land."""
    transcript = load_transcript(TRANSCRIPTS_FOLDER / SCRAPYARD)
    exchanges = transcript["exchanges"]
    [landing] = [
        line for exchange in exchanges for line in exchange["expect"]
        if _event(line).get("method") == "landed" and _event(line)["params"]["transition"] == "Remove radio"
    ]
    fired = {**exchanges[2], "expect": [*exchanges[2]["expect"], landing]}
    owner = Owner(registry(transcript["net"]))
    try:
        with pytest.raises(pytest.fail.Exception, match=r"scrapyard, exchange 2 \(fire\), line 4 never came") as failed:
            await replay(owner, {**transcript, "exchanges": [*exchanges[:2], fired]}, "scrapyard", patience=0)
        assert '"Remove radio"' in str(failed.value)
    finally:
        await open_the_gate(owner)


@pytest.mark.asyncio
async def test_a_replay_finds_the_lines_that_a_transcript_does_not_expect():
    """Cut short after the answer to its ``start``, ``10_turns`` leaves no firing in flight, so the
    replay follows the run to its end; and a transcript may not end with a firing in flight."""
    turns = load_transcript(TRANSCRIPTS_FOLDER / "10_turns.json")
    at = next(index for index, exchange in enumerate(turns["exchanges"]) if exchange["send"]["method"] == "start")
    started = turns["exchanges"][at]
    answer = next(index for index, line in enumerate(started["expect"]) if "id" in line)
    cut = {**started, "expect": started["expect"][:answer + 1]}
    assert not in_flight(cut["expect"]) and len(cut["expect"]) < len(started["expect"])
    with pytest.raises(pytest.fail.Exception, match=rf"expected {answer + 1} lines, got {len(started['expect'])}"):
        await replay(
            Owner(registry(turns["net"])), {**turns, "exchanges": [*turns["exchanges"][:at], cut]}, "turns", PROCESS_TIMEOUT,
        )
    transcript = load_transcript(TRANSCRIPTS_FOLDER / SCRAPYARD)
    owner = Owner(registry(transcript["net"]))
    try:
        with pytest.raises(AssertionError, match="scrapyard ends with a firing in flight"):
            await replay(owner, {**transcript, "exchanges": transcript["exchanges"][:3]}, "scrapyard", PROCESS_TIMEOUT)
    finally:
        await open_the_gate(owner)


def test_a_reader_over_pipes_leaves_in_flight_what_the_lines_it_expects_do_and_names_a_line_that_never_comes():
    class Written(Process):
        """A process that wrote ``lines`` and writes no more."""

        def __init__(self, lines: list) -> None:
            self.lines, self.stderr, self.patience = queue.Queue(), bytearray(), 0
            for line in lines:
                self.lines.put(line)

    exchanges = load_transcript(TRANSCRIPTS_FOLDER / SCRAPYARD)["exchanges"]
    launched, opened = exchanges[2]["expect"], exchanges[12]["expect"]
    assert Written(launched).read(launched) == launched
    assert Written([*launched, *opened]).read(launched[:-1]) == launched[:-1]
    with pytest.raises(AssertionError, match=r"line 4, .*Remove radio.* did not come"):
        Written(opened[:4]).read(opened)
    unexpected = {"method": "launched", "params": {"firing": 9, "transition": "Crush"}}
    with pytest.raises(AssertionError, match="the end of a firing that no line expected did not come"):
        Written([*launched[:3], unexpected]).read(launched)


def test_the_recorder_waits_in_an_exchange_for_the_returns_it_expected():
    """A re-recorded exchange that expected a ``function_returned`` waits for one
    before it waits for quiet, however long the function takes, as a reader over
    pipes does; one that expected none stops at the first quiet."""
    from tests.record_transcript import collect, returns

    answer = {"id": "7", "error": {"code": "function_still_running", "message": "Dry runs on"}}
    returned = {"method": "function_returned", "params": {"firing": 4, "transition": "Dry"}}
    enabled = {"method": "enabled", "params": {"transitions": {}}}

    class Runner:
        """Answers at once and tells the return well after the recorder's quiet."""

        def __init__(self) -> None:
            self.lines: queue.Queue = queue.Queue()
            self.stderr = b""
            self.lines.put(answer)

            def later() -> None:
                threading.Event().wait(0.3)
                self.lines.put(returned)
                self.lines.put(enabled)

            threading.Thread(target=later, daemon=True).start()

        def next_line(self):
            return self.lines.get(timeout=5)

    assert collect(Runner(), "7", 0.05, awaited=1) == [answer, returned, enabled]
    assert collect(Runner(), "7", 0.05) == [answer]
    assert returns([answer, returned, {"method": "nested", "params": {"event": returned}}, enabled]) == 2


# --- shared-safe: what a transcript over both runtimes may pin -----------------------------

# Keys whose value is the runtime's own and so must be masked in a shared transcript.
MASKED_KEYS = {
    "marking_stamp": NUMBER_MASKS,
    "outer_marking_stamp": NUMBER_MASKS,
    "duration_ms": NUMBER_MASKS,
    "type_name": STRING_MASKS,
    "label": STRING_MASKS,
    "message": STRING_MASKS,
    "error_type": STRING_MASKS,
    "runtime": STRING_MASKS,
    "runtime_version": STRING_MASKS,
    "started_at": STRING_MASKS,
    "launched_at": STRING_MASKS,
    "reserved_at": STRING_MASKS,
    "due_at": STRING_MASKS,
    "deadline_at": STRING_MASKS,
    "enabled_since": STRING_MASKS,
    "due": STRING_MASKS,
    "next_due": STRING_MASKS,
    "idle_since": STRING_MASKS,
    "now": STRING_MASKS,
    "at": STRING_MASKS,
    "words": STRING_MASKS,
    "detail": {ANY},
}

# Keys whose value both runtimes count alike, which a shared transcript holds as it is (§11).
COUNTED_KEYS = frozenset({"running_stamp", "last_applied"})

# The instants a net tells on its clock (§5): masked, unless the transcript's clock
# stands still, a simulated clock at rate 0, which reads alike in every runtime (§11).
CLOCK_INSTANTS = frozenset({
    "now", "reserved_at", "launched_at", "started_at", "idle_since", "last_progress_at", "due_at", "deadline_at",
    "enabled_since", "due", "next_due", "at",
})


def clock_after(send: dict, done: bool, clock: dict) -> dict:
    """The clock of a transcript after ``send``, ``done`` when its answer is a result:
    ``{"loaded": (simulated, rate), "now": (simulated, rate)}``, what ``load`` chose
    and what holds now. A ``reset`` makes the loaded one again; a ``set_clock_rate``
    sets the rate of a simulated clock."""
    if not done:
        return clock
    method, params = send.get("method"), send.get("params") or {}
    if method == "load":
        given = params.get("clock")
        simulated = isinstance(given, dict) and given.get("kind") == "simulated"
        chosen = (simulated, given.get("rate", 0) if simulated else None)
        return {"loaded": chosen, "now": chosen}
    if method == "reset":
        return {**clock, "now": clock["loaded"]}
    if method == "set_clock_rate" and clock["now"][0]:
        return {**clock, "now": (True, params.get("rate"))}
    return clock


def stands_still(clock: dict) -> bool:
    """Whether a transcript's clock stands still (``clock_after``)."""
    simulated, rate = clock["now"]
    return simulated and rate == 0


NO_CLOCK = {"loaded": (False, None), "now": (False, None)}


def answered(lines: list) -> bool:
    """Whether a request's lines end in a result, not an error."""
    return any("result" in line for line in lines if "id" in line)


# A colour both runtimes give alike (§11): Rust writes ``#rrggbb`` in lowercase.
HEX_COLOUR = re.compile(r"#[0-9a-f]{6}")


def _hex(colour) -> bool:
    return isinstance(colour, str) and HEX_COLOUR.fullmatch(colour) is not None


def _masked(value) -> bool:
    return value == "<id>" or _capture_name(value) is not None


def _unsafe_path(steps, where: str) -> list[str]:
    """A path is a list of steps (§12.1) whose token ids are masked or bound; the
    place and net names in it are the net's own, the same in both runtimes."""
    if not isinstance(steps, list):
        return [f"{where}: a path is a list of steps, not {steps!r}"]
    problems = []
    for n, step in enumerate(steps):
        if not isinstance(step, dict) or "place" not in step:
            problems.append(f"{where}[{n}]: a step is an object with a place")
        elif "token" in step and not _masked(step["token"]):
            problems.append(f"{where}[{n}].token: {step['token']!r} must be masked")
    return problems


def _unsafe(value, path: str, top: bool = False, still: bool = False) -> list[str]:
    problems = []
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}"
            if still and key in CLOCK_INSTANTS:
                continue  # on a clock that stands still, an instant reads alike in every runtime
            if key == "value":
                continue  # a token's own JSON (get_token): the net's data, the same in both
            if key in ("controls", "style"):
                continue  # what the net declares (§5.1), labels included: the same in both
            if key == "path":
                problems.extend(_unsafe_path(item, here))
            elif key == "subnet_marking_stamps":
                # Subnet place names, the net's own, each to a stamp, the runtime's (§12.7).
                if not isinstance(item, dict) or any(stamp not in NUMBER_MASKS for stamp in item.values()):
                    problems.append(f"{here}: every stamp in it must be one of {sorted(NUMBER_MASKS)}")
            elif key == "fill":
                if not _hex(item):
                    problems.append(f"{here}: a shared transcript carries a fill only as #rrggbb")
            elif key == "error" and isinstance(item, str):
                # A failure's text (``failed``, a log entry): the runtime's own words.
                if item not in STRING_MASKS:
                    problems.append(f"{here}: {item!r} must be one of {sorted(STRING_MASKS)}")
            elif key in COUNTED_KEYS:
                if not _is_number(item):
                    problems.append(f"{here}: {item!r} must be the number itself")
            elif key in MASKED_KEYS and item not in MASKED_KEYS[key]:
                problems.append(f"{here}: {item!r} must be one of {sorted(MASKED_KEYS[key])}")
            elif key in ("id", "nested_id") and not top and not (item == "<id>" or _capture_name(item)):
                problems.append(f"{here}: {key} {item!r} must be masked")
            else:
                problems.extend(_unsafe(item, here, still=still))
    elif isinstance(value, list):
        for n, item in enumerate(value):
            problems.extend(_unsafe(item, f"{path}[{n}]", still=still))
    return problems


@pytest.mark.parametrize("path", TRANSCRIPTS, ids=[path.stem for path in TRANSCRIPTS])
def test_transcript_is_shared_safe(path: Path):
    """Every token id, stamp, label, duration, time, type name, failure's
    ``error`` and ``error_type`` and ``detail`` masked, and a ``fill`` only as a hex ``#rrggbb`` (§11),
    so the Rust runner can replay it too."""
    transcript = load_transcript(path)
    problems = []
    clock = NO_CLOCK
    for index, exchange in enumerate(transcript["exchanges"]):
        clock = clock_after(exchange["send"], answered(exchange["expect"]), clock)
        for n, line in enumerate(exchange["expect"]):
            problems.extend(_unsafe(line, f"exchange {index} line {n}", top=True, still=stands_still(clock)))
    assert not problems, f"{path.name}:\n" + "\n".join(problems)


def _running_told(line: dict) -> list[tuple]:
    """``(running, running_stamp)`` as a line says them (§4): in a notification, once more
    in the event a ``nested`` wraps, in a result and in an ``overtaken``'s ``data``. None for
    a line that says neither."""
    body = next((line[key] for key in ("params", "result") if key in line), line.get("error", {}).get("data", {}))
    said = [(body.get("running"), body.get("running_stamp"))] if body.keys() & {"running", "running_stamp"} else []
    return said + (_running_told(_event(line)) if _event(line) else [])


def _out_of_step(transcript: dict) -> list[str]:
    """Where a transcript's ``running_stamp`` is not the count of the changes of ``running``
    from 0 at rest (§4): from line to line it rises by one where ``running`` changes and
    stays where it does not, a ``nested`` and the event it wraps saying the same."""
    problems = []
    last = (False, 0)
    for index, exchange in enumerate(transcript["exchanges"]):
        for n, line in enumerate(exchange["expect"]):
            for running, stamp in _running_told(line):
                expected = last[1] + (running != last[0])
                if stamp != expected:
                    problems.append(f"exchange {index} line {n}: running {running} at {stamp!r}, not {expected}")
                last = (running, stamp)
    return problems


@pytest.mark.parametrize("path", TRANSCRIPTS, ids=[path.stem for path in TRANSCRIPTS])
def test_a_transcripts_running_stamp_rises_where_running_changes_and_nowhere_else(path: Path):
    transcript = load_transcript(path)
    assert any(_running_told(line) for exchange in transcript["exchanges"] for line in exchange["expect"])
    problems = _out_of_step(transcript)
    assert not problems, f"{path.name}:\n" + "\n".join(problems)


def test_a_transcript_with_one_stamp_altered_is_out_of_step():
    """Whichever it is: a notification's, inside a ``nested``, a result's or an
    ``overtaken``'s; and so is one whose ``running`` is."""
    pair = {"running": True, "running_stamp": 1}
    event = {"method": "landed", "params": {**pair}}
    transcript = {"exchanges": [
        {"expect": [{"method": "reloaded", "params": {"running": False, "running_stamp": 0}},
                    {"id": "1", "result": {"running": False, "running_stamp": 0}}]},
        {"expect": [{"id": "2", "result": {**pair}}, {"method": "nested", "params": {"event": event, **pair}}]},
        {"expect": [{"id": "3", "error": {"code": "overtaken", "data": {"last_applied": 2, **pair}}}]},
        {"expect": [{"id": "4", "error": {"code": "not_enabled"}}, {"id": "5", "result": {"status": "ok"}}]},
        {"expect": [{"id": "6", "result": {"running": False, "running_stamp": 2}}]},
    ]}
    assert _out_of_step(transcript) == []

    def pairs(value) -> list[dict]:
        inside = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
        return [value] * (isinstance(value, dict) and "running" in value) + [each for item in inside for each in pairs(item)]

    assert len(pairs(transcript)) == 7
    for said in pairs(transcript):
        kept = dict(said)
        for altered in ({"running_stamp": kept["running_stamp"] + 1}, {"running_stamp": kept["running_stamp"] - 1},
                        {"running": not kept["running"]}):
            said.update(altered)
            assert _out_of_step(transcript), altered
            said.update(kept)
    assert _out_of_step(transcript) == []


# --- the harness itself --------------------------------------------------------------------


def test_the_masks():
    b: dict = {}
    assert matches({"a": "<time>", "b": "<ms>"}, {"a": "x", "b": 1.5}, b)
    assert not matches({"a": "<ms>"}, {"a": "1"}, b)
    assert not matches({"a": "<stamp>"}, {"a": True}, b), "a boolean is not a number"
    assert not matches({"a": 1}, {"a": 1, "b": 2}, b), "exact keys"
    assert matches(0, 0.0, b)
    assert not matches(1, True, b) and not matches(True, 1, b)
    assert matches({"d": "<any>"}, {"d": {"x": [1, 2]}}, b)
    assert not matches([1, 2], [2, 1], b), "an array in order, a topology's arcs included"
    assert not matches({"<unordered>": [1, 2]}, [2, 1], b), "no mask matches an array in any order"


def test_captures():
    b: dict = {}
    assert matches(["<id:x>", "<id:x>"], ["7", "7"], b) and b == {"x": "7"}
    assert not matches("<id:x>", "8", b), "bound already"
    assert not matches(["<id:y>", "<id:y>"], ["1", "2"], b) and "y" not in b, "a failed match binds nothing"
    assert substitute({"id": "<id:x>", "n": ["<id:x>"]}, b, "here") == {"id": "7", "n": ["7"]}


CABIN = [{"place": "P", "token": "1", "net": "c"}]


def test_a_path_names_its_tokens_by_captures():
    """§11, version 2: a path is a list of steps, and a step's token id is a
    capture like any other, substituted whole in a ``send``; a capture inside a
    longer string is no capture, and is sent as written."""
    b = {"bus": "7"}
    sent = substitute({"path": [{"place": "Depot", "token": "<id:bus>", "net": "cabin"}]}, b, "here")
    assert sent == {"path": [{"place": "Depot", "token": "7", "net": "cabin"}]}
    assert substitute({"path": "transit/Depot/#<id:bus>/cabin"}, b, "here") == {"path": "transit/Depot/#<id:bus>/cabin"}
    assert matches({"path": [{"place": "Depot", "token": "<id:bus>", "net": "cabin"}]},
                   {"path": [{"place": "Depot", "token": "7", "net": "cabin"}]}, b)
    assert not matches({"path": [{"place": "Depot", "token": "<id:bus>", "net": "cabin"}]},
                       {"path": [{"place": "Depot", "token": "8", "net": "cabin"}]}, b), "bound already"
    assert not matches("<path>", "transit/Depot/#7/cabin", b), '"<path>" is no mask: a literal string'
    assert not matches("<path>", [{"place": "Depot", "token": "7", "net": "cabin"}], b)


def test_a_shared_path_masks_its_token_ids():
    masked = {"path": [{"place": "Depot", "token": "<id:bus>", "net": "cabin"}, {"place": "Level 3"}]}
    assert not _unsafe(masked, "x")
    assert _unsafe({"path": [{"place": "Depot", "token": "17", "net": "cabin"}]}, "x")
    assert _unsafe({"path": "<path>"}, "x"), "a path is no longer text"
    assert not _unsafe({"path": []}, "x")


def test_a_shared_fill_is_hex_and_controls_and_styles_are_pinned():
    """A token's fill is shared only as ``#rrggbb`` in lowercase, which both runtimes
    give alike (§11): on a token, an ``added``, and a produced
    entry. ``topology.controls`` and a place's ``style``, whose ``fill`` is a rule
    and no colour, are the net's declaration and are pinned as they stand, labels
    included."""
    assert not _unsafe({"fill": "#ff6347"}, "x", top=True)
    assert _unsafe({"fill": "red"}, "x", top=True) and _unsafe({"fill": "#FF6347"}, "x", top=True)

    def produced(**rest):
        return {"produced": [{"arc": "light", "place": "Light", "id": "<id:light>", "label": "<label>", **rest}]}

    assert not _unsafe(produced(fill="#32cd32"), "x") and not _unsafe(produced(keys={"k": 1}), "x")
    assert _unsafe(produced(fill="green"), "x") and _unsafe(produced(label="green"), "x")
    assert _unsafe({"produced": [{"arc": "light", "place": "Light", "id": "2", "label": "<label>"}]}, "x")
    assert _unsafe({"consumed": [{"arc": "light", "place": "Light", "id": "2"}]}, "x"), "a log entry's token id is masked"
    assert not _unsafe({"consumed": [{"arc": "light", "place": "Light", "id": "<id:light>"}], "produced": []}, "x")
    assert not _unsafe({"topology": {"controls": [{"name": "car", "label": "+ Car", "kind": "text"}]}}, "x")
    assert not _unsafe({"topology": {"places": [{"name": "Light", "style": {"fill": "token"}}]}}, "x")


def test_the_recorder_keeps_a_hex_fill_the_controls_and_the_styles():
    from tests.record_transcript import Masker

    masker = Masker()
    line = masker.line({"method": "landed", "params": {
        "firing": 3, "transition": "Change",
        "produced": [{"arc": "light", "place": "Light", "id": "2", "label": "'green'", "fill": "#32cd32"}],
        "duration_ms": 0.1, "marking_stamp": 2, "running": False,
    }})
    assert line["params"]["firing"] == 3, "a firing's id is the same in every runtime"
    assert line["params"]["produced"] == [
        {"arc": "light", "place": "Light", "id": "<id:green>", "label": "<label>", "fill": "#32cd32"},
    ]
    controls = [{"name": "car", "label": "+ Car", "kind": "text", "node": "Waiting"}]
    places = [{"name": "Light", "serializable": True, "style": {"fill": "token"}}]
    state = masker.line({"id": "3", "result": {"topology": {"controls": controls, "places": places}}})
    assert state["result"]["topology"]["controls"] == controls
    assert state["result"]["topology"]["places"] == places, "a place's style is the net's, its fill no colour"
    with pytest.raises(ValueError, match="#rrggbb"):
        masker.line({"method": "added", "params": {"place": "P", "id": "9", "label": "x", "fill": "red"}})


def test_the_recorder_masks_a_path_step_by_step_and_keeps_the_names_it_re_records():
    from tests.record_transcript import Masker

    masker = Masker()
    cabin = [{"place": "Depot", "token": "17", "net": "cabin"}]
    state = masker.line({"id": "2", "result": {"marking": {"places": {"Depot": {"count": 1, "tokens": [
        {"id": "17", "label": '{"name": "Bus 1"}', "nets": [
            {"name": "cabin", "nested_id": "3", "path": cabin, "marking_stamp": 2, "count": 0},
        ]},
    ]}}}}})
    bus = state["result"]["marking"]["places"]["Depot"]["tokens"][0]
    assert bus["id"] == "<id:bus>"
    assert bus["nets"] == [{"name": "cabin", "nested_id": "<id:bus_cabin>",
                            "path": [{"place": "Depot", "token": "<id:bus>", "net": "cabin"}],
                            "marking_stamp": "<stamp>", "count": 0}]
    moved = masker.line({"method": "nested", "params": {
        "path": [{"place": "In Transit", "token": "21", "net": "cabin"}], "nested_id": "3",
        "event": {"method": "param_changed", "params": {"param": "stopped", "marking_stamp": 1, "running": False}},
        "marking_stamp": 4, "running": False}})
    assert moved["params"]["path"] == [{"place": "In Transit", "token": "<id>", "net": "cabin"}], \
        "a token first seen in a path is masked, and named where its label is seen"
    assert moved["params"]["nested_id"] == "<id:bus_cabin>"

    keeper = Masker()
    old = {"method": "added", "params": {"place": "Receiving", "id": "<id:new>", "label": "<label>",
                                         "marking_stamp": "<stamp>", "running": False}}
    line = keeper.line({"method": "added", "params": {"place": "Receiving", "id": "9", "label": "{}",
                                                      "marking_stamp": 3, "running": False}}, old=old)
    assert line["params"]["id"] == "<id:new>" and keeper.bindings["new"] == "9", "the re-recorded name is kept"
    plain = keeper.line({"method": "removed", "params": {"place": "Receiving", "id": "9", "marking_stamp": 4,
                                                         "running": False}},
                        old={"method": "removed", "params": {"place": "Receiving", "id": "<id>"}})
    assert plain["params"]["id"] == "<id>", "and so is a plain mask"


def test_the_recorder_writes_arcs_in_the_runners_order():
    """§5.1, §11: a topology's arcs are written as the runner lists them, whatever
    order the re-recorded transcript gave, and so are the two sides of a
    ``same_key`` guard."""
    from tests.record_transcript import Masker

    alone = {"name": "call", "place": "Calls", "transition": "Call", "direction": "in", "does": "take"}
    lady = {"name": "lady", "place": "Floor", "transition": "Dance", "direction": "in", "does": "take",
            "filter": {"function": "equal", "key": "role", "value": "lady"}}
    gentleman = {**lady, "name": "gentleman", "filter": {"function": "equal", "key": "role", "value": "gentleman"}}
    read = {"name": "band", "place": "Band", "transition": "Dance", "direction": "in", "does": "read"}
    hush = {"name": "hush", "place": "Calls", "transition": "Dance", "direction": "in", "does": "inhibit", "count": 1}
    out = {"name": "couple", "place": "Couples", "transition": "Dance", "direction": "out"}
    arcs = [alone, lady, gentleman, read, hush, out]
    topology = {"places": [], "transitions": [], "arcs": arcs}
    assert Masker().field("arcs", arcs, topology, "", None) == arcs
    old = [out, gentleman, lady, read, alone]
    assert Masker().field("arcs", arcs, topology, "", None, old=old) == arcs, "the runner's order, not the old one"

    guard = {"function": "same_key", "arcs": [{"arc": "order", "key": "courier"}, {"arc": "courier", "key": "name"}]}
    assert Masker().field("arcs", guard["arcs"], guard, "", None) == guard["arcs"]


def test_a_shared_transcript_masks_a_failures_error():
    """A failure's ``error`` is the runtime's own text (Python ``"Type: message"``,
    Rust the error's ``Display``), masked like a ``message`` (§11);
    an error response's ``error`` is an object, whose ``message`` is masked."""
    from tests.record_transcript import Masker

    assert not _unsafe({"error": "<label>"}, "x")
    assert _unsafe({"error": "Cracked: Cracked bowl broke"}, "x")
    assert not _unsafe({"error": {"message": "<label>", "code": "invalid_params"}}, "x", top=True)
    failed = Masker().line({"method": "failed", "params": {
        "firing": 1, "transition": "Glaze", "kind": "transition_function", "error": "Cracked: Cracked bowl broke",
        "put_back": [{"arc": "cup", "place": "Bench", "id": "1"}], "marking_stamp": 3, "running": False}})
    assert failed["params"]["error"] == "<label>"
    assert failed["params"]["put_back"] == [{"arc": "cup", "place": "Bench", "id": "<id:bench>"}]
    refused = Masker().line({"id": "4", "error": {"message": "no such place", "code": "unknown_place"}})
    assert refused["error"] == {"message": "<label>", "code": "unknown_place"}


def test_a_shared_transcript_masks_the_time_of_a_reservation_as_it_masks_a_launch():
    """``reserved_at`` is a time, masked as ``launched_at`` is (§7.1, §11)."""
    from tests.record_transcript import Masker

    assert _unsafe({"reserved_at": "2026-12-11T09:00:00.000Z"}, "x")
    assert not _unsafe({"reserved_at": "<time>"}, "x")
    reserved = Masker().line({"method": "reserved", "params": {
        "firing": 1, "transition": "Hold", "reserved_at": "2026-12-11T09:00:00.000Z", "tokens": [],
        "marking_stamp": 3, "running": False}})
    assert reserved["params"]["reserved_at"] == "<time>"


def test_a_shared_transcript_masks_the_reading_of_a_clock_that_moves():
    """A real clock's ``now``, in a state and in a ``clock`` notification, is a time,
    masked as ``launched_at`` is (§5, §11)."""
    from tests.record_transcript import Masker

    instant = "2026-12-12T09:00:00.000Z"
    assert _unsafe({"clock": {"kind": "real", "now": instant}}, "x")
    assert not _unsafe({"clock": {"kind": "real", "now": "<time>"}}, "x")
    state = Masker().line({"id": "2", "result": {"running": False, "clock": {"kind": "real", "now": instant}}})
    assert state["result"]["clock"] == {"kind": "real", "now": "<time>"}
    told = Masker().line({"method": "clock", "params": {"now": instant, "rate": 1, "marking_stamp": 0,
                                                         "running": False}})
    assert told["params"]["now"] == "<time>" and told["params"]["rate"] == 1


def test_a_shared_transcript_writes_the_instants_of_a_clock_that_stands_still_as_they_are():
    """A simulated clock at rate 0, as ``load`` chose it, ``set_clock_rate`` set it and
    ``reset`` made it again, reads alike in every runtime: its instants are written
    as they are (§11). A request refused changes nothing."""
    from tests.record_transcript import Masker

    instant = "2026-12-12T09:00:00.000Z"
    load = {"method": "load", "params": {"net": "chain", "clock": {"kind": "simulated", "start": instant}}}
    still = clock_after(load, True, NO_CLOCK)
    assert stands_still(still)
    assert not stands_still(NO_CLOCK)
    assert not stands_still(clock_after(load, False, NO_CLOCK)), "a load refused chose nothing"
    sixty = {"method": "load", "params": {"clock": {"kind": "simulated", "start": instant, "rate": 60}}}
    assert not stands_still(clock_after(sixty, True, NO_CLOCK))
    assert not stands_still(clock_after({"method": "load", "params": {"clock": {"kind": "real"}}}, True, still))
    moving = clock_after({"method": "set_clock_rate", "params": {"rate": 1}}, True, still)
    assert not stands_still(moving)
    assert stands_still(clock_after({"method": "set_clock_rate", "params": {"rate": 1}}, False, still))
    assert stands_still(clock_after({"method": "reset"}, True, moving)), "a reset makes it again as loaded"
    assert stands_still(clock_after({"method": "set_clock_rate", "params": {"rate": 0}}, True, moving))
    assert not stands_still(clock_after({"method": "set_clock_rate", "params": {"rate": 0}}, True, NO_CLOCK)), (
        "a real clock has no rate"
    )
    assert answered([{"method": "clock", "params": {}}, {"id": "3", "result": {"now": instant}}])
    assert not answered([{"id": "3", "error": {"message": "no", "code": "due_first"}}])

    line = {"id": "2", "result": {
        "running": False, "clock": {"kind": "simulated", "now": instant, "rate": 0},
        "transitions": {"T": {"reserved": [{"firing": 1, "reserved_at": instant, "tokens": []}],
                              "in_flight": [{"firing": 2, "launched_at": instant, "tokens": []}]}},
        "progress": {"last_progress_at": instant}, "abandoned": [],
    }}
    assert _unsafe(line, "x", top=True), "on a clock that moves they are masked"
    assert not _unsafe(line, "x", top=True, still=True)
    masker = Masker()
    masker.still = True
    assert masker.line(line)["result"]["clock"] == {"kind": "simulated", "now": instant, "rate": 0}
    kept = masker.line(line)["result"]["transitions"]["T"]
    assert (kept["reserved"][0]["reserved_at"], kept["in_flight"][0]["launched_at"]) == (instant, instant)
    masker.still = False
    assert masker.line(line)["result"]["clock"]["now"] == "<time>"


def test_a_shared_transcript_masks_the_type_of_the_failure_a_run_stopped_on():
    """``execution_stopped``'s ``error_type`` is the runtime's own name for the
    failure (Python the exception's class, Rust ``"error"``), masked like its
    ``message`` (§11)."""
    from tests.record_transcript import Masker

    assert not _unsafe({"error_type": "<label>"}, "x")
    assert _unsafe({"error_type": "TwoLeftFeet"}, "x")
    stopped = Masker().line({"method": "execution_stopped", "params": {
        "reason": "transition_failed", "error_type": "TwoLeftFeet", "message": "Fred treads on Eve's toes",
        "marking_stamp": 8, "running": False}})
    assert stopped["params"] == {"reason": "transition_failed", "error_type": "<label>", "message": "<label>",
                                 "marking_stamp": "<stamp>", "running": False}


def test_a_shared_transcript_masks_what_a_net_waits_for_but_what_is_due():
    """A ``waiting`` object's ``words`` are each runtime's sentence, masked as a label;
    its ``at`` an instant, masked unless the clock stands still; its ``what`` says what
    is due, kept; its token's id and the ids on its paths are captures (§5, §11). A
    ``due`` is an instant wherever it stands, in a clock wait too."""
    from tests.record_transcript import Masker

    clock = {"kind": "clock", "words": "<label>", "at": "<time>", "what": "fire", "transition": "Ring",
             "switched_off": False}
    assert not _unsafe({"waiting": clock}, "x")
    assert _unsafe({"waiting": {**clock, "words": "waits for the clock: ..."}}, "x")
    assert _unsafe({"waiting": {**clock, "at": "2026-12-12T09:00:10.000Z"}}, "x")
    assert not _unsafe({"waiting": {**clock, "at": "2026-12-12T09:00:10.000Z"}}, "x", still=True)
    assert _unsafe({"due": "fire"}, "x"), "a transition's due is an instant"
    assert _unsafe({"waiting": {**clock, "due": "fire"}}, "x"), "and so is a due in a clock wait"
    assert Masker().line({"method": "idle", "params": {"waiting": {**clock, "due": "fire"}}})["params"]["waiting"][
        "due"] == "<time>"
    masker = Masker()
    stopped = masker.line({"method": "execution_stopped", "params": {
        "reason": "waiting", "marking_stamp": 3, "running": False, "waiting": {
            "kind": "free_token", "words": "transition 'Change' waits for a free token: ...", "transition": "Change",
            "token": {"place": "Light", "id": "2"}, "use": "take",
            "holder": {"firing": 1, "transition": "Look", "state": "reads"},
            "clock": {**clock, "words": "w", "at": "2026-12-12T09:00:10.000Z"},
        }}})
    waiting = stopped["params"]["waiting"]
    assert waiting["words"] == "<label>" and waiting["token"] == {"place": "Light", "id": "<id:light>"}
    assert waiting["clock"] == clock, "at masked on a clock that moves, what is due kept"
    masker.still = True
    told = masker.line({"method": "idle", "params": {"idle_since": "2026-12-12T09:00:00.000Z", "waiting": {
        **clock, "words": "w", "at": "2026-12-12T09:00:10.000Z"}}})
    assert told["params"]["waiting"]["at"] == "2026-12-12T09:00:10.000Z" and told["params"]["waiting"]["what"] == "fire"


def test_the_recorder_names_a_hidden_inject_after_its_token():
    """An ``inject`` whose token the filter hides is told as ``hidden``, so its
    answer is the first line to name the id: it is named after the token sent."""
    from tests.record_transcript import Masker

    masker = Masker()
    masker.injected = {"name": "Merlot", "years": 0}
    answer = masker.line({"id": "6", "result": {"status": "injected", "id": "2", "marking_stamp": 5}})
    assert answer["result"]["id"] == "<id:merlot>"


def test_the_recorder_names_an_object_without_a_name_by_its_first_text():
    """A token's ``name``, ``kind`` or ``id`` names it; an object with none of them
    is named by its first text field (an order after its item)."""
    from tests.record_transcript import readable

    assert readable('{"item": "Lamp", "courier": "Cleo"}') == "lamp"
    assert readable('{"courier": "Ben", "name": "Ada"}') == "ada"
    assert readable('{"years": 3}') is None


def test_a_shared_transcript_masks_the_stamps_across_a_port():
    masked = {"subnet_marking_stamps": {"Level 1": "<stamp>"}, "outer_marking_stamp": "<stamp>"}
    assert not _unsafe(masked, "x")
    assert _unsafe({"subnet_marking_stamps": {"Level 1": 8}}, "x")
    assert _unsafe({"outer_marking_stamp": 8}, "x")


def test_a_shared_transcript_holds_the_running_stamp_as_a_number():
    """Both runtimes change ``running`` at the same line (§4), so its stamp stands
    unmasked beside it, in a notification, inside a ``nested`` and in a result."""
    from tests.record_transcript import Masker

    pair = {"running": True, "running_stamp": 3}
    assert not _unsafe({"marking_stamp": "<stamp>", **pair}, "x")
    for mask in ("<stamp>", ANY):
        assert _unsafe({**pair, "running_stamp": mask}, "x")
    masker = Masker()
    event = {"method": "param_changed", "params": {"param": "stopped", "marking_stamp": 1, **pair}}
    told = masker.line({"method": "nested", "params": {
        "path": [{"place": "Level 1"}], "nested_id": "7", "event": event, "marking_stamp": 4, **pair}})
    kept = {"marking_stamp": "<stamp>", **pair}
    assert told["params"].items() >= kept.items() and told["params"]["event"]["params"].items() >= kept.items()
    assert masker.line({"id": "4", "result": {"status": "stopped", "marking_stamp": 4, **pair}})["result"] == {
        "status": "stopped", **kept,
    }


def test_a_shared_transcript_holds_the_last_number_applied_as_a_number():
    """An ``overtaken`` answer's ``last_applied`` is a number the transcript sent (§6.7),
    so it stands unmasked, as the ``running_stamp`` beside it does."""
    from tests.record_transcript import Masker

    data = {"last_applied": 2, "running": True, "running_stamp": 3}
    assert not _unsafe({"data": data}, "x")
    for mask in ("<stamp>", ANY):
        assert _unsafe({"data": {**data, "last_applied": mask}}, "x")
    refused = {"id": "20", "error": {"message": "overtaken", "code": "overtaken", "data": data}}
    assert Masker().line(refused)["error"] == {"message": "<label>", "code": "overtaken", "data": data}


def test_the_recorder_names_a_ports_tokens_in_their_subnet():
    """A port's ids are its subnet's (§12.7): the net around it names a token there
    by the pair, and the recorder names that token in the subnet, so the same token
    has one capture in both views and a token of the outer net with the same id
    has another; a subnet's nested id is named after its subnet place."""
    from tests.record_transcript import Masker

    masker = Masker()
    state = masker.line({"id": "3", "result": {"marking": {"places": {
        "Door": {"count": 1, "tokens": [{"id": "1", "label": '{"name": "Ada"}'}]},
        "Level 1": {"subnet": {"nested_id": "7", "path": [{"place": "Level 1"}], "marking_stamp": 3, "count": 1},
                    "ports": {"Lobby": {"count": 1, "tokens": [{"id": "1", "label": '{"name": "Bo"}'}]}}},
    }}}})
    places = state["result"]["marking"]["places"]
    assert places["Door"]["tokens"][0]["id"] == "<id:ada>"
    assert places["Level 1"]["subnet"]["nested_id"] == "<id:level_1>"
    assert places["Level 1"]["subnet"]["marking_stamp"] == "<stamp>"
    assert places["Level 1"]["ports"]["Lobby"]["tokens"][0]["id"] == "<id:level_1_bo>"
    told = masker.line({"method": "launched", "params": {
        "firing": 2, "transition": "Climb",
        "tokens": [{"arc": "climber", "place": "Level 1", "port": "Lobby", "id": "1", "does": "take"}],
        "subnet_marking_stamps": {"Level 1": 3}, "marking_stamp": 4, "running": False}})
    assert told["params"]["tokens"] == [
        {"arc": "climber", "place": "Level 1", "port": "Lobby", "id": "<id:level_1_bo>", "does": "take"},
    ]
    logged = masker.line({"id": "4", "result": {"entries": [{
        "seq": 1, "firing": 2, "transition": "Climb",
        "consumed": [{"arc": "climber", "place": "Level 1", "port": "Lobby", "id": "1"}], "produced": []}]}})
    assert logged["result"]["entries"][0]["consumed"] == [
        {"arc": "climber", "place": "Level 1", "port": "Lobby", "id": "<id:level_1_bo>"},
    ]
    assert told["params"]["subnet_marking_stamps"] == {"Level 1": "<stamp>"}
    added = masker.line({"method": "added", "params": {"place": "Level 1", "port": "Lobby", "id": "2",
                                                       "label": '{"name": "Cy"}', "marking_stamp": 5,
                                                       "running": False}})
    assert added["params"]["id"] == "<id:level_1_cy>"
    inside = masker.line({"method": "nested", "params": {
        "path": [{"place": "Level 1"}], "nested_id": "7",
        "event": {"method": "added", "params": {"place": "Lobby", "id": "2", "label": "x", "outer_marking_stamp": 6,
                                                "marking_stamp": 3, "running": False}},
        "marking_stamp": 6, "running": False}})
    assert inside["params"]["event"]["params"]["id"] == "<id:level_1_cy>", "the same token, told by the subnet"
    assert inside["params"]["event"]["params"]["outer_marking_stamp"] == "<stamp>"


# --- over pipes ----------------------------------------------------------------------------


class Process:
    """``python -m petritype.runner`` on the conformance nets, with the heartbeat
    pushed out of the way (heartbeat lines are skipped anyway)."""

    patience = PROCESS_TIMEOUT  # the most seconds a line is waited for

    def __init__(self, net: str):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
        env["PETRITYPE_RUNNER_HEARTBEAT_MS"] = "3600000"
        env["PYTHONUNBUFFERED"] = "1"
        modules = ["--module", NET_MODULES[net]]
        self.process = subprocess.Popen(
            [sys.executable, "-m", "petritype.runner", *modules],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT, env=env,
        )
        self.lines: queue.Queue = queue.Queue()
        self.stderr = bytearray()
        self.readers = [
            threading.Thread(target=self._read_stdout, daemon=True), threading.Thread(target=self._read_stderr, daemon=True),
        ]
        for reader in self.readers:
            reader.start()

    def _read_stdout(self):
        for raw in iter(self.process.stdout.readline, b""):
            self.lines.put(json.loads(raw))
        self.lines.put(None)

    def _read_stderr(self):
        for chunk in iter(lambda: self.process.stderr.read1(65536), b""):
            self.stderr += chunk

    def send(self, line: dict) -> None:
        self.process.stdin.write((json.dumps(line) + "\n").encode())
        self.process.stdin.flush()

    def next_line(self, awaited: str = "a line"):
        """The next line that is not a ``heartbeat``; ``None`` at end of output. ``awaited`` says
        what is waited for, should it never come."""
        while True:
            try:
                line = self.lines.get(timeout=self.patience)
            except queue.Empty as err:
                raise AssertionError(
                    f"{awaited} did not come within {self.patience}s; stderr:\n{self.stderr.decode()}"
                ) from err
            if line is None or line.get("method") != "heartbeat":
                return line

    def read(self, expected: list[dict]) -> list[dict]:
        """As many lines as ``expected``, and more while they leave more firings in flight
        than those of ``expected`` do."""
        lines: list[dict] = []
        leaves = len(in_flight(expected))
        while len(lines) < len(expected) or len(in_flight(lines)) > leaves:
            line = self.next_line(
                f"line {len(lines)}, {json.dumps(expected[len(lines)])}," if len(lines) < len(expected)
                else "the end of a firing that no line expected"
            )
            assert line is not None, f"stdout closed early; saw {lines}; stderr:\n{self.stderr.decode()}"
            lines.append(line)
        return lines

    def close(self) -> list[dict]:
        """Close stdin and return whatever else the process wrote, once it has ended
        (``end``)."""
        self.process.stdin.close()
        rest = []
        while (line := self.next_line()) is not None:
            rest.append(line)
        self.process.wait(timeout=PROCESS_TIMEOUT)
        self.end()
        return rest

    def end(self) -> None:
        """Kill the process if it still runs, and once it has ended and its readers have
        read its output to the end, close the three pipes, so that none is left open."""
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=PROCESS_TIMEOUT)
        for reader in self.readers:
            reader.join()
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            pipe.close()


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("name", OVER_PIPES)
def test_a_transcript_over_pipes(name: str):
    """The owner-level replay and the real process agree, on a transcript whose
    firings arrive after the response that set them off, on the nested one, and on
    the two over the arcs that accept an empty place. Every warning is an error
    here, so that a pipe left open fails the case (``Process.end``)."""
    path = TRANSCRIPTS_FOLDER / name
    transcript = load_transcript(path)
    runner = Process(transcript["net"])
    try:
        bindings: dict = {}
        for index, exchange in enumerate(transcript["exchanges"]):
            line = request(exchange, index, bindings, f"{path.name}, exchange {index}")
            runner.send(line)
            expected = exchange["expect"]
            actual = runner.read(expected)
            check_exchange(f"{path.name} over pipes", index, line["method"], expected, actual, bindings)
        assert runner.close() == [], "lines after the last exchange"
        assert runner.process.returncode == 0
    finally:
        runner.end()
