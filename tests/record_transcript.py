"""Record a shared protocol transcript (PROTOCOL.md §11) over pipes.

Runs ``python -m petritype.runner --module <the net's conformance module>`` (the
one ``tests/test_protocol_transcripts.py`` replays it against), sends each
request in turn, collects every line it caused (its notifications and its
response, in order, then whatever else arrives before the runner falls quiet,
which is how a ``start``'s firings are caught) and masks them as a transcript
shared across runtimes must be masked. The result replays through the owner and
over pipes with no hand edits.

Usage::

    uv run python tests/record_transcript.py SCENARIO.json -o tests/protocol/NN_name.json

``SCENARIO`` is ``{"net", "params", "sends": [...]}`` or an existing transcript,
whose sends are taken and whose expects are recorded afresh, so a transcript is
re-recorded in place by naming it twice. A send is a request without its id; the
recorder numbers them ``"1"``, ``"2"``, ... as the harness does. ``"<id:NAME>"``
in a send stands for the string an earlier line bound to ``NAME``, as a whole
value: a path names its tokens step by step
(``[{"place": "Depot", "token": "<id:bus>", "net": "cabin"}]``, §12.1).

Masking, per §11: every token id becomes an ``"<id:NAME>"`` capture, named
readably from the token's label (or its JSON, or failing both its place) and
qualified by its place when the name is taken (``ada``, ``bus_ada`` once it is in
the bus's cabin, ``bus_ada_seats``, ``ada_arrived``; ``bus``, ``bus_in_transit``,
``bus_central``); a token of an inner net is named after the vehicle, or
whatever token, holding it. The first occurrence binds; later ones reuse. A
nested id is a capture named after its holder and its name there
(``bus_cabin``), and a subnet's after its subnet place (``level_1``, PROTOCOL.md
§12.7). A port place's tokens carry their subnet's ids, so a token the net around
the subnet names by ``port`` beside ``place`` is named in the subnet, where its id
was minted (``level_1_ada``): the same token has the same capture in both views. A
firing's id (``firing``) is kept as it is: both runtimes count alike. A path is
kept as the list of steps it is, its place and net names as they stand and each
step's token id the capture of that token, or
``"<id>"`` where the token has not been named yet (a path is no place to name
one: the token is named where its label is seen). A token that an ``inject``'s
answer is the first line to name, one the connection's filter hid, is named after
the token the ``inject`` sent. Every ``marking_version`` and
``outer_marking_version``, and every version in ``subnet_marking_versions``, is
``"<version>"``; every ``label``, ``type_name``, ``message``, ``runtime`` and
``runtime_version``, every ``error`` that is text (a failure's, in ``failed``
and in a log entry), every ``error_type`` (``execution_stopped``'s) and the
``words`` of what a net waits for, ``"<label>"``; every ``duration_ms``
``"<ms>"``; every time ``"<time>"``, a clock's ``now`` and the ``at`` of a net that
waits for the clock among them (not its ``due``, which says what is due), unless the
clock stands still (a simulated clock at rate 0, as
``load`` chose it, ``set_clock_rate`` set it and ``reset`` made it again), whose
instants are written as they are; every
``detail`` ``"<any>"``. A topology's ``arcs`` stand in the runner's order, which
both runtimes give (§5.1). ``topology.controls`` is kept as it stands, labels
included: it is what the net declares, the same in every runtime. A ``fill`` is
kept too, and must be a hex ``"#rrggbb"`` (lowercase), which every runtime gives
alike (§11); a colour spelt any other way cannot be shared and stops the
recording: change the scenario.

Re-recording a transcript keeps what it chose: where the line it expected for
the same line in the same exchange binds a capture, masks plainly with
``"<id>"`` or leaves a value unpinned with ``"<any>"``, the new line does the
same. The expected lines are matched to the new ones by kind, in order, so a
line the runner now adds or no longer sends moves no other. So the captures a
send names stay bound, and a re-recording differs only where the runner's
answer does. An exchange that expected the return of a function the engine
abandoned (``function_returned``, also wrapped in ``nested``) waits for as many
returns before it waits for quiet, as a reader over pipes waits for the lines it
expects, so where a return falls does not depend on how fast the machine is.

A ``reloaded`` line (``load``, ``reset``) starts the naming of token ids afresh,
since a new generation numbers its tokens anew; names already given stay bound.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import json
import queue
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.test_protocol_transcripts import (  # noqa: E402
    ANY, NET_MODULES, NO_CLOCK, Process, _capture_name, answered, clock_after, stands_still, substitute,
)

LABEL_KEYS = frozenset({
    "label", "type_name", "message", "error", "error_type", "runtime", "runtime_version", "words",
})
TIME_KEYS = frozenset({"started_at", "last_progress_at", "idle_since", "enabled_since", "due", "next_due", "at"})
HEX_COLOUR = re.compile(r"#[0-9a-f]{6}")
SETTLE_SECONDS = 0.2


def slug(text: str) -> str:
    """``"Bus 1"`` to ``"bus"``, ``"Arrived at Central"`` to ``"arrived_at_central"``,
    ``"Platform@Depot"`` to ``"platform_depot"``."""
    words = re.sub(r"[^0-9a-z]+", "_", text.lower()).strip("_")
    return re.sub(r"_\d+$", "", words)[:32] or "token"


def place_slug(text: str) -> str:
    """A place's name as a capture name, its number kept: ``"Level 1"`` to
    ``"level_1"``, so that two subnet places of one template stay apart."""
    return re.sub(r"[^0-9a-z]+", "_", text.lower()).strip("_")[:32] or "net"


def _port(value) -> tuple[str, str] | None:
    """``(place, port)`` when ``value`` names a port place by its pair: an object
    with a string ``place`` and a string ``port`` (§12.7)."""
    if isinstance(value, dict) and isinstance(value.get("place"), str) and isinstance(value.get("port"), str):
        return value["place"], value["port"]
    return None


def readable(label) -> str | None:
    """A name for a token from its label or its JSON value, or ``None``. An
    object is named by its ``name``, ``kind`` or ``id``, or failing those by its
    first text field (an order ``{item, courier}`` is named after its item)."""
    value = label
    if isinstance(label, str):
        for parse in (json.loads, ast.literal_eval):
            try:
                value = parse(label)
                break
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                continue
    if isinstance(value, dict):
        value = next(
            (value[key] for key in ("name", "kind", "id") if isinstance(value.get(key), (str, int))),
            next((item for item in value.values() if isinstance(item, str)), None),
        )
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return f"n{value}"
    return slug(str(value)) if isinstance(value, str) else None


def _get(old, key):
    """The value at ``key`` of the line a re-recording expected here, if any."""
    return old.get(key) if isinstance(old, dict) else None


def _at(old, index: int):
    """The element at ``index`` of the list a re-recording expected here, if any."""
    return old[index] if isinstance(old, list) and index < len(old) else None


def _kind(line) -> str:
    """What a line is, for matching an expected line to a new one: its notification
    (the one a ``nested`` wraps beside it), or the response to its request."""
    if not isinstance(line, dict):
        return ""
    if "method" in line:
        event = line.get("params", {}).get("event") if line["method"] == "nested" else None
        inner = event.get("method") if isinstance(event, dict) else None
        return f"{line['method']}:{inner}" if inner else line["method"]
    return f"{line.get('id')}:{'result' if 'result' in line else 'error'}"


def _matched(olds: list, lines: list) -> list:
    """For each new line, the line a re-recorded exchange expected for it, or
    ``None``: the two lists matched by kind, in order (``_kind``). An ``enabled``
    names no token and is where a change to the runner most often adds or drops a
    line, so it is left out of the matching and matched to nothing."""
    def kept(sequence: list) -> list[int]:
        return [index for index, line in enumerate(sequence) if not _kind(line).endswith("enabled")]

    old_at, new_at = kept(olds), kept(lines)
    matched: list = [None] * len(lines)
    matcher = difflib.SequenceMatcher(
        None, [_kind(olds[index]) for index in old_at], [_kind(lines[index]) for index in new_at], autojunk=False,
    )
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            matched[new_at[block.b + offset]] = olds[old_at[block.a + offset]]
    return matched


class Masker:
    """Masks the lines of one recording, naming token ids and nested ids as it goes.
    Each walk carries ``old``, the value a re-recorded transcript expected at the
    same position, whose captures and plain masks are kept (``_kept``)."""

    def __init__(self):
        self.bindings: dict[str, str] = {}   # capture name -> the string it stands for
        # The token an ``inject`` sent, which its answer names by id alone: the
        # name of a token no line before the answer showed (one a filter hid).
        self.injected = None
        # Whether the clock stands still, so that its instants are written as they are.
        self.still = False
        self.forget()

    def forget(self) -> None:
        """A new generation: token ids and nested ids are named afresh."""
        self.tokens: dict[tuple[str, str], str] = {}   # (net, token id) -> name
        self.stems: dict[tuple[str, str], str] = {}    # (net, token id) -> name before qualifying
        self.nets: dict[str, str] = {}                 # nested id -> name
        self.owners: dict[str, str] = {}               # nested id -> stem of the token holding it
        self.reached: dict[str, str] = {}              # a path, as JSON -> the nested id of the net it names
        self.paths: dict[str, list] = {}               # nested id -> the path it was seen at

    def _new_name(self, base: str, place: str | None) -> str:
        candidates = [base]
        if place:
            candidates.append(f"{base}_{slug(place)}")
        for candidate in candidates:
            if candidate not in self.bindings:
                return candidate
        number = 2
        while f"{candidates[-1]}_{number}" in self.bindings:
            number += 1
        return f"{candidates[-1]}_{number}"

    def _kept(self, old, value: str) -> str | None:
        """The capture name the re-recorded transcript gave ``value`` here, when it
        is free or already stands for ``value``."""
        name = _capture_name(old)
        if name is None or self.bindings.get(name, value) != value:
            return None
        return name

    def token(self, net: str, token_id: str, place: str | None, hint, old=None) -> str:
        if old == "<id>":
            return "<id>"
        key = (net, token_id)
        if key not in self.tokens:
            stem = readable(hint) or slug(place or "token")
            base = f"{self.owners[net]}_{stem}" if net in self.owners else stem
            name = self._kept(old, token_id) or self._new_name(base, place)
            self.tokens[key], self.stems[key] = name, stem
            self.bindings[name] = token_id
        return f"<id:{self.tokens[key]}>"

    def nested(self, nested_id: str, path, holder: str | None = None, net_name: str | None = None, old=None) -> str:
        if old == "<id>":
            return "<id>"
        if nested_id not in self.nets:
            last = path[-1] if isinstance(path, list) and path else None
            if holder is None and isinstance(last, dict) and isinstance(last.get("place"), str) \
                    and "token" not in last:
                # A subnet, named after its subnet place (§12.7).
                holder, net_name = place_slug(last["place"]), None
            if holder is None and isinstance(path, list) and len(path) == 1 and isinstance(path[0], dict) \
                    and isinstance(path[0].get("token"), str):
                holder = self.stems.get(("", path[0]["token"]))
                net_name = path[0].get("net")
            owner = holder or "net"
            name = self._kept(old, nested_id) or self._new_name(
                f"{owner}_{slug(net_name or 'net')}" if net_name else owner, None,
            )
            self.nets[nested_id], self.owners[nested_id] = name, owner
            self.bindings[name] = nested_id
        return f"<id:{self.nets[nested_id]}>"

    def path(self, steps, old=None):
        """A path (§12.1): the list of steps as it stands, each step's token id the
        capture of that token in the net the steps before it reach, or ``"<id>"``
        for a token not named yet (it is named where its label is seen)."""
        if not isinstance(steps, list):
            return steps
        masked = []
        net = ""  # the loaded net
        for index, step in enumerate(steps):
            if isinstance(step, dict) and isinstance(step.get("token"), str):
                step = {**step, "token": self.path_token(net, step["token"], _get(_at(old, index), "token"))}
            masked.append(step)
            net = self.reached.get(json.dumps(steps[:index + 1], sort_keys=True))
        return masked

    def path_token(self, net: str | None, token_id: str, old=None) -> str:
        if old == "<id>" or net is None:
            return "<id>"
        if (net, token_id) in self.tokens:
            return f"<id:{self.tokens[(net, token_id)]}>"
        name = self._kept(old, token_id)
        if name is None:
            return "<id>"
        self.tokens[(net, token_id)] = self.stems[(net, token_id)] = name
        self.bindings[name] = token_id
        return f"<id:{name}>"

    def seen_at(self, nested_id: str, path) -> None:
        """A net with this nested id stands at ``path`` (as the runtime spelt it)."""
        if isinstance(path, list):
            self.reached[json.dumps(path, sort_keys=True)] = nested_id
            self.paths[nested_id] = path

    def subnet(self, net: str, place: str) -> str:
        """The nested id of the subnet that ``net``'s subnet place ``place`` holds,
        as a path seen so far names it; a stand-in of its own until one has, so
        that its tokens are still named apart from ``net``'s."""
        prefix = self.paths.get(net, []) if net else []
        return self.reached.get(json.dumps([*prefix, {"place": place}], sort_keys=True), f"{net}>{place}")

    # --- walking a line ---

    def line(self, line: dict, net: str = "", old=None) -> dict:
        """One line, masked. ``net`` is the nested id the line is about when the line
        does not say (the response to a request addressed to an inner net by
        ``nested_id``: an ``inject`` result names its token but not the net).
        ``old`` is the line a re-recorded transcript expected in its place."""
        if line.get("method") == "reloaded":
            self.forget()
        return {
            key: (value if key == "id" else self.walk(value, net, None, _get(old, key)))
            for key, value in line.items()
        }

    def walk(self, value, net: str, place: str | None, old=None):
        if old == ANY:
            return ANY  # what the re-recorded transcript chose not to pin stays unpinned
        if isinstance(value, list):
            return [self.walk(item, net, place, _at(old, index)) for index, item in enumerate(value)]
        if not isinstance(value, dict):
            return value
        if isinstance(value.get("nested_id"), str):
            net = value["nested_id"]
            self.nested(net, value.get("path"), old=_get(old, "nested_id"))
            self.seen_at(net, value.get("path"))
        if isinstance(value.get("place"), str):
            place = value["place"]
        if _port(value) is not None:
            # A port named by the net around its subnet: its tokens are the subnet's.
            net, place = self.subnet(net, value["place"]), value["port"]
        masked = {}
        # The token's own id first, so that the nets it holds are named after it.
        for key in sorted(value, key=lambda k: k != "id"):
            masked[key] = self.field(key, value[key], value, net, place, _get(old, key))
        return {key: masked[key] for key in value}

    def field(self, key: str, item, parent: dict, net: str, place: str | None, old=None):
        if old == ANY:
            return ANY
        if key == "fill":
            return self.colour(item)
        if key == "controls" and isinstance(item, list):
            return item  # the net's own declaration, labels included: the same in every runtime
        if key == "style" and isinstance(item, dict):
            return item  # a place's style, the net's own; its ``fill`` is a rule, not a colour
        if key == "id" and isinstance(item, str):
            hint = parent.get("label", parent.get("value"))
            if hint is None and parent.get("status") == "injected":
                hint = self.injected
            return self.token(net, item, place, hint, old)
        if key == "nested_id" and isinstance(item, str):
            return self.nested(item, parent.get("path"), old=old)
        if key == "path" and isinstance(item, list):
            return self.path(item, old)
        if key in LABEL_KEYS and isinstance(item, str):
            return "<label>"
        if key in ("marking_version", "outer_marking_version"):
            return "<version>"
        if key == "subnet_marking_versions" and isinstance(item, dict):
            return {name: "<version>" for name in item}
        if key == "duration_ms":
            return "<ms>"
        if key == "due" and parent.get("kind") == "clock":
            return item  # what a net waiting for the clock waits for (§5), not an instant
        if (key in TIME_KEYS or key.endswith("_at") or key == "now") and isinstance(item, str):
            return item if self.still else "<time>"
        if key == "detail":
            return "<any>"
        if key == "value":
            return item  # a token's own JSON: the net's data, the same in every runtime
        if key == "places" and isinstance(item, dict):  # a marking, by place name
            return {name: self.place_entry(entry, net, name, _get(old, name)) for name, entry in item.items()}
        if key == "nets" and isinstance(item, list):
            holder = self.stems.get((net, parent.get("id"))) if isinstance(parent.get("id"), str) else None
            return [self.nets_entry(entry, holder, net, place, _at(old, index)) for index, entry in enumerate(item)]
        return self.walk(item, net, place, old)

    def nets_entry(self, entry, holder: str | None, net: str = "", place: str | None = None, old=None):
        """``{name, nested_id, path, template?, count}``: the nested id is named after
        the token holding the net and the net's name there. Anything else under a
        ``nets`` key (``describe``'s list of nets, whose ``params`` carry a
        ``type_name``) is walked as any other value."""
        if not isinstance(entry, dict) or not isinstance(entry.get("nested_id"), str):
            return self.walk(entry, net, place, old)
        masked = dict(entry)
        masked["nested_id"] = self.nested(entry["nested_id"], entry.get("path"), holder=holder,
                                          net_name=entry.get("name") or None, old=_get(old, "nested_id"))
        if isinstance(entry.get("path"), list):
            self.seen_at(entry["nested_id"], entry["path"])
            masked["path"] = self.path(entry["path"], _get(old, "path"))
        return masked

    def place_entry(self, entry, net: str, name: str, old=None):
        """One place's entry in a marking. A subnet place's is ``{subnet, ports}``
        (§12.7): its subnet is named first, then each port's tokens are named in it."""
        if not (isinstance(entry, dict) and isinstance(entry.get("subnet"), dict)
                and isinstance(entry.get("ports"), dict)):
            return self.walk(entry, net, name, old)
        subnet = self.walk(entry["subnet"], net, name, _get(old, "subnet"))
        inside = entry["subnet"].get("nested_id")
        inside = inside if isinstance(inside, str) else self.subnet(net, name)
        old_ports = _get(old, "ports")
        ports = {port: self.walk(tokens, inside, port, _get(old_ports, port)) for port, tokens in entry["ports"].items()}
        masked = {"subnet": subnet, "ports": ports}
        return {key: masked.get(key, entry[key]) for key in entry}

    def colour(self, value):
        """A token's colour, kept: shared only as a lowercase ``#rrggbb``."""
        if not (isinstance(value, str) and HEX_COLOUR.fullmatch(value)):
            raise ValueError(f"a shared transcript carries a colour only as #rrggbb, not {value!r}")
        return value


# --- the process -------------------------------------------------------------------------------


def returns(lines: list) -> int:
    """How many of ``lines`` tell the return of a function the engine abandoned."""
    return sum(1 for line in lines if _kind(line).endswith("function_returned"))


def collect(process: Process, request_id: str, settle: float, awaited: int = 0) -> list[dict]:
    """Every line one request caused: up to its response and ``awaited`` returns of
    functions the engine abandoned, then whatever arrives before the runner has been
    quiet for ``settle`` seconds."""
    lines = []
    answered = False
    while not answered or returns(lines) < awaited:
        line = process.next_line()
        if line is None:
            raise RuntimeError(f"the runner closed its output before answering {request_id}; "
                               f"stderr:\n{process.stderr.decode()}")
        lines.append(line)
        answered = answered or (line.get("id") == request_id and ("result" in line or "error" in line))
    while True:
        try:
            line = process.lines.get(timeout=settle)
        except queue.Empty:
            return lines
        if line is None:
            process.lines.put(None)  # for close()
            return lines
        if line.get("method") != "heartbeat":
            lines.append(line)


def record(scenario: dict, settle: float = SETTLE_SECONDS) -> dict:
    net = scenario["net"]
    sends = scenario.get("sends") or [exchange["send"] for exchange in scenario["exchanges"]]
    # What a transcript being re-recorded expected, exchange by exchange: its names are kept.
    olds = [] if scenario.get("sends") else [exchange.get("expect", []) for exchange in scenario["exchanges"]]
    if net not in NET_MODULES:
        raise SystemExit(f"no conformance module carries {net!r}: add it to NET_MODULES")
    masker = Masker()
    clock = NO_CLOCK
    exchanges = []
    process = Process(net)
    try:
        for index, send in enumerate(sends):
            request_id = str(index + 1)
            where = f"send {index} ({send.get('method')})"
            request = {"id": request_id, "method": send["method"],
                       "params": substitute(send.get("params", {}), masker.bindings, where)}
            process.send(request)
            old = olds[index] if index < len(olds) else []
            lines = collect(process, request_id, settle, returns(old))
            old_lines = _matched(old, lines)
            params = request["params"] if isinstance(request["params"], dict) else {}
            addressed = params.get("nested_id")
            by_pair = send["method"] == "inject" and _port(params) is not None and "path" not in params
            if by_pair and addressed is None:
                # An inject by pair on the loaded net: its answer names the token by id
                # alone, and the token is the subnet's (§12.7).
                addressed = masker.subnet("", params["place"])
            masker.injected = params.get("token") if send["method"] == "inject" else None
            clock = clock_after(send, answered(lines), clock)
            masker.still = stands_still(clock)
            try:
                expect = [
                    masker.line(
                        line,
                        addressed if line.get("id") == request_id and isinstance(addressed, str)
                        and (addressed in masker.nets or by_pair) else "",
                        old_lines[n],
                    )
                    for n, line in enumerate(lines)
                ]
            except ValueError as error:
                raise SystemExit(f"{where}: {error}") from None
            exchanges.append({"send": send, "expect": expect})
        rest = process.close()
        if rest:
            raise SystemExit(f"lines after the last request: {rest}")
    finally:
        process.end()
    return {"net": net, "params": scenario.get("params", {}), "exchanges": exchanges}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("scenario", type=Path, help='{"net", "params", "sends"} or a transcript to re-record')
    parser.add_argument("-o", "--output", type=Path, help="where to write the transcript (default: stdout)")
    parser.add_argument("--settle", type=float, default=SETTLE_SECONDS,
                        help="seconds of quiet after a response before the next request (default %(default)s)")
    arguments = parser.parse_args()
    transcript = record(json.loads(arguments.scenario.read_text()), arguments.settle)
    text = json.dumps(transcript, indent=1) + "\n"
    if arguments.output is None:
        sys.stdout.write(text)
    else:
        arguments.output.write_text(text)
        print(f"{arguments.output}: {len(transcript['exchanges'])} exchanges, "
              f"{sum(len(e['expect']) for e in transcript['exchanges'])} lines", file=sys.stderr)


if __name__ == "__main__":
    main()
